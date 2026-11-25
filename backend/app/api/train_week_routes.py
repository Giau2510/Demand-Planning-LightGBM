"""1.4.16 lot B: weekly / catch-up training of the SEL2 candidates from the UI (card "Hoc bu / hoc tuan mo hinh").

POST /api/training/week/preview  {origin}                   reads only: the checks, the models still missing, an estimate
POST /api/training/week/run      {origin, confirm, reason}  WRITES: starts ONE manual CANDIDATE_TRAIN job for the origin

The run goes through the application's job runner (api/background.submit("CANDIDATE_TRAIN", {"origin": ...}), trigger MANUAL,
key CANDIDATE_TRAIN:MANUAL:<hex>: the weekly model table lists it as MANUAL_UI). Nothing else is written here but the job row
(submit) and one audit row (heavy_guard.note_event). The training itself (ml/sel2/jobs.train -> sel2-train child ->
pipeline.train_week) skips a model that already has a SUCCEEDED training of that origin: a second run never trains it again.

Checks (preview lists them all; run evaluates them again, never trusting the screen, and refuses with the first that fails):
  origin       YYYY-MM-DD, the ISO weekday sel2_pipeline.retrain_weekday, not after today, within the last MAX_WEEKS
               weekly origins (Vietnam calendar)                                          TRAIN_WEEK_ORIGIN_* (422)
  SEL2 on, active source BIGQUERY (ss general.active_source, as the scheduler), an active scope
                                                                                          TRAIN_WEEK_* (409)
  a model of TRAIN_MODELS without a SUCCEEDED training of the origin                      TRAIN_WEEK_NOTHING_TO_DO (409)
  origin = today: today's D-1 has succeeded (the scheduler's own condition for the weekly training)
  origin = today: the schedule trains it itself (after D-1 and SPIKE_LINES, before the refresh): refused unless, at the
               same time, today's scheduled weekly row CANDIDATE_TRAIN:<today> has FAILED, today's SPIKE_LINES row has
               ended (exists, not PENDING / RUNNING / RETRY_WAIT) and today's Excel exists
                                                                                          TRAIN_WEEK_TODAY_LEFT_TO_SCHEDULE
  origin before today's: today's Excel exists or export_deadline passed (the scheduler's catch-up waits for it too: the
               morning refresh / Excel goes first)                                        TRAIN_WEEK_WAITS_FOR_* (409)
  origin before today's: today has no published SEL2 run and today's SPIKE_LINES is PENDING / RUNNING for less than the
               longest wait (sel2_pipeline.spike_wait_max_minutes): the refresh of today waits for it, a training now
               would come first and delay the Excel                                       TRAIN_WEEK_WAITS_FOR_SPIKE (409)
  heavy_guard: operations lock files, a heavy job under way, the production windows, free RAM / commit against the
               thresholds (its own codes, 409). A reading that cannot be taken never blocks (ok None = unknown)
The last checks and background.submit run inside heavy_guard.start_lock() (two presses at the same moment never both
pass); a row returned by submit as already active that no thread runs (a ghost) is refused with HEAVY_JOB_GHOST_ROW.
Information only (never blocks): today's SPIKE_LINES step the schedule would wait for, what the schedule plans for the current week's origin, the training flow switch (a manual run
ignores it, as every manual job), the operations locks not checked on this machine, the app has no login.

Not here: a cancel button (the app has no API to cancel a job: the runner stops the job only at its time limit,
timeout_seconds), deleting a model (an extra model never changes a published number), the forced re-run of today (the
scheduler starts it only after its own weekly / catch-up job keys: after a manual training press "Lam moi" on the daily
forecast page)."""
from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from statistics import median

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .. import db
from .. import settings_service as ss
from ..data.demand import resolve_scope
from ..jobs import runner
from ..jobs.flows import d1_success_today
from ..messages import AppError, msg
from ..jobs.flows import ACTIVE_STATUSES
from ..ml.sel2.jobs import TRAIN_MODELS, latest_export, published_run
from ..timeutil import now_utc, now_vn, parse_iso, vn_slot
from . import background, heavy_guard
from . import held_lines_routes as hl

log = logging.getLogger("df.api")
router = APIRouter(prefix="/api")

JOB_TYPE = "CANDIDATE_TRAIN"
CONFIRM_NAME = "HOC-BU"
MAX_WEEKS = 8                   # the weekly origins offered: the latest and the 7 before it (= the weekly model table)
ESTIMATE_RUNS = 6               # SUCCEEDED trainings per model the estimate is the median of
REASON_MAX = 500
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GUARD_CODES = ("OPS_LOCK_PRESENT", "HEAVY_JOB_RUNNING", "FORBIDDEN_WINDOW", "LOW_FREE_RAM", "LOW_FREE_COMMIT")


class PreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str = Field(..., max_length=20)


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str = Field(..., max_length=20)
    confirm: str | None = Field(None, max_length=100)
    reason: str | None = Field(None, max_length=REASON_MAX * 2)


# ------------------------------------------------------------------ helpers
def _check(code: str, ok: bool | None, detail: str | None = None, status: int = 409, blocks: bool = True) -> dict:
    """One line of the check table. ok None = the reading could not be taken (never blocks); blocks False = information."""
    return {"code": code, "ok": ok, "blocks": blocks, "status": status, "detail": detail, **_texts(code)}


def _texts(code: str) -> dict:
    m = msg(code)
    return {"vi": m["vi"], "en": m["en"]}


def _latest_origin(today: date, weekday: int) -> date:
    return today - timedelta(days=(today.isoweekday() - weekday) % 7)


def _parse(origin: str) -> date | None:
    if not isinstance(origin, str) or not _DAY.match(origin.strip()):
        return None
    try:
        return date.fromisoformat(origin.strip())
    except ValueError:
        return None


def _models(c, scope_key: str, origin: date) -> list[dict]:
    """Per model of TRAIN_MODELS at this origin: DONE (a SUCCEEDED training exists: it is skipped), MISSING (no attempt),
    FAILED_LAST / RUNNING (the newest attempt; RUNNING may be a row left by a stopped app: the training does not wait for
    it, it skips only SUCCEEDED models)."""
    rows = db.rows(c, "SELECT id, model, status, created_at, finished_at, detail_json FROM candidate_train_runs WHERE "
                      "scope_key=? AND origin_date=? ORDER BY created_at DESC, rowid DESC", (scope_key, origin.isoformat()))
    out = []
    for m in TRAIN_MODELS:
        mine = [r for r in rows if r["model"] == m]
        ok = next((r for r in mine if r["status"] == "SUCCEEDED"), None)
        last = mine[0] if mine else None
        state = "DONE" if ok else "MISSING" if last is None else "FAILED_LAST" if last["status"] == "FAILED" else "RUNNING"
        error = None
        if state == "FAILED_LAST":
            try:
                error = (json.loads(last["detail_json"] or "{}").get("error") or None)
            except ValueError:
                error = None
        ref = ok or last
        out.append({"model": m, "state": state, "attempts": len(mine), "training_id": ref["id"] if ref else None,
                    "finished_at": ref["finished_at"] if ref else None, "last_error": error[:300] if error else None})
    return out


def _estimate(c, scope_key: str, missing: list[str]) -> dict:
    """Median train_seconds / peak_ram_mb of the latest ESTIMATE_RUNS SUCCEEDED trainings of each missing model (this
    scope). None when a model has no measured run: nothing is guessed. train_seconds covers the training of the model only
    (pipeline._train_week starts its clock after the data load), so the whole job takes longer."""
    per = []
    for m in missing:
        rows = db.rows(c, "SELECT train_seconds, peak_ram_mb FROM candidate_train_runs WHERE scope_key=? AND model=? AND "
                          "status='SUCCEEDED' ORDER BY created_at DESC, rowid DESC LIMIT ?", (scope_key, m, ESTIMATE_RUNS))
        secs = [float(r["train_seconds"]) for r in rows if r["train_seconds"] is not None]
        rams = [float(r["peak_ram_mb"]) for r in rows if r["peak_ram_mb"] is not None]
        per.append({"model": m, "runs": len(rows), "runs_with_seconds": len(secs), "runs_with_ram": len(rams),
                    "train_seconds": round(median(secs), 1) if secs else None,
                    "peak_ram_mb": round(median(rams), 1) if rams else None})
    secs_ok = bool(per) and all(p["train_seconds"] is not None for p in per)
    rams = [p["peak_ram_mb"] for p in per if p["peak_ram_mb"] is not None]
    return {"basis": f"median of the latest {ESTIMATE_RUNS} SUCCEEDED trainings of each model (this scope)",
            "runs_max": ESTIMATE_RUNS, "per_model": per,
            "total_train_seconds": round(sum(p["train_seconds"] for p in per), 1) if secs_ok else None,
            "peak_ram_mb": max(rams) if rams and len(rams) == len(per) else None,
            "excludes_data_load": True}


