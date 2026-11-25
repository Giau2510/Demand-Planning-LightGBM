"""1.4.16 FIX2: a manual run of CANDIDATE_TRAIN / SPIKE_LINES (api/background.submit, key <type>:MANUAL:<hex>,
max_attempts 1) never ends in RETRY_WAIT (retryable error, LOCKED / busy, INSUFFICIENT_MEMORY, Wait) and the scheduler
never re-runs such a key (also a row left waiting). Scheduled runs of both types and other manual jobs (D1_SYNC) keep
the old retry behaviour."""
import threading
from datetime import datetime, timedelta

import pytest

from app import db
from app import settings_service as ss
from app import timeutil
from app.api import background
from app.jobs import runner
from app.jobs.scheduler import plan
from app.ml.sel2 import jobs as sel2_jobs
from app.sync import Retryable, Wait
from app.timeutil import VN_TZ

# the runner's schedule: retries allowed (3 attempts), the flows of both job types switched ON (scheduled runs)
SCHED = ss.ScheduleSettings().model_copy(update={"max_attempts": 3, "train_enabled": True, "refresh_enabled": True,
                                                 "d1_enabled": True})
# the planning schedule: refresh OFF (no refresh planning), D-1 ON (its retries are planned)
PLAN_SCHED = ss.ScheduleSettings().model_copy(update={"d1_enabled": True})
LOW_MEMORY = {"decision": "INSUFFICIENT_MEMORY", "need_mb": 2000, "commit_avail_mb": 100, "phys_avail_mb": 100,
              "margin": runner.MEMORY_MARGIN}


@pytest.fixture
def env(monkeypatch):
    real_get = ss.get
    monkeypatch.setattr(ss, "get", lambda s, conn=None: SCHED if s == "schedule" else real_get(s, conn))
    monkeypatch.setattr(runner, "_sel2_skip", lambda job_type, trigger: None)      # conftest: sel2_pipeline OFF
    monkeypatch.setattr(runner, "job_timeout", lambda job_type, sched: 30)
    monkeypatch.setattr(runner, "memory_check", lambda job_type: {"decision": "OK"})
    state = {"handlers": {}, "calls": []}
    monkeypatch.setattr(runner, "_handlers", lambda: state["handlers"])
    return state


def _raising(state, job_type, exc):
    def h(job_id, params, cancel=None):
        state["calls"].append(job_type)
        raise exc
    state["handlers"][job_type] = h


def _ok(state, job_type):
    def h(job_id, params, cancel=None):
        state["calls"].append(job_type)
        return {"status": "DONE"}
    state["handlers"][job_type] = h


def _row(key):
    with db.read() as c:
        return db.one(c, "SELECT * FROM job_runs WHERE idempotency_key=?", (key,))


def _manual(job_type, params=None):
    r = background.submit(job_type, params or {}, wait=True)
    assert r["trigger"] == "MANUAL" and r["max_attempts"] == 1
    assert r["idempotency_key"].startswith(f"{job_type}:MANUAL:")
    return _row(r["idempotency_key"])


def _alert(code):
    with db.read() as c:
        return db.one(c, "SELECT * FROM alerts WHERE code=?", (code,))


def _retry_runs(rows):
    """Keys the scheduler plans as RETRY runs once every given row's next_attempt_at has passed."""
    due = max(timeutil.parse_iso(r["next_attempt_at"]) for r in rows) + timedelta(seconds=1)
    timeutil.set_now_override(lambda: due)
    with db.read() as c:
        acts = plan(due.astimezone(VN_TZ), PLAN_SCHED, "DEMO", None, c)
    return {a["key"] for a in acts if a["action"] == "run" and a["trigger"] == "RETRY"}


