"""1.4.20 task 1420-1: the base check of the automatic holiday learning split off du_lieu_day_du (holiday/auto.py:
du_lieu_day_du = days not loaded only, hard; nen_on_dinh = base_check_warning, APPROVABLE, key "nen" with the numbers of
learn.base_check_detail), GATE_VERSION, reference_run skipping a HELD record of 1.4.19 held on the warning alone, the
snapshot written by approve(); and learn.py's base_check_detail (diagnostics only: every learned number unchanged).

Kinds: unit = pure functions (learn._base_detail, learn_type on synthetic series, auto.hard_failures /
legacy_base_held) or functions on a temporary app.db; integration with fakes = the real gate over the synthetic official
workbook of test_holiday_parallel_export (conftest temporary DB); no live data."""
import dataclasses
import json
import subprocess
import sys
import types
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app import db, timeutil
from app.holiday import auto, history, job, store
from app.holiday import learn as hl
from app.messages import AppError
from app.timeutil import VN_TZ
from test_holiday_job import Usage, _configure
from test_holiday_learn import CAL as LCAL, _synth
from test_holiday_parallel_export import CALENDAR, TODAY as PE_TODAY, learned  # noqa: F401  (fixture)
from test_v1419_zero_gate import _active, _calendar, _gate, _item, _status, _summary

BASE = auto.BASE_ITEM
BACKEND = Path(__file__).resolve().parents[1]
BASE_COMMIT = "9d3b944"                 # 1.4.19: learn.py before 1420-1
DETAIL = {"2025": {"max_abs_ln": 0.616, "max_day": "2024-12-20", "max_k": -40, "level_f": 1.21, "drift_pct": 12.5,
                   "detrended_max": 0.106, "n_days": 28, "thr": 0.1},
          "2026": {"max_abs_ln": 0.08, "max_day": "2026-01-02", "max_k": -42, "level_f": 1.05, "drift_pct": -1.5,
                   "detrended_max": 0.05, "n_days": 28, "thr": 0.1},
          "2024": None}


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    monkeypatch.setattr(job, "free_ram_mb", lambda: 8000.0)
    timeutil.set_now_override(lambda: datetime(2027, 1, 31, 10, 0, tzinfo=VN_TZ))
    _configure()
    yield
    timeutil.set_now_override(None)


# ------------------------------------------------------------------ helpers
def _patch_summary(run_id, fn):
    with db.tx() as c:
        s = json.loads(c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()[0])
        fn(s)
        c.execute("UPDATE holiday_learn_runs SET summary_json=? WHERE run_id=?", (json.dumps(s), run_id))


def _store(lt, run_id, status="CHECKING", *, miss=0, warn=None, detail=None):
    """A run written by hand: miss = job.n_missing_days (None: not recorded), warn = base_check_warning of its type,
    detail = base_check_detail written into its stored diagnostics (store.DIAG_KEYS decides what write_learned keeps)."""
    if warn is not None:
        lt = dataclasses.replace(lt, diagnostics={**lt.diagnostics, "base_check_warning": list(warn)})
    ex = {"ceiling": {"mode": "auto", "types": {}}}
    if miss is not None:
        ex["job"] = {"n_missing_days": miss}
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, job.check_source(), [lt], CALENDAR, {}, status=status, extra_summary=ex)
    finally:
        conn.close()
    if detail is not None:
        _patch_summary(run_id, lambda s: [m.setdefault("diagnostics", {}).__setitem__("base_check_detail", detail)
                                         for m in s["types"]])


def _legacy_held(run_id, *, failed=("du_lieu_day_du",), miss=0, warn=True, version=None, lt=None):
    """A HELD record as the gate of 1.4.19 wrote it (no gate_version; du_lieu_day_du failed on the base warning)."""
    _store(lt, run_id, miss=miss, warn=["2025"] if warn else None)
    g = {"ok": False, "failed": list(failed), "recheck": False, "prev_run_id": "HLR-OLD", "awaiting_approval": False,
         "items": [{"name": n, "ok": False, "detail": "ngay thieu dong 0; canh bao nen {...}"} for n in failed]}
    if version is not None:
        g["gate_version"] = version
    _patch_summary(run_id, lambda s: s.__setitem__("gate", g))
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='HELD' WHERE run_id=?", (run_id,))


def _ref():
    with db.read() as c:
        r = auto.reference_run(c, job.check_source())
    return r["run_id"] if r else None


# ------------------------------------------------------------------ learn.py: base_check_detail
def _obs(k, start="2026-02-14"):
    n = len(k)
    z = np.zeros((1, n))
    return hl.Observation("TET_AM", 2026, np.datetime64(start, "D"), 5, np.asarray(k), z, z, z.astype(bool),
                          np.ones(1, dtype=bool), np.array(["F0"], dtype=object), np.array(["S0"], dtype=object),
                          np.array(["A"], dtype=object))


