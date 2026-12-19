"""Holiday factor learning (job HOLIDAY_LEARN, app/holiday/job.py). Nothing here applies a factor to a forecast itself: the
learning only stores the factors. With the switch holiday_effect.enabled ON (Advanced settings, default) the newest DONE
learning run is applied to the official numbers of the NEXT Excel files (holiday/adjust.py); `applied_to_forecast` in the
answers is that switch, not a constant. The data window is unchanged.

POST /api/holiday-effect/learn   {confirm: true}   WRITE: confirm must be true (CONFIRMATION_REQUIRED, 422); the active
     source must be BIGQUERY (HOLIDAY_SOURCE_NOT_SUPPORTED, 409); then, inside heavy_guard.start_lock(), the gate of every
     heavy button (heavy_guard.check_can_start: OPS_LOCK / HEAVY_LOCK, a heavy job under way, production windows, free
     RAM / commit; refused 409 with its code) and ONE manual job through background.submit (a run under way is returned
     as it is, already_active). One audit row HOLIDAY_LEARN (heavy_guard.note_event; a failure to write it after the job
     started is answered with audit_logged false).
GET  /api/holiday-effect/status    last run (any status), learned types of the newest DONE run (window, confidence,
     SKU own / group, years, last data day), history cache coverage (null without the file), running.
GET  /api/holiday-effect/factors?holiday_type=&level=ALL|FC|ABC|FC_ABC&limit=500   rows of holiday_factors of the newest
     DONE run.
Writes need the X-DF-Client header (security.LocalGuardMiddleware). The app has no login."""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from ..holiday import job
from ..messages import AppError, msg
from . import background, heavy_guard

log = logging.getLogger("df.api")
router = APIRouter(prefix="/api")


class LearnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


def _job_out(row: dict) -> dict:
    return {k: row.get(k) for k in ("id", "job_type", "idempotency_key", "trigger", "status", "created_at",
                                    "reason_code")}


@router.post("/holiday-effect/learn", status_code=202)
def holiday_effect_learn(body: LearnBody):
    if body.confirm is not True:
        raise AppError("CONFIRMATION_REQUIRED", 422)
    job.check_source()
    with heavy_guard.start_lock():                  # the check and the submit: one button press at a time
        heavy_guard.check_can_start((job.JOB_TYPE,))
        row = background.submit(job.JOB_TYPE, {})
    already = bool(row.get("already_active"))
    audit = True
    try:
        heavy_guard.note_event("HOLIDAY_LEARN", {"job_id": row.get("id"), "who": "UI", "already_active": already})
    except Exception:  # noqa: BLE001 - the job has started: the answer says the audit row is missing
        log.warning("holiday learn: audit row not written", exc_info=True, extra={"ctx": {"job_id": row.get("id")}})
        audit = False
    return {"job_id": row.get("id"), "job": _job_out(row), "already_active": already, "audit_logged": audit,
            "applied_to_forecast": job.factors_applied(),
            "message": msg("HOLIDAY_LEARN_ALREADY_ACTIVE" if already else "HOLIDAY_LEARN_STARTED")}


@router.get("/holiday-effect/status")
def holiday_effect_status():
    return job.status_view()


@router.get("/holiday-effect/factors")
def holiday_effect_factors(holiday_type: str | None = Query(None, max_length=60),
                           level: Literal["ALL", "FC", "ABC", "FC_ABC"] = "ALL",
                           limit: int = Query(500, ge=1, le=5000)):
    return job.factors_view(holiday_type, level, limit)
