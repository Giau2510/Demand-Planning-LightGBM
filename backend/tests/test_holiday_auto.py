"""1.4.18: automatic holiday learning (app/holiday/auto.py): due rule, scheduler action, safety gate (DONE / HELD),
run history + undo, force re-read (Q7). Unit / integration with fakes: temporary app.db (conftest, the seeded calendar of
migration 0014), temporary history.sqlite, fake fetch_daily_agg (no BigQuery), small synthetic official workbook; no live
data."""
import json
from datetime import date, datetime

import numpy as np
import pytest

from app import db, timeutil
from app import settings_service as ss
from app.holiday import auto, history, job, store
from app.jobs import runner, scheduler
from app.timeutil import VN_TZ
from test_holiday_job import TODAY, Usage, _configure, _fetch, api  # noqa: F401  (fixture)
from test_holiday_parallel_export import CALENDAR, TODAY as PE_TODAY, _official, learned  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)      # the RAM stop of AUTO runs never depends on the machine
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    _configure()
    scheduler._holiday_checked.clear()
    yield
    scheduler._holiday_checked.clear()
    timeutil.set_now_override(None)


def _ref_run(run_id="HLR-REF", status="DONE", today="2026-12-19", types=("Tết Dương lịch", "Tết Âm lịch"),
             started="2026-12-19T01:00:00+00:00"):
    """A stored reference run (summary / calendar only: the due rule never reads its factors)."""
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, finished_at, status, scope_key, params_json, "
                  "summary_json, calendar_json) VALUES (?,?,?,?,?,?,?,?)",
                  (run_id, started, started, status, job.check_source(), json.dumps({"today": today}),
                   json.dumps({"types": [{"holiday_type": t, "window": [-3, 1], "diagnostics": {}} for t in types],
                               "ceiling": {"mode": "auto", "types": {}}}),
                   json.dumps(store.calendar_dicts(job.read_calendar()), ensure_ascii=False)))


def _due(today=TODAY, **kw):
    with db.read() as c:
        return auto.due(c, today, scope=job.check_source(), **kw)


# ------------------------------------------------------------------ due rule (unit, temporary DB)
def test_upcoming_within_n_days_and_disabled_types():
    cal = job.read_calendar()
    assert [u["holiday_type"] for u in auto.upcoming(cal, TODAY, 31)] == ["Tết Dương lịch"]       # 2027-01-01: 13 d
    assert [u["date_from"] for u in auto.upcoming(cal, TODAY, 47)] == ["2027-01-01", "2027-02-04"]
    assert auto.upcoming(cal, TODAY, 12) == []
    assert auto.upcoming(cal, TODAY, 31, "tết dương lịch") == []                               # disabled type
    assert [u["date_from"] for u in auto.upcoming(cal, date(2027, 1, 1), 1)] == ["2027-01-01"]  # started, not ended


def test_due_when_never_learned_then_not_again_for_the_same_state():
    d = _due()
    assert [(x["holiday_type"], x["reasons"]) for x in d["due"]] == [("Tết Dương lịch", ["CHUA_HOC"])]
    assert d["signature"] and auto.job_key(TODAY, d["signature"]).startswith("HOLIDAY_LEARN:AUTO:2026-12-19:")
    _ref_run()
    assert _due()["due"] == []                                                # source + calendar unchanged
    with db.tx() as c:                                                        # HELD / UNDONE count as seen as well
        c.execute("UPDATE holiday_learn_runs SET status='HELD'")
    assert _due()["due"] == []


def test_due_when_the_calendar_changed_or_a_new_period_became_past():
    _ref_run()
    with db.tx() as c:
        c.execute("UPDATE holiday_calendar SET date_to='2026-01-02' WHERE date_from='2026-01-01'")
    d = _due()
    assert [x["reasons"] for x in d["due"]] == [["KY_QUA_KHU_DOI"]]
    sig1 = d["signature"]
    with db.tx() as c:
        c.execute("UPDATE holiday_calendar SET date_to='2026-01-03' WHERE date_from='2026-01-01'")
    assert _due()["signature"] != sig1                                        # another state, another job key
    # a reference learned long ago: a period that became past since then is a change too
    with db.tx() as c:
        c.execute("DELETE FROM holiday_learn_runs")
        c.execute("UPDATE holiday_calendar SET date_to='2026-01-01' WHERE date_from='2026-01-01'")
    _ref_run(today="2025-06-01")
    assert [x["reasons"] for x in _due()["due"]] == [["KY_QUA_KHU_DOI"]]


