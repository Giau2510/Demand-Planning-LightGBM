"""1.4.17: sel2_pipeline.open_hours_known_from (default 2025-01-07, empty = off).

The BigQuery source writes total_open_hours = 0 (not NULL) where it has no value: every line of 01/12/2024 - 05/01/2025 and
~92 % of 06/01/2025; from 07/01/2025 only 0.1 - 1 % are real closed days. Such a 0 has status OK, so nothing stops it, and
the model would learn "closed all day". The SEL2 data window is therefore max(data_policy.window_start_date, the date):
no row before it is read (demand rows, calendar cells, group / scope / features), no error, no warning, ONE INFO line.
A window that starts on or after the date (production: 2026-01-01) is read exactly as before.

Isolated temporary database (conftest), synthetic rows with the structure of the real source, no BigQuery (unit /
integration with fakes)."""
import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app import db
from app import settings_registry as reg
from app import settings_service as ss
from app.bq.aux_sources import open_hours_source
from app.data import open_hours
from app.data.demand import data_window
from app.ml.sel2 import data, jobs, lgbm, pipeline
from test_v140_t4a_pipeline import SCOPE, _seed

MARK = date(2025, 1, 7)
D = date(2025, 6, 1)
START = date(2024, 12, 1)
KEYS = [(f"S{i:02d}", "FC1" if i % 2 else "FC2") for i in range(6)]
REAL_CLOSED = {("S00", date(2025, 2, 10)), ("S03", date(2025, 3, 3))}     # real closed days after the mark


def _set(value):
    ss.update("sel2_pipeline", {"open_hours_known_from": value}, note="tests: open_hours_known_from")


def _seed_zero_history():
    """Demand every day 2024-12-01 .. 2025-05-31 for 6 keys (a sale on 2 of 3 days). Open hours: 0 (status OK, the source's
    "no value") before 2025-01-07, 10 h from then on, except two real closed days (0 h, no sale)."""
    tbl, seller = open_hours_source()
    dem, oh = [], []
    d = START
    while d < D:
        for i, (sku, fc) in enumerate(KEYS):
            known = d >= MARK
            h = 10.0 if known else 0.0
            if (sku, d) in REAL_CLOSED:
                h = 0.0
            oh.append((tbl, seller, fc, sku, str(d), h, 1, "x"))
            if (d.toordinal() + i) % 3 and (sku, d) not in REAL_CLOSED:
                dem.append((SCOPE, "BIGQUERY", str(d), sku, fc, float(1 + (d.toordinal() + i) % 4), 1, "x", h, "OK"))
        d += timedelta(days=1)
    with db.tx() as c:
        c.executemany("INSERT INTO demand_daily(scope_key, data_source, order_date, sku_id, fc_id, qty, n_orders, "
                      "loaded_at, open_hours, open_hours_status) VALUES (?,?,?,?,?,?,?,?,?,?)", dem)
        c.executemany("INSERT INTO open_hours_daily(source_table, seller_code, fc_code, sku_code, open_date, "
                      "total_open_hours, n_items, loaded_at) VALUES (?,?,?,?,?,?,?,?)", oh)
    return dem, oh


def _load(window_start, d=D):
    with db.read() as c:
        return data.load_inputs(c, SCOPE, d, 2, window_start=window_start)


def _rows_before_mark(frame) -> pd.DataFrame:
    return frame[frame["od"] < pd.Timestamp(MARK)]


def _same(a: data.Inputs, b: data.Inputs):
    np.testing.assert_array_equal(a.oh, b.oh)
    np.testing.assert_array_equal(a.daily, b.daily)
    np.testing.assert_array_equal(a.has_row, b.has_row)
    pd.testing.assert_frame_equal(a.frame, b.frame)
    pd.testing.assert_frame_equal(a.keys, b.keys)
    assert (a.end, a.window_start, a.flags, a.detail) == (b.end, b.window_start, b.flags, b.detail)


@pytest.fixture
def info_log(caplog, monkeypatch):
    monkeypatch.setattr(logging.getLogger("df"), "propagate", True)
    caplog.set_level(logging.INFO, logger="df")
    return caplog


# ------------------------------------------------------------------ the setting
def test_default_values_and_registry():
    assert ss.Sel2PipelineSettings().open_hours_known_from == "2025-01-07"
    assert ss.get("sel2_pipeline").open_hours_known_from == "2025-01-07"
    assert ss.Sel2PipelineSettings(open_hours_known_from="").open_hours_known_from == ""
    assert ss.Sel2PipelineSettings(open_hours_known_from=" 2025-02-01 ").open_hours_known_from == "2025-02-01"
    for bad in ("2025/01/07", "2025-02-30", "07-01-2025", "x"):
        with pytest.raises(ValueError):
            ss.Sel2PipelineSettings(open_hours_known_from=bad)
        with pytest.raises(ValueError):
            _set(bad)
    _set("")
    assert open_hours.known_from() is None
    _set("2025-02-01")
    assert open_hours.known_from() == "2025-02-01"
    e = reg.entry("sel2_pipeline", "open_hours_known_from")
    assert e is not None and e.risk == "PURCHASE" and reg.editable(e) and e.desc_vi and e.desc_en
    assert reg.classification()["sel2_pipeline"]["open_hours_known_from"] == "REGISTRY"


