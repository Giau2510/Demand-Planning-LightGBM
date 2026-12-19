"""Holiday effect: scripts/le/validate.py on a synthetic history cache (validate + final modes)."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.holiday import history as hh
from app.holiday import learn as hl

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "le" / "validate.py"
TA, TD = "Tết Âm lịch", "Tết Dương lịch"
CAL = [(2025, TD, "2025-01-01", "2025-01-01"), (2025, TA, "2025-01-27", "2025-02-01"),
       (2026, TD, "2026-01-01", "2026-01-01"), (2026, TA, "2026-02-14", "2026-02-19"),
       (2027, TD, "2027-01-01", "2027-01-01"), (2027, TA, "2027-02-04", "2027-02-09")]
EFF_TA = {**{k: 1.4 for k in range(-4, 0)}, **{k: 0.4 for k in range(6)}, **{k: 1.2 for k in range(6, 9)}}
EFF_TD = {-3: 1.3, -2: 1.3, -1: 1.3, 0: 0.3, 1: 1.15, 2: 1.15}
WEEK = np.array([1.0, 1.1, 1.0, 0.9, 1.2, 0.8, 0.5])


def _mod():
    spec = importlib.util.spec_from_file_location("le_validate", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m                                  # the script's dataclass resolves its own module
    spec.loader.exec_module(m)
    return m


def _write(tmp_path: Path, end="2026-04-30", eff26_ta=None, n=120, seed=7):
    d0 = np.datetime64("2024-11-01")
    dates = np.arange(d0, np.datetime64(end) + hl._td(1), dtype="datetime64[D]")
    rng = np.random.default_rng(seed)
    lam = rng.uniform(5, 60, n)[:, None] * WEEK[hl._weekday(dates)][None, :]
    for year, t, s, _e in CAL:
        if year == 2027:
            continue
        eff = EFF_TD if t == TD else (eff26_ta if (year == 2026 and eff26_ta is not None) else EFF_TA)
        for k, f in eff.items():
            j = int((np.datetime64(s) - d0).astype(int)) + k
            if 0 <= j < len(dates):
                lam[:, j] *= f
    q = rng.poisson(lam)
    ii, jj = np.nonzero(q > 0)
    rows = [(str(dates[j]), f"F{i % 3}", f"S{i:04d}", float(q[i, j]), int(q[i, j])) for i, j in zip(ii, jj)]
    h = tmp_path / "hist" / "history.sqlite"
    c = hh.open_history(h)
    c.execute("BEGIN")
    c.executemany("INSERT INTO daily(order_date, fc_code, sku_code, qty, n_orders) VALUES (?,?,?,?,?)", rows)
    c.execute("COMMIT")
    c.close()
    cal = tmp_path / "lich.csv"
    pd.DataFrame([{"year": y, "holiday_type": t, "date_from": s, "date_to": e, "note": "test"} for y, t, s, e in CAL]) \
        .to_csv(cal, index=False, encoding="utf-8-sig")
    return h, cal


def _run(mod, h, cal, out, mode):
    return mod.main(["--history", str(h), "--calendar", str(cal), "--out", str(out), "--mode", mode, "--fake-n", "24"])


def test_validate_and_final_all_mode(tmp_path):
    mod = _mod()
    h, cal = _write(tmp_path)
    out = tmp_path / "out"
    assert _run(mod, h, cal, out, "all") == 0
    for name in ("REPORT.md", "REPORT_FINAL.md", "summary_validate.csv", "group_factors.csv", "sku_multipliers.csv",
                 "factor_by_day_2027.csv", "diagnostics_final.json", "eval_by_k_tet_am_lich_median.csv",
                 "eval_by_k_tet_duong_lich_anchor14.csv", "eval_by_k_tet_am_lich_mean.csv", "repeat_tet_am_lich.csv",
                 "fake_tet_am_lich.csv", "fake_tet_duong_lich.csv"):
        assert (out / name).exists(), name
    assert (out / "summary_validate.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    rep = (out / "REPORT.md").read_text(encoding="utf-8")
    assert "## Kết luận" in rep and rep.index("## Kết luận") < rep.index("## 1. Dữ liệu")
    for t in (TA, TD):
        n = len(pd.read_csv(out / f"fake_{mod.slug(t)}.csv", encoding="utf-8-sig"))
        assert n >= 20 or f"CẢNH BÁO {t}" in rep
    summ = pd.read_csv(out / "summary_validate.csv", encoding="utf-8-sig", dtype={"kappa": str})
    assert len(summ) == 2 * 3 * 5
    main = summ[(summ["loai"] == TA) & (summ["bien_the"] == "median") & (summ["kappa"] == "30")].iloc[0]
    assert main["khung_hoc"] == "k=-4..8" and main["n_ngay_trong_khung"] == 13
    assert main["WAPE_B"] < main["WAPE_A"] and main["dung_B"] >= main["dung_A"]
    assert main["n_sku_rieng"] > 0 and main["n_sku_nhom"] > 0
    grp = summ[(summ["loai"] == TA) & (summ["bien_the"] == "median") & (summ["kappa"] == "inf")].iloc[0]
    assert grp["n_sku_rieng"] == 0 and grp["n_sku_nhom"] == main["n_sku_rieng"] + main["n_sku_nhom"]
    fbd = pd.read_csv(out / "factor_by_day_2027.csv", encoding="utf-8-sig")
    ta = fbd[fbd["loai_le"] == TA].set_index("k")
    assert list(ta.index) == list(range(-4, 9)) and ta.loc[-4, "ngay"] == "2027-01-31"
    assert (ta.loc[-4:-1, "he_so_ALL"] > 1.25).all() and (ta.loc[0:5, "he_so_ALL"] < 0.5).all()
    assert (ta.loc[-4:-1, ["he_so_A", "he_so_B", "he_so_C", "he_so_kho_F0"]] > 1.1).all().all()
    assert set(ta["pha"]) == {"TRUOC", "TRONG", "SAU"} and ta.loc[0, "thu"] == "Thứ Năm"
    td = fbd[fbd["loai_le"] == TD].set_index("k")
    assert (td.loc[-3:-1, "he_so_ALL"] > 1.15).all() and td.loc[0, "he_so_ALL"] < 0.4
    assert "## Kết luận" in (out / "REPORT_FINAL.md").read_text(encoding="utf-8")
    diag = json.loads((out / "diagnostics_final.json").read_text(encoding="utf-8"))
    assert diag[TA]["khong_lap_lai_trong_khung"] == []
    # Tet Duong inside the Tet Am base period: excluded from the base, so the clean base check stays small
    assert all(v < 0.10 for v in diag[TA]["base_check_tru_le_khac"].values())
    assert diag[TA]["n_sku_own"] + diag[TA]["n_sku_group"] == diag[TA]["n_sku_participating"] == 120


def test_fake_holidays_and_recommendation_with_longer_history(tmp_path):
    mod = _mod()
    h, cal = _write(tmp_path, end="2026-12-31", seed=8)
    out = tmp_path / "out"
    assert _run(mod, h, cal, out, "validate") == 0
    rep = (out / "REPORT.md").read_text(encoding="utf-8")
    for t in (TA, TD):
        fk = pd.read_csv(out / f"fake_{mod.slug(t)}.csv", encoding="utf-8-sig")
        assert 20 <= len(fk) <= 24, (t, len(fk))
        s1 = pd.to_datetime(fk["s1"])
        assert (s1 >= "2025-03-03").all() and (s1.diff().dt.days.dropna() >= 7).all()
        assert ((pd.to_datetime(fk["s2"]) - s1).dt.days == 364).all()
        assert fk["delta_WAPE"].abs().max() < 0.2               # no effect in the fake windows
    assert f"**{TA}**: ÁP DỤNG" in rep
    assert not (out / "REPORT_FINAL.md").exists()
    # deterministic: same seed -> same fake pairs
    out2 = tmp_path / "out2"
    assert _run(mod, h, cal, out2, "validate") == 0
    assert (out / "fake_tet_am_lich.csv").read_bytes() == (out2 / "fake_tet_am_lich.csv").read_bytes()


def test_not_repeated_year_shows_factor_one(tmp_path):
    mod = _mod()
    eff26 = dict(EFF_TA)
    eff26.update({6: 0.8, 7: 0.8, 8: 0.8})                      # post days reversed in 2026
    eff26[-1] = 3.2                                             # same sign, very different size
    h, cal = _write(tmp_path, eff26_ta=eff26, seed=9)
    out = tmp_path / "out"
    assert _run(mod, h, cal, out, "final") == 0
    gf = pd.read_csv(out / "group_factors.csv", encoding="utf-8-sig")
    allf = gf[(gf["holiday_type"] == TA) & (gf["level"] == "ALL")].set_index("rel_day")
    for k in (6, 7, 8, -1):
        assert allf.loc[k, "confidence"] == hl.NOT_REPEATED and allf.loc[k, "applied_factor"] == 1.0
    fbd = pd.read_csv(out / "factor_by_day_2027.csv", encoding="utf-8-sig")
    ta = fbd[fbd["loai_le"] == TA].set_index("k")
    assert ta.loc[-1, "do_tin_cay"] == hl.NOT_REPEATED and ta.loc[-1, "he_so_ALL"] == 1.0
    assert ta.loc[-1, "he_so_ALL_do_duoc"] > 1.5
    assert 6 not in ta.index and (ta.loc[-4:-2, "he_so_ALL"] > 1.25).all()
    diag = json.loads((out / "diagnostics_final.json").read_text(encoding="utf-8"))
    assert -1 in diag[TA]["khong_lap_lai_trong_khung"] and {6, 7, 8} <= set(diag[TA]["khong_lap_lai_dai_do"])
    assert "KHONG_LAP_LAI" in (out / "REPORT_FINAL.md").read_text(encoding="utf-8")
    assert not (out / "REPORT.md").exists()


def test_empty_history_stops(tmp_path):
    mod = _mod()
    h = tmp_path / "hist" / "history.sqlite"
    hh.open_history(h).close()
    _h, cal = _write(tmp_path / "x", n=3)
    out = tmp_path / "out"
    assert _run(mod, h, cal, out, "all") == 3
    assert "VIỆC TREO" in (out / "REPORT.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("s,expect", [(TA, "tet_am_lich"), (TD, "tet_duong_lich"), ("Đ x/y", "d_x_y")])
def test_slug_ascii(s, expect):
    assert _mod().slug(s) == expect
