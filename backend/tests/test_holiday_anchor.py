"""Holiday calendar: the optional anchor day (anchor_date, migration 0015, 1.4.18, owner decision Q5 21/12/2026).

Empty = the behaviour of 1.4.17 (k = day - date_from); set = k = day - anchor_date for learning and applying, the base
period and the excluded days staying on date_from .. date_to (reference: reports\\le-tet\\work\\le21_h6.py reanchor).
Unit / integration with fakes only: temporary databases (conftest), synthetic matrices, fake fetch; no live data."""
import hashlib
import json
import shutil
import sqlite3
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app import data_checks, db, paths, timeutil
from app.holiday import adjust, calendar, history, job, store
from app.holiday import learn as hl
from app.messages import AppError
from app.timeutil import VN_TZ

MIG15 = "0015_holiday_anchor.sql"
T = "Tết Âm lịch"
# synthetic seasons (same span as test_holiday_learn): two breaks of 5 days, anchors 2 and 3 days after date_from
S1, S2, L = np.datetime64("2025-01-28"), np.datetime64("2026-02-14"), 5
A1, A2 = S1 + hl._td(2), S2 + hl._td(3)
D0, D1 = np.datetime64("2024-12-01"), np.datetime64("2026-03-31")
WEEK = np.array([1.0, 1.1, 1.0, 0.9, 1.2, 0.8, 0.5])
EFFECT = {-2: 1.6, -1: 1.6, 0: 0.1, 1: 0.1, 2: 1.4}          # relative to the ANCHOR day


def _counts():
    with db.read() as c:
        return tuple(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                     for t in ("holiday_calendar", "holiday_calendar_history"))


def _body(**kw):
    b = {"year": 2026, "holiday_type": "Giỗ Tổ", "date_from": "2026-04-25", "date_to": "2026-04-28", "note": "",
         "confirm": True}
    b.update(kw)
    return b


def _synth(anchors=(A1, A2), n=240, seed=0):
    """n series over D0..D1 (level x weekday, Poisson); EFFECT multiplies the days around each ANCHOR."""
    rng = np.random.default_rng(seed)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    lam = rng.uniform(20, 80, n)[:, None] * WEEK[hl._weekday(dates)][None, :]
    for a in anchors:
        for k, f in EFFECT.items():
            lam[:, int((a - D0).astype(int)) + k] *= f
    keys = [(f"F{i % 3}", f"S{i:04d}") for i in range(n)]
    return hl.SeriesMatrix(dates, keys, rng.poisson(lam).astype(np.float32))


def _cal_rows(anchor1=None, anchor2=None):
    rows = [{"year": 2025, "holiday_type": T, "date_from": str(S1), "date_to": str(S1 + hl._td(L - 1))},
            {"year": 2026, "holiday_type": T, "date_from": str(S2), "date_to": str(S2 + hl._td(L - 1))}]
    for r, a in zip(rows, (anchor1, anchor2)):
        r["anchor_date"] = None if a is None else str(a)
    return rows


def _learn(M, rows, p=None, use_anchor=True):
    """As job.run_learn: excluded days of the BREAK, observe_holiday on the break, the anchor passed through."""
    p = p or hl.Params()
    ex = hl.excluded_days(store.calendar_tuples(rows), p)
    obs = [hl.observe_holiday(M, T, np.datetime64(r["date_from"]), L, ex, p,
                              anchor=(r.get("anchor_date") if use_anchor else None)) for r in rows]
    return hl.learn_type(obs, p)


def _same_learned(a: hl.LearnedType, b: hl.LearnedType):
    assert a.window == b.window and a.years == b.years and a.last_data_day == b.last_data_day
    pd.testing.assert_frame_equal(a.group_factors, b.group_factors, check_exact=True)
    pd.testing.assert_frame_equal(a.sku_multipliers, b.sku_multipliers, check_exact=True)
    pd.testing.assert_frame_equal(a.sku_abc, b.sku_abc, check_exact=True)
    assert json.dumps(store._jsafe(a.diagnostics), sort_keys=True) == json.dumps(store._jsafe(b.diagnostics),
                                                                                 sort_keys=True)


