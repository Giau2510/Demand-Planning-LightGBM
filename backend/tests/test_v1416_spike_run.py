"""1.4.16 lot C: the SPIKE_LINES run button (api/spike_run_routes.py): POST /api/spike-lines/run/preview (read only) and
POST /api/spike-lines/run (starts ONE job).

Integration with fakes: TestClient on the isolated temporary database (conftest); time frozen through
timeutil.set_now_override; RAM readings and lock files faked; runner.execute replaced by a recorder (the real SPIKE_LINES
step, its child process and BigQuery never run); the BigQuery estimate (ops_tools_routes.spike_estimate) replaced by a
counter. No real data, no network.
"""
import json
from datetime import datetime

import pytest

from app import db, spike_lines, timeutil
from app import settings_service as ss
from app.api import heavy_guard as hg
from app.api import held_lines_routes as hl
from app.api import ops_tools_routes as ot
from app.data.demand import bigquery_scope_key
from app.jobs import runner
from app.messages import CATALOG
from app.timeutil import VN_TZ

DAY = "2026-11-25"
PHRASE = f"CHAY-SPIKE-{DAY}"
REASON = "bu dem 25/11 bi dung sau 45 phut"
NEW_CODES = ("SPIKE_RUN_INVALID_DATE", "SPIKE_RUN_DATE_IN_FUTURE", "SPIKE_RUN_DATE_TOO_OLD", "SPIKE_RUN_SEL2_OFF",
             "SPIKE_RUN_SOURCE_NOT_BIGQUERY", "SPIKE_RUN_D1_NOT_DONE", "SPIKE_RUN_NO_FULL_RUN", "SPIKE_RUN_NEWER_FLAGS",
             "SPIKE_RUN_ESTIMATE_FAILED", "SPIKE_RUN_STARTED", "SPIKE_RUN_ALREADY_ACTIVE",
             "SPIKE_RUN_EFFECT_PUBLISHED_UNCHANGED", "SPIKE_RUN_EFFECT_WRITES", "SPIKE_RUN_EFFECT_RERUN",
             "SPIKE_RUN_EFFECT_ONE_HEAVY", "SPIKE_RUN_EFFECT_TIMEOUT", "SPIKE_RUN_EFFECT_SCHEDULER",
             "SPIKE_RUN_EFFECT_NO_INITIAL", "SPIKE_RUN_EFFECT_CLEANING_OFF", "SPIKE_RUN_BUSY_TODAY",
             "SPIKE_RUN_FLAGS_UNREADABLE", "SPIKE_RUN_EFFECT_PARTIAL_FIX", "HEAVY_JOB_GHOST_ROW")
TABLES = ("job_runs", "audit_log", "sync_state", "settings_history", "spike_flag_lines", "so_lines_cache",
          "demand_excess_daily", "alerts")


def _at(h, m, day=25):
    timeutil.set_now_override(lambda: datetime(2026, 11, day, h, m, tzinfo=VN_TZ))


def _job(job_type, status, key, created=None, started=None, finished=None, result=None):
    jid = db.new_id("JOB")
    with db.tx() as c:
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, created_at, started_at, finished_at, "
                  "result_json) VALUES (?,?,?,?,?,?,?,?,?)",
                  (jid, job_type, key, "MANUAL", status, created or timeutil.now_iso(), started, finished,
                   json.dumps(result) if result is not None else None))
    return jid


def _count(table) -> int:
    with db.read() as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _counts() -> dict:
    return {t: _count(t) for t in TABLES}


def _mark(scope, value):
    with db.tx() as c:
        c.execute("INSERT INTO sync_state(name, value_json, updated_at) VALUES (?, ?, 'x') ON CONFLICT(name) DO UPDATE "
                  "SET value_json=excluded.value_json", (spike_lines.FULL_MARK + scope, json.dumps(value)))


