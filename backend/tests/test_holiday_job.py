"""Holiday effect: the learning job HOLIDAY_LEARN (app/holiday/job.py), its API (app/api/holiday_effect_routes.py) and its
place in the runner. Unit / integration with fakes: fake fetch_daily_agg (no BigQuery), temporary app.db (conftest, the
six seeded calendar periods of migration 0014) and a temporary history.sqlite; no live data."""
import json
import sqlite3
from collections import namedtuple
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app import db, timeutil
from app import settings_service as ss
from app.api import heavy_guard as hg
from app.api import held_lines_routes as hlr
from app.bq import connector
from app.holiday import history, job, store
from app.holiday import learn as hl
from app.jobs import runner
from app.messages import AppError
from app.timeutil import VN_TZ

TODAY = date(2026, 12, 19)
MAPPING = {"order_id": {"column": "order_id", "usage": "OPTIONAL"},
           "created_at": {"column": "created_at", "usage": "REQUIRED"},
           "sku_id": {"column": "sku", "usage": "REQUIRED"}, "fc_id": {"column": "warehouse", "usage": "REQUIRED"},
           "order_qty": {"column": "qty", "usage": "REQUIRED"}}
KEYS = [(f"S{i}", fc) for fc in ("FC1", "FC2") for i in range(8)]
Usage = namedtuple("Usage", "total used free")
# holiday days of the seed (migration 0014) that lie in the past on TODAY
HOLIDAYS = [(date(2025, 1, 1), date(2025, 1, 1)), (date(2025, 1, 27), date(2025, 2, 1)),
            (date(2026, 1, 1), date(2026, 1, 1)), (date(2026, 2, 14), date(2026, 2, 19))]


def _qty(d: date, i: int) -> float:
    q = 20.0 + 3 * i + (d.weekday() == 0) * 4
    for s, e in HOLIDAYS:
        if s <= d <= e:
            return q * 0.2                              # closed / low during the holiday
        if s - timedelta(days=6) <= d < s:
            return q * 1.6                              # stocking up before it
    return q


def _fetch(calls=None, empty=False):
    """Fake fetch_daily_agg (same contract as connector.fetch_daily_agg: dry run first, sink of 5-tuples)."""
    def f(start, end, sink=None, dry_run_only=False, ignore_read_floor=False):
        if calls is not None:
            calls.append((str(start), str(end), dry_run_only))
        if dry_run_only:
            return {"estimated_bytes": 3_710_000_000, "cap_bytes": 21_474_836_480}
        rows, d = [], start
        while d <= end and not empty:
            for i, (sku, fc) in enumerate(KEYS):
                rows.append((str(d), fc, sku, _qty(d, i), 1 + i % 3))
            d += timedelta(days=1)
        for i in range(0, len(rows), 5000):
            sink(rows[i:i + 5000])
        return {"rows": len(rows)}
    return f


def _configure(source="BIGQUERY"):
    ss.update("bigquery", {"dataset_id": "sales", "source_table": "orders", "location": "asia-southeast1",
                           "field_mapping": MAPPING, "customer_id_column": "customer"})
    ss.update("general", {"active_source": source})


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    _configure()
    yield
    timeutil.set_now_override(None)


def _runs():
    with db.read() as c:
        return db.rows(c, "SELECT run_id, status, scope_key, summary_json FROM holiday_learn_runs "
                          "ORDER BY started_at, rowid")


def _count(table):
    with db.read() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _daily():
    c = sqlite3.connect(str(history.history_path()))
    try:
        return c.execute("SELECT COUNT(*), SUM(qty), MIN(order_date), MAX(order_date) FROM daily").fetchone()
    finally:
        c.close()


