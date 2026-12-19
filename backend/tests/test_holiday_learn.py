"""Holiday effect: the pure learning core app.holiday.learn (synthetic data only)."""
import time

import numpy as np
import pandas as pd
import pytest

from app.holiday import learn as hl

S1, S2, L = np.datetime64("2025-01-28"), np.datetime64("2026-02-14"), 5
D0, D1 = np.datetime64("2024-12-01"), np.datetime64("2026-03-31")
CAL = [("TET_AM", S1, L), ("TET_AM", S2, L)]
EFFECT = {-2: 1.5, -1: 1.5, **{k: 0.1 for k in range(L)}, L: 1.3, L + 1: 1.3}
WEEK = np.array([1.0, 1.1, 1.0, 0.9, 1.2, 0.8, 0.5])


def _synth(effects=(EFFECT, EFFECT), n=300, seed=0, sku_extra=None):
    """n series over D0..D1: level x weekday pattern, Poisson noise; effects[i] multiplies around CAL[i]."""
    rng = np.random.default_rng(seed)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    lam = rng.uniform(20, 80, n)[:, None] * WEEK[hl._weekday(dates)][None, :]
    for (_t, s, _l), eff in zip(CAL, effects):
        for k, f in eff.items():
            j = int((s - D0).astype(int)) + k
            lam[:, j] *= f
            if sku_extra is not None:
                lam[sku_extra[0], j] *= sku_extra[1]
    q = rng.poisson(lam).astype(np.float32)
    keys = [(f"F{i % 3}", f"S{i:04d}") for i in range(n)]
    return hl.SeriesMatrix(dates, keys, q)


def _learn(M, p=None, cal=CAL):
    p = p or hl.Params()
    ex = hl.excluded_days(cal, p)
    return hl.learn_type([hl.observe_holiday(M, t, s, n, ex, p) for t, s, n in cal], p), ex


@pytest.fixture(scope="module")
def learned():
    M = _synth()
    lt, _ex = _learn(M)
    return M, lt


def test_build_matrix_sums_fills_zero_and_skips():
    df = pd.DataFrame({"order_date": ["2025-01-02", "2025-01-02", "2025-01-04", "2025-01-03", "2024-12-31",
                                      "2025-01-03"],
                       "fc_code": ["F2", "F2", "F1", "F1", "F1", "F2"],
                       "sku_code": ["B", "B", "A", "A", "A", "B"],
                       "qty": [1.0, 2.0, 5.0, np.nan, 9.0, 4.0], "n_orders": [1, 1, 1, 1, 1, 1]})
    df["date"] = pd.to_datetime(df["order_date"])
    M = hl.build_matrix(df, "2025-01-01", "2025-01-04")
    assert M.keys == [("F1", "A"), ("F2", "B")]
    assert M.q.dtype == np.float32 and M.q.shape == (2, 4)
    assert M.q.tolist() == [[0, 0, 0, 5], [0, 3, 4, 0]]
    assert M.rows_missing_qty == 1
    assert str(M.dates[0]) == "2025-01-01" and len(M.dates) == 4


def test_recovers_window_and_factors(learned):
    _M, lt = learned
    assert lt.window == (-2, L + 1)
    allf = lt.group_factors[lt.group_factors["level"] == "ALL"].set_index("rel_day")
    for k, f in EFFECT.items():
        assert allf.loc[k, "in_window"]
        assert abs(allf.loc[k, "applied_factor"] / f - 1) < 0.10, (k, allf.loc[k, "applied_factor"])
        assert allf.loc[k, "confidence"] in (hl.HIGH, hl.MEDIUM)
    out = allf[~allf["in_window"]]
    assert (out["applied_factor"] == 1.0).all() and out["factor"].notna().all()
    assert set(lt.group_factors["level"]) == set(hl.LEVELS)
    assert list(lt.group_factors.columns) == hl.GROUP_COLS
    assert list(lt.sku_multipliers.columns) == hl.SKU_COLS
    d = lt.diagnostics
    assert d["n_sku_own"] + d["n_sku_group"] == d["n_sku_participating"] == 300
    assert set(d["f_all_by_year"]) == {"2025", "2026"}
    assert "2025-2026" in d["sku_log_corr"]
    assert all(v is not None and v < 0.10 for v in d["base_check"].values()) and d["base_check_warning"] == []
    fca = lt.group_factors[(lt.group_factors["level"] == "FC_ABC") & (lt.group_factors["rel_day"] == 0)]
    assert len(fca) and (abs(fca["applied_factor"] / 0.1 - 1) < 0.2).all()


