"""Holiday effect: app.holiday.store (learned factors in app.db tables of migration 0014 and in a CSV folder).
Temporary databases and folders only; synthetic data."""
import dataclasses
import json
import math
import sqlite3

import numpy as np
import pandas as pd
import pytest

from app import db
from app.holiday import learn as hl
from app.holiday import store

S1, S2, L = np.datetime64("2025-01-28"), np.datetime64("2026-02-14"), 5
S27 = np.datetime64("2027-02-04")
D0, D1 = np.datetime64("2024-12-01"), np.datetime64("2026-03-31")
CAL_AM = [("Tết Âm lịch", S1, L), ("Tết Âm lịch", S2, L)]
CAL_DL = [("Tết Dương lịch", np.datetime64("2025-01-01"), 1), ("Tết Dương lịch", np.datetime64("2026-01-01"), 1)]
CALENDAR = [  # seed-CSV form (holiday_type, date_from, date_to)
    {"year": 2025, "holiday_type": "Tết Dương lịch", "date_from": "2025-01-01", "date_to": "2025-01-01"},
    {"year": 2025, "holiday_type": "Tết Âm lịch", "date_from": "2025-01-28", "date_to": "2025-02-01"},
    {"year": 2026, "holiday_type": "Tết Dương lịch", "date_from": "2026-01-01", "date_to": "2026-01-01"},
    {"year": 2026, "holiday_type": "Tết Âm lịch", "date_from": "2026-02-14", "date_to": "2026-02-18"},
    {"year": 2027, "holiday_type": "Tết Dương lịch", "date_from": "2027-01-01", "date_to": "2027-01-01"},
    {"year": 2027, "holiday_type": "Tết Âm lịch", "date_from": "2027-02-04", "date_to": "2027-02-08"},
]
EFFECT = {-2: 1.5, -1: 1.5, **{k: 0.1 for k in range(L)}, L: 1.3, L + 1: 1.3}
WEEK = np.array([1.0, 1.1, 1.0, 0.9, 1.2, 0.8, 0.5])


def _synth(n=240, seed=0):
    rng = np.random.default_rng(seed)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    lam = rng.uniform(5, 80, n)[:, None] * WEEK[hl._weekday(dates)][None, :]
    for _t, s, _l in CAL_AM:
        for k, f in EFFECT.items():
            lam[:, int((s - D0).astype(int)) + k] *= f
    lam[:20] *= 0.2                                  # a few small SKUs: group level
    q = rng.poisson(lam).astype(np.float32)
    keys = [(f"F{i % 2}", f"S{i:04d}") for i in range(n)]
    keys[1] = ("F1", "NA")                           # an SKU code pandas would read as missing by default
    return hl.SeriesMatrix(dates, keys, q)


def _learn(M, cal, p=None):
    p = p or hl.Params()
    ex = hl.excluded_days(cal, p)
    return hl.learn_type([hl.observe_holiday(M, t, s, n, ex, p) for t, s, n in cal], p)


@pytest.fixture(scope="module")
def learned():
    M = _synth()
    am = _learn(M, CAL_AM)
    dl = _learn(M, CAL_DL, hl.Params(kappa_sku=math.inf))
    assert am.window is not None and len(am.sku_multipliers) and am.sku_multipliers["own_level"].any()
    assert not am.sku_multipliers["own_level"].all()
    return M, [am, dl]


def _targets(M):
    days = np.arange(np.datetime64("2026-12-20"), np.datetime64("2027-02-20"), dtype="datetime64[D]")
    keys = M.keys + [("F0", "UNKNOWN_SKU")]
    return pd.DataFrame({"target_date": np.repeat(days, len(keys)),
                         "fc_code": [k[0] for k in keys] * len(days), "sku_code": [k[1] for k in keys] * len(days),
                         "raw_value": np.linspace(0, 30, len(keys) * len(days))})


def _applied(learned_list, targets, today="2026-12-20"):
    return [hl.apply_factors(lt, targets, store.calendar_tuples(CALENDAR), today) for lt in learned_list]