# ------------------------------------------------------------------ plan / ranges (unit)
def test_plan_learns_only_types_with_a_past_period_and_skips_the_others():
    cal = job.read_calendar() + [{"id": 99, "year": 2027, "holiday_type": "Giỗ Tổ", "date_from": "2027-04-16",
                                  "date_to": "2027-04-16"}]
    pl = job.plan(cal, TODAY)
    assert sorted(pl["learn"]) == ["Tết Dương lịch", "Tết Âm lịch"]
    assert [s for s, _n, _e in pl["learn"]["Tết Âm lịch"]] == [date(2025, 1, 27), date(2026, 2, 14)]
    assert pl["skipped"] == {"Giỗ Tổ": job.SKIP_NO_PAST}
    # 2026-02-19 + 15 days = 2026-03-06: past from that day on, not the day before
    assert [s for s, *_ in job.plan(cal, date(2026, 3, 5))["learn"]["Tết Âm lịch"]] == [date(2025, 1, 27)]
    assert len(job.plan(cal, date(2026, 3, 6))["learn"]["Tết Âm lịch"]) == 2


def test_seasons_and_first_missing():
    p = hl.Params()
    per = [(date(2025, 1, 1), 1, date(2025, 1, 1)), (date(2025, 1, 27), 6, date(2025, 2, 1)),
           (date(2026, 2, 14), 6, date(2026, 2, 19))]
    assert job.seasons(per, p) == [(date(2024, 11, 2), date(2025, 2, 15)), (date(2025, 12, 16), date(2026, 3, 5))]
    r = [(date(2025, 1, 1), date(2025, 3, 1)), (date(2025, 3, 2), date(2025, 6, 1))]
    assert job.first_missing(date(2025, 1, 1), date(2025, 6, 1), r) is None
    assert job.first_missing(date(2024, 12, 1), date(2025, 6, 1), r) == date(2024, 12, 1)
    assert job.first_missing(date(2025, 1, 1), date(2025, 7, 1), r) == date(2025, 6, 2)
    assert job.first_missing(date(2025, 1, 1), date(2025, 7, 1), []) == date(2025, 1, 1)


# ------------------------------------------------------------------ the job (integration with fakes)
def test_job_loads_learns_and_writes_a_done_run():
    calls = []
    out = job.run_learn(fetch=_fetch(calls), today=TODAY)
    assert out["status"] == "DONE"
    assert [c[2] for c in calls] == [True, False]                       # one dry run, ONE query
    assert calls[1][:2] == ("2024-11-02", "2026-12-18")                 # earliest past start - 60 .. yesterday
    runs = _runs()
    assert [(r["status"], r["scope_key"]) for r in runs] == [("DONE", out["scope_key"])]
    assert out["scope_key"] != "" and out["scope_key"] == job.check_source()
    s = json.loads(runs[0]["summary_json"])
    assert sorted(t["holiday_type"] for t in s["types"]) == ["Tết Dương lịch", "Tết Âm lịch"]
    j = s["job"]
    assert j["load"]["rows"] == len(KEYS) * ((date(2026, 12, 18) - date(2024, 11, 2)).days + 1)
    assert j["load"]["estimated_bytes"] == 3_710_000_000
    assert set(j["steps_s"]) >= {"history", "matrix", "learn", "store", "total"}
    assert "memory" in j and j["skipped_types"] == {}
    assert all(t["window"] is not None for t in j["types"])            # a clear effect: a window per type
    assert all(t["n_sku_own"] + t["n_sku_group"] == len(KEYS) for t in j["types"])
    assert _count("holiday_factors") > 0
    assert _count("holiday_sku_multipliers") > 0
    # stored factors read back = learned (store round trip)
    lts = store.read_learned(db.connect(), runs[0]["run_id"])
    assert sorted(lt.holiday_type for lt in lts) == ["Tết Dương lịch", "Tết Âm lịch"]
    tam = next(lt for lt in lts if lt.holiday_type == "Tết Âm lịch")
    assert tam.years == [2025, 2026]
    during = tam.group_factors[(tam.group_factors["level"] == "ALL") & (tam.group_factors["rel_day"] == 2)]
    assert float(during["applied_factor"].iloc[0]) < 0.5                # the low holiday days are learned


def test_second_run_reads_nothing_again():
    job.run_learn(fetch=_fetch(), today=TODAY)
    before = _daily()
    calls = []
    out = job.run_learn(fetch=_fetch(calls), today=TODAY)
    assert out["status"] == "DONE" and calls == []                      # fetch called 0 times
    assert _daily() == before
    assert [r["status"] for r in _runs()] == ["DONE", "DONE"]
    assert json.loads(_runs()[1]["summary_json"])["job"]["load"] is None


