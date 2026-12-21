"""Holiday calendar: migration 0014 (tables, six seeded periods + their CREATE history), service and API
(app/holiday/calendar.py, app/api/holiday_routes.py). Temporary databases only (conftest data_dir)."""
import json
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app import db, paths, timeutil
from app.holiday import calendar
from app.messages import AppError

NEW_TABLES = ("holiday_calendar", "holiday_calendar_history", "holiday_learn_runs", "holiday_factors",
              "holiday_sku_multipliers")
SEED = [  # = reports\le-tet\lich_le_seed.csv (owner, 19/12/2026)
    (2025, "Tết Dương lịch", "2025-01-01", "2025-01-01", "Chủ dự án cung cấp 19/12/2026"),
    (2025, "Tết Âm lịch", "2025-01-27", "2025-02-01", "Chủ dự án cung cấp 19/12/2026"),
    (2026, "Tết Dương lịch", "2026-01-01", "2026-01-01", "Chủ dự án cung cấp 19/12/2026"),
    (2026, "Tết Âm lịch", "2026-02-14", "2026-02-19", "Chủ dự án cung cấp 19/12/2026"),
    (2027, "Tết Dương lịch", "2027-01-01", "2027-01-01", "Chủ dự án cung cấp 19/12/2026 (kỳ cần dự báo)"),
    (2027, "Tết Âm lịch", "2027-02-04", "2027-02-09", "Chủ dự án cung cấp 19/12/2026 (kỳ cần dự báo)"),
]
MIG = "0014_holiday_effect.sql"
MIG15 = "0015_holiday_anchor.sql"                 # 1.4.18: optional anchor_date (test_holiday_anchor.py)


def reverse_0015(c) -> None:
    """The reverse statements in the header of migration 0015 (copy only)."""
    c.execute("ALTER TABLE holiday_calendar DROP COLUMN anchor_date")
    c.execute("DELETE FROM schema_migrations WHERE version = 15")


def reverse_0014(c) -> None:
    """The reverse statements in the header of migration 0014 (copy only)."""
    for t in reversed(NEW_TABLES):
        c.execute(f"DROP TABLE {t}")
    c.execute("DELETE FROM schema_migrations WHERE version = 14")


def _counts(c=None):
    own = c is None
    c = c or db.connect()
    try:
        return tuple(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                     for t in ("holiday_calendar", "holiday_calendar_history"))
    finally:
        if own:
            c.close()


def _body(**kw):
    b = {"year": 2026, "holiday_type": "Giỗ Tổ", "date_from": "2026-04-26", "date_to": "2026-04-26",
         "note": "thử", "confirm": True}
    b.update(kw)
    return b


def _schema(path):
    c = sqlite3.connect(path)
    try:
        return {(r[0], r[1], r[2]) for r in c.execute("SELECT type, name, sql FROM sqlite_master "
                                                       "WHERE name NOT LIKE 'sqlite_%'")}
    finally:
        c.close()


# --- migration

def test_migration_0014_on_a_fresh_database(tmp_path):
    fresh = tmp_path / "fresh.db"
    res = db.migrate(fresh)
    assert res["from"] == 0 and res["applied"][-2:] == [MIG, MIG15] and res["to"] == 15     # 1.4.18: + 0015
    c = sqlite3.connect(fresh)
    c.row_factory = sqlite3.Row
    try:
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert set(NEW_TABLES) <= names
        for t in ("holiday_factors", "holiday_sku_multipliers"):
            assert "WITHOUT ROWID" in c.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0].upper()
        for t in ("holiday_learn_runs", "holiday_factors", "holiday_sku_multipliers"):
            assert c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0
        cal = [dict(r) for r in c.execute("SELECT * FROM holiday_calendar ORDER BY id")]
        assert [(r["year"], r["holiday_type"], r["date_from"], r["date_to"], r["note"]) for r in cal] == SEED
        assert all(r["created_at"] == r["updated_at"] and timeutil.parse_iso(r["created_at"]).tzinfo for r in cal)
        hist = [dict(r) for r in c.execute("SELECT * FROM holiday_calendar_history ORDER BY id")]
        assert len(hist) == 6
        assert all(h["action"] == "CREATE" and h["actor"] == "system" and h["old_json"] is None for h in hist)
        assert [h["calendar_id"] for h in hist] == [r["id"] for r in cal]
        assert all(r.pop("anchor_date") is None for r in cal)          # 0015: seeded rows keep no anchor
        assert [json.loads(h["new_json"]) for h in hist] == cal
        assert [h["at"] for h in hist] == [r["created_at"] for r in cal]
    finally:
        c.close()
    again = db.migrate(fresh)
    assert again["applied"] == [] and again["to"] == 15
    assert _counts(db.connect(fresh)) == (6, 6)


