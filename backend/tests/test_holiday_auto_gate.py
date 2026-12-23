"""1.4.18: automatic holiday learning, the cases around the safety gate / undo / due rule / ceiling that
test_holiday_auto.py and test_holiday_ceiling.py do not pin down (holiday/auto.py, holiday/ceiling.py, holiday/store.py).

* gate: PASS -> DONE; 20-day total over the threshold -> HELD and the previous DONE run stays the active one; no newest
  Excel -> HELD; the KIEM_CHUNG rounding row is informative only on an official Excel that carries the factors in use
  (column he_so_le, 1.4.17+) and must NOT be on a file without them; a genuinely failing other check still HELD.
* undo: the newest DONE run -> UNDONE, the previous one is active again; refused without a previous DONE run.
* a CHECKING / RUNNING row left by a killed process is closed FAILED at the next start and never read as active.
* due rule: edge days (start - today == N, N + 1, 0, negative = period already started), edited calendar -> learn again,
  unchanged source + calendar -> nothing due, one signature per state.
* ceiling: fixed mode = the numbers of 1.4.17; auto floor 1.5 and hard ceiling; 1 year vs 2 years.
Unit / integration with fakes: temporary app.db (conftest), temporary history folder, fake fetch (no BigQuery), small
synthetic official workbooks; no live data."""
import dataclasses
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app import db, timeutil
from app import settings_service as ss
from app.holiday import adjust, auto, calendar, ceiling, history, job, store
from app.holiday import learn as hl
from app.messages import AppError
from app.ml.sel2 import export as ex
from app.ml.sel2.xlsx_stream import Sheet, write_xlsx
from app.timeutil import VN_TZ
from test_holiday_job import TODAY, Usage, _configure, _fetch  # noqa: F401
from test_holiday_parallel_export import (CALENDAR, DAYS, N_SKU, TODAY as PE_TODAY, _official, _official_rows,  # noqa: F401
                                          learned)

PE_SCOPE_TYPE = "Tết Âm lịch"


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DF_HOLIDAY_DIR", str(tmp_path / "le"))
    monkeypatch.setattr(history.shutil, "disk_usage", lambda p: Usage(10 ** 12, 0, 500 * 1024 ** 3))
    timeutil.set_now_override(lambda: datetime(2026, 12, 19, 10, 0, tzinfo=VN_TZ))
    _configure()
    yield
    timeutil.set_now_override(None)


# ------------------------------------------------------------------ helpers
def _scope():
    return job.check_source()


def _calendar_pe():
    with db.tx() as c:
        c.execute("DELETE FROM holiday_calendar")
        for r in CALENDAR:
            c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, "
                      "updated_at) VALUES (?,?,?,?,'','','')", (r["year"], r["holiday_type"], r["date_from"],
                                                                 r["date_to"]))


def _store(lt, run_id, status, scope=None):
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, scope or _scope(), [lt], CALENDAR, {}, status=status,
                            extra_summary={"job": {"n_missing_days": 0}, "ceiling": {"mode": "auto", "types": {}}})
    finally:
        conn.close()


def _status(run_id):
    with db.read() as c:
        return c.execute("SELECT status FROM holiday_learn_runs WHERE run_id=?", (run_id,)).fetchone()[0]


def _active():
    with db.read() as c:
        r = store.latest_run(c, _scope())
    return r["run_id"] if r else None


def _set(**kw):
    ss.update("holiday_effect", kw, note="tests: 1.4.18 gate")


def _lower(lt):
    """The same learning without its increases: its 20-day total differs from `learned`."""
    gf = lt.group_factors.copy()
    gf["applied_factor"] = np.minimum(gf["applied_factor"], 1.0)
    return dataclasses.replace(lt, group_factors=gf, sku_multipliers=lt.sku_multipliers.iloc[0:0])


def _adjusted_official(tmp_path, *, bump=True, with_factor_columns=True, wrong_summary=False):
    """The synthetic official workbook of test_holiday_parallel_export (3 target days from 2027-01-31, the third one inside
    the Tết 2027 window), optionally in the layout of 1.4.17+: the six holiday columns appended and, inside the window,
    forecast_used of the rows of the model NOT equal to roundup(raw_value) (the factor in use made it differ).
    wrong_summary: TOM_TAT row counts that do not match the sheets (a genuinely failing, unrelated check)."""
    path = tmp_path / "official" / f"du_bao_{PE_TODAY:%Y%m%d}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(ex.COLUMNS20) + (list(adjust.EXTRA_COLUMNS) if with_factor_columns else [])
    i_td, i_used, i_src = cols.index("target_date"), cols.index("forecast_used"), cols.index("forecast_source")
    i_raw, i_reason = cols.index("raw_value"), cols.index("fallback_reason")
    sheets, n_bumped = [], 0
    for fc in ("F0", "F1"):
        rows = []
        for r in _official_rows(fc):
            r = list(r) + ([None] * len(adjust.EXTRA_COLUMNS) if with_factor_columns else [])
            model = (r[i_src] == "LIGHTGBM" and r[i_reason] in (None, "", ex.REASON_PREVIOUS) and r[i_raw] is not None)
            if bump and model and r[i_td] == DAYS[2]:
                r[i_used] = r[i_used] + 3
                n_bumped += 1
            rows.append(r)
        sheets.append(Sheet(ex.sheet_name(fc), cols, rows, len(rows), freeze_header=True, autofilter=True))
    assert not bump or n_bumped > 0
    n = N_SKU * len(DAYS) + (7 if wrong_summary else 0)
    summ = [["forecast_date", PE_TODAY]] + [[f"rows:{ex.sheet_name(fc)}", n] for fc in ("F0", "F1")]
    sheets += [Sheet("GIAI_THICH", ["Ghi chu mot dong", None, None, None, None], [["S0000", "F0", 1, 2.5, "x"]]),
               Sheet(ex.SHEET_SUMMARY, ex.SUMMARY_COLUMNS, summ, freeze_header=True, autofilter=True),
               Sheet(ex.SHEET_CONFIG, ex.CONFIG_COLUMNS, [["S0000", "F0", "Ten", None, "S0000", None, "u", "t"]])]
    write_xlsx(path, sheets)
    return path


def _item(g, name):
    return next(x for x in g["items"] if x["name"] == name)