def test_a_later_run_reads_only_the_new_days():
    job.run_learn(fetch=_fetch(), today=TODAY)
    with db.tx() as c:                                                  # a new past holiday after the cached days
        c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, updated_at) "
                  "VALUES (2027, 'Giỗ Tổ', '2027-04-16', '2027-04-16', '', '2026-12-19', '2026-12-19')")
    calls = []
    job.run_learn(fetch=_fetch(calls), today=date(2027, 5, 10))
    assert [c for c in calls if not c[2]] == [("2026-12-19", "2027-05-09", False)]


def test_season_matrices_give_the_same_factors_as_one_matrix_over_the_whole_range():
    out = job.run_learn(fetch=_fetch(), today=TODAY)
    lts = {lt.holiday_type: lt for lt in store.read_learned(db.connect(), out["run_id"])}
    df = history.read_frame()
    M = hl.build_matrix(df, df["date"].min(), df["date"].max())
    cal = job.read_calendar()
    ex = hl.excluded_days(store.calendar_tuples(cal), hl.Params())
    for t, per in job.plan(cal, TODAY)["learn"].items():
        one = hl.learn_type([hl.observe_holiday(M, t, S, n, ex) for S, n, _e in per])
        a = one.group_factors.sort_values(["level", "fc_id", "abc", "rel_day"], na_position="first").reset_index(drop=True)
        b = lts[t].group_factors.sort_values(["level", "fc_id", "abc", "rel_day"], na_position="first").reset_index(drop=True)
        assert np.allclose(a["applied_factor"].to_numpy(float), b["applied_factor"].to_numpy(float))
        assert one.window == lts[t].window


def test_empty_source_answer_fails_and_leaves_the_history_unchanged():
    job.run_learn(fetch=_fetch(), today=TODAY)
    before = _daily()
    with pytest.raises(AppError) as e:
        job.run_learn(fetch=_fetch(empty=True), today=date(2027, 1, 30))   # Tết DL 2027 past: new days needed
    assert e.value.code == "HOLIDAY_HISTORY_EMPTY"
    assert _daily() == before
    runs = _runs()
    assert [r["status"] for r in runs] == ["DONE", "FAILED"]
    assert json.loads(runs[1]["summary_json"])["job"]["error"] == "HOLIDAY_HISTORY_EMPTY"
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM holiday_factors WHERE run_id=?", (runs[1]["run_id"],)).fetchone()[0] == 0


def test_first_run_with_an_empty_source_fails_without_learning():
    with pytest.raises(AppError) as e:
        job.run_learn(fetch=_fetch(empty=True), today=TODAY)
    assert e.value.code == "HOLIDAY_HISTORY_EMPTY"
    assert [r["status"] for r in _runs()] == ["FAILED"]
    assert _count("holiday_factors") == 0 and _count("holiday_sku_multipliers") == 0


def test_type_without_a_past_period_is_skipped():
    with db.tx() as c:
        c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, updated_at) "
                  "VALUES (2027, 'Giỗ Tổ', '2027-04-16', '2027-04-16', '', '2026-12-19', '2026-12-19')")
    out = job.run_learn(fetch=_fetch(), today=TODAY)
    assert out["skipped_types"] == {"Giỗ Tổ": "CHUA_CO_KY_QUA_KHU"}
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM holiday_factors WHERE holiday_type='Giỗ Tổ'").fetchone()[0] == 0


def test_no_past_period_at_all_is_skipped_without_reading():
    calls = []
    out = job.run_learn(fetch=_fetch(calls), today=date(2024, 12, 1))
    assert out["status"] == "SKIPPED" and out["reason_code"] == "HOLIDAY_NO_PAST_PERIOD"
    assert calls == [] and [r["status"] for r in _runs()] == ["SKIPPED"]


