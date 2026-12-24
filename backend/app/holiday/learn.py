"""Holiday effect: the pure learning core (numpy / pandas only; no DB, no network, no file, no print).

Data: SKU x FC x day quantity (holiday.history.read_frame). A day without a row is 0 (the source has a row only when
there is an order). A holiday = (holiday_type, start day S, length L days); relative day k = d - S. A calendar row with
an anchor day A (migration 0015) keeps its base period and excluded days on the break S .. S + L - 1 but counts k from
A (reanchor: k = d - A, length L - (A - S)); without an anchor everything is as before.

1 build_matrix      q[series, day] over a continuous date range (float32).
2 baseline          base[series, weekday] = median of the same weekday over S-base_from .. S-base_to (shifted back by
                    anchor_shift), holiday days +/- margins excluded, NaN with < min_base_values days left; active =
                    sold > 0 on >= active_min_days of those days. Only days < S are read. Base days before the first day
                    of the matrix are dropped (never counted as 0): a matrix starting too late gives NaN, not a lower
                    base.
3 observe           actual[series, k], expect[series, k] = base at the weekday of S + k; a cell counts only for an
                    active series with a finite base (valid).
4 group factors     levels ALL, FC, ABC (Pareto of the base-period qty: A up to 80 %, B up to 95 %, C the rest),
                    FC_ABC. f_ALL(k) = Q / B (Q = sum actual, B = sum expect); f_FC = (Q + kg * f_ALL) / (B + kg),
                    f_ABC likewise, f_FC_ABC = (Q + kg * sqrt(f_FC * f_ABC)) / (B + kg).
5 SKU multiplier    per phase PRE (k < 0) / DURING (0 <= k < L) / POST (k >= L) over the window days:
                    m = (Q_sku + ks) / (E_sku + ks), E = sum expect * f_FC_ABC(k) (ks = inf -> 1, ks = 0 -> raw),
                    clamped to [1 / m_cap, m_cap]; used only when the SKU's own expect in the phase >= b_min (own
                    level), else 1 (the group). f_sku(k) = f_FC_ABC(k) * m(phase(k)). Where the FC_ABC factor of k is
                    not applied (KHONG_LAP_LAI / no data) f_sku(k) = 1 even for a SKU with its own multiplier (on
                    purpose: an effect that does not repeat across years is not applied to any SKU of the group).
6 learn_type        window = the continuous k around the holiday days where |ln f_ALL(k)| > window_thr in EVERY
                    learned year with the same sign (one-day gap allowed); outside it the applied factor is 1.
                    1 year: f = f_y (THAP_1_NAM); >= 2 years: f = exp(mean ln f_y), shrunk to 1 (KHONG_LAP_LAI) when
                    max - min of ln f_y > |mean ln f_y|; CAO when the spread < 0.5 |mean| and n_series >= 200, else
                    TRUNG_BINH.
                    Overlaps: two calendar rows of the SAME type whose windows share a target day -> the nearer holiday
                    (apply_factors). Periods of DIFFERENT types whose windows overlap are NOT handled here: each type is
                    learned and applied on its own, the caller must resolve (or refuse) such an overlap.
7 apply_factors     raw_value_le = raw_value * he_so_le (never rounded here; NaN stays NaN; outside a window 1.0).
8 evaluate          out-of-sample A (base) / B (base x factor) per k: WAPE, bias, share DUNG (accuracy_report rule).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

LEVELS = ("ALL", "FC", "ABC", "FC_ABC")
ABC = ("A", "B", "C")
PHASES = ("PRE", "DURING", "POST")
ONE_YEAR, NOT_REPEATED, MEDIUM, HIGH, NO_DATA = "THAP_1_NAM", "KHONG_LAP_LAI", "TRUNG_BINH", "CAO", "KHONG_DU_LIEU"
NOT_APPLIED = (NOT_REPEATED, NO_DATA)
LOG_FLOOR = 0.01                # a factor below this counts as this in the log mean (a closed day has factor 0)
# = sel2.export.USED_THRESHOLD (kept here, not imported: export pulls openpyxl / the DB layer into this pure core; a
# test asserts both are equal): below 0.2 -> 0, else rounded up (6 decimals first)
USED_THRESHOLD = 0.2

GROUP_COLS = ["holiday_type", "level", "fc_id", "abc", "rel_day", "factor", "applied_factor", "base_units",
              "n_series", "n_years", "confidence", "in_window"]
SKU_COLS = ["holiday_type", "fc_id", "sku_id", "phase", "multiplier", "base_units", "own_level"]


@dataclass(frozen=True)
class Params:
    base_from: int = 42             # base period S - base_from .. S - base_to (days)
    base_to: int = 15
    anchor_shift: int = 0           # shifts the whole base period back (sensitivity run)
    margin_pre: int = 3             # excluded around every calendar holiday
    margin_post: int = 3
    min_base_values: int = 3        # weekday days left in the base period, else base NaN
    active_min_days: int = 3        # days with qty > 0 in the base period
    base_stat: str = "median"       # "median" (spec) or "mean" (sensitivity run)
    k_before: int = 42              # observed k from -k_before ...
    k_after: int = 14               # ... to L - 1 + k_after
    abc_a: float = 0.80
    abc_b: float = 0.95
    kappa_group: float = 200.0      # base units
    kappa_sku: float = 30.0         # base units; inf = the group, 0 = the raw SKU
    b_min: float = 40.0             # own expect of a SKU in a phase for its own multiplier
    m_cap: float = 5.0              # SKU multiplier clamped to [1 / m_cap, m_cap]
    window_thr: float = 0.10
    window_gap: int = 1
    cao_min_series: int = 200
    base_check_thr: float = 0.10
    level_norm: bool = True         # ln f minus the group's own level over the base period (median base < mean actual)


@dataclass
class SeriesMatrix:
    dates: np.ndarray               # datetime64[D], continuous
    keys: list                      # [(fc_code, sku_code)], sorted
    q: np.ndarray                   # float32 [n_series, n_days]
    rows_missing_qty: int = 0       # rows in range skipped because qty is not a number

    @property
    def fc(self) -> np.ndarray:
        return np.array([k[0] for k in self.keys], dtype=object)

    @property
    def sku(self) -> np.ndarray:
        return np.array([k[1] for k in self.keys], dtype=object)


@dataclass
class Observation:
    holiday_type: str
    year: int
    start: np.datetime64
    length: int
    k: np.ndarray                   # int [nk]
    actual: np.ndarray              # float64 [n_series, nk]
    expect: np.ndarray              # float64 [n_series, nk] (NaN where the base is NaN)
    valid: np.ndarray               # bool [n_series, nk]
    active: np.ndarray              # bool [n_series]
    fc: np.ndarray                  # object [n_series]
    sku: np.ndarray
    abc: np.ndarray                 # object "A" / "B" / "C"
    shift: int = 0                  # days from the break start (date_from) to `start` (anchor day, reanchor); 0 = none

    @property
    def last_day(self) -> np.datetime64:
        return self.start + _td(self.k.max()) if len(self.k) else self.start - _td(1)


@dataclass
class LearnedType:
    holiday_type: str
    params: Params
    window: tuple | None            # (k_lo, k_hi) inclusive, None = no effect found
    group_factors: pd.DataFrame
    sku_multipliers: pd.DataFrame
    sku_abc: pd.DataFrame           # fc_id, sku_id, abc of the latest learned year
    last_data_day: np.datetime64
    years: list
    diagnostics: dict = field(default_factory=dict)


# ------------------------------------------------------------------ helpers
def _day(x) -> np.datetime64:
    return pd.Timestamp(x).to_datetime64().astype("datetime64[D]")


def _td(n) -> np.timedelta64:
    return np.timedelta64(int(n), "D")


def _weekday(days: np.ndarray) -> np.ndarray:
    """Monday = 0 (1970-01-01 was a Thursday)."""
    return (np.asarray(days, dtype="datetime64[D]").astype(np.int64) + 3) % 7


def _roundup(x: np.ndarray) -> np.ndarray:
    x = np.round(np.asarray(x, dtype=np.float64), 6)
    return np.where(x < USED_THRESHOLD, 0.0, np.ceil(x))


def _phase(k: np.ndarray, length) -> np.ndarray:
    k = np.asarray(k)
    return np.where(k < 0, 0, np.where(k < length, 1, 2))


def k_range(length: int, p: Params | None = None) -> tuple[int, int]:
    p = p or Params()
    return -p.k_before, int(length) - 1 + p.k_after


def excluded_days(calendar_rows, p: Params | None = None) -> np.ndarray:
    """Every day of every calendar row (type, S, L) widened by margin_pre / margin_post, sorted unique."""
    p = p or Params()
    out = [np.arange(_day(s) - _td(p.margin_pre), _day(s) + _td(int(n) + p.margin_post), dtype="datetime64[D]")
           for _t, s, n in calendar_rows]
    return np.unique(np.concatenate(out)) if out else np.array([], dtype="datetime64[D]")


# ------------------------------------------------------------------ 1 matrix
def build_matrix(df: pd.DataFrame, start, end) -> SeriesMatrix:
    """q[series, day] = sum qty of the rows of (fc_code, sku_code, day) for start..end (inclusive); a day without a
    row is 0; rows outside the range are ignored, rows with a non-numeric qty skipped (counted). Vectorised
    (factorize + bincount, no Python loop per row). Estimate for 4 M rows, 20 000 series x 760 days: bincount buffer
    float64 n*nd*8 = 122 MB + float32 result 61 MB + index arrays ~4 x 32 MB, peak ~0.4 GB above the input frame,
    a few seconds (factorize of the string keys dominates). The matrix starts exactly at `start`: pass the first day
    the history holds (a day before it would be a 0 the source never said); baseline drops base days before it."""
    s, e = _day(start), _day(end)
    if e < s:
        raise ValueError("end before start")
    nd = int((e - s).astype(np.int64)) + 1
    dates = np.arange(s, e + _td(1), dtype="datetime64[D]")
    dcol = df["date"] if "date" in df.columns else df["order_date"]
    d = pd.to_datetime(dcol).to_numpy(dtype="datetime64[D]")
    di = (d - s).astype(np.int64)
    qty = pd.to_numeric(df["qty"], errors="coerce").to_numpy(dtype=np.float64)
    inr = (di >= 0) & (di < nd)
    keep = inr & np.isfinite(qty)
    missing = int((inr & ~np.isfinite(qty)).sum())
    if not keep.any():
        return SeriesMatrix(dates, [], np.zeros((0, nd), dtype=np.float32), missing)
    fc_c, fc_u = pd.factorize(df["fc_code"].to_numpy()[keep], sort=True)
    sku_c, sku_u = pd.factorize(df["sku_code"].to_numpy()[keep], sort=True)
    comb = fc_c.astype(np.int64) * len(sku_u) + sku_c
    uniq, inv = np.unique(comb, return_inverse=True)
    n = len(uniq)
    keys = [(str(a), str(b)) for a, b in zip(np.asarray(fc_u)[uniq // len(sku_u)], np.asarray(sku_u)[uniq % len(sku_u)])]
    flat = inv.astype(np.int64) * nd + di[keep]
    q = np.bincount(flat, weights=qty[keep], minlength=n * nd).astype(np.float32).reshape(n, nd)
    return SeriesMatrix(dates, keys, q, missing)


# ------------------------------------------------------------------ 2 baseline
def _base_days(M: SeriesMatrix, S, excluded, p: Params) -> np.ndarray:
    """Base-period days of S inside the matrix (days before M.dates[0] dropped, never read as 0), excluded removed."""
    if p.base_to + p.anchor_shift < 1 or p.base_from < p.base_to:
        raise ValueError("the base period must end before S (base_to + anchor_shift >= 1, base_from >= base_to)")
    S = _day(S)
    days = np.arange(S - _td(p.base_from + p.anchor_shift), S - _td(p.base_to + p.anchor_shift - 1),
                     dtype="datetime64[D]")
    days = days[(days >= M.dates[0]) & (days <= M.dates[-1]) & (days < S)]
    if excluded is not None and len(excluded):
        days = days[~np.isin(days, np.asarray(excluded, dtype="datetime64[D]"))]
    return days


def _base_window(M, S, excluded, p):
    days = _base_days(M, S, excluded, p)
    return days, M.q[:, (days - M.dates[0]).astype(np.int64)]


def baseline(M: SeriesMatrix, S, excluded_days, p: Params | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(base [n_series, 7] by weekday Monday = 0, active [n_series]); see the module docstring (2)."""
    p = p or Params()
    days, W = _base_window(M, S, excluded_days, p)
    wd = _weekday(days)
    base = np.full((len(M.keys), 7), np.nan)
    stat = np.median if p.base_stat == "median" else np.mean
    for w in range(7):
        cols = np.nonzero(wd == w)[0]
        if len(cols) >= p.min_base_values:
            base[:, w] = stat(W[:, cols].astype(np.float64), axis=1)
    active = (W > 0).sum(axis=1) >= p.active_min_days
    return base, active


