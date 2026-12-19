"""Holiday effect: the parallel workbook "ban co he so le" (app.holiday.parallel_export, scripts/le/parallel_export.py).
A synthetic official file written with xlsx_stream in the 20-day layout columns; temporary folders only."""
import dataclasses
import importlib.util
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from openpyxl import load_workbook

from app.holiday import learn as hl
from app.holiday import parallel_export as pe
from app.holiday import store
from app.ml.sel2 import export as ex
from app.ml.sel2.xlsx_stream import Sheet, write_xlsx

S1, S2, L = np.datetime64("2025-01-28"), np.datetime64("2026-02-14"), 5
D0, D1 = np.datetime64("2024-12-01"), np.datetime64("2026-03-31")
CAL = [("Tết Âm lịch", S1, L), ("Tết Âm lịch", S2, L)]
CALENDAR = [
    {"year": 2025, "holiday_type": "Tết Âm lịch", "date_from": "2025-01-28", "date_to": "2025-02-01"},
    {"year": 2026, "holiday_type": "Tết Âm lịch", "date_from": "2026-02-14", "date_to": "2026-02-18"},
    {"year": 2027, "holiday_type": "Tết Âm lịch", "date_from": "2027-02-04", "date_to": "2027-02-08"},
]
EFFECT = {-2: 1.5, -1: 1.5, **{k: 0.1 for k in range(L)}, L: 1.3, L + 1: 1.3}
WEEK = np.array([1.0, 1.1, 1.0, 0.9, 1.2, 0.8, 0.5])
TODAY = date(2027, 1, 31)                     # target days 31/01, 01/02 (outside the window k=-2..6), 02/02 (k=-2)
DAYS = [TODAY + timedelta(days=i) for i in range(3)]
N_SKU = 60                                     # per warehouse


@pytest.fixture(scope="module")
def learned():
    rng = np.random.default_rng(0)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    n = 200
    lam = rng.uniform(5, 80, n)[:, None] * WEEK[hl._weekday(dates)][None, :]
    for _t, s, _l in CAL:
        for k, f in EFFECT.items():
            lam[:, int((s - D0).astype(int)) + k] *= f
    M = hl.SeriesMatrix(dates, [(f"F{i % 2}", f"S{i:04d}") for i in range(n)], rng.poisson(lam).astype(np.float32))
    p = hl.Params()
    exd = hl.excluded_days(CAL, p)
    lt = hl.learn_type([hl.observe_holiday(M, t, s, ln, exd, p) for t, s, ln in CAL], p)
    assert lt.window == (-2, L + 1)
    return lt


def _row(sku, fc, td, h, kind, raw):
    """One official row (COLUMNS20) of a kind: M = model, P = previous run, O = outside scope, A = AVG_DEMAND,
    S = STALE."""
    src, reason, avg, lg = "LIGHTGBM", None, 3.4, raw
    if kind == "O":
        reason, raw, lg = ex.REASON_OUT_ZERO, None, None
        used = 0
    elif kind == "A":
        src, used = "AVG_DEMAND", ex._roundup(avg)
    elif kind == "S":
        reason, raw, lg = ex.REASON_STALE, None, None
        used = ex._roundup(avg)
    else:
        reason = ex.REASON_PREVIOUS if kind == "P" else None
        used = ex._roundup(raw)
    seller, product = ex.split_sku(sku)
    return [sku, f"Ten {sku}", seller, product, fc, "G1", TODAY, td, h, ex.round_lgbm(lg), avg, src, used, reason,
            "V33" if raw is not None else None, raw, "MV-1", TODAY - timedelta(days=1), 0,
            ("LAN_CHAY_TRUOC:2027-01-30" if kind == "P" else None), "SEL2"]


def _official_rows(fc):
    rng = np.random.default_rng(1 if fc == "F0" else 2)
    rows = []
    for j in range(N_SKU):
        sku = f"S{2 * j + (0 if fc == 'F0' else 1):04d}" if j < N_SKU - 1 else "MEDX.NEW-1"   # last: not learned
        kind = "OASPMMM"[j % 7]
        for h, td in enumerate(DAYS, start=1):
            raw = float(rng.choice([0.15, 0.2, 0.19999995, 1.0, 2.0000004, 7.3, 15.2, 40.0])) if j % 3 else \
                float(np.round(rng.uniform(0, 30), 4))
            rows.append(_row(sku, fc, td, h, kind, raw))
    return rows


