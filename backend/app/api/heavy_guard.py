"""1.4.16 lot A: the shared gate of the heavy-job buttons (lots B and C: catch-up training, SPIKE_LINES run) and the data of
the card "Viec nang" (GET /api/heavy-work, api/weekly_training_routes.py). Platform independent (no Windows API): the RAM
readings come from jobs/resources.py (Windows and Linux).

  forbidden_window(now)       the production window (Vietnam time, end excluded; schedule.ops_blocked_windows, default
                              23:45-00:15 and 00:45-03:45, api/data_policy_routes.blocked_windows) or None
  heavy_state(conn)           read only: heavy job rows under way, what the scheduler's FORECAST_REFRESH / CANDIDATE_TRAIN
                              of today wait for, free RAM / commit, the window, the operations lock files, the thresholds
  check_can_start(...)        raises AppError 409 before a heavy job is started from a button: OPS_LOCK_PRESENT,
                              HEAVY_JOB_RUNNING, FORBIDDEN_WINDOW, LOW_FREE_RAM, LOW_FREE_COMMIT. A reading that cannot be
                              taken (None) never blocks: the result lists it in `unknown` so the screen can warn
  confirm_phrase / check_confirmation   the typed text <NAME>-<YYYY-MM-DD> (Vietnam day) + a reason of REASON_MIN
                              characters or more (CONFIRM_REQUIRED_1416, 422, with the text to type)
  note_event(kind, detail)    one row of the application's audit log (audit_log), the same record the other guarded
                              buttons write; no table is added
  start_lock()                one process-wide lock held around "check again + background.submit" by both heavy-job
                              buttons (training, SPIKE_LINES): two presses at the same moment can never both pass the gate
                              (not obtained within START_LOCK_TIMEOUT_S -> HEAVY_JOB_RUNNING, 409)
  lock_names(locks)           the lock files as {env, name}: the file NAME only (OPS_LOCK / HEAVY_LOCK), never its path

Thresholds: schedule.ops_min_free_ram_mb (default 3072) and schedule.ops_min_free_commit_mb (default 5120), read with
getattr so that a build without those keys keeps the defaults. Basis of the defaults: the owner's rule of 30/10/2026,
"a heavy job starts only when the free commit is at least 5 GB and the free RAM at least 3 GB".

Heavy job types: jobs/runner.HEAVY_TYPES (not listed here). A job row PENDING / RUNNING / RETRY_WAIT blocks, except a row
that no thread of this process runs and whose last time mark is older than data_policy_routes._stale_seconds (a ghost of a
stopped app: the same rule as the other write buttons; it is listed as stale_ignored, never hides).

The app has no login: anyone who has the link can press a write button (`banner.no_login_warning`)."""
from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import db, timeutil
from .. import settings_service as ss
from ..jobs import resources, runner
from ..jobs.flows import ACTIVE_STATUSES, _vn_day_start_utc, d1_success_today
from ..messages import AppError
from ..timeutil import VN_TZ, now_utc, now_vn, parse_iso, vn_slot
from . import held_lines_routes as hl
from .data_policy_routes import REASON_MIN, _last_mark, _stale_seconds, blocked_windows

HEAVY_TYPES = runner.HEAVY_TYPES
RAM_DEFAULT_MB = 3072           # owner 30/10/2026: free RAM >= 3 GB ...
COMMIT_DEFAULT_MB = 5120        # ... and free commit >= 5 GB before a heavy job starts
MAX_LISTED = 50                 # job rows listed at most
START_LOCK_TIMEOUT_S = 5.0      # a second press waits at most this long for the first one's check + submit
_START_LOCK = threading.Lock()


# ------------------------------------------------------------------ window
def forbidden_window(now: datetime | None = None, conn=None) -> str | None:
    """The production window `HH:MM-HH:MM` (Vietnam time) that `now` (default: now, Vietnam) is in, else None. The windows
    are schedule.ops_blocked_windows (1.4.18; default the two slots fixed here before)."""
    if now is None:
        now = now_vn()
    elif now.tzinfo is None:
        now = now.replace(tzinfo=VN_TZ)
    t = now.astimezone(VN_TZ).strftime("%H:%M")
    for a, b in blocked_windows(conn):
        if (a <= t < b) if a < b else (t >= a or t < b):
            return f"{a}-{b}"
    return None