@pytest.fixture
def ready(client, monkeypatch, tmp_path):
    """SEL2 on, BIGQUERY scope with a customer column, today's D-1 done, a finished full flag run (last computed for
    yesterday), plenty of memory, an empty lock folder; runner.execute and the BigQuery estimate are recorders."""
    _at(10, 0)
    run = tmp_path / "run"
    run.mkdir()
    for k in (*hl.LOCK_ENV, hl.RUN_DIR_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(hl.RUN_DIR_ENV, str(run))
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 8000.0, "free_commit_mb": 20000.0})
    ss.update("sel2_pipeline", {"enabled": True}, note="test")
    ss.update("bigquery", {"project_id": "proj-x", "dataset_id": "sales", "source_table": "orders",
                           "customer_id_column": "customer"}, note="test")
    ss.update("general", {"active_source": "BIGQUERY"}, note="test")
    scope = bigquery_scope_key(ss.get("bigquery"))
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{DAY}")
    _mark(scope, {"computed_for": "2026-11-01", "first_day": "2026-04-05", "last_computed_for": "2026-11-24"})
    executed, estimates = [], []

    def fake_execute(job_type, key, trigger="MANUAL", scheduled_for=None, params=None):
        executed.append({"job_type": job_type, "key": key, "trigger": trigger, "params": params})
        return {}

    def fake_estimate(body):
        estimates.append(body.date)
        return {"status": "DRY_RUN", "read_start": "2026-11-21", "read_end": "2026-11-24", "estimated_bytes": 1.5e9,
                "cap_bytes": 1e10, "estimated_gb": 1.5}

    monkeypatch.setattr(runner, "execute", fake_execute)
    monkeypatch.setattr(ot, "spike_estimate", fake_estimate)
    return {"client": client, "scope": scope, "executed": executed, "estimates": estimates, "run": run}