def test_base_detail_numbers_on_a_known_line():
    """ln f = 0.2 + 0.004 k on k -42..-15 plus one spike of +0.3 at k = -30: level, trend over 27 days, residual after
    the line and the day of the largest |ln f| (numpy reference: polyfit)."""
    p = hl.Params()
    k = np.arange(-50, 5)
    lnf = 0.2 + 0.004 * k
    lnf[k == -30] += 0.3
    f = np.exp(lnf)
    f[k == -20] = np.nan                                            # not a base day (like base_check)
    o = _obs(k)
    sel = (k >= -(p.base_from + p.anchor_shift)) & (k <= -(p.base_to + p.anchor_shift)) & np.isfinite(f) & (f > 0)
    d = hl._base_detail(o, f, sel, p)
    y, x = np.log(f[sel]), k[sel].astype(float)
    b, a = np.polyfit(x, y, 1)
    assert d["n_days"] == 27 and d["thr"] == p.base_check_thr == 0.10
    assert d["max_abs_ln"] == float(np.abs(y).max())
    assert d["max_k"] == -30 and d["max_day"] == str(np.datetime64("2026-02-14") - np.timedelta64(30, "D"))
    assert d["level_f"] == pytest.approx(float(np.exp(np.median(y))), rel=1e-12)
    assert d["drift_pct"] == pytest.approx((np.exp(b * 27) - 1) * 100, rel=1e-9)
    assert d["detrended_max"] == pytest.approx(float(np.abs(y - (a + b * x)).max()), rel=1e-9)
    assert 0.25 < d["detrended_max"] < 0.31                       # the spike stays, the slope is removed


def test_base_detail_none_below_8_days_and_without_spread():
    p = hl.Params()
    k = np.arange(-42, -14)
    f = np.full(len(k), 1.1)
    sel = np.zeros(len(k), dtype=bool)
    sel[:7] = True
    assert hl._base_detail(_obs(k), f, sel, p) is None                  # 7 days: None, never a division by 0
    sel[:8] = True
    d = hl._base_detail(_obs(k), f, sel, p)
    assert d["n_days"] == 8 and d["drift_pct"] == pytest.approx(0.0, abs=1e-9) and d["detrended_max"] < 1e-12
    same = _obs(np.full(len(k), -20))                                   # every day at one k: no line
    assert hl._base_detail(same, f, np.ones(len(k), dtype=bool), p) is None


def test_base_detail_non_finite_number_is_none_and_stored_as_null(learned):
    """B4: a trend so steep that exp(slope * 27) overflows gives drift_pct None (never the string "inf" of
    store._jsafe); every other number stays finite, and the stored summary is strict JSON."""
    p = hl.Params()
    k = np.arange(-50, 5)
    f = np.exp(np.clip(30.0 * (k + 28.5), -700, 700))                   # ln f spans about +-400 over the base days
    sel = (k >= -(p.base_from + p.anchor_shift)) & (k <= -(p.base_to + p.anchor_shift)) & np.isfinite(f) & (f > 0)
    d = hl._base_detail(_obs(k), f, sel, p)
    assert d["drift_pct"] is None and set(d) == set(auto.BASE_DETAIL_KEYS)
    assert all(np.isfinite(d[x]) for x in ("max_abs_ln", "level_f", "detrended_max", "thr")) and d["n_days"] > 8
    assert store._jsafe(d)["drift_pct"] is None
    json.dumps(store._jsafe(d), allow_nan=False)
    lt = dataclasses.replace(learned, diagnostics={**learned.diagnostics, "base_check_detail": {"2026": d}})
    _store(lt, "HLR-INF")
    det = _summary("HLR-INF")["types"][0]["diagnostics"]["base_check_detail"]["2026"]
    assert det["drift_pct"] is None and det["max_abs_ln"] == d["max_abs_ln"]


def _learn_with(mod, M):
    p = mod.Params()
    ex = mod.excluded_days(LCAL, p)
    return mod.learn_type([mod.observe_holiday(M, t, s, n, ex, p) for t, s, n in LCAL], p)


def _same_learning(a, b):
    """Every learned number and every diagnostic of a and b (b may have base_check_detail on top) byte-identical."""
    assert a.window == b.window and a.years == b.years and a.last_data_day == b.last_data_day
    for x, y in ((a.group_factors, b.group_factors), (a.sku_multipliers, b.sku_multipliers), (a.sku_abc, b.sku_abc)):
        pd.testing.assert_frame_equal(x, y, check_exact=True)
        assert pd.util.hash_pandas_object(x, index=True).tolist() == pd.util.hash_pandas_object(y, index=True).tolist()
    da = {k: v for k, v in a.diagnostics.items() if k != "base_check_detail"}
    db_ = {k: v for k, v in b.diagnostics.items() if k != "base_check_detail"}
    assert json.dumps(da, sort_keys=True, default=str) == json.dumps(db_, sort_keys=True, default=str)


def test_learn_type_numbers_unchanged_by_the_detail(monkeypatch):
    """The detail is computed beside base_check: with it stubbed out every learned number and diagnostic is identical,
    base_check / base_check_warning included; the detail's max_abs_ln IS base_check of each year."""
    M = _synth(n=60)
    with_detail = _learn_with(hl, M)
    monkeypatch.setattr(hl, "_base_detail", lambda *a, **k: None)
    without = _learn_with(hl, M)
    _same_learning(without, with_detail)
    d = with_detail.diagnostics
    assert set(d["base_check_detail"]) == set(d["base_check"]) == {"2025", "2026"}
    for y, v in d["base_check_detail"].items():
        assert v is not None and v["max_abs_ln"] == d["base_check"][y] and v["n_days"] >= 8
        assert set(v) == set(auto.BASE_DETAIL_KEYS)
    json.dumps(store._jsafe(d["base_check_detail"]), allow_nan=False)           # strict JSON (stored summary)


