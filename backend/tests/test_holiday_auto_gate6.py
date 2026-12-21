"""1.4.18 fix round B-5 (advisor LE22-B-ADV-2): the gate compares per holiday type and per day (doi_lon_nhat_ngay, days
beyond the file estimated), a change of the ceiling in use is applied by itself unless a day moves over its threshold
(A2, owner 22/12/2026; was: held once, cho_duyet_tran), a run applies only the ceilings
of the types its gate compared (applies_to / carried; due() per type), the views show the comparison. Unit / integration
with fakes: temporary app.db (conftest), small synthetic official workbook (3 target days, the window of Tet 2027 mostly
beyond it); no live data."""
import dataclasses
import json
from datetime import date, datetime

import pytest

from app import db, timeutil
from app import settings_service as ss
from app.holiday import auto, ceiling, history, job, store
from app.messages import AppError
from app.timeutil import VN_TZ
from test_holiday_auto_gate import _lower
from test_holiday_job import Usage, _configure, _fetch  # noqa: F401
from test_holiday_parallel_export import CALENDAR, TODAY as PE_TODAY, _official, learned  # noqa: F401  (fixture)

T = "Tết Âm lịch"


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    _configure()
    with db.tx() as c:
        c.execute("DELETE FROM holiday_calendar")
        for r in CALENDAR:
            c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, "
                      "updated_at) VALUES (?,?,?,?,'','','')", (r["year"], r["holiday_type"], r["date_from"],
                                                                 r["date_to"]))
    yield
    timeutil.set_now_override(None)


def _ceil(values: dict, **extra) -> dict:
    return {"mode": "auto", "hard": 2.0, "types": {t: {"value": v} for t, v in values.items()}, **extra}


def _store(lt, run_id, status, ceil=None):
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, job.check_source(), [lt], CALENDAR, {}, status=status,
                            extra_summary={"job": {"n_missing_days": 0}, "ceiling": ceil if ceil is not None else
                                           _ceil({})})
    finally:
        conn.close()


def _gate(tmp_path, run_id="HLR-NEW"):
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    return auto.run_gate(run_id, job.check_source(), official=off, work_dir=tmp_path / "gate")


def _item(g, name):
    return next(x for x in g["items"] if x["name"] == name)


def _summary(run_id):
    with db.read() as c:
        return store.run_summary(c, run_id)


def _set(**kw):
    ss.update("holiday_effect", kw, note="tests: B-5")