def _heavy_checks() -> tuple[list[dict], AppError | None, dict]:
    """The heavy_guard conditions as lines (each one shown, not only the first), then check_can_start itself: its refusal
    is the authority (a reading may change between the two)."""
    items = []
    locks = heavy_guard.lock_names(hl.ops_locks())          # names only: a path is never sent back
    items.append(_check("OPS_LOCK_PRESENT", not locks, ", ".join(f"{x['env']}:{x['name']}" for x in locks) or None))
    with db.read() as c:
        blocking, stale = heavy_guard.active_jobs(c, (JOB_TYPE,))
        th = heavy_guard.thresholds(c)
    items.append(_check("HEAVY_JOB_RUNNING", not blocking,
                        ", ".join(f"{j['job_type']} {j['id']} {j['status']}" for j in blocking[:10]) or None))
    win = heavy_guard.forbidden_window()
    items.append(_check("FORBIDDEN_WINDOW", win is None, f"production window {win} (Vietnam time)" if win else None))
    res = heavy_guard.read_resources()
    for key, need, code in (("free_ram_mb", th["min_free_ram_mb"], "LOW_FREE_RAM"),
                            ("free_commit_mb", th["min_free_commit_mb"], "LOW_FREE_COMMIT")):
        free = res.get(key)
        items.append(_check(code, None if free is None else free >= need,
                            f"{key} {'unknown' if free is None else f'{free:g} MB'} / {need:g} MB"))
    err = None
    try:
        heavy_guard.check_can_start((JOB_TYPE,))
    except AppError as e:
        err = e
        it = next((x for x in items if x["code"] == e.code), None)
        if it is None:
            items.append(_check(e.code, False, e.detail))
        else:
            it["ok"], it["detail"] = False, e.detail
    extra = {"resources": res, "thresholds": th, "window": win, "windows": [f"{a}-{b}" for a, b in
                                                                          heavy_guard.BLOCKED_WINDOWS_VN],
             "jobs": [{k: j[k] for k in ("id", "job_type", "status")} for j in blocking[:10]],
             "stale_ignored": [{k: j[k] for k in ("id", "job_type", "status")} for j in stale[:10]],
             "ops_locks": locks}
    return items, err, extra


