"""1.4.17: the holiday factor in the OFFICIAL numbers (holiday/adjust.py, ml/sel2/export.py, api/sel2_view.py; section
holiday_effect: enabled, reduction_strength, max_increase).
Off, or on without a stored learning run = the file of 1.4.16 cell for cell. On: a row of the model (LIGHTGBM, reason empty
or DUNG_SO_LAN_CHAY_TRUOC, raw_value a number) inside a holiday window of its TARGET day = roundup(raw_value x the factor
used), at every horizon (1..7 SEL2, 8..31 weekly estimate); every other row unchanged. Integration with fakes: isolated
temporary database and data folder, rows inserted directly, a hand-made LearnedType stored with store.write_learned."""
import inspect
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app import db, paths
from app import settings_registry as reg
from app import settings_service as ss
from app.api import sel2_view
from app.holiday import adjust, calendar, history
from app.holiday import learn as hl
from app.holiday import parallel_export as pe
from app.holiday import store
from app.ml.sel2 import export
from test_v140_t6_export import COLS, D, SCOPE
from test_v144_excel20 import _cells, scenario  # noqa: F401  (fixture; tests/ on path)

TYPE = "Tết Dương lịch"
S1, S2, LEN = D + timedelta(days=3), D + timedelta(days=14), 2     # two periods of one type: days 1-7 and days 8..
# learned factor by k (the window is k -2..2 of a 2-day holiday: PRE -2 -1, DURING 0 1, POST 2)
LEARNED = {-2: 1.87, -1: 1.3, 0: 0.5, 1: 0.2, 2: 1.0}
DEFAULT_STRENGTH, DEFAULT_MAX = 0.25, 1.5
EXTRA = list(export.HOLIDAY_COLUMNS)
TIME_LINES = ("export_version", "export_time_utc", "export_time_vn", "generated_at")


def _used(f, strength=DEFAULT_STRENGTH, max_inc=DEFAULT_MAX):
    """The factor used, written again here on purpose (the module under test is not asked)."""
    return f ** strength if f < 1 else min(f, max_inc)


def _learned_type(factors=LEARNED, name=TYPE) -> hl.LearnedType:
    rows = [dict(holiday_type=name, level="ALL", fc_id=None, abc=None, rel_day=k, factor=f, applied_factor=f,
                 base_units=100.0, n_series=50, n_years=2, confidence="CAO", in_window=True)
            for k, f in factors.items()]
    return hl.LearnedType(name, hl.Params(), (min(factors), max(factors)), store._group_frame(pd.DataFrame(rows)),
                          pd.DataFrame(columns=hl.SKU_COLS), store._abc_frame([]), np.datetime64("2025-01-05", "D"),
                          [2025], {})


def _store_learning(factors=LEARNED, run_id="HL-T1", scope=SCOPE, periods=((S1, LEN), (S2, LEN))):
    """The calendar table + one DONE learning run (factors of every k in ALL level, no SKU multipliers)."""
    for s, n in periods:
        calendar.create(s.year, TYPE, s.isoformat(), (s + timedelta(days=n - 1)).isoformat(), "", True)
    cal = [(TYPE, np.datetime64(s, "D"), n) for s, n in periods]
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, scope, [_learned_type(factors)], cal, {})
    finally:
        conn.close()


def _set(**kw):
    ss.update("holiday_effect", kw, note="tests: 1.4.17 holiday")


def _export(horizon=20):
    if horizon != 20:
        ss.update("sel2_pipeline", {"horizon_days": horizon}, note="tests: horizon")
    return export.write_daily_export(D, scope_key=SCOPE)


def _book(res) -> dict:
    return _cells(paths.data_dir() / res["path"])


def _rows(book) -> dict:
    """{(sku, fc, horizon): {column: value}} of every DU_BAO_* sheet (values without their types)."""
    out = {}
    for name, rows in book.items():
        if name.startswith("DU_BAO_"):
            head = [v for _, v in rows[0]]
            for r in rows[1:]:
                x = {h: v for h, (_, v) in zip(head, r)}
                out[(x["sku_code"], x["fc_code"], x["horizon"])] = x
    return out


def _head(book) -> list:
    return [v for _, v in next(r for n, r in book.items() if n.startswith("DU_BAO_"))[0]]


def _tom_tat(book) -> dict:
    return {r[0][1]: r[1][1] for r in book["TOM_TAT"][1:]}


def _summary(res) -> dict:
    with db.read() as c:
        return json.loads(c.execute("SELECT summary_json FROM export_runs WHERE id=?", (res["id"],)).fetchone()[0])


