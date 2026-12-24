"""1.4.20 task 1420-1-T1: the base check numbers (learn.base_check_detail) travel learn_type -> store.write_learned ->
store.run_summary -> auto.gate (nen_on_dinh, key "nen") -> auto.approve, on a REAL learning (a synthetic series whose
base days of 2026 drift, so base_check_warning is raised by learn.py itself, not written by hand).

Kinds: unit = learn_type on a synthetic series and the store round trip on a temporary app.db (conftest);
integration with fakes = the real gate / approve over the synthetic official workbook of test_holiday_parallel_export
(temporary DB, no BigQuery, no live data)."""
import dataclasses
import json
from datetime import datetime

import numpy as np
import pytest

from app import db, timeutil
from app.holiday import auto, history, job, store
from app.holiday import learn as hl
from app.messages import AppError
from app.timeutil import VN_TZ
from test_holiday_job import Usage, _configure
from test_holiday_parallel_export import (CAL, CALENDAR, D0, D1, EFFECT, S2, WEEK,  # noqa: F401  (learned = fixture)
                                          learned)
from test_v1419_zero_gate import _active, _calendar, _gate, _item, _status, _summary

BASE = auto.BASE_ITEM
KEYS = ("max_abs_ln", "max_day", "max_k", "level_f", "drift_pct", "detrended_max", "n_days", "thr")
TYPE = "Tết Âm lịch"


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    _configure()
    yield
    timeutil.set_now_override(None)


@pytest.fixture(scope="module")
def drifting():
    """The series of the `learned` fixture of test_holiday_parallel_export, but the base days of 2026 (k -42..-15) ramp up
    by 2.5 points per day around 1.0 (the level of the base is kept, so the window stays): learn.py itself finds base_check 2026 ~ 0.35 > 0.10 (warning ['2026']), 2025 stays calm."""
    rng = np.random.default_rng(0)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    n = 200
    lam = rng.uniform(5, 80, n)[:, None] * WEEK[hl._weekday(dates)][None, :]
    for _t, s, _l in CAL:
        for k, f in EFFECT.items():
            lam[:, int((s - D0).astype(int)) + k] *= f
    s2 = int((S2 - D0).astype(int))
    for k in range(-42, -14):
        lam[:, s2 + k] *= 1 + 0.025 * (k + 28.5)
    M = hl.SeriesMatrix(dates, [(f"F{i % 2}", f"S{i:04d}") for i in range(n)], rng.poisson(lam).astype(np.float32))
    p = hl.Params()
    exd = hl.excluded_days(CAL, p)
    lt = hl.learn_type([hl.observe_holiday(M, t, s, ln, exd, p) for t, s, ln in CAL], p)
    d = lt.diagnostics
    assert d["base_check_warning"] == ["2026"] and d["base_check"]["2026"] > 0.10 > d["base_check"]["2025"]
    assert lt.window == (-2, 6)                 # the effect window is intact: tong_ngay_le can be checked
    return lt


def _write(lts, run_id, status="CHECKING", *, miss=0):
    ex = {"ceiling": {"mode": "auto", "types": {}}}
    if miss is not None:
        ex["job"] = {"n_missing_days": miss}
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, job.check_source(), lts, CALENDAR, {}, status=status, extra_summary=ex)
    finally:
        conn.close()


def _types(run_id):
    return {m["holiday_type"]: m for m in _summary(run_id)["types"]}


def _only_nen_failed(tmp_path, lt, *, miss=0):
    """DONE run in use + a new real learning, gated: returns the gate record."""
    _calendar()
    _write([dataclasses.replace(lt, diagnostics={**lt.diagnostics, "base_check_warning": []})], "HLR-OLD", "DONE")
    _write([lt], "HLR-NEW", miss=miss)
    return _gate(tmp_path)