def test_learn_type_identical_to_1419(monkeypatch):
    """Before / after: learn.py of 1.4.19 (git BASE_COMMIT) and this one give the same learning on the same series."""
    try:
        src = subprocess.run(["git", "show", f"{BASE_COMMIT}:backend/app/holiday/learn.py"], cwd=BACKEND,
                             capture_output=True, check=True, timeout=30).stdout.decode("utf-8")
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git or the 1.4.19 commit is not available here")
    old = types.ModuleType("learn_1419")
    monkeypatch.setitem(sys.modules, "learn_1419", old)
    exec(compile(src, "learn_1419.py", "exec"), old.__dict__)               # noqa: S102 - the repository's own file
    assert "base_check_detail" not in src
    M = _synth(n=60)
    _same_learning(_learn_with(old, M), _learn_with(hl, M))


# ------------------------------------------------------------------ auto.py: constants and pure rules
def test_nen_on_dinh_is_approvable_and_du_lieu_day_du_stays_hard():
    assert BASE in auto.APPROVABLE and "du_lieu_day_du" not in auto.APPROVABLE and auto.GATE_VERSION == "1.4.20"
    assert auto.hard_failures({"failed": [BASE]}) == []
    assert auto.hard_failures({"failed": [BASE, "du_lieu_day_du"]}) == ["du_lieu_day_du"]
    assert auto.awaiting_approval({"ok": False, "failed": [BASE], "recheck": False}) is True
    assert auto.awaiting_approval({"ok": False, "failed": [BASE], "recheck": True}) is False


def test_legacy_base_held_reads_structured_fields_only():
    s = {"gate": {"failed": ["du_lieu_day_du"]}, "job": {"n_missing_days": 0},
         "types": [{"diagnostics": {"base_check_warning": ["2025"]}}]}
    assert auto.legacy_base_held(s) is True
    assert auto.legacy_base_held({**s, "gate": {"failed": ["du_lieu_day_du"], "gate_version": "1.4.20"}}) is False
    assert auto.legacy_base_held({**s, "gate": {"failed": ["du_lieu_day_du"], "gate_version": "1.4.21"}}) is False
    assert auto.legacy_base_held({**s, "gate": {"failed": ["du_lieu_day_du"], "gate_version": "1.4.19"}}) is True
    # 1420-1 review (B2): du_lieu_day_du beside other items, and days missing + a warning, are judged again too
    assert auto.legacy_base_held({**s, "gate": {"failed": ["du_lieu_day_du", "file_excel"]}}) is True
    assert auto.legacy_base_held({**s, "gate": {"failed": ["doi_lon_nhat_ngay", "du_lieu_day_du"]}}) is True
    assert auto.legacy_base_held({**s, "job": {"n_missing_days": 2}}) is True
    assert auto.legacy_base_held({**s, "gate": {"failed": ["tong_ngay_le"]}}) is False      # du_lieu_day_du passed
    assert auto.legacy_base_held({**s, "job": {}}) is False                        # count missing: fail-closed
    assert auto.legacy_base_held({**s, "job": {"n_missing_days": None}}) is False
    assert auto.legacy_base_held({**s, "job": {"n_missing_days": "0"}}) is False   # not an int
    assert auto.legacy_base_held({**s, "job": {"n_missing_days": True}}) is False
    assert auto.legacy_base_held({**s, "job": {"n_missing_days": 3}, "types": [{"diagnostics": {}}]}) is False
    assert auto.legacy_base_held({**s, "types": [{"diagnostics": {"base_check_warning": []}}]}) is False
    assert auto.legacy_base_held({**s, "gate": {"failed": ["du_lieu_day_du"], "items": [
        {"name": "du_lieu_day_du", "detail": "canh bao nen {'x': ['2025']}"}]}, "types": []}) is False  # never the text
    assert auto.legacy_base_held({}) is False and auto.legacy_base_held(None) is False


