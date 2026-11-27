"""1.4.16 lot A: the shared heavy-job gate (api/heavy_guard.py) and GET /api/heavy-work.

Integration with fakes: TestClient on the isolated temporary database (conftest); the RAM readings and the lock files
are replaced by fakes, time is frozen through timeutil.set_now_override. No BigQuery, no real data, no child process.
Covers: forbidden_window edges (end excluded, UTC input), every refusal code of check_can_start (and the order of the
cheap ones), a reading that cannot be taken never blocks but is reported, stale ghost rows never block, confirm_phrase /
check_confirmation, note_event (audit row), the new messages, heavy_state / what today's jobs wait for, the route.
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from app import db, timeutil
from app import settings_service as ss
from app.api import heavy_guard as hg
from app.api import held_lines_routes as hl
from app.data.demand import bigquery_scope_key
from app.jobs import runner
from app.messages import CATALOG, AppError, category
from app.timeutil import VN_TZ

NEW_CODES = ("HEAVY_JOB_RUNNING", "FORBIDDEN_WINDOW", "LOW_FREE_RAM", "LOW_FREE_COMMIT", "OPS_LOCK_PRESENT",
             "CONFIRM_REQUIRED_1416")
DAY = "2026-11-25"                      # a Wednesday


def _at(h, m, day=25):
    timeutil.set_now_override(lambda: datetime(2026, 11, day, h, m, tzinfo=VN_TZ))


@pytest.fixture(autouse=True)
def _frozen():
    _at(10, 0)
    yield


@pytest.fixture
def env(client, monkeypatch, tmp_path):
    """Plenty of RAM / commit, an empty operations run folder (so the locks are checked)."""
    run = tmp_path / "run"
    run.mkdir()
    for k in (*hl.LOCK_ENV, hl.RUN_DIR_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(hl.RUN_DIR_ENV, str(run))
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 8000.0, "free_commit_mb": 20000.0})
    return run


def _res(monkeypatch, ram, commit):
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": ram, "free_commit_mb": commit})


def _job(job_type, status, key, created=None, started=None):
    jid = db.new_id("JOB")
    with db.tx() as c:
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, created_at, started_at) "
                  "VALUES (?,?,?,?,?,?,?)", (jid, job_type, key, "MANUAL", status, created or timeutil.now_iso(), started))
    return jid


def _count(table) -> int:
    with db.read() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _code(fn, *a, **kw) -> AppError:
    with pytest.raises(AppError) as e:
        fn(*a, **kw)
    return e.value


# ------------------------------------------------------------------ window
@pytest.mark.parametrize("h,m,expected", [
    (23, 44, None), (23, 45, "23:45-00:15"), (23, 59, "23:45-00:15"), (0, 0, "23:45-00:15"), (0, 14, "23:45-00:15"),
    (0, 15, None), (0, 44, None), (0, 45, "00:45-03:45"), (2, 0, "00:45-03:45"), (3, 44, "00:45-03:45"),
    (3, 45, None), (10, 0, None)])
def test_forbidden_window_edges(h, m, expected):
    assert hg.forbidden_window(datetime(2026, 11, 25, h, m, tzinfo=VN_TZ)) == expected


def test_forbidden_window_uses_vietnam_time_not_the_machine_zone():
    # 17:00 UTC = 00:00 Vietnam the next day
    assert hg.forbidden_window(datetime(2026, 11, 25, 17, 0, tzinfo=timezone.utc)) == "23:45-00:15"
    assert hg.forbidden_window(datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)) is None     # 10:00 Vietnam
    _at(2, 30)
    assert hg.forbidden_window() == "00:45-03:45"                     # default: now, Vietnam (frozen)


# ------------------------------------------------------------------ check_can_start
def test_nothing_blocks_when_all_is_fine(env):
    r = hg.check_can_start(("CANDIDATE_TRAIN",))
    assert r["unknown"] == [] and r["free_ram_mb"] == 8000.0 and r["free_commit_mb"] == 20000.0


def test_heavy_job_running_names_type_and_id(env):
    jid = _job("CANDIDATE_TRAIN", "RUNNING", "CANDIDATE_TRAIN:2026-11-23", started=timeutil.now_iso())
    e = _code(hg.check_can_start, ("SPIKE_LINES",))                  # one heavy job at a time, whatever the type
    assert e.code == "HEAVY_JOB_RUNNING" and e.status == 409
    assert "CANDIDATE_TRAIN" in e.detail and jid in e.detail
    assert e.params["jobs"] == [{"id": jid, "job_type": "CANDIDATE_TRAIN", "status": "RUNNING"}]


@pytest.mark.parametrize("status", ["PENDING", "RUNNING", "RETRY_WAIT"])
def test_every_active_status_blocks_and_finished_ones_do_not(env, status):
    _job("FORECAST_REFRESH", "SUCCEEDED", "FORECAST_REFRESH:a")
    _job("SPIKE_LINES", "FAILED", "SPIKE_LINES:a")
    hg.check_can_start(("CANDIDATE_TRAIN",))
    _job("FORECAST_REFRESH", status, "FORECAST_REFRESH:b")
    assert _code(hg.check_can_start, ("CANDIDATE_TRAIN",)).code == "HEAVY_JOB_RUNNING"


def test_a_light_job_blocks_only_when_the_caller_names_its_type(env):
    _job("D0_SYNC", "RUNNING", "D0_SYNC:x", started=timeutil.now_iso())
    hg.check_can_start(("CANDIDATE_TRAIN",))
    assert _code(hg.check_can_start, ("D0_SYNC",)).code == "HEAVY_JOB_RUNNING"


def test_a_stale_ghost_row_never_blocks_but_is_listed(env):
    old = (timeutil.now_utc() - timedelta(days=3)).isoformat(timespec="seconds")
    _job("CANDIDATE_TRAIN", "RUNNING", "CANDIDATE_TRAIN:2026-11-16", created=old, started=old)
    hg.check_can_start(("CANDIDATE_TRAIN",))
    with db.read() as c:
        st = hg.heavy_state(c)
    assert st["jobs"] == [] and st["stale_ignored_total"] == 1 and st["stale_ignored"][0]["job_type"] == "CANDIDATE_TRAIN"


@pytest.mark.parametrize("h,m", [(23, 50), (0, 5), (1, 0), (3, 44)])
def test_forbidden_window_refuses(env, h, m):
    _at(h, m, day=26 if h < 23 else 25)
    e = _code(hg.check_can_start, ("CANDIDATE_TRAIN",))
    assert e.code == "FORBIDDEN_WINDOW" and e.status == 409 and e.params["window"] in ("23:45-00:15", "00:45-03:45")


def test_low_free_ram_carries_the_reading_and_the_threshold(env, monkeypatch):
    _res(monkeypatch, 1000.0, 20000.0)
    e = _code(hg.check_can_start, ("CANDIDATE_TRAIN",))
    assert e.code == "LOW_FREE_RAM" and e.status == 409
    assert e.params["free_mb"] == 1000.0 and e.params["need_mb"] == hg.thresholds()["min_free_ram_mb"]
    hg.check_can_start(("CANDIDATE_TRAIN",), need_free_ram_mb=900)        # a lower need given by the caller passes


def test_low_free_commit_carries_the_reading_and_the_threshold(env, monkeypatch):
    _res(monkeypatch, 8000.0, 2000.0)
    e = _code(hg.check_can_start, ("CANDIDATE_TRAIN",))
    assert e.code == "LOW_FREE_COMMIT" and e.params["free_mb"] == 2000.0
    assert e.params["need_mb"] == hg.thresholds()["min_free_commit_mb"]
    assert _code(hg.check_can_start, ("CANDIDATE_TRAIN",), need_free_commit_mb=50000).params["need_mb"] == 50000
    hg.check_can_start(("CANDIDATE_TRAIN",), need_free_commit_mb=2000)    # equal to the need is enough


def test_unreadable_figures_never_block_but_are_reported(env, monkeypatch):
    _res(monkeypatch, None, None)
    r = hg.check_can_start(("CANDIDATE_TRAIN",))
    assert r["unknown"] == ["free_ram_mb", "free_commit_mb"]
    _res(monkeypatch, 8000.0, None)
    assert hg.check_can_start(("CANDIDATE_TRAIN",))["unknown"] == ["free_commit_mb"]


def test_ops_lock_file_refuses(env):
    (env / "OPS_LOCK").write_text("{}", encoding="ascii")
    e = _code(hg.check_can_start, ("CANDIDATE_TRAIN",))
    assert e.code == "OPS_LOCK_PRESENT" and e.status == 409 and e.params["locks"][0]["env"] == "DF_RUN_DIR"
    # FIX1 #6: the file name, never its path (detail and params)
    assert e.params["locks"] == [{"env": "DF_RUN_DIR", "name": "OPS_LOCK"}]
    assert str(env) not in (e.detail or "") and "OPS_LOCK" in e.detail
    (env / "OPS_LOCK").unlink()
    (env / "HEAVY_LOCK").write_text("{}", encoding="ascii")
    assert _code(hg.check_can_start, ("CANDIDATE_TRAIN",)).code == "OPS_LOCK_PRESENT"


def test_the_card_lists_the_lock_files_by_name_never_by_path(env, client):
    """FIX3 (S2): GET /api/heavy-work names the lock files ({env, name}); no value carries a path."""
    (env / "OPS_LOCK").write_text("{}", encoding="ascii")
    (env / "HEAVY_LOCK").write_text("{}", encoding="ascii")
    with db.read() as c:
        present = hg.heavy_state(c)["locks"]["present"]
    assert sorted(x["name"] for x in present) == ["HEAVY_LOCK", "OPS_LOCK"]
    assert all(set(x) == {"env", "name"} for x in present)
    api = client.get("/api/heavy-work").json()["locks"]
    assert sorted(x["name"] for x in api["present"]) == ["HEAVY_LOCK", "OPS_LOCK"]
    for x in api["present"]:
        assert "path" not in x
        for v in x.values():
            assert v is None or ("\\" not in str(v) and "/" not in str(v)), x
    assert str(env) not in str(api)


def test_locks_not_checked_on_this_machine_do_not_block(env, monkeypatch):
    monkeypatch.setattr(hl, "_lock_files", lambda: [])
    hg.check_can_start(("CANDIDATE_TRAIN",))
    with db.read() as c:
        assert hg.heavy_state(c)["locks"]["ops_lock_checked"] is False


def test_the_thresholds_follow_the_schedule_settings(env):
    with db.read() as c:
        th = hg.thresholds(c)
    assert (th["min_free_ram_mb"], th["min_free_commit_mb"]) == (3072, 5120)       # the owner's 30/10/2026 rule
    ss.update("schedule", {"ops_min_free_ram_mb": 4096, "ops_min_free_commit_mb": 6144}, note="test")
    assert (hg.thresholds()["min_free_ram_mb"], hg.thresholds()["min_free_commit_mb"]) == (4096, 6144)


# ------------------------------------------------------------------ typed confirmation, audit record, messages
def test_confirm_phrase_and_check_confirmation():
    assert hg.confirm_phrase("hoc-bu", date(2026, 11, 25)) == "HOC-BU-2026-11-25"
    assert hg.confirm_phrase("HOC-BU", None) == f"HOC-BU-{DAY}"             # the Vietnam day (frozen)
    ok = "HOC-BU-" + DAY
    assert hg.check_confirmation("HOC-BU", ok, "chu du an duyet") == "chu du an duyet"
    assert hg.check_confirmation("HOC-BU", f"  {ok}  ", "  chu   du an   duyet ") == "chu du an duyet"
    for typed, reason in ((ok.lower(), "chu du an duyet"), ("HOC-BU-2026-11-24", "chu du an duyet"), ("HOC-BU", "chu du an duyet"),
                          (None, "chu du an duyet"), (ok, "ngan ngan"), (ok, "   ngan      "), (ok, None), (ok, "")):
        e = _code(hg.check_confirmation, "HOC-BU", typed, reason)
        assert e.code == "CONFIRM_REQUIRED_1416" and e.status == 422
        assert e.params["confirm_text"] == ok and e.params["reason_min_length"] == 10


def test_the_confirm_text_changes_with_the_vietnam_day():
    _at(23, 59)
    first = hg.confirm_phrase("HOC-BU")
    _at(0, 1, day=26)
    assert first == "HOC-BU-2026-11-25" and hg.confirm_phrase("HOC-BU") == "HOC-BU-2026-11-26"


def test_note_event_writes_one_audit_row(client):
    before = _count("audit_log")
    hg.note_event("HEAVY_TEST_EVENT", {"job": "J1", "n": 2})
    hg.note_event("HEAVY_TEST_EVENT_TEXT", "plain text")
    assert _count("audit_log") == before + 2
    with db.read() as c:
        rows = db.rows(c, "SELECT action, entity_type, details_json FROM audit_log WHERE action LIKE 'HEAVY_TEST_EVENT%' "
                          "ORDER BY rowid DESC")
    assert rows[1]["entity_type"] == "heavy_work" and '"job": "J1"' in rows[1]["details_json"]
    assert '"detail": "plain text"' in rows[0]["details_json"]


def test_the_new_codes_have_both_languages_and_a_category():
    for code in NEW_CODES:
        vi, en = CATALOG[code]
        assert vi.strip() and en.strip() and vi != en
        assert category(code) == "CONFIG"


# ------------------------------------------------------------------ heavy_state / GET /api/heavy-work
def test_heavy_types_come_from_the_runner(env):
    with db.read() as c:
        assert hg.heavy_state(c)["heavy_types"] == list(runner.HEAVY_TYPES)


def test_state_lists_the_jobs_resources_window_locks_and_the_banner(env, monkeypatch):
    _res(monkeypatch, 2000.0, 20000.0)
    jid = _job("CANDIDATE_TRAIN", "RUNNING", "CANDIDATE_TRAIN:2026-11-23", started=timeutil.now_iso())
    _job("FORECAST_REFRESH", "RETRY_WAIT", "FORECAST_REFRESH:2026-11-25:09:00")
    _job("D0_SYNC", "RUNNING", "D0_SYNC:x")                       # not a heavy type: not listed
    with db.read() as c:
        st = hg.heavy_state(c)
    assert {j["job_type"] for j in st["jobs"]} == {"CANDIDATE_TRAIN", "FORECAST_REFRESH"} and st["jobs_total"] == 2
    j = next(x for x in st["jobs"] if x["id"] == jid)
    assert j["status"] == "RUNNING" and j["elapsed_seconds"] == 0 and {"stage", "reason", "next_attempt"} <= set(j)
    assert st["resources"] == {"free_ram_mb": 2000.0, "free_commit_mb": 20000.0, "ram_ok": False, "commit_ok": True}
    assert st["window"]["active"] is False and st["window"]["windows"] == ["23:45-00:15", "00:45-03:45"]
    assert st["locks"]["ops_lock_checked"] is True and st["locks"]["present"] == []
    assert st["banner"] == {"no_login_warning": True} and st["today"] == DAY
    assert st["thresholds"]["min_free_ram_mb"] == 3072 and "30/10/2026" in st["thresholds"]["basis"]


def test_state_in_the_window_and_with_unreadable_figures(env, monkeypatch):
    _at(1, 30, day=26)
    _res(monkeypatch, None, None)
    with db.read() as c:
        st = hg.heavy_state(c)
    assert st["window"] == {"active": True, "name": "00:45-03:45", "windows": ["23:45-00:15", "00:45-03:45"], "now_vn": "01:30"}
    assert st["resources"]["ram_ok"] is None and st["resources"]["commit_ok"] is None


def _sel2_bigquery():
    ss.update("sel2_pipeline", {"enabled": True}, note="test")
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")
    ss.update("bigquery", {"project_id": "proj-x", "dataset_id": "d", "source_table": "t"}, note="test")
    ss.update("schedule", {"train_enabled": True, "refresh_enabled": True}, note="test")


def _waiting(job_type):
    with db.read() as c:
        return next(x for x in hg.waiting(c) if x["job_type"] == job_type)


def test_waiting_not_applicable(env):
    assert _waiting("CANDIDATE_TRAIN")["detail"] == "SEL2_PIPELINE_OFF"                # the conftest default: SEL2 off
    ss.update("sel2_pipeline", {"enabled": True}, note="test")
    assert _waiting("FORECAST_REFRESH") == {"job_type": "FORECAST_REFRESH", "state": "NOT_APPLICABLE", "wait_for": None,
                                            "detail": "SOURCE_NOT_BIGQUERY", "until": None, "job": None}
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")
    ss.update("schedule", {"train_enabled": False, "refresh_enabled": False}, note="test")
    assert _waiting("CANDIDATE_TRAIN")["detail"] == "FLOW_SWITCH_OFF" == _waiting("FORECAST_REFRESH")["detail"]


def test_waiting_for_todays_d1_then_for_the_spike_lines_step_then_not_waiting(env):
    _sel2_bigquery()
    ss.update("sel2_pipeline", {"retrain_weekday": 3, "spike_cleaning": True}, note="test")     # today is the training day
    _at(5, 0)
    for jt in ("CANDIDATE_TRAIN", "FORECAST_REFRESH"):
        w = _waiting(jt)
        assert (w["state"], w["wait_for"]) == ("WAIT", "D1")
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{DAY}")
    for jt in ("CANDIDATE_TRAIN", "FORECAST_REFRESH"):
        w = _waiting(jt)
        assert (w["state"], w["wait_for"], w["detail"]) == ("WAIT", "SPIKE_LINES", "SPIKE_LINES_NOT_STARTED_YET")
    sp = _job("SPIKE_LINES", "RUNNING", f"SPIKE_LINES:{DAY}", started=timeutil.now_iso())
    w = _waiting("CANDIDATE_TRAIN")
    assert (w["wait_for"], w["detail"]) == ("SPIKE_LINES", "SPIKE_LINES_RUNNING") and w["until"] is not None
    # past the longest wait (45 minutes by default) the step no longer holds them back
    _at(6, 0)
    assert _waiting("CANDIDATE_TRAIN")["state"] == "NOT_WAITING"
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='SUCCEEDED' WHERE id=?", (sp,))
    _at(5, 10)
    assert _waiting("CANDIDATE_TRAIN")["state"] == "NOT_WAITING"


def test_the_refresh_waits_for_todays_weekly_training_until_prev_week_deadline(env):
    _sel2_bigquery()
    ss.update("sel2_pipeline", {"retrain_weekday": 3}, note="test")
    _at(5, 0)                                                         # before prev_week_deadline (06:20)
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{DAY}")
    w = _waiting("FORECAST_REFRESH")
    assert (w["state"], w["wait_for"], w["detail"]) == ("WAIT", "TRAINING", "WAITS_FOR_TODAYS_WEEKLY_TRAINING")
    tid = _job("CANDIDATE_TRAIN", "RUNNING", f"CANDIDATE_TRAIN:{DAY}", started=timeutil.now_iso())
    w = _waiting("FORECAST_REFRESH")
    assert w["wait_for"] == "TRAINING" and w["job"] == {"id": tid, "status": "RUNNING"}
    assert _waiting("CANDIDATE_TRAIN") == {"job_type": "CANDIDATE_TRAIN", "state": "ALREADY_PLANNED", "wait_for": None,
                                           "detail": "WEEKLY_TRAINING_ROW_EXISTS", "until": None,
                                           "job": {"id": tid, "status": "RUNNING"}}
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='SUCCEEDED' WHERE id=?", (tid,))
    assert _waiting("FORECAST_REFRESH")["state"] == "NOT_WAITING"
    _at(7, 0)                                                         # after the deadline the training no longer holds it
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='RUNNING' WHERE id=?", (tid,))
    assert _waiting("FORECAST_REFRESH")["state"] == "NOT_WAITING"


def test_the_catchup_waits_for_todays_excel(env):
    _sel2_bigquery()                                                  # retrain weekday 1 (Monday): today (Wednesday) is a catch-up day
    _at(5, 0)                                                         # before export_deadline (06:30)
    w = _waiting("CANDIDATE_TRAIN")
    assert (w["state"], w["wait_for"], w["detail"]) == ("WAIT", "EXCEL", "CATCHUP_WAITS_FOR_TODAYS_EXCEL") and w["until"]
    with db.tx() as c:
        c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES ('EXP-1', ?, 1, 'x.xlsx', ?)",
                  (DAY, timeutil.now_iso()))
    assert _waiting("CANDIDATE_TRAIN")["state"] == "NOT_WAITING"
    cid = _job("CANDIDATE_TRAIN", "PENDING", "CANDIDATE_TRAIN:2026-11-23:CATCHUP")
    assert _waiting("CANDIDATE_TRAIN")["state"] == "ALREADY_PLANNED"
    # FIX1 #5 (iv): the catch-up is tried once per origin; a finished one with models still missing is NOT planned again
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='FAILED' WHERE id=?", (cid,))
    w = _waiting("CANDIDATE_TRAIN")
    assert (w["state"], w["detail"], w["job"]) == ("NOT_PLANNED", "CATCHUP_FAILED_NOT_RETRIED", {"id": cid, "status": "FAILED"})


def test_the_catchup_retry_chain_of_lot_g(env):
    """1.4.16 lot G: CATCHUP2 / CATCHUP3 count as the catch-up; after OPEN_HOURS_INVALID the card says the next attempt
    waits (next day / open hours), NOT_PLANNED only for another reason or once the two extra attempts are used."""
    _sel2_bigquery()
    _at(10, 0)                                                        # Wednesday 25/11, after export_deadline
    kc = "CANDIDATE_TRAIN:2026-11-23:CATCHUP"

    def _reason(jid, status, reason):
        with db.tx() as c:
            c.execute("UPDATE job_runs SET status=?, reason_code=? WHERE id=?", (status, reason, jid))

    c1 = _job("CANDIDATE_TRAIN", "FAILED", kc, created="2026-11-23T23:40:00+00:00")       # 24/11 06:40 Vietnam
    _reason(c1, "FAILED", "SEL2_TRAIN_FAILED")
    assert _waiting("CANDIDATE_TRAIN")["detail"] == "CATCHUP_FAILED_NOT_RETRIED"           # a training error
    _reason(c1, "FAILED", "OPEN_HOURS_INVALID")
    w = _waiting("CANDIDATE_TRAIN")
    assert (w["state"], w["wait_for"], w["detail"], w["job"]) == (
        "WAIT", "OPEN_HOURS", "CATCHUP_RETRY_WAITS_FOR_OPEN_HOURS", {"id": c1, "status": "FAILED"})
    for status in ("PENDING", "RUNNING", "RETRY_WAIT"):
        c2 = _job("CANDIDATE_TRAIN", status, f"{kc}2")
        w = _waiting("CANDIDATE_TRAIN")
        assert (w["state"], w["detail"], w["job"]) == ("ALREADY_PLANNED", "CATCHUP_OR_WEEKLY_ROW_EXISTS",
                                                       {"id": c2, "status": status})
        with db.tx() as c:
            c.execute("DELETE FROM job_runs WHERE id=?", (c2,))
    c2 = _job("CANDIDATE_TRAIN", "FAILED", f"{kc}2")                                       # created today
    _reason(c2, "FAILED", "OPEN_HOURS_INVALID")
    w = _waiting("CANDIDATE_TRAIN")
    assert (w["state"], w["detail"], w["job"]) == ("NOT_PLANNED", "CATCHUP_RETRY_NEXT_DAY", {"id": c2, "status": "FAILED"})
    _at(10, 0, day=26)
    assert _waiting("CANDIDATE_TRAIN")["detail"] == "CATCHUP_RETRY_WAITS_FOR_OPEN_HOURS"
    c3 = _job("CANDIDATE_TRAIN", "FAILED", f"{kc}3")
    _reason(c3, "FAILED", "OPEN_HOURS_INVALID")
    _at(10, 0, day=27)
    w = _waiting("CANDIDATE_TRAIN")                                                        # two extra attempts used
    assert (w["state"], w["detail"], w["job"]) == ("NOT_PLANNED", "CATCHUP_FAILED_NOT_RETRIED", {"id": c3, "status": "FAILED"})


def test_a_failed_weekly_training_of_today_is_not_planned_again(env):
    _sel2_bigquery()
    ss.update("sel2_pipeline", {"retrain_weekday": 3}, note="test")      # today is the training day
    _at(5, 0)
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{DAY}")
    tid = _job("CANDIDATE_TRAIN", "FAILED", f"CANDIDATE_TRAIN:{DAY}")
    w = _waiting("CANDIDATE_TRAIN")
    assert (w["state"], w["detail"]) == ("NOT_PLANNED", "WEEKLY_TRAINING_FAILED_NOT_RETRIED_TODAY")
    assert _waiting("FORECAST_REFRESH")["state"] == "NOT_WAITING"          # a failed training does not hold the refresh
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='SUCCEEDED' WHERE id=?", (tid,))
    assert _waiting("CANDIDATE_TRAIN")["state"] == "DONE"


def test_the_refresh_waits_for_the_retry_interval_after_an_attempt(env):
    """FIX1 #5 (i): the scheduler plans a new attempt only refresh_retry_minutes after the newest one of today."""
    _sel2_bigquery()
    _at(8, 0)
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{DAY}")
    fid = _job("FORECAST_REFRESH", "FAILED", f"FORECAST_REFRESH:{DAY}:07:55")
    w = _waiting("FORECAST_REFRESH")
    assert (w["state"], w["wait_for"], w["detail"]) == ("WAIT", "RETRY_INTERVAL", "LAST_ATTEMPT_FAILED")
    assert w["job"] == {"id": fid, "status": "FAILED"} and w["until"] == "2026-11-25T01:10:00+00:00"   # 08:00 + 10 min VN
    _at(8, 11)
    assert _waiting("FORECAST_REFRESH")["state"] == "NOT_WAITING"