# ------------------------------------------------------------------ resources and thresholds
def read_resources() -> dict:
    """Free physical RAM and free commit in MB (None when the platform cannot tell)."""
    snap = resources.snapshot()
    out = {}
    for key, name in (("phys_avail", "free_ram_mb"), ("commit_avail", "free_commit_mb")):
        v = snap.get(key)
        out[name] = None if v is None else round(v / resources.MB, 1)
    return out


def _positive(v, default: int) -> int:
    try:
        return int(v) if int(v) > 0 else default
    except (TypeError, ValueError):
        return default


def thresholds(conn=None) -> dict:
    try:
        s = ss.get("schedule", conn)
    except Exception:  # noqa: BLE001 - unreadable settings: the defaults
        s = None
    return {"min_free_ram_mb": _positive(getattr(s, "ops_min_free_ram_mb", RAM_DEFAULT_MB), RAM_DEFAULT_MB),
            "min_free_commit_mb": _positive(getattr(s, "ops_min_free_commit_mb", COMMIT_DEFAULT_MB), COMMIT_DEFAULT_MB),
            "basis": "owner 30/10/2026: free commit >= 5 GB and free RAM >= 3 GB before a heavy job starts"}


# ------------------------------------------------------------------ job rows
def _types(job_types) -> tuple[str, ...]:
    extra = (job_types,) if isinstance(job_types, str) else tuple(job_types or ())
    return tuple(dict.fromkeys((*HEAVY_TYPES, *extra)))


def active_jobs(c, job_types=()) -> tuple[list[dict], list[dict]]:
    """(blocking, stale_ignored) rows PENDING / RUNNING / RETRY_WAIT of the heavy types (+ job_types), newest first."""
    types = _types(job_types)
    rows = db.rows(c, f"SELECT id, job_type, status, trigger, attempt, max_attempts, created_at, started_at, stage, "
                      f"stage_updated_at, next_attempt_at, reason_code FROM job_runs WHERE job_type IN "
                      f"({','.join('?' * len(types))}) AND status IN ({','.join('?' * len(ACTIVE_STATUSES))}) "
                      "ORDER BY created_at DESC, rowid DESC", (*types, *ACTIVE_STATUSES))
    live = {j["job_id"] for j in runner.live_jobs()}
    limit = timedelta(seconds=_stale_seconds(c))
    now = now_utc()
    blocking, stale = [], []
    for r in rows:
        mark = _last_mark(r)
        began = None
        try:
            began = parse_iso(r["started_at"] or r["created_at"])
        except (TypeError, ValueError):
            pass
        item = {"id": r["id"], "job_type": r["job_type"], "status": r["status"], "trigger": r["trigger"],
                "attempt": r["attempt"], "max_attempts": r["max_attempts"], "created_at": r["created_at"],
                "started_at": r["started_at"], "elapsed_seconds": None if began is None else max(0, int((now - began).total_seconds())),
                "stage": r["stage"], "reason": r["reason_code"], "next_attempt": r["next_attempt_at"],
                "last_mark": mark.isoformat() if mark else None}
        (stale if r["id"] not in live and mark is not None and now - mark > limit else blocking).append(item)
    return blocking, stale


# ------------------------------------------------------------------ what today's jobs wait for (scheduler logic, read only)
def _row(c, key: str) -> dict | None:
    return db.one(c, "SELECT id, status, created_at, reason_code FROM job_runs WHERE idempotency_key=?", (key,))


def _wait_max(c) -> timedelta:
    from .. import spike_lines
    fn = getattr(spike_lines, "wait_max", None)          # lot D: the setting; before it the constant
    try:
        return fn(c) if callable(fn) else spike_lines.WAIT_MAX
    except Exception:  # noqa: BLE001
        return spike_lines.WAIT_MAX