def _same_as_1416(a: dict, b: dict):
    """DU_BAO_* sheets cell for cell (types included) and TOM_TAT without the time / version lines."""
    sheets = [n for n in a if n.startswith("DU_BAO_")]
    assert sheets and sheets == [n for n in b if n.startswith("DU_BAO_")]
    for n in sheets:
        assert a[n] == b[n], n
    ta, tb = _tom_tat(a), _tom_tat(b)
    for k in TIME_LINES:
        ta.pop(k, None), tb.pop(k, None)
    assert ta == tb


# ------------------------------------------------------------------ the settings
def test_defaults_ranges_and_registry():
    # 1.4.18 added max_increase_mode / max_increase_hard (automatic ceiling) and the three auto_learn_* keys (A1, A2)
    assert ss.HolidayEffectSettings().model_dump() == {
        "enabled": True, "reduction_strength": 0.25, "max_increase": 1.5, "disabled_types": "",
        "max_increase_mode": "auto", "max_increase_hard": 2.0, "auto_learn_enabled": True, "auto_learn_days_before": 31,
        "auto_learn_max_total_change_pct": 5.0, "auto_learn_max_day_change_pct": 15.0}
    assert ss.get("holiday_effect").enabled is True
    for key, bad in (("reduction_strength", (-0.01, 1.01, "x")), ("max_increase", (0.99, 5.01, "x")),
                     ("enabled", ("x",))):
        for v in bad:
            with pytest.raises(ValueError):
                _set(**{key: v})
    _set(reduction_strength=0, max_increase=1)
    _set(reduction_strength=1, max_increase=5)
    for key, bad in (("max_increase_mode", ("x", "AUTO", 1)), ("max_increase_hard", (1.49, 5.01, "x")),
                     ("auto_learn_enabled", ("x",)), ("auto_learn_days_before", (0, 121, "x")),
                     ("auto_learn_max_total_change_pct", (0, -1, 100.01, "x")),
                     ("auto_learn_max_day_change_pct", (0, -1, 100.01, "x"))):
        for v in bad:
            with pytest.raises(ValueError):
                _set(**{key: v})
    _set(max_increase_mode="fixed", max_increase_hard=1.5, auto_learn_enabled=False, auto_learn_days_before=1,
         auto_learn_max_total_change_pct=0.01)
    _set(max_increase_mode="auto", max_increase_hard=5, auto_learn_days_before=120, auto_learn_max_total_change_pct=100)
    _set(max_increase_mode="auto", max_increase_hard=2, auto_learn_enabled=True, auto_learn_days_before=31,
         auto_learn_max_total_change_pct=5)                                   # back to the defaults
    for k in ("enabled", "reduction_strength", "max_increase", "disabled_types", "max_increase_mode",
              "max_increase_hard", "auto_learn_enabled", "auto_learn_days_before", "auto_learn_max_total_change_pct",
              "auto_learn_max_day_change_pct"):
        e = reg.entry("holiday_effect", k)
        assert e is not None and e.risk == "PURCHASE" and reg.editable(e) and e.desc_vi and e.desc_en
        assert reg.classification()["holiday_effect"][k] == "REGISTRY"
    assert reg.constraints("holiday_effect", "reduction_strength") == {"type": "float", "ge": 0, "le": 1}
    assert reg.constraints("holiday_effect", "max_increase") == {"type": "float", "ge": 1, "le": 5}
    assert reg.constraints("holiday_effect", "max_increase_mode")["choices"] == ["auto", "fixed"]
    assert reg.constraints("holiday_effect", "max_increase_hard") == {"type": "float", "ge": 1.5, "le": 5}
    assert reg.constraints("holiday_effect", "auto_learn_days_before") == {"type": "int", "ge": 1, "le": 120}
    assert reg.constraints("holiday_effect", "auto_learn_max_total_change_pct") == {"type": "float", "gt": 0, "le": 100}
    assert reg.constraints("holiday_effect", "auto_learn_max_day_change_pct") == {"type": "float", "gt": 0, "le": 100}


def test_invalid_value_is_refused_by_the_api(client):
    for key, v in (("reduction_strength", 1.5), ("max_increase", 0.5)):
        r = client.post("/api/settings-advanced/preview",
                        json={"changes": [{"section": "holiday_effect", "key": key, "value": v}]})
        assert r.status_code == 422 and r.json()["code"] == "SETTINGS_ADVANCED_INVALID_VALUE", r.text
    r = client.post("/api/settings-advanced/preview",
                    json={"changes": [{"section": "holiday_effect", "key": "max_increase", "value": 1.2}]})
    assert r.status_code == 200 and r.json()["max_risk"] == "PURCHASE"
    assert ss.get("holiday_effect").max_increase == 1.5          # a preview writes nothing


