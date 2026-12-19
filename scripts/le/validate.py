"""Holiday effect: out-of-sample validation (learn 2025 -> test 2026) and the final learning (2025 + 2026 -> 2027).

Usage (run by the orchestrator on a history cache, never by the installed app):
    python -X utf8 scripts/le/validate.py --history <history.sqlite> --calendar <lich_le_seed.csv> --out <folder>
           [--mode validate|final|all] [--fake-n 24] [--seed 20261219]

Reads only the history cache (holiday.history.read_frame, read only) and the calendar CSV (columns year,
holiday_type, date_from, date_to, note); never opens app.db, never reads the settings. Uses the pure core
app.holiday.learn. Writes CSV (UTF-8 with BOM) + REPORT.md (validate) / REPORT_FINAL.md (final) into --out; progress
goes to stderr. Deterministic for a given --seed.

validate  for every holiday type with a 2025 and a 2026 calendar row: learn from 2025 (kappa_sku 0/10/30/100/inf and
          base variants median / anchor_shift=14 / mean), evaluate on 2026 (A = base, B = base x factor), SKU own vs
          group (kappa 30 vs inf), repeatability of f_ALL(k) 2025 vs 2026, "fake holidays" (null distribution of the
          gain) and the recommendation rule.
final     learn every type from 2025 + 2026, factors per day for the 2027 calendar rows (KHONG_LAP_LAI shown as 1)."""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import re
import sys
import time
import unicodedata
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.holiday import history as hh  # noqa: E402
from app.holiday import learn as hl  # noqa: E402
from app.holiday import store as hs  # noqa: E402

LEARN_YEAR, TEST_YEAR, TARGET_YEAR = 2025, 2026, 2027
KAPPAS = (0.0, 10.0, 30.0, 100.0, math.inf)
MAIN_KAPPA = 30.0                   # default kept; the other kappas are a sensitivity only (never chosen on 2026)
VARIANTS = {"median": hl.Params(), "anchor14": hl.Params(anchor_shift=14), "mean": hl.Params(base_stat="mean")}
FAKE_FROM = np.datetime64("2025-03-03")
FAKE_BEFORE, FAKE_AFTER, FAKE_REAL_MARGIN, FAKE_YEAR_SHIFT = 45, 20, 10, 364
MIN_FAKE = 20
BIAS_TOL = 0.02                     # bias_B may be worse than bias_A by at most 2 points (|bias|)
SUM_COLS = ["n_cells", "actual", "forecast_A", "forecast_B", "abs_err_A", "abs_err_B", "n_dung_A", "n_dung_B"]
WEEKDAYS_VI = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")
PHASE_VI = {"PRE": "TRUOC", "DURING": "TRONG", "POST": "SAU"}

_T0 = time.perf_counter()


def say(msg: str) -> None:
    print(f"[{time.perf_counter() - _T0:7.1f}s] {msg}", file=sys.stderr, flush=True)


