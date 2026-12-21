"""Holiday calendar (migration 0014, anchor_date 0015; service app/holiday/calendar.py).

GET    /api/holiday-calendar                   rows (year DESC, date_from ASC) + holiday type suggestions
GET    /api/holiday-calendar/history?limit=100 change history, newest first
POST   /api/holiday-calendar                   add a period (confirm=true)
PUT    /api/holiday-calendar/{id}              edit a period (confirm=true; no change -> no history row)
DELETE /api/holiday-calendar/{id}?confirm=true delete a period
Writes need the X-DF-Client header (security.LocalGuardMiddleware). Days are ISO YYYY-MM-DD (Vietnam calendar).
1.4.18: a write that changed a row asks the scheduler to check the automatic learning at its next tick
(holiday/auto.request: only a marker; the due rule decides, the job is never run inside the request)."""
from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ..holiday import auto, calendar

router = APIRouter(prefix="/api")


class HolidayBody(BaseModel):
    year: int
    holiday_type: str
    date_from: str
    date_to: str
    note: str = ""
    anchor_date: str | None = None      # migration 0015: optional anchor day (empty = date_from)
    confirm: bool = False


@router.get("/holiday-calendar")
def holiday_calendar_list():
    return calendar.list_items()


@router.get("/holiday-calendar/history")
def holiday_calendar_history(limit: int = Query(100, ge=1, le=1000)):
    return calendar.history(limit)


def _requested(out: dict, reason: str) -> dict:
    if out.get("changed"):
        auto.request(reason)
    return out


@router.post("/holiday-calendar")
def holiday_calendar_create(body: HolidayBody):
    return _requested(calendar.create(body.year, body.holiday_type, body.date_from, body.date_to, body.note,
                                      body.confirm, body.anchor_date), "CALENDAR_CREATE")


@router.put("/holiday-calendar/{cal_id}")
def holiday_calendar_update(cal_id: int, body: HolidayBody):
    # anchor_date left out of the body = keep the stored anchor day; null / "" = clear it
    anchor = body.anchor_date if "anchor_date" in body.model_fields_set else calendar.KEEP
    return _requested(calendar.update(cal_id, body.year, body.holiday_type, body.date_from, body.date_to, body.note,
                                      body.confirm, anchor), "CALENDAR_UPDATE")


@router.delete("/holiday-calendar/{cal_id}")
def holiday_calendar_delete(cal_id: int, confirm: bool = False):
    return _requested(calendar.delete(cal_id, confirm), "CALENDAR_DELETE")