def test_migration_0014_statements_run_twice_add_nothing(tmp_path):
    fresh = tmp_path / "fresh.db"
    db.migrate(fresh)
    c = db.connect(fresh)
    try:
        for stmt in db._split_sql((db.MIGRATIONS_DIR / MIG).read_text(encoding="utf-8")):
            c.execute(stmt)
        assert _counts(c) == (6, 6)
    finally:
        c.close()


def test_migration_0014_from_13_leaves_existing_tables_unchanged(tmp_path, monkeypatch):
    old_dir = tmp_path / "mig13"
    old_dir.mkdir()
    for v, p in db.available_migrations():
        if v <= 13:
            shutil.copy(p, old_dir / p.name)
    at13, fresh14 = tmp_path / "v13.db", tmp_path / "v14.db"
    with monkeypatch.context() as m:
        m.setattr(db, "MIGRATIONS_DIR", old_dir)
        assert db.migrate(at13)["to"] == 13
    before = _schema(at13)
    with monkeypatch.context() as m:
        m.setattr(paths, "db_path", lambda: at13)
        res = db.migrate(at13)
    assert res["from"] == 13 and res["applied"] == [MIG, MIG15] and res["to"] == 15    # 1.4.18: + 0015
    after = _schema(at13)
    assert before <= after                                    # every old table / index / trigger byte-identical
    assert {(t, n) for t, n, _ in after - before} == {("table", t) for t in NEW_TABLES}   # sqlite_* names excluded
    db.migrate(fresh14)
    assert _schema(fresh14) == after                          # upgrade 13 -> 14 = fresh install
    assert _counts(db.connect(at13)) == (6, 6)


# --- API: read

def test_list_order_and_suggestions(client):
    r = client.get("/api/holiday-calendar")
    assert r.status_code == 200
    d = r.json()
    assert [(i["year"], i["date_from"]) for i in d["items"]] == [
        (2027, "2027-01-01"), (2027, "2027-02-04"), (2026, "2026-01-01"), (2026, "2026-02-14"),
        (2025, "2025-01-01"), (2025, "2025-01-27")]
    assert set(d["items"][0]) == set(calendar.FIELDS)
    assert d["type_suggestions"] == ["Tết Dương lịch", "Tết Âm lịch", "Giỗ Tổ", "30/4–1/5", "2/9", "Khác"]


def test_history_newest_first_with_rowid_tie_break(client):
    # a day AFTER the real clock: the 6 migration seeds carry the real creation time, so a fixed past time would order
    # them before the two new rows only when the test runs early in the day (found 19/12/2026 13:3x VN)
    fixed = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)
    timeutil.set_now_override(lambda: fixed)
    a = client.post("/api/holiday-calendar", json=_body()).json()["item"]
    b = client.post("/api/holiday-calendar", json=_body(holiday_type="2/9", date_from="2026-09-02",
                                                         date_to="2026-09-02")).json()["item"]
    assert a["created_at"] == b["created_at"]                 # same second: only the rowid orders them
    h = client.get("/api/holiday-calendar/history").json()["items"]
    assert len(h) == 8 and [x["calendar_id"] for x in h[:2]] == [b["id"], a["id"]]
    assert h[0]["new"] == b and h[0]["old"] is None and h[0]["action"] == "CREATE"
    assert [x["actor"] for x in h[2:]] == ["system"] * 6
    assert len(client.get("/api/holiday-calendar/history?limit=3").json()["items"]) == 3
    assert client.get("/api/holiday-calendar/history?limit=0").status_code == 422


