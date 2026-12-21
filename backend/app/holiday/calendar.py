"""Holiday calendar kept by the user (table holiday_calendar, migration 0014).

One row = one holiday period: year, free-text holiday type, first and last Vietnam day (ISO YYYY-MM-DD, inclusive),
note. Every CREATE / UPDATE / DELETE writes one holiday_calendar_history row (old / new row as JSON, actor, UTC time)
in the SAME transaction as the change; an update that changes nothing writes nothing. Every change needs
confirm=true (CONFIRMATION_REQUIRED otherwise, nothing written). The holiday type is normalised (Unicode NFC, trimmed,
inner whitespace collapsed to one space) before it is checked, stored or compared; two periods of the same type may not
share a day (HOLIDAY_OVERLAP, 409; the learning core does not resolve such an overlap). Nothing reads this calendar for
a forecast yet.

anchor_date (migration 0015, optional): the day the relative days k of the holiday factors are counted from
(date_from <= anchor_date <= date_to, else HOLIDAY_ANCHOR_INVALID 422). Empty (None) = date_from, the behaviour before
1.4.18; it is not part of the unique key and not used by the overlap check. An update that does not give it keeps the
stored one; an explicit None / '' clears it."""
from __future__ import annotations

import getpass
import json
import re
import unicodedata
from datetime import date

from .. import db
from ..messages import AppError
from ..timeutil import now_iso

TYPE_SUGGESTIONS = ["Tết Dương lịch", "Tết Âm lịch", "Giỗ Tổ", "30/4–1/5", "2/9", "Khác"]
TYPE_MAX_LEN = 60
NOTE_MAX_LEN = 300
YEAR_MIN, YEAR_MAX = 2000, 2100
FIELDS = ("id", "year", "holiday_type", "date_from", "date_to", "note", "created_at", "updated_at", "anchor_date")
EDITABLE = ("year", "holiday_type", "date_from", "date_to", "note", "anchor_date")
_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KEEP = object()                 # update(): anchor_date not given -> the stored anchor day is kept


def actor() -> str:
    """Who changes the calendar: the Windows account running the app (single-user, local-only writes)."""
    try:
        return getpass.getuser() or "local"
    except Exception:  # noqa: BLE001
        return "local"


def _day(value, field: str) -> date:
    s = value if isinstance(value, str) else ""
    try:
        if not _ISO_DAY.match(s):
            raise ValueError(s)
        return date.fromisoformat(s)
    except ValueError:
        raise AppError("HOLIDAY_DATE_INVALID", 422, f"{field}={value!r}") from None


def norm_type(value) -> str:
    """Holiday type as stored and compared: Unicode NFC, trimmed, inner whitespace collapsed to one space."""
    return " ".join(unicodedata.normalize("NFC", value if isinstance(value, str) else "").split())


def validate(year, holiday_type, date_from, date_to, note, anchor_date=None) -> dict:
    """The checked, normalised editable fields (raises AppError 422 on the first invalid one). anchor_date None / ''
    / blank = no anchor (None)."""
    d_from, d_to = _day(date_from, "date_from"), _day(date_to, "date_to")
    if d_to < d_from:
        raise AppError("HOLIDAY_RANGE_INVALID", 422, f"date_from={date_from}, date_to={date_to}")
    anchor = None
    if not (anchor_date is None or (isinstance(anchor_date, str) and not anchor_date.strip())):
        a = anchor_date.strip() if isinstance(anchor_date, str) else anchor_date
        if not isinstance(a, str) or not _ISO_DAY.match(a):
            raise AppError("HOLIDAY_ANCHOR_INVALID", 422, f"anchor_date={anchor_date!r}")
        try:
            d_a = date.fromisoformat(a)
        except ValueError:
            raise AppError("HOLIDAY_ANCHOR_INVALID", 422, f"anchor_date={anchor_date!r}") from None
        if not d_from <= d_a <= d_to:
            raise AppError("HOLIDAY_ANCHOR_INVALID", 422, f"anchor_date={a}, date_from={date_from}, date_to={date_to}")
        anchor = d_a.isoformat()
    t = norm_type(holiday_type)
    if not t or len(t) > TYPE_MAX_LEN:
        raise AppError("HOLIDAY_TYPE_INVALID", 422, f"length={len(t)}, max={TYPE_MAX_LEN}")
    if not YEAR_MIN <= year <= YEAR_MAX or year not in (d_from.year, d_to.year):
        raise AppError("HOLIDAY_YEAR_INVALID", 422, f"year={year!r}, date_from={date_from}, date_to={date_to}")
    n = (note or "").strip()
    if len(n) > NOTE_MAX_LEN:
        raise AppError("HOLIDAY_NOTE_TOO_LONG", 422, f"length={len(n)}, max={NOTE_MAX_LEN}")
    return {"year": year, "holiday_type": t, "date_from": d_from.isoformat(), "date_to": d_to.isoformat(), "note": n,
            "anchor_date": anchor}


def _require_confirm(confirm) -> None:
    if confirm is not True:
        raise AppError("CONFIRMATION_REQUIRED", 422)


