"""1.4.18 (tech compatibility items 3 and 4): sel2_pipeline.open_hours_known_from on the OLD LightGBM path and end to end
from the LOAD path.

The BigQuery source has no open hours before 07/01/2025: NULL (status MISSING) in 2024 and 0 (status OK, "no value") on
01-06/01/2025. 1.4.17 clamped the SEL2 reads (sel2/data.load_inputs, sel2/jobs.open_hours_read) and data_window's
coverage scan; the old LightGBM path (pipeline.train_and_publish, daily_refresh.build_refresh_panel and its open-hours
read) read data_window unclamped. Now both paths start their model input at max(window start, open_hours_known_from)
through open_hours.clamp_start (pipeline.model_window): no error, no warning, ONE INFO line. The setting empty, a source
without open hours (DEMO / Excel import) or a window starting on or after the date = the window of before, unchanged.

Path covered: the D-1 sync (sync.run_d1_sync, the load tech runs) and the open-hours read of a fake BigQuery client
(fake_bq.FakeBQ) write the isolated temporary database (conftest); then the SEL2 inputs, the old path's refresh panel,
a real small LightGBM training (fast_model) and the 1.3.1 daily refresh read it. Integration with fakes: no BigQuery,
no real data, no secret."""
import json
import logging
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app import db
from app import settings_service as ss
from app import timeutil
from app.bq import aux_sources, connector
from app.data import open_hours
from app.data.demand import data_window, load_demand
from app.data.quality import build_report
from app.ml import daily_refresh as dr
from app.ml import feature_registry
from app.ml import pipeline
from app.ml.daily_refresh import NotReady
from app.ml.sel2 import data as sel2_data
from app.ml.sel2 import jobs as sel2_jobs
from app.timeutil import VN_TZ
from fake_bq import FakeBQ
from test_v129_weekday_open_hours import BQ_SCOPE, SCHEMA, _bq
from test_v131_refresh import _d1_ok

MARK = date(2025, 1, 7)                       # open_hours_known_from default
START = date(2024, 12, 1)                     # data_policy.window_start_date of a tech that loads from 12/2024
D = date(2025, 3, 1)                          # forecast day; the D-1 load ends D-1
NOW = datetime(2025, 3, 1, 6, 30, tzinfo=VN_TZ)
KEYS = [(f"S{i:02d}", "FC1" if i % 2 else "FC2") for i in range(6)]
SCOPE = {"scope_key": BQ_SCOPE, "data_source": "BIGQUERY"}


def _set(value):
    ss.update("sel2_pipeline", {"open_hours_known_from": value}, note="tests: open_hours_known_from")


def _days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def _hours(d: date):
    """The source's open hours of day d: NULL in 2024, 0 on 01-06/01/2025 (no value), 10 h from the mark on."""
    return None if d.year < 2025 else (0.0 if d < MARK else 10.0)


def _d1_rows():
    """Aggregated D-1 rows (connector._daily_sql columns) of START .. D-1: a sale on 2 of 3 days per key."""
    out = []
    for d in _days(START, D - timedelta(days=1)):
        h = _hours(d)
        for i, (sku, fc) in enumerate(KEYS):
            if (d.toordinal() + i) % 3:
                out.append({"order_date": d, "sku_id": sku, "fc_id": fc, "qty": float(1 + (d.toordinal() + i) % 4),
                            "n_rows": 1, "n_orders": 1, "avg_unit_price": 10.0, "avg_discount_rate": None,
                            "promo_share": None, "voucher_share": None, "max_source_updated_at": None,
                            "max_batch_id": None, "open_hours_null_rows": 1 if h is None else 0,
                            "open_hours_min": h, "open_hours_max": h})
    return out


class LoadBQ(FakeBQ):
    """The D-1 source (kind daily) and the open-hours table (kind daily_open_hours, the requested range only)."""

    def __init__(self):
        y = D - timedelta(days=1)
        super().__init__(schema=SCHEMA, responses={
            "daily": _d1_rows(), "completion": [{"n": 1}], "daily_open_hours": self._oh,
            "profile": [{"n_rows": 100, "min_date": START, "max_date": y}],
            "validate_summary": [{"n_rows": 100, "rows_valid": 100, "qty_read": 500, "qty_valid": 500,
                                  "exact_duplicate_rows": 0, "min_date": START, "max_date": y, "n_sku": 6, "n_fc": 2}],
            "validate_days": [], "validate_null_date": [{"n": 0}]})

    def _oh(self, cfg):
        p = {n: v for n, _t, v in cfg["params"]}
        return [{"fc_code": fc, "sku_code": sku, "open_date": d.isoformat(), "total_open_hours": _hours(d), "n_items": 1}
                for d in _days(p["start"], p["end"]) for sku, fc in KEYS]

    def oh_reads(self):
        return [{n: v for n, _t, v in cfg["params"]} for sql, cfg in self.queries
                if sql.startswith("-- df:daily_open_hours") and not cfg.get("dry_run")]