# --- API: writes

def test_create(client):
    r = client.post("/api/holiday-calendar", json=_body(holiday_type="  Giỗ Tổ  ", note=" ghi chú "))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["changed"] is True
    item = d["item"]
    assert (item["year"], item["holiday_type"], item["date_from"], item["date_to"], item["note"]) == (
        2026, "Giỗ Tổ", "2026-04-26", "2026-04-26", "ghi chú")
    assert _counts() == (7, 7)
    h = client.get("/api/holiday-calendar/history?limit=1").json()["items"][0]
    assert (h["calendar_id"], h["action"], h["old"], h["new"], h["actor"]) == (
        item["id"], "CREATE", None, item, calendar.actor())


def test_type_free_text_outside_the_suggestions(client):
    r = client.post("/api/holiday-calendar", json=_body(holiday_type="Lễ riêng của kho"))
    assert r.status_code == 200 and r.json()["item"]["holiday_type"] == "Lễ riêng của kho"


def test_year_may_be_the_year_of_the_last_day(client):
    r = client.post("/api/holiday-calendar", json=_body(year=2027, holiday_type="Khác", date_from="2026-12-30",
                                                         date_to="2027-01-02"))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("kw, code", [
    ({"confirm": False}, "CONFIRMATION_REQUIRED"),
    ({"date_from": "2026-02-30", "date_to": "2026-03-01"}, "HOLIDAY_DATE_INVALID"),
    ({"date_from": "2026/04/26"}, "HOLIDAY_DATE_INVALID"),
    ({"date_from": "20260426"}, "HOLIDAY_DATE_INVALID"),
    ({"date_to": "26/04/2026"}, "HOLIDAY_DATE_INVALID"),
    ({"date_from": "2026-04-27"}, "HOLIDAY_RANGE_INVALID"),
    ({"holiday_type": "   "}, "HOLIDAY_TYPE_INVALID"),
    ({"holiday_type": "x" * 61}, "HOLIDAY_TYPE_INVALID"),
    ({"year": 2025}, "HOLIDAY_YEAR_INVALID"),
    ({"year": 1999, "date_from": "1999-04-26", "date_to": "1999-04-26"}, "HOLIDAY_YEAR_INVALID"),
    ({"year": 2101, "date_from": "2101-04-26", "date_to": "2101-04-26"}, "HOLIDAY_YEAR_INVALID"),
    ({"note": "n" * 301}, "HOLIDAY_NOTE_TOO_LONG"),
])
def test_create_rejected_writes_nothing(client, kw, code):
    r = client.post("/api/holiday-calendar", json=_body(**kw))
    assert r.status_code == 422 and r.json()["code"] == code
    assert _counts() == (6, 6)


def test_create_limits_are_inclusive(client):
    assert client.post("/api/holiday-calendar", json=_body(holiday_type="t" * 60, note="n" * 300)).status_code == 200


def test_create_duplicate(client):
    r = client.post("/api/holiday-calendar", json=_body(year=2026, holiday_type="Tết Âm lịch",
                                                         date_from="2026-02-14", date_to="2026-02-19"))
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_DUPLICATE"
    assert _counts() == (6, 6)


def test_update(client):
    item = client.post("/api/holiday-calendar", json=_body()).json()["item"]
    r = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(note="đã sửa", date_to="2026-04-27"))
    assert r.status_code == 200, r.text
    new = r.json()["item"]
    assert r.json()["changed"] is True and (new["note"], new["date_to"]) == ("đã sửa", "2026-04-27")
    assert new["created_at"] == item["created_at"]
    h = client.get("/api/holiday-calendar/history?limit=1").json()["items"][0]
    assert (h["action"], h["old"], h["new"], h["calendar_id"]) == ("UPDATE", item, new, item["id"])
    assert _counts() == (7, 8)