# ------------------------------------------------------------------ the gate (integration with fakes)
def test_1_warning_with_every_day_loaded_waits_for_the_owner(tmp_path, learned):
    """(1) warn + miss 0 -> only nen_on_dinh failed, awaiting approval, no hard failure, not learned again; the item
    carries the numbers (warned year first); the record carries GATE_VERSION and is the reference."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0, warn=["2025"], detail=DETAIL)
    g = _gate(tmp_path)
    assert g["failed"] == [BASE] and g["status"] == "HELD"
    assert g["awaiting_approval"] is True and auto.hard_failures(g) == [] and g["recheck"] is False
    assert g["gate_version"] == auto.GATE_VERSION == _summary("HLR-NEW")["gate"]["gate_version"]
    it = _item(g, BASE)
    assert [(e["year"], e["warned"]) for e in it["nen"]] == [("2025", True), ("2024", False), ("2026", False)]
    first = it["nen"][0]
    assert first["detrended_max"] == 0.106 and first["max_day"] == "2024-12-20" and first["thr"] == 0.1
    assert it["nen"][1]["level_f"] is None                                     # a year below 8 days: numbers None
    assert _item(g, "du_lieu_day_du")["ok"] is True
    assert _ref() == "HLR-NEW"                                                 # held for the owner: the reference


def test_1b_warning_of_a_run_without_detail_keeps_the_item_and_an_empty_list(tmp_path, learned):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    old_lt = dataclasses.replace(learned, diagnostics={k: v for k, v in learned.diagnostics.items()
                                                       if k != "base_check_detail"})      # learned before 1.4.20
    _store(old_lt, "HLR-NEW", miss=0, warn=["2025"])
    g = _gate(tmp_path)
    it = _item(g, BASE)
    assert g["failed"] == [BASE] and it["ok"] is False and it["nen"] == [] and "khong ghi chi tiet nen" in it["detail"]


@pytest.mark.parametrize("miss, warn, failed, recheck, awaiting", [
    (0, False, [], False, False),
    (0, True, [BASE], False, True),
    (3, False, ["du_lieu_day_du"], True, False),
    (3, True, ["du_lieu_day_du", BASE], True, False),          # (2) learned again when the days are loaded
])
def test_10_missing_days_times_base_warning(tmp_path, learned, miss, warn, failed, recheck, awaiting):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=miss, warn=["2025"] if warn else None, detail=DETAIL)
    g = _gate(tmp_path)
    assert g["failed"] == failed and g["recheck"] is recheck and g["awaiting_approval"] is awaiting
    assert g["status"] == ("DONE" if not failed else "HELD") and g["ok"] is (not failed)    # (4) no warning: as before
    assert _item(g, BASE)["ok"] is (not warn) and len(_item(g, BASE)["nen"]) == 3
    assert _ref() == ("HLR-OLD" if recheck else "HLR-NEW")


def test_3_count_not_recorded_is_a_hard_failure_not_learned_again(tmp_path, learned):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=None, warn=["2025"], detail=DETAIL)
    g = _gate(tmp_path)
    assert g["failed"] == ["du_lieu_day_du", BASE] and g["recheck"] is False and g["awaiting_approval"] is False
    assert auto.hard_failures(g) == ["du_lieu_day_du"] and "khong ghi nhan" in _item(g, "du_lieu_day_du")["detail"]
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.detail.endswith("['du_lieu_day_du']")
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-OLD"


def test_5_approve_a_run_held_only_on_the_base_check_stores_the_snapshot(tmp_path, learned):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0, warn=["2025"], detail=DETAIL)
    g = _gate(tmp_path)
    assert auto.approve("HLR-NEW", actor="owner") == {"approved_run_id": "HLR-NEW", "active_run_id": "HLR-NEW"}
    assert _status("HLR-NEW") == "DONE" and _active() == "HLR-NEW"
    ap = _summary("HLR-NEW")["approve"]
    assert ap["by"] == "owner" and ap["items"] == [BASE] and ap["nen"] == _item(g, BASE)["nen"]
    assert ap["nen"][0]["year"] == "2025" and ap["ceiling_types"] == []


def test_5b_approve_a_run_with_missing_days_is_refused(tmp_path, learned):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=3, warn=["2025"], detail=DETAIL)
    _gate(tmp_path)
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and "du_lieu_day_du" in e.value.detail
    assert BASE not in e.value.detail and _status("HLR-NEW") == "HELD"


# ------------------------------------------------------------------ records of 1.4.19 (no gate_version)
def test_6_9_a_1419_record_held_on_the_warning_is_still_refused(learned):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _legacy_held("HLR-H19", lt=learned)
    with pytest.raises(AppError) as e:
        auto.approve("HLR-H19")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.detail.endswith("['du_lieu_day_du']")
    assert _status("HLR-H19") == "HELD" and _active() == "HLR-OLD"


def test_8_reference_run_skips_a_1419_record_held_on_the_warning(learned):
    _calendar()
    """(8) a HELD record of 1.4.19 (miss 0, base warning, no gate_version) is not the reference (learned again with the
    gate of 1.4.20); a 1.4.20 record held on nen_on_dinh alone IS the reference (not learned again)."""
    _store(learned, "HLR-OLD", "DONE")
    _legacy_held("HLR-H19", lt=learned)
    assert _ref() == "HLR-OLD"
    with db.read() as c:
        d = auto.due(c, PE_TODAY, scope=job.check_source())
    assert d["upcoming"] and d["reference_run_id"] == "HLR-OLD"
    _store(learned, "HLR-H20", miss=0, warn=["2025"])
    _patch_summary("HLR-H20", lambda s: s.__setitem__("gate", {"ok": False, "failed": [BASE], "recheck": False,
                                                              "gate_version": auto.GATE_VERSION, "items": []}))
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='HELD' WHERE run_id='HLR-H20'")
    assert _ref() == "HLR-H20"
    with db.read() as c:
        assert auto.due(c, PE_TODAY, scope=job.check_source())["reference_run_id"] == "HLR-H20"


def test_8b_first_learning_held_on_the_warning_in_1419_is_learned_again(learned):
    """The case of 24/12/2026: the first automatic learning (no run in use) HELD by 1.4.19 on the warning alone: no
    reference at all, so the upcoming type is due again (CHUA_HOC)."""
    _calendar()
    _legacy_held("HLR-H19", lt=learned)
    assert _ref() is None
    with db.read() as c:
        d = auto.due(c, PE_TODAY, scope=job.check_source())
    assert d["reference_run_id"] is None and d["due"] and auto.CHUA_HOC in d["due"][0]["reasons"]


@pytest.mark.parametrize("kw", [
    {"warn": False},                               # no warning: genuine missing days (the rule before 1.4.20)
    {"warn": False, "miss": 3},
    {"miss": None},                                # count not recorded: fail-closed, never judged again by this rule
    {"version": "1.4.20"},                         # judged by the new gate already
    {"version": "1.4.21"},
])
def test_8c_other_held_records_stay_the_reference(learned, kw):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _legacy_held("HLR-H", lt=learned, **kw)
    assert _ref() == "HLR-H"


# 1420-1 review (B2): the rule covers every pre-1.4.20 record whose du_lieu_day_du failed beside a base warning (the old
# gate never learned days missing + a warning again, and judged du_lieu_day_du with the warning mixed in). Deliberate
# change: {"miss": 3} and {"failed": (du_lieu_day_du, lam_tron_file)} were in test_8c (kept as the reference) before.
@pytest.mark.parametrize("kw", [
    {"miss": 3},                                                # (a) days missing + warning
    {"failed": ("doi_lon_nhat_ngay", "du_lieu_day_du")},        # (b) beside a soft item
    {"failed": ("du_lieu_day_du", "tong_ngay_le")},
    {"failed": ("du_lieu_day_du", "lam_tron_file")},            # beside a hard item: judged again once with the new gate
    {"miss": 3, "failed": ("du_lieu_day_du", "doi_lon_nhat_ngay")},
    {"version": "1.4.19"},
])
def test_8d_legacy_held_records_with_a_base_warning_are_learned_again(learned, kw):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _legacy_held("HLR-H", lt=learned, **kw)
    assert _ref() == "HLR-OLD"
    with db.read() as c:
        assert auto.due(c, PE_TODAY, scope=job.check_source())["reference_run_id"] == "HLR-OLD"


@pytest.mark.parametrize("status", ["DONE", "UNDONE"])
def test_8e_a_legacy_shaped_record_that_is_not_held_is_never_skipped(learned, status):
    """Only HELD records are skipped: a DONE / UNDONE record with the same legacy gate stays the reference."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _legacy_held("HLR-H", lt=learned, miss=3, failed=("du_lieu_day_du", "doi_lon_nhat_ngay"))
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status=? WHERE run_id='HLR-H'", (status,))
    assert auto.legacy_base_held(_summary("HLR-H")) is True and _ref() == "HLR-H"