def test_no_effect_gives_empty_window():
    M = _synth(effects=({}, {}), seed=1)
    lt, _ = _learn(M)
    assert lt.window is None
    assert not lt.group_factors["in_window"].any()
    assert (lt.group_factors["applied_factor"] == 1.0).all()
    assert lt.sku_multipliers.empty
    assert lt.diagnostics["n_sku_own"] == 0 and lt.diagnostics["n_sku_group"] == 300


def test_kappa_sku_and_own_level():
    rng_idx = np.arange(0, 300, 10)
    M = _synth(effects=(EFFECT,), sku_extra=(rng_idx, 2.0), seed=2)
    cal = CAL[:1]
    lt_inf, _ = _learn(M, hl.Params(kappa_sku=np.inf), cal)
    assert len(lt_inf.sku_multipliers) and (lt_inf.sku_multipliers["multiplier"] == 1.0).all()

    p0 = hl.Params(kappa_sku=0.0, level_norm=False)      # the multiplier is measured against the raw group factor
    lt0, ex = _learn(M, p0, cal)
    o = hl.observe_holiday(M, "TET_AM", S1, L, ex, p0)
    gf = lt0.group_factors
    assert (gf["confidence"] == hl.ONE_YEAR).all()
    sm = lt0.sku_multipliers.set_index(["fc_id", "sku_id", "phase"])
    i = 10                                              # a boosted series, DURING phase
    cols = np.nonzero((o.k >= 0) & (o.k < L) & (o.k >= lt0.window[0]) & (o.k <= lt0.window[1]))[0]
    f4 = gf[(gf["level"] == "FC_ABC") & (gf["fc_id"] == o.fc[i]) & (gf["abc"] == o.abc[i])].set_index("rel_day")
    E = sum(o.expect[i, c] * f4.loc[int(o.k[c]), "factor"] for c in cols)
    Q = o.actual[i, cols].sum()
    row = sm.loc[(o.fc[i], o.sku[i], "DURING")]
    assert row["own_level"] and row["multiplier"] == pytest.approx(Q / E, rel=1e-9)
    assert row["multiplier"] > 1.4                      # the x2 boost shows in the raw SKU multiplier
    # own level follows b_min: raise it above every phase total -> no SKU own, multiplier 1
    lt_big, _ = _learn(M, hl.Params(kappa_sku=0.0, b_min=1e9), cal)
    assert not lt_big.sku_multipliers["own_level"].any()
    assert (lt_big.sku_multipliers["multiplier"] == 1.0).all()
    assert (lt_big.sku_multipliers["base_units"] > 0).all()
    assert lt_big.diagnostics["n_sku_own"] == 0
    own = lt0.sku_multipliers["own_level"] == (lt0.sku_multipliers["base_units"] >= p0.b_min)
    assert own.all()


def test_baseline_ignores_excluded_days():
    p = hl.Params()
    M = _synth(effects=({}, {}), seed=3)
    S = S2
    extra = np.datetime64("2026-01-14")                 # inside S-42 .. S-15
    ex = hl.excluded_days([("X", extra, 1)], p)
    base0, act0 = hl.baseline(M, S, ex, p)
    M2 = hl.SeriesMatrix(M.dates, M.keys, M.q.copy())
    for d in ex:
        M2.q[:, int((d - M.dates[0]).astype(int))] *= 50
    base1, act1 = hl.baseline(M2, S, ex, p)
    np.testing.assert_array_equal(base0, base1)
    np.testing.assert_array_equal(act0, act1)
    base2, _ = hl.baseline(M2, S, np.array([], dtype="datetime64[D]"), p)
    assert not np.array_equal(base0, base2)
    # only days before S are read: changing S and later does not change the base
    M3 = hl.SeriesMatrix(M.dates, M.keys, M.q.copy())
    M3.q[:, int((S - M.dates[0]).astype(int)):] = 999
    np.testing.assert_array_equal(hl.baseline(M3, S, ex, p)[0], base0)
    # too few weekday values left -> NaN
    many = np.arange(S - hl._td(42), S - hl._td(20), dtype="datetime64[D]")
    b, _ = hl.baseline(M, S, many, p)
    assert np.isnan(b).all(axis=0).any()