def _parse(v) -> datetime | None:
    try:
        return parse_iso(v)
    except (TypeError, ValueError):
        return None


def _job(r: dict | None) -> dict | None:
    return None if r is None else {"id": r["id"], "status": r["status"]}


def _item(job_type: str, state: str, wait_for: str | None = None, detail: str | None = None, until=None,
          job: dict | None = None) -> dict:
    return {"job_type": job_type, "state": state, "wait_for": wait_for, "detail": detail,
            "until": until.isoformat() if until is not None else None, "job": job}


def waiting(c, now: datetime | None = None) -> list[dict]:
    """For today's CANDIDATE_TRAIN and FORECAST_REFRESH: NOT_APPLICABLE / DONE / ALREADY_PLANNED / WAIT / NOT_WAITING /
    NOT_PLANNED (the scheduler will not plan it again today, e.g. a failed catch-up: it is tried once per origin), the
    same conditions in the same order as jobs/scheduler.py (_plan_candidate_train, _plan_candidate_catchup,
    _plan_refresh, _plan_spike_lines_first). Reads only; never plans nor starts anything."""
    from .. import spike_lines
    from ..ml.sel2 import jobs as sel2_jobs
    now = now or now_vn()
    today = now.date()
    sched, sel2 = ss.get("schedule", c), ss.get("sel2_pipeline", c)
    source = ss.get("general", c).active_source

    def na(job_type: str, flow_on: bool) -> dict | None:
        if not sel2.enabled:
            return _item(job_type, "NOT_APPLICABLE", detail="SEL2_PIPELINE_OFF")
        if source != "BIGQUERY":
            return _item(job_type, "NOT_APPLICABLE", detail="SOURCE_NOT_BIGQUERY")
        if not flow_on:
            return _item(job_type, "NOT_APPLICABLE", detail="FLOW_SWITCH_OFF")
        return None

    k1 = f"D1_SYNC:{today.isoformat()}"
    d1_ok = (_row(c, k1) or {}).get("status") == "SUCCEEDED" or d1_success_today(c, now) is not None
    # spike cleaning ON: the refresh and the training wait for today's SO-line step (at most wait_max)
    spike_wait, spike_until, spike_detail = False, None, None
    if sel2.enabled and sched.refresh_enabled and source == "BIGQUERY" and sel2.spike_cleaning:
        r = _row(c, spike_lines.job_key(today))
        if r is not None:
            at = parse_iso(r["created_at"])
            if r["status"] in ("PENDING", "RUNNING") and at is not None and now_utc() - at < _wait_max(c):
                spike_wait, spike_until, spike_detail = True, at + _wait_max(c), f"SPIKE_LINES_{r['status']}"
        elif d1_ok:
            spike_wait, spike_detail = True, "SPIKE_LINES_NOT_STARTED_YET"

    out = []
    # ---- CANDIDATE_TRAIN
    item = na("CANDIDATE_TRAIN", sched.train_enabled)
    if item is None:
        origin = today - timedelta(days=(today.isoweekday() - sel2.retrain_weekday) % 7)
        kt = f"CANDIDATE_TRAIN:{origin.isoformat()}"
        # 1.4.16 lot G: the catch-up chain <kt>:CATCHUP, :CATCHUP2, :CATCHUP3 (jobs/scheduler.catchup_keys); rc = its
        # latest row, ra = a row of the chain under way
        from ..jobs import scheduler
        chain = [r for r in (_row(c, k) for k in scheduler.catchup_keys(kt)) if r is not None]
        rw, rc = _row(c, kt), (chain[-1] if chain else None)
        ra = next((r for r in chain if r["status"] in ACTIVE_STATUSES), None)
        if today == origin:
            if rw is not None and rw["status"] in ACTIVE_STATUSES:
                item = _item("CANDIDATE_TRAIN", "ALREADY_PLANNED", detail="WEEKLY_TRAINING_ROW_EXISTS", job=_job(rw))
            elif rw is not None and rw["status"] == "SUCCEEDED":
                item = _item("CANDIDATE_TRAIN", "DONE", detail="WEEKLY_TRAINING_SUCCEEDED", job=_job(rw))
            elif rw is not None:            # the weekly key is used once a day: no new attempt today, no catch-up today
                item = _item("CANDIDATE_TRAIN", "NOT_PLANNED", detail=f"WEEKLY_TRAINING_{rw['status']}_NOT_RETRIED_TODAY",
                             job=_job(rw))
            elif not d1_ok:
                item = _item("CANDIDATE_TRAIN", "WAIT", "D1", "WAITS_FOR_TODAYS_D1")
            elif spike_wait:
                item = _item("CANDIDATE_TRAIN", "WAIT", "SPIKE_LINES", spike_detail, spike_until)
            else:
                item = _item("CANDIDATE_TRAIN", "NOT_WAITING", detail="PLANNED_AT_THE_NEXT_SCHEDULER_TICK")
        elif ra is not None or (rw or {}).get("status") in ACTIVE_STATUSES:
            item = _item("CANDIDATE_TRAIN", "ALREADY_PLANNED", detail="CATCHUP_OR_WEEKLY_ROW_EXISTS",
                         job=_job(ra if ra is not None else rw))
        elif not sel2_jobs.models_missing(c, origin):
            item = _item("CANDIDATE_TRAIN", "DONE", detail="WEEKLY_MODELS_COMPLETE_OR_NO_SCOPE")
        elif rc is not None and (rc["status"] != "FAILED" or rc.get("reason_code") not in scheduler.CATCHUP_RETRY_REASONS
                                 or len(chain) >= len(scheduler.catchup_keys(kt))):
            # one catch-up per origin (scheduler): a finished one is not tried again; 1.4.16 lot G: except up to two
            # more after OPEN_HOURS_INVALID (here: another reason, or the extra attempts used up)
            item = _item("CANDIDATE_TRAIN", "NOT_PLANNED", detail=f"CATCHUP_{rc['status']}_NOT_RETRIED", job=_job(rc))
        elif rc is not None and any((parse_iso(r["created_at"]) or now).astimezone(VN_TZ).date() >= today
                                    for r in chain):
            item = _item("CANDIDATE_TRAIN", "NOT_PLANNED", detail="CATCHUP_RETRY_NEXT_DAY", job=_job(rc))
        elif rc is not None and now < vn_slot(today, sel2.export_deadline) and sel2_jobs.latest_export(c, today) is None:
            item = _item("CANDIDATE_TRAIN", "WAIT", "EXCEL", "CATCHUP_WAITS_FOR_TODAYS_EXCEL",
                         vn_slot(today, sel2.export_deadline), _job(rc))
        elif rc is not None:                # the scheduler checks the open hours (and window, locks, RAM) every tick
            item = _item("CANDIDATE_TRAIN", "WAIT", "OPEN_HOURS", "CATCHUP_RETRY_WAITS_FOR_OPEN_HOURS", job=_job(rc))
        elif spike_wait:
            item = _item("CANDIDATE_TRAIN", "WAIT", "SPIKE_LINES", spike_detail, spike_until)
        elif now < vn_slot(today, sel2.export_deadline) and sel2_jobs.latest_export(c, today) is None:
            item = _item("CANDIDATE_TRAIN", "WAIT", "EXCEL", "CATCHUP_WAITS_FOR_TODAYS_EXCEL",
                         vn_slot(today, sel2.export_deadline))
        else:
            item = _item("CANDIDATE_TRAIN", "NOT_WAITING", detail="CATCHUP_PLANNED_AT_THE_NEXT_SCHEDULER_TICK")
    out.append(item)
    # ---- FORECAST_REFRESH
    item = na("FORECAST_REFRESH", sched.refresh_enabled)
    if item is None:
        deadline = vn_slot(today, sched.refresh_deadline)
        origin = today - timedelta(days=(today.isoweekday() - sel2.retrain_weekday) % 7)
        # every attempt of today (the scheduler's retry interval counts from the newest one, whatever its status)
        rows = db.rows(c, "SELECT id, status, created_at FROM job_runs WHERE job_type='FORECAST_REFRESH' AND "
                          "created_at>=? ORDER BY created_at DESC, rowid DESC", (_vn_day_start_utc(now),))
        # under way: PENDING / RUNNING, and RETRY_WAIT until the deadline (after it a waiting attempt is closed)
        under_way = ("PENDING", "RUNNING") + (("RETRY_WAIT",) if now <= deadline else ())
        active = [r for r in rows if r["status"] in under_way]
        marks = [m for m in (_parse(r["created_at"]) for r in rows) if m is not None]
        retry_at = max(marks) + timedelta(minutes=sched.refresh_retry_minutes) if marks else None
        since = _parse(getattr(sched, "refresh_enabled_at", None))
        train_row = _row(c, f"CANDIDATE_TRAIN:{today.isoformat()}")
        before = now < vn_slot(today, sel2.prev_week_deadline)
        if since is not None and since > deadline:
            item = _item("FORECAST_REFRESH", "NOT_APPLICABLE", detail="SWITCHED_ON_AFTER_TODAYS_DEADLINE")
        elif sel2_jobs.published_run(c, today):
            item = _item("FORECAST_REFRESH", "DONE", detail="ALREADY_PUBLISHED")
        elif active:
            item = _item("FORECAST_REFRESH", "ALREADY_PLANNED", detail="REFRESH_ATTEMPT_UNDER_WAY", job=_job(active[0]))
        elif now > deadline:
            item = _item("FORECAST_REFRESH", "NOT_WAITING", detail="PAST_REFRESH_DEADLINE")
        elif not d1_ok:
            item = _item("FORECAST_REFRESH", "WAIT", "D1", "WAITS_FOR_TODAYS_D1")
        elif spike_wait:
            item = _item("FORECAST_REFRESH", "WAIT", "SPIKE_LINES", spike_detail, spike_until)
        elif today == origin and sched.train_enabled and before \
                and (train_row is None or train_row["status"] in ACTIVE_STATUSES):
            item = _item("FORECAST_REFRESH", "WAIT", "TRAINING", "WAITS_FOR_TODAYS_WEEKLY_TRAINING",
                         vn_slot(today, sel2.prev_week_deadline), _job(train_row))
        elif retry_at is not None and now_utc() < retry_at:
            item = _item("FORECAST_REFRESH", "WAIT", "RETRY_INTERVAL", f"LAST_ATTEMPT_{rows[0]['status']}", retry_at,
                         _job(rows[0]))
        else:
            item = _item("FORECAST_REFRESH", "NOT_WAITING", detail="PLANNED_AT_THE_NEXT_SCHEDULER_TICK")
    out.append(item)
    return out