def _evaluate(origin_text: str) -> dict:
    """Every check (reads only). Returns the preview body plus the private `_guard_error` (heavy_guard's own AppError)."""
    now = now_vn()
    today = now.date()
    checks: list[dict] = []
    origin = _parse(origin_text)
    with db.read() as c:
        sel2 = ss.get("sel2_pipeline", c)
        sched = ss.get("schedule", c)
        source = ss.get("general", c).active_source
        latest = _latest_origin(today, sel2.retrain_weekday)
        oldest = latest - timedelta(days=7 * (MAX_WEEKS - 1))
        allowed = [(latest - timedelta(days=7 * i)).isoformat() for i in range(MAX_WEEKS)]
        checks.append(_check("TRAIN_WEEK_ORIGIN_INVALID", origin is not None, None if origin else str(origin_text)[:20],
                             status=422))
        if origin is not None:
            checks.append(_check("TRAIN_WEEK_ORIGIN_WRONG_WEEKDAY", origin.isoweekday() == sel2.retrain_weekday,
                                 f"{origin} ISO weekday {origin.isoweekday()}, retrain_weekday {sel2.retrain_weekday}",
                                 status=422))
            checks.append(_check("TRAIN_WEEK_ORIGIN_IN_FUTURE", origin <= today, f"{origin} > {today}" if origin > today
                                 else None, status=422))
            checks.append(_check("TRAIN_WEEK_ORIGIN_TOO_OLD", origin >= oldest,
                                 f"{origin} < {oldest} (the last {MAX_WEEKS} weekly origins)" if origin < oldest else None,
                                 status=422))
        checks.append(_check("TRAIN_WEEK_SEL2_OFF", bool(sel2.enabled), None if sel2.enabled else "sel2_pipeline.enabled=false"))
        checks.append(_check("TRAIN_WEEK_SOURCE_NOT_BIGQUERY", source == "BIGQUERY", f"general.active_source={source}"))
        scope = None
        try:
            scope = resolve_scope(c)
        except AppError as e:
            checks.append(_check("TRAIN_WEEK_NO_ACTIVE_SCOPE", False, e.code))
        models, estimate, missing = None, None, []
        if scope is not None:
            checks.append(_check("TRAIN_WEEK_NO_ACTIVE_SCOPE", True))
            if origin is not None:
                models = _models(c, scope["scope_key"], origin)
                missing = [m["model"] for m in models if m["state"] != "DONE"]
                checks.append(_check("TRAIN_WEEK_NOTHING_TO_DO", bool(missing),
                                     None if missing else f"every model of {origin} has a SUCCEEDED training"))
                estimate = _estimate(c, scope["scope_key"], missing)
        spike_row = _row(c, f"SPIKE_LINES:{today.isoformat()}")
        excel = latest_export(c, today) is not None
        if origin is not None and origin == today:
            d1 = db.one(c, "SELECT status FROM job_runs WHERE idempotency_key=?", (f"D1_SYNC:{today.isoformat()}",))
            ok = (d1 or {}).get("status") == "SUCCEEDED" or d1_success_today(c, now) is not None
            checks.append(_check("TRAIN_WEEK_WAITS_FOR_D1", ok, None if ok else f"no SUCCEEDED D-1 load of {today}"))
            weekly = _row(c, f"{JOB_TYPE}:{today.isoformat()}")
            failed = (weekly or {}).get("status") == "FAILED"
            spike_ended = spike_row is not None and spike_row["status"] not in ACTIVE_STATUSES
            ok = failed and spike_ended and excel
            checks.append(_check("TRAIN_WEEK_TODAY_LEFT_TO_SCHEDULE", ok, None if ok else
                                 f"weekly row {(weekly or {}).get('status') or 'none'} (needs FAILED), SPIKE_LINES "
                                 f"{(spike_row or {}).get('status') or 'none'} (needs ended), Excel of {today} "
                                 f"{'exists' if excel else 'missing'} (needs it)"))
        elif origin is not None and origin < today:
            deadline = vn_slot(today, sel2.export_deadline)
            ok = now >= deadline or excel
            checks.append(_check("TRAIN_WEEK_WAITS_FOR_EXCEL", ok,
                                 None if ok else f"no Excel of {today} yet; export_deadline {sel2.export_deadline}"))
            waits = False
            if spike_row is not None and spike_row["status"] in ("PENDING", "RUNNING") \
                    and published_run(c, today) is None:
                at = _mark(spike_row["created_at"])
                waits = at is not None and now_utc() - at < heavy_guard._wait_max(c)
            checks.append(_check("TRAIN_WEEK_WAITS_FOR_SPIKE", not waits, None if not waits else
                                 f"SPIKE_LINES:{today} {spike_row['status']}, no published SEL2 run of {today}"))
        try:
            waiting = next((w for w in heavy_guard.waiting(c, now) if w["job_type"] == JOB_TYPE), None)
        except Exception:  # noqa: BLE001 - information only
            log.warning("train week: schedule view unreadable", exc_info=True)
            waiting = None
    heavy, guard_error, extra = _heavy_checks()
    checks.extend(heavy)
    # ---- information (never blocks)
    if waiting and waiting.get("wait_for") == "SPIKE_LINES":
        checks.append(_check("TRAIN_WEEK_INFO_SPIKE_LINES", None, waiting.get("detail"), blocks=False))
    plans = origin is not None and origin == latest and waiting is not None \
        and waiting.get("state") in ("WAIT", "NOT_WAITING", "ALREADY_PLANNED")
    if plans:
        checks.append(_check("TRAIN_WEEK_INFO_SCHEDULE_PLANS_IT", None,
                             f"{waiting.get('state')} {waiting.get('detail') or ''}".strip(), blocks=False))
    if not sched.train_enabled:
        checks.append(_check("TRAIN_WEEK_INFO_TRAIN_FLOW_OFF", None, "schedule.train_enabled=false", blocks=False))
    if not hl.ops_lock_checked():
        checks.append(_check("TRAIN_WEEK_INFO_OPS_LOCK_NOT_CHECKED", None, None, blocks=False))
    can_run = all(x["ok"] is not False for x in checks if x["blocks"])
    effects = ["TRAIN_WEEK_EFFECT_NO_PUBLISHED_CHANGE", "TRAIN_WEEK_EFFECT_REFRESH_BY_HAND", "TRAIN_WEEK_EFFECT_REFRESH_DECIDES",
               "TRAIN_WEEK_EFFECT_SKIPS_DONE_MODELS", "TRAIN_WEEK_EFFECT_NO_CANCEL", "TRAIN_WEEK_EFFECT_NO_UNDO"]
    use = None
    if origin is not None:
        # candidates_for_day(d) reads the models of origin_of(d) and, when one is missing, those of the week before:
        # origin's models serve origin .. origin+6, and origin+7 .. origin+13 while the next week's are missing
        use = {"days_from": origin.isoformat(), "days_to": (origin + timedelta(days=6)).isoformat(),
               "fallback_to": (origin + timedelta(days=13)).isoformat()}
        effects.append("TRAIN_WEEK_EFFECT_COMING_DAYS" if origin + timedelta(days=13) >= today
                       else "TRAIN_WEEK_EFFECT_PAST_DAYS_ONLY")
    timeout = int(sel2.train_timeout_seconds) + runner.train_margin()
    return {"origin": origin.isoformat() if origin else None, "today": today.isoformat(), "now_vn": now.strftime("%H:%M"),
            "retrain_weekday": sel2.retrain_weekday, "allowed_origins": allowed, "latest_origin": latest.isoformat(),
            "scope": None if scope is None else {"scope_key": scope["scope_key"], "label": scope["label"]},
            "checks": checks, "can_run": can_run, "models": models, "missing_models": missing, "estimate": estimate,
            "models_used_for": use,
            "timeout_seconds": timeout, "child_timeout_seconds": int(sel2.train_timeout_seconds),
            "confirm_phrase": heavy_guard.confirm_phrase(CONFIRM_NAME), "reason_min_length": heavy_guard.REASON_MIN,
            "ops_lock_checked": hl.ops_lock_checked(), "ops_lock_source": hl.ops_lock_source(),
            "no_login_warning": True, "schedule_view": waiting,
            "effects": [{"code": e, **_texts(e)} for e in effects], **extra, "_guard_error": guard_error}


