"""1.4.16 lot C: the SPIKE_LINES run from the UI (card "Danh dau don dot bien"), so the user can make up a nightly SO-line
step that was missed or killed. The step itself (spike_lines.job / run: SO-line cache read from BigQuery, per customer and
per order line spike flags, demand_excess_daily) is unchanged and runs through the runner as a MANUAL job.

POST /api/spike-lines/run/preview  {date?, with_bq_estimate?}   read only: never writes, never starts a job; BigQuery is
    called (a dry run, through ops_tools_routes.spike_estimate) ONLY when with_bq_estimate is true. Returns `checks`
    [{code, ok, detail, reason, message}] (ok True / False / None = could not be checked: never blocks, the screen warns),
    `can_run`, the job rows of that day, the timeout, `estimate_seconds` (median of the last runs, never invented),
    `confirm_phrase`, `effects`, `ops_lock_checked`, `no_login_warning`.
POST /api/spike-lines/run          {date, confirm, reason}   WRITE: the typed text (heavy_guard.check_confirmation,
    CHAY-SPIKE-<today>), every check of the preview again (the screen is not trusted), then ONE job through
    background.submit("SPIKE_LINES", {"business_date": date}); a SPIKE_LINES job already under way is returned as it is
    (already_active, no second job). One audit row SPIKE_RUN (heavy_guard.note_event).

Checks (read from the code of spike_lines.py / jobs/scheduler.py, not guessed):
  DATE            YYYY-MM-DD (else 422 SPIKE_RUN_INVALID_DATE at once), not after today, not more than MAX_AGE_DAYS
                  before today (Vietnam days)
  SEL2_ENABLED    sel2_pipeline.enabled (spike_lines.run returns SKIPPED SEL2_DISABLED without it)
  SOURCE          active source BIGQUERY with a configured scope (the child refuses any other source)
  CUSTOMER_COLUMN bigquery.customer_id_column set (the child raises SPIKE_LINES_NO_CUSTOMER without it)
  D1_DONE         the D-1 load of that day succeeded: the row D1_SYNC:<day> SUCCEEDED or flows.d1_success_today for that
                  day (a regular load ending the day before) - the scheduler's own condition (_d1_ok)
  FULL_RUN_DONE   the scope has a finished full flag run (spike_lines.full_done). Without it the child flags every cached
                  line (up to spike_first_run_timeout_seconds): that mode (--initial) is not offered here
  NO_NEWER_FLAGS  the stored flags were not computed for a LATER day (full_done marker last_computed_for). A run for an
                  older day would replace the flags of its last 30 days with an older data end and the whole
                  demand_excess_daily of the scope with the one as of that day: refused (SPIKE_RUN_NEWER_FLAGS)
  EXISTING_RUNS   information only: the scheduled row SPIKE_LINES:<day> and the manual rows of that day
  HEAVY_GUARD     heavy_guard.check_can_start(("SPIKE_LINES",)), free commit need = the higher of
                  schedule.ops_min_free_commit_mb and spike_lines.min_commit_mb() (the step's own gate)
  RESOURCES_READ  None when a reading could not be taken (never blocks)
  OPS_LOCK        None when the lock files are not checked on this machine (never blocks)
A manual run has its own key SPIKE_LINES:MANUAL:<id> (api/background.submit): the scheduler does not see it, its row
SPIKE_LINES:<day> is neither replaced nor re-planned. The app has no login: anyone who has the link can press it."""
from __future__ import annotations

import json
import re
import statistics
from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from .. import db, spike_lines
from .. import settings_service as ss
from ..jobs import runner
from ..jobs.flows import d1_success_today
from ..messages import AppError, msg
from ..timeutil import parse_iso, today_vn, vn_slot
from . import background, heavy_guard
from . import held_lines_routes as hl

router = APIRouter(prefix="/api")

CONFIRM_NAME = "CHAY-SPIKE"
MAX_AGE_DAYS = 30               # the step recomputes the flags of the last 30 days (spike_lines.RECENT_DAYS)
ESTIMATE_RUNS = 6               # estimate_seconds: median of at most this many latest succeeded later-night runs
MAX_LISTED = 10                 # job rows of the day listed at most
_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STATUS = {"SPIKE_RUN_INVALID_DATE": 422, "SPIKE_RUN_DATE_IN_FUTURE": 422, "SPIKE_RUN_DATE_TOO_OLD": 422}
EFFECTS = ("SPIKE_RUN_EFFECT_PUBLISHED_UNCHANGED", "SPIKE_RUN_EFFECT_WRITES", "SPIKE_RUN_EFFECT_RERUN",
           "SPIKE_RUN_EFFECT_ONE_HEAVY", "SPIKE_RUN_EFFECT_TIMEOUT", "SPIKE_RUN_EFFECT_SCHEDULER",
           "SPIKE_RUN_EFFECT_NO_INITIAL")


class PreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: str | None = None
    with_bq_estimate: bool = False


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: str
    confirm: str | None = None
    reason: str | None = None


def _day(s: str | None) -> date:
    """The day of the body (None / empty: today, Vietnam); only the form YYYY-MM-DD of a real calendar day."""
    if s is None or not str(s).strip():
        return today_vn()
    s = str(s).strip()
    try:
        if not _ISO_DAY.match(s):
            raise ValueError(s)
        return date.fromisoformat(s)
    except ValueError:
        raise AppError("SPIKE_RUN_INVALID_DATE", 422, detail="date must be YYYY-MM-DD") from None


def _item(code: str, ok: bool | None, detail: str | None = None, reason: str | None = None, **params) -> dict:
    return {"code": code, "ok": ok, "detail": detail, "reason": reason,
            "message": msg(reason) if reason else None, "params": params}


# ------------------------------------------------------------------ read-only facts
def _d1_done(c, d: date) -> dict | None:
    r = db.one(c, "SELECT id, status FROM job_runs WHERE idempotency_key=?", (f"D1_SYNC:{d.isoformat()}",))
    if r is not None and r["status"] == "SUCCEEDED":
        return {"id": r["id"], "key": f"D1_SYNC:{d.isoformat()}"}
    hit = d1_success_today(c, vn_slot(d, "12:00"))
    return None if hit is None else {"id": hit["id"], "key": hit["key"]}


def _runs_of_day(c, d: date) -> list[dict]:
    """The scheduled row SPIKE_LINES:<day> and the manual rows whose params name that day, newest first."""
    rows = db.rows(c, "SELECT id, idempotency_key, trigger, status, created_at, started_at, finished_at, reason_code, "
                      "result_json FROM job_runs WHERE job_type=? AND (idempotency_key=? OR (idempotency_key LIKE ? AND "
                      "result_json LIKE ?)) ORDER BY created_at DESC, rowid DESC LIMIT ?",
                   (spike_lines.JOB_TYPE, spike_lines.job_key(d), f"{spike_lines.JOB_TYPE}:MANUAL:%",
                    f'%"business_date": "{d.isoformat()}"%', MAX_LISTED * 3))
    out = []
    for r in rows:
        if r["idempotency_key"] != spike_lines.job_key(d):
            try:
                params = (json.loads(r["result_json"] or "{}") or {}).get("params") or {}
            except ValueError:
                continue
            if str(params.get("business_date") or "")[:10] != d.isoformat():
                continue
        out.append({k: r[k] for k in ("id", "idempotency_key", "trigger", "status", "created_at", "started_at",
                                      "finished_at", "reason_code")})
    return out[:MAX_LISTED]


def _estimate(c) -> dict:
    """Median duration (started_at -> finished_at) of the latest succeeded SPIKE_LINES runs that were not a first full
    flag run (that mode is not offered here); None before the first one."""
    rows = db.rows(c, "SELECT started_at, finished_at, result_json FROM job_runs WHERE job_type=? AND status='SUCCEEDED' "
                      "AND started_at IS NOT NULL AND finished_at IS NOT NULL ORDER BY finished_at DESC, rowid DESC "
                      "LIMIT ?", (spike_lines.JOB_TYPE, ESTIMATE_RUNS * 5))
    secs = []
    for r in rows:
        try:
            res = (json.loads(r["result_json"] or "{}") or {}).get("result") or {}
            a, b = parse_iso(r["started_at"]), parse_iso(r["finished_at"])
        except (TypeError, ValueError):
            continue
        if a is None or b is None or b < a or res.get("status") not in (None, "DONE") or (res.get("flags") or {}).get("full"):
            continue
        secs.append((b - a).total_seconds())
        if len(secs) == ESTIMATE_RUNS:
            break
    return {"estimate_seconds": round(statistics.median(secs)) if secs else None, "estimate_runs": len(secs)}