def test_update_without_change_writes_no_history(client):
    item = client.post("/api/holiday-calendar", json=_body()).json()["item"]
    r = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(holiday_type=" Giỗ Tổ "))
    assert r.status_code == 200 and r.json() == {"item": item, "changed": False}
    assert _counts() == (7, 7)


@pytest.mark.parametrize("kw, status, code", [
    ({"confirm": False, "note": "khác"}, 422, "CONFIRMATION_REQUIRED"),
    ({"date_to": "2026-04-25"}, 422, "HOLIDAY_RANGE_INVALID"),
    ({"year": 2026, "holiday_type": "Tết Dương lịch", "date_from": "2026-01-01", "date_to": "2026-01-01"}, 409,
     "HOLIDAY_DUPLICATE"),
])
def test_update_rejected_writes_nothing(client, kw, status, code):
    item = client.post("/api/holiday-calendar", json=_body()).json()["item"]
    r = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(**kw))
    assert r.status_code == status and r.json()["code"] == code
    assert client.get("/api/holiday-calendar").json()["items"].count(item) == 1
    assert _counts() == (7, 7)


def test_update_and_delete_missing_row(client):
    r = client.put("/api/holiday-calendar/9999", json=_body())
    assert r.status_code == 404 and r.json()["code"] == "HOLIDAY_NOT_FOUND"
    r = client.delete("/api/holiday-calendar/9999?confirm=true")
    assert r.status_code == 404 and r.json()["code"] == "HOLIDAY_NOT_FOUND"
    assert _counts() == (6, 6)


def test_delete(client):
    item = client.post("/api/holiday-calendar", json=_body()).json()["item"]
    r = client.delete(f"/api/holiday-calendar/{item['id']}")
    assert r.status_code == 422 and r.json()["code"] == "CONFIRMATION_REQUIRED"
    assert _counts() == (7, 7)
    r = client.delete(f"/api/holiday-calendar/{item['id']}?confirm=true")
    assert r.status_code == 200 and r.json() == {"item": item, "changed": True}
    assert _counts() == (6, 8)
    h = client.get("/api/holiday-calendar/history?limit=1").json()["items"][0]
    assert (h["action"], h["old"], h["new"], h["calendar_id"]) == ("DELETE", item, None, item["id"])
    assert client.delete(f"/api/holiday-calendar/{item['id']}?confirm=true").status_code == 404


def test_writes_need_the_client_header():
    from fastapi.testclient import TestClient
    from app.main import create_app
    with TestClient(create_app()) as bare:
        assert bare.get("/api/holiday-calendar").status_code == 200
        for r in (bare.post("/api/holiday-calendar", json=_body()),
                  bare.put("/api/holiday-calendar/1", json=_body()),
                  bare.delete("/api/holiday-calendar/1?confirm=true")):
            assert r.status_code == 403 and r.json()["code"] == "CSRF_BLOCKED"
    assert _counts() == (6, 6)


# --- atomicity: a failure between the change and its history row leaves neither