def _get(conn, cal_id: int) -> dict | None:
    return db.one(conn, f"SELECT {', '.join(FIELDS)} FROM holiday_calendar WHERE id=?", (cal_id,))


def _check_unique(conn, v: dict, except_id: int | None = None) -> None:
    """Same (normalised) type with the same days -> HOLIDAY_DUPLICATE; same type sharing at least one day ->
    HOLIDAY_OVERLAP (both 409). The row being edited (except_id) is skipped. Types compared after norm_type, so a row
    stored before the normalisation still matches."""
    rs = conn.execute("SELECT id, holiday_type, date_from, date_to FROM holiday_calendar WHERE date_from <= ? "
                      "AND date_to >= ? AND id IS NOT ? ORDER BY date_from, id",
                      (v["date_to"], v["date_from"], except_id)).fetchall()
    same = [r for r in rs if norm_type(r[1]) == v["holiday_type"]]
    for r in same:
        if (r[2], r[3]) == (v["date_from"], v["date_to"]):
            raise AppError("HOLIDAY_DUPLICATE", 409, f"id={r[0]}")
    if same:
        r = same[0]
        raise AppError("HOLIDAY_OVERLAP", 409, f"id={r[0]}, {r[2]}..{r[3]}")


def _write_history(conn, cal_id: int, action: str, old: dict | None, new: dict | None, at: str) -> None:
    conn.execute("INSERT INTO holiday_calendar_history(calendar_id, action, old_json, new_json, actor, at) "
                 "VALUES (?,?,?,?,?,?)",
                 (cal_id, action, None if old is None else json.dumps(old, ensure_ascii=False),
                  None if new is None else json.dumps(new, ensure_ascii=False), actor(), at))


def list_items() -> dict:
    with db.read() as c:
        items = db.rows(c, f"SELECT {', '.join(FIELDS)} FROM holiday_calendar ORDER BY year DESC, date_from ASC, id ASC")
    return {"items": items, "type_suggestions": list(TYPE_SUGGESTIONS)}


def history(limit: int = 100) -> dict:
    with db.read() as c:
        rs = db.rows(c, "SELECT id, calendar_id, action, old_json, new_json, actor, at FROM holiday_calendar_history "
                        "ORDER BY at DESC, rowid DESC LIMIT ?", (int(limit),))
    for r in rs:
        r["old"] = json.loads(r.pop("old_json")) if r["old_json"] else None
        r["new"] = json.loads(r.pop("new_json")) if r["new_json"] else None
    return {"items": rs}


def create(year, holiday_type, date_from, date_to, note, confirm, anchor_date=None) -> dict:
    v = validate(year, holiday_type, date_from, date_to, note, anchor_date)
    _require_confirm(confirm)
    at = now_iso()
    with db.tx() as c:
        _check_unique(c, v)
        cur = c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, "
                        "updated_at, anchor_date) VALUES (?,?,?,?,?,?,?,?)",
                        (v["year"], v["holiday_type"], v["date_from"], v["date_to"], v["note"], at, at,
                         v["anchor_date"]))
        new = _get(c, cur.lastrowid)
        _write_history(c, new["id"], "CREATE", None, new, at)
    return {"item": new, "changed": True}


def update(cal_id: int, year, holiday_type, date_from, date_to, note, confirm, anchor_date=KEEP) -> dict:
    """anchor_date KEEP (not given) = the stored anchor day is kept (checked against the new days); None / '' clears
    it."""
    keep = anchor_date is KEEP
    v = validate(year, holiday_type, date_from, date_to, note, None if keep else anchor_date)
    _require_confirm(confirm)
    at = now_iso()
    with db.tx() as c:
        old = _get(c, cal_id)
        if old is None:
            raise AppError("HOLIDAY_NOT_FOUND", 404, f"id={cal_id}")
        if keep and old["anchor_date"] is not None:
            v = validate(year, holiday_type, date_from, date_to, note, old["anchor_date"])
        if all(old[k] == v[k] for k in EDITABLE):
            return {"item": old, "changed": False}           # nothing changed: no write, no history row
        _check_unique(c, v, except_id=cal_id)
        c.execute("UPDATE holiday_calendar SET year=?, holiday_type=?, date_from=?, date_to=?, note=?, anchor_date=?, "
                  "updated_at=? WHERE id=?", (v["year"], v["holiday_type"], v["date_from"], v["date_to"], v["note"],
                                              v["anchor_date"], at, cal_id))
        new = _get(c, cal_id)
        _write_history(c, cal_id, "UPDATE", old, new, at)
    return {"item": new, "changed": True}


def delete(cal_id: int, confirm) -> dict:
    _require_confirm(confirm)
    at = now_iso()
    with db.tx() as c:
        old = _get(c, cal_id)
        if old is None:
            raise AppError("HOLIDAY_NOT_FOUND", 404, f"id={cal_id}")
        c.execute("DELETE FROM holiday_calendar WHERE id=?", (cal_id,))
        _write_history(c, cal_id, "DELETE", old, None, at)
    return {"item": old, "changed": True}
