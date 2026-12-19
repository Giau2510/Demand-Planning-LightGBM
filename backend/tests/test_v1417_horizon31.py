"""1.4.17 (Cach A): sel2_pipeline.horizon_days (20 default, 31 optional) - the daily Excel with 31 days per SKU x FC.
Days 21..31 use the weekly rule of days 8..20 (template = the row with horizon (h - 1) % 7 + 1); days 1..20 stay cell by
cell; a warehouse over the sheet limit at 31 days makes the WHOLE file fall back to 20 days (flag). Integration with
fakes (isolated temporary database and data folder, rows inserted directly)."""
import logging
from datetime import timedelta

import pytest

from app import paths
from app import settings_registry as reg
from app import settings_service as ss
from app.ml.sel2 import export
from test_v140_t6_export import D, SCOPE
from test_v144_excel20 import _cells, scenario  # noqa: F401  (fixture; tests/ on path)

KEYS = 11                                    # SKU x FC of the scenario (BD 5, HN 6)
TEMPLATE_SAME = ("sku_code", "ten_san_pham", "seller_code", "product_code", "fc_code", "nhom", "forecast_date",
                 "forecast_source", "avg_demand", "model_used", "raw_value", "model_version", "data_cutoff_date",
                 "is_stale", "flags")      # copied from the template row of horizon (h - 1) % 7 + 1


def _set(days: int) -> None:
    ss.update("sel2_pipeline", {"horizon_days": days}, note="tests: 1.4.17 horizon")


def _book(res: dict) -> dict:
    """{sheet: [[(type name, value) ...]]} of the file just written (read now: the next export renames it to _bo)."""
    return _cells(paths.data_dir() / res["path"])


def _by_key(book: dict) -> dict:
    """{(sku, fc): [row dict by horizon]} of every DU_BAO_* sheet, values with their types."""
    out: dict = {}
    for name, rows in book.items():
        if not name.startswith("DU_BAO_"):
            continue
        head = [v for _, v in rows[0]]
        for r in rows[1:]:
            x = dict(zip(head, r))
            out.setdefault((x["sku_code"][1], x["fc_code"][1]), []).append(x)
    return out


def _tom_tat(book: dict) -> dict:
    return {r[0][1]: r[1][1] for r in book["TOM_TAT"][1:]}


# ------------------------------------------------------------------ the setting
def test_default_is_20_and_only_20_or_31_are_accepted(sel2_on):
    assert export.H_ALL == 20 and export.H_MAX == 31
    assert ss.Sel2PipelineSettings().horizon_days == 20 and ss.get("sel2_pipeline").horizon_days == 20
    assert export.horizon_days() == 20
    for bad in (0, 7, 19, 21, 30, 32, 62, "31x", None, True):
        with pytest.raises(ValueError):
            _set(bad)
        assert ss.get("sel2_pipeline").horizon_days == 20
    _set(31)
    assert ss.get("sel2_pipeline").horizon_days == 31 and export.horizon_days() == 31
    _set(20)
    assert export.horizon_days() == 20
    with ss.db.read() as c:                                    # the change is in the settings history
        n = c.execute("SELECT COUNT(*) FROM settings_history WHERE section='sel2_pipeline'").fetchone()[0]
    assert n >= 3


def test_registry_entry_is_a_choice_of_two_values():
    e = reg.entry("sel2_pipeline", "horizon_days")
    assert e is not None and e.risk == "PURCHASE" and reg.editable(e) and reg.exportable(e)
    assert "31" in e.desc_vi and "31" in e.desc_en and "HORIZON_31_TO_20_ROW_LIMIT" in e.desc_en
    assert reg.constraints("sel2_pipeline", "horizon_days")["choices"] == [20, 31]
    assert reg.classification()["sel2_pipeline"]["horizon_days"] == "REGISTRY"