def test_used_factor_rule():
    f = adjust.used_factor
    assert f(0.5, 0.25, 1.5) == pytest.approx(0.5 ** 0.25)
    assert f(0.5, 1.0, 1.5) == 0.5                                   # 1 = the learned factor
    assert f(0.5, 0.0, 1.5) == 1.0 and f(0.0, 0.0, 1.5) == 1.0        # 0 = no reduction
    assert f(0.0, 0.25, 1.5) == 0.0                                  # a closed day stays closed
    assert f(1.87, 0.25, 1.5) == 1.5 and f(1.3, 0.25, 1.5) == 1.3 and f(1.0, 0.25, 1.5) == 1.0
    assert f(1.87, 0.25, 1.0) == 1.0                                 # max_increase 1 = no increase
    for bad in (None, float("nan"), float("inf"), -0.1, True):
        assert f(bad, 0.25, 1.5) is None
    assert export.HOLIDAY_COLUMNS == adjust.EXTRA_COLUMNS
    assert (export.HOL_AP, export.HOL_OUT, export.HOL_NOT_APPLIED, export.HOL_BAD, export.FLAG_HOLIDAY,
            export.FLAG_HOLIDAY_FAILED) == (adjust.AP, adjust.NGOAI_KHUNG, adjust.KHONG_AP, adjust.HE_SO_LOI,
                                            adjust.FLAG, adjust.FLAG_LOAD_FAILED)


# ------------------------------------------------------------------ OFF / no learning = 1.4.16 cell for cell
@pytest.mark.parametrize("horizon", [20, 31])
def test_off_and_without_learning_equal_the_old_file(scenario, horizon):
    base = _book(_export(horizon))                                    # no learning run stored: factors on, nothing to apply
    assert _head(base) == COLS + ["cach_tinh"]
    _store_learning()
    _set(enabled=False)
    res = export.write_daily_export(D, scope_key=SCOPE)
    off = _book(res)
    _same_as_1416(base, off)
    assert "holiday" not in _summary(res) and not any(k.startswith("holiday") for k in _tom_tat(off))
    assert not any("HE_SO_LE" in (r["flags"] or "") for r in _rows(off).values())
    # ON but another scope has the learning (no run of this scope) and a calendar that never reaches the days
    _set(enabled=True)
    with db.tx() as c:
        c.execute("UPDATE holiday_learn_runs SET scope_key='OTHER'")
    _same_as_1416(base, _book(export.write_daily_export(D, scope_key=SCOPE)))


def test_learning_without_a_window_changes_nothing(scenario):
    base = _book(_export())
    conn = db.connect()
    try:
        lt = _learned_type()
        lt = hl.LearnedType(TYPE, lt.params, None, lt.group_factors, lt.sku_multipliers, lt.sku_abc, lt.last_data_day,
                            lt.years, {})
        calendar.create(2026, TYPE, S1.isoformat(), (S1 + timedelta(days=1)).isoformat(), "", True)
        store.write_learned(conn, "HL-NOWIN", SCOPE, [lt], [(TYPE, np.datetime64(S1, "D"), 2)], {})
    finally:
        conn.close()
    _same_as_1416(base, _book(export.write_daily_export(D, scope_key=SCOPE)))


# ------------------------------------------------------------------ per-type switch (disabled_types)
TYPE2 = "Tết Âm lịch"


def _store_two_types(run_id="HL-T2"):
    """Tet Duong lich around S1 (days 1-7), Tet Am lich around S2 (days 8..): two learned types, one run."""
    for s0, name in ((S1, TYPE), (S2, TYPE2)):
        calendar.create(s0.year, name, s0.isoformat(), (s0 + timedelta(days=LEN - 1)).isoformat(), "", True)
    cal = [(TYPE, np.datetime64(S1, "D"), LEN), (TYPE2, np.datetime64(S2, "D"), LEN)]
    conn = db.connect()
    try:
        store.write_learned(conn, run_id, SCOPE, [_learned_type(LEARNED, TYPE), _learned_type(LEARNED, TYPE2)], cal, {})
    finally:
        conn.close()


def test_disabled_types_setting_is_normalised_and_matched_loosely():
    _set(disabled_types="  Tết Dương lịch ,, tết  âm lịch,Tết Dương lịch ")
    assert ss.get("holiday_effect").disabled_types == "Tết Dương lịch, tết âm lịch"
    assert adjust.parse_disabled(ss.get("holiday_effect").disabled_types) == adjust.parse_disabled([TYPE, TYPE2])
    _set(disabled_types="")
    assert adjust.parse_disabled("") == frozenset()
    with pytest.raises(ValueError):
        _set(disabled_types=5)


