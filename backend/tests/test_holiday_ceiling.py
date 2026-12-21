"""1.4.18: the automatic ceiling of the increasing part of a holiday factor (app/holiday/ceiling.py) and its use by
adjust.Holiday. Unit tests on synthetic factors; a temporary app.db (conftest) for the settings."""
import math
from datetime import date

import numpy as np
import pytest
from pydantic import ValidationError

from app import settings_registry as reg
from app import settings_service as ss
from app.holiday import adjust, ceiling


# ------------------------------------------------------------------ the rule
def test_q85_of_factors_above_one_only():
    q, n = ceiling.quantile_gt1([0.2, 0.9, 1.0, float("nan"), float("inf"), 1.2, 1.4, 1.6, 1.8, 2.0])
    assert n == 5
    assert q == pytest.approx(float(np.percentile([1.2, 1.4, 1.6, 1.8, 2.0], 85)))
    assert ceiling.quantile_gt1([0.5, 1.0]) == (None, 0)
    assert ceiling.quantile_gt1([]) == (None, 0)


def test_one_year_shrinks_two_years_take_q85():
    v1, vi, en = ceiling.auto_ceiling(n_years=1, q85=1.8125)
    assert v1 == pytest.approx(1 + 0.8 * 0.8125) and "1 năm" in vi and "1 year" in en    # 1.65 (research example)
    v2, _vi, _en = ceiling.auto_ceiling(n_years=2, q85=1.9)
    assert v2 == pytest.approx(1.9)                                                    # Tet Am 2027 example
    assert ceiling.auto_ceiling(n_years=3, q85=1.9)[0] == pytest.approx(1.9)


def test_clamped_between_floor_and_hard_ceiling():
    assert ceiling.auto_ceiling(n_years=2, q85=1.1)[0] == 1.5                         # floor
    v, vi, en = ceiling.auto_ceiling(n_years=2, q85=3.4)
    assert v == 2.0 and "trần cứng" in vi and "hard ceiling" in en                     # hard default 2.0
    assert ceiling.auto_ceiling(n_years=2, q85=3.4, hard=2.6)[0] == 2.6
    assert ceiling.auto_ceiling(n_years=1, q85=1.5)[0] == 1.5                          # 1.4 -> floor
    assert ceiling.auto_ceiling(factors=[0.3, 0.8], n_years=2)[0] == 1.5               # nothing above 1
    v, _vi, _en = ceiling.auto_ceiling(factors=[1.2, 1.4, 1.6, 1.8, 2.0], n_years=2)
    assert v == pytest.approx(float(np.percentile([1.2, 1.4, 1.6, 1.8, 2.0], 85)))


def test_effective_fixed_auto_and_old_runs():
    stored = {"types": {"Tết Âm lịch": {"value": 1.9}, "Tết Dương lịch": {"value": 1.62}, "bad": {"value": "x"}}}
    fixed = ss.HolidayEffectSettings(max_increase_mode="fixed", max_increase=1.7)
    assert ceiling.effective(stored, fixed) == (1.7, {})
    auto = ss.HolidayEffectSettings()
    assert auto.max_increase_mode == "auto" and auto.max_increase_hard == 2.0
    assert ceiling.effective(stored, auto) == (1.5, {"Tết Âm lịch": 1.9, "Tết Dương lịch": 1.62})
    low_hard = ss.HolidayEffectSettings(max_increase_hard=1.8)
    assert ceiling.effective(stored, low_hard)[1]["Tết Âm lịch"] == 1.8               # never above the current hard
    assert ceiling.effective(None, auto) == (1.5, {})                                 # 1.4.17 run: max_increase


# ------------------------------------------------------------------ used factors
def test_used_factor_with_the_auto_ceiling_and_the_old_default():
    f = [0.4, 0.95, 1.0, 1.3, 1.5, 1.7, 1.95, 2.4]
    old = [adjust.used_factor(x, 0.25, 1.5) for x in f]                               # 1.4.17 default
    assert [adjust.used_factor(x, 0.25, 1.5) for x in f] == old                       # auto ceiling 1.5 = old default
    new = [adjust.used_factor(x, 0.25, 1.9) for x in f]
    assert new[:5] == old[:5] and new[5] == 1.7 and new[6] == 1.9 and new[7] == 1.9
    assert all(math.isclose(a, x ** 0.25) for a, x in zip(new[:2], f[:2]))           # reduction exponent unchanged


class _LT:
    def __init__(self, t):
        self.holiday_type, self.diagnostics, self.window = t, {}, (-2, 2)


def test_holiday_cap_per_type_and_pin(monkeypatch):
    monkeypatch.setattr(adjust.pe, "_Run", lambda *a, **k: None)
    cal = [{"holiday_type": "A", "date_from": "2027-01-01", "date_to": "2027-01-01"}]
    h = adjust.Holiday([_LT("A"), _LT("B")], cal, date(2026, 12, 20), 0.25, 1.5, "R1", (), {"A": 1.9})
    assert h.cap("A") == 1.9 and h.cap("B") == 1.5
    assert h.pin["max_increase"] == 1.5 and h.pin["max_increase_by_type"] == {"A": 1.9}
    h0 = adjust.Holiday([_LT("A")], cal, date(2026, 12, 20), 0.25, 1.5, "R1")
    assert "max_increase_by_type" not in h0.pin                                        # fixed / old: 1.4.17 pin


def test_for_run_records_the_rule_per_type():
    import pandas as pd
    from app.holiday import learn as hl

    class LT:
        holiday_type, window, years = "T", (-1, 1), [2025, 2026]
        sku_abc = pd.DataFrame({"fc_id": ["F"], "sku_id": ["S"], "abc": ["A"]})

    def fm(lt, fc, sku, abc, k, length):
        return np.array([[1.2, 1.8, 2.1]])
    orig = hl.factor_matrix
    hl.factor_matrix = fm
    try:
        out = ceiling.for_run([LT()], {"T": 5}, 2.0, "auto")
    finally:
        hl.factor_matrix = orig
    d = out["types"]["T"]
    assert d["n_years"] == 2 and d["n_cells_gt1"] == 3
    assert d["value"] == pytest.approx(min(float(np.percentile([1.2, 1.8, 2.1], 85)), 2.0))
    assert out["mode"] == "auto" and out["hard"] == 2.0 and out["floor"] == 1.5


# ------------------------------------------------------------------ settings
def test_new_settings_defaults_ranges_and_registry():
    s = ss.HolidayEffectSettings()
    assert (s.max_increase_mode, s.max_increase_hard, s.auto_learn_enabled, s.auto_learn_days_before,
            s.auto_learn_max_total_change_pct) == ("auto", 2.0, True, 31, 5.0)
    for k, bad in (("max_increase_mode", "x"), ("max_increase_hard", 1.4), ("max_increase_hard", 5.1),
                   ("auto_learn_days_before", 0), ("auto_learn_days_before", 121), ("auto_learn_max_total_change_pct", 0),
                   ("auto_learn_max_total_change_pct", 100.5)):
        with pytest.raises(ValidationError):
            ss.HolidayEffectSettings(**{k: bad})
    for k in ("max_increase_mode", "max_increase_hard", "auto_learn_enabled", "auto_learn_days_before",
              "auto_learn_max_total_change_pct"):
        e = reg.entry("holiday_effect", k)
        assert e is not None and e.risk == "PURCHASE" and reg.editable(e) and e.desc_vi and e.desc_en
        assert reg.classification()["holiday_effect"][k] == "REGISTRY"
    assert ss.get("holiday_effect").max_increase_mode == "auto"