def _flat_frame(first: str, last: str, qty: float = 10.0) -> pd.DataFrame:
    dates = pd.date_range(first, last, freq="D")
    return pd.DataFrame({"order_date": dates.strftime("%Y-%m-%d"), "fc_code": "F1", "sku_code": "A", "qty": qty,
                         "n_orders": 1, "date": dates})


def test_base_days_before_the_matrix_are_dropped_not_zero():
    p = hl.Params()
    S = np.datetime64("2025-01-01")                     # base period 2024-11-20 .. 2024-12-17
    ex = hl.excluded_days([("TET_DL", S, 1)], p)
    df = _flat_frame("2024-11-01", "2025-01-31")
    late = hl.build_matrix(df, "2024-12-01", "2025-01-31")
    assert str(late.dates[0]) == "2024-12-01"           # starts exactly at the given start
    base, _act = hl.baseline(late, S, ex, p)
    # 2024-12-01 .. 12-17 = 17 days: Sunday, Monday, Tuesday 3 values each, Wednesday .. Saturday only 2
    assert base[0, [0, 1, 6]].tolist() == [10.0, 10.0, 10.0]          # not pulled down by days outside the matrix
    assert np.isnan(base[0, [2, 3, 4, 5]]).all()
    early = hl.build_matrix(df, "2024-11-01", "2025-01-31")
    base2, act2 = hl.baseline(early, S, ex, p)
    assert base2[0].tolist() == [10.0] * 7 and act2.all()
    assert hl.base_total(late, S, ex, p)[0] == pytest.approx(170.0)  # 17 in-matrix days only


def test_sku_multiplier_clamped_to_m_cap():
    p = hl.Params(kappa_sku=0.0)
    Q, E, R = np.array([1000.0, 0.0, 50.0, 1.0]), np.array([10.0, 100.0, 50.0, 1.0]), np.array([100.0, 100.0, 50.0, 1.0])
    m, own = hl._multiplier(Q, E, R, p)
    assert p.m_cap == 5.0 and own.tolist() == [True, True, True, False]
    assert m.tolist() == [5.0, 0.2, 1.0, 1.0]                         # 100 -> 5, 0 -> 1/5, inside kept, not own -> 1
    m2, _ = hl._multiplier(Q, E, R, hl.Params(kappa_sku=0.0, m_cap=200.0))
    assert m2[:2].tolist() == [100.0, 0.005]
    with pytest.raises(ValueError):
        hl._multiplier(Q, E, R, hl.Params(m_cap=0.5))


def test_used_threshold_equals_the_export_rule():
    from app.ml.sel2 import export
    assert hl.USED_THRESHOLD == export.USED_THRESHOLD
    assert hl._roundup(np.array([0.1999, 0.2, 1.0000001, 2.01])).tolist() == [0.0, 1.0, 1.0, 3.0]


def test_opposite_years_not_repeated():
    up = {k: 1.5 for k in range(L)}
    down = {k: 1 / 1.5 for k in range(L)}
    M = _synth(effects=(up, down), seed=4)
    lt, _ = _learn(M)
    allf = lt.group_factors[lt.group_factors["level"] == "ALL"].set_index("rel_day")
    for k in range(L):
        assert allf.loc[k, "confidence"] == hl.NOT_REPEATED
        assert allf.loc[k, "applied_factor"] == 1.0
    assert lt.window is None