def test_other_sources_are_refused_before_anything_is_written():
    for src in ("DEMO", "MANUAL_IMPORT"):
        _configure(src)
        calls = []
        with pytest.raises(AppError) as e:
            job.run_learn(fetch=_fetch(calls), today=TODAY)
        assert e.value.code == "HOLIDAY_SOURCE_NOT_SUPPORTED" and calls == []
    assert _runs() == []


def test_running_row_of_a_killed_process_is_closed_failed():
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key) VALUES ('HLR-OLD', "
                  "'2026-12-18T00:00:00+00:00', 'RUNNING', 'x')")
    job.run_learn(fetch=_fetch(), today=TODAY)
    st = {r["run_id"]: r["status"] for r in _runs()}
    assert st["HLR-OLD"] == "FAILED" and list(st.values()).count("DONE") == 1


# ------------------------------------------------------------------ runner
def test_runner_holiday_learn_is_a_manual_heavy_job():
    assert "HOLIDAY_LEARN" in runner.JOB_TYPES and "HOLIDAY_LEARN" in runner.HEAVY_TYPES
    assert runner.is_heavy("HOLIDAY_LEARN") and "HOLIDAY_LEARN" not in runner.FLOW_FLAG
    assert runner.is_manual_heavy_key("HOLIDAY_LEARN", "HOLIDAY_LEARN:MANUAL:ab12")
    assert "HOLIDAY_LEARN" in runner._handlers()
    assert "HOLIDAY_LEARN" in hg.HEAVY_TYPES                            # the heavy-button gate counts it too


def test_runner_never_runs_it_next_to_another_heavy_job():
    with runner._live_lock:                                             # a SEL2 training thread alive
        runner._live["JOB-X"] = ("CANDIDATE_TRAIN", True, _Alive())
    try:
        assert "CANDIDATE_TRAIN" in (runner._busy_reason("HOLIDAY_LEARN", True) or "")
        with runner._live_lock:
            runner._live["JOB-X"] = ("HOLIDAY_LEARN", True, _Alive())
        assert "HOLIDAY_LEARN" in (runner._busy_reason("CANDIDATE_TRAIN", True) or "")
        assert "HOLIDAY_LEARN" in (runner._busy_reason("FORECAST_REFRESH", True) or "")
        key = "HOLIDAY_LEARN:MANUAL:busy01"
        r = runner.execute("HOLIDAY_LEARN", key, "MANUAL", None, {})
        assert r["note"] == "LOCKED"
        with db.read() as c:
            row = db.one(c, "SELECT status, reason_code FROM job_runs WHERE idempotency_key=?", (key,))
        assert row["status"] == "SKIPPED"                               # manual: never left waiting for a retry
        assert _runs() == []
    finally:
        with runner._live_lock:
            runner._live.pop("JOB-X", None)


class _Alive:
    def is_alive(self):
        return True


# ------------------------------------------------------------------ API
@pytest.fixture
def api(client, monkeypatch, tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    for k in (*hlr.LOCK_ENV, hlr.RUN_DIR_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(hlr.RUN_DIR_ENV, str(run))
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 8000.0, "free_commit_mb": 20000.0})
    monkeypatch.setattr(connector, "fetch_daily_agg", _fetch())
    return client


def test_api_learn_needs_confirm(api):
    r = api.post("/api/holiday-effect/learn", json={})
    assert r.status_code == 422 and r.json()["code"] == "CONFIRMATION_REQUIRED"
    assert api.post("/api/holiday-effect/learn", json={"confirm": False}).status_code == 422
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM job_runs WHERE job_type='HOLIDAY_LEARN'").fetchone()[0] == 0


def test_api_learn_needs_the_client_header(api):
    from fastapi.testclient import TestClient
    from app.main import create_app
    with TestClient(create_app()) as bare:
        assert bare.post("/api/holiday-effect/learn", json={"confirm": True}).status_code == 403


def test_api_learn_refused_by_the_heavy_guard(api, monkeypatch):
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 500.0, "free_commit_mb": 20000.0})
    r = api.post("/api/holiday-effect/learn", json={"confirm": True})
    assert r.status_code == 409 and r.json()["code"] == "LOW_FREE_RAM"
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 1, 0, tzinfo=VN_TZ))
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 8000.0, "free_commit_mb": 20000.0})
    r = api.post("/api/holiday-effect/learn", json={"confirm": True})
    assert r.status_code == 409 and r.json()["code"] == "FORBIDDEN_WINDOW"
    with db.read() as c:
        assert c.execute("SELECT COUNT(*) FROM job_runs WHERE job_type='HOLIDAY_LEARN'").fetchone()[0] == 0