def _same_learned(a: hl.LearnedType, b: hl.LearnedType, measured=True):
    assert a.holiday_type == b.holiday_type and a.window == b.window and a.years == b.years
    assert a.last_data_day == b.last_data_day and a.params == b.params
    cols = hl.GROUP_COLS if measured else [c for c in hl.GROUP_COLS if c not in ("factor", "n_years")]
    key = ["level", "fc_id", "abc", "rel_day"]

    def norm(gf):
        g = gf[cols].copy()
        for c in ("fc_id", "abc"):
            g[c] = [store._txt(v) for v in g[c]]
        return g.sort_values(key).reset_index(drop=True)
    pd.testing.assert_frame_equal(norm(a.group_factors), norm(b.group_factors), check_dtype=False)
    sk = ["fc_id", "sku_id", "phase"]
    pd.testing.assert_frame_equal(a.sku_multipliers.sort_values(sk).reset_index(drop=True),
                                  b.sku_multipliers.sort_values(sk).reset_index(drop=True), check_dtype=False)
    pd.testing.assert_frame_equal(a.sku_abc.reset_index(drop=True), b.sku_abc.reset_index(drop=True),
                                  check_dtype=False)


def _db(tmp_path):
    path = tmp_path / "store.db"
    db.migrate(path)
    return db.connect(path)


# --- migration 0014: abc of the SKU multipliers

def test_migration_sku_multipliers_have_abc(tmp_path):
    c = _db(tmp_path)
    try:
        cols = {r[1]: (r[2], r[3], r[4], r[5]) for r in c.execute("PRAGMA table_info(holiday_sku_multipliers)")}
        assert cols["abc"] == ("TEXT", 1, "''", 0)
        c.execute("INSERT INTO holiday_sku_multipliers(run_id, holiday_type, fc_id, sku_id, phase, multiplier) "
                  "VALUES ('R', 'T', 'F', 'S', 'PRE', 1.2)")
        assert c.execute("SELECT abc FROM holiday_sku_multipliers").fetchone()[0] == ""
    finally:
        c.close()


# --- DB round trip

def test_write_read_round_trip_gives_the_same_factors(tmp_path, learned):
    M, lts = learned
    c = _db(tmp_path)
    try:
        res = store.write_learned(c, "RUN-1", "BIGQUERY", lts, CALENDAR, {"source": "test", "kappa": math.inf})
        assert res["types"] == ["Tết Âm lịch", "Tết Dương lịch"]
        n_gf = sum(len(lt.group_factors) for lt in lts)
        n_sm = sum(len(lt.sku_multipliers) for lt in lts)
        assert res["n_factors"] == n_gf and res["n_sku_multipliers"] == n_sm
        assert c.execute("SELECT COUNT(*) FROM holiday_factors").fetchone()[0] == n_gf
        assert c.execute("SELECT COUNT(*) FROM holiday_sku_multipliers").fetchone()[0] == n_sm
        run = db.one(c, "SELECT * FROM holiday_learn_runs WHERE run_id='RUN-1'")
        assert run["status"] == "DONE" and run["scope_key"] == "BIGQUERY" and run["finished_at"]
        for col in ("params_json", "summary_json", "calendar_json"):        # strict JSON (no NaN / Infinity)
            json.loads(run[col], parse_constant=lambda x: pytest.fail(f"{col}: {x}"))
        cal = json.loads(run["calendar_json"])
        assert len(cal) == 6 and cal[1] == {"holiday_type": "Tết Âm lịch", "date_from": "2025-01-28",
                                            "date_to": "2025-02-01", "length": 5, "year": 2025}
        # holiday_factors.factor = the applied factor; the ABC class of each SKU x FC on its multiplier rows
        am = lts[0]
        gf = am.group_factors
        row = gf[(gf["level"] == "FC_ABC") & gf["in_window"]].iloc[0]
        got = c.execute("SELECT factor, in_window, confidence FROM holiday_factors WHERE holiday_type=? AND "
                        "level='FC_ABC' AND fc_id=? AND abc=? AND rel_day=?",
                        (am.holiday_type, row["fc_id"], row["abc"], int(row["rel_day"]))).fetchone()
        assert tuple(got) == (row["applied_factor"], 1, row["confidence"])
        abc = {(f, s): a for f, s, a in am.sku_abc.itertuples(index=False)}
        for f, s, a in c.execute("SELECT fc_id, sku_id, abc FROM holiday_sku_multipliers WHERE holiday_type=?",
                                 (am.holiday_type,)):
            assert a == abc[(f, s)]
        back = store.read_learned(c, "RUN-1")
    finally:
        c.close()
    assert [b.holiday_type for b in back] == [lt.holiday_type for lt in lts]
    for a, b in zip(lts, back):
        _same_learned(a, b)
    assert back[1].params.kappa_sku == math.inf
    assert back[0].diagnostics["n_sku_own"] == lts[0].diagnostics["n_sku_own"]
    t = _targets(M)
    for x, y in zip(_applied(lts, t), _applied(back, t)):
        pd.testing.assert_frame_equal(x, y)
    assert (_applied(lts, t)[0]["in_window"]).any()