def test_disabling_tet_duong_leaves_its_days_and_keeps_tet_am(scenario):
    base = _rows(_book(_export(31)))
    _store_two_types()
    on = _rows(_book(export.write_daily_export(D, scope_key=SCOPE)))           # nothing disabled: both types change
    _set(disabled_types=TYPE)
    res = export.write_daily_export(D, scope_key=SCOPE)
    book = _book(res)
    got = _rows(book)
    n_duong = n_am = 0
    for key, row in got.items():
        old, full = base[key], on[key]
        if row["loai_le"] == TYPE:                                              # Tet Duong: the model's number, factor 1
            n_duong += 1
            assert row["ly_do_le"] == "loai_tat" and row["he_so_le"] == 1.0 and row["he_so_hoc"] == full["he_so_hoc"]
            assert (row["lightgbm_forecast"], row["forecast_used"], row["flags"]) == \
                   (old["lightgbm_forecast"], old["forecast_used"], old["flags"]), key
        elif row["loai_le"] == TYPE2:                                           # Tet Am: exactly as with nothing disabled
            n_am += 1
            for c in ("lightgbm_forecast", "forecast_used", "flags", "he_so_le", "ly_do_le"):
                assert row[c] == full[c], (key, c)
        else:
            assert (row["lightgbm_forecast"], row["forecast_used"]) == (full["lightgbm_forecast"], full["forecast_used"])
    assert n_duong and n_am
    assert any(full["flags"] != old["flags"] for full, old in ((on[k], base[k]) for k in on if got[k]["loai_le"] == TYPE)), \
        "with the switch on, Tet Duong really changed numbers (the test is not empty)"
    assert any("HE_SO_LE" in (r["flags"] or "") for r in got.values() if r["loai_le"] == TYPE2)
    assert not any("HE_SO_LE" in (r["flags"] or "") for r in got.values() if r["loai_le"] == TYPE)
    pin = _summary(res)["holiday"]
    assert pin["disabled_types"] == [TYPE]
    assert _tom_tat(book)["holiday_disabled_types"] == TYPE
    assert pin["n_rows_changed"] == sum("HE_SO_LE" in (r["flags"] or "") for r in got.values())


def test_a_pin_keeps_the_disabled_types_for_the_pages(scenario):
    _store_two_types()
    _set(disabled_types=TYPE)
    res = export.write_daily_export(D, scope_key=SCOPE)
    _set(disabled_types="")                                                     # changed after the file was written
    with db.read() as c:
        h = adjust.from_pin(c, _summary(res)["holiday"])
    assert h is not None and h.disabled == adjust.parse_disabled([TYPE])
    f = h.lookup("FC1", "S01", S1)
    assert f[0] == 1.0 and f[2] == TYPE and f[4] == "loai_tat"
    g = h.lookup("FC1", "S01", S2)
    assert g[2] == TYPE2 and g[4] == "ap"


def test_nothing_disabled_equals_the_file_without_the_setting(scenario):
    _store_two_types()
    a = _book(export.write_daily_export(D, scope_key=SCOPE))
    _set(disabled_types="Loai khong ton tai")                                   # a name that is no type: nothing disabled
    b = _book(export.write_daily_export(D, scope_key=SCOPE))
    for n in [n for n in a if n.startswith("DU_BAO_")]:
        assert a[n] == b[n]


# ------------------------------------------------------------------ ON: days 1-7 and days >= 8
@pytest.mark.parametrize("horizon", [20, 31])
def test_on_applies_to_every_horizon_by_target_day(scenario, horizon):
    base = _rows(_book(_export(horizon)))
    _store_learning()
    res = export.write_daily_export(D, scope_key=SCOPE)
    book = _book(res)
    got = _rows(book)
    assert _head(book) == COLS + ["cach_tinh"] + EXTRA
    assert set(got) == set(base) and len(got) == 11 * horizon
    n_changed = n_window = 0
    for key, row in got.items():
        old = base[key]
        td = row["target_date"].date()
        k = (td - S1).days if abs((td - S1).days) <= abs((td - S2).days) else (td - S2).days
        in_window = -2 <= k <= 2 and (abs((td - S1).days) <= 2 or abs((td - S2).days) <= 2)
        for c in COLS + ["cach_tinh"]:                              # raw_value and every other column: untouched by default
            if c not in ("lightgbm_forecast", "forecast_used", "flags"):
                assert row[c] == old[c], (key, c)
        assert row["so_goc_truoc_he_so"] == old["lightgbm_forecast"]
        eligible = (old["forecast_source"] == "LIGHTGBM" and old["fallback_reason"] in (None, export.REASON_PREVIOUS)
                    and old["raw_value"] is not None)
        if not in_window:
            assert (row["lightgbm_forecast"], row["forecast_used"], row["flags"]) == \
                   (old["lightgbm_forecast"], old["forecast_used"], old["flags"]), key
            assert (row["he_so_le"], row["he_so_hoc"], row["loai_le"], row["k"], row["ly_do_le"]) == \
                   (1.0, 1.0, None, None, "ngoai_khung")
            continue
        n_window += 1
        assert row["k"] == k and row["loai_le"] == TYPE and row["he_so_hoc"] == LEARNED[k]
        if not eligible:                                            # Avg, outside the scope, no raw number, STALE ...
            assert (row["lightgbm_forecast"], row["forecast_used"], row["flags"]) == \
                   (old["lightgbm_forecast"], old["forecast_used"], old["flags"]), key
            assert row["ly_do_le"] == "khong_ap" and row["he_so_le"] == 1.0
            continue
        f = _used(LEARNED[k])
        want = export._roundup(float(old["raw_value"]) * f)           # multiplied on the RAW number, then rounded
        assert row["ly_do_le"] == "ap" and row["he_so_le"] == pytest.approx(f), key
        assert row["lightgbm_forecast"] == want and row["forecast_used"] == want, key
        assert row["raw_value"] == old["raw_value"]
        if want != old["lightgbm_forecast"]:
            n_changed += 1
            assert row["flags"].split(",")[-1] == "HE_SO_LE" and (old["flags"] is None or old["flags"] in row["flags"])
        else:
            assert row["flags"] == old["flags"]
    assert n_window and n_changed
    changed = {k for k, r in got.items() if "HE_SO_LE" in (r["flags"] or "")}
    assert len(changed) == n_changed
    assert {k[2] for k in changed} & set(range(8, horizon + 1)), "a day >= 8 row changed too"
    assert max(k[2] for k in changed) <= 17                          # days 21..31 (outside the window) never change
    tt = _tom_tat(book)
    pin = _summary(res)["holiday"]
    assert pin["n_rows_changed"] == n_changed == tt["holiday_rows_changed"]
    assert tt["holiday_on"] == 1 and tt["holiday_learn_run_id"] == "HL-T1" and "raw_value" in tt["holiday_note"]


