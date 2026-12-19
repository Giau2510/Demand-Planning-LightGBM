"""Tet 2026 SEL2 backtest: score A (the SEL2 numbers) against B (A x the holiday factor learned from Tet 2025).

    python -X utf8 scripts/le/bt_score_ab.py --sel-dir <sbx>\\out --db <sbx>\\data\\db\\app.db
           --history reports\\le-tet\\work\\history.sqlite --calendar reports\\le-tet\\lich_le_seed.csv --out <folder>
           [--t-from 2026-01-29] [--t-to 2026-02-19] [--strength 0.25] [--max-increase 1.5]

Label of every result: "LightGBM that, kiem lai (muc mac dinh duoc chon sau khi da thay 2026)".

Cells: (forecast day D, SKU, FC, target day T = D + h - 1), h = 1..20, T in [--t-from, --t-to]; the same cells for A
and B. Days 1-7 and 8-20 are reported apart.
* A, h 1..7: `published` of sel_<D>.parquet (= _roundup(raw_value)); h 8..20: export._rows20 - the raw value of the
  row of the same weekday ((h - 1) mod 7) + 1 of the same D, rounded like forecast_used (derive_used of a LIGHTGBM row).
  The sandbox has no forecast_source_config: every SKU x FC in the scope counts as LIGHTGBM (written in the report).
* B: raw x factor, rounded (multiplied BEFORE rounding, like export._hol_row); factor = learn.apply_factors(learned,
  targets, calendar, today=D) of the learned type, USED as adjust.used_factor(f, strength, max_increase) (release
  default 0.25 / 1.5); outside a window B = A. Variants from ONE learned table: "nguyen" (1, no cap), "mac_dinh"
  (--strength / --max-increase), "giam50" (0.5, 1.5); kappa_sku 30 (the app's default) and inf (group only).
* No 2026 data in the factors: the history cache is read only up to 2025-02-15 (= Tet 2025 start + 19), the
  learning uses only the Tet 2025 observation (relaxed base: min_base_values 1, margin_pre 0, margin_post 1), and the
  script asserts max(day read) <= 2025-02-15 and last_data_day <= 2025-02-15 before scoring.
* Actual: demand_daily.qty of the sandbox (no row = 0, as SEL2 itself reads it); "open days only" = open hours > 0 in
  open_hours_daily of the sandbox (an unknown day is not open). Both views are reported.
* Metrics per view x band x variant: cells, sum forecast, sum actual, forecast / actual, WAPE, bias, Dung
  (accuracy_report.classify_cells, group of the day D: groups_<D>.parquet, missing = B), Dung S2 (Dung and not
  (actual 0 and forecast > 0)), SKU x FC strongly under (sum F < 0.8 sum T) / strongly over (sum F > 1.5 sum T) over
  the cells of the band.
Outputs in --out: summary.csv, by_target_day.csv, per_series_<view>.csv, factors_learned.json, REPORT.md. Reads the
sandbox DB read-only (sqlite mode=ro) and the history cache read-only; never the real app.db."""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.ml.accuracy_report import classify_cells  # noqa: E402
from app.ml.sel2.export import USED_THRESHOLD  # noqa: E402

LABEL = "LightGBM that, kiem lai (muc mac dinh duoc chon sau khi da thay 2026)"
H_ALL, HORIZON = 20, 7
LEARN_YEAR = 2025
CUTOFF_EXTRA = 19            # last day read = Tet 2025 start + 19 (= k_range max of a 6-day holiday)
KAPPAS = (30.0, math.inf)
BANDS = (("1-7", 1, 7), ("8-20", 8, 20))
UNDER, OVER = 0.8, 1.5


def kname(k: float) -> str:
    return "inf" if math.isinf(k) else f"{k:g}"


def roundup(x) -> np.ndarray:
    """export._roundup on an array: 6 decimals, below the threshold 0, else rounded up; NaN stays NaN."""
    x = np.round(np.asarray(x, dtype=np.float64), 6)
    return np.where(np.isnan(x), np.nan, np.where(x < USED_THRESHOLD, 0.0, np.ceil(x)))


def used_factor(f, strength: float, max_increase: float) -> np.ndarray:
    """adjust.used_factor on an array (f < 1 -> f ** strength, else min(f, max_increase)); not finite / < 0 -> 1."""
    f = np.asarray(f, dtype=np.float64)
    ok = np.isfinite(f) & (f >= 0)
    out = np.where(f < 1, np.power(np.where(ok, f, 1.0), strength), np.minimum(f, max_increase))
    return np.where(ok, out, 1.0)