# ------------------------------------------------------------------ calendar service / API
@pytest.mark.parametrize("anchor", ["2026-04-24", "2026-04-29", "2026/04/26", "20260426", "2026-02-30", "x", 5])
def test_anchor_outside_the_period_or_not_a_day_is_refused(anchor):
    with pytest.raises(AppError) as e:
        calendar.create(2026, "Giỗ Tổ", "2026-04-25", "2026-04-28", "", True, anchor)
    assert e.value.code == "HOLIDAY_ANCHOR_INVALID" and e.value.status == 422
    assert _counts() == (6, 6)


@pytest.mark.parametrize("anchor, stored", [(None, None), ("", None), ("  ", None), ("2026-04-25", "2026-04-25"),
                                            (" 2026-04-28 ", "2026-04-28"), ("2026-04-26", "2026-04-26")])
def test_anchor_limits_are_inclusive_and_blank_is_empty(anchor, stored):
    item = calendar.create(2026, "Giỗ Tổ", "2026-04-25", "2026-04-28", "", True, anchor)["item"]
    assert item["anchor_date"] == stored


def test_api_create_update_list_and_history_carry_the_anchor(client):
    items = client.get("/api/holiday-calendar").json()["items"]
    assert all(i["anchor_date"] is None for i in items) and len(items) == 6        # seeds: no anchor
    r = client.post("/api/holiday-calendar", json=_body(anchor_date="2026-04-27"))
    assert r.status_code == 200, r.text
    item = r.json()["item"]
    assert item["anchor_date"] == "2026-04-27"
    h = client.get("/api/holiday-calendar/history?limit=1").json()["items"][0]
    assert h["new"] == item and h["new"]["anchor_date"] == "2026-04-27"
    # same body again: nothing changed, no history row
    assert client.put(f"/api/holiday-calendar/{item['id']}", json=_body(anchor_date="2026-04-27")).json() == {
        "item": item, "changed": False}
    assert _counts() == (7, 7)
    # only the anchor changes: one UPDATE with the old and the new anchor
    new = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(anchor_date="2026-04-26")).json()["item"]
    h = client.get("/api/holiday-calendar/history?limit=1").json()["items"][0]
    assert (h["action"], h["old"]["anchor_date"], h["new"]["anchor_date"]) == ("UPDATE", "2026-04-27", "2026-04-26")
    assert h["new"] == new and _counts() == (7, 8)
    # a body without anchor_date KEEPS the stored anchor: only the note changes
    kept = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(note="sửa ghi chú")).json()
    assert kept["changed"] is True and (kept["item"]["note"], kept["item"]["anchor_date"]) == ("sửa ghi chú", "2026-04-26")
    h = client.get("/api/holiday-calendar/history?limit=1").json()["items"][0]
    assert h["old"]["anchor_date"] == h["new"]["anchor_date"] == "2026-04-26" and _counts() == (7, 9)
    assert client.put(f"/api/holiday-calendar/{item['id']}", json=_body(note="sửa ghi chú")).json()["changed"] is False
    # kept anchor outside the new days -> refused, nothing written
    r = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(note="sửa ghi chú", date_to="2026-04-25"))
    assert r.status_code == 422 and r.json()["code"] == "HOLIDAY_ANCHOR_INVALID" and _counts() == (7, 9)
    # an explicit null clears it ("" as well)
    cleared = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(note="sửa ghi chú", anchor_date=None))
    assert cleared.json()["item"]["anchor_date"] is None and _counts() == (7, 10)
    client.put(f"/api/holiday-calendar/{item['id']}", json=_body(note="sửa ghi chú", anchor_date="2026-04-26"))
    cleared = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(note="sửa ghi chú", anchor_date=""))
    assert cleared.json()["item"]["anchor_date"] is None and _counts() == (7, 12)
    # the service: anchor_date not given keeps it too
    calendar.update(item["id"], 2026, "Giỗ Tổ", "2026-04-25", "2026-04-28", "x", True, "2026-04-28")
    assert calendar.update(item["id"], 2026, "Giỗ Tổ", "2026-04-25", "2026-04-28", "y", True)["item"]["anchor_date"] \
        == "2026-04-28"
    calendar.update(item["id"], 2026, "Giỗ Tổ", "2026-04-25", "2026-04-28", "sửa ghi chú", True, None)
    assert _counts() == (7, 15)
    # refused: nothing written
    r = client.put(f"/api/holiday-calendar/{item['id']}", json=_body(anchor_date="2026-04-29"))
    assert r.status_code == 422 and r.json()["code"] == "HOLIDAY_ANCHOR_INVALID" and _counts() == (7, 15)
    r = client.post("/api/holiday-calendar", json=_body(date_from="2026-05-01", date_to="2026-05-02",
                                                         anchor_date="2026-04-30"))
    assert r.status_code == 422 and r.json()["code"] == "HOLIDAY_ANCHOR_INVALID" and _counts() == (7, 15)
    # the anchor is not part of the unique key: same type and days with another anchor is still a duplicate
    r = client.post("/api/holiday-calendar", json=_body(anchor_date="2026-04-28"))
    assert r.status_code == 409 and r.json()["code"] == "HOLIDAY_DUPLICATE"