def test_known_cells_and_rounding_order(scenario):
    """S1 / BD raw = h - 0.4 (h1 0.1): the factors of days 2..6 are k -2 .. 2 (1.87 cut to 1.5, 1.3, 0.5, 0.2, 1.0)."""
    base = _rows(_book(_export()))
    _store_learning()
    got = _rows(_book(export.write_daily_export(D, scope_key=SCOPE)))
    s1 = {h: got[("S1", "BD", h)] for h in range(1, 8)}
    assert s1[1]["forecast_used"] == base[("S1", "BD", 1)]["forecast_used"] == 0 and s1[1]["ly_do_le"] == "ngoai_khung"
    assert [s1[h]["lightgbm_forecast"] for h in (2, 3, 4, 5, 6)] == \
           [math.ceil(1.6 * 1.5), math.ceil(2.6 * 1.3), math.ceil(3.6 * 0.5 ** 0.25), math.ceil(4.6 * 0.2 ** 0.25), 6]
    assert [s1[h]["forecast_used"] for h in (2, 3, 4, 5, 6)] == [3, 4, 4, 4, 6]
    assert [s1[h]["he_so_hoc"] for h in (2, 3, 4, 5, 6)] == [1.87, 1.3, 0.5, 0.2, 1.0]
    assert s1[2]["he_so_le"] == 1.5                                   # the cap
    # days 8.. of S1 repeat the template of their weekday; the second period is days 13..17 (k -2 .. 2)
    d13 = got[("S1", "BD", 13)]
    assert d13["k"] == -2 and d13["cach_tinh"] == export.CACH_WEEK and d13["raw_value"] == base[("S1", "BD", 13)]["raw_value"]
    assert d13["lightgbm_forecast"] == export._roundup(d13["raw_value"] * 1.5)
    assert d13["flags"] == "HE_SO_LE" or d13["flags"].endswith("HE_SO_LE")
    # the template of a day >= 8 may carry the flag of its own change; the weekly row only its own
    d20 = got[("S1", "BD", 20)]
    assert "HE_SO_LE" not in (d20["flags"] or "") and d20["lightgbm_forecast"] == base[("S1", "BD", 20)]["lightgbm_forecast"]
    # rows that are not the model's: Avg (S3 / HN), outside the scope (S8 / BD) never change
    for key in (("S3", "HN", 4), ("S8", "BD", 4), ("S8", "BD", 15), ("S10", "BD", 3)):
        assert (got[key]["forecast_used"], got[key]["lightgbm_forecast"]) == \
               (base[key]["forecast_used"], base[key]["lightgbm_forecast"]), key
        assert got[key]["ly_do_le"] == "khong_ap"
    # R3' row: S2 / BD h5 comes from the previous run (flag LAN_CHAY_TRUOC) = still the model's number: changed too
    s2 = got[("S2", "BD", 5)]
    assert export.REASON_PREVIOUS == s2["fallback_reason"] and s2["ly_do_le"] == "ap"
    assert s2["forecast_used"] == export._roundup(float(s2["raw_value"]) * _used(LEARNED[1]))


