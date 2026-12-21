"""1.4.18 fix round B-3 (reviewer LE22-B-REV-1): night slot never blocks the whole day, missing days = days outside the
OK loads (a closed holiday day is not missing; absent count fails closed), automatic ceiling for a run of 1.4.17, a gate
error is learned again. Unit / integration with fakes: temporary app.db (conftest), temporary history.sqlite, fake
fetch_daily_agg, small synthetic official workbook; no live data."""
import json
from datetime import date, datetime, timedelta

import pytest

from app import db, timeutil
from app import settings_service as ss
from app.holiday import auto, history, job, store
from app.jobs import scheduler
from app.timeutil import VN_TZ
from test_holiday_auto import _calendar_pe, _excel_today, _plan, _ref_run, _store
from test_holiday_job import KEYS, TODAY, Usage, _configure, _qty
from test_holiday_parallel_export import TODAY as PE_TODAY, _official, learned  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    _configure()
    scheduler._holiday_checked.clear()
    yield
    scheduler._holiday_checked.clear()
    timeutil.set_now_override(None)


# ------------------------------------------------------------------ 1 night slot
@pytest.mark.parametrize("poll", ["01:00", "05:00"])
def test_night_slot_never_blocks_the_whole_day(monkeypatch, poll):
    ss.update("schedule", {"d1_signal_poll_start": poll}, note="tests")
    monkeypatch.setattr(scheduler, "_catchup_retry_guards", lambda now, conn: True)
    _excel_today()
    early = datetime(2026, 12, 19, 4, 30, tzinfo=VN_TZ)
    a = _plan(early)
    if poll == "05:00":                     # 30 min to the D-1 poll: not now, but not for the whole day
        assert a == [] and scheduler._holiday_checked["final"] is False
        assert len(_plan(early + timedelta(hours=5, minutes=1))) == 1         # 09:31: 14 h to 23:45
    else:                                   # next night slot 23:45: room enough
        assert len(a) == 1
    scheduler._holiday_checked.clear()
    assert _plan(datetime(2026, 12, 19, 22, 0, tzinfo=VN_TZ)) == []          # 1 h 45 to 23:45
    assert scheduler._holiday_checked["final"] is False


# ------------------------------------------------------------------ 2 missing days
def _fetch_closed(closed=(), skip=()):
    """Fake fetch_daily_agg: no row at all on the `closed` days (every warehouse shut) - the load still covers them;
    `skip` = days outside the answer are simply not part of any load (range split by the test)."""
    def f(start, end, sink=None, dry_run_only=False, ignore_read_floor=False):
        if dry_run_only:
            return {"estimated_bytes": 1_000_000, "cap_bytes": 21_474_836_480}
        rows, d = [], start
        while d <= end:
            if d not in closed:
                rows += [(str(d), fc, sku, _qty(d, i), 1) for i, (sku, fc) in enumerate(KEYS)]
            d += timedelta(days=1)
        sink(rows)
        return {"rows": len(rows)}
    return f


def test_uncovered_days():
    r = [(date(2025, 1, 1), date(2025, 1, 10)), (date(2025, 1, 15), date(2025, 1, 20))]
    assert job.uncovered_days(date(2025, 1, 1), date(2025, 1, 20), r) == 4
    assert job.uncovered_days(date(2025, 1, 1), date(2025, 1, 10), r) == 0


def test_closed_tet_days_inside_ok_loads_are_not_missing():
    closed = {date(2026, 2, 16), date(2026, 2, 17)}                          # Tet 2026: no order at all
    out = job.run_learn(fetch=_fetch_closed(closed), today=TODAY)
    with db.read() as c:
        j = store.run_summary(c, out["run_id"])["job"]
    assert j["n_missing_days"] == 0 and j["n_days_no_rows"] >= 2


def test_days_never_loaded_are_missing(monkeypatch):
    out = job.run_learn(fetch=_fetch_closed(), today=TODAY)                  # everything loaded once
    hp = history.history_path()
    import sqlite3
    c = sqlite3.connect(str(hp))
    try:                                                                       # one month of the loads "forgotten"
        c.execute("UPDATE loads SET range_end='2025-01-10'")
        c.execute("INSERT INTO loads(started_at, finished_at, range_start, range_end, status) VALUES "
                  "('x', 'x', '2025-01-21', '2026-12-18', 'OK')")
        c.commit()
    finally:
        c.close()
    monkeypatch.setattr(job, "first_missing", lambda *a, **k: None)          # do not load the gap again
    out = job.run_learn(fetch=_fetch_closed(), today=TODAY)
    with db.read() as c:
        assert store.run_summary(c, out["run_id"])["job"]["n_missing_days"] == 10


def test_gate_fails_closed_without_the_missing_day_count(tmp_path, learned):
    _calendar_pe()
    scope = job.check_source()
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE", scope)
    conn = db.connect()
    try:
        store.write_learned(conn, "HLR-NEW", scope, [learned], [], {}, status="CHECKING")      # no job summary
    finally:
        conn.close()
    g = auto.run_gate("HLR-NEW", scope, official=off, work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["du_lieu_day_du"]
    _store(learned, "HLR-NEW2", "CHECKING", scope)                                            # count 0: passes
    assert auto.run_gate("HLR-NEW2", scope, official=off, work_dir=tmp_path / "gate")["status"] == "DONE"


# ------------------------------------------------------------------ 4 automatic ceiling for a 1.4.17 run
def test_reference_without_a_ceiling_is_due_once_in_auto_mode():
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, finished_at, status, scope_key, params_json, "
                  "summary_json, calendar_json) VALUES ('HLR-1417', '2026-12-19T01:00:00+00:00', "
                  "'2026-12-19T01:00:00+00:00', 'DONE', ?, ?, ?, ?)",
                  (job.check_source(), json.dumps({"today": "2026-12-19"}),
                   json.dumps({"types": [{"holiday_type": t, "window": [-3, 1], "diagnostics": {}}
                                         for t in ("Tết Dương lịch", "Tết Âm lịch")]}),
                   json.dumps(store.calendar_dicts(job.read_calendar()), ensure_ascii=False)))
    with db.read() as c:
        d = auto.due(c, TODAY, scope=job.check_source())
    assert [x["reasons"] for x in d["due"]] == [["TRAN_CHUA_TINH"]]
    ss.update("holiday_effect", {"max_increase_mode": "fixed"}, note="tests")
    with db.read() as c:
        assert auto.due(c, TODAY, scope=job.check_source())["due"] == []        # fixed mode: nothing to compute
    ss.update("holiday_effect", {"max_increase_mode": "auto"}, note="tests")
    _ref_run(run_id="HLR-NEW", status="HELD", started="2026-12-19T02:00:00+00:00")    # learned with a ceiling
    with db.read() as c:
        assert auto.due(c, TODAY, scope=job.check_source())["due"] == []        # never again


# ------------------------------------------------------------------ 5 gate error
def test_gate_error_is_held_and_learned_again(tmp_path, learned, monkeypatch):
    _calendar_pe()
    scope = job.check_source()
    _store(learned, "HLR-OLD", "DONE", scope)
    _store(learned, "HLR-NEW", "CHECKING", scope)
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 10 * 1024 ** 3))   # below 37 GB
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    g = auto.run_gate("HLR-NEW", scope, official=off, work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["loi"] and g["recheck"] is True
    assert "HOLIDAY_HISTORY_DISK_SPACE" in g["items"][0]["detail"]
    with db.read() as c:
        assert auto.reference_run(c, scope)["run_id"] == "HLR-OLD"