def variants(strength: float, max_increase: float) -> dict:
    return {"nguyen": (1.0, math.inf), "mac_dinh": (strength, max_increase), "giam50": (0.5, 1.5)}


# ------------------------------------------------------------------ cells
def expand_cells(sel: pd.DataFrame, t_from: date, t_to: date) -> pd.DataFrame:
    """Rows of ONE forecast day (columns sku_code, fc_code, horizon 1..7, raw_value, published, forecast_date) ->
    cells h 1..20 (forecast_date, sku_code, fc_code, horizon, target_date, raw, A) with T in [t_from, t_to]."""
    if not len(sel):
        return pd.DataFrame(columns=["forecast_date", "sku_code", "fc_code", "horizon", "target_date", "raw", "A"])
    d = date.fromisoformat(str(sel["forecast_date"].iloc[0])[:10])
    b = sel[["sku_code", "fc_code", "horizon", "raw_value", "published"]].copy()
    b["horizon"] = b["horizon"].astype(int)
    raw = pd.to_numeric(b["raw_value"], errors="coerce").to_numpy(float)
    pub = pd.to_numeric(b["published"], errors="coerce").to_numpy(float)
    b["raw"] = raw
    b["A"] = np.where(np.isnan(pub), roundup(raw), pub)
    parts = [b[["sku_code", "fc_code", "horizon", "raw", "A"]]]
    for h in range(HORIZON + 1, H_ALL + 1):
        t = b[b["horizon"] == (h - 1) % HORIZON + 1]
        r = t["raw"].to_numpy(float)
        parts.append(pd.DataFrame({"sku_code": t["sku_code"].to_numpy(), "fc_code": t["fc_code"].to_numpy(),
                                   "horizon": h, "raw": r,
                                   "A": np.where(np.isfinite(r), roundup(r), t["A"].to_numpy(float))}))
    c = pd.concat(parts, ignore_index=True)
    c["target_date"] = [str(d + timedelta(days=int(h) - 1)) for h in c["horizon"]]
    c.insert(0, "forecast_date", str(d))
    keep = (c["target_date"] >= str(t_from)) & (c["target_date"] <= str(t_to))
    return c[keep].reset_index(drop=True)


def add_b(cells: pd.DataFrame, factor_fns: dict, var: dict, d: date) -> list[str]:
    """B columns B_<variant>_k<kappa> (in place); factor_fns: kappa name -> fn(cells, d) -> (learned f, in_window)."""
    cols = []
    raw = cells["raw"].to_numpy(float)
    for kn, fn in factor_fns.items():
        f, inw = fn(cells, d)
        cells[f"f_k{kn}"] = f
        use = np.asarray(inw, dtype=bool) & np.isfinite(raw)
        for vn, (s, mx) in var.items():
            col = f"B_{vn}_k{kn}"
            cells[col] = np.where(use, roundup(raw * used_factor(f, s, mx)), cells["A"].to_numpy(float))
            cols.append(col)
    return cols


def learned_factor_fn(learned, cal_rows):
    """fn(cells, d) -> (learned factor, in window) through learn.apply_factors (the app's code)."""
    from app.holiday import learn as hl

    def fn(cells: pd.DataFrame, d: date):
        t = cells[["target_date", "fc_code", "sku_code", "raw"]].rename(columns={"raw": "raw_value"})
        r = hl.apply_factors(learned, t, cal_rows, d)
        return r["he_so_le"].to_numpy(float), r["in_window"].to_numpy(bool)
    return fn