def test_multiply_before_rounding_not_after():
    """raw 2.2 (published 3) x 1.3 = 2.86 -> 3; the rounded number x 1.3 = 3.9 would give 4."""
    class H:
        pin = {"n_rows_changed": 0}

        @staticmethod
        def lookup(fc, sku, td):
            return (1.3, 1.3, TYPE, 0, "ap")
    r = [None] * len(export.COLUMNS)
    i = export._I
    r[i["sku_code"]], r[i["fc_code"]], r[i["target_date"]] = "S", "F", D
    r[i["lightgbm_forecast"]], r[i["forecast_used"]], r[i["raw_value"]] = 3, 3, 2.2
    r[i["forecast_source"]] = "LIGHTGBM"
    ex = export._hol_row(H, r)
    assert r[i["lightgbm_forecast"]] == r[i["forecast_used"]] == 3 and r[i["flags"]] is None
    assert H.pin["n_rows_changed"] == 0 and ex == [1.3, 1.3, TYPE, 0, "ap", 3]
    r[i["raw_value"]] = 2.4                                            # 3.12 -> 4
    export._hol_row(H, r)
    assert r[i["forecast_used"]] == 4 and r[i["flags"]] == "HE_SO_LE" and H.pin["n_rows_changed"] == 1
    r[i["fallback_reason"]] = export.REASON_STALE                      # not the model's row: untouched
    r[i["forecast_used"]] = 1
    assert export._hol_row(H, r)[4] == "khong_ap" and r[i["forecast_used"]] == 1


def test_the_forecast_used_rule_is_unchanged(scenario):
    """Below 0.2 -> 0, else rounded up, never empty; a closed day (factor 0) gives 0."""
    base = _rows(_book(_export()))
    _store_learning({**LEARNED, 0: 0.0, 1: 0.0}, run_id="HL-ZERO")
    _set(reduction_strength=1.0)                                       # the learned factor as it is: 0
    got = _rows(_book(export.write_daily_export(D, scope_key=SCOPE)))
    zero = [r for r in got.values() if r["k"] in (0, 1) and r["ly_do_le"] == "ap"]
    assert zero and all(r["forecast_used"] == 0 and r["lightgbm_forecast"] == 0 for r in zero)
    for r in got.values():
        assert isinstance(r["forecast_used"], int) and r["forecast_used"] >= 0
        assert r["raw_value"] == base[(r["sku_code"], r["fc_code"], r["horizon"])]["raw_value"]


# ------------------------------------------------------------------ strength and max_increase
@pytest.mark.parametrize("strength,max_inc", [(1.0, 5.0), (0.5, 1.5), (0.0, 1.5), (0.25, 1.0), (0.25, 1.5), (1.0, 1.0)])
def test_strength_and_cap(scenario, strength, max_inc):
    base = _rows(_book(_export()))
    _store_learning()
    _set(reduction_strength=strength, max_increase=max_inc)
    res = export.write_daily_export(D, scope_key=SCOPE)
    got = _rows(_book(res))
    for h, k in ((2, -2), (3, -1), (4, 0), (5, 1), (6, 2)):
        raw = float(base[("S1", "BD", h)]["raw_value"])
        want = export._roundup(raw * _used(LEARNED[k], strength, max_inc))
        assert got[("S1", "BD", h)]["forecast_used"] == want, (strength, max_inc, h)
    f = {k: got[("S1", "BD", h)]["he_so_le"] for h, k in ((2, -2), (3, -1), (4, 0), (5, 1), (6, 2))}
    if strength == 1.0:
        assert f[0] == 0.5 and f[1] == 0.2                              # B as learned
    if strength == 0.5:
        assert f[0] == pytest.approx(0.5 ** 0.5)                        # f ** 0.5 when f < 1
    if strength == 0.0:
        assert f[0] == f[1] == 1.0                                      # max(f, 1)
    if max_inc == 1.0:
        assert f[-2] == f[-1] == 1.0                                    # cuts only
    if max_inc == 1.5:
        assert f[-2] == 1.5 and f[-1] == 1.3                            # 1.87 cut to 1.5
    pin = _summary(res)["holiday"]
    assert (pin["strength"], pin["max_increase"]) == (strength, max_inc)


# ------------------------------------------------------------------ pin and pages
def test_pin_is_in_summary_json(scenario):
    _store_learning()
    res = _export()
    pin = _summary(res)["holiday"]
    assert pin["on"] is True and pin["learn_run_id"] == "HL-T1" and pin["strength"] == 0.25
    assert pin["max_increase"] == 1.5 and pin["today"] == D.isoformat() and pin["n_rows_changed"] > 0
    with db.read() as c:
        cal = adjust.read_calendar(c)
    assert pin["calendar_hash"] == adjust.calendar_hash(cal) and len(pin["calendar"]) == len(cal) >= 2
    assert res["summary"]["holiday"]["learn_run_id"] == "HL-T1"
    tt = _tom_tat(_book(res))
    assert tt["holiday_reduction_strength"] == 0.25 and tt["holiday_max_increase"] == 1.5
    assert tt["holiday_calendar_hash"] == pin["calendar_hash"]