def test_8f_reference_is_the_newest_record_not_skipped(learned):
    """Newest first: a legacy HELD record (skipped) over a 1.4.20 HELD record on nen_on_dinh (the reference) over a DONE
    run; then over a legacy record held on genuine missing days only (no warning: the reference)."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-H20", miss=0, warn=["2025"])
    _patch_summary("HLR-H20", lambda s: s.__setitem__("gate", {"ok": False, "failed": [BASE], "recheck": False,
                                                              "gate_version": auto.GATE_VERSION, "items": []}))
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='HELD' WHERE run_id='HLR-H20'")
    _legacy_held("HLR-H19", lt=learned, miss=2)
    assert _ref() == "HLR-H20"
    _legacy_held("HLR-H19B", lt=learned, miss=2, warn=False)
    assert _ref() == "HLR-H19B"


def _production_shaped(learned, run_id):
    """As HLR-20261224002245-F57376 (read-only check of 24/12/2026): HELD, failed == ['du_lieu_day_du'],
    job.n_missing_days 0, no gate_version, base_check_warning on 2 types."""
    _legacy_held(run_id, lt=learned)

    def two_types(s):
        first = s["types"][0]
        first.setdefault("diagnostics", {})["base_check_warning"] = ["2025"]
        s["types"] = [first, {**first, "holiday_type": "Quốc khánh",
                              "diagnostics": {**first["diagnostics"], "base_check_warning": ["2024", "2025"]}}]
    _patch_summary(run_id, two_types)


def test_8g_the_production_record_stays_covered(learned):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _production_shaped(learned, "HLR-20261224002245-F57376")
    s = _summary("HLR-20261224002245-F57376")
    assert s["gate"]["failed"] == ["du_lieu_day_du"] and "gate_version" not in s["gate"]
    assert s["job"]["n_missing_days"] == 0 and sum(bool(m["diagnostics"]["base_check_warning"]) for m in s["types"]) == 2
    assert auto.legacy_base_held(s) is True and _ref() == "HLR-OLD"
    with pytest.raises(AppError) as e:                                         # still never approvable
        auto.approve("HLR-20261224002245-F57376")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and _status("HLR-20261224002245-F57376") == "HELD"


# ------------------------------------------------------------------ approve() of a recheck record (B1)
def test_approve_refuses_a_recheck_record_with_only_approvable_items(tmp_path, learned, monkeypatch):
    """The real gate: a run in use, a base warning and no holiday day in the newest Excel -> [nen_on_dinh, tong_ngay_le
    KHONG KIEM DUOC], recheck: no hard item, yet the total was never compared -> approve() refused, nothing changed."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0, warn=["2025"], detail=DETAIL)
    monkeypatch.setattr(auto, "_in_window", lambda h, d: False)
    g = _gate(tmp_path)
    assert sorted(g["failed"]) == sorted([BASE, "tong_ngay_le"]) and "KHONG KIEM DUOC" in _item(g, "tong_ngay_le")["detail"]
    assert g["recheck"] is True and g["awaiting_approval"] is False and auto.hard_failures(g) == []
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW", actor="owner")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.status == 409 and "recheck" in e.value.detail
    assert e.value.params["failed"] == sorted([BASE, "tong_ngay_le"])
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-OLD" and "approve" not in _summary("HLR-NEW")
    with pytest.raises(AppError) as e:                                         # "the newest HELD run" as well
        auto.approve()
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and _status("HLR-NEW") == "HELD"