@pytest.fixture
def failing_history(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("history write failed")
    monkeypatch.setattr(calendar, "_write_history", boom)


def test_failed_history_rolls_back_create(failing_history):
    with pytest.raises(RuntimeError):
        calendar.create(2026, "Giỗ Tổ", "2026-04-26", "2026-04-26", "", True)
    assert _counts() == (6, 6)


def test_failed_history_rolls_back_update_and_delete(monkeypatch):
    item = calendar.create(2026, "Giỗ Tổ", "2026-04-26", "2026-04-26", "", True)["item"]
    monkeypatch.setattr(calendar, "_write_history", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        calendar.update(item["id"], 2026, "Giỗ Tổ", "2026-04-26", "2026-04-27", "sửa", True)
    with pytest.raises(RuntimeError):
        calendar.delete(item["id"], True)
    with db.read() as c:
        assert db.one(c, "SELECT * FROM holiday_calendar WHERE id=?", (item["id"],)) == item
    assert _counts() == (7, 7)


def test_service_confirm_must_be_true():
    for confirm in (False, None, "true", 1):
        with pytest.raises(AppError) as e:
            calendar.create(2026, "Giỗ Tổ", "2026-04-26", "2026-04-26", "", confirm)
        assert e.value.code == "CONFIRMATION_REQUIRED" and e.value.status == 422
    assert _counts() == (6, 6)


# --- migration 0014: scope_key / calendar_json of the learning tables

def test_learning_tables_carry_the_scope_in_their_key(tmp_path):
    fresh = tmp_path / "fresh.db"
    db.migrate(fresh)
    c = sqlite3.connect(fresh)
    try:
        def cols(t):
            return {r[1]: (r[2], r[3], r[4], r[5]) for r in c.execute(f"PRAGMA table_info({t})")}  # type, notnull, dflt, pk
        runs = cols("holiday_learn_runs")
        assert runs["scope_key"] == ("TEXT", 1, "'BIGQUERY'", 0) and runs["calendar_json"] == ("TEXT", 1, "'[]'", 0)
        f, m = cols("holiday_factors"), cols("holiday_sku_multipliers")
        assert [n for n, v in sorted(f.items(), key=lambda x: x[1][3]) if v[3]] == [
            "run_id", "scope_key", "holiday_type", "level", "fc_id", "abc", "rel_day"]
        assert [n for n, v in sorted(m.items(), key=lambda x: x[1][3]) if v[3]] == [
            "run_id", "scope_key", "holiday_type", "fc_id", "sku_id", "phase"]
        assert f["scope_key"][:3] == m["scope_key"][:3] == ("TEXT", 1, "'BIGQUERY'")
        # the same run may hold factors of two scopes; the default scope is BIGQUERY
        c.execute("INSERT INTO holiday_factors(run_id, holiday_type, level, rel_day, factor) VALUES ('R', 'T', 'ALL', 0, 1)")
        c.execute("INSERT INTO holiday_factors(run_id, scope_key, holiday_type, level, rel_day, factor) "
                  "VALUES ('R', 'IMP-1', 'T', 'ALL', 0, 2)")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO holiday_factors(run_id, holiday_type, level, rel_day, factor) "
                      "VALUES ('R', 'T', 'ALL', 0, 3)")
        assert c.execute("SELECT scope_key, factor FROM holiday_factors ORDER BY 1").fetchall() == [
            ("BIGQUERY", 1.0), ("IMP-1", 2.0)]
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status) VALUES ('R', 'x', 'OK')")
        assert c.execute("SELECT scope_key, calendar_json FROM holiday_learn_runs").fetchone() == ("BIGQUERY", "[]")
    finally:
        c.close()


# --- type normalisation and same-type overlap

def test_type_normalised_nfc_trim_and_spaces(client):
    import unicodedata
    nfd = unicodedata.normalize("NFD", "Giỗ  Tổ\t mới ")
    assert nfd != "Giỗ Tổ mới"
    item = client.post("/api/holiday-calendar", json=_body(holiday_type=nfd)).json()["item"]
    assert item["holiday_type"] == "Giỗ Tổ mới" and calendar.norm_type(nfd) == "Giỗ Tổ mới"
    # the NFD spelling of a stored type is the same type: duplicate, and no change on update
    r = client.post("/api/holiday-calendar", json=_body(holiday_type=unicodedata.normalize("NFD", "Giỗ Tổ mới")))
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_DUPLICATE"
    r = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(holiday_type=nfd))
    assert r.json() == {"item": item, "changed": False}
    assert _counts() == (7, 7)