def _preview(r, **body):
    res = r["client"].post("/api/spike-lines/run/preview", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _check(pv, code) -> dict:
    return next(x for x in pv["checks"] if x["code"] == code)


def _run(r, date=DAY, confirm=PHRASE, reason=REASON):
    return r["client"].post("/api/spike-lines/run", json={"date": date, "confirm": confirm, "reason": reason})


def _spike_jobs() -> list[dict]:
    with db.read() as c:
        return db.rows(c, "SELECT id, idempotency_key, trigger, status, result_json FROM job_runs WHERE job_type='SPIKE_LINES' "
                          "ORDER BY created_at, rowid")


# ------------------------------------------------------------------ preview
def test_preview_all_clear_writes_nothing_and_calls_no_bigquery(ready):
    before = _counts()
    pv = _preview(ready)
    assert _counts() == before
    assert ready["estimates"] == [] and ready["executed"] == []
    assert pv["can_run"] is True and pv["date"] == DAY and pv["today"] == DAY
    assert all(x["ok"] is True for x in pv["checks"]), pv["checks"]
    assert {x["code"] for x in pv["checks"]} >= {"DATE", "SEL2_ENABLED", "SOURCE", "CUSTOMER_COLUMN", "D1_DONE",
                                                 "FULL_RUN_DONE", "NO_NEWER_FLAGS", "EXISTING_RUNS", "HEAVY_GUARD"}
    assert pv["bq_estimate"] is None and pv["bq_estimate_called"] is False
    assert pv["confirm_phrase"] == PHRASE and pv["reason_min_length"] == 10
    assert pv["no_login_warning"] is True and pv["ops_lock_checked"] is True and pv["initial_available"] is False
    assert pv["existing_runs"] == [] and pv["estimate_seconds"] is None and pv["estimate_runs"] == 0
    # a finished full run: the later-night child limit + the runner margin
    assert pv["child_timeout_seconds"] == spike_lines.timeout_s()
    assert pv["timeout_seconds"] == spike_lines.timeout_s() + runner.train_margin()
    codes = [e["code"] for e in pv["effects"]]
    assert "SPIKE_RUN_EFFECT_PUBLISHED_UNCHANGED" in codes and "SPIKE_RUN_EFFECT_NO_INITIAL" in codes
    assert "SPIKE_RUN_EFFECT_CLEANING_OFF" in codes                       # spike_cleaning is off by default
    assert all(e["vi"] and e["en"] for e in pv["effects"])


def test_preview_bq_estimate_only_when_asked(ready):
    pv = _preview(ready, with_bq_estimate=True)
    assert ready["estimates"] == [DAY]
    assert pv["bq_estimate_called"] is True and pv["bq_estimate"]["estimated_bytes"] == 1.5e9
    _preview(ready, with_bq_estimate=False)
    assert ready["estimates"] == [DAY]


def test_preview_bq_estimate_skipped_without_a_bigquery_scope(ready):
    ss.update("general", {"active_source": "DEMO"}, note="test")
    pv = _preview(ready, with_bq_estimate=True)
    assert ready["estimates"] == [] and pv["bq_estimate"]["skipped"] is True


def test_the_spike_cleaning_switch_changes_the_effects(ready):
    ss.update("sel2_pipeline", {"spike_cleaning": True}, note="test")
    assert "SPIKE_RUN_EFFECT_CLEANING_OFF" not in [e["code"] for e in _preview(ready)["effects"]]


# ------------------------------------------------------------------ blocking conditions
@pytest.mark.parametrize("bad", ["25/11/2026", "2026-13-01", "2026-11-31", "20261125", "x"])
def test_invalid_date_is_refused_at_once(ready, bad):
    r = ready["client"].post("/api/spike-lines/run/preview", json={"date": bad})
    assert r.status_code == 422 and r.json()["code"] == "SPIKE_RUN_INVALID_DATE"
    r = _run(ready, date=bad)
    assert r.status_code == 422 and r.json()["code"] == "SPIKE_RUN_INVALID_DATE"
    assert _spike_jobs() == []


def test_future_day_blocks(ready):
    pv = _preview(ready, date="2026-11-26")
    c = _check(pv, "DATE")
    assert c["ok"] is False and c["reason"] == "SPIKE_RUN_DATE_IN_FUTURE" and pv["can_run"] is False
    r = _run(ready, date="2026-11-26")
    assert r.status_code == 422 and r.json()["code"] == "SPIKE_RUN_DATE_IN_FUTURE" and _spike_jobs() == []


def test_only_today_is_allowed_a_past_day_blocks(ready):
    """FIX1 Q2 (a): the button runs for today (Vietnam day) only; yesterday is refused even with its D-1 done."""
    _job("D1_SYNC", "SUCCEEDED", "D1_SYNC:2026-11-24")
    for day in ("2026-11-24", "2026-10-25"):
        c = _check(_preview(ready, date=day), "DATE")
        assert c["ok"] is False and c["reason"] == "SPIKE_RUN_DATE_TOO_OLD" and c["params"]["today"] == DAY
    r = _run(ready, date="2026-11-24")
    assert r.status_code == 422 and r.json()["code"] == "SPIKE_RUN_DATE_TOO_OLD" and _spike_jobs() == []
    assert _check(_preview(ready, date=DAY), "DATE")["ok"] is True


def test_sel2_off_blocks(ready):
    ss.update("sel2_pipeline", {"enabled": False}, note="test")
    pv = _preview(ready)
    assert _check(pv, "SEL2_ENABLED")["reason"] == "SPIKE_RUN_SEL2_OFF" and pv["can_run"] is False
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_SEL2_OFF" and _spike_jobs() == []


def test_other_source_blocks(ready):
    ss.update("general", {"active_source": "DEMO"}, note="test")
    pv = _preview(ready)
    c = _check(pv, "SOURCE")
    assert c["ok"] is False and c["reason"] == "SPIKE_RUN_SOURCE_NOT_BIGQUERY"
    assert _check(pv, "FULL_RUN_DONE")["ok"] is None                       # not checkable without a scope: said so
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_SOURCE_NOT_BIGQUERY" and _spike_jobs() == []


def test_d1_not_done_blocks(ready):
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='FAILED' WHERE idempotency_key=?", (f"D1_SYNC:{DAY}",))
    pv = _preview(ready)
    assert _check(pv, "D1_DONE")["reason"] == "SPIKE_RUN_D1_NOT_DONE" and pv["can_run"] is False
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_D1_NOT_DONE" and _spike_jobs() == []


def test_todays_run_needs_todays_d1(ready):
    with db.tx() as c:
        c.execute("DELETE FROM job_runs WHERE idempotency_key=?", (f"D1_SYNC:{DAY}",))
    assert _check(_preview(ready), "D1_DONE")["ok"] is False
    _job("D1_SYNC", "SUCCEEDED", f"D1_SYNC:{DAY}")
    pv = _preview(ready)
    assert _check(pv, "D1_DONE")["ok"] is True and pv["can_run"] is True


def test_no_full_run_blocks_and_names_the_deferred_initial_mode(ready):
    with db.tx() as c:
        c.execute("DELETE FROM sync_state WHERE name=?", (spike_lines.FULL_MARK + ready["scope"],))
    pv = _preview(ready)
    c = _check(pv, "FULL_RUN_DONE")
    assert c["ok"] is False and c["reason"] == "SPIKE_RUN_NO_FULL_RUN" and "--initial" in c["message"]["vi"]
    assert pv["child_timeout_seconds"] == spike_lines.timeout_full_s()
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_NO_FULL_RUN" and _spike_jobs() == []


def _flag_line(scope, computed_for, d="2026-11-20"):
    with db.tx() as c:
        c.execute("INSERT INTO spike_flag_lines(scope_key, logic, history_days, d, fc_code, sku_code, so_code, customer_id, "
                  "qty, group_code, min_qty, n_prev, cust_med, gap_med, n_gaps, next_day, kept, T1, T2, T4, T7, "
                  "n_signals_raw, exc_wholesale, exc_periodic, exc_demand, is_regular, computed_for, computed_at) VALUES "
                  "(?, 'v3', 180, ?, 'BD', 'S1', 'SO1', 'C1', 10, NULL, 5, 3, 2, 7, 2, NULL, 2, 1, 0, 0, 0, 1, 0, 0, 0, 0, "
                  "?, 'x')", (scope, d, computed_for))


def test_flags_already_computed_for_a_later_day_block(ready):
    _mark(ready["scope"], {"computed_for": "2026-11-01", "last_computed_for": "2026-11-26"})     # marker after today
    pv = _preview(ready)
    c = _check(pv, "NO_NEWER_FLAGS")
    assert c["ok"] is False and c["reason"] == "SPIKE_RUN_NEWER_FLAGS" and c["params"]["last_computed_for"] == "2026-11-26"
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_NEWER_FLAGS" and _spike_jobs() == []
    _mark(ready["scope"], {"computed_for": "2026-11-01", "last_computed_for": DAY})               # the same day: allowed
    assert _check(_preview(ready), "NO_NEWER_FLAGS")["ok"] is True


def test_stored_flag_lines_of_a_later_day_block_even_with_an_older_marker(ready):
    """FIX1 Q2 (b): MAX(computed_for) of spike_flag_lines (what the pipeline reads) is checked next to the marker."""
    _flag_line(ready["scope"], DAY)
    assert _check(_preview(ready), "NO_NEWER_FLAGS")["ok"] is True                              # = today: allowed
    _flag_line(ready["scope"], "2026-11-26", d="2026-11-21")
    c = _check(_preview(ready), "NO_NEWER_FLAGS")
    assert c["ok"] is False and c["reason"] == "SPIKE_RUN_NEWER_FLAGS" and c["params"]["last_computed_for"] == "2026-11-26"
    _flag_line("BIGQUERY:other.ds.tbl", "2026-11-30")                                          # another scope: ignored
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_NEWER_FLAGS" and _spike_jobs() == []


def test_an_unreadable_marker_blocks(ready):
    """FIX1 Q2 (b): a marker day that cannot be read is no longer 'not checked': it blocks."""
    _mark(ready["scope"], {"computed_for": "2026-11-01", "last_computed_for": "not-a-day"})
    pv = _preview(ready)
    c = _check(pv, "NO_NEWER_FLAGS")
    assert c["ok"] is False and c["reason"] == "SPIKE_RUN_FLAGS_UNREADABLE" and pv["can_run"] is False
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_FLAGS_UNREADABLE" and _spike_jobs() == []


@pytest.mark.parametrize("job_type", ["SPIKE_LINES", "FORECAST_REFRESH", "CANDIDATE_TRAIN"])
@pytest.mark.parametrize("status", ["PENDING", "RUNNING", "RETRY_WAIT"])
def test_a_job_of_today_under_way_blocks(ready, job_type, status):
    """FIX1 Q2 (c): SPIKE_LINES / FORECAST_REFRESH / CANDIDATE_TRAIN of today under way -> SPIKE_RUN_BUSY_TODAY."""
    jid = _job(job_type, status, f"{job_type}:{DAY}:x", started=timeutil.now_iso())
    pv = _preview(ready)
    c = _check(pv, "BUSY_TODAY")
    assert c["ok"] is False and c["reason"] == "SPIKE_RUN_BUSY_TODAY" and c["params"]["jobs"][0]["id"] == jid
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "SPIKE_RUN_BUSY_TODAY"
    assert [x["id"] for x in _spike_jobs()] == ([jid] if job_type == "SPIKE_LINES" else [])


def test_finished_jobs_of_today_and_a_row_of_yesterday_do_not_count_as_busy(ready):
    _job("FORECAST_REFRESH", "FAILED", f"FORECAST_REFRESH:{DAY}:07:00")
    _job("SPIKE_LINES", "SUCCEEDED", f"SPIKE_LINES:{DAY}")
    _job("D0_SYNC", "RUNNING", f"D0_SYNC:{DAY}")                                               # not one of the three
    assert _check(_preview(ready), "BUSY_TODAY")["ok"] is True


@pytest.mark.parametrize("job_type", ["FORECAST_REFRESH", "CANDIDATE_TRAIN"])
def test_a_ghost_row_of_today_does_not_count_as_busy(ready, job_type):
    """FIX3 (G2): a row of today that no thread runs and whose last mark is older than the heavy guard's limit (a
    stopped app) is ignored as by heavy_guard (stale_ignored) - it never blocks the button until midnight."""
    _at(23, 30)
    early = "2026-11-24T17:05:00+00:00"                            # 00:05 Vietnam time today: far older than the limit
    gid = _job(job_type, "RUNNING", f"{job_type}:{DAY}:ghost", created=early, started=early)
    with db.read() as c:
        _blocking, stale = hg.active_jobs(c, (job_type,))
    assert gid in {j["id"] for j in stale}                         # the heavy guard's own verdict: a ghost
    c = _check(_preview(ready), "BUSY_TODAY")
    assert c["ok"] is True and c["reason"] is None
    # a fresh row of today next to it still blocks (only the ghost is left out)
    jid = _job(job_type, "RUNNING", f"{job_type}:{DAY}:live", started=timeutil.now_iso())
    c = _check(_preview(ready), "BUSY_TODAY")
    assert c["ok"] is False and [j["id"] for j in c["params"]["jobs"]] == [jid]


def test_a_ghost_spike_row_of_today_is_not_busy_but_still_refused_as_a_ghost(ready, monkeypatch):
    """FIX3 (G2): a ghost SPIKE_LINES row of today is not SPIKE_RUN_BUSY_TODAY; the run is refused with
    HEAVY_JOB_GHOST_ROW (submit returns it), never a second job."""
    from app.api import background as bg
    _at(23, 30)
    early = "2026-11-24T17:05:00+00:00"
    gid = _job("SPIKE_LINES", "RUNNING", f"SPIKE_LINES:{DAY}:ghost", created=early, started=early)
    assert _check(_preview(ready), "BUSY_TODAY")["ok"] is True
    monkeypatch.setattr(bg, "submit", lambda *a, **k: {"id": gid, "job_type": "SPIKE_LINES", "status": "RUNNING",
                                                       "already_active": True})
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "HEAVY_JOB_GHOST_ROW" and gid in r.json()["detail"]


def test_the_effects_say_a_full_run_repairs_partly_written_flags(ready):
    e = next(x for x in _preview(ready)["effects"] if x["code"] == "SPIKE_RUN_EFFECT_PARTIAL_FIX")
    assert "tự sửa cờ ghi dở" in e["vi"] and "vài ngày gần nhất" in e["vi"] and "repairs" in e["en"]


def test_another_heavy_job_blocks(ready):
    # created yesterday (so not BUSY_TODAY), its thread mark is fresh: the heavy guard refuses it
    jid = _job("CANDIDATE_TRAIN", "RUNNING", "CANDIDATE_TRAIN:2026-11-23", created="2026-11-24T10:00:00+00:00",
               started=timeutil.now_iso())
    pv = _preview(ready)
    c = _check(pv, "HEAVY_GUARD")
    assert c["ok"] is False and c["reason"] == "HEAVY_JOB_RUNNING" and jid in c["detail"] and pv["can_run"] is False
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "HEAVY_JOB_RUNNING" and _spike_jobs() == []


def test_forbidden_window_blocks(ready):
    _at(1, 0, day=26)                                         # 01:00 Vietnam: today is 26/11 (the only day allowed)
    _job("D1_SYNC", "SUCCEEDED", "D1_SYNC:2026-11-26")
    pv = _preview(ready, date="2026-11-26")
    assert _check(pv, "HEAVY_GUARD")["reason"] == "FORBIDDEN_WINDOW" and pv["can_run"] is False
    r = _run(ready, date="2026-11-26", confirm="CHAY-SPIKE-2026-11-26")
    assert r.status_code == 409 and r.json()["code"] == "FORBIDDEN_WINDOW" and _spike_jobs() == []


def test_low_ram_blocks(ready, monkeypatch):
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 1000.0, "free_commit_mb": 20000.0})
    assert _check(_preview(ready), "HEAVY_GUARD")["reason"] == "LOW_FREE_RAM"
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "LOW_FREE_RAM" and _spike_jobs() == []