def test_the_shared_helper_matches_only_manual_training_and_spike_keys():
    assert runner.is_manual_heavy_key("CANDIDATE_TRAIN", "CANDIDATE_TRAIN:MANUAL:a1b2")
    assert runner.is_manual_heavy_key("SPIKE_LINES", "SPIKE_LINES:MANUAL:a1b2")
    assert not runner.is_manual_heavy_key("CANDIDATE_TRAIN", "CANDIDATE_TRAIN:2026-11-23")
    assert not runner.is_manual_heavy_key("CANDIDATE_TRAIN", "CANDIDATE_TRAIN:2026-11-23:CATCHUP")
    assert not runner.is_manual_heavy_key("SPIKE_LINES", "SPIKE_LINES:2026-11-25")
    assert not runner.is_manual_heavy_key("D1_SYNC", "D1_SYNC:MANUAL:a1b2")
    assert not runner.is_manual_heavy_key("TRAIN_PUBLISH", "TRAIN_PUBLISH:MANUAL:a1b2")
    assert not runner.is_manual_heavy_key("CANDIDATE_TRAIN", None)


# ---------------------------------------------------------------- (a) manual CANDIDATE_TRAIN, retryable error
@pytest.mark.parametrize("exc", [sel2_jobs.ChildError("SEL2_LOW_MEMORY", "child low memory", retryable=True),
                                 Retryable("SOURCE_INCOMPLETE", "source not ready")],
                         ids=["child_error_retryable", "retryable"])
def test_manual_training_with_a_retryable_error_ends_failed_not_waiting(env, exc):
    _raising(env, "CANDIDATE_TRAIN", exc)
    r = _manual("CANDIDATE_TRAIN", {"origin": "2026-11-23"})
    assert r["status"] == "FAILED" and r["reason_code"] == exc.code
    assert r["next_attempt_at"] is None and r["finished_at"] and r["attempt"] == 1
    assert env["calls"] == ["CANDIDATE_TRAIN"]
    # FIX3 (G1): one attempt only - the ERROR alert is named by its cause, not RETRIES_EXHAUSTED
    assert _alert(exc.code) and not _alert("RETRIES_EXHAUSTED")
    assert r["idempotency_key"] not in _retry_runs([{"next_attempt_at": timeutil.now_iso()}])


def test_manual_training_asked_to_wait_is_skipped_not_waiting(env):
    _raising(env, "CANDIDATE_TRAIN", Wait("SEL2_AVG_UNCHANGED", 600))
    r = _manual("CANDIDATE_TRAIN", {"origin": "2026-11-23"})
    assert r["status"] == "SKIPPED" and r["reason_code"] == "SEL2_AVG_UNCHANGED"
    assert r["next_attempt_at"] is None and r["finished_at"]


# ---------------------------------------------------------------- (b) LOCKED / busy
@pytest.mark.parametrize("job_type", ["CANDIDATE_TRAIN", "SPIKE_LINES"])
def test_manual_run_meeting_the_job_lock_is_skipped_not_waiting(env, job_type):
    _ok(env, job_type)
    lock = f"job:{job_type}"
    assert runner.acquire_lock(lock, 60)
    try:
        r = _manual(job_type)
    finally:
        runner.release_lock(lock)
    assert r["status"] == "SKIPPED" and r["reason_code"] == "LOCKED"
    assert r["next_attempt_at"] is None and r["finished_at"] and env["calls"] == []


def test_manual_training_while_another_heavy_job_runs_is_skipped_not_waiting(env):
    _ok(env, "CANDIDATE_TRAIN")
    gate = threading.Event()
    th = threading.Thread(target=gate.wait, args=(20,), daemon=True)
    th.start()
    runner._live["JOB-OTHER-HEAVY"] = ("TRAIN_PUBLISH", True, th)
    try:
        r = _manual("CANDIDATE_TRAIN")
    finally:
        gate.set()
        th.join(10)
        runner._live.pop("JOB-OTHER-HEAVY", None)
    assert r["status"] == "SKIPPED" and r["reason_code"] == "LOCKED" and "heavy job TRAIN_PUBLISH" in r["error"]
    assert r["next_attempt_at"] is None and env["calls"] == []


def test_a_manual_training_row_left_waiting_is_closed_when_it_meets_the_lock(env):
    _ok(env, "CANDIDATE_TRAIN")
    key = "CANDIDATE_TRAIN:MANUAL:old"
    row, _created = runner.get_or_create("CANDIDATE_TRAIN", key, "MANUAL", None, {}, 1)
    with db.tx() as c:
        c.execute("UPDATE job_runs SET status='RETRY_WAIT', attempt=1, next_attempt_at=? WHERE id=?",
                  ((timeutil.now_utc() - timedelta(minutes=1)).isoformat(), row["id"]))
    assert runner.acquire_lock("job:CANDIDATE_TRAIN", 60)
    try:
        out = runner.execute("CANDIDATE_TRAIN", key, "MANUAL", None, {})
    finally:
        runner.release_lock("job:CANDIDATE_TRAIN")
    assert out["note"] == "LOCKED" and out["status"] == "SKIPPED"
    r = _row(key)
    assert r["status"] == "SKIPPED" and r["reason_code"] == "LOCKED" and r["next_attempt_at"] is None
    assert env["calls"] == []


