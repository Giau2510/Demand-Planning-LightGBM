"""1.4.18 fix round B-2 (K1-K5, (a)): the stricter safety gate of the automatic holiday learning. Unit / integration with
fakes: temporary app.db (conftest), temporary history.sqlite, fake fetch_daily_agg, the small synthetic official workbook of
test_holiday_parallel_export; no live data."""
import dataclasses
import json
from datetime import date, datetime, timedelta

import numpy as np
import pytest

from app import db, timeutil
from app import settings_service as ss
from app.holiday import auto, history, job, store
from app.jobs import scheduler
from app.ml.sel2 import export as ex
from app.ml.sel2.xlsx_stream import Sheet, write_xlsx
from app.timeutil import VN_TZ
from test_holiday_auto import _calendar_pe, _excel_today, _plan, _ref_run, _status, _store
from test_holiday_job import TODAY, Usage, _configure, _fetch, api  # noqa: F401  (fixture)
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
    scheduler._holiday_checked.clear()
    timeutil.set_now_override(None)


def _scope():
    return job.check_source()


def _gate(run_id, off, tmp_path, today=PE_TODAY):
    return auto.run_gate(run_id, _scope(), official=off, work_dir=tmp_path / "gate") if today == PE_TODAY else None


def _item(g, name):
    return next(x for x in g["items"] if x["name"] == name)


def _official_with_factors(tmp_path, factor, used_delta=0):
    """The official workbook with the column he_so_le: `factor` on every row of the model of the third target day (inside
    the Tet 2027 window) and forecast_used = roundup(raw_value x factor) + used_delta there."""
    from test_holiday_parallel_export import DAYS, N_SKU, _official_rows
    from app.holiday import adjust
    path = tmp_path / "offf" / f"du_bao_{PE_TODAY:%Y%m%d}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(ex.COLUMNS20) + list(adjust.EXTRA_COLUMNS)
    i = {c: cols.index(c) for c in ("target_date", "forecast_used", "forecast_source", "raw_value", "fallback_reason")}
    sheets = []
    for fc in ("F0", "F1"):
        rows = []
        for r in _official_rows(fc):
            r = list(r) + [None] * len(adjust.EXTRA_COLUMNS)
            model = r[i["forecast_source"]] == "LIGHTGBM" and r[i["fallback_reason"]] in (None, "", ex.REASON_PREVIOUS) \
                and r[i["raw_value"]] is not None
            if model and r[i["target_date"]] == DAYS[2]:
                r[len(ex.COLUMNS20)] = factor
                r[i["forecast_used"]] = ex._roundup(r[i["raw_value"]] * factor) + used_delta
            rows.append(r)
        sheets.append(Sheet(ex.sheet_name(fc), cols, rows, len(rows), freeze_header=True, autofilter=True))
    summ = [["forecast_date", PE_TODAY]] + [[f"rows:{ex.sheet_name(fc)}", N_SKU * len(DAYS)] for fc in ("F0", "F1")]
    sheets += [Sheet(ex.SHEET_SUMMARY, ex.SUMMARY_COLUMNS, summ, freeze_header=True, autofilter=True)]
    write_xlsx(path, sheets)
    return path


# ------------------------------------------------------------------ K1 holiday days compared
def test_k1_compares_the_holiday_window_days_of_the_file(tmp_path, learned):
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    g = _gate("HLR-NEW", off, tmp_path)
    assert g["status"] == "DONE" and g["change_pct"] == 0
    # the file holds 31/01 .. 02/02; the window of Tet 2027 (k=-2 = 02/02) +- 2 days covers all three
    assert g["compared_days"] == ["2027-01-31", "2027-02-02", 3]


def test_k1_not_checked_without_a_holiday_day_in_the_file_is_held_and_learned_again(tmp_path, learned, monkeypatch):
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    monkeypatch.setattr(auto, "_in_window", lambda h, d: False)
    g = _gate("HLR-NEW", off, tmp_path)
    assert g["status"] == "HELD" and g["failed"] == ["tong_ngay_le"] and "KHONG KIEM DUOC" in _item(g, "tong_ngay_le")[
        "detail"]
    assert g["recheck"] is True
    with db.read() as c:                                     # a recheck HELD run is not a reference: learned again
        assert auto.reference_run(c, _scope())["run_id"] == "HLR-OLD"