def _timeouts(sk: str | None) -> dict:
    out = {"child_timeout_seconds": None, "job_timeout_seconds": None, "timeout_seconds": None}
    try:
        child = spike_lines.child_timeout() if sk else spike_lines.timeout_s()
        out.update(child_timeout_seconds=child, job_timeout_seconds=runner.job_timeout(spike_lines.JOB_TYPE, ss.get("schedule")),
                   timeout_seconds=child + runner.train_margin())
    except Exception:  # noqa: BLE001 - shown as unknown, never a 500 of the preview
        pass
    return out


def _need_commit_mb() -> float:
    return max(heavy_guard.thresholds()["min_free_commit_mb"], spike_lines.min_commit_mb())


def _evaluate(d: date) -> dict:
    """Every check of the preview (and of the run), read only. Returns the items, the scope key, the job rows of the
    day, the timeouts, the estimate."""
    today = today_vn()
    items = []
    if d > today:
        items.append(_item("DATE", False, f"{d} is after today {today}", "SPIKE_RUN_DATE_IN_FUTURE", today=str(today)))
    elif (today - d).days > MAX_AGE_DAYS:
        items.append(_item("DATE", False, f"{d} is more than {MAX_AGE_DAYS} days before {today}", "SPIKE_RUN_DATE_TOO_OLD",
                           max_age_days=MAX_AGE_DAYS))
    else:
        items.append(_item("DATE", True, str(d)))
    sk = None
    with db.read() as c:
        sel2 = ss.get("sel2_pipeline", c)
        source = ss.get("general", c).active_source
        bq = ss.get("bigquery", c)
        items.append(_item("SEL2_ENABLED", True, "sel2_pipeline.enabled") if sel2.enabled
                     else _item("SEL2_ENABLED", False, "sel2_pipeline.enabled=false", "SPIKE_RUN_SEL2_OFF"))
        if source != "BIGQUERY":
            items.append(_item("SOURCE", False, f"active source {source}", "SPIKE_RUN_SOURCE_NOT_BIGQUERY"))
        else:
            try:
                sk = spike_lines._scope_key()
                items.append(_item("SOURCE", True, sk))
            except AppError as e:
                items.append(_item("SOURCE", False, e.detail or e.code, e.code))
        items.append(_item("CUSTOMER_COLUMN", True, "bigquery.customer_id_column") if bq.customer_id_column
                     else _item("CUSTOMER_COLUMN", False, "bigquery.customer_id_column is not set", "SPIKE_LINES_NO_CUSTOMER"))
        d1 = _d1_done(c, d)
        items.append(_item("D1_DONE", True, f"{d1['key']} {d1['id']}") if d1
                     else _item("D1_DONE", False, f"no succeeded D-1 load of {d} (D1_SYNC:{d})", "SPIKE_RUN_D1_NOT_DONE"))
        mark = spike_lines.full_done(c, sk) if sk else None
        if sk is None:
            items.append(_item("FULL_RUN_DONE", None, "no BIGQUERY scope: not checked"))
            items.append(_item("NO_NEWER_FLAGS", None, "no BIGQUERY scope: not checked"))
        elif mark is None:
            items.append(_item("FULL_RUN_DONE", False, "the scope has no finished full flag run: --initial is not offered "
                               "here (command line / runner)", "SPIKE_RUN_NO_FULL_RUN"))
            items.append(_item("NO_NEWER_FLAGS", True, "no stored flag run"))
        else:
            items.append(_item("FULL_RUN_DONE", True, f"full run computed for {mark.get('computed_for')}"))
            last = mark.get("last_computed_for") or mark.get("computed_for")
            try:
                newer = last is not None and date.fromisoformat(str(last)[:10]) > d
            except ValueError:
                newer = None
            if newer is None:
                items.append(_item("NO_NEWER_FLAGS", None, f"unreadable marker last_computed_for={last}: not checked"))
            elif newer:
                items.append(_item("NO_NEWER_FLAGS", False, f"flags already computed for {last}, after {d}",
                                   "SPIKE_RUN_NEWER_FLAGS", last_computed_for=str(last)[:10]))
            else:
                items.append(_item("NO_NEWER_FLAGS", True, f"last flag run computed for {last}"))
        runs = _runs_of_day(c, d)
        items.append(_item("EXISTING_RUNS", True, ", ".join(f"{r['idempotency_key']} {r['status']}" for r in runs)
                           or "no SPIKE_LINES row for this day"))
        est = _estimate(c)
    unknown = []
    try:
        r = heavy_guard.check_can_start((spike_lines.JOB_TYPE,), need_free_commit_mb=_need_commit_mb())
        unknown = r.get("unknown") or []
        items.append(_item("HEAVY_GUARD", True, "no heavy job, no production window, enough free memory, no lock file"))
    except AppError as e:
        items.append(_item("HEAVY_GUARD", False, e.detail or e.code, e.code, **e.params))
    if unknown:
        items.append(_item("RESOURCES_READ", None, "could not be read: " + ", ".join(unknown)))
    if not hl.ops_lock_checked():
        items.append(_item("OPS_LOCK", None, "the operations lock files are not checked on this machine"))
    return {"items": items, "scope_key": sk, "runs": runs, "estimate": est,
            "spike_cleaning": bool(getattr(sel2, "spike_cleaning", False))}