# ------------------------------------------------------------------ migration 0015 (small databases)
def _db_at_14(tmp_path, monkeypatch):
    old_dir = tmp_path / "mig14"
    old_dir.mkdir()
    for v, p in db.available_migrations():
        if v <= 14:
            shutil.copy(p, old_dir / p.name)
    at14 = tmp_path / "v14.db"
    with monkeypatch.context() as m:
        m.setattr(db, "MIGRATIONS_DIR", old_dir)
        assert db.migrate(at14)["to"] == 14
    return at14


def test_migration_0015_adds_a_nullable_column_and_changes_no_row(tmp_path, monkeypatch):
    at14 = _db_at_14(tmp_path, monkeypatch)
    c = sqlite3.connect(at14)
    c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, updated_at) "
              "VALUES (2026, 'Giỗ Tổ', '2026-04-26', '2026-04-26', 'n', 'x', 'x')")
    c.commit()
    before = c.execute("SELECT * FROM holiday_calendar ORDER BY id").fetchall()
    hist = c.execute("SELECT * FROM holiday_calendar_history ORDER BY id").fetchall()
    other = {t: c.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()
             for t in ("holiday_calendar_history", "holiday_learn_runs", "holiday_factors", "holiday_sku_multipliers")}
    c.close()
    with monkeypatch.context() as m:
        m.setattr(paths, "db_path", lambda: at14)
        res = db.migrate(at14)
    assert (res["from"], res["applied"], res["to"]) == (14, [MIG15], 15)
    c = sqlite3.connect(at14)
    try:
        cols = {r[1]: (r[2], r[3], r[4]) for r in c.execute("PRAGMA table_info(holiday_calendar)")}
        assert cols["anchor_date"] == ("TEXT", 0, None)                       # type, NOT NULL off, no default
        assert list(cols)[-1] == "anchor_date"
        after = c.execute("SELECT * FROM holiday_calendar ORDER BY id").fetchall()
        assert [r[:-1] for r in after] == before and all(r[-1] is None for r in after) and len(after) == 7
        assert c.execute("SELECT * FROM holiday_calendar_history ORDER BY id").fetchall() == hist
        assert {t: c.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone() for t in other} == other
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        c.close()
    assert db.migrate(at14)["applied"] == []                                 # idempotent (version recorded)
    fresh = tmp_path / "fresh.db"
    db.migrate(fresh)
    cf, cu = sqlite3.connect(fresh), sqlite3.connect(at14)
    try:                                                                     # upgrade 14 -> 15 = fresh install
        assert [r[1:3] for r in cf.execute("PRAGMA table_info(holiday_calendar)")] == \
            [r[1:3] for r in cu.execute("PRAGMA table_info(holiday_calendar)")]
    finally:
        cf.close()
        cu.close()


def test_migration_0015_reverse_statements_of_its_header(tmp_path, monkeypatch):
    from test_holiday_calendar import reverse_0015
    at14 = _db_at_14(tmp_path, monkeypatch)
    c = sqlite3.connect(at14)
    cols14 = [r[1] for r in c.execute("PRAGMA table_info(holiday_calendar)")]
    c.close()
    db.migrate(at14)
    c = sqlite3.connect(at14)
    reverse_0015(c)
    c.commit()
    assert [r[1] for r in c.execute("PRAGMA table_info(holiday_calendar)")] == cols14
    assert c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 14
    c.close()
    assert db.migrate(at14)["applied"] == [MIG15]
    text = (db.MIGRATIONS_DIR / MIG15).read_text(encoding="utf-8")
    assert "DROP COLUMN anchor_date" in text and "version = 15" in text