def test_clamp_start_rule():
    assert open_hours.clamp_start("2024-12-01") == ("2025-01-07", "2025-01-07")
    assert open_hours.clamp_start("2025-01-06") == ("2025-01-07", "2025-01-07")
    assert open_hours.clamp_start("2025-01-07") == ("2025-01-07", None)
    assert open_hours.clamp_start("2026-01-01") == ("2026-01-01", None)
    _set("")
    assert open_hours.clamp_start("2024-12-01") == ("2024-12-01", None)


# ------------------------------------------------------------------ production window: nothing changes
def test_the_production_window_gives_identical_inputs(info_log):
    """The inputs with the default setting equal the inputs with the setting OFF, array for array: production starts
    2026-01-01 (the data window default, no explicit start)."""
    _seed()                                                                # 2026-01-01 .. 2026-10-31
    d = date(2026, 11, 1)
    on = _load(None, d)
    assert on.window_start == "2026-01-01" and "open_hours_known_from" not in on.detail
    assert not [r for r in info_log.records if "open hours before" in r.getMessage()]    # no line
    _set("")
    _same(on, _load(None, d))


@pytest.mark.parametrize("window_start", ["2025-01-07", "2025-02-15"])
def test_a_window_on_or_after_the_mark_gives_identical_inputs(window_start, info_log):
    _seed_zero_history()
    on = _load(window_start)
    assert on.window_start == window_start and "open_hours_known_from" not in on.detail
    assert not [r for r in info_log.records if "open hours before" in r.getMessage()]
    _set("")
    _same(on, _load(window_start))


# ------------------------------------------------------------------ window pulled before the mark
def test_window_before_the_mark_leaves_out_the_false_zeros(info_log):
    dem, oh = _seed_zero_history()
    n_dem_before = sum(1 for r in dem if r[2] < str(MARK))
    n_dem_after = len(dem) - n_dem_before
    assert n_dem_before > 0

    # --- BEFORE (setting off = how 1.4.16 reads this window): the false 0 reach the model
    _set("")
    off = _load(str(START))
    off_zero_rows = int((_rows_before_mark(off.frame)["open_hours"] == 0).sum())
    cfg, _ = lgbm.config_at(off.frame, lgbm.CANDIDATE_SPECS["MOC"])
    p_off = lgbm.panel_of(off.frame, D, cfg)
    cut = (p_off.dates < pd.Timestamp(MARK))
    off_zero_cells = int((p_off.hours[:, cut] == 0).sum())
    off_oh_zero_cells = int((off.oh[:, :(MARK - data.DAY0).days] == 0).sum())
    assert off_zero_rows == n_dem_before and off_zero_cells > 0 and off_oh_zero_cells == 6 * (MARK - data.DAY0).days
    assert off.window_start == str(START) and "open_hours_known_from" not in off.detail

    # --- AFTER (default): none of them
    _set("2025-01-07")
    info_log.clear()
    on = _load(str(START))
    assert on.window_start == str(MARK)
    assert len(_rows_before_mark(on.frame)) == 0
    assert len(on.frame) == n_dem_after                                        # every row from the mark on is kept
    assert int((on.frame["open_hours"] == 0).sum()) == 0                       # the two real closed days have no sale
    assert on.frame["od"].min() == pd.Timestamp(MARK)
    # calendar: not a single cell before the mark (NaN = unknown, never 0); from the mark on the real values, real 0 kept
    g = (MARK - data.DAY0).days
    assert np.isnan(on.oh[:, :g]).all()
    assert (on.oh[:, g:] >= 0).all() and set(np.unique(on.oh[:, g:])) == {0.0, 10.0}
    assert int((on.oh[:, g:] == 0).sum()) == len(REAL_CLOSED)
    for sku, d in REAL_CLOSED:
        k = [x for x in zip(on.keys["sku_code"], on.keys["fc_code"])].index((sku, dict(KEYS)[sku]))
        assert on.oh[k, (d - data.DAY0).days] == 0.0
    # the same numbers from the rows after the mark as the 'off' run read there
    pd.testing.assert_frame_equal(on.frame.reset_index(drop=True),
                                  off.frame[off.frame["od"] >= pd.Timestamp(MARK)].reset_index(drop=True))
    np.testing.assert_array_equal(on.oh[:, g:], off.oh[:, g:])
    np.testing.assert_array_equal(on.daily[:, g:], off.daily[:, g:])
    # the training panel (features open_hours_last / open_hours_mean_7 come from p.hours): no 0 before the mark, no day
    cfg, _ = lgbm.config_at(on.frame, lgbm.CANDIDATE_SPECS["MOC"])
    p_on = lgbm.panel_of(on.frame, D, cfg)
    assert p_on.dates[0] == pd.Timestamp(MARK)
    assert int((p_on.hours[:, p_on.dates < pd.Timestamp(MARK)] == 0).sum()) == 0
    # detail: rows left out and kept are counted; the demand rows of the DB agree
    k = on.detail["open_hours_known_from"]
    assert k == {"open_hours_known_from": "2025-01-07", "configured_start": str(START), "rows_left_out": n_dem_before,
                 "rows_kept": n_dem_after}
    # exactly ONE INFO line, no warning, no error
    lines = [r for r in info_log.records if "open hours before" in r.getMessage()]
    assert len(lines) == 1 and lines[0].levelno == logging.INFO
    assert not [r for r in info_log.records if r.levelno >= logging.WARNING]
    print("MEASURE", {"rows_h0_before": off_zero_rows, "panel_cells_h0_before": off_zero_cells,
                      "calendar_cells_h0_before": off_oh_zero_cells, "rows_h0_after": 0, "panel_cells_h0_after": 0,
                      "calendar_cells_h0_after": 0, "rows_left_out": n_dem_before, "rows_kept": n_dem_after})