@pytest.fixture
def info_log(caplog, monkeypatch):
    monkeypatch.setattr(logging.getLogger("df"), "propagate", True)
    caplog.set_level(logging.INFO, logger="df")
    return caplog


@pytest.fixture
def loaded(fast_model, monkeypatch):
    """The tech load path: BigQuery settings + validation, then ONE regular D-1 sync (full reload from START)."""
    timeutil.set_now_override(lambda: NOW)
    fake = LoadBQ()
    connector.set_client_factory(fake)
    _bq(completion_table="done", completion_date_column="d", history_start_date=str(START))
    ss.update("data_policy", {"window_start_date": str(START)}, note="tests: tech window from 12/2024")
    connector.test_connection()
    ss.update("bigquery", {"schema_snapshot": connector.read_schema()["columns"]})
    connector.profile(7)
    assert connector.validate_source()["passed"]
    ss.update("bigquery", {"production_enabled": True})
    ss.update("general", {"active_source": "BIGQUERY"})
    from app.sync import run_d1_sync
    res = run_d1_sync("J1")
    assert res["status"] == "SUCCEEDED" and res["full_reload"] is True
    from app.jobs import flows
    monkeypatch.setattr(flows, "_bq_ready", lambda c, blockers: None)     # production state is not under test here
    return fake, res


def _stored():
    with db.read() as c:
        return {r[0]: (r[1], r[2], r[3], r[4]) for r in c.execute(
            "SELECT open_hours_status, COUNT(*), MIN(order_date), MAX(order_date), MAX(COALESCE(open_hours, -1)) "
            "FROM demand_daily WHERE scope_key=? GROUP BY 1", (BQ_SCOPE,))}


def _warnings(caplog):
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


def _clamp_lines(caplog, context):
    return [r for r in caplog.records if "open hours before" in r.getMessage() and context in r.getMessage()]


def _mcfg():
    return ss.ModelSettings().model_copy(update={"feature_open_hours": True, "weekday_encoding": "ISO"})


def _rows_before_mark(c):
    return c.execute("SELECT COUNT(*) FROM demand_daily WHERE scope_key=? AND order_date < ?",
                     (BQ_SCOPE, str(MARK))).fetchone()[0]


# ------------------------------------------------------------------ the load writes the source's missing hours as they are
def test_the_d1_load_stores_null_and_zero_hours_before_the_mark_unchanged(loaded):
    _fake, res = loaded
    st = _stored()
    # 2024: NULL -> MISSING (no value); 01-06/01/2025: 0 -> OK 0 (the source's "no value"); from the mark: OK 10
    assert set(st) == {"MISSING", "OK"}
    assert st["MISSING"][1:3] == ("2024-12-01", "2024-12-31") and st["MISSING"][3] == -1
    assert st["OK"][1:3] == ("2025-01-01", str(D - timedelta(days=1)))
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM demand_daily WHERE scope_key=? AND order_date BETWEEN '2025-01-01' AND "
                         "'2025-01-06' AND open_hours <> 0", (BQ_SCOPE,)).fetchone()[0] == 0
    assert res["open_hours_status_rows"]["MISSING"] == st["MISSING"][0]


# ------------------------------------------------------------------ default setting: both paths start at the mark
def test_sel2_and_the_old_path_read_from_the_mark_without_error_or_warning(loaded, info_log):
    fake, _ = loaded
    with db.read() as c:
        n_before = _rows_before_mark(c)
        n_total = c.execute("SELECT COUNT(*) FROM demand_daily WHERE scope_key=?", (BQ_SCOPE,)).fetchone()[0]
    assert n_before > 0
    info_log.clear()

    # SEL2: open-hours read (from the mark, not from 12/2024) then the inputs of D
    r = sel2_jobs.open_hours_read(D, SCOPE)
    assert "error" not in r and r["start"] == str(MARK)
    assert min(q["start"] for q in fake.oh_reads()) == MARK
    with db.read() as c:
        inp = sel2_data.load_inputs(c, BQ_SCOPE, D, 2)
    assert inp.window_start == str(MARK) and not inp.flags
    assert inp.frame["od"].min() == pd.Timestamp(MARK) and len(inp.frame) == n_total - n_before
    assert inp.detail["open_hours_known_from"]["rows_left_out"] == n_before

    # old path, refresh panel: the window and the panel start at the mark; no OPEN_HOURS_INVALID for the 2024 NULL
    panel, window = dr.build_refresh_panel(SCOPE, D, _mcfg())
    assert window["start"] == str(MARK) and str(panel.dates[0].date()) == str(MARK)
    assert window["open_hours_known_from"] == {"open_hours_known_from": str(MARK), "configured_start": str(START),
                                               "rows_left_out": n_before}
    assert str(panel.dates[-1].date()) == str(D - timedelta(days=1))
    assert int((panel.hours[~np.isnan(panel.hours)] == 0).sum()) == 0        # none of the source's false 0

    # nothing above INFO, one INFO line per read
    assert not _warnings(info_log)
    assert len(_clamp_lines(info_log, "SEL2 data")) == 1
    assert len(_clamp_lines(info_log, "LightGBM refresh")) == 1