def test_the_refresh_switched_on_after_todays_deadline_is_not_applicable(env):
    """FIX1 #5 (ii): refresh_enabled_at after today's refresh_deadline: the flow starts tomorrow."""
    _sel2_bigquery()
    _at(13, 0)
    ss.update("schedule", {"refresh_enabled_at": "2026-11-25T05:30:00+00:00"}, note="test")       # 12:30 VN > 12:00
    w = _waiting("FORECAST_REFRESH")
    assert (w["state"], w["detail"]) == ("NOT_APPLICABLE", "SWITCHED_ON_AFTER_TODAYS_DEADLINE")
    ss.update("schedule", {"refresh_enabled_at": "2026-11-25T01:00:00+00:00"}, note="test")       # 08:00 VN
    assert _waiting("FORECAST_REFRESH")["detail"] == "PAST_REFRESH_DEADLINE"


def test_an_attempt_under_way_after_the_deadline(env):
    """FIX1 #5 (iii): PENDING / RUNNING stay under way after the deadline; RETRY_WAIT only until it."""
    _sel2_bigquery()
    _at(12, 30)                                                       # after refresh_deadline (12:00)
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{DAY}")
    rid = _job("FORECAST_REFRESH", "RUNNING", f"FORECAST_REFRESH:{DAY}:11:50")
    w = _waiting("FORECAST_REFRESH")
    assert (w["state"], w["detail"], w["job"]) == ("ALREADY_PLANNED", "REFRESH_ATTEMPT_UNDER_WAY", {"id": rid, "status": "RUNNING"})
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='RETRY_WAIT' WHERE id=?", (rid,))
    assert _waiting("FORECAST_REFRESH")["detail"] == "PAST_REFRESH_DEADLINE"
    _at(11, 55)
    assert _waiting("FORECAST_REFRESH")["detail"] == "REFRESH_ATTEMPT_UNDER_WAY"