# ---------------------------------------------------------------- (c) INSUFFICIENT_MEMORY
@pytest.mark.parametrize("job_type,reason", [("CANDIDATE_TRAIN", "INSUFFICIENT_MEMORY"),
                                             ("SPIKE_LINES", "SPIKE_LINES_FAILED")])
def test_manual_run_without_enough_memory_ends_failed_not_waiting(env, monkeypatch, job_type, reason):
    _ok(env, job_type)
    monkeypatch.setattr(runner, "memory_check", lambda jt: dict(LOW_MEMORY))
    r = _manual(job_type)
    assert r["status"] == "FAILED" and r["reason_code"] == reason and "commit headroom" in r["error"]
    assert r["next_attempt_at"] is None and r["attempt"] == 1 and env["calls"] == []
    with db.read() as c:
        assert not db.one(c, "SELECT * FROM job_locks")                   # nothing held


# ---------------------------------------------------------------- (d) manual SPIKE_LINES
def test_manual_spike_lines_with_a_retryable_error_ends_failed(env):
    _raising(env, "SPIKE_LINES", Retryable("SOURCE_INCOMPLETE", "x"))
    r = _manual("SPIKE_LINES")
    assert r["status"] == "FAILED" and r["reason_code"] == "SPIKE_LINES_FAILED" and r["next_attempt_at"] is None
    assert _alert("SPIKE_LINES_FAILED")


def test_manual_spike_lines_asked_to_wait_is_skipped_not_waiting(env):
    _raising(env, "SPIKE_LINES", Wait("WAITING_FOR_SIGNAL", 600))
    r = _manual("SPIKE_LINES")
    assert r["status"] == "SKIPPED" and r["reason_code"] == "WAITING_FOR_SIGNAL" and r["next_attempt_at"] is None


# ---------------------------------------------------------------- (e) the scheduler never re-runs them
def test_the_scheduler_never_reruns_a_waiting_manual_training_or_spike_run():
    past = (timeutil.now_utc() - timedelta(minutes=5)).isoformat()
    keys = {"CANDIDATE_TRAIN:MANUAL:x": False, "SPIKE_LINES:MANUAL:x": False,      # older rows left waiting
            "D1_SYNC:MANUAL:x": True, "CANDIDATE_TRAIN:2026-11-23": True, "SPIKE_LINES:2026-11-25": True}
    with db.tx() as c:
        for i, k in enumerate(keys):
            c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, attempt, max_attempts, "
                      "created_at, next_attempt_at, reason_code) VALUES (?,?,?,?, 'RETRY_WAIT', 1, ?, ?, ?, 'LOCKED')",
                      (f"JOB-FIX2-{i}", k.split(":", 1)[0], k, "MANUAL" if ":MANUAL:" in k else "SCHEDULE",
                       1 if ":MANUAL:" in k else 4, timeutil.now_iso(), past))
    now = datetime.now(VN_TZ)
    with db.read() as c:
        acts = plan(now, PLAN_SCHED, "DEMO", None, c)
    runs = {a["key"] for a in acts if a["action"] == "run" and a["trigger"] == "RETRY"}
    assert runs >= {k for k, rerun in keys.items() if rerun}
    assert not runs & {k for k, rerun in keys.items() if not rerun}
    # FIX3: the only action for a waiting manual row is its closing (SKIPPED MANUAL_RUN_NOT_RETRIED), never a run
    manual = [a for a in acts if a["key"] in ("CANDIDATE_TRAIN:MANUAL:x", "SPIKE_LINES:MANUAL:x")]
    assert sorted(a["key"] for a in manual) == ["CANDIDATE_TRAIN:MANUAL:x", "SPIKE_LINES:MANUAL:x"]
    assert all(a["action"] == "close" and a["reason"] == runner.MANUAL_NOT_RETRIED for a in manual)
    assert not any(a["action"] == "close" for a in acts if a["key"] not in ("CANDIDATE_TRAIN:MANUAL:x",
                                                                          "SPIKE_LINES:MANUAL:x"))