# ------------------------------------------------------------------ learn_type -> store -> run_summary
def test_store_round_trip_keeps_every_key_and_max_abs_ln_is_base_check(drifting):
    _write([drifting], "HLR-RT")
    d = _types("HLR-RT")[TYPE]["diagnostics"]
    det = d["base_check_detail"]
    assert set(det) == set(d["base_check"]) == {"2025", "2026"}
    for y, v in det.items():
        assert set(v) == set(KEYS) and v["max_abs_ln"] == d["base_check"][y]     # exact: JSON keeps the double
        assert v["n_days"] >= 8 and v["thr"] == 0.10
        assert all(v[k] is not None for k in KEYS)
    assert det == json.loads(json.dumps(store._jsafe(drifting.diagnostics["base_check_detail"])))
    assert d["base_check_warning"] == ["2026"] and det["2026"]["max_abs_ln"] > det["2026"]["thr"]
    assert det["2026"]["drift_pct"] > 50 > abs(det["2025"]["drift_pct"])           # the ramp is read as a trend
    assert det["2026"]["max_k"] in range(-42, -14) and det["2026"]["max_day"].startswith("2026-0")
    assert det["2026"]["detrended_max"] < det["2026"]["max_abs_ln"]                # the slope explains most of it


def test_store_round_trip_year_without_numbers_stays_null(drifting):
    """A year below 8 days has detail None: stored as null, read back as None (not dropped, not 0)."""
    lt = dataclasses.replace(drifting, diagnostics={**drifting.diagnostics,
                                                    "base_check_detail": {"2025": None,
                                                                          "2026": drifting.diagnostics[
                                                                              "base_check_detail"]["2026"]}})
    _write([lt], "HLR-NULL")
    det = _types("HLR-NULL")[TYPE]["diagnostics"]["base_check_detail"]
    assert "2025" in det and det["2025"] is None and det["2026"]["max_abs_ln"] > 0.10


# ------------------------------------------------------------------ the gate over a stored real learning
def test_gate_item_nen_carries_the_stored_numbers_warned_year_first(tmp_path, drifting):
    g = _only_nen_failed(tmp_path, drifting)
    det = _types("HLR-NEW")[TYPE]["diagnostics"]["base_check_detail"]
    it = _item(g, BASE)
    assert it["ok"] is False and g["failed"] == [BASE] and g["awaiting_approval"] is True and g["recheck"] is False
    assert auto.hard_failures(g) == [] and g["status"] == "HELD" and g["gate_version"] == auto.GATE_VERSION
    nen = it["nen"]
    assert nen and [(e["year"], e["warned"]) for e in nen] == [("2026", True), ("2025", False)]   # warned first
    for e in nen:
        assert e["holiday_type"] == TYPE and set(KEYS) <= set(e)
        assert {k: e[k] for k in KEYS} == det[e["year"]]
        assert e["base_check"] == e["max_abs_ln"]
    assert it["detail"].startswith("canh bao nen") and "2026" in it["detail"]
    assert _summary("HLR-NEW")["gate"]["items"][[x["name"] for x in g["items"]].index(BASE)]["nen"] == nen   # stored too


def test_gate_item_nen_max_8_entries_warned_years_first(tmp_path, drifting):
    """Five types x two years = 10 entries; the item keeps 8, the warned years (types 'b' and 'd') first."""
    names = ["Tết Âm lịch", "Tết Dương lịch", "Quốc khánh", "Giỗ Tổ", "Lễ 30/4"]
    cal = [{**r, "holiday_type": n} for n in names for r in CALENDAR]
    _calendar(cal)
    calm = dataclasses.replace(drifting, diagnostics={**drifting.diagnostics, "base_check_warning": []})
    mk = lambda n, warn: dataclasses.replace(drifting if warn else calm, holiday_type=n)   # noqa: E731
    conn = db.connect()
    try:
        store.write_learned(conn, "HLR-OLD", job.check_source(), [mk(n, False) for n in names], cal, {},
                            status="DONE", extra_summary={"ceiling": {"mode": "auto", "types": {}},
                                                          "job": {"n_missing_days": 0}})
        store.write_learned(conn, "HLR-NEW", job.check_source(), [mk(n, n in (names[1], names[3])) for n in names],
                            cal, {}, status="CHECKING", extra_summary={"ceiling": {"mode": "auto", "types": {}},
                                                                       "job": {"n_missing_days": 0}})
    finally:
        conn.close()
    nen = _item(_gate(tmp_path), BASE)["nen"]
    assert len(nen) == auto.BASE_MAX == 8
    assert [e["warned"] for e in nen] == [True, True] + [False] * 6
    assert [(e["holiday_type"], e["year"]) for e in nen[:2]] == sorted([(names[1], "2026"), (names[3], "2026")])
    assert all(e["max_abs_ln"] is not None for e in nen)                          # real numbers, none lost on the way