def test_low_commit_uses_the_higher_of_the_two_thresholds(ready, monkeypatch):
    ss.update("schedule", {"ops_min_free_commit_mb": 1024}, note="test")
    monkeypatch.setattr(spike_lines, "min_commit_mb", lambda conn=None: 4096)
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": 8000.0, "free_commit_mb": 3000.0})
    c = _check(_preview(ready), "HEAVY_GUARD")
    assert c["reason"] == "LOW_FREE_COMMIT" and c["params"]["need_mb"] == 4096


def test_unreadable_memory_never_blocks_but_is_reported(ready, monkeypatch):
    monkeypatch.setattr(hg, "read_resources", lambda: {"free_ram_mb": None, "free_commit_mb": None})
    pv = _preview(ready)
    c = _check(pv, "RESOURCES_READ")
    assert c["ok"] is None and "free_ram_mb" in c["detail"] and pv["can_run"] is True


def test_ops_lock_file_blocks(ready):
    (ready["run"] / "OPS_LOCK").write_text("{}", encoding="ascii")
    pv = _preview(ready)
    assert _check(pv, "HEAVY_GUARD")["reason"] == "OPS_LOCK_PRESENT"
    # FIX1 #6: the lock is named (variable + file name), its path is never sent back
    assert pv["ops_locks"] == [{"env": "DF_RUN_DIR", "name": "OPS_LOCK"}] and str(ready["run"]) not in json.dumps(pv)
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "OPS_LOCK_PRESENT" and _spike_jobs() == []
    assert str(ready["run"]) not in r.text and r.json()["params"]["locks"] == [{"env": "DF_RUN_DIR", "name": "OPS_LOCK"}]