def _official(tmp_path: Path, fcs=("F0", "F1"), drop_col=None) -> Path:
    path = tmp_path / "official" / f"du_bao_{TODAY:%Y%m%d}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(ex.COLUMNS20)
    sheets = []
    for fc in fcs:
        rows = _official_rows(fc)
        if drop_col:
            i = cols.index(drop_col)
            rows = [r[:i] + r[i + 1:] for r in rows]
        sheets.append(Sheet(ex.sheet_name(fc), [c for c in cols if c != drop_col], rows, len(rows),
                            freeze_header=True, autofilter=True))
    gt_rows = [["S0000", "F0", 1, 2.5, "x"], ["S0001", "F1", None, 3.0, "y"]]
    summ = [["forecast_date", TODAY]] + [[f"rows:{ex.sheet_name(fc)}", N_SKU * len(DAYS)] for fc in fcs]
    sheets += [Sheet("GIAI_THICH", ["Ghi chu mot dong", None, None, None, None], gt_rows),
               Sheet(ex.SHEET_SUMMARY, ex.SUMMARY_COLUMNS, summ, freeze_header=True, autofilter=True),
               Sheet(ex.SHEET_CONFIG, ex.CONFIG_COLUMNS, [["S0000", "F0", "Ten", None, "S0000", None, "u", "t"]])]
    write_xlsx(path, sheets)
    return path


def _read(path: Path) -> dict:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return {nm: [list(r) for r in wb[nm].iter_rows(values_only=True)] for nm in wb.sheetnames}
    finally:
        wb.close()


def _build(tmp_path, learned_list, name="out", **kw):
    off = kw.pop("official", None) or _official(tmp_path)
    out = tmp_path / name / pe.file_name(TODAY)
    stats = pe.build_parallel_workbook(off, learned_list, kw.pop("calendar", CALENDAR), out, TODAY, **kw)
    return off, out, stats


def test_constants_equal_the_official_export():
    assert pe.OFFICIAL_COLUMNS20 == ex.COLUMNS20
    assert (pe.LIGHTGBM, pe.REASON_PREVIOUS, pe.REASON_OUT_ZERO, pe.USED_THRESHOLD, pe.SHEET_PREFIX,
            pe.SHEET_SUMMARY) == (ex.LIGHTGBM, ex.REASON_PREVIOUS, ex.REASON_OUT_ZERO, ex.USED_THRESHOLD,
                                  ex.SHEET_PREFIX, ex.SHEET_SUMMARY)
    vals = [0, 0.1, 0.19999949, 0.1999995, 0.19999995, 0.2, 0.2000001, 0.9999999, 1.0, 1.0000004, 1.0000005,
            2.0000004999, 2.5, 7.0, -3.0, 1e6 + 0.0000004]
    vals += list(np.random.default_rng(5).uniform(0, 50, 2000)) + [x * 1.37 for x in range(200)]
    assert [pe._roundup(v) for v in vals] == [ex._roundup(v) for v in vals]
    assert pe.file_name(TODAY) == "du_bao_le_20270131_co_he_so_le.xlsx"