# ---------------------------------------------------------------- (f) regression: other jobs keep retrying
def test_a_manual_d1_still_waits_for_its_retry_and_the_scheduler_reruns_it(env):
    _raising(env, "D1_SYNC", Retryable("SOURCE_INCOMPLETE", "source not ready"))
    r = _manual("D1_SYNC")
    assert r["status"] == "RETRY_WAIT" and r["reason_code"] == "SOURCE_INCOMPLETE" and r["next_attempt_at"]
    assert r["idempotency_key"] in _retry_runs([r])


def test_a_scheduled_training_with_a_retryable_error_still_waits_and_is_rerun(env):
    _raising(env, "CANDIDATE_TRAIN", sel2_jobs.ChildError("SEL2_LOW_MEMORY", "child low memory", retryable=True))
    key = "CANDIDATE_TRAIN:2026-11-23"
    out = runner.execute("CANDIDATE_TRAIN", key, "SCHEDULE", None, {"origin": "2026-11-23"})
    assert out["status"] == "RETRY_WAIT" and out["reason_code"] == "SEL2_LOW_MEMORY" and out["next_attempt_at"]
    assert key in _retry_runs([out])


def test_a_scheduled_training_without_enough_memory_still_waits(env, monkeypatch):
    _ok(env, "CANDIDATE_TRAIN")
    monkeypatch.setattr(runner, "memory_check", lambda jt: dict(LOW_MEMORY))
    out = runner.execute("CANDIDATE_TRAIN", "CANDIDATE_TRAIN:2026-11-23", "SCHEDULE", None, {"origin": "2026-11-23"})
    assert out["status"] == "RETRY_WAIT" and out["reason_code"] == "INSUFFICIENT_MEMORY" and env["calls"] == []


def test_a_scheduled_spike_run_meeting_the_lock_still_waits_and_is_rerun(env):
    _ok(env, "SPIKE_LINES")
    key = "SPIKE_LINES:2026-11-25"
    assert runner.acquire_lock("job:SPIKE_LINES", 60)
    try:
        out = runner.execute("SPIKE_LINES", key, "SCHEDULE", None, {})
    finally:
        runner.release_lock("job:SPIKE_LINES")
    assert out["note"] == "LOCKED"
    r = _row(key)
    assert r["status"] == "RETRY_WAIT" and r["reason_code"] == "LOCKED" and r["next_attempt_at"]
    assert key in _retry_runs([r])


# ---------------------------------------------------------------- FIX3: rows are closed, never left RETRY_WAIT
def _insert(key, status, attempt, max_attempts, next_attempt_at=None):
    with db.tx() as c:
        c.execute("INSERT INTO job_runs(id, job_type, idempotency_key, trigger, status, attempt, max_attempts, "
                  "created_at, next_attempt_at, reason_code) VALUES (?,?,?,?,?,?,?,?,?, 'LOCKED')",
                  (f"JOB-FIX3-{key}", key.split(":", 1)[0], key, "MANUAL" if ":MANUAL:" in key else "SCHEDULE",
                   status, attempt, max_attempts, timeutil.now_iso(), next_attempt_at))


def test_recover_interrupted_fails_a_pending_manual_training_or_spike_run_never_retry_wait(env):
    manual = ["CANDIDATE_TRAIN:MANUAL:p1", "SPIKE_LINES:MANUAL:p1"]
    others = ["CANDIDATE_TRAIN:2026-11-23", "SPIKE_LINES:2026-11-25", "D1_SYNC:MANUAL:p1"]     # regression
    for k in manual:
        _insert(k, "PENDING", 0, 1)                         # the app stopped before the run started
    for k in others:
        _insert(k, "PENDING", 0, 1 if ":MANUAL:" in k else 3)
    assert runner.recover_interrupted() == 5
    for k in manual:
        r = _row(k)
        assert (r["status"], r["reason_code"], r["stage"]) == ("FAILED", "INTERRUPTED", "INTERRUPTED"), k
        assert r["finished_at"] and r["next_attempt_at"] is None, k
    for k in others:                                        # unchanged: they wait for their retry
        r = _row(k)
        assert (r["status"], r["reason_code"]) == ("RETRY_WAIT", "INTERRUPTED"), k
        assert r["next_attempt_at"], k