def test_same_type_overlap_refused_other_type_allowed(client):
    client.post("/api/holiday-calendar", json=_body(date_from="2026-04-26", date_to="2026-04-28"))
    for d_from, d_to in (("2026-04-25", "2026-04-26"), ("2026-04-28", "2026-04-30"), ("2026-04-27", "2026-04-27"),
                         ("2026-04-20", "2026-05-01")):
        r = client.post("/api/holiday-calendar", json=_body(date_from=d_from, date_to=d_to,
                                                             holiday_type=" Giỗ  Tổ "))
        assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_OVERLAP", (d_from, d_to)
    assert _counts() == (7, 7)
    # touching days do not overlap; another type may share the days
    assert client.post("/api/holiday-calendar", json=_body(date_from="2026-04-29", date_to="2026-04-29")).status_code == 200
    assert client.post("/api/holiday-calendar", json=_body(holiday_type="Khác", date_from="2026-04-26",
                                                            date_to="2026-04-28")).status_code == 200
    # a seeded Tết Âm lịch 2026 (14..19/02) overlapped by a new Tết Âm lịch period
    r = client.post("/api/holiday-calendar", json=_body(holiday_type="Tết Âm lịch", date_from="2026-02-19",
                                                         date_to="2026-02-20"))
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_OVERLAP"
    assert _counts() == (9, 9)


def test_update_skips_its_own_row_but_not_the_others(client):
    a = client.post("/api/holiday-calendar", json=_body(date_from="2026-04-26", date_to="2026-04-27")).json()["item"]
    b = client.post("/api/holiday-calendar", json=_body(date_from="2026-05-01", date_to="2026-05-02")).json()["item"]
    r = client.put(f"/api/holiday-calendar/{a['id']}", json=_body(date_from="2026-04-25", date_to="2026-04-28"))
    assert r.status_code == 200 and r.json()["changed"] is True          # overlaps only its own old days
    r = client.put(f"/api/holiday-calendar/{b['id']}", json=_body(date_from="2026-04-28", date_to="2026-05-02"))
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_OVERLAP"
    assert _counts() == (8, 9)


# --- data-check of the calendar

def test_data_check_holiday_calendar(client):
    from app import data_checks

    def status(res):
        return {x["check"]: (x["status"], x["count"]) for x in res["checks"]}

    res = data_checks.run(paths.db_path())
    st = status(res)
    for name in ("holiday_calendar_has_create", "holiday_calendar_range", "holiday_calendar_type"):
        assert st[name] == ("OK", 0)
    assert res["row_counts"]["holiday_calendar"] == 6 and res["row_counts"]["holiday_calendar_history"] == 6
    assert res["row_counts"]["holiday_factors"] == 0
    c = sqlite3.connect(paths.db_path())          # simulate corruption the code must never produce (temporary DB)
    try:
        c.execute("PRAGMA ignore_check_constraints = ON")
        ids = [r[0] for r in c.execute("SELECT id FROM holiday_calendar ORDER BY id")]
        c.execute("DELETE FROM holiday_calendar_history WHERE calendar_id = ?", (ids[0],))
        c.execute("UPDATE holiday_calendar SET date_to = '2025-01-20' WHERE id = ?", (ids[1],))
        c.execute("UPDATE holiday_calendar SET holiday_type = '  ' WHERE id = ?", (ids[2],))
        c.execute("UPDATE holiday_calendar SET holiday_type = '' WHERE id = ?", (ids[3],))
        c.commit()
    finally:
        c.close()
    res = data_checks.run(paths.db_path())
    st = status(res)
    assert res["status"] == "FAIL"
    assert st["holiday_calendar_has_create"] == ("FAIL", 1) and st["holiday_calendar_range"] == ("FAIL", 1)
    assert st["holiday_calendar_type"] == ("FAIL", 2)
    bad = next(x for x in res["checks"] if x["check"] == "holiday_calendar_has_create")
    assert bad["examples"][0][0] == ids[0]


def test_data_check_skips_the_calendar_before_migration_0014(tmp_path, monkeypatch):
    from app import data_checks
    old_dir = tmp_path / "mig13"
    old_dir.mkdir()
    for v, p in db.available_migrations():
        if v <= 13:
            shutil.copy(p, old_dir / p.name)
    at13 = tmp_path / "v13.db"
    monkeypatch.setattr(db, "MIGRATIONS_DIR", old_dir)
    db.migrate(at13)
    res = data_checks.run(at13)
    assert not [x for x in res["checks"] if x["check"].startswith("holiday_")]
    assert "holiday_calendar" not in res["row_counts"]