# ------------------------------------------------------------------ 31 days = 20 days + 11 weekly rows
def test_31_day_file_keeps_the_20_day_cells_and_repeats_the_week(scenario):
    r20 = export.write_daily_export(D, scope_key=SCOPE)
    b20 = _book(r20)
    _set(31)
    r31 = export.write_daily_export(D, scope_key=SCOPE)
    b31 = _book(r31)
    assert r20["n_rows"] == KEYS * 20 and r31["n_rows"] == KEYS * 31
    assert r31["summary"]["layout"]["sheets"] == {"DU_BAO_BD": 5 * 31, "DU_BAO_HN": 6 * 31}
    k20, k31 = _by_key(b20), _by_key(b31)
    assert set(k20) == set(k31) and len(k31) == KEYS
    i_h = "horizon"
    for key, rows in k31.items():
        assert [r[i_h][1] for r in rows] == list(range(1, 32)), key           # exactly 31 rows, in order
        old = k20[key]
        assert len(old) == 20
        for a, b in zip(old, rows[:20]):                                       # days 1..20: cell by cell, with types
            assert a == b, (key, a[i_h], a, b)
        for h in range(21, 32):
            row, tmpl = rows[h - 1], rows[(h - 1) % 7]
            assert row["target_date"][1] == D + timedelta(days=h - 1) or row["target_date"][1].date() == D + timedelta(days=h - 1)
            assert row["cach_tinh"][1] == "UOC_TINH_THEO_TUAN"
            for c in TEMPLATE_SAME:
                assert row[c] == tmpl[c], (key, h, c)
            if h >= 15:                                                        # rows 21..31 = the rows 7 days earlier
                prev = rows[h - 8]
                for c in row:
                    if c not in ("target_date", "horizon"):
                        assert row[c] == prev[c], (key, h, c)
    # TOM_TAT: the 31-day layout texts, the counts of the rows
    t = _tom_tat(b31)
    assert t["layout"] == export.LAYOUT_31 and t["horizon_8_31"] == export.NOTE_8_31 and "horizon_8_20" not in t
    assert t["horizon_days"] == 31 and t["horizon_days_configured"] == 31
    assert t["rows:DU_BAO_BD"] == 5 * 31 and t["rows:DU_BAO_HN"] == 6 * 31
    assert "8-31" in export.NOTE_8_31 and "UOC_TINH_THEO_TUAN" in export.NOTE_8_31
    t20 = _tom_tat(b20)                                                        # the 20-day TOM_TAT has no new key
    assert t20["layout"] == export.LAYOUT_20 and "horizon_days" not in t20 and "horizon_8_20" in t20


def test_forecast_used_rules_hold_for_days_21_to_31(scenario):
    _set(31)
    book = _book(export.write_daily_export(D, scope_key=SCOPE))
    k = _by_key(book)
    for key in (("S8", "BD"), ("MEDX.X", "HN")):                               # LIGHTGBM outside the run scope -> 0
        for r in k[key][20:]:
            assert r["forecast_used"][1] == 0 and r["fallback_reason"][1] == "NGOAI_PHAM_VI_GAN_0", (key, r["horizon"])
    s1 = k[("S1", "BD")]                                                       # raw (h - 0.4), h1 = 0.1 (rounds to 0)
    for h in range(8, 32):
        tpl = (h - 1) % 7 + 1
        raw = 0.1 if tpl == 1 else tpl - 0.4
        want = export._roundup(raw)
        assert s1[h - 1]["raw_value"][1] == raw
        assert s1[h - 1]["forecast_used"][1] == want and type(s1[h - 1]["forecast_used"][1]) is int
        assert s1[h - 1]["lightgbm_forecast"][1] == export.round_lgbm(raw)
    assert [s1[h - 1]["forecast_used"][1] for h in (22, 29)] == [0, 0]
    for key, rows in k.items():                                                # never blank, always a whole number >= 0
        for r in rows:
            v = r["forecast_used"][1]
            assert type(v) is int and v >= 0, (key, r["horizon"], v)


# ------------------------------------------------------------------ the sheet-limit guard
def test_effective_horizon_limits_at_the_real_sheet_limit():
    assert export.ROW_LIMIT == 1_048_575
    keys = lambda n: [(f"S{i}", "BD") for i in range(n)] + [("X", "HN")]
    e = export.effective_horizon(keys(33_825), configured=31)
    assert (e["configured"], e["effective"], e["fallback"], e["warn"]) == (31, 31, False, True)   # 33,825 x 31 = 1,048,575
    e = export.effective_horizon(keys(33_826), configured=31)
    assert (e["effective"], e["fallback"], e["warn"], e["max_sku_fc"]) == (20, True, True, 33_826)
    e = export.effective_horizon(keys(32_499), configured=31)
    assert (e["effective"], e["warn"]) == (31, False)
    assert export.effective_horizon(keys(32_500), configured=31)["warn"] is True
    e = export.effective_horizon(keys(60_000), configured=20)                  # 20 days: no guard of its own here
    assert (e["effective"], e["fallback"], e["warn"]) == (20, False, False)


def test_over_the_limit_the_whole_file_falls_back_to_20_days(scenario, monkeypatch, caplog):
    _set(31)
    monkeypatch.setattr(export, "ROW_LIMIT", 6 * 31 - 1)                       # HN has 6 SKU x FC: 186 > 185
    with caplog.at_level(logging.WARNING, logger="df.sel2.export"):
        res = export.write_daily_export(D, scope_key=SCOPE)
    assert res["n_rows"] == KEYS * 20 and export.FLAG_HORIZON_FALLBACK in res["flags"]
    assert any(getattr(r, "ctx", {}).get("flag") == export.FLAG_HORIZON_FALLBACK for r in caplog.records)
    book = _book(res)
    assert {len(v) for v in _by_key(book).values()} == {20}                    # never a mix: every key has 20 rows
    t = _tom_tat(book)
    assert export.FLAG_HORIZON_FALLBACK in t["file_flags"] and t["layout"] == export.LAYOUT_20
    assert t["horizon_days"] == 20 and t["horizon_days_configured"] == 31 and "horizon_8_31" not in t
    with ss.db.read() as c:
        flags = c.execute("SELECT flags FROM export_runs").fetchone()[0]
    assert export.FLAG_HORIZON_FALLBACK in flags