@pytest.mark.parametrize("recheck", [True, False])
def test_approve_of_a_stored_nen_on_dinh_record_follows_its_recheck_flag(learned, recheck):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-H", miss=0, warn=["2025"])
    _patch_summary("HLR-H", lambda s: s.__setitem__("gate", {
        "ok": False, "failed": [BASE], "recheck": recheck, "prev_run_id": "HLR-OLD", "gate_version": auto.GATE_VERSION,
        "items": [{"name": BASE, "ok": False, "detail": "x", "nen": []}]}))
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='HELD' WHERE run_id='HLR-H'")
    if recheck:
        with pytest.raises(AppError) as e:
            auto.approve("HLR-H")
        assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.detail.endswith("learned again later (recheck)")
        assert _status("HLR-H") == "HELD" and _active() == "HLR-OLD"
    else:
        assert auto.approve("HLR-H")["approved_run_id"] == "HLR-H" and _status("HLR-H") == "DONE"


# ------------------------------------------------------------------ API view (B3)
def test_gate_view_carries_the_gate_version(tmp_path, learned):
    assert auto._gate_view({})["gate_version"] is None                         # a record before 1.4.20
    assert auto._gate_view({"gate_version": "1.4.20"})["gate_version"] == "1.4.20"
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0, warn=["2025"], detail=DETAIL)
    _gate(tmp_path)
    _legacy_held("HLR-H19", lt=learned)
    with db.read() as c:
        rows = {r["run_id"]: r for r in store.list_runs(c, job.check_source(), 10)}
    assert auto._run_item(rows["HLR-NEW"], None)["gate"]["gate_version"] == auto.GATE_VERSION
    assert auto._run_item(rows["HLR-H19"], None)["gate"]["gate_version"] is None
    v = auto.runs_view()
    assert {i["run_id"]: (i["gate"] or {}).get("gate_version") for i in v["items"]} == {
        "HLR-OLD": None, "HLR-NEW": auto.GATE_VERSION, "HLR-H19": None}


# ------------------------------------------------------------------ recheck / recheck_items in the view and approve() (DR2)
def _held(run_id, failed, *, recheck=False, items_later=None, kinds=None):
    """A HELD record of the gate of 1.4.20 written by hand: failed items, its recheck flag and (when not None) its
    recheck_items; kinds = {item: kind} of the failed items."""
    g = {"ok": False, "failed": list(failed), "recheck": recheck, "prev_run_id": "HLR-OLD",
         "gate_version": auto.GATE_VERSION,
         "items": [{"name": n, "ok": False, "detail": "x", **({"kind": kinds[n]} if kinds and n in kinds else {}),
                    **({"nen": []} if n == BASE else {})} for n in failed]}
    if items_later is not None:
        g["recheck_items"] = list(items_later)
    _patch_summary(run_id, lambda s: s.__setitem__("gate", g))
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET status='HELD' WHERE run_id=?", (run_id,))


def test_gate_view_carries_recheck_and_recheck_items(tmp_path, learned):
    """(1) the view the API sends (runs list, held run of the status) carries recheck (bool) and recheck_items (list);
    a record stored before has neither: False and []."""
    assert auto._gate_view({})["recheck"] is False and auto._gate_view({})["recheck_items"] == []
    v = auto._gate_view({"recheck": True, "recheck_items": ["file_excel"]})
    assert v["recheck"] is True and v["recheck_items"] == ["file_excel"]
    json.dumps(v, allow_nan=False)                                             # JSON-safe
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0, warn=["2025"], detail=DETAIL)
    g = _gate(tmp_path)
    assert g["recheck_items"] == [] and _summary("HLR-NEW")["gate"]["recheck_items"] == []
    _legacy_held("HLR-H19", lt=learned)
    with db.read() as c:
        rows = {r["run_id"]: r for r in store.list_runs(c, job.check_source(), 10)}
        info = auto.status_info(c, PE_TODAY, job.check_source())
    new = auto._run_item(rows["HLR-NEW"], None)["gate"]
    assert new["recheck"] is False and new["recheck_items"] == []
    old = auto._run_item(rows["HLR-H19"], None)["gate"]
    assert old["recheck"] is False and old["recheck_items"] == []
    assert info["held_run"]["run_id"] == "HLR-H19" and info["held_run"]["recheck"] is False
    assert info["held_run"]["recheck_items"] == []
    _patch_summary("HLR-H19", lambda s: s["gate"].update({"recheck": True, "recheck_items": ["du_lieu_day_du"]}))
    with db.read() as c:
        rows = {r["run_id"]: r for r in store.list_runs(c, job.check_source(), 10)}
        info = auto.status_info(c, PE_TODAY, job.check_source())
    g19 = auto._run_item(rows["HLR-H19"], None)["gate"]
    assert g19["recheck"] is True and g19["recheck_items"] == ["du_lieu_day_du"]
    assert info["held_run"]["recheck"] is True and info["held_run"]["recheck_items"] == ["du_lieu_day_du"]