def test_type_without_a_past_period_is_flagged_x1_not_due():
    with db.tx() as c:
        c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, updated_at) "
                  "VALUES (2027, 'Giỗ Tổ', '2027-01-05', '2027-01-05', '', '', '')")
    d = _due()
    assert d["no_data"] == ["Giỗ Tổ"] and [x["holiday_type"] for x in d["due"]] == ["Tết Dương lịch"]
    with db.read() as c:
        info = auto.status_info(c, TODAY, job.check_source())
    g = next(u for u in info["upcoming"] if u["holiday_type"] == "Giỗ Tổ")
    assert g["no_learned_data"] is True and g["factor_note"] == "x1.0" and info["enabled"] is True


def test_source_reload_after_the_reference_is_a_change(tmp_path):
    _ref_run(started="2026-12-19T01:00:00+00:00")
    history.load_range(date(2025, 12, 1), date(2025, 12, 31), fetch=_fetch())    # OK load finished "now" (later)
    assert [x["reasons"] for x in _due()["due"]] == [["NGUON_DOI"]]


# ------------------------------------------------------------------ scheduler action (integration with fakes)
def _excel_today(day="2026-12-19"):
    with db.tx() as c:
        c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES (?,?,1,'x.xlsx',?)",
                  (f"EXP-{day}", day, timeutil.now_iso()))


def _plan(now, existing=None, source="BIGQUERY"):
    actions = []
    with db.read() as c:
        scheduler._plan_holiday_auto(now, c, existing or {}, actions, source)
    return actions


def test_scheduler_plans_one_job_per_day_and_state(monkeypatch):
    monkeypatch.setattr(scheduler, "_catchup_retry_guards", lambda now, conn: True)
    now = datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ)
    assert _plan(datetime(2026, 12, 19, 3, 59, tzinfo=VN_TZ)) == []                     # before 04:00
    assert _plan(now) == []                                                              # today's Excel first (K4)
    scheduler._holiday_checked.clear()
    _excel_today()
    a = _plan(now)
    assert len(a) == 1 and a[0]["job_type"] == "HOLIDAY_LEARN" and a[0]["params"]["trigger"] == "AUTO"
    assert a[0]["key"].startswith("HOLIDAY_LEARN:AUTO:2026-12-19:")
    assert _plan(now) == []                                                              # checked today
    scheduler._holiday_checked.clear()
    assert _plan(now, {a[0]["key"]: {"status": "FAILED"}}) == []                         # tried today: never a loop
    scheduler._holiday_checked.clear()
    assert _plan(now, source="DEMO") == []
    ss.update("holiday_effect", {"auto_learn_enabled": False}, note="tests")
    scheduler._holiday_checked.clear()
    assert _plan(now) == []


def test_scheduler_waits_for_guards_and_rechecks_after_a_calendar_change(monkeypatch):
    ok = {"v": False}
    monkeypatch.setattr(scheduler, "_catchup_retry_guards", lambda now, conn: ok["v"])
    _excel_today()
    now = datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ)
    assert _plan(now) == []                                                              # blocked: not final
    ok["v"] = True
    assert _plan(now) == []                                                              # recheck after 30 min only
    assert len(_plan(datetime(2026, 12, 19, 10, 31, tzinfo=VN_TZ))) == 1
    _ref_run()
    assert _plan(datetime(2026, 12, 19, 10, 32, tzinfo=VN_TZ)) == []
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 33, 30, tzinfo=VN_TZ))
    with db.tx() as c:
        c.execute("UPDATE holiday_calendar SET date_to='2026-01-02' WHERE date_from='2026-01-01'")
    auto.request("CALENDAR_UPDATE")                                                      # marker -> checked at once
    assert len(_plan(datetime(2026, 12, 19, 10, 34, tzinfo=VN_TZ))) == 1
    assert _plan(datetime(2026, 12, 19, 10, 35, tzinfo=VN_TZ),
                 {"HOLIDAY_LEARN:MANUAL:x": {"status": "RUNNING"}}) == []


def test_auto_key_is_never_retried():
    assert runner.is_manual_heavy_key("HOLIDAY_LEARN", "HOLIDAY_LEARN:AUTO:2026-12-19:abc")
    assert not runner.is_manual_heavy_key("D1_SYNC", "D1_SYNC:AUTO:x")