def test_gate_without_a_warning_lists_the_numbers_but_the_item_passes(tmp_path, drifting):
    calm = dataclasses.replace(drifting, diagnostics={**drifting.diagnostics, "base_check_warning": []})
    g = _only_nen_failed(tmp_path, calm)
    it = _item(g, BASE)
    assert it["ok"] is True and g["failed"] == [] and g["status"] == "DONE" and g["awaiting_approval"] is False
    assert [e["warned"] for e in it["nen"]] == [False, False]


# ------------------------------------------------------------------ end to end: HELD -> approve / refused
def test_end_to_end_only_the_base_check_failed_is_approved(tmp_path, drifting):
    g = _only_nen_failed(tmp_path, drifting)
    assert _status("HLR-NEW") == "HELD" and g["awaiting_approval"] is True and _active() == "HLR-OLD"
    assert auto.approve("HLR-NEW", actor="owner") == {"approved_run_id": "HLR-NEW", "active_run_id": "HLR-NEW"}
    assert _status("HLR-NEW") == "DONE" and _active() == "HLR-NEW"
    ap = _summary("HLR-NEW")["approve"]
    assert ap["by"] == "owner" and ap["items"] == [BASE] and ap["ceiling_types"] == []
    assert ap["nen"] == _item(g, BASE)["nen"] and ap["nen"][0]["year"] == "2026" and ap["nen"][0]["warned"] is True
    assert ap["nen"][0]["max_abs_ln"] == _types("HLR-NEW")[TYPE]["diagnostics"]["base_check"]["2026"]


def test_end_to_end_missing_days_and_base_warning_is_refused(tmp_path, drifting):
    g = _only_nen_failed(tmp_path, drifting, miss=4)
    assert g["failed"] == ["du_lieu_day_du", BASE] and g["recheck"] is True and g["awaiting_approval"] is False
    assert auto.hard_failures(g) == ["du_lieu_day_du"]
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.detail.endswith("['du_lieu_day_du']")
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-OLD" and "approve" not in _summary("HLR-NEW")


def test_end_to_end_count_not_recorded_and_base_warning_is_refused(tmp_path, drifting):
    g = _only_nen_failed(tmp_path, drifting, miss=None)
    assert g["failed"] == ["du_lieu_day_du", BASE] and g["recheck"] is False
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and _status("HLR-NEW") == "HELD"


def test_base_warning_with_no_excel_file_is_learned_again_not_awaiting(tmp_path, drifting):
    """nen_on_dinh beside an item that time fixes (no daily Excel yet): `rest` = {file_excel} <= recheck, so the run is
    learned again when the file exists; the owner is not asked yet."""
    _calendar()
    _write([dataclasses.replace(drifting, diagnostics={**drifting.diagnostics, "base_check_warning": []})],
           "HLR-OLD", "DONE")
    _write([drifting], "HLR-NEW")
    g = _gate(tmp_path, official=False)
    assert "file_excel" in g["failed"] and BASE in g["failed"] and g["recheck"] is True
    assert g["awaiting_approval"] is False and g["gate_version"] == auto.GATE_VERSION
    assert _item(g, BASE)["nen"][0]["year"] == "2026"