def test_locks_not_checked_are_said_not_hidden(ready, monkeypatch):
    monkeypatch.setattr(hl, "_lock_files", lambda: [])
    pv = _preview(ready)
    assert pv["ops_lock_checked"] is False and _check(pv, "OPS_LOCK")["ok"] is None and pv["can_run"] is True


# ------------------------------------------------------------------ run
@pytest.mark.parametrize("confirm,reason", [(None, REASON), ("", REASON), (PHRASE.lower(), REASON),
                                            ("CHAY-SPIKE-2026-11-24", REASON), ("CHAY-SPIKE", REASON),
                                            (PHRASE, None), (PHRASE, "ngan"), (PHRASE, "   ngan      ")])
def test_run_needs_the_typed_text_and_a_reason(ready, confirm, reason):
    before = _counts()
    r = _run(ready, confirm=confirm, reason=reason)
    assert r.status_code == 422 and r.json()["code"] == "CONFIRM_REQUIRED_1416"
    assert r.json()["params"]["confirm_text"] == PHRASE
    assert _counts() == before and ready["executed"] == []


def test_run_starts_exactly_one_job_with_the_day_and_writes_the_audit(ready):
    audits = _count("audit_log")
    r = _run(ready)
    assert r.status_code == 202, r.text
    j = r.json()
    assert j["already_active"] is False and j["date"] == DAY and j["message"]["code"] == "SPIKE_RUN_STARTED"
    rows = _spike_jobs()
    assert len(rows) == 1 and rows[0]["id"] == j["job"]["id"]
    assert rows[0]["trigger"] == "MANUAL" and rows[0]["idempotency_key"].startswith("SPIKE_LINES:MANUAL:")
    assert json.loads(rows[0]["result_json"])["params"] == {"business_date": DAY}
    assert ready["executed"] == [{"job_type": "SPIKE_LINES", "key": rows[0]["idempotency_key"], "trigger": "MANUAL",
                                  "params": {"business_date": DAY}}]
    assert _count("audit_log") == audits + 1
    with db.read() as c:
        a = db.one(c, "SELECT action, entity_type, details_json FROM audit_log ORDER BY rowid DESC LIMIT 1")
    d = json.loads(a["details_json"])
    assert a["action"] == "SPIKE_RUN" and a["entity_type"] == "heavy_work"
    assert d["date"] == DAY and d["reason"] == REASON and d["job_id"] == j["job"]["id"] and d["who"] == "UI"
    assert ready["estimates"] == []                                        # the run never calls BigQuery itself