# ------------------------------------------------------------------ the job with trigger AUTO + gate
def _status(run_id):
    with db.read() as c:
        return c.execute("SELECT status FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()[0]


def test_auto_run_without_an_excel_is_held_and_the_manual_run_stays_active():
    m = job.run_learn(fetch=_fetch(), today=TODAY)
    assert m["status"] == "DONE" and m["trigger"] == "MANUAL" and m["ceiling"]
    a = job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
    assert a["status"] == "HELD" and a["reason_code"] == "HOLIDAY_LEARN_HELD" and "file_excel" in a["gate"]["failed"]
    with db.read() as c:
        assert store.latest_run(c, m["scope_key"])["run_id"] == m["run_id"]
        s = store.run_summary(c, a["run_id"])
        assert s["trigger"] == "AUTO" and s["gate"]["status"] == "HELD" and s["ceiling"]["types"]
        assert c.execute("SELECT COUNT(*) FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()[0] == 1
        info = auto.status_info(c, TODAY, m["scope_key"])
    assert info["held_warning"] is True and info["held_run"]["run_id"] == a["run_id"]
    # A2: held on what time fixes (no Excel yet: learned again later), not a hold the owner can approve
    assert info["awaiting_approval"] is False and info["held_run"]["auto_applied"] is False
    rv = auto.runs_view()
    assert [x["status"] for x in rv["items"]] == ["HELD", "DONE"] and rv["active_run_id"] == m["run_id"]
    assert rv["items"][0]["trigger"] == "AUTO" and rv["items"][1]["active"] is True


def test_checking_row_of_a_killed_process_is_closed_failed():
    a = job.run_learn(fetch=_fetch(), today=TODAY)
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='CHECKING' WHERE run_id=?", (a["run_id"],))
    job.run_learn(fetch=_fetch(), today=TODAY)
    assert _status(a["run_id"]) == "FAILED"


def _calendar_pe():
    with db.tx() as c:
        c.execute("DELETE FROM holiday_calendar")
        for r in CALENDAR:
            c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, "
                      "updated_at) VALUES (?,?,?,?,'','','')", (r["year"], r["holiday_type"], r["date_from"],
                                                                 r["date_to"]))


def _store(lt, run_id, status, scope):
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, scope, [lt], CALENDAR, {}, status=status,
                            extra_summary={"job": {"n_missing_days": 0}})
    finally:
        conn.close()


def test_gate_passes_with_the_same_factors_and_holds_a_large_change(tmp_path, learned):
    _calendar_pe()
    scope = job.check_source()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE", scope)
    _store(learned, "HLR-NEW", "CHECKING", scope)
    g = auto.run_gate("HLR-NEW", scope, official=off, work_dir=tmp_path / "gate")
    assert g["ok"] is True and g["status"] == "DONE" and g["change_pct"] == 0
    names = [x["name"] for x in g["items"]]
    assert sum(n.startswith("kiem_chung:") for n in names) == 9 and "dong_ngoai_khung_0" in names
    assert _status("HLR-NEW") == "DONE" and not list((tmp_path / "gate").iterdir())     # temporary file removed
    # the factors in use without the increases (applied factor > 1 -> 1): the new ones change the 20-day total
    gf = learned.group_factors.copy()
    gf["applied_factor"] = np.minimum(gf["applied_factor"], 1.0)
    import dataclasses
    _store(dataclasses.replace(learned, group_factors=gf, sku_multipliers=learned.sku_multipliers.iloc[0:0]),
           "HLR-LOW", "DONE", scope)
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET started_at='2000-01-01T00:00:00+00:00' WHERE run_id IN ('HLR-OLD', "
                  "'HLR-NEW')")
    _store(learned, "HLR-NEW2", "CHECKING", scope)
    ss.update("holiday_effect", {"auto_learn_max_total_change_pct": 0.01}, note="tests")
    g = auto.run_gate("HLR-NEW2", scope, official=off, work_dir=tmp_path / "gate")
    # B-5: the per-day change of the same days is above its 15 % as well
    assert g["status"] == "HELD" and set(g["failed"]) == {"tong_ngay_le", "doi_lon_nhat_ngay"} and g["change_pct"] > 0.01
    with db.read() as c:
        assert store.latest_run(c, scope)["run_id"] == "HLR-LOW"                         # previous one stays active


# ------------------------------------------------------------------ undo + API
def test_undo_goes_back_to_the_previous_done_run():
    a = job.run_learn(fetch=_fetch(), today=TODAY)
    b = job.run_learn(fetch=_fetch(), today=TODAY)
    conn = db.connect()
    try:
        out = store.undo_latest(conn, a["scope_key"])
        assert out == {"undone_run_id": b["run_id"], "active_run_id": a["run_id"]}
        assert store.latest_run(conn, a["scope_key"])["run_id"] == a["run_id"]
        assert store.undo_latest(conn, a["scope_key"]) == {"undone_run_id": a["run_id"], "active_run_id": None}
        assert store.latest_run(conn, a["scope_key"]) is None                           # K5: no run in use, x1.0
        with pytest.raises(LookupError):
            store.undo_latest(conn, a["scope_key"])                                     # no DONE run at all
    finally:
        conn.close()
    assert _status(b["run_id"]) == "UNDONE" and _due()["due"] == []                   # the undo is not overridden


