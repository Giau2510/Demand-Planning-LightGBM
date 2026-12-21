"""1.4.18 fix round B-4 (data-reviewer LE22-B-DREV-1): missing days to the end of the season (T-15), approve refuses hard
failures, approval again after an undo, _end_row merges summary_json, data checks on the learning runs. Unit / integration
with fakes: temporary app.db (conftest), temporary history.sqlite, fake fetch_daily_agg, small synthetic official
workbook; no live data."""
import dataclasses
from datetime import date, datetime

import pytest

from app import db, paths, timeutil
from app.data_checks import run as data_check
from app.holiday import auto, history, job, store
from app.holiday import learn as hl
from app.jobs import scheduler
from app.timeutil import VN_TZ
from test_holiday_auto import _calendar_pe, _store
from test_holiday_job import Usage, _configure, _fetch, api  # noqa: F401  (fixture)
from test_holiday_parallel_export import TODAY as PE_TODAY, _official, learned  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    _configure()
    scheduler._holiday_checked.clear()
    yield
    timeutil.set_now_override(None)


def _summary(run_id):
    with db.read() as c:
        return store.run_summary(c, run_id)


# ------------------------------------------------------------------ 1 T-15: last observed day not loaded yet
def test_t15_last_observed_day_not_loaded_is_missing_and_held_for_recheck(monkeypatch):
    # the synthetic series of test_holiday_job raise a base-check warning on Tet 2025 (not fixed by time): off here, so
    # the only data failure is the day not loaded yet
    @dataclasses.dataclass(frozen=hl.Params.__dataclass_params__.frozen)
    class NoBaseWarning(hl.Params):
        base_check_thr: float = 1e9

    monkeypatch.setattr(hl, "Params", NoBaseWarning)
    t = date(2026, 3, 6)                     # Tet Am 2026 ends 19/02: past from 06/03 (19/02 + 15), k = +14 = 05/03
    timeutil.set_now_override(lambda: datetime(2026, 3, 6, 10, 0, tzinfo=VN_TZ))
    out = job.run_learn(fetch=_fetch(), today=t, trigger="AUTO")    # no D-1 today: data only up to 04/03
    j = _summary(out["run_id"])["job"]
    assert j["data_end"] == "2026-03-04" and j["n_missing_days"] >= 1
    g = _summary(out["run_id"])["gate"]
    assert out["status"] == "HELD" and "du_lieu_day_du" in g["failed"] and g["recheck"] is True
    # a manual run of the same day reads to yesterday: nothing missing
    m = job.run_learn(fetch=_fetch(), today=t)
    assert _summary(m["run_id"])["job"]["n_missing_days"] == 0


# ------------------------------------------------------------------ 2 approve refuses hard failures
def _held(run_id, failed, learned):
    _store(learned, run_id, "CHECKING", job.check_source())
    conn = db.connect()
    try:
        store.set_status(conn, run_id, "HELD", gate={"failed": failed, "ok": False})
    finally:
        conn.close()


# A2 (owner 22/12/2026): cho_duyet_tran is no longer an approvable item (a ceiling change is applied by itself; a record
# of the former item is refused like any unknown failure)
@pytest.mark.parametrize("failed", [["he_so_hop_le"], ["du_lieu_day_du"], ["cho_duyet", "kiem_chung:tat_ca"], ["loi"],
                                    ["cho_duyet_tran"]])
def test_approve_refuses_a_hard_failure(api, learned, failed):
    _calendar_pe()
    _held("HLR-H", failed, learned)
    r = api.post("/api/holiday-effect/approve", json={"confirm": True})
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_APPROVE_REFUSED"
    assert "Cannot approve" in str(r.json())
    with db.read() as c:
        assert c.execute("SELECT status FROM holiday_learn_runs WHERE run_id='HLR-H'").fetchone()[0] == "HELD"


def test_approve_accepts_only_soft_items(api, learned):
    _calendar_pe()
    _held("HLR-S", ["cho_duyet", "tong_ngay_le", "he_so_file_bang_lan_dang_dung"], learned)
    r = api.post("/api/holiday-effect/approve", json={"confirm": True})
    assert r.status_code == 200 and r.json()["approved_run_id"] == "HLR-S"


# ------------------------------------------------------------------ 3 approval again after an undo
def test_first_auto_learning_after_an_undo_waits_for_approval(tmp_path, learned):
    _calendar_pe()
    scope = job.check_source()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-A", "DONE", scope)
    _store(learned, "HLR-B", "DONE", scope)
    conn = db.connect()
    try:
        store.undo_latest(conn, scope)                                  # B undone, A in use again
    finally:
        conn.close()
    _store(learned, "HLR-C", "CHECKING", scope)
    g = auto.run_gate("HLR-C", scope, official=off, work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["cho_duyet"] and g["awaiting_approval"] is True
    assert "hoan tac" in next(x for x in g["items"] if x["name"] == "cho_duyet")["detail"]
    conn = db.connect()
    try:
        assert store.set_status(conn, "HLR-C", "DONE", approve={}) is True
    finally:
        conn.close()
    _store(learned, "HLR-D", "CHECKING", scope)                         # the next one: normal again
    assert auto.run_gate("HLR-D", scope, official=off, work_dir=tmp_path / "gate")["status"] == "DONE"


# ------------------------------------------------------------------ 4 _end_row merges
def test_end_row_keeps_the_stored_summary(learned):
    _store(learned, "HLR-M", "CHECKING", job.check_source())
    before = _summary("HLR-M")
    assert before["types"]
    job._end_row("HLR-M", "FAILED", {"error": "X"})
    after = _summary("HLR-M")
    assert after["types"] == before["types"] and after["job"] == {"error": "X"}


# ------------------------------------------------------------------ 5 data checks (WARN only)
def _checks():
    out = data_check(paths.db_path())
    return out, {x["check"]: x for x in out["checks"]}


def test_data_checks_on_learning_runs_warn_only(learned):
    out, ch = _checks()
    for k in ("holiday_learn_run_status", "holiday_learn_run_stuck", "holiday_factor_rows_have_run",
              "holiday_done_run_has_factors"):
        assert ch[k]["status"] == "OK", k
    _store(learned, "HLR-OK", "DONE", job.check_source())
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key) VALUES "
                  "('HLR-ODD', '2026-01-01T00:00:00+00:00', 'WEIRD', 'BIGQUERY'), "
                  "('HLR-STUCK', '2026-01-01T00:00:00+00:00', 'CHECKING', 'BIGQUERY'), "
                  "('HLR-EMPTY', '2026-01-01T00:00:00+00:00', 'DONE', 'BIGQUERY')")
        c.execute("INSERT INTO holiday_factors(run_id, scope_key, holiday_type, level, fc_id, abc, rel_day, factor, "
                  "base_units, n_series, confidence, in_window) VALUES ('HLR-GONE', 'BIGQUERY', 'T', 'ALL', '', '', 0, "
                  "1.0, 1.0, 1, 'CAO', 1)")
    out, ch = _checks()
    for k in ("holiday_learn_run_status", "holiday_learn_run_stuck", "holiday_factor_rows_have_run",
              "holiday_done_run_has_factors"):
        assert ch[k]["status"] == "WARN" and ch[k]["count"] == 1, k
    assert all(x["status"] != "FAIL" for x in out["checks"] if x["check"].startswith("holiday_"))