def test_a_second_click_is_refused_while_the_first_job_of_today_is_under_way(ready):
    """FIX1 Q2 (c): the first job (PENDING: the fake runner never ends it) is a SPIKE_LINES job of today."""
    first = _run(ready).json()
    second = _run(ready)
    assert second.status_code == 409 and second.json()["code"] == "SPIKE_RUN_BUSY_TODAY"
    assert second.json()["params"]["jobs"][0]["id"] == first["job"]["id"]
    assert len(_spike_jobs()) == 1 and len(ready["executed"]) == 1
    with db.read() as c:
        rows = db.rows(c, "SELECT details_json FROM audit_log WHERE action='SPIKE_RUN' ORDER BY rowid")
    assert [json.loads(x["details_json"])["already_active"] for x in rows] == [False]


def test_a_spike_job_of_yesterday_still_under_way_is_returned_as_it_is(ready):
    jid = _job("SPIKE_LINES", "RUNNING", "SPIKE_LINES:2026-11-24", created="2026-11-24T10:00:00+00:00",
               started=timeutil.now_iso())
    r = _run(ready)
    assert r.status_code == 202 and r.json()["already_active"] is True and r.json()["job"]["id"] == jid
    assert r.json()["message"]["code"] == "SPIKE_RUN_ALREADY_ACTIVE" and ready["executed"] == []