def _alerts():
    with db.read() as c:
        return c.execute("SELECT COUNT(*) FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()[0]


# ------------------------------------------------------------------ gate: PASS -> DONE
def test_gate_first_auto_learning_without_a_run_in_use_is_applied_by_itself_and_not_compared(tmp_path, learned):
    """A2 (owner 22/12/2026; replaces K5 "the first automatic learning is HELD for approval"): no DONE run in use -> the
    total is not compared (nothing to compare with, informative) and, every other item passed, the run is DONE at once
    (auto_applied), without any approval, alert or cho_duyet failure."""
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-FIRST", "CHECKING")
    g = auto.run_gate("HLR-FIRST", _scope(), official=off, work_dir=tmp_path / "gate")
    assert g["ok"] is True and g["status"] == "DONE" and g["failed"] == [] and g["change_pct"] is None
    assert g["awaiting_approval"] is False and g["recheck"] is False and g["auto_applied"] is True
    assert g["prev_run_id"] is None
    t = _item(g, "tong_ngay_le")
    assert t["ok"] is True and "chua co" in t["detail"]                       # nothing to compare with: passed, noted
    assert _item(g, "cho_duyet")["ok"] is True                                # only held after an undo by the owner
    assert "cho_duyet_tran" not in [x["name"] for x in g["items"]]             # A2: the ceiling approval item is gone
    assert _item(g, "kiem_chung_thieu")["ok"] is True and "9/9" in _item(g, "kiem_chung_thieu")["detail"]
    assert _status("HLR-FIRST") == "DONE" and _active() == "HLR-FIRST" and _alerts() == 0
    with db.read() as c:
        s = store.run_summary(c, "HLR-FIRST")
    assert s["gate"]["status"] == "DONE" and s["gate"]["auto_applied"] is True and s["gate"]["at"]
    assert "approve" not in s                                                  # applied by the gate, not by the owner
    with pytest.raises(AppError) as e:
        auto.approve()                                                         # nothing held: nothing to approve
    assert e.value.code == "HOLIDAY_APPROVE_NOTHING"
    item = next(x for x in auto.runs_view()["items"] if x["run_id"] == "HLR-FIRST")
    assert item["active"] is True and item["gate"]["auto_applied"] is True and item["gate"]["at"] == s["gate"]["at"]


def test_gate_first_auto_learning_with_a_hard_failure_stays_held_and_cannot_be_approved(tmp_path, learned):
    """A2: the first automatic learning is applied only when every other item passes; a failing KIEM_CHUNG row (TOM_TAT
    counts that do not match the sheets) holds it, nothing is in use, the owner may NOT approve it."""
    _calendar_pe()
    path = _adjusted_official(tmp_path, wrong_summary=True)
    _store(learned, "HLR-FIRST", "CHECKING")
    g = auto.run_gate("HLR-FIRST", _scope(), official={"path": str(path), "forecast_date": PE_TODAY},
                      work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and "kiem_chung:tong_dong_khop_ban_chinh_thuc" in g["failed"]
    assert "cho_duyet" not in g["failed"] and g["awaiting_approval"] is False and g["auto_applied"] is False
    assert _status("HLR-FIRST") == "HELD" and _active() is None and _alerts() == 1
    with db.read() as c:
        info = auto.status_info(c, PE_TODAY, _scope())
    assert info["held_warning"] is True and info["awaiting_approval"] is False and info["auto_applied_run"] is None
    with pytest.raises(AppError) as e:
        auto.approve("HLR-FIRST")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and "kiem_chung:tong_dong_khop_ban_chinh_thuc" in e.value.detail
    assert _status("HLR-FIRST") == "HELD" and _active() is None


@pytest.mark.parametrize("drop", ["he_so_hop_le", "tat_ca", "thong_tin"])
def test_gate_with_a_missing_kiem_chung_row_is_held_and_cannot_be_approved(tmp_path, learned, monkeypatch, drop):
    """A2 (reviewer): the parallel workbook must return all 9 KIEM_CHUNG rows; a missing one (never read as passed)
    fails the hard item kiem_chung_thieu: HELD, not learned again by itself, not approvable, the run in use stays."""
    _calendar_pe()
    real = auto.pe.build_parallel_workbook

    def fewer(*a, **kw):
        res = real(*a, **kw)
        return {**res, "checks": [x for x in res["checks"] if x["kiem_tra"] != drop]}

    monkeypatch.setattr(auto.pe, "build_parallel_workbook", fewer)
    assert len(auto.KIEM_CHUNG_ITEMS) == 9
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    g = auto.run_gate("HLR-NEW", _scope(), official=off, work_dir=tmp_path / "gate")
    it = _item(g, "kiem_chung_thieu")
    assert it["ok"] is False and "8/9" in it["detail"] and drop in it["detail"]
    assert g["status"] == "HELD" and "kiem_chung_thieu" in g["failed"] and g["recheck"] is False
    assert g["awaiting_approval"] is False and g["auto_applied"] is False
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-OLD" and _alerts() == 1
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and "kiem_chung_thieu" in e.value.detail
    assert _status("HLR-NEW") == "HELD"


def _during_build(monkeypatch, action):
    """Runs `action` (another connection: the owner's click) once the gate items are computed and before run_gate
    writes the status: the window only the final transaction can see (an earlier click is also seen by cho_duyet)."""
    real = auto.gate

    def gate(*a, **kw):
        res = real(*a, **kw)
        action()
        return res

    monkeypatch.setattr(auto, "gate", gate)


def _undo():
    conn = db.connect()
    try:
        store.undo_latest(conn, _scope(), "owner")
    finally:
        conn.close()


@pytest.mark.parametrize("case", ["undo_in_use", "approve_older_held", "done_then_undone", "nothing"])
def test_run_in_use_changed_during_the_gate_is_held_for_a_recheck(tmp_path, learned, monkeypatch, case):
    """A2 round 3 (data-reviewer): the owner undoes the run in use / approves an older HELD run / a run becomes DONE and
    is undone while the gate builds its workbook: the gate passed against the run in use AT ITS START, so the new run is
    HELD lan_dang_dung_doi (recheck, never approvable, alert) instead of DONE. Nothing changed meanwhile: DONE as usual."""
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE")
    if case == "approve_older_held":
        _store(learned, "HLR-H", "CHECKING")
        conn = db.connect()
        try:
            store.set_status(conn, "HLR-H", "HELD", gate={"ok": False, "failed": ["tong_ngay_le"], "items": [],
                                                           "prev_run_id": "HLR-OLD"})
        finally:
            conn.close()
    _store(learned, "HLR-NEW", "CHECKING")
    expected_in_use = {"undo_in_use": None, "approve_older_held": "HLR-H", "done_then_undone": "HLR-OLD",
                       "nothing": "HLR-NEW"}[case]
    if case == "undo_in_use":
        _during_build(monkeypatch, _undo)
    elif case == "approve_older_held":
        _during_build(monkeypatch, lambda: auto.approve("HLR-H", actor="owner"))
    elif case == "done_then_undone":                    # the run in use is the same again, but an undo happened
        def done_then_undone():
            _store(learned, "HLR-MID", "DONE")
            _undo()
        _during_build(monkeypatch, done_then_undone)
    g = auto.run_gate("HLR-NEW", _scope(), official=off, work_dir=tmp_path / "gate")
    assert _active() == expected_in_use
    if case == "nothing":
        assert g["status"] == "DONE" and g["ok"] is True and g["auto_applied"] is True and _alerts() == 0
        assert auto.STALE_ITEM not in [x["name"] for x in g["items"]]
        return
    assert g["status"] == "HELD" and g["failed"] == [auto.STALE_ITEM] and g["recheck"] is True
    assert g["awaiting_approval"] is False and g["auto_applied"] is False and g["prev_run_id"] == "HLR-OLD"
    assert g["in_use_now"] == expected_in_use and _item(g, auto.STALE_ITEM)["ok"] is False
    assert _status("HLR-NEW") == "HELD" and _alerts() == 1
    with db.read() as c:
        s = store.run_summary(c, "HLR-NEW")
        info = auto.status_info(c, PE_TODAY, _scope())
        assert auto.reference_run(c, _scope())["run_id"] != "HLR-NEW"      # recheck: learned again later
    assert s["gate"]["failed"] == [auto.STALE_ITEM] and s["gate"]["status"] == "HELD" and s["gate"]["recheck"] is True
    assert info["held_warning"] is True and info["awaiting_approval"] is False
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED" and auto.STALE_ITEM in e.value.detail
    assert _status("HLR-NEW") == "HELD" and _active() == expected_in_use


def test_undo_while_the_workbook_is_built_holds_for_a_recheck_not_a_stuck_approval(tmp_path, learned, monkeypatch):
    """A2 round 3: an undo while the workbook is built is also seen by cho_duyet (the run is HELD by its items); the final
    transaction marks it lan_dang_dung_doi + recheck, so it is learned again later instead of staying the reference
    with an approval that HOLIDAY_APPROVE_STALE would refuse."""
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    real = auto.pe.build_parallel_workbook

    def build(*a, **kw):
        res = real(*a, **kw)
        _undo()
        return res

    monkeypatch.setattr(auto.pe, "build_parallel_workbook", build)
    g = auto.run_gate("HLR-NEW", _scope(), official=off, work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and set(g["failed"]) == {"cho_duyet", auto.STALE_ITEM}
    assert g["recheck"] is True and g["awaiting_approval"] is False and _active() is None and _alerts() == 1
    with db.read() as c:
        assert auto.reference_run(c, _scope())["run_id"] == "HLR-OLD"            # HLR-NEW is not a reference
        assert auto.status_info(c, PE_TODAY, _scope())["awaiting_approval"] is False
    with pytest.raises(AppError) as e:
        auto.approve("HLR-NEW")
    assert e.value.code == "HOLIDAY_APPROVE_REFUSED"


@pytest.mark.parametrize("failed, items, stored, expected", [
    (["cho_duyet_tran"], [], True, False),                     # a record of the item removed by A2: not approvable now
    (["tong_ngay_le"], [], False, True),                       # a threshold hold: approvable whatever was stored
    (["cho_duyet"], [], False, True),
    (["doi_lon_nhat_ngay"], [{"name": "doi_lon_nhat_ngay", "ok": False, "kind": "nguong"}], False, True),
    (["doi_lon_nhat_ngay"], [{"name": "doi_lon_nhat_ngay", "ok": False, "kind": "khong_kiem_duoc"}], True, False),
    (["kiem_chung_thieu"], [], True, False),
])
def test_status_awaiting_approval_is_recomputed_from_the_held_record(learned, failed, items, stored, expected):
    """A2 (reviewer): status_info never reads the stored awaiting_approval flag: HELD, no recheck and no hard failure."""
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-H", "CHECKING")
    conn = db.connect()
    try:
        store.set_status(conn, "HLR-H", "HELD", gate={"ok": False, "failed": failed, "items": items, "recheck": False,
                                                      "awaiting_approval": stored, "status": "HELD"})
        info = auto.status_info(conn, PE_TODAY, _scope())
    finally:
        conn.close()
    assert info["held_warning"] is True and info["held_run"]["run_id"] == "HLR-H"
    assert info["awaiting_approval"] is expected and info["held_run"]["awaiting_approval"] is expected
    # a record learned again by itself (recheck) is never awaiting approval
    with db.tx() as c:
        s = json.loads(c.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id='HLR-H'").fetchone()[0])
        s["gate"]["recheck"] = True
        c.execute("UPDATE holiday_learn_runs SET summary_json=? WHERE run_id='HLR-H'", (json.dumps(s),))
    with db.read() as c:
        assert auto.status_info(c, PE_TODAY, _scope())["awaiting_approval"] is False


def test_gate_pass_with_a_done_run_in_use_goes_straight_to_done_without_approval(tmp_path, learned):
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEXT", "CHECKING")
    g = auto.run_gate("HLR-NEXT", _scope(), official=off, work_dir=tmp_path / "gate")
    assert g["ok"] is True and g["status"] == "DONE" and g["failed"] == [] and g["awaiting_approval"] is False
    assert _item(g, "cho_duyet")["ok"] is True and _active() == "HLR-NEXT" and _alerts() == 0
    assert g["auto_applied"] is True and g["prev_run_id"] == "HLR-OLD"
    with db.read() as c:
        assert "approve" not in store.run_summary(c, "HLR-NEXT")


def test_gate_pass_over_the_same_factors_has_zero_change_and_makes_the_new_run_active(tmp_path, learned):
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    assert _active() == "HLR-OLD"                                             # CHECKING is never read as active
    g = auto.run_gate("HLR-NEW", _scope(), official=off, work_dir=tmp_path / "gate")
    assert g["status"] == "DONE" and g["change_pct"] == 0 and g["prev_run_id"] == "HLR-OLD"
    assert g["total_new"] == g["total_in_use"] > 0 and g["file"] == off["path"].rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
    assert _active() == "HLR-NEW" and _status("HLR-OLD") == "DONE"


# ------------------------------------------------------------------ gate: 20-day total over the threshold -> HELD
@pytest.mark.parametrize("threshold, expected", [(0.001, "HELD"), (1000 / 10, "DONE")])
def test_gate_total_change_against_the_threshold(tmp_path, learned, threshold, expected):
    _calendar_pe()
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    _store(_lower(learned), "HLR-IN-USE", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    # B-5: the per-day rule (doi_lon_nhat_ngay, default 15 %) is a second rule: the total changes 12.4 % but one day
    # exceeds 15 %. The DONE case raises the day threshold to its maximum to isolate the total-change rule (the day
    # rule itself is covered by test_holiday_auto_gate6.py); the HELD case keeps the default day threshold.
    _set(auto_learn_max_total_change_pct=threshold, **({"auto_learn_max_day_change_pct": 100} if expected == "DONE" else {}))
    g = auto.run_gate("HLR-NEW", _scope(), official=off, work_dir=tmp_path / "gate")
    assert g["status"] == expected and g["change_pct"] not in (None, 0) and g["threshold_pct"] == threshold
    assert _status("HLR-NEW") == expected
    if expected == "HELD":
        assert "tong_ngay_le" in g["failed"] and set(g["failed"]) <= {"tong_ngay_le", "doi_lon_nhat_ngay"}
        assert g["ok"] is False and g["recheck"] is False                      # a real change, not time
        assert _active() == "HLR-IN-USE" and _alerts() == 1                   # the previous DONE run stays the latest
        with db.read() as c:
            a = c.execute("SELECT level, entity_type, entity_id FROM alerts WHERE code='HOLIDAY_LEARN_HELD'").fetchone()
        assert tuple(a) == ("WARNING", "holiday_learn_run", "HLR-NEW")
        assert _item(g, "tong_ngay_le")["ok"] is False and "nguong" in _item(g, "tong_ngay_le")["detail"]
        assert "tong_20_ngay" not in [x["name"] for x in g["items"]]           # the old item name is gone
        # only the total (and the per-day rule of B-5) is the reason
        assert all(x["ok"] for x in g["items"] if x["name"] not in ("tong_ngay_le", "doi_lon_nhat_ngay"))
        assert g["compared_days"] and g["compared_days"][2] >= 1               # the holiday-window days were compared
    else:
        assert g["failed"] == [] and _active() == "HLR-NEW" and _alerts() == 0


def test_totals_cover_only_the_first_20_target_days_of_the_file(tmp_path):
    path = _official(tmp_path)
    inside = auto.totals(path, PE_TODAY, [None])[0]
    assert inside > 0
    assert auto.totals(path, date(2030, 1, 1), [None, None]) == [0.0, 0.0]            # no target day of that range
    assert auto.totals(path, PE_TODAY, [None], days=1)[0] < inside                    # a shorter range: fewer days
    two = auto.totals(path, PE_TODAY, [None, None])
    assert two[0] == two[1] == inside


# ------------------------------------------------------------------ gate: no newest Excel -> HELD
def test_gate_without_any_excel_is_held_and_nothing_changes(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    g = auto.run_gate("HLR-NEW", _scope(), work_dir=tmp_path / "gate")           # official=None: export_runs is empty
    assert g["status"] == "HELD" and "file_excel" in g["failed"]
    assert not any(x["name"].startswith("kiem_chung:") for x in g["items"])        # nothing was built
    assert _item(g, "file_excel")["ok"] is False and "tong_ngay_le" not in [x["name"] for x in g["items"]]
    assert _status("HLR-NEW") == "HELD" and _active() == "HLR-OLD" and _alerts() == 1


def test_newest_excel_skips_rows_whose_file_is_gone(tmp_path):
    f_old = tmp_path / "old.xlsx"
    f_old.write_bytes(b"x")
    with db.tx() as c:
        for i, (fd, path, ts) in enumerate((("2026-12-17", str(f_old), "2026-12-17T01:00:00+00:00"),
                                            ("2026-12-18", str(tmp_path / "gone.xlsx"), "2026-12-18T01:00:00+00:00"))):
            c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES (?,?,?,?,?)",
                      (f"E{i}", fd, 1, path, ts))
    with db.read() as c:
        r = auto._newest_excel(c)
    assert r["id"] == "E0" and r["forecast_date"] == "2026-12-17"               # the newer row's file does not exist
    f_old.unlink()
    with db.read() as c:
        assert auto._newest_excel(c) is None                                     # no file at all -> None


# ------------------------------------------------------------------ 1419-6: export_runs.path is relative to the data folder
def _rel_export(data_dir, eid, rel, created_at="2026-12-18T01:00:00+00:00", fd="2026-12-18", make=True):
    """An export_runs row with the path stored as sel2/export.py writes it (relative, "/"), its file in the data folder."""
    if make:
        f = data_dir.joinpath(*rel.split("/"))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
    with db.tx() as c:
        c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES (?,?,?,?,?)",
                  (eid, fd, 1, rel, created_at))


def test_newest_excel_resolves_a_relative_path_against_the_data_folder_not_the_cwd(tmp_path, data_dir, monkeypatch):
    rel = "exports/du_bao/20261218/du_bao_20261218_v2.xlsx"
    _rel_export(data_dir, "E1", rel)
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")                                    # the production CWD is not the data folder
    with db.read() as c:
        r = auto._newest_excel(c)
    expected = data_dir.resolve().joinpath(*rel.split("/"))
    assert r["id"] == "E1" and Path(r["path"]).is_absolute() and Path(r["path"]) == expected
    with db.read() as c:                                                         # the stored row itself is unchanged
        assert c.execute("SELECT path FROM export_runs WHERE id='E1'").fetchone()[0] == rel


def test_newest_excel_accepts_backslashes_in_a_relative_path(data_dir, monkeypatch, tmp_path):
    _rel_export(data_dir, "E1", "exports/du_bao/20261218/a.xlsx")
    with db.tx() as c:
        c.execute("UPDATE export_runs SET path=? WHERE id='E1'", ("exports\\du_bao\\20261218\\a.xlsx",))
    monkeypatch.chdir(tmp_path)
    with db.read() as c:
        r = auto._newest_excel(c)
    assert r["id"] == "E1" and Path(r["path"]) == data_dir.resolve() / "exports" / "du_bao" / "20261218" / "a.xlsx"


def test_newest_excel_skips_a_relative_path_with_dotdot(tmp_path, data_dir, monkeypatch):
    (tmp_path / "escape.xlsx").write_bytes(b"x")                                # exists outside the data folder
    _rel_export(data_dir, "E0", "exports/ok.xlsx", created_at="2026-12-17T01:00:00+00:00", fd="2026-12-17")
    _rel_export(data_dir, "E1", "../escape.xlsx", make=False)                    # newer, but escapes the data folder
    monkeypatch.chdir(data_dir)
    with db.read() as c:
        r = auto._newest_excel(c)
    assert r["id"] == "E0" and Path(r["path"]) == data_dir.resolve() / "exports" / "ok.xlsx"


@pytest.mark.skipif(os.name != "nt", reason="drive-relative paths (C:name) exist on Windows only")
def test_newest_excel_skips_a_relative_path_that_resolves_outside_the_data_folder(tmp_path, data_dir, monkeypatch):
    """A drive-relative path ("C:name", not absolute) leaves the data folder once joined: skipped even when it exists."""
    (tmp_path / "outside.xlsx").write_bytes(b"x")
    monkeypatch.chdir(tmp_path)                                                  # C:outside.xlsx = <tmp_path>\outside.xlsx
    rel = f"{tmp_path.drive}outside.xlsx"
    assert not Path(rel).is_absolute() and Path(rel).resolve().is_file()
    _rel_export(data_dir, "E1", rel, make=False)
    with db.read() as c:
        assert auto._newest_excel(c) is None


def test_newest_excel_still_accepts_an_absolute_stored_path(tmp_path, data_dir, monkeypatch):
    f = tmp_path / "abs" / "du_bao.xlsx"                                         # outside the data folder, absolute
    f.parent.mkdir()
    f.write_bytes(b"x")
    _rel_export(data_dir, "E1", str(f), make=False)
    monkeypatch.chdir(data_dir)
    with db.read() as c:
        r = auto._newest_excel(c)
    assert r["id"] == "E1" and r["path"] == str(f)


def test_gate_finds_the_daily_excel_by_its_relative_path_with_the_cwd_elsewhere(tmp_path, data_dir, monkeypatch, learned):
    """1419-6: both real AUTO runs (22/12, 23/12) were HELD at file_excel because the relative export_runs.path was
    tested against the working directory. Stored relative (as export.py does), CWD elsewhere: file_excel passes."""
    _calendar_pe()
    src = _official(tmp_path)
    rel = f"exports/du_bao/{PE_TODAY:%Y%m%d}/{src.name}"
    dest = data_dir.joinpath(*rel.split("/"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.replace(dest)
    with db.tx() as c:
        c.execute("INSERT INTO export_runs(id, forecast_date, version, path, created_at) VALUES (?,?,?,?,?)",
                  ("E1", str(PE_TODAY), 1, rel, "2027-01-31T03:00:00+00:00"))
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    g = auto.run_gate("HLR-NEW", _scope(), work_dir=tmp_path / "gate")           # official=None: _newest_excel
    assert _item(g, "file_excel")["ok"] is True and "file_excel" not in g["failed"]
    assert g["file"] == dest.name and g["forecast_date"] == str(PE_TODAY)
    assert any(x["name"].startswith("kiem_chung:") for x in g["items"])          # the parallel workbook was built


def test_gate_error_is_held_never_done_by_default(tmp_path, learned):
    _calendar_pe()
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    bad = tmp_path / "broken.xlsx"
    bad.write_bytes(b"not a workbook")
    g = auto.run_gate("HLR-NEW", _scope(), official={"path": str(bad), "forecast_date": PE_TODAY},
                      work_dir=tmp_path / "gate")
    assert g["status"] == "HELD" and g["failed"] == ["loi"] and _status("HLR-NEW") == "HELD"
    assert _active() == "HLR-OLD" and _alerts() == 1


# ------------------------------------------------------------------ gate: rounding row informative on a 1.4.17+ file
def test_rounding_check_is_informative_on_an_official_file_that_carries_the_factors(tmp_path, learned):
    _calendar_pe()
    off = {"path": str(_adjusted_official(tmp_path)), "forecast_date": PE_TODAY}
    assert auto._has_factor_columns(off["path"]) is True
    _store(learned, "HLR-NEW", "CHECKING")
    g = auto.run_gate("HLR-NEW", _scope(), official=off, work_dir=tmp_path / "gate")
    lam = _item(g, "kiem_chung:lam_tron_trung_ban_chinh_thuc")
    assert lam["ok"] is True and "tham khao" in lam["detail"] and "he_so_le" in lam["detail"]
    assert "khac lam_tron(raw_value): 0" not in lam["detail"]                     # the mismatch is real, just not fatal
    assert _item(g, "kiem_chung:tat_ca")["ok"] is True                           # tat_ca recomputed from the other rows
    # the informative rounding row is not what holds the run; A2: no run in use -> applied by itself (no approval)
    assert g["ok"] is True and g["status"] == "DONE" and g["failed"] == [] and _status("HLR-NEW") == "DONE"
    assert _item(g, "lam_tron_file")["ok"] is True                               # the bumped rows carry no factor
    assert _active() == "HLR-NEW"
    # with a DONE run in use the same file passes the gate straight to DONE
    _store(learned, "HLR-NEXT", "CHECKING")
    g = auto.run_gate("HLR-NEXT", _scope(), official=off, work_dir=tmp_path / "gate")
    assert g["ok"] is True and g["status"] == "DONE" and _status("HLR-NEXT") == "DONE" and _active() == "HLR-NEXT"


def test_rounding_check_still_fails_on_a_file_without_the_factor_columns(tmp_path, learned):
    """Same mismatch, official file of 1.4.16 layout (no he_so_le): the special rule must NOT apply -> HELD."""
    _calendar_pe()
    path = _adjusted_official(tmp_path, with_factor_columns=False)
    assert auto._has_factor_columns(path) is False
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    g = auto.run_gate("HLR-NEW", _scope(), official={"path": str(path), "forecast_date": PE_TODAY},
                      work_dir=tmp_path / "gate")
    assert g["status"] == "HELD"
    assert set(g["failed"]) == {"kiem_chung:lam_tron_trung_ban_chinh_thuc", "kiem_chung:tat_ca"}
    assert "tham khao" not in _item(g, "kiem_chung:lam_tron_trung_ban_chinh_thuc")["detail"]
    assert _active() == "HLR-OLD" and _alerts() == 1


def test_unmodified_file_without_factor_columns_passes_the_rounding_row(tmp_path, learned):
    """Control: no mismatch -> the row passes by itself on both layouts (the informative branch is not needed)."""
    _calendar_pe()
    for i, wf in enumerate((False, True)):
        path = _adjusted_official(tmp_path / f"v{i}", bump=False, with_factor_columns=wf)
        off = {"path": str(path), "forecast_date": PE_TODAY}
        with db.tx() as c:                                                       # nothing in use at the start of each layout
            c.execute("UPDATE holiday_learn_runs SET status='UNDONE' WHERE status='DONE'")
        assert _active() is None
        _store(learned, f"HLR-C{i}", "CHECKING")
        g = auto.run_gate(f"HLR-C{i}", _scope(), official=off, work_dir=tmp_path / "gate")
        assert _item(g, "kiem_chung:lam_tron_trung_ban_chinh_thuc")["ok"] is True
        assert ("tham khao" in _item(g, "kiem_chung:lam_tron_trung_ban_chinh_thuc")["detail"]) is wf
        # A2: the first run ever (i == 0, nothing in use) is applied by itself (the rounding row passed). For i == 1 the
        # runs of i == 0 were set UNDONE above (= undone by the owner): the next AUTO run waits for the owner
        # (cho_duyet after an undo, kept by A2), the rounding row passing all the same
        if i == 0:
            assert g["status"] == "DONE" and g["failed"] == [], (wf, g["failed"])
        else:
            assert g["status"] == "HELD" and g["failed"] == ["cho_duyet"], (wf, g["failed"])
            assert "hoan tac" in _item(g, "cho_duyet")["detail"] and g["awaiting_approval"] is True
            assert auto.approve(f"HLR-C{i}")["active_run_id"] == f"HLR-C{i}"
        assert _active() == f"HLR-C{i}"
        _store(learned, f"HLR-D{i}", "CHECKING")                                 # a run in use: straight to DONE
        g = auto.run_gate(f"HLR-D{i}", _scope(), official=off, work_dir=tmp_path / "gate")
        assert g["status"] == "DONE", (wf, g["failed"])


def test_a_genuinely_failing_other_check_still_holds_on_a_file_with_the_factor_columns(tmp_path, learned):
    """The rounding row is excused, but TOM_TAT counts that do not match the sheets still fail the gate."""
    _calendar_pe()
    path = _adjusted_official(tmp_path, wrong_summary=True)
    _store(learned, "HLR-OLD", "DONE")
    _store(learned, "HLR-NEW", "CHECKING")
    g = auto.run_gate("HLR-NEW", _scope(), official={"path": str(path), "forecast_date": PE_TODAY},
                      work_dir=tmp_path / "gate")
    assert g["status"] == "HELD"
    assert "kiem_chung:tong_dong_khop_ban_chinh_thuc" in g["failed"] and "kiem_chung:tat_ca" in g["failed"]
    assert "kiem_chung:lam_tron_trung_ban_chinh_thuc" not in g["failed"]          # excused (informative) on this file
    assert _active() == "HLR-OLD" and _status("HLR-NEW") == "HELD" and _alerts() == 1


def test_gate_frame_mismatch_with_the_calendar_holds(tmp_path, learned):
    """The learned anchor days no longer match the calendar: khung_khop_lich fails (and no result window is not it)."""
    _calendar_pe()
    lt = dataclasses.replace(learned, diagnostics={**(learned.diagnostics or {}), "anchor_days": [9]})
    with db.read() as c:
        cal_rows = adjust.read_calendar(c)
    # whatever the diagnostics hold, the gate item is exactly "no mismatch" of adjust.frame_mismatch
    expected_ok = not adjust.frame_mismatch([lt], cal_rows)
    _store(lt, "HLR-NEW", "CHECKING")
    off = {"path": str(_official(tmp_path)), "forecast_date": PE_TODAY}
    g = auto.run_gate("HLR-NEW", _scope(), official=off, work_dir=tmp_path / "gate")
    assert _item(g, "khung_khop_lich")["ok"] is expected_ok
    assert _item(g, "co_ket_qua")["ok"] is True and _item(g, "he_so_hop_le")["ok"] is True


# ------------------------------------------------------------------ undo
def _done(rid, started):
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, finished_at, status, scope_key, params_json, "
                  "summary_json, calendar_json) VALUES (?,?,?,?,?,?,?,?)",
                  (rid, started, started, "DONE", _scope(), "{}", "{}", "[]"))


def _runs_status():
    with db.read() as c:
        return {r[0]: r[1] for r in c.execute("SELECT run_id, status FROM holiday_learn_runs")}


def test_undo_latest_done_goes_back_one_run_at_a_time_and_the_only_run_can_be_undone_too():
    """K5: undo steps back one DONE run at a time; undoing the ONLY DONE run is allowed and leaves no run in use
    (active_run_id None = every factor x1.0); only when no DONE run is left is it refused."""
    for i, rid in enumerate(("A", "B", "C")):
        _done(rid, f"2026-12-1{i}T01:00:00+00:00")
    conn = db.connect()
    try:
        assert store.undo_latest(conn, _scope(), "tester") == {"undone_run_id": "C", "active_run_id": "B"}
        assert store.latest_run(conn, _scope())["run_id"] == "B"
        assert store.undo_latest(conn, _scope()) == {"undone_run_id": "B", "active_run_id": "A"}
        assert store.undo_latest(conn, _scope()) == {"undone_run_id": "A", "active_run_id": None}    # the only DONE run
        assert store.latest_run(conn, _scope()) is None
        with pytest.raises(LookupError, match="no DONE run"):
            store.undo_latest(conn, _scope())
    finally:
        conn.close()
    assert _runs_status() == {"A": "UNDONE", "B": "UNDONE", "C": "UNDONE"}        # the refused undo changed nothing
    with db.read() as c:
        u = store.run_summary(c, "C")["undo"]
        assert store.run_summary(c, "A")["undo"]["active_again"] is None
    assert u["by"] == "tester" and u["active_again"] == "B" and u["at"]


def test_undo_refused_without_any_done_run_and_held_runs_are_not_a_previous():
    conn = db.connect()
    try:
        with pytest.raises(LookupError, match="no DONE run"):
            store.undo_latest(conn, _scope())                                    # nothing at all: still refused
    finally:
        conn.close()
    with pytest.raises(AppError) as e:
        auto.undo("tester")
    assert e.value.code == "HOLIDAY_UNDO_NOTHING" and e.value.status == 409
    _done("A", "2026-12-10T01:00:00+00:00")
    with db.tx() as c:                                                           # a HELD / CHECKING run is never "previous"
        for rid, st, ts in (("H", "HELD", "2026-12-11T01:00:00+00:00"), ("K", "CHECKING", "2026-12-12T01:00:00+00:00")):
            c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key, params_json, summary_json, "
                      "calendar_json) VALUES (?,?,?,?,?,?,?)", (rid, ts, st, _scope(), "{}", "{}", "[]"))
    conn = db.connect()
    try:
        # only one DONE run: it is undone (allowed since K5) and the newer HELD / CHECKING runs do not take its place
        assert store.undo_latest(conn, _scope()) == {"undone_run_id": "A", "active_run_id": None}
        with pytest.raises(LookupError, match="no DONE run"):
            store.undo_latest(conn, _scope())                                    # HELD / CHECKING are not DONE
    finally:
        conn.close()
    assert _runs_status() == {"A": "UNDONE", "H": "HELD", "K": "CHECKING"}
    with pytest.raises(AppError) as e:
        auto.undo("tester")
    assert e.value.code == "HOLIDAY_UNDO_NOTHING" and e.value.status == 409
    _done("B", "2026-12-13T01:00:00+00:00")
    assert auto.undo("tester") == {"undone_run_id": "B", "active_run_id": None}   # the UNDONE A is not a previous either


def test_undo_does_not_touch_another_scope():
    _done("A", "2026-12-10T01:00:00+00:00")
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key, params_json, summary_json, "
                  "calendar_json) VALUES ('X1','2026-12-09T01:00:00+00:00','DONE','OTHER','{}','{}','[]')")
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key, params_json, summary_json, "
                  "calendar_json) VALUES ('X2','2026-12-11T01:00:00+00:00','DONE','OTHER','{}','{}','[]')")
    conn = db.connect()
    try:
        # X1 / X2 are not this scope's history: A is the only DONE run here, so nothing is "active again" after it
        assert store.undo_latest(conn, _scope()) == {"undone_run_id": "A", "active_run_id": None}
        with pytest.raises(LookupError, match="no DONE run"):
            store.undo_latest(conn, _scope())                                    # nothing left in this scope
        assert store.undo_latest(conn, "OTHER") == {"undone_run_id": "X2", "active_run_id": "X1"}   # the other scope's own
    finally:
        conn.close()
    assert _runs_status() == {"A": "UNDONE", "X1": "DONE", "X2": "UNDONE"}


# ------------------------------------------------------------------ CHECKING row left by a killed process
def test_checking_and_running_rows_are_closed_failed_at_the_next_start(learned):
    _calendar_pe()
    _done("D1", "2026-12-10T01:00:00+00:00")
    _store(learned, "HLR-KILLED", "CHECKING")                                    # an AUTO run killed before its gate
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, status, scope_key, params_json, summary_json, "
                  "calendar_json) VALUES ('R1','2026-12-18T01:00:00+00:00','RUNNING',?,'{}','{}','[]')", (_scope(),))
    assert _active() == "D1"                                                     # CHECKING / RUNNING are never active
    out = job.run_learn(fetch=_fetch(), today=TODAY)
    st = _runs_status()
    assert st["HLR-KILLED"] == "FAILED" and st["R1"] == "FAILED" and st["D1"] == "DONE"
    assert st[out["run_id"]] == "DONE" and _active() == out["run_id"]
    with db.read() as c:
        row = c.execute("SELECT finished_at FROM holiday_learn_runs WHERE run_id='HLR-KILLED'").fetchone()
        assert row[0]                                                            # closed with a finish time
        assert store.run_summary(c, "HLR-KILLED").get("types")                   # its summary is kept, not erased


# ------------------------------------------------------------------ due rule: edge days
T = date(2026, 12, 19)


def _row(f, to=None, typ="Tết Dương lịch"):
    return {"holiday_type": typ, "date_from": f.isoformat(), "date_to": (to or f).isoformat()}


@pytest.mark.parametrize("start_offset, n, included", [
    (31, 31, True),      # start - today == N
    (32, 31, False),     # N + 1
    (1, 1, True), (2, 1, False),
    (0, 31, True),       # starts today
    (0, 1, True),
])
def test_upcoming_start_offset_edges(start_offset, n, included):
    got = auto.upcoming([_row(T + timedelta(days=start_offset))], T, n)
    assert [u["days_to_start"] for u in got] == ([start_offset] if included else [])


@pytest.mark.parametrize("start_offset, end_offset, included", [
    (-1, 0, True),       # started yesterday, ends today: still has days to forecast
    (-3, 4, True),       # negative days_to_start, period running
    (-1, -1, False),     # ended yesterday
    (-30, -2, False),
])
def test_upcoming_period_already_started(start_offset, end_offset, included):
    got = auto.upcoming([_row(T + timedelta(days=start_offset), T + timedelta(days=end_offset))], T, 31)
    assert [u["days_to_start"] for u in got] == ([start_offset] if included else [])


def test_upcoming_is_sorted_and_respects_disabled_types_and_normalisation():
    cal = [_row(T + timedelta(days=20), typ="Tết Âm lịch"), _row(T + timedelta(days=5)),
           _row(T + timedelta(days=3), typ="  giỗ  tổ ")]
    assert [u["date_from"] for u in auto.upcoming(cal, T, 31)] == [(T + timedelta(days=d)).isoformat()
                                                                    for d in (3, 5, 20)]
    got = auto.upcoming(cal, T, 31, "Tết Âm lịch, tết dương lịch")
    assert [u["holiday_type"] for u in got] == [auto.upcoming(cal, T, 31)[0]["holiday_type"]]   # only the third type is left
    assert auto.upcoming([], T, 31) == []


def _due_at(today, **kw):
    with db.read() as c:
        return auto.due(c, today, scope=_scope(), **kw)


def test_due_edge_days_end_to_end_with_the_seeded_calendar():
    """Tết Dương lịch 2027-01-01 (one day) is the only upcoming period on 2026-12-19 (13 days)."""
    _set(auto_learn_days_before=12)
    assert _due_at(T)["due"] == [] and _due_at(T)["upcoming"] == []             # N = 12 < 13
    _set(auto_learn_days_before=13)
    d = _due_at(T)
    assert [(x["holiday_type"], x["days_to_start"]) for x in d["due"]] == [("Tết Dương lịch", 13)]
    _set(auto_learn_days_before=31)
    assert [x["days_to_start"] for x in _due_at(date(2026, 12, 31))["due"]] == [1]
    d0 = _due_at(date(2027, 1, 1))                                               # starts today (0 days)
    assert [x["days_to_start"] for x in d0["due"]] == [0] and d0["due"][0]["reasons"] == ["CHUA_HOC"]
    assert _due_at(date(2027, 1, 2))["due"] == []                                # period over, next one is 33 days away
    _set(auto_learn_days_before=33)
    assert [x["holiday_type"] for x in _due_at(date(2027, 1, 2))["due"]] == ["Tết Âm lịch"]
    with db.tx() as c:                                                           # a multi-day period already started
        c.execute("UPDATE holiday_calendar SET date_to='2027-01-03' WHERE date_from='2027-01-01'")
    _set(auto_learn_days_before=31)
    started = _due_at(date(2027, 1, 2))
    assert [x["days_to_start"] for x in started["due"]] == [-1]
    on_last_day = _due_at(date(2027, 1, 3))["due"]                                  # date_to == today: still upcoming
    assert [x["days_to_start"] for x in on_last_day if x["holiday_type"] == "Tết Dương lịch"] == [-2]
    after = _due_at(date(2027, 1, 4))["due"]                                        # ended yesterday: gone; Tết Âm lịch 31 d
    assert [(x["holiday_type"], x["days_to_start"]) for x in after] == [("Tết Âm lịch", 31)]


def test_due_nothing_when_disabled_type_or_switch_off_setting_does_not_stop_the_pure_rule():
    _set(disabled_types="Tết Dương lịch")
    assert _due_at(T)["due"] == [] and _due_at(T)["signature"] is None
    _set(disabled_types="", auto_learn_enabled=False)
    assert len(_due_at(T)["due"]) == 1       # due() is the rule only; the switch is checked by the scheduler (tested there)


def _ref(run_id="HLR-REF", status="DONE", today="2026-12-19", started="2026-12-19T01:00:00+00:00"):
    with db.tx() as c:
        c.execute("INSERT INTO holiday_learn_runs(run_id, started_at, finished_at, status, scope_key, params_json, "
                  "summary_json, calendar_json) VALUES (?,?,?,?,?,?,?,?)",
                  (run_id, started, started, status, _scope(), json.dumps({"today": today}),
                   json.dumps({"types": [{"holiday_type": t, "window": [-3, 1], "diagnostics": {}}
                                         for t in ("Tết Dương lịch", "Tết Âm lịch")],
                               "ceiling": {"mode": "auto", "types": {}}}),
                   json.dumps(store.calendar_dicts(job.read_calendar()), ensure_ascii=False)))


@pytest.mark.parametrize("status, due_again", [("DONE", False), ("HELD", False), ("UNDONE", False),
                                              ("FAILED", True), ("CHECKING", True), ("RUNNING", True)])
def test_only_done_held_undone_runs_count_as_the_reference(status, due_again):
    _ref(status=status)
    assert bool(_due_at(T)["due"]) is due_again


def test_unchanged_source_and_calendar_never_give_a_second_learning_but_an_edit_does():
    _ref()
    assert _due_at(T)["due"] == [] and _due_at(T + timedelta(days=1))["due"] == []   # same state, next day: nothing
    # editing the UPCOMING period alone does not change what is learned from (only past periods are learned)
    with db.tx() as c:
        c.execute("UPDATE holiday_calendar SET date_from='2027-01-02', date_to='2027-01-02' WHERE year=2027 AND "
                  "holiday_type='Tết Dương lịch'")
    assert _due_at(T)["due"] == []
    # a past period edited -> learn again
    with db.tx() as c:
        c.execute("UPDATE holiday_calendar SET date_to='2026-01-02' WHERE date_from='2026-01-01'")
    d1 = _due_at(T)
    assert [x["reasons"] for x in d1["due"]] == [["KY_QUA_KHU_DOI"]]
    # a past period added -> learn again, another state, another signature
    with db.tx() as c:
        c.execute("INSERT INTO holiday_calendar(year, holiday_type, date_from, date_to, note, created_at, updated_at) "
                  "VALUES (2024, 'Tết Dương lịch', '2024-01-01', '2024-01-01', '', '', '')")
    d2 = _due_at(T)
    assert [x["reasons"] for x in d2["due"]] == [["KY_QUA_KHU_DOI"]] and d2["signature"] != d1["signature"]
    # a past period deleted -> learn again
    with db.tx() as c:
        c.execute("DELETE FROM holiday_calendar WHERE date_from IN ('2024-01-01', '2025-01-01')")
    assert [x["reasons"] for x in _due_at(T)["due"]] == [["KY_QUA_KHU_DOI"]]


def test_signature_and_job_key_one_per_day_and_state():
    d = _due_at(T)
    assert d["signature"] and _due_at(T)["signature"] == d["signature"]            # deterministic
    k1, k2 = auto.job_key(T, d["signature"]), auto.job_key(T + timedelta(days=1), d["signature"])
    assert k1 != k2 and k1 == f"HOLIDAY_LEARN:AUTO:2026-12-19:{d['signature']}"
    _ref()
    with db.tx() as c:
        c.execute("UPDATE holiday_calendar SET date_to='2026-01-02' WHERE date_from='2026-01-01'")
    assert _due_at(T)["signature"] not in (None, d["signature"])                   # the reference run is part of the state


def test_new_period_that_became_past_since_the_reference_is_a_change():
    """A reference learned on 2025-06-01: the 2026-01-01 period was not past then, is past now -> KY_QUA_KHU_DOI."""
    _ref(today="2025-06-01")
    assert [x["reasons"] for x in _due_at(T)["due"]] == [["KY_QUA_KHU_DOI"]]


# ------------------------------------------------------------------ ceiling
def _used(f, strength, cap):
    """The factor used, written again here on purpose: f < 1 -> f ** strength, f > 1 -> min(f, cap)."""
    return f ** strength if f < 1 else min(f, cap)


@pytest.mark.parametrize("max_increase", [1.0, 1.25, 1.5, 2.0, 3.7, 5.0])
def test_fixed_mode_is_exactly_the_1417_numbers(max_increase):
    stored = {"types": {"Tết Âm lịch": {"value": 1.99}, "Tết Dương lịch": {"value": 1.62}}}
    st = ss.HolidayEffectSettings(max_increase_mode="fixed", max_increase=max_increase, max_increase_hard=5)
    base, per = ceiling.effective(stored, st)
    assert base == max_increase and per == {}                                          # stored ceilings are ignored
    for f in (0.0, 0.2, 0.5, 0.99, 1.0, 1.01, 1.3, 1.5, 1.62, 1.87, 2.4, 6.0):
        for strength in (0.0, 0.25, 1.0):
            assert adjust.used_factor(f, strength, base) == _used(f, strength, max_increase)
    # the same with nothing stored and with garbage stored
    assert ceiling.effective(None, st) == (max_increase, {}) and ceiling.effective("x", st) == (max_increase, {})


def test_auto_mode_with_a_ceiling_equal_to_the_default_gives_the_1417_numbers():
    st = ss.HolidayEffectSettings()                                                    # auto, max_increase 1.5, hard 2.0
    base, per = ceiling.effective({"types": {"T": {"value": ceiling.FLOOR}}}, st)
    assert base == 1.5 and per == {"T": 1.5}
    for f in (0.3, 0.9, 1.0, 1.4, 1.5, 1.9):
        assert adjust.used_factor(f, 0.25, per["T"]) == adjust.used_factor(f, 0.25, 1.5)


def test_effective_auto_ignores_unusable_stored_values_and_clamps_to_the_current_hard():
    st = ss.HolidayEffectSettings(max_increase_hard=1.8)
    stored = {"types": {"A": {"value": 1.7}, "B": {"value": 2.4}, "C": {"value": 0.9}, "D": {"value": float("nan")},
                        "E": {"value": None}, "F": {}, "G": {"value": float("inf")}}}
    base, per = ceiling.effective(stored, st)
    assert base == 1.5 and per == {"A": 1.7, "B": 1.8}      # < 1, nan, None, missing; inf is not finite -> dropped


@pytest.mark.parametrize("q85, n_years, expected", [
    (1.8125, 1, 1 + 0.8 * 0.8125),      # one year: shrunk toward 1 (the research example, 1.65)
    (1.8125, 2, 1.8125),                # two years: Q85
    (1.8125, 5, 1.8125),
    (1.8125, 0, 1 + 0.8 * 0.8125),      # no year recorded is read as one year (n <= 1)
    (1.4, 2, 1.5),                      # floor
    (1.3, 1, 1.5),                      # 1 + 0.8 x 0.3 = 1.24 -> floor
    (1.5, 2, 1.5), (1.625, 1, 1.5),     # raw == floor exactly (1 + 0.8 x 0.625 = 1.5)
    (3.4, 2, 2.0), (2.0, 2, 2.0),       # hard ceiling / raw == hard
    (2.25, 1, 2.0),                     # 1 + 0.8 x 1.25 = 2.0 exactly
    (4.0, 1, 2.0),
])
def test_one_year_vs_two_years_and_the_clamps(q85, n_years, expected):
    v, vi, en = ceiling.auto_ceiling(n_years=n_years, q85=q85)
    assert v == pytest.approx(expected, abs=1e-4) and 1.5 <= v <= 2.0
    assert ("1 năm" in vi) is (n_years <= 1) and ("1 year of" in en) is (n_years <= 1)


def test_q85_comes_from_the_factors_above_one_and_feeds_the_rule():
    f = [0.2, 0.9, 1.0, 1.1, 1.3, 1.6, 1.9, 2.1, 2.3, float("nan")]
    q = float(np.percentile([1.1, 1.3, 1.6, 1.9, 2.1, 2.3], 85))
    assert ceiling.quantile_gt1(f) == (pytest.approx(q), 6)
    assert ceiling.auto_ceiling(f, n_years=2, hard=5)[0] == pytest.approx(round(q, 4))
    assert ceiling.auto_ceiling(f, n_years=1, hard=5)[0] == pytest.approx(round(max(1 + 0.8 * (q - 1), 1.5), 4))
    assert ceiling.auto_ceiling(f, n_years=2, hard=2.0)[0] == 2.0                      # q = 2.2 > hard
    assert ceiling.auto_ceiling(f, n_years=2, hard=2.0)[0] <= 2.0
    # q85 given wins over the factors; a bad q85 falls back to the floor
    assert ceiling.auto_ceiling([9.0], n_years=2, q85=1.7)[0] == 1.7
    for bad in (float("nan"), float("inf")):
        assert ceiling.auto_ceiling(n_years=2, q85=bad)[0] == 1.5
    assert ceiling.auto_ceiling([0.5, 1.0], n_years=2)[0] == 1.5 and ceiling.auto_ceiling([], n_years=1)[0] == 1.5
    # a hard ceiling below the floor wins (never above hard)
    assert ceiling.auto_ceiling(n_years=2, q85=1.9, hard=1.2)[0] == 1.2 and ceiling.auto_ceiling(n_years=2, hard=1.2)[0] == 1.2


def test_for_run_of_a_real_learning_follows_the_rule(learned):
    lt = learned
    length = 5
    f = ceiling.cell_factors(lt, length)
    assert f.ndim == 1 and len(f) == (lt.window[1] - lt.window[0] + 1) * len(lt.sku_abc) > 0
    q, n = ceiling.quantile_gt1(f)
    out = ceiling.for_run([lt], {lt.holiday_type: length}, 2.0, "auto")["types"][lt.holiday_type]
    years = len(lt.years)
    raw = q if years >= 2 else 1 + 0.8 * (q - 1) if q is not None else None
    expect = 1.5 if raw is None else round(min(max(raw, 1.5), 2.0), 4)
    assert out["value"] == expect and out["n_years"] == years and out["n_cells_gt1"] == n
    assert out["q85"] == (None if q is None else round(q, 4))
    # the same learning claimed to have 1 year only never gives a higher ceiling than with 2 years
    one = dataclasses.replace(lt, years=[2025])
    two = dataclasses.replace(lt, years=[2025, 2026])
    c1 = ceiling.for_run([one], {lt.holiday_type: length}, 5.0, "auto")["types"][lt.holiday_type]["value"]
    c2 = ceiling.for_run([two], {lt.holiday_type: length}, 5.0, "auto")["types"][lt.holiday_type]["value"]
    assert 1.5 <= c1 <= c2
    nowin = dataclasses.replace(lt, window=None)
    assert ceiling.cell_factors(nowin, length).size == 0
    assert ceiling.for_run([nowin], {}, 2.0, "fixed")["types"][lt.holiday_type]["value"] == 1.5      # no cell -> floor


def test_holiday_lookup_fixed_mode_equals_1417_and_auto_uses_the_stored_ceiling():
    """End to end through adjust.load: the same stored learning run, fixed vs auto, the factor of the day k=-2 is 1.87."""
    from test_v1417_holiday_official import D, LEARNED, LEN, S1, S2, SCOPE, TYPE, _learned_type
    # 1.4.18: set_status only does CHECKING->DONE/HELD and HELD->DONE, so the stored ceiling is written WITH the run
    # (write_learned extra_summary), exactly as job.run_learn does
    periods = ((S1, LEN), (S2, LEN))
    for s, n in periods:
        calendar.create(s.year, TYPE, s.isoformat(), (s + timedelta(days=n - 1)).isoformat(), "", True)
    day = S1 - timedelta(days=2)
    conn = db.connect()
    try:
        store.write_learned(conn, "HL-CEIL", SCOPE, [_learned_type(LEARNED)],
                            [(TYPE, np.datetime64(s, "D"), n) for s, n in periods], {},
                            extra_summary={"ceiling": {"types": {TYPE: {"value": 1.9}}}})
        assert store.set_status(conn, "HL-CEIL", "DONE", ceiling={"types": {TYPE: {"value": 9.9}}}) is False   # DONE->DONE
        assert store.run_summary(conn, "HL-CEIL")["ceiling"] == {"types": {TYPE: {"value": 1.9}}}       # nothing rewritten

        def used(**kw):
            _set(**kw)
            h = adjust.load(conn, SCOPE, D)
            h.prepare([("S1", "F0")])
            return h, h.lookup("F0", "S1", day)

        h, r = used(max_increase_mode="fixed", max_increase=1.5)
        assert r[0] == 1.5 and r[1] == pytest.approx(1.87) and "max_increase_by_type" not in h.pin   # = 1.4.17 pin
        h, r = used(max_increase_mode="auto", max_increase_hard=2.0)
        assert r[0] == pytest.approx(1.87) and h.pin["max_increase_by_type"] == {TYPE: 1.9}            # below 1.9: not capped
        h, r = used(max_increase_hard=1.6)
        assert r[0] == pytest.approx(1.6)                                                              # hard wins at once
        h, r = used(max_increase_hard=2.0, max_increase=1.2)
        assert r[0] == pytest.approx(1.87)                                                             # auto ignores max_increase
        h, r = used(max_increase_mode="fixed", max_increase=1.2)
        assert r[0] == 1.2
        # a reducing day (k=0, 0.5) is the same in both modes
        for mode in ("fixed", "auto"):
            _set(max_increase_mode=mode, max_increase=1.5)
            h = adjust.load(conn, SCOPE, D)
            h.prepare([("S1", "F0")])
            assert h.lookup("F0", "S1", S1)[0] == pytest.approx(0.5 ** 0.25)
        # a run stored without any ceiling (1.4.17) in auto mode: max_increase
        c = conn.execute("SELECT summary_json FROM holiday_learn_runs WHERE run_id='HL-CEIL'").fetchone()[0]
        s = json.loads(c)
        s.pop("ceiling")
        conn.execute("UPDATE holiday_learn_runs SET summary_json=? WHERE run_id='HL-CEIL'", (json.dumps(s),))
        conn.commit()
        _set(max_increase_mode="auto", max_increase=1.5)
        h = adjust.load(conn, SCOPE, D)
        h.prepare([("S1", "F0")])
        assert h.lookup("F0", "S1", day)[0] == 1.5 and "max_increase_by_type" not in h.pin
    finally:
        conn.close()