def test_old_path_training_and_daily_refresh_start_at_the_mark(loaded, info_log):
    fake, _ = loaded
    info_log.clear()
    res = pipeline.train_and_publish(force=True, source="BIGQUERY")
    assert res["status"] == "PUBLISHED", res
    with db.read() as c:
        tr = db.one(c, "SELECT * FROM training_runs WHERE id=?", (res["training_run_id"],))
        n_before = _rows_before_mark(c)
        alerts = [r[0] for r in c.execute("SELECT code FROM alerts")]
    fc = json.loads(tr["feature_config_json"])
    assert tr["train_start"] == str(MARK)
    assert fc["data_window"]["start"] == str(MARK)
    assert fc["data_window"]["open_hours_known_from"]["rows_left_out"] == n_before
    oh = fc["feature_decisions"]["open_hours"]
    assert oh["used"] and oh["window_check"]["ok"] and oh["window_check"]["window"] == [str(MARK), str(D - timedelta(days=1))]
    assert not [a for a in alerts if "OPEN_HOURS" in a]
    assert len(_clamp_lines(info_log, "LightGBM training")) == 1
    assert not [r for r in _warnings(info_log) if "open hours" in r.getMessage().lower()]

    # 1.3.1 daily refresh with this model in use: open-hours read from the mark, panel from the mark, published
    ss.update("daily_forecast", {"enabled": True})
    _d1_ok(D)
    n_q = len(fake.oh_reads())
    out = dr.run(D)
    assert out["status"] == "PUBLISHED", out
    reads = fake.oh_reads()[n_q:]
    assert reads and min(q["start"] for q in reads) == MARK
    with db.read() as c:
        run = db.one(c, "SELECT detail_json FROM forecast_refresh_runs WHERE id=?", (out["refresh_run_id"],))
    det = json.loads(run["detail_json"])
    assert det["data_window"]["start"] == str(MARK) and det["panel"]["start"] == str(MARK)
    assert det["open_hours_known_from"]["configured_start"] == str(START)


# ------------------------------------------------------------------ setting empty: the behaviour of before, exactly
def test_setting_empty_gives_the_window_and_the_refusal_of_before(loaded, info_log):
    fake, _ = loaded
    _set("")
    info_log.clear()
    with db.read() as c:
        assert pipeline.model_window(c, SCOPE, today=D) == data_window(c, today=D, scope=SCOPE)
        assert pipeline.model_window(c, SCOPE, today=D)["start"] == str(START)
    # the 2024 NULL are in the window again: the old path refuses exactly as before 1.4.18 (no value is invented)
    with pytest.raises(NotReady) as e:
        dr.build_refresh_panel(SCOPE, D, _mcfg())
    assert e.value.code == "OPEN_HOURS_INVALID"
    det = json.loads(e.value.detail)
    assert det["window"] == [str(START), str(D - timedelta(days=1))] and set(det["not_ok"]) == {"MISSING"}
    from app.messages import AppError
    with pytest.raises(AppError) as e2:
        pipeline.train_and_publish(force=True, source="BIGQUERY")
    assert e2.value.code == "OPEN_HOURS_INVALID"
    # the open-hours read of the old refresh / SEL2 starts at the data window start again
    r = sel2_jobs.open_hours_read(D, SCOPE)
    assert r["start"] == str(START)
    assert not _clamp_lines(info_log, "")


def test_setting_empty_reads_the_same_frame_as_the_unclamped_window(loaded, monkeypatch):
    """With the false values made valid (the 2024 rows given hours), the setting empty reads exactly
    load_demand(data_window start .. end), the input of the old path before 1.4.18, row for row."""
    _set("")
    with db.tx() as c:
        c.execute("UPDATE demand_daily SET open_hours=10, open_hours_status='OK' WHERE scope_key=? AND "
                  "open_hours_status='MISSING'", (BQ_SCOPE,))
    seen = {}
    real = dr.load_demand

    def spy(*a, **k):
        seen["frame"] = real(*a, **k)
        return seen["frame"]
    monkeypatch.setattr(dr, "load_demand", spy)
    panel, window = dr.build_refresh_panel(SCOPE, D, _mcfg())
    assert window["start"] == str(START) and "open_hours_known_from" not in window
    pd.testing.assert_frame_equal(seen["frame"], load_demand(BQ_SCOPE, start=str(START), end=str(D - timedelta(days=1))))
    assert str(panel.dates[0].date()) == str(START)