def base_total(M: SeriesMatrix, S, excluded_days, p: Params | None = None) -> np.ndarray:
    """Total qty of each series over the base-period days (the ABC ranking)."""
    _days, W = _base_window(M, S, excluded_days, p or Params())
    return W.astype(np.float64).sum(axis=1)


def abc_classes(total, mask=None, p: Params | None = None) -> np.ndarray:
    """Pareto over the masked series: A up to and including the one reaching abc_a of the total, B up to abc_b, C the
    rest (and every series with no qty or outside the mask)."""
    p = p or Params()
    t = np.clip(np.nan_to_num(np.asarray(total, dtype=np.float64)), 0, None)
    if mask is not None:
        t = np.where(mask, t, 0.0)
    out = np.full(len(t), "C", dtype=object)
    tot = t.sum()
    if tot > 0:
        order = np.argsort(-t, kind="stable")
        ts = t[order]
        before = (np.cumsum(ts) - ts) / tot
        cls = np.where(before < p.abc_a, "A", np.where(before < p.abc_b, "B", "C")).astype(object)
        cls[ts <= 0] = "C"
        out[order] = cls
    return out


# ------------------------------------------------------------------ 3 observe
def observe(M: SeriesMatrix, S, L: int, kmin: int, kmax: int, base: np.ndarray, active: np.ndarray, *, abc=None,
            base_qty=None, holiday_type: str = "", year: int | None = None, p: Params | None = None) -> Observation:
    """actual / expect for k in kmin..kmax (days outside the matrix are dropped). abc: given, else from base_qty
    (base_total), else from the row sum of base (weekly sum of the base)."""
    S = _day(S)
    k = np.arange(int(kmin), int(kmax) + 1)
    days = S + k.astype("timedelta64[D]")
    inside = (days >= M.dates[0]) & (days <= M.dates[-1])
    k, days = k[inside], days[inside]
    actual = M.q[:, (days - M.dates[0]).astype(np.int64)].astype(np.float64)
    expect = base[:, _weekday(days)] if len(days) else np.zeros((len(M.keys), 0))
    valid = np.asarray(active, dtype=bool)[:, None] & np.isfinite(expect)
    if abc is None:
        tot = base_qty if base_qty is not None else np.nansum(base, axis=1)
        abc = abc_classes(tot, np.asarray(active, dtype=bool) & np.isfinite(base).any(axis=1), p)
    yr = int(str(S)[:4]) if year is None else int(year)
    return Observation(holiday_type, yr, S, int(L), k, actual, expect, valid, np.asarray(active, dtype=bool), M.fc,
                       M.sku, np.asarray(abc, dtype=object))