# ------------------------------------------------------------------ K2 official file
def test_k2_stale_or_empty_excel_is_held(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    old = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY - timedelta(days=4)}
    g = _gate("HLR-NEW", old, tmp_path)
    assert g["status"] == "HELD" and g["failed"] == ["file_excel"] and "cu hon 3" in _item(g, "file_excel")["detail"]
    assert g["recheck"] is True
    assert auto._excel_problem({"path": old["path"], "forecast_date": PE_TODAY - timedelta(days=3)}, PE_TODAY) is None
    empty = tmp_path / "empty.xlsx"
    write_xlsx(empty, [Sheet(ex.sheet_name("F0"), list(ex.COLUMNS20), [], 0)])
    assert "0 dong" in auto._excel_problem({"path": str(empty), "forecast_date": PE_TODAY}, PE_TODAY)
    nodu = tmp_path / "nodu.xlsx"
    write_xlsx(nodu, [Sheet(ex.SHEET_SUMMARY, ex.SUMMARY_COLUMNS, [["forecast_date", PE_TODAY]])])
    assert "DU_BAO" in auto._excel_problem({"path": str(nodu), "forecast_date": PE_TODAY}, PE_TODAY)


def test_k2_rounding_of_rows_with_a_factor_is_mandatory(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    good = {"path": str(_official_with_factors(tmp_path / "a", 1.3)), "forecast_date": PE_TODAY}
    g = _gate("HLR-NEW", good, tmp_path)
    assert _item(g, "lam_tron_file")["ok"] is True
    assert _item(g, "kiem_chung:lam_tron_trung_ban_chinh_thuc")["ok"] is True          # informative on such a file
    _store(learned, "HLR-NEW2", "CHECKING", _scope())
    bad = {"path": str(_official_with_factors(tmp_path / "b", 1.3, used_delta=2)), "forecast_date": PE_TODAY}
    g = _gate("HLR-NEW2", bad, tmp_path)
    assert g["status"] == "HELD" and "lam_tron_file" in g["failed"] and g["recheck"] is False


def test_k2_factors_of_the_file_must_equal_the_run_in_use_when_the_file_pins_it(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE", _scope())
    path = str(_official_with_factors(tmp_path, 1.3))
    pinned = {"path": path, "forecast_date": PE_TODAY,
              "summary_json": json.dumps({"holiday": {"on": True, "learn_run_id": "HLR-OLD"}})}
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    g = _gate("HLR-NEW", pinned, tmp_path)
    it = _item(g, "he_so_file_bang_lan_dang_dung")
    assert it["ok"] is False and g["status"] == "HELD"              # 1.3 written, the run in use gives another factor
    _store(learned, "HLR-NEW2", "CHECKING", _scope())
    g = _gate("HLR-NEW2", {"path": path, "forecast_date": PE_TODAY}, tmp_path)    # not pinned: informative
    assert _item(g, "he_so_file_bang_lan_dang_dung")["ok"] is True and "tham khao" in _item(
        g, "he_so_file_bang_lan_dang_dung")["detail"]


# ------------------------------------------------------------------ K3 data
def test_k3_missing_days_or_base_warning_hold(tmp_path, learned):
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE", _scope())
    _store(learned, "HLR-NEW", "CHECKING", _scope())
    with db.tx() as c:
        s = json.loads(c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id='HLR-NEW'").fetchone()[0])
        s["job"] = {"n_missing_days": 3}
        c.execute("UPDATE holiday_learn_runs SET summary_json=? WHERE run_id='HLR-NEW'", (json.dumps(s),))
    g = _gate("HLR-NEW", off, tmp_path)
    assert g["status"] == "HELD" and g["failed"] == ["du_lieu_day_du"]
    warned = dataclasses.replace(learned, diagnostics={**learned.diagnostics, "base_check_warning": [2025]})
    _store(warned, "HLR-NEW2", "CHECKING", _scope())
    g = _gate("HLR-NEW2", off, tmp_path)
    assert "nen_on_dinh" in g["failed"] and "du_lieu_day_du" not in g["failed"]     # 1420-1: the warning is split off


def test_k3_auto_learning_uses_only_days_the_d1_load_synced():
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    assert job.last_synced_day(TODAY) == TODAY - timedelta(days=2)               # no D-1 today
    with db.tx() as c:
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, attempt, max_attempts, "
                  "created_at, finished_at, result_json) VALUES ('J1', 'D1_SYNC', 'D1_SYNC:2026-12-19', 'SCHEDULE', "
                  "'SUCCEEDED', 1, 3, ?, ?, ?)", (timeutil.now_iso(), timeutil.now_iso(),
                                                  json.dumps({"result": {"window_end": "2026-12-18"}})))
    assert job.last_synced_day(TODAY) == TODAY - timedelta(days=1)
    calls = []
    with db.tx() as c:
        c.execute("DELETE FROM job_runs")
    job.run_learn(fetch=_fetch(calls), today=TODAY, trigger="AUTO")
    assert calls[-1][1] == "2026-12-17"                                           # stops the day before yesterday


# ------------------------------------------------------------------ K4 scheduling and concurrency
def test_k4_waits_for_excel_yields_to_other_jobs_and_keeps_away_from_the_night(monkeypatch):
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    monkeypatch.setattr(scheduler, "_catchup_retry_guards", lambda now, conn: True)
    now = datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ)
    assert _plan(now) == []                                                       # no Excel today: later
    _excel_today()
    assert _plan(now) == []                                                       # within 30 min: not rechecked
    later = now + timedelta(minutes=31)
    assert _plan(later, {"D1_SYNC:2026-12-19": {"status": "RUNNING"}}) == []        # D-1 under way: yields
    assert len(_plan(later + timedelta(minutes=31))) == 1
    scheduler._holiday_checked.clear()
    # default night slot = 23:45 (blocked window): from 19:46 less than 4 hours -> not now, looked at again later (B-3:
    # never final for the whole day)
    assert _plan(datetime(2026, 12, 19, 19, 46, tzinfo=VN_TZ)) == []
    assert scheduler._holiday_checked["final"] is False
    sched = ss.get("schedule")
    assert scheduler.night_slot_gap(datetime(2026, 12, 19, 19, 45, tzinfo=VN_TZ), sched, None) == timedelta(hours=4)


def test_k4_set_status_only_allowed_transitions_and_live_running_rows_kept(learned, monkeypatch):
    _store(learned, "HLR-F", "CHECKING", _scope())
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='FAILED' WHERE run_id='HLR-F'")
    conn = db.connect()
    try:
        assert store.set_status(conn, "HLR-F", "DONE", gate={}) is False          # FAILED never becomes DONE
        _store(learned, "HLR-C", "CHECKING", _scope())
        assert store.set_status(conn, "HLR-C", "HELD", gate={}) is True
        assert store.set_status(conn, "HLR-C", "DONE", approve={}) is True        # HELD -> DONE (approve)
        assert store.set_status(conn, "HLR-C", "HELD") is False
    finally:
        conn.close()
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key, params_json) VALUES "
                  "('HLR-LIVE', ?, 'RUNNING', 'BIGQUERY', ?)", (timeutil.now_iso(), json.dumps({"job_id": "JOB-1"})))
    monkeypatch.setattr(job, "_live_job_ids", lambda: {"JOB-1"})
    job._start_row("HLR-X", timeutil.now_iso(), "BIGQUERY", [], {})
    assert _status("HLR-LIVE") == "RUNNING"                                      # another learning under way: kept
    monkeypatch.setattr(job, "_live_job_ids", lambda: set())
    job._start_row("HLR-Y", timeutil.now_iso(), "BIGQUERY", [], {})
    assert _status("HLR-LIVE") == "FAILED"