def test_groups_and_scope_do_not_see_the_zero_days():
    """open_days / groups / scope read the arrays: nothing before the mark is a day with 0 h (all NaN)."""
    _seed_zero_history()
    on = _load(str(START))
    d1 = date(2025, 4, 20)
    od = on.open_days(d1, days=60)
    assert (od["date"] >= np.datetime64(MARK)).all() and len(od)
    grp = on.groups(d1)
    assert len(grp) == 6
    assert int(on.scope_mask(d1).sum()) == 6                                   # D-90 = 2025-01-20 is after the mark


def test_a_window_before_the_mark_is_not_an_error_even_when_all_rows_there_have_zero_hours():
    _seed_zero_history()
    inp = _load("2024-12-01", date(2025, 3, 1))
    assert inp.window_start == "2025-01-07" and not inp.flags


def test_a_window_that_ends_before_the_mark_has_no_data_and_says_so():
    _seed_zero_history()
    with db.read() as c:
        with pytest.raises(Exception) as e:
            data.load_inputs(c, SCOPE, date(2025, 1, 5), 2, window_start="2024-12-01")
    assert getattr(e.value, "code", "") == "SEL2_EMPTY_SCOPE" or "SEL2_EMPTY_SCOPE" in str(e.value)


# ------------------------------------------------------------------ the other readers of the window
def test_coverage_start_is_not_pulled_back_by_the_zeros():
    """OPEN_HOURS_COVERAGE: the first stored day with open hours (status OK) would be 2024-12-01 (a 0 of the source)."""
    _seed_zero_history()
    ss.update("data_policy", {"window_start_date": "2024-12-01", "training_start_rule": "OPEN_HOURS_COVERAGE"},
              note="tests: coverage")
    scope = {"scope_key": SCOPE, "data_source": "BIGQUERY"}
    with db.read() as c:
        on = data_window(c, today=D, scope=scope)
        assert open_hours.coverage_start(c, SCOPE, "2024-12-01", str(D)) == "2024-12-01"     # the raw rule: pulled back
    assert on["coverage_start"] == "2025-01-07" and on["start"] == "2025-01-07"
    assert on["excluded"] == {"start": "2024-12-01", "end": "2025-01-06"}
    _set("")
    with db.read() as c:
        off = data_window(c, today=D, scope=scope)
    assert off["coverage_start"] == off["start"] == "2024-12-01" and "excluded" not in off


def test_open_hours_ready_follows_the_clamped_window():
    _seed_zero_history()
    ss.update("data_policy", {"window_start_date": "2024-12-01"}, note="tests")
    with db.read() as c:
        assert jobs.open_hours_ready(c, D, lag_days=2, scope_key=SCOPE) is True
        data.load_inputs(c, SCOPE, D, 2)                                       # the same verdict: loads


def test_backfill_start_is_clamped_but_an_explicit_start_is_kept(monkeypatch):
    from app.bq import aux_sources
    calls = []

    def fake(a, b, cfg, source_modified=None, last_day=None):
        calls.append((a, b))
        return {"rows": 0, "last_day": str(b)}

    monkeypatch.setattr(aux_sources, "fetch_open_hours", fake)
    monkeypatch.setattr(aux_sources, "source_modified", lambda cfg: None)
    ss.update("sel2_pipeline", {"enabled": True, "open_hours_history_start": "2024-12-01"}, note="tests")
    pipeline.openhours_backfill(end=date(2025, 1, 10))
    assert calls[0][0] == MARK
    calls.clear()
    pipeline.openhours_backfill(start=date(2024, 12, 1), end=date(2024, 12, 5))      # an explicit request is honoured
    assert calls[0][0] == date(2024, 12, 1)
    calls.clear()
    _set("")
    pipeline.openhours_backfill(end=date(2025, 1, 10))
    assert calls[0][0] == date(2024, 12, 1)
