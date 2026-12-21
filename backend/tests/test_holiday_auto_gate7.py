"""1.4.18 tester round (LE22-B-TEST-4): scenarios around the B-5 gate items of the automatic holiday learning
(holiday/auto.py): the ceiling change (A2, owner 22/12/2026: applied by itself when every item passes; was the item
cho_duyet_tran, HELD for approval), doi_lon_nhat_ngay (largest per (type, day) change) and the approval of its holds.

* Tet Duong learned over a 1.4.17 reference run (no stored ceiling): DONE at once with ceiling_change old -> new per
  type; Tet Am (not compared) keeps the ceiling in use and its TRAN_CHUA_TINH reason survives in due().
* the auto-applied run: the ceiling in use changes ONLY for the applies_to types.
* approve() refused (HOLIDAY_APPROVE_REFUSED) when doi_lon_nhat_ngay failed for a hard reason (days not checked / change
  not computable), also together with an approvable item; nothing changes. A stored cho_duyet_tran is refused.
* A day beyond the Excel without any model row to estimate from -> "KHONG KIEM DUOC" -> HELD with recheck.
Unit / integration with fakes: temporary app.db (conftest), small synthetic official workbook; no live data."""
import dataclasses
from datetime import datetime

import pytest

from app import db, timeutil
from app import settings_service as ss
from app.holiday import auto, ceiling, history, job, store
from app.messages import AppError
from app.timeutil import VN_TZ
from test_holiday_auto_gate import _lower
from test_holiday_job import Usage, _configure
import test_holiday_parallel_export as tpe
from test_holiday_parallel_export import CALENDAR, TODAY as PE_TODAY, _official, learned  # noqa: F401  (fixture)

T = "Tết Âm lịch"
TD = "Tết Dương lịch"


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    _configure()
    yield
    timeutil.set_now_override(None)


def _calendar(rows):
    with db.tx() as c:
        c.execute("DELETE FROM holiday_calendar")
        for r in rows:
            c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, "
                      "updated_at) VALUES (?,?,?,?,'','','')", (r["year"], r["holiday_type"], r["date_from"],
                                                                 r["date_to"]))


def _rename(rows, name, years=None):
    return [{**r, "holiday_type": name} for r in rows if years is None or r["year"] in years]


def _ceil(values: dict, **extra) -> dict:
    return {"mode": "auto", "hard": 2.0, "types": {t: {"value": v} for t, v in values.items()}, **extra}


def _store(lts, run_id, status, cal, ceil=None, started=None):
    conn = db.connect()
    try:
        extra = {"job": {"n_missing_days": 0}}
        if ceil is not None:
            extra["ceiling"] = ceil
        store.write_learned(conn, run_id, job.check_source(), lts, cal, {}, status=status, started_at=started,
                            extra_summary=extra)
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