# ------------------------------------------------------------------ K5 RAM, first run, approve, undo
def test_k5_low_ram_stops_an_auto_run_failed_and_keeps_the_learning_in_use(monkeypatch):
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    m = job.run_learn(fetch=_fetch(), today=TODAY)
    monkeypatch.setattr(job, "free_ram_mb", lambda: 2000.0)
    with pytest.raises(Exception) as e:
        job.run_learn(fetch=_fetch(), today=TODAY, trigger="AUTO")
    assert getattr(e.value, "code", None) == "HOLIDAY_RAM_LOW"
    with db.read() as c:
        assert store.latest_run(c, m["scope_key"])["run_id"] == m["run_id"]
        assert c.execute("SELECT status FROM holiday_learn_runs ORDER BY started_at DESC, rowid DESC").fetchone()[0] \
            == "FAILED"
    monkeypatch.setattr(job, "free_ram_mb", lambda: 2000.0)
    assert job.run_learn(fetch=_fetch(), today=TODAY)["status"] == "DONE"        # a manual run is not stopped


def test_a2_first_auto_run_is_applied_by_itself_and_after_an_undo_the_approve_route(tmp_path, learned, api):
    """A2 (owner 22/12/2026, replaces K5 "the first automatic learning waits for approval"): the first AUTO run with every
    item passed is DONE at once (auto_applied, no alert, nothing to approve); after the owner undoes it, the next AUTO
    run is HELD cho_duyet and the approve route applies it."""
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-FIRST", "CHECKING", _scope())
    g = _gate("HLR-FIRST", off, tmp_path)
    assert g["status"] == "DONE" and g["failed"] == [] and g["awaiting_approval"] is False and g["auto_applied"] is True
    with db.read() as c:
        assert store.latest_run(c, _scope())["run_id"] == "HLR-FIRST"
        info = auto.status_info(c, PE_TODAY, _scope())
        assert info["awaiting_approval"] is False and info["held_warning"] is False
        assert info["auto_applied_run"]["run_id"] == "HLR-FIRST" and info["auto_applied_run"]["at"] == g["at"]
        assert c.execute("SELECT COUNT(*) FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()[0] == 0
    r = api.post("/api/holiday-effect/approve", json={"confirm": True})
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_APPROVE_NOTHING"          # nothing held
    # the owner undoes it: the next automatic learning waits for the owner (cho_duyet after an undo)
    assert api.post("/api/holiday-effect/undo", json={"confirm": True}).status_code == 200
    _store(learned, "HLR-AFTER-UNDO", "CHECKING", _scope())
    g = _gate("HLR-AFTER-UNDO", off, tmp_path)
    assert g["status"] == "HELD" and g["failed"] == ["cho_duyet"] and g["awaiting_approval"] is True
    assert g["auto_applied"] is False
    with db.read() as c:
        assert store.latest_run(c, _scope()) is None
        info = auto.status_info(c, PE_TODAY, _scope())
        assert info["awaiting_approval"] is True and info["auto_applied_run"] is None
        assert c.execute("SELECT COUNT(*) FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()[0] == 1
    assert api.post("/api/holiday-effect/approve", json={}).status_code == 422
    r = api.post("/api/holiday-effect/approve", json={"confirm": True})
    assert r.status_code == 200 and r.json()["approved_run_id"] == "HLR-AFTER-UNDO"
    with db.read() as c:
        assert store.latest_run(c, _scope())["run_id"] == "HLR-AFTER-UNDO"
        assert auto.status_info(c, PE_TODAY, _scope())["auto_applied_run"] is None    # applied by the owner, not by itself
    r = api.post("/api/holiday-effect/approve", json={"confirm": True})
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_APPROVE_NOTHING"


def test_k5_undo_of_the_only_done_run_leaves_no_factor(api):
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    a = job.run_learn(fetch=_fetch(), today=TODAY)
    r = api.post("/api/holiday-effect/undo", json={"confirm": True})
    assert r.status_code == 200 and r.json() == {**r.json(), "undone_run_id": a["run_id"], "active_run_id": None}
    from app.holiday import adjust
    with db.read() as c:
        assert adjust.load(c, a["scope_key"], TODAY) is None                       # no run in use: x1.0
    assert api.post("/api/holiday-effect/undo", json={"confirm": True}).json()["code"] == "HOLIDAY_UNDO_NOTHING"


# ------------------------------------------------------------------ (a) anchor edit
def test_a_anchor_edit_flags_relearn_and_is_due():
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    job.run_learn(fetch=_fetch(), today=TODAY)
    with db.read() as c:
        assert auto.status_info(c, TODAY, _scope())["relearn_warning"] is False
        assert auto.due(c, TODAY, scope=_scope())["due"] == []
    with db.tx() as c:
        c.execute("UPDATE holiday_calendar SET anchor_date='2026-01-01' WHERE date_from='2026-01-01'")
        c.execute("UPDATE holiday_calendar SET date_to='2026-01-02', anchor_date='2026-01-02' WHERE date_from='2026-01-01'")
    with db.read() as c:
        info = auto.status_info(c, TODAY, _scope())
        d = auto.due(c, TODAY, scope=_scope())
    assert info["relearn_warning"] is True and "Tết Dương lịch" in info["relearn_types"]
    assert any("NEO_DOI" in x["reasons"] for x in d["due"])