def observe_holiday(M: SeriesMatrix, holiday_type: str, S, L: int, excluded, p: Params | None = None,
                    year: int | None = None, anchor=None) -> Observation:
    """baseline + base_total + observe over k_range(L) for one calendar holiday. anchor (calendar anchor_date, None =
    none): the observation is then re-anchored (reanchor); the base period and the observed days stay those of S."""
    p = p or Params()
    base, active = baseline(M, S, excluded, p)
    kmin, kmax = k_range(L, p)
    o = observe(M, S, L, kmin, kmax, base, active, base_qty=base_total(M, S, excluded, p),
                holiday_type=holiday_type, year=year, p=p)
    return o if anchor is None else reanchor(o, anchor)


def reanchor(o: Observation, anchor) -> Observation:
    """The observation with k counted from `anchor` (a day of the break S .. S + L - 1): off = anchor - S, k := k - off,
    start := anchor, length := max(1, L - off), shift += off. The same cells (actual / expect / valid, the base of S, the
    year); only the labels move, so k runs from -k_before - off to L - 1 + k_after - off. learn_type reads the base
    period of each observation at its own shift (_level_ln, base_check). off = 0 gives the same numbers as no anchor."""
    a = _day(anchor)
    off = int((a - o.start).astype(np.int64))
    if off < 0 or off > o.length - 1:
        raise ValueError(f"anchor {a} outside the holiday {o.start} .. {o.start + _td(o.length - 1)}")
    return Observation(o.holiday_type, o.year, a, max(1, o.length - off), o.k - off, o.actual, o.expect, o.valid,
                       o.active, o.fc, o.sku, o.abc, o.shift + off)


