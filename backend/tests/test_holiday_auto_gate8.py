"""1.4.18 fix round B-6 (reviewer LE22-FINAL-REV-1): unbounded day change (total in use 0) counted above the threshold,
approve refused when the run in use changed since the gate, days without a change % shown, ceilings carried in mode
fixed, switched-off types never compared nor held. Unit / integration with fakes: temporary app.db (conftest), small
synthetic official workbook; no live data."""
from datetime import date

import pytest

from app import db
from app.holiday import auto, ceiling, job, store
from app.messages import AppError
from test_holiday_auto_gate import _lower
from test_holiday_auto_gate6 import T, _ceil, _gate, _item, _set, _store, _summary, setup  # noqa: F401  (fixture)
from test_holiday_parallel_export import TODAY as PE_TODAY, learned  # noqa: F401  (fixture)


def _unbounded(monkeypatch):
    """The estimate of the days beyond the file: 0 with the factors in use, 10 with the new ones."""
    monkeypatch.setattr(auto, "_estimate", lambda h, acc, td: 0.0 if h is not None and h.run_id == "HLR-IN-USE"
                        else 10.0)


# ------------------------------------------------------------------ 2 + 4 unbounded change, unchecked days shown
def test_total_in_use_zero_is_above_the_threshold_and_approvable(tmp_path, learned, monkeypatch):
    _store(learned, "HLR-IN-USE", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    _unbounded(monkeypatch)
    g = _gate(tmp_path)
    assert g["status"] == "HELD" and g["failed"] == ["doi_lon_nhat_ngay"] and g["recheck"] is False
    it = _item(g, "doi_lon_nhat_ngay")
    assert it["kind"] == auto.DAY_THRESHOLD and "doi vo han" in it["detail"]
    assert g["max_day_change"]["reason"] == auto.UNBOUNDED_FROM_ZERO and g["max_day_change"]["pct"] is None
    un = g["unchecked_days"]
    assert un and all(x["reason"] == auto.UNBOUNDED_FROM_ZERO and x["total_in_use"] == 0 for x in un)
    assert all(x["pct"] is not None for x in g["day_changes_top"])          # the file days (same factors: 0 %)
    gv = next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-NEW")["gate"]
    assert gv["unchecked_days"] == un and gv["day_methods"] == g["day_methods"] and gv["prev_run_id"] == "HLR-IN-USE"
    with db.read() as c:
        assert auto.reference_run(c, job.check_source())["run_id"] == "HLR-NEW"     # held for the owner, not stuck
    assert auto.approve(actor="owner")["approved_run_id"] == "HLR-NEW"


def test_day_without_a_base_is_listed_as_not_checked():
    d = date(2027, 2, 6)
    ch = auto._day_changes({T: {d}}, {"days": {}, "base": {}, "other": 0.0}, None, None)
    assert ch[0]["reason"] == auto.UNCHECKED_NO_BASE and ch[0]["method"] == "khong_kiem_duoc"


# ------------------------------------------------------------------ 3 the run in use changed since the gate
def test_approve_refused_when_the_run_in_use_changed_since_the_gate(tmp_path, learned):
    _store(_lower(learned), "HLR-IN-USE", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    g = _gate(tmp_path)
    assert g["status"] == "HELD" and g["prev_run_id"] == "HLR-IN-USE"
    auto.undo(actor="owner")                                                   # the run it was compared with is undone
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW", actor="owner")
    assert e.value.code == "HOLIDAY_APPROVE_STALE" and e.value.status == 409
    assert _summary("HLR-NEW") and store.latest_run(db.connect(), job.check_source()) is None


# ------------------------------------------------------------------ 5 mode fixed carries the stored ceilings
def test_fixed_mode_carries_the_stored_ceiling_of_every_type(tmp_path, learned):
    _set(max_increase_mode="fixed")
    _store(learned, "HLR-IN-USE", "DONE", _ceil({T: 1.6, "Giỗ Tổ": 1.7}))
    _store(learned, "HLR-NEW", "CHECKING", _ceil({T: 1.95, "Giỗ Tổ": 1.9}))
    g = _gate(tmp_path)
    assert g["status"] == "DONE"
    c = _summary("HLR-NEW")["ceiling"]
    assert c["applies_to"] == [] and c["carried"] == {T: 1.6, "Giỗ Tổ": 1.7}
    _set(max_increase_mode="auto")                       # switching to auto: the ceilings in use, not max_increase
    with db.read() as conn:
        st = auto.settings(conn)
        assert ceiling.effective(c, st) == (1.5, {T: 1.6, "Giỗ Tổ": 1.7})
        d = auto.due(conn, date(2027, 1, 31), scope=job.check_source())
    assert [(x["holiday_type"], x["reasons"]) for x in d["due"]] == [(T, ["TRAN_CHUA_TINH"])]   # gated next time


# ------------------------------------------------------------------ 6 switched-off types
def test_switched_off_type_is_neither_compared_nor_held(tmp_path, learned):
    _set(disabled_types=T)
    _store(_lower(learned), "HLR-IN-USE", "DONE", _ceil({T: 1.5}))
    _store(learned, "HLR-NEW", "CHECKING", _ceil({T: 1.9}))
    g = _gate(tmp_path)
    assert g["status"] == "DONE" and g["max_day_change"] is None
    # A2: the item cho_duyet_tran is gone; the switched-off type changes no ceiling
    assert "khong co ngay le" in _item(g, "doi_lon_nhat_ngay")["detail"] and g["ceiling_changed_types"] == []
    c = _summary("HLR-NEW")["ceiling"]
    assert c["applies_to"] == [] and c["carried"] == {T: 1.5}
    with db.read() as conn:
        assert auto._day_type(auto._holiday(conn, "HLR-NEW", auto.adjust.read_calendar(conn), PE_TODAY,
                                            auto.settings(conn)), date(2027, 2, 4),
                              auto.adjust.parse_disabled(T)) is None