def test_sku_abc_without_multiplier_rows_kept(tmp_path, learned):
    _M, lts = learned
    lt = lts[0]
    sm = lt.sku_multipliers
    first = sm.iloc[0]
    drop = (sm["fc_id"] == first["fc_id"]) & (sm["sku_id"] == first["sku_id"])
    lt2 = dataclasses.replace(lt, sku_multipliers=sm[~drop].reset_index(drop=True))
    c = _db(tmp_path)
    try:
        store.write_learned(c, "RUN-X", "BIGQUERY", [lt2], CALENDAR, {})
        back = store.read_learned(c, "RUN-X")[0]
    finally:
        c.close()
    _same_learned(lt2, back)
    assert ((back.sku_abc["fc_id"] == first["fc_id"]) & (back.sku_abc["sku_id"] == first["sku_id"])).sum() == 1


def test_latest_run_newest_first_with_rowid_tie_break(tmp_path, learned):
    _M, lts = learned
    c = _db(tmp_path)
    try:
        assert store.latest_run(c, "BIGQUERY") is None
        store.write_learned(c, "A", "BIGQUERY", lts[:1], CALENDAR, {}, started_at="2026-12-19T01:00:00+00:00")
        store.write_learned(c, "B", "BIGQUERY", lts[:1], CALENDAR, {}, started_at="2026-12-19T01:00:00+00:00")
        store.write_learned(c, "C", "IMP-1", lts[:1], CALENDAR, {}, started_at="2026-12-19T02:00:00+00:00")
        assert store.latest_run(c, "BIGQUERY")["run_id"] == "B"
        assert store.latest_run(c, "IMP-1")["run_id"] == "C"
        assert store.read_learned(c, "NONE") == []
    finally:
        c.close()


def test_write_is_all_or_nothing(tmp_path, learned):
    _M, lts = learned
    c = _db(tmp_path)
    try:
        store.write_learned(c, "R", "BIGQUERY", lts[:1], CALENDAR, {})
        before = [c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("holiday_learn_runs", "holiday_factors", "holiday_sku_multipliers")]
        with pytest.raises(sqlite3.IntegrityError):
            store.write_learned(c, "R", "BIGQUERY", lts, CALENDAR, {})
        bad = lts[0].group_factors.copy()
        bad.loc[0, "applied_factor"] = np.nan
        with pytest.raises(ValueError):
            store.write_learned(c, "R2", "BIGQUERY", [dataclasses.replace(lts[0], group_factors=bad)], CALENDAR, {})
        with pytest.raises(ValueError):
            store.write_learned(c, "R3", "BIGQUERY", [lts[0], lts[0]], CALENDAR, {})
        after = [c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for t in ("holiday_learn_runs", "holiday_factors", "holiday_sku_multipliers")]
        assert after == before
    finally:
        c.close()