# ------------------------------------------------------------------ factors (no 2026 data)
def learn_2025(history: Path, calendar: Path, htype: str, kappa: float):
    """LearnedType of `htype` from its 2025 observation only, relaxed base; history read up to S + 19."""
    import dataclasses
    from app.holiday import history as hh
    from app.holiday import learn as hl
    from app.holiday import store as hs
    cal = hs.read_calendar_csv(calendar)
    rows = hs.calendar_tuples(cal)
    ht = hs.norm_type(htype)
    hit = [(s, n) for (t, s, n), r in zip(rows, cal) if t == ht and int(r["year"]) == LEARN_YEAR]
    if not hit:
        raise SystemExit(f"no {LEARN_YEAR} calendar row of {htype}")
    S, L = hit[0]
    cutoff = S + np.timedelta64(CUTOFF_EXTRA, "D")
    df = hh.read_frame(history, end=str(cutoff))
    if not len(df):
        raise SystemExit("the history cache has no row up to the cutoff")
    dmax = np.datetime64(pd.to_datetime(df["date"]).max().date(), "D")
    assert dmax <= cutoff, f"history read past the cutoff: {dmax} > {cutoff}"
    p = dataclasses.replace(hl.Params(), min_base_values=1, margin_pre=0, margin_post=1, kappa_sku=kappa)
    M = hl.build_matrix(df, pd.to_datetime(df["date"]).min(), cutoff)
    ex = hl.excluded_days(rows, p)
    lt = hl.learn_type([hl.observe_holiday(M, ht, S, L, ex, p, year=LEARN_YEAR)], p)
    assert lt.last_data_day <= cutoff, f"last_data_day {lt.last_data_day} > {cutoff}"
    info = {"holiday_type": ht, "S_2025": str(S), "L": int(L), "cutoff": str(cutoff), "max_day_read": str(dmax),
            "last_data_day": str(lt.last_data_day), "window": lt.window, "kappa_sku": kname(kappa),
            "n_rows_read": int(len(df)), "n_sku_participating": lt.diagnostics["n_sku_participating"],
            "n_sku_own": lt.diagnostics["n_sku_own"]}
    return lt, rows, info