def _status(run_id):
    with db.read() as c:
        return c.execute("SELECT status FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()[0]


def _set(**kw):
    ss.update("holiday_effect", kw, note="tests: LE22-B-TEST-4")


# ------------------------------------------------------------------ (1) Tet Duong over a run without a ceiling
def _tet_duong_scenario(learned):
    """Calendar: Tet Duong 2025-2027 (the anchors of the fixture), Tet Am only 2025-2026 (no 2027 period yet: it is
    neither upcoming nor in a window at the gate). Reference run in use = a 1.4.17 run of both types WITHOUT a stored
    ceiling; the new AUTO run learned both types again and computed 1.8 / 1.9."""
    cal = _rename(CALENDAR, TD) + _rename(CALENDAR, T, years=(2025, 2026))
    _calendar(cal)
    ltd, lta = (dataclasses.replace(learned, holiday_type=TD), dataclasses.replace(learned, holiday_type=T))
    _store([ltd, lta], "HLR-1417", "DONE", cal)
    _store([ltd, lta], "HLR-NEW", "CHECKING", cal, _ceil({TD: 1.8, T: 1.9}))
    _set(auto_learn_max_day_change_pct=100, auto_learn_max_total_change_pct=100)   # isolate the ceiling rule
    return cal


def test_tet_duong_over_a_run_without_ceiling_is_applied_by_itself_and_tet_am_keeps_its_reason(tmp_path, learned):
    """A2 (owner 22/12/2026; was: HELD cho_duyet_tran): every item passed -> DONE at once with the new ceiling of the
    compared type only; ceiling_change still records old -> new per type."""
    cal = _tet_duong_scenario(learned)
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and g["failed"] == [] and g["awaiting_approval"] is False and g["auto_applied"] is True
    assert g["recheck"] is False and _item(g, "doi_lon_nhat_ngay")["ok"] is True
    assert "cho_duyet_tran" not in [x["name"] for x in g["items"]]
    # old = the max_increase in use (1.5: no stored ceiling), new = the learned ceiling of the compared type only
    cc = g["ceiling_change"]
    assert cc[TD] == {"old": 1.5, "new": 1.8, "learned": 1.8, "applied": True}
    assert cc[T] == {"old": 1.5, "new": 1.5, "learned": 1.9, "applied": False}
    assert g["ceiling_changed_types"] == [TD]                                         # Tet Am did not change
    c = _summary("HLR-NEW")["ceiling"]
    assert c["applies_to"] == [TD] and ceiling.applied_types(c) == {TD}
    assert ceiling.effective(c, ss.HolidayEffectSettings())[1].get(T) is None       # Tet Am: no own ceiling in use
    assert _status("HLR-NEW") == "DONE" and _status("HLR-1417") == "DONE" and "approve" not in _summary("HLR-NEW")
    # Tet Duong is no longer due for its ceiling, Tet Am (a 2027 period now exists) still is
    _calendar(cal + _rename(CALENDAR, T, years=(2027,)))
    with db.read() as c:
        d = auto.due(c, datetime(2027, 1, 31).date(), scope=job.check_source())
    got = {x["holiday_type"]: x["reasons"] for x in d["due"]}
    assert "TRAN_CHUA_TINH" in got[T]
    assert "TRAN_CHUA_TINH" not in got.get(TD, [])


# ------------------------------------------------------------------ (2) auto apply: ceiling changes only for applies_to
def test_auto_applied_ceiling_changes_only_for_the_compared_types(tmp_path, learned):
    """A2 (was: the approval of a cho_duyet_tran hold): the run applied by its gate changes the ceiling in use ONLY for
    the applies_to types; nothing is left to approve."""
    _tet_duong_scenario(learned)
    st = ss.HolidayEffectSettings()
    before = ceiling.effective(_summary("HLR-1417").get("ceiling"), st)
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and g["auto_applied"] is True
    with db.read() as c:                                  # DONE: the new run is in use at once
        assert store.latest_run(c, job.check_source())["run_id"] == "HLR-NEW"
    s = _summary("HLR-NEW")
    assert "approve" not in s and s["gate"]["auto_applied"] is True
    base, per = ceiling.effective(s["ceiling"], st)
    assert before == (1.5, {}) and base == 1.5 and per == {TD: 1.8}                 # Tet Am stays at max_increase
    with pytest.raises(AppError) as e:                    # nothing HELD: nothing to approve
        auto.approve()
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING"


def test_same_ceiling_in_use_is_not_held(tmp_path, learned):
    cal = _rename(CALENDAR, TD) + _rename(CALENDAR, T, years=(2025, 2026))
    _calendar(cal)
    ltd = dataclasses.replace(learned, holiday_type=TD)
    _store([ltd], "HLR-USE", "DONE", cal, _ceil({TD: 1.8}))
    _store([ltd], "HLR-NEW", "CHECKING", cal, _ceil({TD: 1.8}))
    g = _gate(tmp_path)
    assert g["ceiling_changed_types"] == [] and g["status"] == "DONE" and g["awaiting_approval"] is False


# ------------------------------------------------------------------ (3) approve refused for a hard doi_lon_nhat_ngay
def _hold(run_id, items, learned_lt, cal):
    _store([learned_lt], run_id, "CHECKING", cal)
    conn = db.connect()
    try:
        store.set_status(conn, run_id, "HELD", gate={"failed": [i["name"] for i in items if not i["ok"]],
                                                     "items": items, "ok": False})
    finally:
        conn.close()


_DAY = {"name": "doi_lon_nhat_ngay", "ok": False, "detail": "x"}
# A2: the former approvable companion item cho_duyet_tran is gone; tong_ngay_le (threshold) is the approvable one now
_SOFT = {"name": "tong_ngay_le", "ok": False, "detail": "nguong"}
_TRAN = {"name": "cho_duyet_tran", "ok": False, "detail": "tran dang dung doi"}     # record of the item before A2


@pytest.mark.parametrize("kind", [auto.DAY_NOT_CHECKED, auto.DAY_ERROR])
@pytest.mark.parametrize("with_soft", [False, True])
def test_approve_refused_when_the_day_item_failed_for_a_hard_reason(learned, kind, with_soft):
    _calendar(CALENDAR)
    items = ([_SOFT] if with_soft else []) + [{**_DAY, "kind": kind}]
    _hold("HLR-H", items, learned, CALENDAR)
    with pytest.raises(AppError) as e:
        auto.approve("HLR-H", actor="owner")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.status == 409
    assert "doi_lon_nhat_ngay" in e.value.detail and "tong_ngay_le" not in e.value.detail
    assert _status("HLR-H") == "HELD" and "approve" not in _summary("HLR-H")


def test_approve_of_a_threshold_hold_is_allowed_and_a_stored_cho_duyet_tran_is_refused(learned):
    """A2: a run held on its thresholds (total + a day over its threshold) MAY still be approved by the owner (optional);
    a record failing the former item cho_duyet_tran is no longer approvable."""
    _calendar(CALENDAR)
    _hold("HLR-T", [_TRAN, {**_DAY, "kind": auto.DAY_THRESHOLD}], learned, CALENDAR)
    with pytest.raises(AppError) as e:
        auto.approve("HLR-T", actor="owner")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and "cho_duyet_tran" in e.value.detail
    assert "doi_lon_nhat_ngay" not in e.value.detail and _status("HLR-T") == "HELD"
    _hold("HLR-H", [_SOFT, {**_DAY, "kind": auto.DAY_THRESHOLD}], learned, CALENDAR)
    assert auto.approve("HLR-H", actor="owner")["approved_run_id"] == "HLR-H"
    assert _status("HLR-H") == "DONE"


# ------------------------------------------------------------------ (4) a day beyond the Excel that cannot be estimated
def test_day_beyond_the_file_without_model_rows_is_not_checkable_and_held_for_a_recheck(tmp_path, learned, monkeypatch):
    def only_outside_scope(fc):                         # no row of the model: nothing to estimate a later day from
        rows = []
        for j in range(tpe.N_SKU):
            for h, td in enumerate(tpe.DAYS, start=1):
                rows.append(tpe._row(f"S{2 * j + (0 if fc == 'F0' else 1):04d}", fc, td, h, "O", 1.0))
        return rows
    monkeypatch.setattr(tpe, "_official_rows", only_outside_scope)
    _calendar(CALENDAR)
    _store([_lower(learned)], "HLR-IN-USE", "DONE", CALENDAR, _ceil({T: 1.5}))
    _store([learned], "HLR-NEW", "CHECKING", CALENDAR, _ceil({T: 1.5}))
    g = _gate(tmp_path)
    it = _item(g, "doi_lon_nhat_ngay")
    assert it["ok"] is False and it["kind"] == auto.DAY_NOT_CHECKED and "KHONG KIEM DUOC" in it["detail"]
    assert g["day_methods"]["khong_kiem_duoc"] >= 1 and g["day_methods"]["thay_the"] == 0
    assert g["status"] == "HELD" and "doi_lon_nhat_ngay" in g["failed"]
    assert g["recheck"] is True                          # time (a later file) fixes it: learned again, not for approval
    assert _status("HLR-NEW") == "HELD"
    with pytest.raises(AppError) as e:                   # ... and the owner may not approve around it
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and "doi_lon_nhat_ngay" in e.value.detail