# ------------------------------------------------------------------ the data of the card
def _window_state(now: datetime | None = None) -> dict:
    name = forbidden_window(now)
    return {"active": name is not None, "name": name, "windows": [f"{a}-{b}" for a, b in blocked_windows()],
            "now_vn": (now or now_vn()).astimezone(VN_TZ).strftime("%H:%M")}


def _locks_state() -> dict:
    # FIX3: the lock files by name only ({env, name}), never their path
    return {"ops_lock_checked": hl.ops_lock_checked(), "ops_lock_source": hl.ops_lock_source(),
            "present": lock_names(hl.ops_locks())}


def _enough(free, need) -> bool | None:
    return None if free is None else free >= need


def heavy_state(conn) -> dict:
    """GET /api/heavy-work. Reads only."""
    blocking, stale = active_jobs(conn)
    th = thresholds(conn)
    res = read_resources()
    now = now_vn()
    return {"today": now.date().isoformat(), "heavy_types": list(HEAVY_TYPES),
            "jobs": blocking[:MAX_LISTED], "jobs_total": len(blocking),
            "stale_ignored": stale[:MAX_LISTED], "stale_ignored_total": len(stale),
            "waiting": waiting(conn, now),
            "resources": {**res, "ram_ok": _enough(res["free_ram_mb"], th["min_free_ram_mb"]),
                          "commit_ok": _enough(res["free_commit_mb"], th["min_free_commit_mb"])},
            "window": _window_state(now), "locks": _locks_state(), "thresholds": th,
            "banner": {"no_login_warning": True}}