# ------------------------------------------------------------------ data-check
def _status(res):
    return {x["check"]: (x["status"], x["count"]) for x in res["checks"]}


def test_data_check_anchor_ok_fail_and_skipped_before_0015(client, tmp_path, monkeypatch):
    calendar.create(2026, "Giỗ Tổ", "2026-04-25", "2026-04-28", "", True, "2026-04-27")
    feb = calendar.create(2026, "Khác", "2026-02-27", "2026-03-02", "", True)["item"]["id"]
    assert _status(data_checks.run(paths.db_path()))["holiday_calendar_anchor"] == ("OK", 0)
    c = sqlite3.connect(paths.db_path())             # simulate corruption the code never produces (temporary DB)
    try:
        ids = [r[0] for r in c.execute("SELECT id FROM holiday_calendar ORDER BY id")]
        c.execute("UPDATE holiday_calendar SET anchor_date = '' WHERE id = ?", (ids[2],))            # '' = empty: OK
        c.commit()
        assert _status(data_checks.run(paths.db_path()))["holiday_calendar_anchor"] == ("OK", 0)
        c.execute("UPDATE holiday_calendar SET anchor_date = '2024-01-01' WHERE id = ?", (ids[0],))
        c.execute("UPDATE holiday_calendar SET anchor_date = '2025-1-28' WHERE id = ?", (ids[1],))
        c.execute("UPDATE holiday_calendar SET anchor_date = '2026-02-30' WHERE id = ?", (feb,))  # inside, not a day
        c.commit()
    finally:
        c.close()
    res = data_checks.run(paths.db_path())
    assert _status(res)["holiday_calendar_anchor"] == ("FAIL", 3) and res["status"] == "FAIL"
    at14 = _db_at_14(tmp_path, monkeypatch)
    st = _status(data_checks.run(at14))
    assert "holiday_calendar_anchor" not in st and st["holiday_calendar_range"] == ("OK", 0)


# ------------------------------------------------------------------ learning: equivalence and the anchored frame
def test_reanchor_moves_only_the_labels_like_le21_h6():
    M = _synth()
    p = hl.Params()
    ex = hl.excluded_days(store.calendar_tuples(_cal_rows()), p)
    o = hl.observe_holiday(M, T, S1, L, ex, p)
    a = hl.observe_holiday(M, T, S1, L, ex, p, anchor=str(A1))
    off = 2                                                     # le21_h6.reanchor: off = (anchor - start).days
    assert a.start == A1 and a.length == max(1, L - off) and a.shift == off and a.year == o.year == 2025
    assert np.array_equal(a.k, o.k - off)
    assert (a.k.min(), a.k.max()) == (-p.k_before - off, L - 1 + p.k_after - off)
    for f in ("actual", "expect", "valid", "active", "fc", "sku", "abc"):
        assert np.array_equal(getattr(a, f), getattr(o, f), equal_nan=f == "expect"), f
    assert a.last_day == o.last_day                             # the same observed days
    assert hl.reanchor(o, str(S1)).shift == 0
    with pytest.raises(ValueError):
        hl.reanchor(o, str(S1 - hl._td(1)))
    with pytest.raises(ValueError):
        hl.reanchor(o, str(S1 + hl._td(L)))


def test_empty_anchor_equals_anchor_on_date_from_equals_1_4_17():
    M = _synth()
    old = _learn(M, _cal_rows(), use_anchor=False)                          # the 1.4.17 call (no anchor argument)
    none = _learn(M, _cal_rows())                                           # anchor_date None
    same = _learn(M, _cal_rows(S1, S2))                                     # anchor_date = date_from (off = 0)
    _same_learned(old, none)
    _same_learned(old, same)
    assert old.window is not None