@pytest.mark.parametrize("window_start", ["2025-01-07", "2025-02-01"])
def test_a_window_on_or_after_the_mark_is_unchanged(loaded, info_log, window_start):
    ss.update("data_policy", {"window_start_date": window_start}, note="tests")
    info_log.clear()
    with db.read() as c:
        on = pipeline.model_window(c, SCOPE, today=D)
        assert on == data_window(c, today=D, scope=SCOPE) and on["start"] == window_start
    panel_on, w_on = dr.build_refresh_panel(SCOPE, D, _mcfg())
    _set("")
    panel_off, w_off = dr.build_refresh_panel(SCOPE, D, _mcfg())
    assert w_on == w_off
    np.testing.assert_array_equal(panel_on.Y, panel_off.Y)
    np.testing.assert_array_equal(panel_on.hours, panel_off.hours)
    assert list(panel_on.dates) == list(panel_off.dates) and panel_on.keys == panel_off.keys
    assert not _clamp_lines(info_log, "")


def test_sources_without_open_hours_keep_their_window(fast_model):
    """DEMO and an Excel import (MANUAL_IMPORT) carry no open hours: their window is never clamped."""
    from app.data.demo import create_demo_batch
    demo = create_demo_batch(days=60, n_skus=2, seed=1)
    ss.update("data_policy", {"window_start_date": str(START)}, note="tests")
    with db.read() as c:
        for scope in ({"scope_key": demo["batch_id"], "data_source": "DEMO"},
                      {"scope_key": "IMP-X", "data_source": "MANUAL_IMPORT"}):
            w = pipeline.model_window(c, scope, today=D)
            assert w == data_window(c, today=D, scope=scope) and w["start"] == str(START)
    assert open_hours.clamp_start(str(START)) == (str(MARK), str(MARK))      # the setting is on: only the source decides


# ------------------------------------------------------------------ the preview and the quality report: the training's window
def _preview_window(c):
    return feature_registry.view(c, "BIGQUERY")["decisions"]["open_hours"]["window_check"]


def test_preview_and_quality_report_use_the_window_of_the_training(loaded, info_log):
    """feature_registry.view (the feature preview) and data.quality.build_report (the quality report) start at the mark,
    like the training: no MISSING 2024 rows in the preview's open-hours check, and the report judges the same frame."""
    with db.read() as c:
        n_before = _rows_before_mark(c)
        win = pipeline.model_window(c, SCOPE)
        assert win["start"] == str(MARK)
        chk = _preview_window(c)
        assert chk["ok"] and list(chk["window"]) == [win["start"], win["end"]]
        rep = build_report({**SCOPE}, c, persist=False)
    dw = rep["stats"]["data_window"]
    assert (dw["start"], dw["end"]) == (win["start"], win["end"])
    assert rep["stats"]["demand_rows_before_window"] >= n_before       # stored rows before the start: counted, not used
    assert not _warnings(info_log)
    assert _clamp_lines(info_log, "feature preview") and _clamp_lines(info_log, "data-quality report")


def test_preview_and_quality_report_setting_empty_equal_the_unclamped_window(loaded, info_log):
    """open_hours_known_from empty: both start at data_window's start (as before 1.4.18) and the preview shows the 2024
    NULL as MISSING, exactly what the training refuses; no clamp line."""
    _set("")
    info_log.clear()
    with db.read() as c:
        raw = data_window(c, scope=SCOPE)
        chk = _preview_window(c)
        rep = build_report({**SCOPE}, c, persist=False)
    assert raw["start"] == str(START) and list(chk["window"]) == [raw["start"], raw["end"]] and not chk["ok"]
    assert rep["stats"]["data_window"]["start"] == raw["start"]
    assert not _clamp_lines(info_log, "")


@pytest.mark.parametrize("window_start", ["2025-01-07", "2025-02-01"])
def test_preview_and_quality_report_window_on_or_after_the_mark_is_unchanged(loaded, info_log, window_start):
    ss.update("data_policy", {"window_start_date": window_start}, note="tests")
    with db.read() as c:
        raw = data_window(c, scope=SCOPE)
        on = (list(_preview_window(c)["window"]), build_report({**SCOPE}, c, persist=False)["stats"]["data_window"])
    _set("")
    with db.read() as c:
        off = (list(_preview_window(c)["window"]), build_report({**SCOPE}, c, persist=False)["stats"]["data_window"])
    assert on == off and on[0] == [raw["start"], raw["end"]] and on[1]["start"] == window_start
    assert not _clamp_lines(info_log, "")