def check_can_start(job_types=(), need_free_ram_mb: float | None = None, need_free_commit_mb: float | None = None) -> dict:
    """Refuse (AppError 409) when a heavy job must not be started now. job_types: the job type(s) about to start; every
    heavy type (and these) counts as a job under way: one heavy job at a time. Returns {"unknown": [...], free_ram_mb,
    free_commit_mb}: `unknown` names the readings that could not be taken (they never block)."""
    locks = lock_names(hl.ops_locks())
    if locks:
        raise AppError("OPS_LOCK_PRESENT", 409, detail=", ".join(f"{x['env']}:{x['name']}" for x in locks), locks=locks)
    with db.read() as c:
        blocking, _stale = active_jobs(c, job_types)
        th = thresholds(c)
    if blocking:
        raise AppError("HEAVY_JOB_RUNNING", 409,
                       detail=", ".join(f"{j['job_type']} {j['id']} {j['status']}" for j in blocking[:10]),
                       jobs=[{k: j[k] for k in ("id", "job_type", "status")} for j in blocking[:10]])
    win = forbidden_window()
    if win:
        raise AppError("FORBIDDEN_WINDOW", 409, detail=f"production window {win} (Vietnam time)", window=win)
    res = read_resources()
    need_ram = th["min_free_ram_mb"] if need_free_ram_mb is None else need_free_ram_mb
    need_commit = th["min_free_commit_mb"] if need_free_commit_mb is None else need_free_commit_mb
    unknown = []
    for key, need, code in (("free_ram_mb", need_ram, "LOW_FREE_RAM"), ("free_commit_mb", need_commit, "LOW_FREE_COMMIT")):
        free = res[key]
        if free is None:
            unknown.append(key)
        elif free < need:
            raise AppError(code, 409, detail=f"{key} {free:g} MB < {need:g} MB", free_mb=free, need_mb=need)
    return {"unknown": unknown, **res}