def test_a_running_manual_training_is_still_failed_by_recovery(env):
    _insert("CANDIDATE_TRAIN:MANUAL:r1", "RUNNING", 1, 1)
    runner.recover_interrupted()
    assert _row("CANDIDATE_TRAIN:MANUAL:r1")["status"] == "FAILED"


def _tick(monkeypatch, now):
    """One scheduler tick; runner.execute is recorded, never run."""
    from app.jobs import scheduler as sch
    calls = []
    monkeypatch.setattr(runner, "execute", lambda *a, **k: calls.append(a[1]) or {})
    s = sch.Scheduler()
    try:
        s.tick(now, wait=True)
    finally:
        s.stop()
    return calls


def _spike_after_planned(monkeypatch, now):
    """SPIKE_LINES:<today> planned by _plan_spike_lines_after (spike cleaning OFF), D-1 and today's run assumed done."""
    from app.jobs import scheduler as sch
    monkeypatch.setattr(sch, "_d1_ok", lambda *a: True)
    monkeypatch.setattr(sel2_jobs, "published_run", lambda conn, d: {"run_id": "RUN-X"})
    acts: list = []
    with db.read() as c:
        existing = {r["idempotency_key"]: r for r in db.rows(
            c, "SELECT idempotency_key, status, next_attempt_at, created_at FROM job_runs")}
        sch._plan_spike_lines_after(now, PLAN_SCHED, c, existing, "D1_SYNC:x", acts)
    return [a for a in acts if a["action"] == "run" and a["job_type"] == "SPIKE_LINES"]


def test_one_tick_closes_waiting_manual_rows_and_spike_planning_no_longer_waits_for_them(monkeypatch):
    past = (timeutil.now_utc() - timedelta(minutes=5)).isoformat()
    future = (timeutil.now_utc() + timedelta(hours=2)).isoformat()      # an older version's retry, not due yet
    _insert("CANDIDATE_TRAIN:MANUAL:w1", "RETRY_WAIT", 0, 1, past)        # left by recover_interrupted (old code)
    _insert("CANDIDATE_TRAIN:MANUAL:w2", "RETRY_WAIT", 1, 1, future)
    _insert("SPIKE_LINES:MANUAL:w1", "RETRY_WAIT", 1, 1, past)
    now = datetime.now(VN_TZ)
    assert _spike_after_planned(monkeypatch, now) == []                   # before: counted as a training under way
    calls = _tick(monkeypatch, now)
    for k in ("CANDIDATE_TRAIN:MANUAL:w1", "CANDIDATE_TRAIN:MANUAL:w2", "SPIKE_LINES:MANUAL:w1"):
        r = _row(k)
        assert (r["status"], r["reason_code"]) == ("SKIPPED", runner.MANUAL_NOT_RETRIED), k
        assert r["next_attempt_at"] is None and r["finished_at"], k
        assert k not in calls, k
    planned = _spike_after_planned(monkeypatch, now)
    assert [a["key"] for a in planned] == [f"SPIKE_LINES:{now.date().isoformat()}"]


def test_one_tick_leaves_scheduled_and_other_manual_waiting_rows_as_before(monkeypatch):
    past = (timeutil.now_utc() - timedelta(minutes=5)).isoformat()
    keys = ["CANDIDATE_TRAIN:2026-11-23", "SPIKE_LINES:2026-11-01", "D1_SYNC:MANUAL:w1"]
    for k in keys:
        _insert(k, "RETRY_WAIT", 1, 1 if ":MANUAL:" in k else 4, past)
    now = datetime.now(VN_TZ)
    _tick(monkeypatch, now)
    for k in keys:                                  # never closed (execute is recorded only: still waiting)
        r = _row(k)
        assert (r["status"], r["reason_code"]) == ("RETRY_WAIT", "LOCKED"), k
    assert _spike_after_planned(monkeypatch, now) == []      # a scheduled training waiting still goes first