def _row(c, key: str) -> dict | None:
    return db.one(c, "SELECT id, status, created_at FROM job_runs WHERE idempotency_key=?", (key,))


def _mark(v):
    try:
        return parse_iso(v)
    except (TypeError, ValueError):
        return None


def _public(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


# ------------------------------------------------------------------ routes
@router.post("/training/week/preview")
def preview(body: PreviewBody):
    """Reads only: nothing is written (no job row, no audit row)."""
    return _public(_evaluate(body.origin))


@router.post("/training/week/run")
def run(body: RunBody):
    if _parse(body.origin) is None:
        raise AppError("TRAIN_WEEK_ORIGIN_INVALID", 422, detail=str(body.origin)[:20])
    reason = heavy_guard.check_confirmation(CONFIRM_NAME, body.confirm, body.reason)[:REASON_MAX]
    with heavy_guard.start_lock():                   # the last checks and the submit: one button press at a time
        r = _evaluate(body.origin)                   # every check again: the screen is never trusted
        failed = next((x for x in r["checks"] if x["blocks"] and x["ok"] is False), None)
        if failed is not None:
            g = r["_guard_error"]
            if failed["code"] in GUARD_CODES and g is not None and g.code == failed["code"]:
                raise g
            raise AppError(failed["code"], failed["status"], detail=failed["detail"], origin=r["origin"])
        origin = r["origin"]
        job = background.submit(JOB_TYPE, {"origin": origin})
        already = bool(job.get("already_active"))
        if already and job.get("id") in {j["id"] for j in r.get("stale_ignored") or []}:
            raise AppError("HEAVY_JOB_GHOST_ROW", 409, detail=f"{job.get('job_type')} {job.get('id')} {job.get('status')}: "
                           "no thread runs it", job={k: job.get(k) for k in ("id", "job_type", "status")})
    active_origin = origin
    if already:
        try:
            active_origin = (json.loads(job.get("result_json") or "{}").get("params") or {}).get("origin")
        except ValueError:
            active_origin = None
    audit = True
    try:
        heavy_guard.note_event("TRAIN_WEEK_RUN", {"origin": origin, "reason": reason, "job_id": job.get("id"),
                                                  "who": "UI", "already_active": already,
                                                  "missing_models": r["missing_models"]})
    except Exception:  # noqa: BLE001 - the job has started: the answer says the audit row is missing
        log.warning("train week: audit row not written", exc_info=True, extra={"ctx": {"job_id": job.get("id")}})
        audit = False
    code = "TRAIN_WEEK_ALREADY_ACTIVE" if already else "TRAIN_WEEK_STARTED"
    return {"job": job, "job_id": job.get("id"), "origin": origin, "already_active": already,
            "active_origin": active_origin, "missing_models": r["missing_models"], "audit_logged": audit,
            "message": msg(code), "next_steps": [{"code": c, **_texts(c)} for c in ("TRAIN_WEEK_EFFECT_REFRESH_BY_HAND",)]}