# ------------------------------------------------------------------ 4 group factors
def _ratio(Q, B):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(B > 0, Q / np.where(B > 0, B, 1.0), np.nan)


def _shrink(Q, B, parent, kappa):
    if np.isinf(kappa):
        return np.broadcast_to(parent, np.shape(Q)).astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        den = B + kappa
        return np.where(den > 0, (Q + kappa * parent) / np.where(den > 0, den, 1.0), np.nan)


def _abc_index(abc) -> np.ndarray:
    a = np.asarray(abc, dtype=object)
    return np.where(a == "A", 0, np.where(a == "B", 1, 2))


def _measure(o: Observation, p: Params) -> dict:
    """Measured group factors of one observation (all levels, every observed k)."""
    v = o.valid
    a = np.where(v, o.actual, 0.0)
    b = np.where(v, o.expect, 0.0)
    c = v.astype(np.float64)
    nk = len(o.k)
    fc_u, fc_g = np.unique(o.fc.astype(str), return_inverse=True)
    abc_g = _abc_index(o.abc)
    G = len(fc_u)

    def sums(gid, ng):
        out = []
        for x in (a, b, c):
            s = np.zeros((ng, nk))
            np.add.at(s, gid, x)
            out.append(s)
        return out

    Qa, Ba, Na = a.sum(0), b.sum(0), c.sum(0)
    f_all = _ratio(Qa, Ba)
    Qf, Bf, Nf = sums(fc_g, G)
    f_fc = _shrink(Qf, Bf, f_all[None, :], p.kappa_group)
    Qb, Bb, Nb = sums(abc_g, 3)
    f_abc = _shrink(Qb, Bb, f_all[None, :], p.kappa_group)
    g4 = fc_g * 3 + abc_g
    Q4, B4, N4 = sums(g4, G * 3)
    parent = np.sqrt(np.clip(f_fc[np.repeat(np.arange(G), 3)] * f_abc[np.tile(np.arange(3), G)], 0, None))
    f4 = _shrink(Q4, B4, parent, p.kappa_group)

    def long(level, fc_ids, abcs, F, B, N):
        seen = N.sum(axis=1) > 0
        F, B, N = F[seen], B[seen], N[seen]
        ng = F.shape[0]
        return pd.DataFrame({"level": level, "fc_id": np.repeat(np.asarray(fc_ids, dtype=object)[seen], nk),
                             "abc": np.repeat(np.asarray(abcs, dtype=object)[seen], nk),
                             "rel_day": np.tile(o.k, ng), "f": F.ravel(), "B": B.ravel(), "N": N.ravel()})

    none_g = np.array([None] * G, dtype=object)
    frame = pd.concat([
        long("ALL", [None], [None], f_all[None, :], Ba[None, :], Na[None, :]),
        long("FC", fc_u.astype(object), none_g, f_fc, Bf, Nf),
        long("ABC", [None] * 3, list(ABC), f_abc, Bb, Nb),
        long("FC_ABC", np.repeat(fc_u, 3).astype(object), np.tile(np.array(ABC, dtype=object), G), f4, B4, N4),
    ], ignore_index=True)
    return {"f_all": f_all, "f4": f4, "g4": g4, "frame": frame}


def _qualify(Gm: np.ndarray, thr: float) -> np.ndarray:
    """k qualifies when ln f_ALL is finite, |.| > thr in every year and has the same sign in every year."""
    fin = np.isfinite(Gm).all(axis=0)
    Gz = np.where(np.isfinite(Gm), Gm, 0.0)
    big = (np.abs(Gz) > thr).all(axis=0)
    same = (np.sign(Gz) == np.sign(Gz[0])).all(axis=0)
    return fin & big & same


def _find_window(kk: np.ndarray, q: np.ndarray, seed_len: int, gap: int) -> tuple | None:
    pos = {int(k): i for i, k in enumerate(kk)}
    members = [k for k in range(0, seed_len) if k in pos and q[pos[k]]]
    for start, step in ((-1, -1), (seed_len, 1)):
        k, miss = start, 0
        while k in pos:
            if q[pos[k]]:
                members.append(k)
                miss = 0
            else:
                miss += 1
                if miss > gap:
                    break
            k += step
    return (min(members), max(members)) if members else None


# ------------------------------------------------------------------ 5 SKU multipliers
def _multiplier(Q, E, R, p: Params):
    """(m, own): m = (Q + kappa_sku) / (E + kappa_sku) clamped to [1 / m_cap, m_cap] where own (R >= b_min and m
    finite), else 1."""
    if not p.m_cap >= 1.0:
        raise ValueError("m_cap must be >= 1")
    if np.isinf(p.kappa_sku):
        m = np.ones(len(Q))
    else:
        with np.errstate(divide="ignore", invalid="ignore"):
            m = (Q + p.kappa_sku) / (E + p.kappa_sku)
    own = (R >= p.b_min) & np.isfinite(m)
    return np.where(own, np.clip(m, 1.0 / p.m_cap, p.m_cap), 1.0), own