def test_mixed_case_total_not_compared_beside_a_day_threshold_is_refused(tmp_path, learned, monkeypatch):
    """(2) the real gate: a run in use, no holiday day in the newest Excel (tong_ngay_le KHONG KIEM DUOC, time fixes it)
    and doi_lon_nhat_ngay above its threshold (approvable): rest is not a subset of recheck -> recheck False, yet the
    total was never compared -> recheck_items ['tong_ngay_le'] and approve() refused, the run stays HELD."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0, warn=None, detail=DETAIL)
    monkeypatch.setattr(auto, "_in_window", lambda h, d: False)
    orig = auto._day_changes

    def bumped(*a):
        ch = orig(*a)
        x = next(x for x in ch if x.get("pct") is not None)
        x["pct"] = 999.0                                                       # far above the day threshold
        return ch
    monkeypatch.setattr(auto, "_day_changes", bumped)
    g = _gate(tmp_path)
    assert sorted(g["failed"]) == ["doi_lon_nhat_ngay", "tong_ngay_le"]
    assert "KHONG KIEM DUOC" in _item(g, "tong_ngay_le")["detail"]
    assert _item(g, "doi_lon_nhat_ngay")["kind"] == auto.DAY_THRESHOLD and auto.hard_failures(g) == []
    assert g["recheck"] is False and g["recheck_items"] == ["tong_ngay_le"] and g["status"] == "HELD"
    assert _summary("HLR-NEW")["gate"]["recheck_items"] == ["tong_ngay_le"]
    json.dumps(_summary("HLR-NEW")["gate"]["recheck_items"], allow_nan=False)
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW", actor="owner")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.status == 409
    assert e.value.params["failed"] == ["tong_ngay_le"] and "recheck_items" in e.value.detail
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-OLD" and "approve" not in _summary("HLR-NEW")
    with db.read() as c:
        rows = {r["run_id"]: r for r in store.list_runs(c, job.check_source(), 10)}
    v = auto._run_item(rows["HLR-NEW"], None)["gate"]
    assert v["recheck"] is False and v["recheck_items"] == ["tong_ngay_le"]


def test_mixed_case_stored_record_is_refused(learned):
    """(2b) the same in the stored-record style: [tong_ngay_le, he_so_file_bang_lan_dang_dung], recheck False,
    recheck_items [tong_ngay_le] -> refused, HELD."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-H", miss=0)
    _held("HLR-H", ["he_so_file_bang_lan_dang_dung", "tong_ngay_le"], items_later=["tong_ngay_le"])
    with pytest.raises(AppError) as e:
        auto.approve("HLR-H")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.params["failed"] == ["tong_ngay_le"]
    assert _status("HLR-H") == "HELD" and _active() == "HLR-OLD"


@pytest.mark.parametrize("failed", [[BASE], [BASE, "he_so_file_bang_lan_dang_dung"]])
@pytest.mark.parametrize("later", [[], None])          # None: a record stored without recheck_items (before DR2)
def test_approve_without_recheck_items_still_works(learned, failed, later):
    """(3) + (4) a HELD record on approvable items only, recheck False, recheck_items empty or absent: approved."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-H", miss=0, warn=["2025"])
    _held("HLR-H", failed, items_later=later)
    assert ("recheck_items" in _summary("HLR-H")["gate"]) is (later is not None)
    assert auto.approve("HLR-H")["approved_run_id"] == "HLR-H" and _status("HLR-H") == "DONE"
    assert _summary("HLR-H")["approve"]["items"] == sorted(failed)


def test_old_record_without_recheck_items_follows_recheck_only(learned):
    """(4) a record stored before DR2 (no recheck_items) with recheck True is refused as before (the recheck refusal)."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-H", miss=0)
    _held("HLR-H", ["tong_ngay_le", BASE], recheck=True)
    assert "recheck_items" not in _summary("HLR-H")["gate"]
    with pytest.raises(AppError) as e:
        auto.approve("HLR-H")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and e.value.detail.endswith("learned again later (recheck)")
    assert _status("HLR-H") == "HELD"


def test_gate_error_record_carries_the_gate_version(tmp_path, learned, monkeypatch):
    """(5) an error of the gate is stored as the item 'loi' (HELD, learned again later) with GATE_VERSION."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0)

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(auto, "gate", boom)
    g = _gate(tmp_path)
    assert g["failed"] == ["loi"] and g["recheck"] is True and g["status"] == "HELD"
    assert g["gate_version"] == auto.GATE_VERSION == _summary("HLR-NEW")["gate"]["gate_version"]


# ------------------------------------------------------------------ R4 C1: a mixed HELD record is never a stuck reference
def _mixed_real_gate(tmp_path, monkeypatch):
    """The real gate of the mixed case: tong_ngay_le KHONG KIEM DUOC + doi_lon_nhat_ngay above its threshold."""
    monkeypatch.setattr(auto, "_in_window", lambda h, d: False)
    orig = auto._day_changes

    def bumped(*a):
        ch = orig(*a)
        next(x for x in ch if x.get("pct") is not None)["pct"] = 999.0
        return ch
    monkeypatch.setattr(auto, "_day_changes", bumped)
    return _gate(tmp_path)


def test_mixed_real_gate_is_not_the_reference_nor_awaiting_approval(tmp_path, learned, monkeypatch):
    """(R4 C1) the mixed HELD run (recheck False, recheck_items ['tong_ngay_le']) is refused by approve(), so it is
    skipped by reference_run (learned again later) and the status / the HOLIDAY_LEARN_HELD alert never say the owner
    may approve it."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", miss=0, detail=DETAIL)
    g = _mixed_real_gate(tmp_path, monkeypatch)
    assert g["recheck"] is False and g["recheck_items"] == ["tong_ngay_le"] and g["status"] == "HELD"
    assert g["awaiting_approval"] is False and auto.awaiting_approval(_summary("HLR-NEW")["gate"]) is False
    assert _ref() == "HLR-OLD"
    with db.read() as c:
        assert auto.due(c, PE_TODAY, scope=job.check_source())["reference_run_id"] == "HLR-OLD"
        info = auto.status_info(c, PE_TODAY, job.check_source())
        al = [json.loads(r[0]) for r in c.execute("SELECT params_json FROM alerts WHERE code='HOLIDAY_LEARN_HELD' "
                                                  "AND entity_id='HLR-NEW'")]
    assert info["held_run"]["run_id"] == "HLR-NEW" and info["held_run"]["awaiting_approval"] is False
    assert info["awaiting_approval"] is False and info["held_run"]["recheck_items"] == ["tong_ngay_le"]
    assert len(al) == 1 and al[0]["awaiting_approval"] is False
    assert sorted(al[0]["failed"]) == ["doi_lon_nhat_ngay", "tong_ngay_le"]