def test_parallel_workbook(tmp_path, learned):
    off, out, st = _build(tmp_path, [learned])
    src, got = _read(off), _read(out)
    assert list(got) == ["DU_BAO_F0", "DU_BAO_F1", pe.SHEET_DAY, pe.SHEET_EXPLAIN, pe.SHEET_CHECK, "GIAI_THICH",
                         "TOM_TAT", "CONFIG"]
    for nm in ("GIAI_THICH", "TOM_TAT", "CONFIG"):
        assert got[nm] == src[nm]                                      # copied unchanged
    w = len(ex.COLUMNS20)
    col = {c: i for i, c in enumerate(list(ex.COLUMNS20) + list(pe.EXTRA_COLUMNS))}
    cal = store.calendar_tuples(CALENDAR)
    n_in = n_changed = 0
    day = {}
    for fc in ("F0", "F1"):
        nm = f"DU_BAO_{fc}"
        assert got[nm][0] == list(ex.COLUMNS20) + list(pe.EXTRA_COLUMNS)
        assert len(got[nm]) == len(src[nm]) == N_SKU * len(DAYS) + 1
        for a, b in zip(src[nm][1:], got[nm][1:]):
            assert b[:w] == a                                          # every official value unchanged
            r = dict(zip(col, b))
            used, le, he = r["forecast_used"], r["forecast_used_le"], r["he_so_le"]
            assert r["chenh_le"] == le - used
            td = r["target_date"].date()
            eligible = r["forecast_source"] == "LIGHTGBM" and r["fallback_reason"] in (None, ex.REASON_PREVIOUS) \
                and r["raw_value"] is not None
            ref = hl.apply_factors(learned, pd.DataFrame({"target_date": [td], "fc_code": [fc],
                                                          "sku_code": [r["sku_code"]], "raw_value": [r["raw_value"]]}),
                                   cal, TODAY)
            in_w = bool(ref["in_window"].iloc[0])
            assert r["trong_khung"] == int(in_w) and (td == DAYS[2]) == in_w
            if not in_w:
                assert (le, he, r["k"], r["loai_le"]) == (used, 1, None, None)
                assert r["ly_do_le"] == (pe.NGOAI_KHUNG if eligible else pe.KHONG_AP)
            elif eligible:
                assert he == pytest.approx(float(ref["he_so_le"].iloc[0]), rel=1e-12)
                assert le == ex._roundup(r["raw_value"] * he) and r["ly_do_le"] == pe.AP
                assert r["k"] == -2 and r["loai_le"] == "Tết Âm lịch"
            else:
                assert (le, he, r["ly_do_le"]) == (used, 1, pe.KHONG_AP)
            if r["fallback_reason"] == ex.REASON_OUT_ZERO:
                assert le == 0 == used
            n_in += in_w
            n_changed += le != used
            d = day.setdefault((td, fc), [0, 0, 0, 0])
            d[0] += 1
            d[1] += used
            d[2] += le
            d[3] += le != used
    assert n_changed > 10 and st["n_changed"] == n_changed and st["n_in_window"] == n_in == 2 * N_SKU
    assert st["n_rows"] == 2 * N_SKU * len(DAYS) and st["all_ok"] and st["official_columns_match"]
    assert st["sheets"] == {"DU_BAO_F0": N_SKU * 3, "DU_BAO_F1": N_SKU * 3} == st["official_rows"]
    assert st["bytes"] == out.stat().st_size and st["n_overlap"] == 0
    # TONG_HOP_NGAY = the sums of the rows
    assert got[pe.SHEET_DAY][0] == list(pe.DAY_COLUMNS)
    tab = {(r[0].date(), r[1]): r[2:] for r in got[pe.SHEET_DAY][1:]}
    assert set(tab) == set(day)
    for key, (n, u, le, ch) in day.items():
        assert tab[key] == [n, u, le, le - u, ch, int(key[0] == DAYS[2])]
    per_day = {x["target_date"]: x for x in st["per_day"]}
    assert per_day[DAYS[0].isoformat()]["n_changed"] == 0 and per_day[DAYS[2].isoformat()]["trong_khung"] == 1
    assert st["sum_forecast_used_le"] - st["sum_forecast_used"] == sum(x["chenh_le"] for x in st["per_day"])
    # KIEM_CHUNG
    chk = {r[0]: r[1] for r in got[pe.SHEET_CHECK][1:]}
    assert chk["tat_ca"] == pe.DAT and pe.KHONG_DAT not in chk.values()
    assert {"tong_dong_khop_ban_chinh_thuc", "dong_doi_chi_trong_khung", "ngoai_khung_forecast_used_le_bang_forecast_used",
            "ma_ngoai_pham_vi_van_0", "dong_khong_ap_giu_nguyen", "lam_tron_trung_ban_chinh_thuc"} <= set(chk)
    # GIAI_THICH_HE_SO: factors of every level, SKU counts, the note
    ex_rows = got[pe.SHEET_EXPLAIN]
    assert ex_rows[0] == list(pe.EXPLAIN_COLUMNS)
    table = [r for r in ex_rows[1:] if r[1] in hl.LEVELS]
    assert len(table) == len(learned.group_factors)
    all0 = next(r for r in table if r[1] == "ALL" and r[4] == 0)
    gf = learned.group_factors
    ref0 = gf[(gf["level"] == "ALL") & (gf["rel_day"] == 0)].iloc[0]
    assert all0[5] == "2027-02-04" and all0[6] == 1 and all0[8] == pytest.approx(ref0["applied_factor"])
    d = learned.diagnostics
    assert (all0[11], all0[12]) == (d["n_sku_own"], d["n_sku_group"])
    notes = " ".join(str(r[0]) for r in ex_rows if r[0] and r[1] is None)
    assert "CHƯA làm sạch đơn đột biến" in notes and "tồn kho" in notes and "trễ" in notes and "Nền" in notes