def test_at_the_limit_31_days_are_kept_and_the_early_warning_is_logged(scenario, monkeypatch, caplog):
    _set(31)
    monkeypatch.setattr(export, "ROW_LIMIT", 6 * 31)                           # exactly fits
    monkeypatch.setattr(export, "WARN_SKU_FC_31", 6)
    with caplog.at_level(logging.WARNING, logger="df.sel2.export"):
        res = export.write_daily_export(D, scope_key=SCOPE)
    assert res["n_rows"] == KEYS * 31 and export.FLAG_HORIZON_FALLBACK not in res["flags"]
    warns = [r for r in caplog.records if "31-day layout" in r.getMessage()]
    assert len(warns) == 1 and warns[0].ctx["max_sku_fc"] == 6 and warns[0].ctx["flag"] is None


def test_20_days_configured_logs_and_flags_nothing_new(scenario, monkeypatch, caplog):
    monkeypatch.setattr(export, "ROW_LIMIT", 10)                               # irrelevant at 20 days
    with caplog.at_level(logging.WARNING, logger="df.sel2.export"):
        res = export.write_daily_export(D, scope_key=SCOPE)
    assert res["n_rows"] == KEYS * 20 and "horizon" not in res["summary"] and export.FLAG_HORIZON_FALLBACK not in res["flags"]
    assert not [r for r in caplog.records if "31-day" in r.getMessage()]


def test_temp_export_follows_the_setting(sel2_on):
    from test_v140_b6_bootstrap import SCOPE as B6_SCOPE, _store_candidates
    from test_v140_t6_export import _config
    _store_candidates(v33={("S1", "HN"): [2.3] * 7, ("S2", "BD"): [0.5] * 7}, scope=B6_SCOPE)
    _config([("S1", "HN", "LIGHTGBM", None)])
    _set(31)
    res = export.write_temp_export(D, groups={}, scope_key=B6_SCOPE)
    assert res["n_rows"] == 2 * 31
    rows = _by_key(_cells(paths.data_dir() / res["path"]))
    assert [r["horizon"][1] for r in rows[("S1", "HN")]] == list(range(1, 32))
    assert [r["forecast_used"][1] for r in rows[("S1", "HN")]] == [3] * 31


# ------------------------------------------------------------------ golden: the 20-day TOM_TAT is the 1.4.16 one
# Key list and order written from _summary_rows of v1.4.16 (git show v1.4.16:backend/app/ml/sel2/export.py), not from the
# new code. Keys with a suffix after ":" are shown by their family (consecutive duplicates collapsed); keys in OPTIONAL
# appear only for some inputs (flags seen, open-hours lag, AVG reasons, GIAI_THICH sheet).
GOLDEN_TOM_TAT_1416 = [
    "forecast_date", "data_cutoff_date", "export_version", "export_time_utc", "export_time_vn", "trigger", "is_stale",
    "stale_reason", "file_flags", "refresh_run_id", "run_forecast_date", "previous_runs", "model_version", "sku_fc_total",
    "sku_fc_in_forecast_scope", "sku_fc_configured_lightgbm", "sku_fc_configured_lightgbm_not_in_file", "rows_total",
    "rows_fallback_reason", "rows_flag", "sku_fc_avg_reason", "sku_fc_model_used", "fallback_window", "sku_fc_fallback",
    "fallback_pct_all_sku_fc", "sku_fc_open_in_window", "fallback_pct_open_sku_fc", "sku_fc_fallback", "open_hours_lag_note",
    "avg_source_kind", "avg_source_table", "avg_source_modified", "avg_read_completed_at", "avg_seller_rule", "layout",
    "horizon_8_20", "rows", "sku_fc", "source", "generated_at"]
OPTIONAL_TOM_TAT = {"rows_flag", "sku_fc_avg_reason", "open_hours_lag_note", "fallback_window", "sku_fc_fallback",
                    "fallback_pct_all_sku_fc", "sku_fc_open_in_window", "fallback_pct_open_sku_fc"}


def test_20_day_tom_tat_keys_and_order_equal_v1416(scenario):
    res = export.write_daily_export(D, scope_key=SCOPE)
    keys = [r[0][1] for r in _book(res)["TOM_TAT"][1:]]
    fam = []
    for k in keys:
        f = k.split(":")[0]
        if not fam or fam[-1] != f:
            fam.append(f)
    assert fam == [g for i, g in enumerate(GOLDEN_TOM_TAT_1416)
                   if g not in OPTIONAL_TOM_TAT or g in fam]
    assert {"layout", "horizon_8_20"} <= set(fam) and not {"horizon_days", "horizon_8_31"} & set(keys)
    assert [k for k in keys if k.startswith("horizon")] == ["horizon_8_20"]