def test_mixed_stored_record_is_skipped_by_reference_run_and_due(learned):
    """(R4 C1) stored-record style: with a DONE run before it the reference is that run; without any, the reference is
    None and the upcoming type is due again (CHUA_HOC)."""
    _calendar()
    _store(learned, "HLR-H", miss=0)
    _held("HLR-H", ["doi_lon_nhat_ngay", "tong_ngay_le"], items_later=["tong_ngay_le"],
          kinds={"doi_lon_nhat_ngay": auto.DAY_THRESHOLD})
    assert _ref() is None
    with db.read() as c:
        d = auto.due(c, PE_TODAY, scope=job.check_source())
    assert d["reference_run_id"] is None and d["due"] and auto.CHUA_HOC in d["due"][0]["reasons"]
    _store(learned, "HLR-OLD", "DONE")
    with db.tx() as c:                                         # the DONE run is older than the held one
        c.execute("UPDATE holiday_learn_runs SET started_at='2000-01-01T00:00:00Z' WHERE run_id='HLR-OLD'")
    assert _ref() == "HLR-OLD"
    with db.read() as c:
        assert auto.due(c, PE_TODAY, scope=job.check_source())["reference_run_id"] == "HLR-OLD"


@pytest.mark.parametrize("failed, later", [
    ([BASE], []),                                              # held for the owner (recheck_items empty)
    ([BASE], None),                                            # the same, stored without the key
    (["doi_lon_nhat_ngay", "tong_ngay_le"], None),             # a record stored before DR2: as before (the reference)
])
def test_held_records_without_recheck_items_stay_the_reference(learned, failed, later):
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET started_at='2000-01-01T00:00:00Z' WHERE run_id='HLR-OLD'")
    _store(learned, "HLR-H", miss=0, warn=["2025"])
    _held("HLR-H", failed, items_later=later, kinds={"doi_lon_nhat_ngay": auto.DAY_THRESHOLD})
    assert ("recheck_items" in _summary("HLR-H")["gate"]) is (later is not None)
    assert _ref() == "HLR-H"
    with db.read() as c:
        assert auto.due(c, PE_TODAY, scope=job.check_source())["reference_run_id"] == "HLR-H"


# ------------------------------------------------------------------ R5: only when every hard failure is one time fixes
@pytest.mark.parametrize("failed, later, kinds, skipped", [
    (["file_excel", "he_so_hop_le"], ["file_excel"], {}, False),             # another hard item: the reference (1.4.19)
    (["du_lieu_day_du", "lam_tron_file"], ["du_lieu_day_du"], {}, False),
    (["file_excel", "khung_khop_lich"], ["file_excel"], {}, False),
    (["doi_lon_nhat_ngay", "du_lieu_day_du", BASE], ["du_lieu_day_du"],      # days missing beside approvable items only
     {"doi_lon_nhat_ngay": auto.DAY_THRESHOLD}, True),
    (["doi_lon_nhat_ngay", "tong_ngay_le"], ["tong_ngay_le"],                # the C1 case (no hard failure)
     {"doi_lon_nhat_ngay": auto.DAY_THRESHOLD}, True),
])
def test_recheck_items_skip_only_when_every_hard_failure_is_one_time_fixes(learned, failed, later, kinds, skipped):
    """reference_run skips a HELD record with recheck_items (recheck False) only when its hard failures are all among
    them; beside another hard failure it stays the reference and due() does not learn again (no more learning than
    1.4.19). approve() refuses every one of them."""
    _calendar()
    _store(learned, "HLR-OLD", "DONE")
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET started_at='2000-01-01T00:00:00Z' WHERE run_id='HLR-OLD'")
    _store(learned, "HLR-H", miss=0, warn=["2025"])
    _held("HLR-H", failed, items_later=later, kinds=kinds)
    g = _summary("HLR-H")["gate"]
    assert g["recheck"] is False and (set(auto.hard_failures(g)) <= set(later)) is skipped
    expected = "HLR-OLD" if skipped else "HLR-H"
    assert _ref() == expected
    with db.read() as c:
        d = auto.due(c, PE_TODAY, scope=job.check_source())
    assert d["reference_run_id"] == expected and d["upcoming"]
    if not skipped:
        assert d["due"] == []                                                  # nothing learned again
    with pytest.raises(AppError) as e:
        auto.approve("HLR-H")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and _status("HLR-H") == "HELD"
