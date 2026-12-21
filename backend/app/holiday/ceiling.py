"""Holiday effect (1.4.18): the AUTOMATIC ceiling of the increasing part of a learned factor (holiday_effect.max_increase).

Rule (research reports\\le-tet\\KET_QUA_TRAN_TU_DONG_20261221.md, owner request A1 21/12/2026): Q85 = the 85th percentile
of the learned factors f > 1 of every SKU x FC x relative day cell of the holiday window of one learned type (learn.factor_matrix
over the SKU x FC of its sku_abc). Then
    n_years == 1   cap = 1 + ONE_YEAR_SHARE x (Q85 - 1)        (one year: shrunk toward 1)
    n_years >= 2   cap = Q85
    cap = clamp(cap, FLOOR, hard)                              (hard = holiday_effect.max_increase_hard, default 2.0)
No factor above 1 (or no cell) -> cap = FLOOR. The rule uses only what the learning run knows (its own factors and years).

The value is computed after EVERY learning run (manual or automatic) and stored in summary_json["ceiling"] of the run
(for_run); which ceiling is USED is decided when the factors are applied (adjust.load / Holiday): mode "fixed" = the
setting max_increase for every type (the behaviour of 1.4.17), mode "auto" = the stored value of the type, never above the
current max_increase_hard; a run stored without one (1.4.17) or a type without one uses max_increase."""
from __future__ import annotations

import math

import numpy as np

from . import learn as hl

FLOOR = 1.5                 # = the default max_increase of 1.4.17: the auto ceiling is never below it
QUANTILE = 85
ONE_YEAR_SHARE = 0.8
MODE_AUTO, MODE_FIXED = "auto", "fixed"


def quantile_gt1(factors) -> tuple[float | None, int]:
    """(Q85 of the finite factors > 1, number of such factors); (None, 0) without one."""
    a = np.asarray(factors if factors is not None else [], dtype=np.float64).ravel()
    a = a[np.isfinite(a) & (a > 1.0)]
    if not len(a):
        return None, 0
    return float(np.percentile(a, QUANTILE)), int(len(a))


def auto_ceiling(factors=None, n_years: int = 1, floor: float = FLOOR, hard: float = 2.0, *,
                 q85: float | None = None) -> tuple[float, str, str]:
    """(ceiling, reason vi, reason en) of the module rule. factors: the learned factors of the cells (only those > 1
    count); q85 given instead = the 85th percentile already known. hard below floor -> hard wins (never above hard)."""
    if q85 is None:
        q85, _n = quantile_gt1(factors)
    floor, hard = float(floor), float(hard)
    if q85 is None or not math.isfinite(q85):
        v = min(floor, hard)
        return (v, f"Không có hệ số học nào lớn hơn 1: trần = mức sàn {v:g}.",
                f"No learned factor above 1: ceiling = the floor {v:g}.")
    if int(n_years) <= 1:
        raw = 1 + ONE_YEAR_SHARE * (q85 - 1)
        how_vi, how_en = (f"1 năm dữ liệu: 1 + {ONE_YEAR_SHARE:g} x (Q85 {q85:.3f} - 1) = {raw:.3f}",
                          f"1 year of data: 1 + {ONE_YEAR_SHARE:g} x (Q85 {q85:.3f} - 1) = {raw:.3f}")
    else:
        raw = q85
        how_vi, how_en = (f"{int(n_years)} năm dữ liệu: Q85 = {raw:.3f}", f"{int(n_years)} years of data: Q85 = {raw:.3f}")
    v = round(min(max(raw, floor), hard), 4)
    clamp_vi = clamp_en = ""
    if raw < floor:
        clamp_vi, clamp_en = f"; thấp hơn sàn {floor:g} nên lấy {v:g}", f"; below the floor {floor:g}, so {v:g}"
    elif raw > hard:
        clamp_vi, clamp_en = f"; cao hơn trần cứng {hard:g} nên lấy {v:g}", f"; above the hard ceiling {hard:g}, so {v:g}"
    return v, how_vi + clamp_vi + ".", how_en + clamp_en + "."


def cell_factors(lt: hl.LearnedType, length: int) -> np.ndarray:
    """The learned factors of every SKU x FC (sku_abc) x relative day of the window of one learned type (holiday of
    `length` days); empty without a window or without SKU x FC."""
    if lt.window is None or not len(lt.sku_abc):
        return np.zeros(0)
    k = np.arange(int(lt.window[0]), int(lt.window[1]) + 1)
    ab = lt.sku_abc
    return hl.factor_matrix(lt, ab["fc_id"].to_numpy(dtype=object), ab["sku_id"].to_numpy(dtype=object),
                            ab["abc"].to_numpy(dtype=object), k, max(1, int(length))).ravel()


def for_run(learned: list, lengths: dict, hard: float, mode: str) -> dict:
    """summary_json["ceiling"] of a learning run: {"mode" (the setting at learn time, for the record), "hard", "floor",
    "rule", "types": {type: {value, reason_vi, reason_en, q85, n_cells_gt1, n_years}}}. lengths: {type: days of the
    holiday used for the phase of the cells (the latest learned period)}."""
    out = {"mode": mode, "hard": float(hard), "floor": FLOOR, "quantile": QUANTILE, "one_year_share": ONE_YEAR_SHARE,
           "types": {}}
    for lt in learned:
        f = cell_factors(lt, lengths.get(lt.holiday_type, 1))
        q, n = quantile_gt1(f)
        v, vi, en = auto_ceiling(n_years=len(lt.years), floor=FLOOR, hard=hard, q85=q)
        out["types"][lt.holiday_type] = {"value": v, "reason_vi": vi, "reason_en": en,
                                         "q85": None if q is None else round(q, 4), "n_cells_gt1": n,
                                         "n_years": len(lt.years)}
    return out


def applied_types(stored: dict | None) -> set:
    """B-5: the types whose OWN computed ceiling a run applies: every type of a run without "applies_to" (manual runs and
    runs stored before B-5), else "applies_to" (an AUTO run: only the types its safety gate compared day by day; the
    other types keep the ceiling in use before it, "carried"); no stored ceiling -> none."""
    if not isinstance(stored, dict):
        return set()
    types = set((stored.get("types") or {}))
    return types if "applies_to" not in stored else types & set(stored.get("applies_to") or [])


def effective(stored: dict | None, st) -> tuple[float, dict]:
    """(default ceiling, {type: ceiling}) to apply with the settings st (HolidayEffectSettings) and the stored
    summary_json["ceiling"] of the learning run in use: fixed mode or nothing stored -> (max_increase, {}). B-5: a type
    outside applied_types uses its "carried" value (the ceiling in use when the run was gated), else max_increase."""
    base = float(st.max_increase)
    if getattr(st, "max_increase_mode", MODE_FIXED) != MODE_AUTO or not isinstance(stored, dict):
        return base, {}
    return base, per_type(stored, float(getattr(st, "max_increase_hard", base)))


def per_type(stored: dict | None, hard: float | None = None) -> dict:
    """{type: ceiling} a stored summary_json["ceiling"] gives in mode auto (own value of applied_types, else "carried"),
    capped at `hard` when given. B-6: the gate reads it whatever the mode, for the "carried" of the next run."""
    if not isinstance(stored, dict):
        return {}
    own = applied_types(stored)
    carried = stored.get("carried") or {}
    per = {}
    for t, d in (stored.get("types") or {}).items():
        try:
            v = float(d["value"] if t in own else carried[t])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(v) and v >= 1:
            per[t] = v if hard is None else min(v, hard)
    return per