def test_a_published_run_ends_the_refresh_wait(env):
    _sel2_bigquery()
    with db.read() as c:
        sk = bigquery_scope_key(ss.get("bigquery", c))
    with db.tx() as c:
        c.execute("INSERT INTO forecast_refresh_runs(id, scope_key, forecast_date, data_as_of, status, trigger, "
                  "config_version, trial_mode, horizon, n_series, n_lightgbm, n_fallback, group_computed_for, created_at) "
                  "VALUES ('FRR-T', ?, ?, '2026-11-24', 'PUBLISHED', 'SCHEDULE', 'SEL2:abc', 0, 7, 1, 1, 0, ?, ?)",
                  (sk, DAY, DAY, timeutil.now_iso()))
    w = _waiting("FORECAST_REFRESH")
    assert (w["state"], w["detail"]) == ("DONE", "ALREADY_PUBLISHED")


def test_the_route_returns_the_state_and_writes_nothing(env, client):
    _job("CANDIDATE_TRAIN", "PENDING", "CANDIDATE_TRAIN:2026-11-23")
    tables = ("job_runs", "audit_log", "candidate_train_runs", "settings_history", "forecast_refresh_runs")
    before = {t: _count(t) for t in tables}
    r = client.get("/api/heavy-work")
    assert r.status_code == 200
    j = r.json()
    assert set(j) >= {"jobs", "waiting", "resources", "window", "locks", "thresholds", "banner", "today", "stale_ignored"}
    assert j["jobs"][0]["status"] == "PENDING" and [w["job_type"] for w in j["waiting"]] == ["CANDIDATE_TRAIN", "FORECAST_REFRESH"]
    assert j["banner"]["no_login_warning"] is True
    assert {t: _count(t) for t in tables} == before
    assert client.post("/api/heavy-work").status_code in (404, 405)       # read only: no write verb