def test_api_learn_refuses_another_source(api):
    _configure("DEMO")
    r = api.post("/api/holiday-effect/learn", json={"confirm": True})
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_SOURCE_NOT_SUPPORTED"


def test_api_learn_runs_the_job_then_status_and_factors(api):
    st = api.get("/api/holiday-effect/status").json()
    assert st["last_run"] is None and st["types"] == [] and st["history"] is None and st["running"] is False
    assert st["applied_to_forecast"] is True                    # = holiday_effect.enabled (ON by default since 1.4.17)
    ss.update("holiday_effect", {"enabled": False}, note="tests: switch off")
    assert api.get("/api/holiday-effect/status").json()["applied_to_forecast"] is False
    ss.update("holiday_effect", {"enabled": True}, note="tests: switch on")
    r = api.post("/api/holiday-effect/learn", json={"confirm": True})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["job_id"] and body["already_active"] is False and body["applied_to_forecast"] is True
    with db.read() as c:
        row = db.one(c, "SELECT status, trigger FROM job_runs WHERE id=?", (body["job_id"],))
    assert row == {"status": "SUCCEEDED", "trigger": "MANUAL"}
    st = api.get("/api/holiday-effect/status").json()
    assert st["last_run"]["status"] == "DONE" and st["running"] is False
    assert st["last_run"]["summary"]["load"]["rows"] > 0
    assert st["history"]["min_date"] == "2024-11-02" and st["history"]["max_date"] == "2026-12-18"
    types = {t["holiday_type"]: t for t in st["types"]}
    assert set(types) == {"Tết Dương lịch", "Tết Âm lịch"}
    t = types["Tết Âm lịch"]
    assert t["years"] == [2025, 2026] and len(t["window"]) == 2 and t["confidence_levels"]
    assert t["n_sku_own"] + t["n_sku_group"] == len(KEYS)
    f = api.get("/api/holiday-effect/factors", params={"holiday_type": "Tết Âm lịch", "level": "FC", "limit": 5}).json()
    assert f["run_id"] == st["learned_run_id"] and len(f["items"]) == 5 and f["total"] > 5
    assert {x["level"] for x in f["items"]} == {"FC"} and {x["holiday_type"] for x in f["items"]} == {"Tết Âm lịch"}
    assert api.get("/api/holiday-effect/factors", params={"level": "XX"}).status_code == 422
    assert api.get("/api/holiday-effect/factors", params={"limit": 0}).status_code == 422


def test_api_failed_job_is_recorded(api, monkeypatch):
    monkeypatch.setattr(connector, "fetch_daily_agg", _fetch(empty=True))
    r = api.post("/api/holiday-effect/learn", json={"confirm": True})
    assert r.status_code == 202
    with db.read() as c:
        row = db.one(c, "SELECT status, reason_code FROM job_runs WHERE id=?", (r.json()["job_id"],))
    assert row == {"status": "FAILED", "reason_code": "HOLIDAY_HISTORY_EMPTY"}
    st = api.get("/api/holiday-effect/status").json()
    assert st["last_run"]["status"] == "FAILED" and st["last_run"]["summary"]["error"] == "HOLIDAY_HISTORY_EMPTY"
    assert st["types"] == []