def test_apply_factors(learned):
    _M, lt = learned
    S27 = np.datetime64("2027-02-04")
    cal = CAL + [("TET_AM", S27, 6), ("TET_DL", np.datetime64("2027-01-01"), 1)]
    tg = pd.DataFrame({"target_date": pd.to_datetime(["2027-01-20", "2027-02-04", "2027-02-02", "2027-02-04",
                                                      "2027-02-05"]),
                       "fc_code": ["F0", "F1", "F1", "F2", "F9"], "sku_code": ["S0003", "S0001", "S0001", "S0002",
                                                                              "ZZ"],
                       "raw_value": [4.0, 10.0, 7.0, np.nan, 3.0]})
    out = hl.apply_factors(lt, tg, cal, "2026-12-19")
    assert not out.loc[0, "in_window"] and out.loc[0, "he_so_le"] == 1.0 and out.loc[0, "raw_value_le"] == 4.0
    assert pd.isna(out.loc[0, "k"])
    assert out.loc[1, "in_window"] and out.loc[1, "k"] == 0
    # he_so_le = applied FC_ABC factor x SKU multiplier of the phase
    gf, sm = lt.group_factors, lt.sku_multipliers
    abc = lt.sku_abc.set_index(["fc_id", "sku_id"]).loc[("F1", "S0001"), "abc"]
    f4 = gf[(gf["level"] == "FC_ABC") & (gf["fc_id"] == "F1") & (gf["abc"] == abc) & (gf["rel_day"] == 0)]
    m = sm[(sm["fc_id"] == "F1") & (sm["sku_id"] == "S0001") & (sm["phase"] == "DURING")]["multiplier"]
    exp = float(f4["applied_factor"].iloc[0]) * (float(m.iloc[0]) if len(m) else 1.0)
    assert out.loc[1, "he_so_le"] == pytest.approx(exp)
    assert out.loc[1, "raw_value_le"] == pytest.approx(10.0 * exp)
    assert out.loc[2, "k"] == -2 and out.loc[2, "he_so_le"] > 1.2
    assert out.loc[3, "in_window"] and np.isnan(out.loc[3, "raw_value_le"])
    # unknown SKU and FC -> ALL level, no multiplier
    allf = gf[(gf["level"] == "ALL") & (gf["rel_day"] == 1)]["applied_factor"].iloc[0]
    assert out.loc[4, "he_so_le"] == pytest.approx(allf)
    # overlap: two rows of the same type -> the nearer holiday
    cal2 = [("TET_AM", S27, 6), ("TET_AM", np.datetime64("2027-02-13"), 3)]
    o2 = hl.apply_factors(lt, pd.DataFrame({"target_date": ["2027-02-11"], "fc_code": ["F1"], "sku_code": ["S0001"],
                                            "raw_value": [5.0]}), cal2, "2026-12-19")
    assert o2.loc[0, "k"] == -2
    # a calendar row not after the learned data, or another type, is never applied
    o3 = hl.apply_factors(lt, pd.DataFrame({"target_date": ["2026-02-14"], "fc_code": ["F1"], "sku_code": ["S0001"],
                                            "raw_value": [5.0]}), CAL + [("TET_DL", S2, L)], "2026-01-01")
    assert not o3.loc[0, "in_window"] and o3.loc[0, "raw_value_le"] == 5.0
    # no rounding here
    assert out.loc[1, "raw_value_le"] != round(out.loc[1, "raw_value_le"])


def test_evaluate_b_beats_a_in_window(learned):
    M, lt = learned
    p = hl.Params()
    # learn on year 1 only, evaluate year 2 out of sample
    ex = hl.excluded_days(CAL, p)
    lt1 = hl.learn_type([hl.observe_holiday(M, "TET_AM", S1, L, ex, p)], p)
    base, active = hl.baseline(M, S2, ex, p)
    ev = hl.evaluate(M, S2, L, base, active, hl.learned_factor_fn(lt1), -10, L + 8,
                     base_qty=hl.base_total(M, S2, ex, p)).set_index("k")
    win = ev.loc[lt1.window[0]:lt1.window[1]]
    assert (win["WAPE_B"] < win["WAPE_A"]).all()
    assert win["abs_err_B"].sum() < 0.5 * win["abs_err_A"].sum()
    assert win["dung_B"].mean() > win["dung_A"].mean()
    outside = ev[(ev.index < lt1.window[0]) | (ev.index > lt1.window[1])]
    for c in ("forecast", "WAPE", "bias", "n_dung", "dung"):
        np.testing.assert_array_equal(outside[f"{c}_A"].to_numpy(), outside[f"{c}_B"].to_numpy())
    assert (ev["n_cells"] == 300).all()
    noop = hl.evaluate(M, S2, L, base, active, None, -3, 3)
    np.testing.assert_array_equal(noop["forecast_A"], noop["forecast_B"])