def test_same_result_with_small_blocks(tmp_path, learned):
    off = _official(tmp_path)
    _o, a, sa = _build(tmp_path, [learned], "a", official=off)
    _o, b, sb = _build(tmp_path, [learned], "b", official=off, block_rows=7)
    ra, rb = _read(a), _read(b)
    assert ra == rb
    for k in ("n_rows", "n_changed", "n_in_window", "per_day", "checks"):
        assert sa[k] == sb[k]


def test_no_window_changes_nothing(tmp_path, learned):
    no_win = dataclasses.replace(learned, window=None)
    for lts, cal in (([no_win], CALENDAR), ([learned], CALENDAR[:2]), ([], CALENDAR)):
        off, out, st = _build(tmp_path, lts, f"n{len(cal)}{len(lts)}{id(lts) % 97}", calendar=cal)
        got = _read(out)
        i_used = ex.COLUMNS20.index("forecast_used")
        for nm in ("DU_BAO_F0", "DU_BAO_F1"):
            for r in got[nm][1:]:
                assert r[i_used + 0] == r[len(ex.COLUMNS20) + 1] and r[len(ex.COLUMNS20)] == 1
        assert st["n_changed"] == 0 and st["n_in_window"] == 0 and st["all_ok"]


def test_overlapping_types_take_the_nearer_holiday(tmp_path, learned):
    other = dataclasses.replace(learned, holiday_type="Khác")
    cal = CALENDAR + [{"year": 2027, "holiday_type": "Khác", "date_from": "2027-01-30", "date_to": "2027-01-30"}]
    _off, out, st = _build(tmp_path, [learned, other], calendar=cal)
    got = _read(out)
    i_td = ex.COLUMNS20.index("target_date")
    i_loai = len(ex.COLUMNS20) + pe.EXTRA_COLUMNS.index("loai_le")
    by_day = {}
    for r in got["DU_BAO_F0"][1:]:
        by_day.setdefault(r[i_td].date(), set()).add(r[i_loai])
    # 31/01, 01/02: only in the window of Khac (k=1, 2); 02/02: Tet k=-2 (distance 2) beats Khac k=3 (distance 3)
    assert by_day == {DAYS[0]: {"Khác"}, DAYS[1]: {"Khác"}, DAYS[2]: {"Tết Âm lịch"}}
    assert st["n_overlap"] == 2 * N_SKU and st["n_in_window"] == 2 * N_SKU * 3 and st["all_ok"]


def test_refusals_leave_no_file(tmp_path, learned):
    off, out, _st = _build(tmp_path, [learned])
    with pytest.raises(FileExistsError):
        pe.build_parallel_workbook(off, [learned], CALENDAR, out, TODAY)
    st = pe.build_parallel_workbook(off, [learned], CALENDAR, out, TODAY, overwrite=True)
    assert st["all_ok"]
    with pytest.raises(ValueError):
        pe.build_parallel_workbook(off, [learned], CALENDAR, off, TODAY, overwrite=True)
    bad = _official(tmp_path / "bad", drop_col="raw_value")
    target = tmp_path / "bad_out" / pe.file_name(TODAY)
    with pytest.raises(ValueError, match="raw_value"):
        pe.build_parallel_workbook(bad, [learned], CALENDAR, target, TODAY)
    assert not (tmp_path / "bad_out").exists() or not any((tmp_path / "bad_out").iterdir())
    with pytest.raises(ValueError):
        pe.build_parallel_workbook(off, [learned, learned], CALENDAR, tmp_path / "dup" / "x.xlsx", TODAY)