def test_a_ghost_row_returned_by_submit_is_refused_with_its_own_code(ready, monkeypatch):
    """Optional R1 #6: submit returns an active row that no thread runs (a ghost): say so, not ALREADY_ACTIVE."""
    from app.api import background
    gid = _job("SPIKE_LINES", "RUNNING", "SPIKE_LINES:2026-11-20", created="2026-11-20T01:00:00+00:00",
               started="2026-11-20T01:00:00+00:00")
    monkeypatch.setattr(background, "submit", lambda *a, **k: {"id": gid, "job_type": "SPIKE_LINES",
                                                              "status": "RUNNING", "already_active": True})
    r = _run(ready)
    assert r.status_code == 409 and r.json()["code"] == "HEAVY_JOB_GHOST_ROW" and gid in r.json()["detail"]


def test_a_past_day_run_is_refused(ready):
    _job("D1_SYNC", "SUCCEEDED", "D1_SYNC:2026-11-22")
    r = _run(ready, date="2026-11-22")
    assert r.status_code == 422 and r.json()["code"] == "SPIKE_RUN_DATE_TOO_OLD" and ready["executed"] == []


def test_overlong_confirm_or_reason_is_refused_and_the_reason_is_cut_in_the_audit(ready):
    """FIX1 #7: confirm <= 64, reason <= 1000 characters (422); the audit keeps at most 500."""
    r = ready["client"].post("/api/spike-lines/run", json={"date": DAY, "confirm": PHRASE + "x" * 64, "reason": REASON})
    assert r.status_code == 422 and _spike_jobs() == []
    r = ready["client"].post("/api/spike-lines/run", json={"date": DAY, "confirm": PHRASE, "reason": "a" * 1001})
    assert r.status_code == 422 and _spike_jobs() == []
    r = _run(ready, reason="b" * 900)
    assert r.status_code == 202
    with db.read() as c:
        a = db.one(c, "SELECT details_json FROM audit_log WHERE action='SPIKE_RUN' ORDER BY rowid DESC LIMIT 1")
    assert json.loads(a["details_json"])["reason"] == "b" * 500