def lock_names(locks: list[dict]) -> list[dict]:
    """{env, name} of each lock file (the variable that names it and the file name): a path is never sent back."""
    return [{"env": x.get("env"), "name": Path(str(x.get("path") or "")).name or None} for x in locks]


@contextmanager
def start_lock(timeout: float | None = None):
    """Held around the last check and background.submit of a heavy-job button (one process: the app runs one server)."""
    if not _START_LOCK.acquire(timeout=START_LOCK_TIMEOUT_S if timeout is None else timeout):
        raise AppError("HEAVY_JOB_RUNNING", 409, detail="another heavy-job button is starting a job now", starting=True)
    try:
        yield
    finally:
        _START_LOCK.release()


# ------------------------------------------------------------------ typed confirmation and the audit record
def confirm_phrase(name: str, today_vn: date | None = None) -> str:
    """The text to type: <NAME>-<YYYY-MM-DD>, the Vietnam day."""
    d = today_vn or timeutil.today_vn()
    return f"{str(name).strip().upper()}-{d.isoformat()}"


def check_confirmation(name: str, typed: str | None, reason: str | None) -> str:
    """The typed text must equal confirm_phrase(name, today) and the reason (spaces collapsed) must have REASON_MIN
    characters or more, else CONFIRM_REQUIRED_1416 (422) carrying the text to type. Returns the collapsed reason."""
    expected = confirm_phrase(name, timeutil.today_vn())
    clean = " ".join((reason or "").split())
    if (typed or "").strip() != expected or len(clean) < REASON_MIN:
        raise AppError("CONFIRM_REQUIRED_1416", 422,
                       detail=f"type {expected} and a reason of at least {REASON_MIN} characters",
                       confirm_text=expected, reason_min_length=REASON_MIN)
    return clean


def note_event(kind: str, detail: dict | str | None = None) -> None:
    """One row of the audit log (action = kind, entity heavy_work), in its own short transaction."""
    with db.tx() as c:
        db.audit(c, kind, "heavy_work", None, detail if isinstance(detail, dict) else {"detail": detail})