def _cli():
    path = Path(__file__).resolve().parents[2] / "scripts" / "le" / "parallel_export.py"
    spec = importlib.util.spec_from_file_location("le_parallel_export_cli", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cli_end_to_end_and_refused_out(tmp_path, learned):
    cli = _cli()
    off = _official(tmp_path)
    store.to_csv_dir([learned], tmp_path / "factors")
    cal = tmp_path / "cal.csv"
    pd.DataFrame(CALENDAR).assign(note="").to_csv(cal, index=False, encoding="utf-8-sig")
    out = tmp_path / "le-tet"
    assert cli.main(["--official", str(off), "--factors", str(tmp_path / "factors"), "--calendar", str(cal),
                     "--out", str(out)]) == 0
    xlsx = out / "du_bao_le_20270131_co_he_so_le.xlsx"
    assert xlsx.exists() and xlsx.with_suffix(".json").exists()
    for bad in (tmp_path / "data" / "runtime" / "x", tmp_path / "exports" / "du_bao" / "y", off.parent):
        assert cli.refused_out(bad, off)
        assert cli.main(["--official", str(off), "--factors", str(tmp_path / "factors"), "--calendar", str(cal),
                         "--out", str(bad)]) == 2
    assert cli.refused_out(tmp_path / "reports" / "le-tet", tmp_path / "data" / "runtime" / "exports" / "a.xlsx") \
        is None
    assert cli.day_of(off) == TODAY


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "negative"])
def test_bad_factor_keeps_the_official_number_and_never_stops_the_workbook(tmp_path, learned, bad, monkeypatch):
    # learn.apply_factors itself turns a NaN multiplier into 1 (no multiplier) and an inf group factor into 1; the
    # workbook guard is tested on the factor it receives: NaN / +-inf / negative where a factor is applied
    real = hl.apply_factors
    val = {"nan": float("nan"), "inf": float("inf"), "-inf": float("-inf"), "negative": -1.0}[bad]

    def broken(*a, **kw):
        res = real(*a, **kw)
        res.loc[res["in_window"].astype(bool), "he_so_le"] = val
        return res
    monkeypatch.setattr(pe.hl, "apply_factors", broken)
    off, out, st = _build(tmp_path, [learned])
    got = _read(out)
    col = {c: i for i, c in enumerate(list(ex.COLUMNS20) + list(pe.EXTRA_COLUMNS))}
    n_bad = 0
    for fc in ("F0", "F1"):
        for b in got[f"DU_BAO_{fc}"][1:]:
            r = dict(zip(col, b))
            assert r["forecast_used_le"] == r["forecast_used"]           # the official number, as written
            assert r["he_so_le"] is not None and math.isfinite(r["he_so_le"])
            n_bad += r["ly_do_le"] == pe.HE_SO_LOI
    assert n_bad > 0 and st["n_applied"] == 0 and st["n_changed"] == 0
    chk = {x["kiem_tra"]: x for x in st["checks"]}
    assert chk["he_so_hop_le"]["ket_qua"] == pe.KHONG_DAT and str(n_bad) in chk["he_so_hop_le"]["chi_tiet"]
    assert chk["dong_doi_chi_trong_khung"]["ket_qua"] == pe.DAT and st["all_ok"] is False


def test_cli_refuses_out_in_any_official_export_root(tmp_path, learned):
    cli = _cli()
    root = tmp_path / "data" / "exports"
    day = root / "du_bao" / "20270131"
    day.mkdir(parents=True)
    off = _official(day)                                               # <day>\\official\\du_bao_20270131.xlsx
    for bad in (root / "le-tet", root / "du_bao" / "le", root / "du_bao" / "20270130", day / "x"):
        assert cli.refused_out(bad, off), bad
    # an exports folder that holds du_bao is refused even for an official copy kept elsewhere
    copy_dir = tmp_path / "copy"
    copy_dir.mkdir()
    copy = copy_dir / off.name
    copy.write_bytes(off.read_bytes())
    assert cli.refused_out(root / "khac", copy)
    assert cli.refused_out(tmp_path / "reports" / "le-tet", off) is None
    assert cli.refused_out(tmp_path / "other" / "exports" / "x", copy) is None     # no du_bao there