# ------------------------------------------------------------------ helpers
def slug(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").lower() or "le"


def kname(K: float) -> str:
    return "inf" if np.isinf(K) else f"{K:g}"


def wcsv(df: pd.DataFrame, out: Path, name: str) -> None:
    df.to_csv(out / name, index=False, encoding="utf-8-sig")


def _f(x) -> float:
    return float(x) if x is not None and np.isfinite(x) else float("nan")


def pct(x, nd=1) -> str:
    return "-" if x is None or not np.isfinite(x) else f"{100 * x:.{nd}f}%"


def num(x, nd=3) -> str:
    return "-" if x is None or not np.isfinite(x) else f"{x:.{nd}f}"


def md_table(header: list, rows: list) -> str:
    lines = ["| " + " | ".join(map(str, header)) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)


def win_text(win) -> str:
    return "không có khung" if win is None else f"k={win[0]}..{win[1]}"


def read_calendar(path) -> list[dict]:
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    rows = []
    for r in df.itertuples(index=False):
        s, e = date.fromisoformat(str(r.date_from).strip()), date.fromisoformat(str(r.date_to).strip())
        if e < s:
            raise ValueError(f"date_to before date_from: {r.holiday_type} {s} {e}")
        rows.append({"year": int(r.year), "type": str(r.holiday_type).strip(), "S": np.datetime64(s, "D"),
                     "L": (e - s).days + 1})
    return rows


def hol(cal: list[dict], htype: str, year: int):
    for r in cal:
        if r["type"] == htype and r["year"] == year:
            return r["S"], r["L"]
    return None


def agg(ev: pd.DataFrame, mask) -> dict:
    mask = np.asarray(mask, dtype=bool)
    s = ev.loc[mask, SUM_COLS].sum()
    act, n = float(s["actual"]), float(s["n_cells"])

    def r(x, d):
        return float(x) / d if d > 0 else float("nan")

    return {"n_ngay": int(mask.sum()), "n_o": int(n), "thuc_te": act,
            "WAPE_A": r(s["abs_err_A"], act), "WAPE_B": r(s["abs_err_B"], act),
            "bias_A": r(s["forecast_A"] - act, act), "bias_B": r(s["forecast_B"] - act, act),
            "dung_A": r(s["n_dung_A"], n), "dung_B": r(s["n_dung_B"], n)}


def in_win(k, win) -> np.ndarray:
    k = np.asarray(k)
    return np.zeros(len(k), dtype=bool) if win is None else (k >= win[0]) & (k <= win[1])


def coverage_of(M, S, L, p: hl.Params) -> dict:
    """Share of the base-period days and of the observed k days that lie inside the matrix."""
    b0 = S - hl._td(p.base_from + p.anchor_shift)
    b1 = S - hl._td(p.base_to + p.anchor_shift)
    kmin, kmax = hl.k_range(L, p)
    out = {}
    for name, a, b in (("nen", b0, b1), ("dai_do", S + hl._td(kmin), S + hl._td(kmax))):
        days = np.arange(a, b + hl._td(1), dtype="datetime64[D]")
        out[name] = float(((days >= M.dates[0]) & (days <= M.dates[-1])).mean()) if len(days) else 0.0
    return out


@dataclasses.dataclass
class Ctx:
    M: hl.SeriesMatrix
    cal: list
    cal_rows: list
    ex: np.ndarray
    out: Path
    info: dict


def load(args) -> Ctx | None:
    say(f"đọc lịch {args.calendar}")
    cal = read_calendar(args.calendar)
    say(f"đọc lịch sử {args.history} (chỉ đọc)")
    df = hh.read_frame(args.history)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if not len(df):
        return Ctx(None, cal, [], np.array([], dtype="datetime64[D]"), out, {"n_rows": 0})
    d0, d1 = df["date"].min(), df["date"].max()
    say(f"{len(df)} dòng, {d0.date()} .. {d1.date()}; dựng ma trận")
    M = hl.build_matrix(df, d0, d1)
    info = {"n_rows": int(len(df)), "min_date": str(d0.date()), "max_date": str(d1.date()), "n_series": len(M.keys),
            "n_days": len(M.dates), "rows_missing_qty": int(M.rows_missing_qty),
            "qty_total": float(pd.to_numeric(df["qty"], errors="coerce").sum()),
            "days_with_rows": int(df["order_date"].nunique())}
    del df
    cal_rows = [(r["type"], r["S"], r["L"]) for r in cal]
    ex = hl.excluded_days(cal_rows, hl.Params())
    say(f"ma trận {M.q.shape[0]} chuỗi x {M.q.shape[1]} ngày")
    return Ctx(M, cal, cal_rows, ex, out, info)


def types_in(cal, years) -> list[str]:
    seen = []
    for r in cal:
        if r["type"] not in seen:
            seen.append(r["type"])
    return [t for t in seen if all(hol(cal, t, y) for y in years)]


# ------------------------------------------------------------------ validate
def n_sku_split(lt: hl.LearnedType, K: float) -> tuple[int, int]:
    """(own, group): with kappa inf the multiplier is 1 for every SKU, so every SKU uses the group level."""
    part = int(lt.diagnostics["n_sku_participating"])
    own = 0 if np.isinf(K) else int(lt.diagnostics["n_sku_own"])
    return own, part - own


def validate_type(ctx: Ctx, htype: str) -> dict:
    M, ex = ctx.M, ctx.ex
    S1, L1 = hol(ctx.cal, htype, LEARN_YEAR)
    S2, L2 = hol(ctx.cal, htype, TEST_YEAR)
    sl = slug(htype)
    res = {"type": htype, "slug": sl, "S1": str(S1), "L1": L1, "S2": str(S2), "L2": L2, "summary": [],
           "coverage": {str(LEARN_YEAR): coverage_of(M, S1, L1, hl.Params()),
                        str(TEST_YEAR): coverage_of(M, S2, L2, hl.Params())}}
    for vname, pv in VARIANTS.items():
        say(f"{htype} / {vname}: quan sát {LEARN_YEAR}, nền {TEST_YEAR}")
        obs1 = hl.observe_holiday(M, htype, S1, L1, ex, pv)
        base2, act2 = hl.baseline(M, S2, ex, pv)
        bq2 = hl.base_total(M, S2, ex, pv)
        per_k = []
        for K in KAPPAS:
            pk = dataclasses.replace(pv, kappa_sku=K)
            lt = hl.learn_type([obs1], pk)
            ev = hl.evaluate(M, S2, L2, base2, act2, hl.learned_factor_fn(lt), base_qty=bq2, p=pk)
            iw = in_win(ev["k"], lt.window)
            a_in, a_out = agg(ev, iw), agg(ev, ~iw)
            own, grp = n_sku_split(lt, K)
            res["summary"].append({
                "loai": htype, "bien_the": vname, "kappa": kname(K), "khung_hoc": win_text(lt.window),
                "n_ngay_trong_khung": a_in["n_ngay"], "WAPE_A": a_in["WAPE_A"], "WAPE_B": a_in["WAPE_B"],
                "dung_A": a_in["dung_A"], "dung_B": a_in["dung_B"], "bias_A": a_in["bias_A"], "bias_B": a_in["bias_B"],
                "n_sku_rieng": own, "n_sku_nhom": grp, "n_ngay_ngoai_khung": a_out["n_ngay"],
                "WAPE_A_ngoai": a_out["WAPE_A"], "WAPE_B_ngoai": a_out["WAPE_B"], "dung_A_ngoai": a_out["dung_A"],
                "dung_B_ngoai": a_out["dung_B"], "bias_A_ngoai": a_out["bias_A"], "bias_B_ngoai": a_out["bias_B"]})
            per_k.append(ev.assign(kappa=kname(K), trong_khung=iw))
            if vname == "median" and K in (MAIN_KAPPA, math.inf):
                res[f"main_{kname(K)}"] = {"lt": lt, "ev": ev, "in": a_in, "own": own, "grp": grp}
        cols = ["kappa", "k", "trong_khung"] + [c for c in per_k[0].columns if c not in ("kappa", "k", "trong_khung")]
        wcsv(pd.concat(per_k, ignore_index=True)[cols], ctx.out, f"eval_by_k_{sl}_{vname}.csv")
        if vname == "median":
            res["obs1"] = obs1
    res["window"] = res[f"main_{kname(MAIN_KAPPA)}"]["lt"].window
    repeatability(ctx, res)
    fake_holidays(ctx, res)
    recommend(res)
    return res


def _fall(lt: hl.LearnedType, year: int) -> dict:
    return lt.diagnostics["f_all_by_year"].get(str(year), {})


def base_check_clean(f_by_year: dict, starts: dict, ex, p: hl.Params) -> dict:
    """max |ln f_ALL| over the base period without the excluded days (another holiday inside the base period is left
    out of the base itself, but learn's base_check still reads it)."""
    out = {}
    for y, f in f_by_year.items():
        S = starts.get(str(y))
        if S is None:
            continue
        lo, hi = -(p.base_from + p.anchor_shift), -(p.base_to + p.anchor_shift)
        v = [abs(math.log(f[k])) for k in f if lo <= k <= hi and np.isfinite(f[k]) and f[k] > 0
             and not np.isin(S + hl._td(k), ex)]
        out[str(y)] = float(max(v)) if v else None
    return out


def repeatability(ctx: Ctx, res: dict) -> None:
    """f_ALL(k) learned from each year alone (median base) and the two-year learning; owner comparison."""
    htype, M, ex, p = res["type"], ctx.M, ctx.ex, hl.Params()
    S2, L2 = hol(ctx.cal, htype, TEST_YEAR)
    say(f"{htype}: độ lặp lại hai năm")
    obs1 = res["obs1"]
    obs2 = hl.observe_holiday(M, htype, S2, L2, ex, p)
    lt1 = res[f"main_{kname(MAIN_KAPPA)}"]["lt"]
    lt2 = hl.learn_type([obs2], p)
    lt12 = hl.learn_type([obs1, obs2], p)
    f1, f2 = _fall(lt1, LEARN_YEAR), _fall(lt2, TEST_YEAR)
    ks = sorted(set(f1) | set(f2))
    gf = lt12.group_factors
    allc = gf[gf["level"] == "ALL"].set_index("rel_day")["confidence"].to_dict()
    rows = []
    for k in ks:
        a, b = f1.get(k, np.nan), f2.get(k, np.nan)
        la = math.log(max(a, hl.LOG_FLOOR)) if np.isfinite(a) else np.nan
        lb = math.log(max(b, hl.LOG_FLOOR)) if np.isfinite(b) else np.nan
        rows.append({"k": k, f"f_ALL_{LEARN_YEAR}": a, f"f_ALL_{TEST_YEAR}": b, "ln_chenh": lb - la,
                     f"trong_khung_{LEARN_YEAR}": bool(in_win([k], lt1.window)[0]),
                     f"trong_khung_{TEST_YEAR}": bool(in_win([k], lt2.window)[0]),
                     "trong_khung_hai_nam": bool(in_win([k], lt12.window)[0]), "do_tin_cay_hai_nam": allc.get(k)})
    tab = pd.DataFrame(rows)
    wcsv(tab, ctx.out, f"repeat_{res['slug']}.csv")

    def pearson(mask):
        x = np.log(np.clip(tab.loc[mask, f"f_ALL_{LEARN_YEAR}"].to_numpy(float), hl.LOG_FLOOR, None))
        y = np.log(np.clip(tab.loc[mask, f"f_ALL_{TEST_YEAR}"].to_numpy(float), hl.LOG_FLOOR, None))
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.sum() < 3 or x[ok].std() == 0 or y[ok].std() == 0:
            return None, int(ok.sum())
        return float(np.corrcoef(x[ok], y[ok])[0, 1]), int(ok.sum())

    kk = tab["k"].to_numpy()
    after_base = kk > -p.base_to
    r_all, n_all = pearson(np.ones(len(tab), dtype=bool))
    r_near, n_near = pearson(after_base)

    def mean_f(f: dict, lo, hi):
        v = [f[k] for k in range(lo, hi + 1) if k in f and np.isfinite(f[k])]
        return float(np.mean(v)) if v else float("nan")

    owner = []
    for y, f, L in ((LEARN_YEAR, f1, res["L1"]), (TEST_YEAR, f2, res["L2"])):
        owner.append({"nam": y, "truoc_k-4..-1": mean_f(f, -4, -1), f"trong_k0..{L - 1}": mean_f(f, 0, L - 1),
                      f"sau_k{L}..{L + 3}": mean_f(f, L, L + 3)})
    outside = {}
    for y, f in ((LEARN_YEAR, f1), (TEST_YEAR, f2)):
        v = [abs(math.log(max(f[k], hl.LOG_FLOOR))) for k in f
             if np.isfinite(f[k]) and k > -p.base_to and not in_win([k], lt12.window)[0]]
        outside[str(y)] = float(np.mean(v)) if v else None
    res["repeat"] = {"window_learn": lt1.window, "window_test": lt2.window, "window_both": lt12.window,
                     "pearson_all": r_all, "n_all": n_all, "pearson_after_base": r_near, "n_after_base": n_near,
                     "owner": owner, "outside_mean_abs_ln": outside, "base_check": lt12.diagnostics["base_check"],
                     "base_check_clean": base_check_clean(
                         {str(LEARN_YEAR): f1, str(TEST_YEAR): f2},
                         {str(LEARN_YEAR): np.datetime64(res["S1"]), str(TEST_YEAR): S2}, ex, p),
                     "base_check_warning": lt12.diagnostics["base_check_warning"],
                     "not_repeated_in_window": int(((tab["do_tin_cay_hai_nam"] == hl.NOT_REPEATED)
                                                    & tab["trong_khung_hai_nam"]).sum())}


def fake_pairs(ctx: Ctx, L: int, n: int, seed: int) -> list[tuple]:
    """(s1, s2 = s1 + 364) with s1 in LEARN_YEAR from FAKE_FROM; both segments [s - 45, s + L + 20] inside the data,
    clear of every real calendar holiday +/- 10 days, with qty in the base period; evenly spaced (>= 7 days)."""
    M = ctx.M
    block = np.unique(np.concatenate([np.arange(S - hl._td(FAKE_REAL_MARGIN), S + hl._td(Lr + FAKE_REAL_MARGIN),
                                                dtype="datetime64[D]") for _t, S, Lr in ctx.cal_rows]))
    p = hl.Params()
    day_tot = M.q.sum(axis=0, dtype=np.float64)

    def ok(s):
        a, b = s - hl._td(FAKE_BEFORE), s + hl._td(L + FAKE_AFTER)
        if a < M.dates[0] or b > M.dates[-1]:
            return False
        seg = np.arange(a, b + hl._td(1), dtype="datetime64[D]")
        if np.isin(seg, block).any():
            return False
        i0 = int((s - hl._td(p.base_from) - M.dates[0]).astype(np.int64))
        i1 = int((s - hl._td(p.base_to) - M.dates[0]).astype(np.int64))
        return day_tot[i0:i1 + 1].sum() > 0

    end = np.datetime64(f"{LEARN_YEAR}-12-31")
    cand = np.arange(FAKE_FROM, end + hl._td(1), dtype="datetime64[D]")
    valid = [s for s in cand if ok(s) and ok(s + hl._td(FAKE_YEAR_SHIFT))]
    if not valid:
        return []
    span = int((valid[-1] - valid[0]).astype(np.int64))
    gap = max(7, span // max(n, 1))
    slack = max(0, min(gap - 1, span - (n - 1) * gap))
    start = valid[0] + hl._td(int(np.random.default_rng(seed).integers(0, slack + 1)))
    picks, last = [], None
    for s in valid:
        if s < start or (last is not None and (s - last).astype(np.int64) < gap):
            continue
        picks.append(s)
        last = s
        if len(picks) >= n:
            break
    return [(s, s + hl._td(FAKE_YEAR_SHIFT)) for s in picks]


def fake_holidays(ctx: Ctx, res: dict) -> None:
    htype, L = res["type"], res["L2"]
    win = res["window"]
    kset = list(range(win[0], win[1] + 1)) if win else list(range(-5, L + 4))
    res["fake_kset"] = (kset[0], kset[-1], "khung thật" if win else "k=-5..L+3 (khung thật rỗng)")
    pairs = fake_pairs(ctx, L, ctx.info["fake_n"], ctx.info["seed"])
    say(f"{htype}: lễ giả, {len(pairs)} cặp (L={L})")
    p0 = hl.Params(window_thr=0.0)
    rows = []
    for s1, s2 in pairs:
        o = hl.observe_holiday(ctx.M, "LE_GIA", s1, L, ctx.ex, p0)
        lt = hl.learn_type([o], p0)
        b, a = hl.baseline(ctx.M, s2, ctx.ex, p0)
        ev = hl.evaluate(ctx.M, s2, L, b, a, hl.learned_factor_fn(lt), base_qty=hl.base_total(ctx.M, s2, ctx.ex, p0),
                         p=p0)
        m = agg(ev, ev["k"].isin(kset))
        rows.append({"s1": str(s1), "s2": str(s2), "thu": WEEKDAYS_VI[int(hl._weekday(np.array([s1]))[0])],
                     **{k: m[k] for k in ("n_ngay", "n_o", "WAPE_A", "WAPE_B", "dung_A", "dung_B", "bias_A",
                                          "bias_B")},
                     "delta_WAPE": m["WAPE_A"] - m["WAPE_B"], "delta_dung": m["dung_B"] - m["dung_A"]})
    tab = pd.DataFrame(rows, columns=["s1", "s2", "thu", "n_ngay", "n_o", "WAPE_A", "WAPE_B", "dung_A", "dung_B",
                                      "bias_A", "bias_B", "delta_WAPE", "delta_dung"])
    wcsv(tab, ctx.out, f"fake_{res['slug']}.csv")
    main = res[f"main_{kname(MAIN_KAPPA)}"]
    real = agg(main["ev"], main["ev"]["k"].isin(kset))
    res["real_kset"] = real
    dist = {}
    for col in ("delta_WAPE", "delta_dung"):
        v = tab[col].to_numpy(float)
        v = v[np.isfinite(v)]
        dist[col] = ({"mean": float(v.mean()), "p5": float(np.percentile(v, 5)), "p50": float(np.percentile(v, 50)),
                      "p95": float(np.percentile(v, 95)), "max": float(v.max())} if len(v) else None)
    res["fake"] = {"n_pairs": len(tab), "dist": dist, "real_delta_WAPE": real["WAPE_A"] - real["WAPE_B"],
                   "real_delta_dung": real["dung_B"] - real["dung_A"]}


def recommend(res: dict) -> None:
    fk, main = res["fake"], res[f"main_{kname(MAIN_KAPPA)}"]["in"]
    why = []
    if res["window"] is None:
        why.append("không tìm thấy khung lễ từ năm học (hệ số = 1, B trùng A)")
    d = fk["dist"]["delta_WAPE"]
    if fk["n_pairs"] < MIN_FAKE or d is None:
        cond_i = False
        why.append(f"chỉ có {fk['n_pairs']} cặp lễ giả hợp lệ (< {MIN_FAKE}): không kiểm được điều kiện (i)")
    else:
        cond_i = bool(np.isfinite(fk["real_delta_WAPE"]) and fk["real_delta_WAPE"] > d["p95"])
        if not cond_i:
            why.append(f"cải thiện WAPE của lễ thật {pct(fk['real_delta_WAPE'])} không vượt p95 lễ giả "
                       f"{pct(d['p95'])}")
    dung_ok = np.isfinite(main["dung_B"]) and np.isfinite(main["dung_A"]) and main["dung_B"] >= main["dung_A"]
    bias_ok = (np.isfinite(main["bias_B"]) and np.isfinite(main["bias_A"])
               and abs(main["bias_B"]) - abs(main["bias_A"]) <= BIAS_TOL)
    if res["window"] is not None and not dung_ok:
        why.append(f"'Đúng' B {pct(main['dung_B'])} < A {pct(main['dung_A'])}")
    if res["window"] is not None and not bias_ok:
        why.append(f"|bias| B {pct(main['bias_B'])} xấu hơn A {pct(main['bias_A'])} quá {BIAS_TOL * 100:.0f} điểm")
    apply_ = res["window"] is not None and cond_i and dung_ok and bias_ok
    res["recommend"] = {"apply": bool(apply_), "why": why, "cond_i": cond_i, "dung_ok": bool(dung_ok),
                        "bias_ok": bool(bias_ok)}


def write_validate(ctx: Ctx, results: list[dict], skipped: list[str]) -> None:
    summ = pd.DataFrame([r for res in results for r in res["summary"]])
    if len(summ):
        wcsv(summ, ctx.out, "summary_validate.csv")
    L = ["# Kiểm chứng ngoài mẫu hệ số lễ (học 2025 -> kiểm 2026)", ""]
    L += ["## Kết luận", ""]
    if not results:
        L.append("- Không có loại lễ nào kiểm được (cần dòng lịch 2025 và 2026 và dữ liệu phủ hai năm).")
    for res in results:
        rc, m30, minf = res["recommend"], res[f"main_{kname(MAIN_KAPPA)}"], res["main_inf"]
        verdict = "ÁP DỤNG" if rc["apply"] else "KHÔNG KHUYẾN NGHỊ ÁP DỤNG"
        a = m30["in"]
        L.append(f"- **{res['type']}**: {verdict}. Khung học từ 2025: {win_text(res['window'])}. Trong khung "
                 f"(2026, κ={kname(MAIN_KAPPA)}): WAPE A {pct(a['WAPE_A'])} -> B {pct(a['WAPE_B'])}; Đúng A "
                 f"{pct(a['dung_A'])} -> B {pct(a['dung_B'])}; bias A {pct(a['bias_A'])} -> B {pct(a['bias_B'])}.")
        if rc["why"]:
            L.append(f"  Lý do: {'; '.join(rc['why'])}.")
        b = minf["in"]
        better = _better(a, b)
        L.append(f"  SKU riêng (κ={kname(MAIN_KAPPA)}: {m30['own']} SKU×kho dùng hệ số riêng, {m30['grp']} dùng mức "
                 f"nhóm) so với chỉ mức nhóm (κ=inf: {minf['grp']} SKU×kho): WAPE {pct(a['WAPE_B'])} vs "
                 f"{pct(b['WAPE_B'])}, Đúng {pct(a['dung_B'])} vs {pct(b['dung_B'])} -> {better}.")
    for t in skipped:
        L.append(f"- **{t}**: không kiểm (thiếu dòng lịch {LEARN_YEAR}/{TEST_YEAR} hoặc thiếu dữ liệu).")
    L += ["", "Ghi chú: A = nền đơn giản (trung vị cùng thứ), B = A × hệ số lễ; không phải mô hình LightGBM. "
          f"κ mặc định giữ {kname(MAIN_KAPPA)}; các κ khác chỉ là độ nhạy, không chọn κ bằng năm kiểm.", ""]
    i = ctx.info
    L += ["## 1. Dữ liệu", "",
          f"- Lịch sử: {i['n_rows']} dòng, {i['min_date']} .. {i['max_date']}, {i['n_series']} SKU×kho, "
          f"{i['days_with_rows']} / {i['n_days']} ngày có dòng, tổng demand {i['qty_total']:.0f}, dòng thiếu số lượng "
          f"{i['rows_missing_qty']}.",
          "- Phủ dữ liệu theo kỳ lễ (tỉ lệ ngày nằm trong dữ liệu; < 100 % thì nền / dải đo bị thiếu):", ""]
    cov_rows = []
    for res in results:
        for y, c in res["coverage"].items():
            cov_rows.append([res["type"], y, pct(c["nen"], 0), pct(c["dai_do"], 0)])
    L += [md_table(["Loại", "Năm", "Nền S-42..S-15", "Dải đo"], cov_rows) if cov_rows else "(không có)", ""]
    L += ["## 2. Kết quả theo loại lễ (2026, ngày trong khung học / ngoài khung trong dải đo)", "",
          "Chi tiết từng k: `eval_by_k_<loai>_<bien_the>.csv`; toàn bộ: `summary_validate.csv`.", ""]
    for res in results:
        L += [f"### {res['type']} (2025: {res['S1']}, {res['L1']} ngày; 2026: {res['S2']}, {res['L2']} ngày)", ""]
        rows = [[r["bien_the"], r["kappa"], r["khung_hoc"], r["n_ngay_trong_khung"], pct(r["WAPE_A"]),
                 pct(r["WAPE_B"]), pct(r["dung_A"]), pct(r["dung_B"]), pct(r["bias_A"]), pct(r["bias_B"]),
                 pct(r["WAPE_A_ngoai"]), pct(r["WAPE_B_ngoai"]), r["n_sku_rieng"], r["n_sku_nhom"]]
                for r in res["summary"]]
        L += [md_table(["Biến thể", "κ", "Khung", "Ngày", "WAPE A", "WAPE B", "Đúng A", "Đúng B", "bias A",
                        "bias B", "WAPE A ngoài", "WAPE B ngoài", "SKU riêng", "SKU nhóm"], rows), ""]
    L += ["## 3. SKU riêng so với mức nhóm (2026, trong khung)", ""]
    rows = []
    for res in results:
        for K in (MAIN_KAPPA, math.inf):
            m = res[f"main_{kname(K)}"]
            rows.append([res["type"], kname(K), m["own"], m["grp"], pct(m["in"]["WAPE_B"]), pct(m["in"]["dung_B"]),
                         pct(m["in"]["bias_B"])])
    L += [md_table(["Loại", "κ", "SKU dùng riêng", "SKU dùng nhóm", "WAPE B", "Đúng B", "bias B"], rows), "",
          "κ=inf: mọi SKU dùng mức nhóm (FC × ABC); SKU 'dùng riêng' là SKU có nền trong pha >= b_min.", ""]
    L += ["## 4. Độ lặp lại hai năm (f_ALL(k) học riêng từng năm)", "",
          "Bảng đầy đủ: `repeat_<loai>.csv`. 'Đối chiếu, không phải đầu vào': gợi ý chủ dự án (TRƯỚC 4-5 ngày, "
          "NGHỈ, SAU 3-4 ngày) và con số kinh nghiệm (trước lễ +20-40 % trong 4 ngày, trong lễ còn 40-60 %, sau lễ "
          "+10-20 % trong 3-4 ngày).", ""]
    for res in results:
        rp = res["repeat"]
        L += [f"### {res['type']}", "",
              f"- Khung học: 2025 {win_text(rp['window_learn'])}; 2026 {win_text(rp['window_test'])}; hai năm "
              f"{win_text(rp['window_both'])}; ngày KHONG_LAP_LAI trong khung hai năm: {rp['not_repeated_in_window']}.",
              f"- Tương quan Pearson ln f_ALL 2025 vs 2026: toàn dải đo {num(rp['pearson_all'])} (n={rp['n_all']}); "
              f"sau kỳ nền (k > -15) {num(rp['pearson_after_base'])} (n={rp['n_after_base']}).", ""]
        oh = list(rp["owner"][0].keys())
        L += [md_table(["Năm"] + [f"f_ALL TB {c}" for c in oh[1:]],
                       [[o["nam"]] + [num(o[c]) for c in oh[1:]] for o in rp["owner"]]), ""]
    L += ["## 5. Nền đúng pha và độ nhạy", ""]
    rows = []
    for res in results:
        rp = res["repeat"]
        rows.append([res["type"], ", ".join(f"{y}: {num(v)}" for y, v in rp["base_check"].items()),
                     ", ".join(rp["base_check_warning"]) or "không",
                     ", ".join(f"{y}: {num(v)}" for y, v in rp["base_check_clean"].items()),
                     ", ".join(f"{y}: {num(v)}" for y, v in rp["outside_mean_abs_ln"].items())])
    L += [md_table(["Loại", "max |ln f_ALL| trong kỳ nền", "Cảnh báo nền (> 0,10)",
                    "max |ln f_ALL| kỳ nền trừ ngày lễ khác", "TB |ln f_ALL| ngoài khung (k > -15)"], rows), "",
          "Kỳ nền có thể chứa một lễ khác (ví dụ Tết Dương trong nền Tết Âm): các ngày đó đã bị loại khỏi nền, nhưng "
          "chỉ số 'max |ln f_ALL| trong kỳ nền' của lõi vẫn đọc chúng; cột 'trừ ngày lễ khác' là chỉ số đúng để "
          "kiểm nền.", "",
          "Độ nhạy theo nền (κ=30, trong khung): xem các dòng median / anchor14 / mean ở mục 2.", ""]
    L += ["## 6. Lễ giả", "",
          "Mỗi cặp: học từ một đoạn 2025 không có lễ (khung ép = toàn dải đo), áp lên đúng đoạn cùng thứ 364 ngày sau; "
          "ΔWAPE = WAPE_A − WAPE_B, Δđúng = Đúng_B − Đúng_A trên cùng tập k của lễ thật. Chi tiết: "
          "`fake_<loai>.csv`.", ""]
    rows = []
    for res in results:
        fk = res["fake"]
        d, dd = fk["dist"]["delta_WAPE"], fk["dist"]["delta_dung"]
        warn = "" if fk["n_pairs"] >= MIN_FAKE else f" CẢNH BÁO: ít hơn {MIN_FAKE} cặp lễ giả"
        exceed = ("-" if d is None else ("có" if fk["real_delta_WAPE"] > d["p95"] else "không"))
        rows.append([res["type"], f"{fk['n_pairs']}{warn}", f"{res['fake_kset'][0]}..{res['fake_kset'][1]} "
                     f"({res['fake_kset'][2]})"]
                    + ([pct(d[q]) for q in ("mean", "p5", "p50", "p95", "max")] if d else ["-"] * 5)
                    + [pct(dd["p95"]) if dd else "-", pct(fk["real_delta_WAPE"]), pct(fk["real_delta_dung"]), exceed])
    L += [md_table(["Loại", "Số cặp", "Tập k", "ΔWAPE TB", "p5", "p50", "p95", "max", "Δđúng p95",
                    "ΔWAPE lễ thật", "Δđúng lễ thật", "Lễ thật vượt p95 lễ giả"], rows), ""]
    for res in results:
        if res["fake"]["n_pairs"] < MIN_FAKE:
            L.append(f"- CẢNH BÁO {res['type']}: chỉ {res['fake']['n_pairs']} cặp lễ giả hợp lệ (cần {MIN_FAKE}); "
                     "dữ liệu sau kỳ lễ thật của năm kiểm có thể chưa đủ dài.")
    L += ["", "## 7. Quy tắc khuyến nghị", "",
          "ÁP DỤNG chỉ khi (i) cải thiện WAPE trong khung của lễ thật vượt p95 của lễ giả (cần >= "
          f"{MIN_FAKE} cặp) và (ii) Đúng B >= Đúng A và |bias B| không xấu hơn |bias A| quá {BIAS_TOL * 100:.0f} "
          "điểm; ngược lại KHÔNG KHUYẾN NGHỊ ÁP DỤNG.", ""]
    for res in results:
        rc = res["recommend"]
        L.append(f"- {res['type']}: (i) {'đạt' if rc['cond_i'] else 'không đạt'}; Đúng "
                 f"{'đạt' if rc['dung_ok'] else 'không đạt'}; bias {'đạt' if rc['bias_ok'] else 'không đạt'} -> "
                 f"{'ÁP DỤNG' if rc['apply'] else 'KHÔNG KHUYẾN NGHỊ ÁP DỤNG'}.")
    L += ["", "## 8. Giới hạn", "",
          "- Nhánh A là nền đơn giản (trung vị cùng thứ trong S-42..S-15), KHÔNG phải mô hình LightGBM; mức cải thiện "
          "trên số chính thức có thể khác.",
          "- Chỉ một quan sát (2025) để học khi kiểm 2026; độ tin cậy THAP_1_NAM.",
          "- Số liệu chưa làm sạch đơn đột biến; nhánh 'có làm sạch' không chạy vì bộ nhớ đệm lịch sử không có dòng SO "
          "theo khách (customer_id).",
          "- Lễ giả chỉ lấy đoạn từ 03/03/2025 và cách mọi lễ thật ± 10 ngày; nếu dữ liệu năm kiểm ngắn thì số cặp ít.",
          ""]
    (ctx.out / "REPORT.md").write_text("\n".join(L), encoding="utf-8", newline="\n")


def _better(a: dict, b: dict) -> str:
    w = a["WAPE_B"] < b["WAPE_B"] if np.isfinite(a["WAPE_B"]) and np.isfinite(b["WAPE_B"]) else None
    d = a["dung_B"] > b["dung_B"] if np.isfinite(a["dung_B"]) and np.isfinite(b["dung_B"]) else None
    if w is None or d is None:
        return "không so được (không có ngày trong khung)"
    if a["WAPE_B"] == b["WAPE_B"] and a["dung_B"] == b["dung_B"]:
        return "như nhau"
    if w and d:
        return "hệ số riêng SKU tốt hơn (WAPE thấp hơn, Đúng cao hơn)"
    if not w and not d and (a["WAPE_B"] > b["WAPE_B"] and a["dung_B"] < b["dung_B"]):
        return "mức nhóm tốt hơn (WAPE thấp hơn, Đúng cao hơn)"
    return (f"lẫn lộn: WAPE {'riêng' if w else 'nhóm'} tốt hơn, Đúng {'riêng' if d else 'nhóm'} tốt hơn")


def run_validate(ctx: Ctx) -> list[dict]:
    types = types_in(ctx.cal, (LEARN_YEAR, TEST_YEAR))
    skipped = [t for t in types_in(ctx.cal, ()) if t not in types]
    results = []
    for t in types:
        res = validate_type(ctx, t)
        if not res[f"main_{kname(MAIN_KAPPA)}"]["lt"].diagnostics["n_series_valid_by_year"].get(str(LEARN_YEAR)):
            say(f"{t}: không có chuỗi hợp lệ năm {LEARN_YEAR} (thiếu dữ liệu nền)")
        results.append(res)
    write_validate(ctx, results, skipped)
    say("xong validate")
    return results


# ------------------------------------------------------------------ final
def final_type(ctx: Ctx, htype: str) -> dict:
    p = hl.Params()
    obs, starts = [], {}
    for y in (LEARN_YEAR, TEST_YEAR):
        h = hol(ctx.cal, htype, y)
        if h:
            obs.append(hl.observe_holiday(ctx.M, htype, h[0], h[1], ctx.ex, p))
            starts[str(obs[-1].year)] = h[0]
    say(f"{htype}: học từ {len(obs)} năm")
    lt = hl.learn_type(obs, p)
    gf = lt.group_factors
    allg = gf[gf["level"] == "ALL"].set_index("rel_day")
    abcg = gf[gf["level"] == "ABC"].pivot_table(index="rel_day", columns="abc", values="applied_factor")
    fcg = gf[gf["level"] == "FC"].pivot_table(index="rel_day", columns="fc_id", values="applied_factor")
    fy = lt.diagnostics["f_all_by_year"]
    rows = []
    for r in ctx.cal:
        if r["type"] != htype or r["year"] != TARGET_YEAR or lt.window is None:
            continue
        S, L = r["S"], r["L"]
        for k in range(lt.window[0], lt.window[1] + 1):
            d = S + hl._td(k)
            ph = hl.PHASES[int(hl._phase(np.array([k]), L)[0])]
            row = {"loai_le": htype, "nam": TARGET_YEAR, "ngay": str(d),
                   "thu": WEEKDAYS_VI[int(hl._weekday(np.array([d]))[0])], "k": k, "pha": PHASE_VI[ph],
                   "he_so_ALL": float(allg.loc[k, "applied_factor"]) if k in allg.index else 1.0}
            for c in hl.ABC:
                row[f"he_so_{c}"] = float(abcg.loc[k, c]) if k in abcg.index and c in abcg.columns \
                    and np.isfinite(abcg.loc[k, c]) else 1.0
            for fc in fcg.columns:
                row[f"he_so_kho_{fc}"] = float(fcg.loc[k, fc]) if k in fcg.index and np.isfinite(fcg.loc[k, fc]) \
                    else 1.0
            row["do_tin_cay"] = allg.loc[k, "confidence"] if k in allg.index else hl.NO_DATA
            row["he_so_ALL_do_duoc"] = float(allg.loc[k, "factor"]) if k in allg.index else float("nan")
            for y, f in fy.items():
                row[f"f_ALL_{y}"] = f.get(k, float("nan"))
            rows.append(row)
    allin = allg[allg["in_window"]]
    d = lt.diagnostics
    # KHONG_LAP_LAI with an effect in at least one year (|ln f| > window_thr); days near 1 in both years are noise,
    # days of another calendar holiday (excluded days, outside this holiday's own days) are left out
    own_days = range(-hl.Params().margin_pre, max(o.length for o in obs) + hl.Params().margin_post)
    eff = [int(k) for k in allg.index[allg["confidence"] == hl.NOT_REPEATED]
           if any(np.isfinite(f.get(k, np.nan)) and abs(math.log(max(f[k], hl.LOG_FLOOR))) > p.window_thr
                  for f in fy.values())
           and (k in own_days or not any(np.isin(S + hl._td(int(k)), ctx.ex) for S in starts.values()))]
    return {"type": htype, "lt": lt, "rows": rows,
            "diag": {"window": d["window"], "years": lt.years, "n_sku_participating": d["n_sku_participating"],
                     "n_sku_own": d["n_sku_own"], "n_sku_group": d["n_sku_group"], "base_check": d["base_check"],
                     "base_check_warning": d["base_check_warning"],
                     "base_check_tru_le_khac": base_check_clean(fy, starts, ctx.ex, p),
                     "sku_log_corr": d["sku_log_corr"],
                     "n_series_valid_by_year": d["n_series_valid_by_year"],
                     "khong_lap_lai_trong_khung": [int(k) for k in allin.index[allin["confidence"] == hl.NOT_REPEATED]],
                     "khong_lap_lai_dai_do": eff,
                     "confidence_trong_khung": {str(c): int(n) for c, n in allin["confidence"].value_counts().items()}}}


def run_final(ctx: Ctx) -> list[dict]:
    types = [t for t in types_in(ctx.cal, (TARGET_YEAR,))
             if any(hol(ctx.cal, t, y) for y in (LEARN_YEAR, TEST_YEAR))]
    results = [final_type(ctx, t) for t in types]
    gfs = [r["lt"].group_factors for r in results]
    sms = [r["lt"].sku_multipliers for r in results if len(r["lt"].sku_multipliers)]
    wcsv(pd.concat(gfs, ignore_index=True) if gfs else pd.DataFrame(columns=hl.GROUP_COLS), ctx.out,
         "group_factors.csv")
    wcsv(pd.concat(sms, ignore_index=True) if sms else pd.DataFrame(columns=hl.SKU_COLS), ctx.out,
         "sku_multipliers.csv")
    fbd = pd.DataFrame([row for r in results for row in r["rows"]])
    if not len(fbd):
        fbd = pd.DataFrame(columns=["loai_le", "nam", "ngay", "thu", "k", "pha", "he_so_ALL", "do_tin_cay"])
    wcsv(fbd, ctx.out, f"factor_by_day_{TARGET_YEAR}.csv")
    diag = {r["type"]: r["diag"] for r in results}
    (ctx.out / "diagnostics_final.json").write_text(json.dumps(diag, ensure_ascii=False, indent=2, default=str),
                                                    encoding="utf-8", newline="\n")
    # full learned state (window, last day, SKU ABC) for scripts/le/parallel_export.py --factors <out>/learned
    hs.to_csv_dir([r["lt"] for r in results], ctx.out / "learned")
    write_final(ctx, results)
    say("xong final")
    return results


def write_final(ctx: Ctx, results: list[dict]) -> None:
    L = [f"# Hệ số lễ {TARGET_YEAR} (học từ {LEARN_YEAR} + {TEST_YEAR})", "", "## Kết luận", ""]
    if not results:
        L.append(f"- Không có loại lễ nào có dòng lịch {TARGET_YEAR} và năm học.")
    for r in results:
        dg = r["diag"]
        win = dg["window"]
        if win is None:
            L.append(f"- **{r['type']}**: không tìm thấy khung lễ lặp lại ở mọi năm học -> hệ số = 1 (không áp).")
            continue
        fr = pd.DataFrame(r["rows"])
        parts = []
        for ph, vi in (("TRUOC", "trước lễ"), ("TRONG", "trong lễ"), ("SAU", "sau lễ")):
            s = fr[fr["pha"] == ph]
            if len(s):
                parts.append(f"{vi} {len(s)} ngày, hệ số ALL TB {s['he_so_ALL'].mean():.2f} "
                             f"({s['he_so_ALL'].min():.2f}..{s['he_so_ALL'].max():.2f})")
        L.append(f"- **{r['type']}**: khung k={win[0]}..{win[1]}; " + "; ".join(parts)
                 + f". SKU×kho tham gia {dg['n_sku_participating']}: {dg['n_sku_own']} dùng hệ số riêng, "
                 f"{dg['n_sku_group']} dùng mức nhóm. Ngày KHONG_LAP_LAI trong khung (hiển thị = 1): "
                 f"{dg['khong_lap_lai_trong_khung'] or 'không'}.")
    L += ["", "Báo cáo thử này chỉ đo; số chính thức chỉ nhận hệ số khi công tắc holiday_effect.enabled BẬT (từ 1.4.17).", "",
          "## Tệp", "",
          "- `group_factors.csv`: hệ số mọi mức (ALL, FC, ABC, FC_ABC) và mọi k; `applied_factor` = hệ số áp (1 ngoài "
          "khung hoặc KHONG_LAP_LAI).",
          "- `sku_multipliers.csv`: hệ số nhân riêng SKU×kho theo pha (`own_level` = dùng mức riêng).",
          f"- `factor_by_day_{TARGET_YEAR}.csv`: mỗi ngày trong khung của kỳ {TARGET_YEAR}: ngày, thứ, hệ số ALL / "
          "A / B / C / từng kho, độ tin cậy. Hệ số thực áp cho một SKU = hệ số FC×ABC × hệ số riêng của SKU.",
          "- `diagnostics_final.json`: chẩn đoán đầy đủ.", "", "## Chẩn đoán", ""]
    for r in results:
        dg = r["diag"]
        L += [f"### {r['type']}", "",
              f"- Năm học: {dg['years']}; chuỗi hợp lệ theo năm: {dg['n_series_valid_by_year']}.",
              f"- Độ tin cậy trong khung: {dg['confidence_trong_khung'] or 'không có'}; ngày KHONG_LAP_LAI trong dải đo "
              f"có hiệu ứng ở ít nhất một năm (|ln f| > {hl.Params().window_thr}): "
              f"{dg['khong_lap_lai_dai_do'] or 'không'}.",
              f"- Nền đúng pha (max |ln f_ALL| kỳ nền): {dg['base_check']}; cảnh báo: "
              f"{dg['base_check_warning'] or 'không'}; trừ ngày lễ khác trong kỳ nền: {dg['base_check_tru_le_khac']}.",
              f"- Tương quan ln hệ số riêng SKU giữa hai năm: {dg['sku_log_corr'] or 'không tính được'}.", ""]
        if r["rows"]:
            fr = pd.DataFrame(r["rows"])
            cols = ["ngay", "thu", "k", "pha", "he_so_ALL", "he_so_A", "he_so_B", "he_so_C", "do_tin_cay"]
            L += [md_table(cols, [[row[c] if not isinstance(row[c], float) else f"{row[c]:.3f}" for c in cols]
                                  for row in fr[cols].to_dict("records")]), ""]
    L += ["## Giới hạn", "",
          "- Hai quan sát (2025, 2026) cho mỗi loại lễ; số liệu chưa làm sạch đơn đột biến (không có dòng SO theo "
          "khách trong bộ nhớ đệm).", ""]
    (ctx.out / "REPORT_FINAL.md").write_text("\n".join(L), encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    global _T0
    _T0 = time.perf_counter()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--history", required=True, help="history.sqlite (read only)")
    ap.add_argument("--calendar", required=True, help="calendar CSV (year,holiday_type,date_from,date_to,note)")
    ap.add_argument("--out", required=True, help="output folder")
    ap.add_argument("--mode", choices=("validate", "final", "all"), default="all")
    ap.add_argument("--fake-n", type=int, default=24)
    ap.add_argument("--seed", type=int, default=20261219)
    a = ap.parse_args(argv)
    ctx = load(a)
    ctx.info.update({"fake_n": a.fake_n, "seed": a.seed})
    if ctx.M is None or not len(ctx.M.keys):
        msg = "# Hệ số lễ\n\n## Kết luận\n\n- Bộ nhớ đệm lịch sử không có dòng nào: dừng phần học (VIỆC TREO).\n"
        for name in (("REPORT.md",) if a.mode == "validate" else ("REPORT_FINAL.md",) if a.mode == "final"
                     else ("REPORT.md", "REPORT_FINAL.md")):
            (ctx.out / name).write_text(msg, encoding="utf-8", newline="\n")
        say("không có dữ liệu")
        return 3
    if a.mode in ("validate", "all"):
        run_validate(ctx)
    if a.mode in ("final", "all"):
        run_final(ctx)
    say(f"đầu ra: {ctx.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