@pytest.mark.parametrize("horizon", [20, 31])
def test_pages_equal_the_excel_and_keep_the_pin(scenario, horizon):
    _store_learning()
    res = _export(horizon)
    excel = _rows(_book(res))

    def page_rows():
        sel2_view.clear_cache()
        with db.read() as c:
            v = sel2_view.view(c, "R1")
            assert v.hol is not None and v.h_all == horizon
            return {(r["sku_code"], r["fc_code"], r["horizon"]): r for r in map(sel2_view.row_dict, v.rows20(v.keys))}, v
    got, v = page_rows()
    assert set(got) == set(excel)
    for key, row in got.items():
        x = excel[key]
        for c in ("lightgbm_forecast", "forecast_used", "flags", "raw_value", "fallback_reason", *EXTRA):
            assert row[c] == x[c], (key, c)
    assert v.used[("S1", "BD")][1] == excel[("S1", "BD", 2)]["forecast_used"]      # totals use the same numbers
    # a change of the settings after the export does not change the page of that export (pinned) ...
    _set(reduction_strength=1.0, max_increase=1.0)
    got2, _v = page_rows()
    assert got2 == got
    # ... nor does a switch-off (the Excel had the factors)
    _set(enabled=False)
    got3, _v = page_rows()
    assert got3 == got


def test_page_of_a_run_without_excel_follows_the_settings(scenario):
    _store_learning()
    sel2_view.clear_cache()
    with db.read() as c:
        v = sel2_view.view(c, "R1")                                    # no Excel written: the settings now
        assert v.hol is not None and v.hol.strength == 0.25 and v.hol.run_id == "HL-T1"
        on = {(r["sku_code"], r["fc_code"], r["horizon"]): r for r in map(sel2_view.row_dict, v.rows20(v.keys))}
    assert "he_so_le" in on[("S1", "BD", 2)] and on[("S1", "BD", 2)]["forecast_used"] == 3
    _set(enabled=False)                                                 # new signature: a new view without the factors
    with db.read() as c:
        v = sel2_view.view(c, "R1")
        assert v.hol is None
        off = {(r["sku_code"], r["fc_code"], r["horizon"]): r for r in map(sel2_view.row_dict, v.rows20(v.keys))}
    assert "he_so_le" not in off[("S1", "BD", 2)] and off[("S1", "BD", 2)]["forecast_used"] == 2