def _sku_sums(o: Observation, meas: dict, win: tuple | None) -> pd.DataFrame:
    cols = ["fc_id", "sku_id", "phase", "Q", "E", "R"]
    if win is None or not len(o.k):
        return pd.DataFrame(columns=cols)
    ph = _phase(o.k, o.length)
    inwin = (o.k >= win[0]) & (o.k <= win[1])
    F4 = meas["f4"][meas["g4"]]
    ok = o.valid & np.isfinite(F4) & inwin[None, :]
    frames = []
    for j, name in enumerate(PHASES):
        sel = ok & (ph == j)[None, :]
        has = sel.any(axis=1)
        if not has.any():
            continue
        frames.append(pd.DataFrame({
            "fc_id": o.fc[has], "sku_id": o.sku[has], "phase": name,
            "Q": np.where(sel, o.actual, 0.0).sum(axis=1)[has],
            "E": np.where(sel, o.expect * F4, 0.0).sum(axis=1)[has],
            "R": np.where(sel, o.expect, 0.0).sum(axis=1)[has]}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=cols)


# ------------------------------------------------------------------ 6 learn
def _confidence(agg: pd.DataFrame, p: Params) -> np.ndarray:
    mean = agg["mean"].to_numpy()
    spread = (agg["hi"] - agg["lo"]).to_numpy()
    ny = agg["n_years"].to_numpy()
    out = np.where(np.abs(spread) < 0.5 * np.abs(mean), HIGH, MEDIUM).astype(object)
    out[(out == HIGH) & (agg["n_series"].to_numpy() < p.cao_min_series)] = MEDIUM
    out[spread > np.abs(mean)] = NOT_REPEATED
    out[ny == 1] = ONE_YEAR
    out[ny == 0] = NO_DATA
    return out


def _level_ln(long: pd.DataFrame, p: Params, shifts=None) -> np.ndarray:
    """ln of the level of each (obs, level, fc, abc) group over its base period k in [-(base_from+shift),
    -(base_to+shift)] (shift = anchor_shift + the observation's own shift, shifts[obs]), weighted by base units: the
    baseline is a weekday MEDIAN, the actual a mean (and growth), so f > 1 even on plain days (measured 1.15 for ALL,
    1.8 for class C in 2026). The level is 0 (f = 1) when the group has no base-period value."""
    sh = 0 if shifts is None else np.asarray(shifts, dtype=np.int64)[long["obs"].to_numpy(dtype=np.int64)]
    lo, hi = -(p.base_from + p.anchor_shift + sh), -(p.base_to + p.anchor_shift + sh)
    keys = ["obs", "level", "fc_id", "abc"]
    rd = long["rel_day"].to_numpy()
    sel = pd.Series((rd >= lo) & (rd <= hi), index=long.index) & long["lnf"].notna() & (long["B"] > 0)
    b = long.loc[sel, keys + ["lnf", "B"]].copy()
    if not len(b):
        return np.zeros(len(long))
    b["wl"] = b["lnf"] * b["B"]
    agg = b.groupby(keys, dropna=False, sort=False).agg(wl=("wl", "sum"), w=("B", "sum")).reset_index()
    agg["lvl"] = agg["wl"] / agg["w"]
    mg = long[keys].merge(agg[keys + ["lvl"]], how="left", on=keys)
    return np.nan_to_num(mg["lvl"].to_numpy(dtype=np.float64), nan=0.0)


BASE_DETAIL_MIN_DAYS = 8        # 1.4.20: fewer base days than this -> base_check_detail of the year is None


def _base_detail(o: Observation, f_all: np.ndarray, sel: np.ndarray, p: Params) -> dict | None:
    """1.4.20 (diagnostics only, nothing learned reads it): what the base check of one year saw, on the same days `sel`:
    the largest |ln f_ALL| (= base_check) and its day, the level exp(median ln f), the linear trend of ln f over k (OLS)
    across base_from - base_to days as a %, and the largest |residual| once that line is removed. numpy only; None
    below BASE_DETAIL_MIN_DAYS days or when the days do not spread over k."""
    if int(sel.sum()) < BASE_DETAIL_MIN_DAYS:
        return None
    x = o.k[sel].astype(np.float64)
    y = np.log(f_all[sel])                  # as base_check (same dtype), so max_abs_ln == base_check of the year
    big = float(np.abs(y).max())
    y = y.astype(np.float64)
    xc = x - x.mean()
    sxx = float((xc * xc).sum())
    if not sxx > 0:
        return None
    slope = float((xc * (y - y.mean())).sum()) / sxx
    resid = y - (y.mean() + slope * xc)
    i = int(np.argmax(np.abs(y)))
    with np.errstate(over="ignore", invalid="ignore"):
        drift = float((np.exp(slope * (p.base_from - p.base_to)) - 1.0) * 100.0)
    out = {"max_abs_ln": big, "max_day": str(o.start + _td(x[i])), "max_k": int(x[i]),
           "level_f": float(np.exp(np.median(y))), "drift_pct": drift,
           "detrended_max": float(np.abs(resid).max()), "n_days": int(len(y)), "thr": float(p.base_check_thr)}
    # a number that is not finite (e.g. drift_pct overflowing on a steep trend) is stored as None, never as "inf"
    return {k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in out.items()}


def learn_type(observations: list, p: Params | None = None) -> LearnedType:
    """Learn one holiday type from its observations (one per learned year); see the module docstring (4-6)."""
    p = p or Params()
    if not observations:
        raise ValueError("no observation")
    obs = sorted(observations, key=lambda o: o.start)
    htype = obs[0].holiday_type
    if any(o.holiday_type != htype for o in obs):
        raise ValueError("observations of different holiday types")
    meas = [_measure(o, p) for o in obs]
    long = pd.concat([m["frame"].assign(obs=i) for i, m in enumerate(meas)], ignore_index=True)
    long["lnf"] = np.where(np.isfinite(long["f"]), np.log(np.clip(long["f"].to_numpy(), LOG_FLOOR, None)), np.nan)
    if p.level_norm:
        long["_lvl"] = _level_ln(long, p, [o.shift for o in obs])
        long["lnf"] = long["lnf"] - long["_lvl"]
        # the SKU multipliers stay measured against the RAW FC x ABC factor: m is only the SKU's deviation from
        # its group (it absorbs the SKU's own level), the group level is removed from the group factor alone

    # window from ln f_ALL of every year
    al = long[long["level"] == "ALL"]
    kk = np.sort(al["rel_day"].unique())
    Gm = np.full((len(obs), len(kk)), np.nan)
    Gm[al["obs"].to_numpy(), np.searchsorted(kk, al["rel_day"].to_numpy())] = al["lnf"].to_numpy()
    win = _find_window(kk, _qualify(Gm, p.window_thr), max(o.length for o in obs), p.window_gap) if len(kk) else None

    # group factors over the years
    keys = ["level", "fc_id", "abc", "rel_day"]
    agg = long.groupby(keys, dropna=False, sort=False).agg(
        n_years=("lnf", "count"), mean=("lnf", "mean"), lo=("lnf", "min"), hi=("lnf", "max"),
        base_units=("B", "sum"), n_series=("N", "min")).reset_index()
    agg["confidence"] = _confidence(agg, p)
    agg["factor"] = np.exp(agg["mean"].to_numpy())
    rd = agg["rel_day"].to_numpy()
    agg["in_window"] = (rd >= win[0]) & (rd <= win[1]) if win else np.zeros(len(agg), dtype=bool)
    use = agg["in_window"].to_numpy() & ~agg["confidence"].isin(NOT_APPLIED).to_numpy()
    agg["applied_factor"] = np.where(use, agg["factor"].to_numpy(), 1.0)
    agg["n_series"] = agg["n_series"].astype(np.int64)
    agg["n_years"] = agg["n_years"].astype(np.int64)
    agg["holiday_type"] = htype
    agg["_lv"] = agg["level"].map({lv: i for i, lv in enumerate(LEVELS)})
    gf = agg.sort_values(["_lv", "fc_id", "abc", "rel_day"], na_position="first", kind="stable")[GROUP_COLS] \
        .reset_index(drop=True)

    # SKU multipliers pooled over the years (window days only)
    per = [_sku_sums(o, m, win).assign(obs=i) for i, (o, m) in enumerate(zip(obs, meas))]
    sk = pd.concat(per, ignore_index=True)
    if len(sk):
        pooled = sk.groupby(["fc_id", "sku_id", "phase"], sort=True)[["Q", "E", "R"]].sum().reset_index()
        m, own = _multiplier(pooled["Q"].to_numpy(float), pooled["E"].to_numpy(float), pooled["R"].to_numpy(float), p)
        sm = pd.DataFrame({"holiday_type": htype, "fc_id": pooled["fc_id"], "sku_id": pooled["sku_id"],
                           "phase": pooled["phase"], "multiplier": m, "base_units": pooled["R"].to_numpy(float),
                           "own_level": own})
    else:
        sm = pd.DataFrame(columns=SKU_COLS)
    sm = sm[SKU_COLS].reset_index(drop=True)

    # participating SKU x FC and their ABC class (latest year first)
    part = pd.concat([pd.DataFrame({"fc_id": o.fc[o.valid.any(axis=1)], "sku_id": o.sku[o.valid.any(axis=1)],
                                    "abc": o.abc[o.valid.any(axis=1)]}) for o in reversed(obs)], ignore_index=True)
    sku_abc = part.drop_duplicates(["fc_id", "sku_id"], keep="first").sort_values(["fc_id", "sku_id"]) \
        .reset_index(drop=True)
    n_part = len(sku_abc)
    n_own = int(sm.loc[sm["own_level"].astype(bool), ["fc_id", "sku_id"]].drop_duplicates().shape[0]) if len(sm) else 0

    # diagnostics
    f_all_by_year = {str(o.year): {int(k): float(f) for k, f in zip(o.k, m["f_all"])} for o, m in zip(obs, meas)}
    corr = {}
    if len(obs) >= 2 and len(sk):
        own_y = {}
        for i in range(len(obs)):
            s = sk[sk["obs"] == i]
            if not len(s):
                continue
            mm, oo = _multiplier(s["Q"].to_numpy(float), s["E"].to_numpy(float), s["R"].to_numpy(float), p)
            own_y[i] = s.assign(m=mm)[oo & (mm > 0)][["fc_id", "sku_id", "phase", "m"]]
        for i in range(len(obs)):
            for j in range(i + 1, len(obs)):
                if i in own_y and j in own_y:
                    jn = own_y[i].merge(own_y[j], on=["fc_id", "sku_id", "phase"])
                    x, y = np.log(jn["m_x"].to_numpy(float)), np.log(jn["m_y"].to_numpy(float))
                    r = float(np.corrcoef(x, y)[0, 1]) if len(jn) >= 3 and x.std() > 0 and y.std() > 0 else None
                    corr[f"{obs[i].year}-{obs[j].year}"] = {"n": int(len(jn)), "pearson_ln_m": r}
    base_check, base_detail = {}, {}
    for o, m in zip(obs, meas):
        lo_k, hi_k = -(p.base_from + p.anchor_shift + o.shift), -(p.base_to + p.anchor_shift + o.shift)
        sel = (o.k >= lo_k) & (o.k <= hi_k) & np.isfinite(m["f_all"]) & (m["f_all"] > 0)
        base_check[str(o.year)] = float(np.abs(np.log(m["f_all"][sel])).max()) if sel.any() else None
        base_detail[str(o.year)] = _base_detail(o, m["f_all"], sel, p)
    diag = {"window": list(win) if win else None, "n_sku_participating": n_part, "n_sku_own": n_own,
            "n_sku_group": n_part - n_own, "f_all_by_year": f_all_by_year, "sku_log_corr": corr,
            "base_check": base_check,
            "base_check_warning": [y for y, v in base_check.items() if v is not None and v > p.base_check_thr],
            "base_check_detail": base_detail,
            "n_series_valid_by_year": {str(o.year): int(o.valid.any(axis=1).sum()) for o in obs}}
    if any(o.shift for o in obs):   # the frame of k (anchor days); absent = every k counted from date_from (1.4.17)
        diag["frame"] = [[str(o.start - _td(o.shift)), str(o.start + _td(o.length - 1)),
                          str(o.start) if o.shift else None] for o in obs]
    return LearnedType(htype, p, win, gf, sm, sku_abc, max(o.last_day for o in obs), [o.year for o in obs], diag)


# ------------------------------------------------------------------ 7 apply
def _lookup(learned: LearnedType, fc, sku, abc, k, phase) -> np.ndarray:
    """f_sku(k) for in-window cells: applied FC_ABC factor (fallback FC, then ALL when the group is unknown) x the SKU
    multiplier of the phase; 1 where the group factor is not applied (KHONG_LAP_LAI / no data)."""
    n = len(k)
    if not n:
        return np.ones(0)
    gf = learned.group_factors.assign(
        _ok=(learned.group_factors["in_window"].astype(bool)
             & ~learned.group_factors["confidence"].isin(NOT_APPLIED)).astype(np.float64))
    q = pd.DataFrame({"fc_id": np.asarray(fc, dtype=object), "abc": np.asarray(abc, dtype=object),
                      "rel_day": np.asarray(k, dtype=np.int64), "sku_id": np.asarray(sku, dtype=object),
                      "phase": np.asarray(PHASES, dtype=object)[np.asarray(phase)]})
    f = np.full(n, np.nan)
    ok = np.zeros(n, dtype=bool)
    for level, keys in (("FC_ABC", ["fc_id", "abc", "rel_day"]), ("FC", ["fc_id", "rel_day"]), ("ALL", ["rel_day"])):
        sub = gf.loc[gf["level"] == level, keys + ["applied_factor", "_ok"]]
        mg = q[keys].merge(sub, how="left", on=keys)
        val = mg["applied_factor"].to_numpy(dtype=np.float64)
        fill = np.isnan(f) & ~np.isnan(val)
        f[fill] = val[fill]
        ok[fill] = mg["_ok"].to_numpy(dtype=np.float64)[fill] > 0.5
    sm = learned.sku_multipliers
    mult = np.ones(n)
    if len(sm):
        mg = q[["fc_id", "sku_id", "phase"]].merge(sm[["fc_id", "sku_id", "phase", "multiplier"]], how="left",
                                                   on=["fc_id", "sku_id", "phase"])
        mv = mg["multiplier"].to_numpy(dtype=np.float64)
        mult = np.where(np.isnan(mv), 1.0, mv)
    return np.where(ok & np.isfinite(f), f * mult, 1.0)


def factor_matrix(learned: LearnedType, fc, sku, abc, k, length: int) -> np.ndarray:
    """[n_series, nk] he_so_le of every series at relative days k of a holiday of length `length` (1 outside the
    window)."""
    fc, sku, abc, k = (np.asarray(x) for x in (fc, sku, abc, k))
    out = np.ones((len(fc), len(k)))
    if learned.window is None or not len(k) or not len(fc):
        return out
    cols = np.nonzero((k >= learned.window[0]) & (k <= learned.window[1]))[0]
    if not len(cols):
        return out
    kk = np.tile(k[cols], len(fc))
    vals = _lookup(learned, np.repeat(fc, len(cols)), np.repeat(sku, len(cols)), np.repeat(abc, len(cols)), kk,
                   _phase(kk, length))
    out[:, cols] = vals.reshape(len(fc), len(cols))
    return out


def learned_factor_fn(learned: LearnedType):
    """factor_fn for evaluate(): the learned f_sku(k) of every series of the observation."""
    return lambda o: factor_matrix(learned, o.fc, o.sku, o.abc, o.k, o.length)


def apply_factors(learned: LearnedType, targets: pd.DataFrame, calendar_rows, today) -> pd.DataFrame:
    """targets (target_date, fc_code, sku_code, raw_value[, abc]) + k, he_so_le, raw_value_le, in_window.

    A target day gets a factor when it falls in the window of a calendar row of the same holiday type whose start S is
    after the last day learned and whose window has not ended before `today`; two such rows -> the nearer holiday
    (distance to its days, then |k|). he_so_le is exactly 1.0 outside a window; raw_value NaN stays NaN; nothing is
    rounded here (forecast_used rounding stays with the export). abc: the column when given, else the learned class
    of the SKU x FC (unknown -> the FC level). calendar_rows (type, S, L) in the frame the factors were learned in:
    a row with an anchor day gives S = anchor, L = date_to - anchor + 1 (store.calendar_tuples(rows, anchored=True)),
    so k, the distance and the phase are counted from the anchor; a row without one is (date_from, length) as before."""
    out = targets.copy()
    n = len(out)
    td = pd.to_datetime(out["target_date"]).to_numpy(dtype="datetime64[D]")
    k = np.full(n, np.nan)
    Ls = np.zeros(n, dtype=np.int64)
    best = np.full(n, np.inf)
    if learned.window is not None and n:
        wlo, whi = learned.window
        today = _day(today)
        rows = sorted((_day(s), int(ln)) for t, s, ln in calendar_rows if t == learned.holiday_type)
        for S, ln in rows:
            if S <= learned.last_data_day or S + _td(whi) < today:
                continue
            kr = (td - S).astype(np.int64)
            inw = (kr >= wlo) & (kr <= whi)
            dist = np.maximum(0, np.maximum(-kr, kr - (ln - 1))).astype(np.float64)
            score = dist + np.abs(kr) * 1e-6
            take = inw & (score < best)
            k[take], Ls[take], best[take] = kr[take], ln, score[take]
    in_window = ~np.isnan(k)
    he = np.ones(n)
    if in_window.any():
        idx = np.nonzero(in_window)[0]
        fc = out["fc_code"].to_numpy(dtype=object)[idx]
        sku = out["sku_code"].to_numpy(dtype=object)[idx]
        if "abc" in out.columns:
            abc = out["abc"].to_numpy(dtype=object)[idx]
        else:
            mg = pd.DataFrame({"fc_id": fc, "sku_id": sku}).merge(learned.sku_abc, how="left", on=["fc_id", "sku_id"])
            abc = mg["abc"].to_numpy(dtype=object)
        ki = k[idx].astype(np.int64)
        he[idx] = _lookup(learned, fc, sku, abc, ki, _phase(ki, Ls[idx]))
    raw = pd.to_numeric(out["raw_value"], errors="coerce").to_numpy(dtype=np.float64)
    out["k"] = pd.array(np.where(in_window, k, np.nan), dtype="Float64").astype("Int64")
    out["he_so_le"] = he
    out["raw_value_le"] = raw * he
    out["in_window"] = in_window
    return out


# ------------------------------------------------------------------ 8 evaluate
def evaluate(M: SeriesMatrix, S, L: int, base, active, factor_fn=None, kmin: int | None = None,
             kmax: int | None = None, *, abc=None, base_qty=None, p: Params | None = None) -> pd.DataFrame:
    """Per k: n_cells, actual, forecast_A (= the base), forecast_B (= A x factor_fn(observation)), abs_err, WAPE =
    sum |forecast - actual| / sum actual, bias = sum (forecast - actual) / sum actual, n_dung / dung = share of the
    cells classified DUNG by accuracy_report.classify_cells(roundup(forecast), actual, abc). factor_fn(o) returns
    [n_series, nk] or [nk] (None = 1, B = A)."""
    from ..ml.accuracy_report import CATEGORIES, classify_cells
    p = p or Params()
    dk = k_range(L, p)
    o = observe(M, S, L, dk[0] if kmin is None else kmin, dk[1] if kmax is None else kmax, base, active, abc=abc,
                base_qty=base_qty, p=p)
    F = np.ones_like(o.actual) if factor_fn is None else \
        np.broadcast_to(np.asarray(factor_fn(o), dtype=np.float64), o.actual.shape)
    v = o.valid
    act = np.where(v, o.actual, 0.0)
    fa = np.where(v, o.expect, 0.0)
    fb = np.where(v, o.expect * F, 0.0)
    nk = len(o.k)
    ri, ci = np.nonzero(v)
    dung = CATEGORIES[0]
    nd = {}
    for name, fc_ in (("A", fa), ("B", fb)):
        cat = classify_cells(_roundup(fc_[ri, ci]), act[ri, ci], o.abc[ri]) if len(ri) else np.array([], dtype=object)
        nd[name] = np.bincount(ci, weights=(cat == dung).astype(np.float64), minlength=nk)
    n_cells = v.sum(axis=0)
    sa = act.sum(axis=0)
    res = {"k": o.k, "n_cells": n_cells, "actual": sa, "forecast_A": fa.sum(axis=0), "forecast_B": fb.sum(axis=0),
           "abs_err_A": np.abs(fa - act).sum(axis=0), "abs_err_B": np.abs(fb - act).sum(axis=0)}
    with np.errstate(divide="ignore", invalid="ignore"):
        for name in ("A", "B"):
            res[f"WAPE_{name}"] = np.where(sa > 0, res[f"abs_err_{name}"] / np.where(sa > 0, sa, 1), np.nan)
            res[f"bias_{name}"] = np.where(sa > 0, (res[f"forecast_{name}"] - sa) / np.where(sa > 0, sa, 1), np.nan)
            res[f"n_dung_{name}"] = nd[name].astype(np.int64)
            res[f"dung_{name}"] = np.where(n_cells > 0, nd[name] / np.where(n_cells > 0, n_cells, 1), np.nan)
    return pd.DataFrame(res)