@router.post("/spike-lines/run/preview")
def run_preview(body: PreviewBody):
    """Read only: what a run of that day would do and whether it may start now."""
    d = _day(body.date)
    ev = _evaluate(d)
    items = ev["items"]
    can_run = all(x["ok"] is not False for x in items)
    bq_estimate = None
    if body.with_bq_estimate:
        if ev["scope_key"] is None or next(x for x in items if x["code"] == "SEL2_ENABLED")["ok"] is not True:
            bq_estimate = {"skipped": True, "detail": "needs SEL2 on and a BIGQUERY scope"}
        else:
            from . import ops_tools_routes as ot
            try:
                r = ot.spike_estimate(ot.SpikeEstimateBody(date=d.isoformat()))
                bq_estimate = {k: r.get(k) for k in ("status", "read_start", "read_end", "estimated_bytes", "cap_bytes",
                                                    "estimated_gb")}
            except AppError as e:
                bq_estimate = {"error": e.to_dict()}
            except Exception as e:  # noqa: BLE001 - the preview still answers; the type only (no detail of the client)
                bq_estimate = {"error": {"code": "SPIKE_RUN_ESTIMATE_FAILED", "detail": type(e).__name__}}
    return {"date": d.isoformat(), "today": today_vn().isoformat(), "checks": items, "can_run": can_run,
            "existing_runs": ev["runs"], **_timeouts(ev["scope_key"]), **ev["estimate"],
            "estimate_max_runs": ESTIMATE_RUNS, "bq_estimate": bq_estimate, "bq_estimate_called": bq_estimate is not None
            and "skipped" not in bq_estimate, "confirm_phrase": heavy_guard.confirm_phrase(CONFIRM_NAME),
            "reason_min_length": heavy_guard.REASON_MIN, "spike_cleaning": ev["spike_cleaning"],
            "effects": [msg(x) for x in (*EFFECTS, *(() if ev["spike_cleaning"] else ("SPIKE_RUN_EFFECT_CLEANING_OFF",)))],
            "ops_lock_checked": hl.ops_lock_checked(), "ops_lock_source": hl.ops_lock_source(),
            "ops_locks": hl.ops_locks(), "no_login_warning": True, "initial_available": False}


def _active_spike() -> dict | None:
    with db.read() as c:
        blocking, _stale = heavy_guard.active_jobs(c)
    return next((j for j in blocking if j["job_type"] == spike_lines.JOB_TYPE), None)


def _job_out(row: dict) -> dict:
    return {k: row.get(k) for k in ("id", "job_type", "idempotency_key", "trigger", "status", "created_at")}


@router.post("/spike-lines/run", status_code=202)
def run(body: RunBody):
    """WRITE: starts one SPIKE_LINES job for the day (or returns the one already under way)."""
    d = _day(body.date)
    reason = heavy_guard.check_confirmation(CONFIRM_NAME, body.confirm, body.reason)
    ev = _evaluate(d)
    for x in ev["items"]:
        if x["ok"] is False and x["code"] != "HEAVY_GUARD":
            raise AppError(x["reason"], STATUS.get(x["reason"], 409), detail=x["detail"], check=x["code"], **x["params"])
    act = _active_spike()
    if act is None:
        # the guard again with its own error (code + figures), not the copy of the preview
        heavy_guard.check_can_start((spike_lines.JOB_TYPE,), need_free_commit_mb=_need_commit_mb())
        row = background.submit(spike_lines.JOB_TYPE, {"business_date": d.isoformat()})
        already = bool(row.get("already_active"))
    else:
        row, already = act, True
    heavy_guard.note_event("SPIKE_RUN", {"date": d.isoformat(), "reason": reason, "job_id": row.get("id"), "who": "UI",
                                         "already_active": already})
    return {"job": _job_out(row), "date": d.isoformat(), "already_active": already,
            "message": msg("SPIKE_RUN_ALREADY_ACTIVE" if already else "SPIKE_RUN_STARTED")}