# ------------------------------------------------------------------ 1 per type and per day
def test_peak_day_change_holds_even_when_the_total_is_within_its_threshold(tmp_path, learned):
    _store(_lower(learned), "HLR-IN-USE", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    _set(auto_learn_max_total_change_pct=100)
    g = _gate(tmp_path)
    assert g["status"] == "HELD" and g["failed"] == ["doi_lon_nhat_ngay"] and g["recheck"] is False
    assert _item(g, "tong_ngay_le")["ok"] is True and abs(g["change_pct"]) <= 100
    it = _item(g, "doi_lon_nhat_ngay")
    assert it["kind"] == auto.DAY_THRESHOLD and "nguong 15 %" in it["detail"]
    m = g["max_day_change"]
    assert m["holiday_type"] == T and abs(m["pct"]) > 15 and m["method"] in ("file", "thay_the")
    assert g["day_threshold_pct"] == 15.0 and g["forecast_date"] == str(PE_TODAY)
    # the file holds 31/01..02/02 only: the window of Tet 2027 (02/02..10/02) +- 2 beyond it is estimated
    assert g["day_methods"]["file"] == 3 and g["day_methods"]["thay_the"] >= 9 and g["day_methods"]["khong_kiem_duoc"] == 0
    assert len(g["day_changes_top"]) == auto.DAY_TOP
    # above the threshold only: the owner may approve it
    assert auto.approve(actor="owner")["approved_run_id"] == "HLR-NEW"


def test_day_threshold_setting_lets_the_same_run_pass(tmp_path, learned):
    _store(_lower(learned), "HLR-IN-USE", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    _set(auto_learn_max_total_change_pct=100, auto_learn_max_day_change_pct=100)
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and _item(g, "doi_lon_nhat_ngay")["ok"] is True


def test_same_factors_change_no_day(tmp_path, learned):
    _store(learned, "HLR-IN-USE", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and g["max_day_change"]["pct"] == 0


def test_day_changes_methods_unit():
    d_file, d_far = date(2027, 2, 2), date(2027, 2, 6)
    acc = {"days": {d_file: [110.0, 100.0]}, "base": {}, "other": 0.0}
    ch = auto._day_changes({T: {d_file, d_far}}, acc, None, None)
    assert [(x["day"], x["method"], x["pct"]) for x in ch] == [("2027-02-02", "file", 10.0),
                                                               ("2027-02-06", "khong_kiem_duoc", None)]
    acc["base"] = {("S1", "F0"): [30.0, 3]}                  # mean 10 per day, no factor (None) on both sides
    acc["other"] = 6.0
    ch = auto._day_changes({T: {d_far}}, acc, None, None)
    assert ch == [{"holiday_type": T, "day": "2027-02-06", "method": "thay_the", "total_new": 16.0,
                   "total_in_use": 16.0, "pct": 0.0}]
    acc["days"][d_file] = [5.0, 0.0]
    assert auto._day_changes({T: {d_file}}, acc, None, None)[0]["pct"] is None        # not computable


@pytest.mark.parametrize("kind, refused", [(auto.DAY_THRESHOLD, False), (auto.DAY_NOT_CHECKED, True),
                                           (auto.DAY_ERROR, True), (None, True)])
def test_approve_day_item_only_on_its_threshold(learned, kind, refused):
    _store(learned, "HLR-H", "CHECKING")
    item = {"name": "doi_lon_nhat_ngay", "ok": False, "detail": "x", **({"kind": kind} if kind else {})}
    conn = db.connect()
    try:
        store.set_status(conn, "HLR-H", "HELD", gate={"failed": ["doi_lon_nhat_ngay"], "items": [item], "ok": False})
    finally:
        conn.close()
    if refused:
        with pytest.raises(AppError) as e:
            auto.approve("HLR-H")
        assert e.value.code == "HOLIDAY_APPROVE_REFUSED"
    else:
        assert auto.approve("HLR-H")["approved_run_id"] == "HLR-H"


# ------------------------------------------------------------------ 2 ceiling change: applied by itself (A2)
# A2 (owner 22/12/2026; replaces B-5 "a change of the ceiling in use is HELD once for approval", item cho_duyet_tran):
# the new ceiling is applied with the run when every item passes; doi_lon_nhat_ngay compares the days WITH the new
# ceiling, so a change that moves a day by more than its threshold still holds the run (threshold not loosened)
def _max_day_pct(g):
    return abs(g["max_day_change"]["pct"])


def test_changed_ceiling_in_use_is_applied_by_itself_when_no_day_moves_over_the_threshold(tmp_path, learned):
    """(c) same factors, ceiling 1.5 -> 1.8 with the DEFAULT thresholds (day 15 %, total 5 %): the largest day change
    stays within them -> DONE at once, no approval, ceiling_change recorded old -> new, the new ceiling in use."""
    _store(learned, "HLR-IN-USE", "DONE", _ceil({T: 1.5}))
    _store(learned, "HLR-NEW", "CHECKING", _ceil({T: 1.8}))
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and g["failed"] == [] and g["awaiting_approval"] is False and g["auto_applied"] is True
    assert g["day_threshold_pct"] == 15.0 and 0 < _max_day_pct(g) <= 15            # the ceiling did move some days
    assert "cho_duyet_tran" not in [x["name"] for x in g["items"]]
    assert g["ceiling_change"][T] == {"old": 1.5, "new": 1.8, "learned": 1.8, "applied": True}
    assert g["ceiling_changed_types"] == [T]
    s = _summary("HLR-NEW")
    assert s["ceiling"]["applies_to"] == [T] and s["ceiling"]["carried"] == {} and "approve" not in s
    assert s["gate"]["auto_applied"] is True and s["gate"]["ceiling_change"][T]["new"] == 1.8
    with db.read() as c:
        assert store.latest_run(c, job.check_source())["run_id"] == "HLR-NEW"
        info = auto.status_info(c, date(2027, 1, 31), job.check_source())
        assert c.execute("SELECT COUNT(*) FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()[0] == 0
    assert info["ceiling_in_use"]["by_type"][T] == 1.8 and info["held_warning"] is False
    assert info["auto_applied_run"]["run_id"] == "HLR-NEW" and info["auto_applied_run"]["ceiling_changed_types"] == [T]
    assert info["auto_applied_run"]["ceiling_change"][T]["old"] == 1.5
    item = next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-NEW")
    assert item["gate"]["auto_applied"] is True and item["gate"]["ceiling_changed_types"] == [T]


def _strong(lt, f=3.0):
    """The same learning with every factor of its window = f (> both ceilings): the factor used is the ceiling itself,
    so a ceiling change moves every window day (the fixture's own factors barely exceed 1.5: 1.5 -> 2.0 moves a day by
    about 3 % only)."""
    gf = lt.group_factors.copy()
    gf["applied_factor"] = f
    return dataclasses.replace(lt, group_factors=gf, sku_multipliers=lt.sku_multipliers.iloc[0:0])


def test_ceiling_change_that_moves_a_day_over_the_threshold_holds_and_keeps_the_run_in_use(tmp_path, learned):
    """(d) same (strong) factors, ceiling 1.5 -> 2.0 with the DEFAULT day threshold (15 %): the largest day change is
    above it -> HELD on doi_lon_nhat_ngay (threshold kind: the owner MAY approve it), the run in use and its ceiling
    stay, alert."""
    _store(_strong(learned), "HLR-IN-USE", "DONE", _ceil({T: 1.5}))
    _store(_strong(learned), "HLR-NEW", "CHECKING", _ceil({T: 2.0}))
    g = _gate(tmp_path)
    assert g["day_threshold_pct"] == 15.0 and _max_day_pct(g) > 15
    assert g["status"] == "HELD" and "doi_lon_nhat_ngay" in g["failed"] and g["recheck"] is False
    assert set(g["failed"]) <= {"doi_lon_nhat_ngay", "tong_ngay_le"}                # only the thresholds hold it
    assert _item(g, "doi_lon_nhat_ngay")["kind"] == auto.DAY_THRESHOLD
    assert g["awaiting_approval"] is True and g["auto_applied"] is False
    assert g["ceiling_change"][T] == {"old": 1.5, "new": 2.0, "learned": 2.0, "applied": True}
    with db.read() as c:
        assert store.latest_run(c, job.check_source())["run_id"] == "HLR-IN-USE"     # previous factors kept
        info = auto.status_info(c, date(2027, 1, 31), job.check_source())
        a = c.execute("SELECT level, entity_id FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchall()
    assert [tuple(x) for x in a] == [("WARNING", "HLR-NEW")]
    assert info["ceiling_in_use"]["by_type"][T] == 1.5 and info["held_warning"] is True
    assert info["awaiting_approval"] is True and info["auto_applied_run"] is None
    # optional approval by the owner (threshold kind) applies it, with its own ceiling
    r = auto.approve(actor="owner")
    assert r["approved_run_id"] == "HLR-NEW" and _summary("HLR-NEW")["approve"]["ceiling_types"] == [T]


def test_first_automatic_ceiling_over_a_run_without_one_is_no_longer_held_for_approval(tmp_path, learned):
    conn = db.connect()
    try:                                  # a run in use learned by 1.4.17: no ceiling stored -> max_increase 1.5 in use
        store.write_learned(conn, "HLR-1417", job.check_source(), [learned], CALENDAR, {}, status="DONE")
    finally:
        conn.close()
    _store(learned, "HLR-NEW", "CHECKING", _ceil({T: 2.0}))
    g = _gate(tmp_path)
    assert "cho_duyet_tran" not in [x["name"] for x in g["items"]] and g["ceiling_change"][T]["old"] == 1.5
    assert g["ceiling_change"][T]["new"] == 2.0 and g["ceiling_changed_types"] == [T]
    # the fixture's factors barely exceed 1.5: 1.5 -> 2.0 moves the largest day by about 3 % (default thresholds: day
    # 15 %, total 5 %) -> applied by itself, no approval
    assert g["day_threshold_pct"] == 15.0 and 0 < abs(g["max_day_change"]["pct"]) <= 15
    assert g["status"] == "DONE" and g["failed"] == [] and g["auto_applied"] is True and g["awaiting_approval"] is False
    with db.read() as c:
        assert store.latest_run(c, job.check_source())["run_id"] == "HLR-NEW"
    # the next run with the same ceiling: 2.0 is in use already, nothing changes
    _store(learned, "HLR-NEW2", "CHECKING", _ceil({T: 2.0}))
    g2 = _gate(tmp_path, "HLR-NEW2")
    assert g2["ceiling_changed_types"] == [] and g2["status"] == "DONE" and g2["auto_applied"] is True


def test_fixed_mode_never_changes_a_ceiling(tmp_path, learned):
    _set(max_increase_mode="fixed")
    _store(learned, "HLR-IN-USE", "DONE", _ceil({T: 1.5}))
    _store(learned, "HLR-NEW", "CHECKING", _ceil({T: 1.9}))
    g = _gate(tmp_path)
    assert g["ceiling_changed_types"] == [] and g["status"] == "DONE"
    assert g["ceiling_change"][T]["applied"] is False


# ------------------------------------------------------------------ 3 only the compared types apply their ceiling
def test_type_not_compared_keeps_the_ceiling_in_use(tmp_path, learned):
    _store(learned, "HLR-IN-USE", "DONE", _ceil({T: 1.6, "Giỗ Tổ": 1.7}))
    _store(learned, "HLR-NEW", "CHECKING", _ceil({T: 1.6, "Giỗ Tổ": 1.95}))
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and g["ceiling_change"]["Giỗ Tổ"] == {"old": 1.7, "new": 1.7, "learned": 1.95,
                                                                      "applied": False}
    c = _summary("HLR-NEW")["ceiling"]
    assert c["applies_to"] == [T] and c["carried"] == {"Giỗ Tổ": 1.7}
    st = ss.HolidayEffectSettings()
    assert ceiling.effective(c, st) == (1.5, {T: 1.6, "Giỗ Tổ": 1.7})
    assert ceiling.applied_types(c) == {T}


def test_ceiling_effective_and_applied_types_unit():
    st = ss.HolidayEffectSettings()
    legacy = _ceil({"A": 1.8, "B": 1.9})
    assert ceiling.applied_types(legacy) == {"A", "B"} and ceiling.effective(legacy, st)[1] == {"A": 1.8, "B": 1.9}
    gated = _ceil({"A": 1.8, "B": 1.9}, applies_to=["A"], carried={})
    assert ceiling.effective(gated, st) == (1.5, {"A": 1.8})                       # B: max_increase
    assert ceiling.applied_types(None) == set() and ceiling.applied_types(_ceil({}, applies_to=[])) == set()


def test_auto_run_applies_no_ceiling_before_its_gate(learned):
    a = job.run_learn(fetch=_fetch(), today=date(2026, 12, 19), trigger="AUTO")      # no Excel: held, gate not reached
    c = _summary(a["run_id"])["ceiling"]
    assert a["status"] == "HELD" and c["applies_to"] == [] and c["types"]
    m = job.run_learn(fetch=_fetch(), today=date(2026, 12, 19))                      # a manual run: every type
    assert "applies_to" not in _summary(m["run_id"])["ceiling"]


def _ref(run_id, ceil, started="2027-01-30T01:00:00+00:00"):
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, finished_at, status, scope_key, params_json, "
                  "summary_json, calendar_json) VALUES (?,?,?,?,?,?,?,?)",
                  (run_id, started, started, "DONE", job.check_source(), json.dumps({"today": "2027-01-30"}),
                   json.dumps({"types": [{"holiday_type": t, "window": [-3, 1], "diagnostics": {}}
                                         for t in ("Tết Dương lịch", T)], "ceiling": ceil}),
                   json.dumps(store.calendar_dicts(job.read_calendar()), ensure_ascii=False)))


def test_due_keeps_the_ceiling_reason_per_type():
    with db.tx() as c:
        c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, updated_at) "
                  "VALUES (2026, 'Tết Dương lịch', '2026-01-01', '2026-01-01', '', '', '')")
    # learned for Tet Duong: only its ceiling applied -> Tet Am (upcoming 04/02) still due for its ceiling
    _ref("HLR-TD", _ceil({"Tết Dương lịch": 1.6, T: 1.9}, applies_to=["Tết Dương lịch"], carried={}))
    with db.read() as c:
        d = auto.due(c, date(2027, 1, 31), scope=job.check_source())
    assert [(x["holiday_type"], x["reasons"]) for x in d["due"]] == [(T, ["TRAN_CHUA_TINH"])]
    _ref("HLR-TA", _ceil({"Tết Dương lịch": 1.6, T: 1.9}, applies_to=[T], carried={}),
         started="2027-01-30T02:00:00+00:00")
    with db.read() as c:
        assert auto.due(c, date(2027, 1, 31), scope=job.check_source())["due"] == []


# ------------------------------------------------------------------ 4 views
def test_runs_and_status_show_the_comparison(tmp_path, learned, monkeypatch):
    _store(_lower(learned), "HLR-IN-USE", "DONE", _ceil({T: 1.5}))
    _store(learned, "HLR-NEW", "CHECKING", _ceil({T: 1.7}))
    _gate(tmp_path)
    item = next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-NEW")
    gv = item["gate"]
    assert gv["max_day_change"]["holiday_type"] == T and gv["forecast_date"] == str(PE_TODAY)
    assert gv["ceiling_change"][T]["old"] == 1.5 and gv["ceiling_change"][T]["new"] == 1.7
    assert "change_pct" in gv and gv["day_threshold_pct"] == 15.0 and item["ceiling_applies_to"] == [T]
    with db.read() as c:
        info = auto.status_info(c, date(2027, 1, 31), job.check_source())
    h = info["held_run"]
    assert h["run_id"] == "HLR-NEW" and h["max_day_change"] == gv["max_day_change"]
    assert h["ceiling_change"] == gv["ceiling_change"] and h["forecast_date"] == str(PE_TODAY)
    # A2: awaiting_approval because the run is held on a threshold (approvable), not because the ceiling changed
    assert info["awaiting_approval"] is True and info["max_day_change_pct"] == 15.0
    assert gv["auto_applied"] is False and "doi_lon_nhat_ngay" in gv["failed"] and "cho_duyet_tran" not in gv["failed"]