def test_performance_matrix_baseline_observe():
    n, nd = 15000, 400
    rng = np.random.default_rng(5)
    start = np.datetime64("2025-01-01")
    s_idx, d_idx = np.nonzero(rng.random((n, nd)) < 0.5)
    fc = np.array([f"F{i % 4}" for i in range(n)], dtype=object)
    sku = np.array([f"S{i:05d}" for i in range(n)], dtype=object)
    df = pd.DataFrame({"fc_code": fc[s_idx], "sku_code": sku[s_idx], "qty": rng.integers(1, 20, len(s_idx)),
                       "date": start + d_idx.astype("timedelta64[D]")})
    t0 = time.perf_counter()
    M = hl.build_matrix(df, start, start + hl._td(nd - 1))
    ex = hl.excluded_days([("X", start + hl._td(300), 5)], hl.Params())
    o = hl.observe_holiday(M, "X", start + hl._td(300), 5, ex)
    took = time.perf_counter() - t0
    assert M.q.shape == (n, nd) and o.actual.shape[0] == n
    assert float(M.q.sum()) == pytest.approx(float(df["qty"].sum()))
    assert took < 60, took


def test_level_norm_removes_median_vs_mean_bias_in_the_base_period():
    """Sparse series: the weekday MEDIAN baseline sits below the mean actual, so f > 1 on plain days; level_norm
    divides each group by its own base-period level (f = 1 there) and keeps the holiday effect relative to it."""
    rng = np.random.default_rng(5)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    lam = rng.uniform(0.4, 1.6, 400)[:, None] * np.ones((1, len(dates)))
    j0 = int((S2 - D0).astype(int))
    for k in range(L):
        lam[:, j0 + k] *= 0.1
    M = hl.SeriesMatrix(dates, [(f"F{i % 2}", f"S{i:04d}") for i in range(400)], rng.poisson(lam).astype(np.float32))
    cal = [("TET_AM", S2, L)]
    out = {}
    for flag in (False, True):
        p = hl.Params(level_norm=flag)
        ex = hl.excluded_days(cal, p)
        lt = hl.learn_type([hl.observe_holiday(M, "TET_AM", S2, L, ex, p)], p)
        allf = lt.group_factors[lt.group_factors["level"] == "ALL"].set_index("rel_day")["factor"]
        out[flag] = (allf.loc[-42:-16].mean(), allf.loc[0], lt.window)
    assert out[False][0] > 1.10                      # the bias exists without the normalisation
    assert abs(out[True][0] - 1.0) < 0.05            # and is removed with it
    assert out[True][1] < out[False][1] and 0.05 < out[True][1] < 0.2 and out[True][2] is not None


def test_level_norm_keeps_the_final_factor_of_an_own_sku_at_the_group_level():
    """Big SKUs (own multiplier) must not bring the removed level back: final factor ~ the normalised group factor."""
    rng = np.random.default_rng(7)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    n = 200
    lam = rng.uniform(1.0, 3.0, n)[:, None] * 40.0 * np.ones((1, len(dates)))     # base units >> b_min, skewed enough
    lam *= np.where(rng.random((n, len(dates))) < 0.15, 3.0, 1.0)                   # sporadic peaks: mean > median
    j0 = int((S2 - D0).astype(int))
    for k in range(L):
        lam[:, j0 + k] *= 0.2
    M = hl.SeriesMatrix(dates, [(f"F{i % 2}", f"S{i:04d}") for i in range(n)], rng.poisson(lam).astype(np.float32))
    cal = [("TET_AM", S2, L)]
    p = hl.Params()
    ex = hl.excluded_days(cal, p)
    o = hl.observe_holiday(M, "TET_AM", S2, L, ex, p)
    lt = hl.learn_type([o], p)
    assert lt.diagnostics["n_sku_own"] > 150
    F = hl.factor_matrix(lt, o.fc, o.sku, o.abc, o.k, L)
    col = int(np.nonzero(o.k == 0)[0][0])
    allf = lt.group_factors[(lt.group_factors["level"] == "ALL") & (lt.group_factors["rel_day"] == 0)]["factor"].iloc[0]
    assert abs(np.median(F[:, col]) / allf - 1) < 0.10, (np.median(F[:, col]), allf)

