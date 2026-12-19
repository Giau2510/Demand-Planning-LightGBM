"""Holiday calendar (migration 0014; service app/holiday/calendar.py).

GET    /api/holiday-calendar                   rows (year DESC, date_from ASC) + holiday type suggestions
GET    /api/holiday-calendar/history?limit=100 change history, newest first
POST   /api/holiday-calendar                   add a period (confirm=true)
PUT    /api/holiday-calendar/{id}              edit a period (confirm=true; no change -> no history row)
DELETE /api/holiday-calendar/{id}?confirm=true delete a period
Writes need the X-DF-Client header (security.LocalGuardMiddleware). Days are ISO YYYY-MM-DD (Vietnam calendar)."""
from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ..holiday import calendar

router = APIRouter(prefix="/api")


class HolidayBody(BaseModel):
    year: int
    holiday_type: str
    date_from: str
    date_to: str
    note: str = ""
    confirm: bool = False


@router.get("/holiday-calendar")
def holiday_calendar_list():
    return calendar.list_items()


@router.get("/holiday-calendar/history")
def holiday_calendar_history(limit: int = Query(100, ge=1, le=1000)):
    return calendar.history(limit)


@router.post("/holiday-calendar")
def holiday_calendar_create(body: HolidayBody):
    return calendar.create(body.year, body.holiday_type, body.date_from, body.date_to, body.note, body.confirm)


@router.put("/holiday-calendar/{cal_id}")
def holiday_calendar_update(cal_id: int, body: HolidayBody):
    return calendar.update(cal_id, body.year, body.holiday_type, body.date_from, body.date_to, body.note,
                           body.confirm)


@router.delete("/holiday-calendar/{cal_id}")
def holiday_calendar_delete(cal_id: int, confirm: bool = False):
    return calendar.delete(cal_id, confirm)