# ------------------------------------------------------------------ LE-R3 fixes
def test_running_row_and_done_run_swap_in_one_transaction():
    out = job.run_learn(fetch=_fetch(), today=TODAY)
    lts = store.read_learned(db.connect(), out["run_id"])
    with db.tx() as c:                    # a RUNNING row + a factor row that makes the insert fail half way
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key) VALUES ('HLR-X', "
                  "'2026-12-19T03:00:00+00:00', 'RUNNING', ?)", (out["scope_key"],))
        r = db.one(c, "SELECT * FROM holiday_factors WHERE run_id=? LIMIT 1", (out["run_id"],))
        c.execute("INSERT INTO holiday_factors(run_id, scope_key, holiday_type, level, fc_id, abc, rel_day, factor) "
                  "VALUES ('HLR-X', ?, ?, ?, ?, ?, ?, 1.0)",
                  (out["scope_key"], r["holiday_type"], r["level"], r["fc_id"], r["abc"], r["rel_day"]))
    conn = db.connect()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            store.write_learned(conn, "HLR-X", out["scope_key"], lts, job.read_calendar(), {}, replace_running=True)
    finally:
        conn.close()
    st = {r["run_id"]: r["status"] for r in _runs()}
    assert st["HLR-X"] == "RUNNING"                                    # rolled back: the RUNNING row is still there
    with db.tx() as c:
        c.execute("DELETE FROM holiday_factors WHERE run_id='HLR-X'")
    conn = db.connect()
    try:
        store.write_learned(conn, "HLR-X", out["scope_key"], lts, job.read_calendar(), {}, replace_running=True)
    finally:
        conn.close()
    with db.read() as c:
        assert [r["status"] for r in db.rows(c, "SELECT status FROM holiday_learn_runs WHERE run_id='HLR-X'")] \
            == ["DONE"]


def test_failed_store_leaves_the_run_failed_not_missing(monkeypatch):
    real = store.write_learned

    def boom(conn, run_id, *a, **kw):
        assert kw.get("replace_running") is True
        raise RuntimeError("disk full")
    monkeypatch.setattr(store, "write_learned", boom)
    with pytest.raises(RuntimeError):
        job.run_learn(fetch=_fetch(), today=TODAY)
    runs = _runs()
    assert [r["status"] for r in runs] == ["FAILED"]
    assert json.loads(runs[0]["summary_json"])["job"]["error"] == "RuntimeError"
    assert real is not boom


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_write_learned_refuses_a_multiplier_that_is_not_finite(bad):
    out = job.run_learn(fetch=_fetch(), today=TODAY)
    lts = store.read_learned(db.connect(), out["run_id"])
    lt = next(x for x in lts if len(x.sku_multipliers))
    lt.sku_multipliers.loc[lt.sku_multipliers.index[0], "multiplier"] = bad
    n = _count("holiday_learn_runs")
    conn = db.connect()
    try:
        with pytest.raises(ValueError, match="multiplier"):
            store.write_learned(conn, "HLR-BAD", out["scope_key"], lts, job.read_calendar(), {})
    finally:
        conn.close()
    assert _count("holiday_learn_runs") == n


def test_from_csv_dir_refuses_a_multiplier_that_is_not_finite(tmp_path):
    out = job.run_learn(fetch=_fetch(), today=TODAY)
    lts = store.read_learned(db.connect(), out["run_id"])
    store.to_csv_dir(lts, tmp_path / "f")
    assert len(store.from_csv_dir(tmp_path / "f")) == len(lts)
    sm = pd.read_csv(tmp_path / "f" / store.SKU_FILE, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    sm.loc[0, "multiplier"] = "inf"
    sm.to_csv(tmp_path / "f" / store.SKU_FILE, index=False, encoding="utf-8-sig")
    with pytest.raises(ValueError, match="multiplier"):
        store.from_csv_dir(tmp_path / "f")


def test_progress_stages_and_own_timeout():
    from app.jobs import progress
    assert progress.STAGES["HOLIDAY_LEARN"] == ["QUEUED", "STARTED", "SYNCING", "PREPARING_DATA", "TRAINING",
                                                "PUBLISHING", "DONE"]
    sched = ss.get("schedule")
    assert runner.job_timeout("HOLIDAY_LEARN", sched) == 4 * 3600
    ss.update("schedule", {"timeout_seconds": 900}, note="tests")
    sched = ss.get("schedule")
    assert runner.job_timeout("HOLIDAY_LEARN", sched) == 4 * 3600
    assert runner.job_timeout("D1_SYNC", sched) == 900 and runner.job_timeout("FORECAST_EXPORT", sched) == 900