# --- CSV folder

def test_csv_round_trip(tmp_path, learned):
    M, lts = learned
    files = store.to_csv_dir(lts, tmp_path / "f")
    assert [f.name for f in files] == ["group_factors.csv", "sku_multipliers.csv", "sku_abc.csv",
                                       "learned_meta.json"]
    back = store.from_csv_dir(tmp_path / "f")
    for a, b in zip(lts, back):
        _same_learned(a, b)
        assert not b.diagnostics.get("csv_fallback")
    assert "NA" in set(back[0].sku_abc["sku_id"])
    t = _targets(M)
    for x, y in zip(_applied(lts, t), _applied(back, t)):
        pd.testing.assert_frame_equal(x, y)


def test_csv_folder_of_validate_final(tmp_path, learned):
    """validate.py final writes group_factors.csv + sku_multipliers.csv + diagnostics_final.json only."""
    _M, lts = learned
    out = tmp_path / "v"
    out.mkdir()
    pd.concat([lt.group_factors for lt in lts]).to_csv(out / "group_factors.csv", index=False, encoding="utf-8-sig")
    pd.concat([lt.sku_multipliers for lt in lts if len(lt.sku_multipliers)]).to_csv(
        out / "sku_multipliers.csv", index=False, encoding="utf-8-sig")
    diag = {lt.holiday_type: {"window": list(lt.window) if lt.window else None, "years": lt.years} for lt in lts}
    (out / "diagnostics_final.json").write_text(json.dumps(diag, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        store.from_csv_dir(out)                          # the calendar is needed for last_data_day
    back = store.from_csv_dir(out, CALENDAR)
    for a, b in zip(lts, back):
        assert b.diagnostics["csv_fallback"] is True and b.window == a.window and b.years == a.years
        assert b.sku_abc.empty
        assert b.last_data_day < S27 and b.last_data_day >= a.last_data_day - hl._td(1)
    # the 2027 holiday is applied (FC level for every SKU: no ABC class in that folder)
    t = pd.DataFrame({"target_date": [S27], "fc_code": ["F0"], "sku_code": ["S0002"], "raw_value": [10.0]})
    r = hl.apply_factors(back[0], t, store.calendar_tuples(CALENDAR), "2026-12-20")
    assert bool(r["in_window"].iloc[0]) and r["he_so_le"].iloc[0] != 1.0
    (out / "diagnostics_final.json").write_text(json.dumps({k: {"window": v["window"]} for k, v in diag.items()}),
                                                encoding="utf-8")
    with pytest.raises(ValueError):
        store.from_csv_dir(out, CALENDAR)                # learned years unknown: refused


def test_calendar_forms_and_csv(tmp_path):
    want = [("Tết Âm lịch", np.datetime64("2027-02-04"), 5)]
    assert store.calendar_tuples([{"holiday_type": " Tết  Âm lịch", "date_from": "2027-02-04",
                                   "date_to": "2027-02-08"}]) == want
    assert store.calendar_tuples([("Tết Âm lịch", "2027-02-04", 5)]) == want
    assert store.calendar_tuples([{"type": "Tết Âm lịch", "S": np.datetime64("2027-02-04"), "L": 5}]) == want
    with pytest.raises(ValueError):
        store.calendar_tuples([{"holiday_type": "X", "date_from": "2027-02-04", "date_to": "2027-02-01"}])
    p = tmp_path / "cal.csv"
    p.write_text("year,holiday_type,date_from,date_to,note\n2027,Tết Âm lịch,2027-02-04,2027-02-09,x\n",
                 encoding="utf-8-sig")
    rows = store.read_calendar_csv(p)
    assert rows == [{"year": 2027, "holiday_type": "Tết Âm lịch", "date_from": "2027-02-04",
                     "date_to": "2027-02-09", "note": "x"}]