def test_anchors_align_the_years_on_the_anchor_day():
    M = _synth()
    lt = _learn(M, _cal_rows(A1, A2))
    assert lt.window == (-2, 2)                                             # the effect around the anchor
    allf = lt.group_factors[lt.group_factors["level"] == "ALL"].set_index("rel_day")
    for k, f in EFFECT.items():
        assert allf.loc[k, "in_window"] and abs(allf.loc[k, "applied_factor"] / f - 1) < 0.12, k
    assert lt.diagnostics["base_check_warning"] == []                       # base period read at each year's shift
    assert lt.last_data_day == S2 + hl._td(L - 1 + hl.Params().k_after)     # the same observed days as without anchor
    plain = _learn(M, _cal_rows())                                          # break frame: the years do not line up
    assert plain.window != lt.window


def test_level_norm_reads_each_observation_at_its_own_shift():
    M = _synth()
    p = hl.Params()
    rows = _cal_rows(A1, A2)
    ex = hl.excluded_days(store.calendar_tuples(rows), p)
    o1 = hl.observe_holiday(M, T, S1, L, ex, p, anchor=str(A1))
    o2 = hl.observe_holiday(M, T, S2, L, ex, p, anchor=str(A2))
    # the anchored pair equals each observation learned alone with the global anchor_shift (le21_h6: P.anchor_shift)
    for o, off in ((o1, 2), (o2, 3)):
        alone = hl.learn_type([hl.Observation(**{**o.__dict__, "shift": 0})],
                              hl.Params(anchor_shift=off))
        mine = hl.learn_type([o], p)
        pd.testing.assert_frame_equal(alone.group_factors, mine.group_factors, check_exact=True)


# ------------------------------------------------------------------ applying: k counted from the anchor
FACTORS = {-2: 1.9, -1: 1.3, 0: 0.5, 1: 0.2, 2: 1.1}


FRAME = [["2025-01-27", "2025-02-01", "2025-01-29"], ["2026-02-14", "2026-02-19", "2026-02-16"]]   # learned anchored


def _known(name=T, frame=None) -> hl.LearnedType:
    rows = [dict(holiday_type=name, level="ALL", fc_id=None, abc=None, rel_day=k, factor=f, applied_factor=f,
                 base_units=100.0, n_series=50, n_years=2, confidence="CAO", in_window=True)
            for k, f in FACTORS.items()]
    return hl.LearnedType(name, hl.Params(), (min(FACTORS), max(FACTORS)), store._group_frame(pd.DataFrame(rows)),
                          pd.DataFrame(columns=hl.SKU_COLS), store._abc_frame([]), np.datetime64("2026-03-05", "D"),
                          [2025, 2026], {"frame": frame} if frame else {})


CAL27 = [{"holiday_type": T, "date_from": "2027-02-04", "date_to": "2027-02-09", "anchor_date": "2027-02-06"}]
DAYS = [date(2027, 1, 30) + timedelta(days=i) for i in range(16)]


def _targets():
    return pd.DataFrame({"target_date": pd.to_datetime(DAYS), "fc_code": "F1", "sku_code": "S1", "raw_value": 10.0})


def test_apply_factors_counts_k_from_the_anchor():
    res = hl.apply_factors(_known(), _targets(), store.calendar_tuples(CAL27, anchored=True), date(2027, 1, 15))
    got = {d: (int(k) if w else None, f) for d, k, w, f in zip(DAYS, res["k"], res["in_window"], res["he_so_le"])}
    a = date(2027, 2, 6)
    for d in DAYS:
        k = (d - a).days
        assert got[d] == ((k, FACTORS[k]) if k in FACTORS else (None, 1.0)), d
    # without anchor (or anchored=False): k from date_from, as in 1.4.17
    plain = [{k: v for k, v in CAL27[0].items() if k != "anchor_date"}]
    r0 = hl.apply_factors(_known(), _targets(), store.calendar_tuples(plain, anchored=True), date(2027, 1, 15))
    r1 = hl.apply_factors(_known(), _targets(), store.calendar_tuples(CAL27), date(2027, 1, 15))
    pd.testing.assert_frame_equal(r0, r1)
    assert [int(k) for k, w in zip(r0["k"], r0["in_window"]) if w] == [-2, -1, 0, 1, 2]
    assert r0.loc[r0["in_window"], "target_date"].min() == pd.Timestamp("2027-02-02")