def test_api_runs_undo_and_force_reload(api):
    assert api.post("/api/holiday-effect/undo", json={}).status_code == 422
    r = api.post("/api/holiday-effect/undo", json={"confirm": True})
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_UNDO_NOTHING"
    job.run_learn(fetch=_fetch(), today=TODAY)
    job.run_learn(fetch=_fetch(), today=TODAY)
    r = api.post("/api/holiday-effect/undo", json={"confirm": True})
    assert r.status_code == 200 and r.json()["undone_run_id"]
    items = api.get("/api/holiday-effect/runs").json()["items"]
    assert [x["status"] for x in items] == ["UNDONE", "DONE"] and items[1]["active"] is True
    assert items[1]["ceiling"] and items[1]["trigger"] == "MANUAL"
    st = api.get("/api/holiday-effect/status").json()
    assert st["auto"]["enabled"] is True and st["auto"]["days_before"] == 31
    r = api.post("/api/holiday-effect/learn", json={"confirm": True, "force_reload": [["2026-01-01", "2026-01-31"]]})
    assert r.status_code == 202
    with db.read() as c:
        p = json.loads(c.execute("SELECT result_json FROM job_runs WHERE id=?", (r.json()["job_id"],)).fetchone()[0])
    assert p["params"]["force_reload"] == [["2026-01-01", "2026-01-31"]]
    assert api.post("/api/holiday-effect/learn", json={"confirm": True, "force_reload": "x"}).status_code == 422


def test_calendar_change_through_the_api_sets_the_request_marker(api):
    with db.read() as c:
        assert auto.request_marker(c) is None
    r = api.post("/api/holiday-calendar", json={"year": 2027, "holiday_type": "Giỗ Tổ", "date_from": "2027-04-16",
                                                "date_to": "2027-04-16", "confirm": True})
    assert r.status_code == 200
    with db.read() as c:
        assert auto.request_marker(c) is not None


# ------------------------------------------------------------------ force reload (Q7)
def test_force_reload_reads_recorded_days_again_within_the_budget():
    job.run_learn(fetch=_fetch(), today=TODAY)
    calls = []
    out = job.run_learn(fetch=_fetch(calls), today=TODAY, force_reload=[["2026-01-01", "2026-01-31"]])
    assert out["status"] == "DONE"
    assert calls == [("2026-01-01", "2026-01-31", True), ("2026-01-01", "2026-01-31", True),
                     ("2026-01-01", "2026-01-31", False)]                           # dry runs first, then ONE read
    before = history.coverage()
    calls.clear()
    with pytest.raises(Exception) as e:                                             # 2 ranges x 3.71e9 > 4 GiB
        job.run_learn(fetch=_fetch(calls), today=TODAY, force_reload=[["2025-01-01", "2025-01-31"],
                                                                     ["2026-01-01", "2026-01-31"]])
    assert getattr(e.value, "code", None) == "HOLIDAY_LEARN_BUDGET"
    assert all(c[2] for c in calls) and history.coverage() == before                # nothing read, nothing changed
    calls.clear()
    with pytest.raises(Exception) as e:                                             # empty answer: nothing deleted
        job.run_learn(fetch=_fetch(calls, empty=True), today=TODAY, force_reload=[["2026-01-01", "2026-01-31"]])
    assert getattr(e.value, "code", None) == "HOLIDAY_HISTORY_EMPTY" and history.coverage() == before
    assert job._force_ranges(True, date(2025, 1, 1), date(2025, 2, 1)) == [(date(2025, 1, 1), date(2025, 2, 1))]
    assert job._force_ranges(None, date(2025, 1, 1), date(2025, 2, 1)) == []
    assert job._force_ranges([["2024-01-01", "2025-01-10"], ["2025-01-05", "2025-03-01"]], date(2025, 1, 1),
                             date(2025, 2, 1)) == [(date(2025, 1, 1), date(2025, 2, 1))]


def test_scheduler_does_not_plan_inside_a_maintenance_pause(monkeypatch):
    """22/12/2026: the first automatic learning of a fresh install must not start while the install chain keeps D-0 paused
    (postcheck / export / data-check compare the numbers of the old version)."""
    monkeypatch.setattr(scheduler, "_catchup_retry_guards", lambda now, conn: True)
    _excel_today()
    now = datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ)
    monkeypatch.setattr(scheduler.d0_pause, "is_paused", lambda sched, at=None: True)
    assert _plan(now) == []
    scheduler._holiday_checked.clear()
    monkeypatch.setattr(scheduler.d0_pause, "is_paused", lambda sched, at=None: False)
    assert len(_plan(datetime(2026, 12, 19, 10, 31, tzinfo=VN_TZ))) == 1