# ------------------------------------------------------------------ actuals (sandbox DB, read only)
def read_actuals(db: Path, t_from: date, t_to: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    try:
        act = pd.read_sql_query("SELECT sku_id AS sku_code, fc_id AS fc_code, order_date AS target_date, qty FROM "
                                "demand_daily WHERE data_source='BIGQUERY' AND order_date BETWEEN ? AND ?", c,
                                params=(str(t_from), str(t_to)))
        r = c.execute("SELECT value_json FROM app_settings WHERE section='daily_forecast'").fetchone()
        cfg = json.loads(r[0]) if r else {}
        tbl = cfg.get("openhours_table", "lakehouse-prod-394907.gold_buymed_vn2.openhours_by_sku")
        seller = cfg.get("seller_code", "MEDX")
        opn = pd.read_sql_query("SELECT sku_code, fc_code, open_date AS target_date FROM open_hours_daily WHERE "
                                "source_table=? AND seller_code=? AND open_date BETWEEN ? AND ? AND "
                                "total_open_hours > 0", c, params=(tbl, seller, str(t_from), str(t_to)))
    finally:
        c.close()
    act = act.groupby(["sku_code", "fc_code", "target_date"], as_index=False)["qty"].sum()
    return act, opn


# ------------------------------------------------------------------ scoring
class Scorer:
    def __init__(self, actuals: pd.DataFrame, open_days: pd.DataFrame, value_cols_fn):
        self.act = actuals.set_index(["sku_code", "fc_code", "target_date"])["qty"]
        self.open = set(zip(open_days["sku_code"], open_days["fc_code"], open_days["target_date"]))
        self.value_cols_fn = value_cols_fn
        self.cell_parts, self.series_parts, self.day_parts = [], [], []

    def add(self, cells: pd.DataFrame, groups: pd.DataFrame | None, d: date) -> None:
        if not len(cells):
            return
        vcols = ["A"] + self.value_cols_fn(cells, d)
        idx = pd.MultiIndex.from_arrays([cells["sku_code"], cells["fc_code"], cells["target_date"]])
        cells["T"] = self.act.reindex(idx).fillna(0.0).to_numpy(float)
        cells["is_open"] = [k in self.open for k in zip(cells["sku_code"], cells["fc_code"], cells["target_date"])]
        if groups is not None and len(groups):
            g = groups.set_index(["sku_code", "fc_code"])["group_code"]
            cells["group"] = g.reindex(pd.MultiIndex.from_arrays([cells["sku_code"], cells["fc_code"]])).fillna("B").to_numpy()
        else:
            cells["group"] = "B"
        h = cells["horizon"].to_numpy()
        cells["band"] = np.where(h <= HORIZON, BANDS[0][0], BANDS[1][0])
        for view in ("all", "open"):
            sub = cells if view == "all" else cells[cells["is_open"]]
            if not len(sub):
                continue
            T = sub["T"].to_numpy(float)
            for v in vcols:
                F = sub[v].to_numpy(float)
                dung = classify_cells(F, T, sub["group"].to_numpy()) == "DUNG"
                s2 = dung & ~((T == 0) & (F > 0))
                fr = pd.DataFrame({"band": sub["band"].to_numpy(), "n": 1, "F": F, "T": T, "abs": np.abs(F - T),
                                   "dung": dung, "s2": s2})
                a = fr.groupby("band").sum().reset_index()
                self.cell_parts.append(a.assign(view=view, variant=v))
                if view == "all":
                    self.day_parts.append(pd.DataFrame({"target_date": sub["target_date"].to_numpy(), "band": fr["band"],
                                                        "F": F, "T": T}).groupby(["target_date", "band"]).sum()
                                          .reset_index().assign(variant=v))
            self.series_parts.append(sub.groupby(["sku_code", "fc_code", "band"])[["T"] + vcols].sum().reset_index()
                                     .assign(view=view))

    def tables(self) -> dict:
        cell = pd.concat(self.cell_parts, ignore_index=True).groupby(["view", "band", "variant"]).sum().reset_index()
        ser = pd.concat(self.series_parts, ignore_index=True)
        vcols = [c for c in ser.columns if c not in ("sku_code", "fc_code", "band", "view", "T")]
        ser = ser.groupby(["view", "sku_code", "fc_code", "band"])[["T"] + vcols].sum().reset_index()
        rows = []
        for r in cell.itertuples(index=False):
            s = ser[(ser["view"] == r.view) & (ser["band"] == r.band)]
            F, T = s[r.variant].to_numpy(float), s["T"].to_numpy(float)
            pos = T > 0
            rows.append({"view": r.view, "band": r.band, "variant": r.variant, "n_cells": int(r.n),
                         "tong_du_bao": float(r.F), "tong_thuc_te": float(r.T),
                         "du_bao_chia_thuc_te": float(r.F / r.T) if r.T else float("nan"),
                         "WAPE": float(r.abs / r.T) if r.T else float("nan"),
                         "bias": float((r.F - r.T) / r.T) if r.T else float("nan"),
                         "dung": float(r.dung / r.n), "dung_s2": float(r.s2 / r.n),
                         "n_sku_kho": int(len(s)), "n_sku_kho_co_thuc_te": int(pos.sum()),
                         "thieu_nang": int((pos & (F < UNDER * T)).sum()),
                         "du_nang": int((pos & (F > OVER * T)).sum()),
                         "du_khi_thuc_te_0": int((~pos & (F > 0)).sum())})
        summ = pd.DataFrame(rows)
        summ["thieu_nang_ty_le"] = summ["thieu_nang"] / summ["n_sku_kho_co_thuc_te"].replace(0, np.nan)
        summ["du_nang_ty_le"] = summ["du_nang"] / summ["n_sku_kho_co_thuc_te"].replace(0, np.nan)
        day = (pd.concat(self.day_parts, ignore_index=True).groupby(["variant", "target_date", "band"]).sum()
               .reset_index()) if self.day_parts else pd.DataFrame()
        return {"summary": summ, "by_target_day": day, "series": ser}


def sel_days(sel_dir: Path | None, selected: Path | None):
    """(forecast day, its rows, its groups frame or None), oldest first."""
    if selected is not None:
        df = pd.read_parquet(selected)
        for d, g in df.groupby("forecast_date", sort=True):
            yield date.fromisoformat(str(d)[:10]), g, None
        return
    for p in sorted(Path(sel_dir).glob("sel_*.parquet")):
        d = date.fromisoformat(p.stem[4:])
        gp = p.with_name(f"groups_{d}.parquet")
        yield d, pd.read_parquet(p), (pd.read_parquet(gp) if gp.exists() else None)


def score(days, actuals, open_days, factor_fns: dict, var: dict, t_from: date, t_to: date) -> dict:
    sc = Scorer(actuals, open_days, lambda cells, d: add_b(cells, factor_fns, var, d))
    n_days = 0
    for d, rows, groups in days:
        sc.add(expand_cells(rows.assign(forecast_date=str(d)), t_from, t_to), groups, d)
        n_days += 1
    out = sc.tables()
    out["n_forecast_days"] = n_days
    return out


def fmt(x, pct=False) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "-"
    return f"{100 * x:.1f} %" if pct else (f"{x:,.0f}" if abs(x) >= 100 else f"{x:.3f}")


def write_report(out: Path, res: dict, infos: list, args) -> None:
    s = res["summary"]
    L = [f"# Backtest Tet Am 2026: A (SEL2) vs B (he so Tet Am 2025)", "", f"**Nhan ket qua: {LABEL}.**", "",
         f"- Ngay du bao: {res['n_forecast_days']}; ngay dich {args.t_from} .. {args.t_to}; ngay 1-7 va 8-20 tach rieng.",
         f"- Muc mac dinh: giam mu {args.strength}, tran tang {args.max_increase}; kappa_sku 30 (mac dinh cua app) va inf.",
         "- A = so SEL2 (ngay 1-7) / uoc tinh tuan (ngay 8-20, khong phai LightGBM); moi SKU x kho trong pham vi coi la "
         "LIGHTGBM (sandbox khong co cau hinh nguon du bao); sandbox chay spike_cleaning TAT (production BAT N=5).",
         "- Ro ri con lai: muc mac dinh (25 % + tran 1,5) va nen noi long duoc chon sau khi da thay Tet 2026; du lieu "
         "BigQuery la ban da sua ve sau.", "", "## He so hoc (khong dung du lieu 2026)", ""]
    for i in infos:
        L.append(f"- kappa {i['kappa_sku']}: khung {i['window']}, ngay cuoi doc {i['max_day_read']} (<= {i['cutoff']}), "
                 f"last_data_day {i['last_data_day']}, SKU x kho tham gia {i['n_sku_participating']}.")
    for view, title in (("all", "Moi ngay"), ("open", "Chi ngay mo ban (gio mo > 0)")):
        L += ["", f"## {title}", "",
              "| Ngay | Bien the | O | Tong du bao | Tong thuc te | DB/TT | WAPE | Dung | Dung S2 | Thieu nang | Du nang |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in s[s["view"] == view].sort_values(["band", "variant"]).itertuples(index=False):
            L.append(f"| {r.band} | {r.variant} | {r.n_cells:,} | {fmt(r.tong_du_bao)} | {fmt(r.tong_thuc_te)} | "
                     f"{fmt(r.du_bao_chia_thuc_te)} | {fmt(r.WAPE)} | {fmt(r.dung, True)} | {fmt(r.dung_s2, True)} | "
                     f"{r.thieu_nang} ({fmt(r.thieu_nang_ty_le, True)}) | {r.du_nang} ({fmt(r.du_nang_ty_le, True)}) |")
    L += ["", "Thieu nang: tong du bao < 0,8 x tong thuc te cua SKU x kho trong nhom ngay; du nang: > 1,5 x (ty le tren "
          "SKU x kho co thuc te > 0). Tep: summary.csv, by_target_day.csv, per_series_<view>.csv, factors_learned.json.", ""]
    (out / "REPORT.md").write_text("\n".join(L), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sel-dir", help="folder of sel_<day>.parquet (+ groups_<day>.parquet) of bt_replay_run.py")
    src.add_argument("--selected", help="one selected.parquet (sel2-replay); no groups -> group B")
    ap.add_argument("--db", required=True, help="sandbox app.db (read only): actuals + open hours")
    ap.add_argument("--history", required=True, help="history.sqlite (read only, up to 2025-02-15)")
    ap.add_argument("--calendar", required=True)
    ap.add_argument("--holiday-type", default="T\u1ebft \u00c2m l\u1ecbch")
    ap.add_argument("--out", required=True)
    ap.add_argument("--t-from", default="2026-01-29")
    ap.add_argument("--t-to", default="2026-02-19")
    ap.add_argument("--strength", type=float, default=0.25)
    ap.add_argument("--max-increase", type=float, default=1.5)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t_from, t_to = date.fromisoformat(a.t_from), date.fromisoformat(a.t_to)
    fns, infos = {}, []
    for k in KAPPAS:
        lt, rows, info = learn_2025(Path(a.history), Path(a.calendar), a.holiday_type, k)
        fns[kname(k)] = learned_factor_fn(lt, rows)
        infos.append(info)
    (out / "factors_learned.json").write_text(json.dumps(infos, indent=1, default=str), encoding="utf-8", newline="\n")
    act, opn = read_actuals(Path(a.db), t_from, t_to)
    res = score(sel_days(Path(a.sel_dir) if a.sel_dir else None, Path(a.selected) if a.selected else None),
                act, opn, fns, variants(a.strength, a.max_increase), t_from, t_to)
    res["summary"].assign(nhan=LABEL).to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    res["by_target_day"].to_csv(out / "by_target_day.csv", index=False, encoding="utf-8-sig")
    for view in ("all", "open"):
        res["series"][res["series"]["view"] == view].to_csv(out / f"per_series_{view}.csv", index=False,
                                                            encoding="utf-8-sig")
    write_report(out, res, infos, a)
    print(f"days {res['n_forecast_days']}, summary rows {len(res['summary'])}, out {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