def test_calendar_tuples_and_dicts():
    assert store.calendar_tuples(CAL27, anchored=True) == [(T, np.datetime64("2027-02-06"), 4)]
    assert store.calendar_tuples(CAL27) == [(T, np.datetime64("2027-02-04"), 6)]
    assert store.calendar_dicts(CAL27) == [{"holiday_type": T, "date_from": "2027-02-04", "date_to": "2027-02-09",
                                            "length": 6, "anchor_date": "2027-02-06"}]
    no = [{**CAL27[0], "anchor_date": None}]
    assert store.calendar_dicts(no) == [{"holiday_type": T, "date_from": "2027-02-04", "date_to": "2027-02-09",
                                         "length": 6}]                    # = 1.4.17: no anchor key
    with pytest.raises(ValueError):
        store.calendar_tuples([{**CAL27[0], "anchor_date": "2027-02-10"}])


def test_holiday_lookup_pin_hash_and_from_pin_old_and_new(client):
    run_id, plain_id = "HL-ANCHOR", "HL-PLAIN"
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, "BIGQUERY", [_known(frame=FRAME)], CAL27, {})
        store.write_learned(conn, plain_id, "BIGQUERY", [_known()], CAL27, {})
        stored = json.loads(conn.execute("SELECT calendar_json FROM holiday_learn_runs WHERE run_id=?",
                                         (run_id,)).fetchone()[0])
        assert stored[0]["anchor_date"] == "2027-02-06"
        assert store.read_learned(conn, run_id)[0].diagnostics["frame"] == FRAME          # kept in summary_json
        assert "frame" not in store.read_learned(conn, plain_id)[0].diagnostics
        h = adjust.Holiday(store.read_learned(conn, run_id), CAL27, date(2027, 1, 15), 1.0, 10.0, run_id)
        assert h.relearn == {} and "relearn_types" not in h.pin
        assert h.lookup("F1", "S1", date(2027, 2, 6))[3] == 0                # k = 0 on the anchor day
        assert h.lookup("F1", "S1", date(2027, 2, 4))[3:] == (-2, adjust.AP)
        assert h.lookup("F1", "S1", date(2027, 2, 9)) == adjust.NEUTRAL      # k = 3: outside the window
        assert h.pin["calendar"] == [[T, "2027-02-04", "2027-02-09", "2027-02-06"]]
        back = adjust.from_pin(conn, json.loads(json.dumps(h.pin)))
        assert back.cal == h.cal and back.pin == h.pin
        # an old (1.4.17) pin: 3 elements, no anchor -> k from date_from, hash of 1.4.17
        plain = [{k: v for k, v in CAL27[0].items() if k != "anchor_date"}]
        h0 = adjust.Holiday(store.read_learned(conn, plain_id), plain, date(2027, 1, 15), 1.0, 10.0, plain_id)
        assert h0.relearn == {} and "relearn_types" not in h0.pin
        old_hash = hashlib.sha256(json.dumps(sorted([[T, "2027-02-04", "2027-02-09"]]),
                                             ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        assert h0.pin["calendar"] == [[T, "2027-02-04", "2027-02-09"]] and h0.pin["calendar_hash"] == old_hash
        assert adjust.calendar_hash([{**plain[0], "anchor_date": None}]) == old_hash
        assert h.pin["calendar_hash"] != old_hash
        back0 = adjust.from_pin(conn, {**h0.pin})
        assert back0.cal == h0.cal == [(T, np.datetime64("2027-02-04"), 6)]
        assert back0.lookup("F1", "S1", date(2027, 2, 4))[3] == 0
    finally:
        conn.close()


@pytest.mark.parametrize("run, cal, reason", [
    ("plain", CAL27, "NEO_MOI_CHUA_HOC"),                                     # learned without, anchor set afterwards
    ("anchor", [{**CAL27[0], "anchor_date": None}], "NEO_THIEU_HOAC_TRON"),   # learned with, anchor cleared
    ("anchor", CAL27 + [{"holiday_type": T, "date_from": "2026-02-14", "date_to": "2026-02-19"}],
     "NEO_THIEU_HOAC_TRON"),                                                  # learned period now without anchor
    ("anchor", CAL27 + [{"holiday_type": T, "date_from": "2026-02-14", "date_to": "2026-02-19",
                         "anchor_date": "2026-02-17"}], "NEO_DOI_SAU_KHI_HOC"),   # learned anchor moved
    ("mixed", CAL27, "NEO_THIEU_HOAC_TRON"),                                  # learned years mixed
])
def test_frame_mismatch_is_not_applied_and_flagged(client, run, cal, reason):
    frame = {"plain": None, "anchor": FRAME, "mixed": [FRAME[0], ["2026-02-14", "2026-02-19", None]]}[run]
    conn = db.connect()
    try:
        store.write_learned(conn, "HL-M", "BIGQUERY", [_known(frame=frame), _known("Tết Dương lịch")], cal, {})
        h = adjust.Holiday(store.read_learned(conn, "HL-M"), cal + [{"holiday_type": "Tết Dương lịch",
                                                                       "date_from": "2027-01-01",
                                                                       "date_to": "2027-01-01"}],
                           date(2026, 12, 20), 1.0, 10.0, "HL-M")
        assert h.relearn == {T: reason} and h.pin["relearn_types"] == {T: reason}
        for d in DAYS:                                                         # factor 1, no error
            assert h.lookup("F1", "S1", d) == adjust.NEUTRAL, d
        assert h.lookup("F1", "S1", date(2027, 1, 1))[3:] == (0, adjust.AP)    # the other type still applied
        back = adjust.from_pin(conn, json.loads(json.dumps(h.pin)))
        assert back.relearn == h.relearn and back.pin == h.pin
    finally:
        conn.close()


def test_anchor_equal_to_date_from_counts_as_none():
    cal = [{**CAL27[0], "anchor_date": "2027-02-04"}]
    assert adjust.frame_mismatch([_known()], cal) == {}
    assert adjust.frame_mismatch([_known(frame=[["2026-02-14", "2026-02-19", "2026-02-14"]])], cal) == {}


def test_adjust_reads_the_anchor_of_the_calendar_table(client):
    with db.read() as c:
        seeds = adjust.read_calendar(c)
    assert len(seeds) == 6 and all(r["anchor_date"] is None for r in seeds)
    assert adjust.calendar_pin(seeds) == sorted([r["holiday_type"], r["date_from"], r["date_to"]] for r in seeds)


# ------------------------------------------------------------------ CSV
def test_calendar_csv_old_and_new(tmp_path):
    old = tmp_path / "old.csv"
    old.write_text("year,holiday_type,date_from,date_to,note\n2027,Tết Âm lịch,2027-02-04,2027-02-09,x\n",
                   encoding="utf-8-sig")
    rows = store.read_calendar_csv(old)
    assert rows == [{"year": 2027, "holiday_type": T, "date_from": "2027-02-04", "date_to": "2027-02-09",
                     "note": "x"}]                                       # = 1.4.17 (no anchor key)
    new = tmp_path / "new.csv"
    new.write_text("year,holiday_type,date_from,date_to,note,anchor_date\n"
                   "2026,Tết Âm lịch,2026-02-14,2026-02-19,,\n2027,Tết Âm lịch,2027-02-04,2027-02-09,x,2027-02-06\n",
                   encoding="utf-8")
    rows = store.read_calendar_csv(new)
    assert [r["anchor_date"] for r in rows] == [None, "2027-02-06"]
    assert store.calendar_tuples(rows, anchored=True)[1] == (T, np.datetime64("2027-02-06"), 4)
    bad = tmp_path / "bad.csv"
    bad.write_text("year,holiday_type,date_from,date_to,note,anchor_date\n2027,Tết Âm lịch,2027-02-04,2027-02-09,,"
                   "2027-02-03\n", encoding="utf-8")
    with pytest.raises(ValueError):
        store.read_calendar_csv(bad)


def test_csv_folder_round_trip_of_an_anchored_learning(tmp_path):
    lt = _learn(_synth(), _cal_rows(A1, A2))
    store.to_csv_dir([lt], tmp_path / "f")
    back = store.from_csv_dir(tmp_path / "f")[0]
    assert back.window == lt.window
    pd.testing.assert_frame_equal(back.group_factors, lt.group_factors, check_dtype=False)


# ------------------------------------------------------------------ the job passes the anchor through
@pytest.fixture
def job_env(monkeypatch, tmp_path):
    from test_holiday_job import Usage, _configure
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    _configure()
    yield
    timeutil.set_now_override(None)


def _calendar_json(run_id):
    with db.read() as c:
        return json.loads(c.execute("SELECT calendar_json FROM holiday_learn_runs WHERE run_id=?",
                                    (run_id,)).fetchone()[0])


def test_job_passes_the_anchor_of_each_row(job_env, monkeypatch):
    from test_holiday_job import TODAY, _fetch
    seen = []
    real = hl.observe_holiday

    def spy(M, t, S, n, ex, p=None, year=None, anchor=None):
        seen.append((t, str(S), anchor))
        return real(M, t, S, n, ex, p, year, anchor)
    monkeypatch.setattr(hl, "observe_holiday", spy)
    out = job.run_learn(fetch=_fetch(), today=TODAY)                      # no anchor: as 1.4.17
    assert all(a is None for _t, _s, a in seen) and len(seen) == 4
    assert all("anchor_date" not in r for r in _calendar_json(out["run_id"]))
    with db.read() as c:
        row = db.one(c, "SELECT * FROM holiday_calendar WHERE holiday_type=? AND year=2026", (T,))
    calendar.update(row["id"], 2026, T, row["date_from"], row["date_to"], row["note"], True, "2026-02-16")
    seen.clear()
    out = job.run_learn(fetch=_fetch(), today=TODAY)
    assert (T, "2026-02-14", date(2026, 2, 16)) in seen
    assert [a for _t, s, a in seen if s != "2026-02-14"] == [None, None, None]
    cal = _calendar_json(out["run_id"])
    assert [r.get("anchor_date") for r in cal if r["date_from"] == "2026-02-14"] == ["2026-02-16"]
    assert sum("anchor_date" in r for r in cal) == 1


def test_anchor_set_after_learning_is_not_applied_until_learned_again(job_env):
    from test_holiday_job import TODAY, _fetch
    scope = job.run_learn(fetch=_fetch(), today=TODAY)["scope_key"]          # learned without anchor days

    def holiday():
        with db.read() as c:
            run = store.latest_run(c, scope)
            return adjust.Holiday(store.read_learned(c, run["run_id"]), adjust.read_calendar(c), date(2027, 1, 20),
                                  1.0, 10.0, run["run_id"])
    td = date(2027, 2, 5)                                                   # Tết Âm 2027: 04/02 - 09/02
    before = holiday()
    assert before.relearn == {} and before.lookup("FC1", "S0", td)[3:] == (1, adjust.AP)
    with db.read() as c:
        rows = db.rows(c, "SELECT * FROM holiday_calendar WHERE holiday_type=? ORDER BY date_from", (T,))
    for r in rows:                                                          # anchor = second day of every Tết Âm
        a = (date.fromisoformat(r["date_from"]) + timedelta(days=1)).isoformat()
        calendar.update(r["id"], r["year"], T, r["date_from"], r["date_to"], r["note"], True, a)
    stale = holiday()
    assert stale.relearn == {T: "NEO_MOI_CHUA_HOC"} and stale.pin["relearn_types"] == {T: "NEO_MOI_CHUA_HOC"}
    assert stale.lookup("FC1", "S0", td) == adjust.NEUTRAL                  # not applied, no error
    out = job.run_learn(fetch=_fetch(), today=TODAY)                        # learned again with the anchor days
    with db.read() as c:
        lt = next(x for x in store.read_learned(c, out["run_id"]) if x.holiday_type == T)
    assert lt.diagnostics["frame"] == [["2025-01-27", "2025-02-01", "2025-01-28"],
                                       ["2026-02-14", "2026-02-19", "2026-02-15"]]
    again = holiday()
    assert again.relearn == {} and "relearn_types" not in again.pin
    assert again.lookup("FC1", "S0", td)[3:] == (0, adjust.AP)              # k = 0 on the anchor day