def test_a_stale_file_of_the_next_day_does_not_give_its_pin_to_the_pages(scenario):
    """A STALE file of day D+1 carries the refresh_run_id of run R1 (forecast day D): the pages of R1 take the pin of the
    file of THEIR day D (export_avg's rule), whichever file is newer."""
    _store_learning()
    res = _export()
    with db.tx() as c:
        c.row_factory = None
        cols = [r[1] for r in c.execute("PRAGMA table_info(export_runs)")]
        row = dict(zip(cols, c.execute("SELECT * FROM export_runs WHERE id=?", (res["id"],)).fetchone()))
        assert row["refresh_run_id"] == "R1" and row["forecast_date"][:10] == D.isoformat()
        stale = {**row, "id": "EXP-STALE-NEXT", "forecast_date": (D + timedelta(days=1)).isoformat(), "version": 1,
                 "created_at": "2099-01-01T00:00:00+00:00", "summary_json": json.dumps({"forecast_date": "x"})}
        c.execute(f"INSERT INTO export_runs({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  [stale[k] for k in cols])
    sel2_view.clear_cache()
    with db.read() as c:
        h = adjust.for_run(c, {"id": "R1", "forecast_date": D.isoformat(), "scope_key": SCOPE})
        assert h is not None and h.run_id == "HL-T1"                       # the pin of the file of day D
        assert sel2_view.view(c, "R1").hol is not None
        # and a run whose own day has no file follows the settings, even though another day's file exists for it
        h2 = adjust.for_run(c, {"id": "R1", "forecast_date": (D + timedelta(days=2)).isoformat(), "scope_key": SCOPE})
        assert h2 is not None and h2.today == D + timedelta(days=2)


def test_view_of_a_file_without_factors_stays_without(scenario):
    export.write_daily_export(D, scope_key=SCOPE)                       # written before any learning: no holiday block
    _store_learning()                                                   # learned afterwards: the old file's page unchanged
    sel2_view.clear_cache()
    with db.read() as c:
        assert sel2_view.view(c, "R1").hol is None


def test_a_load_failure_flags_the_file_but_writes_it(scenario, monkeypatch):
    base = _book(_export())
    def boom(*a, **k):
        raise RuntimeError("no table")
    monkeypatch.setattr(adjust, "load", boom)
    res = export.write_daily_export(D, scope_key=SCOPE)
    assert "HOLIDAY_LOAD_FAILED" in res["flags"]
    a, b = base, _book(res)              # TOM_TAT lists the flag: only the sheets are compared
    for n in [n for n in a if n.startswith("DU_BAO_")]:
        assert a[n] == b[n]


@pytest.mark.parametrize("horizon", [20, 31])
def test_a_failure_while_building_the_tables_does_not_lose_the_file(scenario, monkeypatch, horizon):
    """The table of a target day fails midway (the 5th day): the factors are dropped for the whole file (numbers of the
    model, flag HOLIDAY_LOAD_FAILED), the file is written; the same failure on a page shows the model's numbers."""
    base = _book(_export(horizon))
    _store_learning()
    real = adjust.Holiday._calc
    calls = {"n": 0}

    def flaky(self, td, keys):
        calls["n"] += 1
        if td == D + timedelta(days=4):
            raise RuntimeError("table of the 5th day")
        return real(self, td, keys)
    monkeypatch.setattr(adjust.Holiday, "_calc", flaky)
    res = export.write_daily_export(D, scope_key=SCOPE)
    assert "HOLIDAY_LOAD_FAILED" in res["flags"] and calls["n"] > 0
    assert "holiday" not in _summary(res)
    got = _book(res)
    for n in [n for n in base if n.startswith("DU_BAO_")]:
        assert got[n] == base[n], n                                   # exactly the numbers of the model
    sel2_view.clear_cache()
    with db.read() as c:
        v = sel2_view.view(c, "R1")                                   # no Excel pin for this run? it follows the file: none
        assert v.hol is None


def test_a_page_whose_tables_fail_shows_the_model_numbers(scenario, monkeypatch):
    _store_learning()
    real = adjust.Holiday._calc

    def flaky(self, td, keys):
        if td == D + timedelta(days=3):
            raise RuntimeError("boom")
        return real(self, td, keys)
    monkeypatch.setattr(adjust.Holiday, "_calc", flaky)
    sel2_view.clear_cache()
    with db.read() as c:
        v = sel2_view.view(c, "R1")                                   # a run without an Excel: follows the settings
        assert v.hol is None
        assert "he_so_le" not in sel2_view.row_dict(next(iter(v.rows20(v.keys))))


# ------------------------------------------------------------------ missing / 0 open hours are normal for the holiday module
def test_open_hours_are_not_used_by_the_holiday_learning(tmp_path):
    """The history cache and the learning read only day x FC x SKU quantities: a source that writes 0 (or nothing) for the
    open hours of 12/2024 - 06/01/2025 cannot make the load or the learning fail; no holiday module mentions them."""
    from app.bq import connector
    src = inspect.getsource(connector._daily_agg_sql) + inspect.getsource(connector._lines_sql)
    assert "open_hour" not in src.lower() and "total_open_hours" not in src.lower()
    for p in (Path(history.__file__).parent).glob("*.py"):
        assert "open_hour" not in p.read_text(encoding="utf-8").lower(), p.name
    # a fake source: days 12/2024 .. 06/01/2025 = rows with qty 0 (open hours 0 / NULL upstream), later days with sales
    start, end = date(2024, 12, 1), date(2025, 3, 31)

    def fetch(s, e, sink=None, dry_run_only=False, ignore_read_floor=False):
        if dry_run_only:
            return {"estimated_bytes": 1000, "cap_bytes": 5_000_000_000}
        rows, d = [], s
        while d <= e:
            for i in range(30):
                closed = d <= date(2025, 1, 6)
                rows.append((d.isoformat(), f"F{i % 2}", f"S{i:03d}", 0.0 if closed else 5.0 + i, 0 if closed else 2))
            d += timedelta(days=1)
        sink(rows)
        return {"rows": len(rows), "qty": sum(r[3] for r in rows)}
    hp = tmp_path / "le" / "history.sqlite"
    history.shutil.disk_usage = lambda p: type("U", (), {"total": 10 ** 12, "used": 0, "free": 500 * 1024 ** 3})()
    out = history.load_range(start, end, path=hp, fetch=fetch)
    assert out and history.coverage(hp)["n_days"] == (end - start).days + 1
    df = history.read_frame(hp)
    M = hl.build_matrix(df, np.datetime64(start, "D"), np.datetime64(end, "D"))
    assert np.isfinite(M.q).all() and M.rows_missing_qty == 0                                     # closed days are 0, never NaN, never an error
    cal = [(TYPE, np.datetime64("2025-01-28", "D"), 3)]
    p = hl.Params()
    obs = hl.observe_holiday(M, TYPE, cal[0][1], 3, hl.excluded_days(cal, p), p)
    lt = hl.learn_type([obs], p)                                        # runs without an error or a warning
    assert lt.holiday_type == TYPE