def test_an_audit_failure_after_the_start_is_not_a_500(ready, monkeypatch):
    """FIX1 #8: the job has started; the answer says the audit row is missing (audit_logged false)."""
    def boom(*a, **k):
        raise RuntimeError("audit unavailable")
    monkeypatch.setattr(hg, "note_event", boom)
    r = _run(ready)
    assert r.status_code == 202 and r.json()["audit_logged"] is False and len(_spike_jobs()) == 1
    assert r.json()["already_active"] is False


def test_the_audit_flag_is_true_when_written(ready):
    assert _run(ready).json()["audit_logged"] is True


def test_run_with_extra_fields_is_refused(ready):
    r = ready["client"].post("/api/spike-lines/run", json={"date": DAY, "confirm": PHRASE, "reason": REASON,
                                                            "initial": True})
    assert r.status_code == 422 and _spike_jobs() == []


# ------------------------------------------------------------------ information: rows of the day, duration estimate
def test_existing_runs_of_the_day_are_listed(ready):
    sched = _job("SPIKE_LINES", "FAILED", f"SPIKE_LINES:{DAY}")
    man = _job("SPIKE_LINES", "SUCCEEDED", "SPIKE_LINES:MANUAL:aa", result={"params": {"business_date": DAY}})
    _job("SPIKE_LINES", "SUCCEEDED", "SPIKE_LINES:MANUAL:bb", result={"params": {"business_date": "2026-11-24"}})
    _job("SPIKE_LINES", "SUCCEEDED", "SPIKE_LINES:2026-11-24")
    pv = _preview(ready)
    assert {r["id"] for r in pv["existing_runs"]} == {sched, man}
    assert f"SPIKE_LINES:{DAY} FAILED" in _check(pv, "EXISTING_RUNS")["detail"]
    assert pv["can_run"] is True                                           # finished rows never block


def test_duration_estimate_is_the_median_of_the_latest_later_night_runs(ready):
    def done(minutes, i, full=False):
        start = f"2026-11-{10 + i:02d}T01:00:00+00:00"
        end = f"2026-11-{10 + i:02d}T01:{minutes:02d}:00+00:00"
        _job("SPIKE_LINES", "SUCCEEDED", f"SPIKE_LINES:2026-11-{10 + i:02d}", created=start, started=start, finished=end,
             result={"params": {}, "result": {"status": "DONE", "flags": {"full": full}}})
    for i, m in enumerate((10, 20, 30)):
        done(m, i)
    done(59, 5, full=True)                                                 # a first full run: not counted
    _job("SPIKE_LINES", "FAILED", "SPIKE_LINES:2026-11-20", started="2026-11-20T01:00:00+00:00",
         finished="2026-11-20T01:45:00+00:00")                            # failed: not counted
    pv = _preview(ready)
    assert pv["estimate_seconds"] == 20 * 60 and pv["estimate_runs"] == 3 and pv["estimate_max_runs"] == 6


def test_at_most_six_runs_make_the_estimate(ready):
    for i in range(8):
        start = f"2026-11-{10 + i:02d}T01:00:00+00:00"
        _job("SPIKE_LINES", "SUCCEEDED", f"SPIKE_LINES:2026-11-{10 + i:02d}", created=start, started=start,
             finished=f"2026-11-{10 + i:02d}T01:{10 + i:02d}:00+00:00", result={"result": {"status": "DONE"}})
    pv = _preview(ready)
    assert pv["estimate_runs"] == 6 and pv["estimate_seconds"] == round((14.5 * 60))   # minutes 12..17, median 14.5


# ------------------------------------------------------------------ messages, routes
def test_the_new_codes_have_both_languages():
    for code in NEW_CODES:
        vi, en = CATALOG[code]
        assert vi.strip() and en.strip() and vi != en


def test_the_estimate_route_is_unchanged_and_no_get_on_the_new_routes(ready):
    assert ready["client"].get("/api/spike-lines/run").status_code in (404, 405)
    assert ready["client"].get("/api/spike-lines/run/preview").status_code in (404, 405)
