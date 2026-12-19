"""Holiday effect: the daily A/B snapshot (scripts/le/daily_ab_snapshot.py): only the rows inside a learned window, B equal
to the parallel workbook, exit code 3 while the official Excel is not ready, actuals + metrics on a tiny DB, atomic
rewrite, sheet splitting. Synthetic official Excel + factors in temporary folders (integration with fakes)."""
import importlib.util
import json
import os
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from app.holiday import learn as hl
from app.holiday import parallel_export as pe
from app.holiday import store
from app.ml.accuracy_report import classify_cells
from app.ml.sel2.xlsx_stream import Sheet, write_xlsx

S1, S2, L = np.datetime64("2025-01-28"), np.datetime64("2026-02-14"), 5
D0, D1 = np.datetime64("2024-12-01"), np.datetime64("2026-03-31")
CAL = [("Tết Âm lịch", S1, L), ("Tết Âm lịch", S2, L)]
CALENDAR = [
    {"year": 2025, "holiday_type": "Tết Âm lịch", "date_from": "2025-01-28", "date_to": "2025-02-01"},
    {"year": 2026, "holiday_type": "Tết Âm lịch", "date_from": "2026-02-14", "date_to": "2026-02-18"},
    {"year": 2027, "holiday_type": "Tết Âm lịch", "date_from": "2027-02-04", "date_to": "2027-02-08"},
]
EFFECT = {-2: 1.5, -1: 1.5, **{k: 0.1 for k in range(L)}, L: 1.3, L + 1: 1.3}
WEEK = np.array([1.0, 1.1, 1.0, 0.9, 1.2, 0.8, 0.5])
TODAY = date(2027, 1, 31)
DAYS = [TODAY + timedelta(days=i) for i in range(13)]      # 31/01 .. 12/02; the window k=-2..6 = 02/02 .. 10/02
IN_WINDOW = {d for d in DAYS if date(2027, 2, 2) <= d <= date(2027, 2, 10)}
N_SKU = 60
YMD = f"{TODAY:%Y%m%d}"
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "le" / "daily_ab_snapshot.py"


@pytest.fixture(scope="module")
def learned():
    rng = np.random.default_rng(0)
    dates = np.arange(D0, D1 + hl._td(1), dtype="datetime64[D]")
    n = 200
    lam = rng.uniform(5, 80, n)[:, None] * WEEK[hl._weekday(dates)][None, :]
    for _t, s, _l in CAL:
        for k, f in EFFECT.items():
            lam[:, int((s - D0).astype(int)) + k] *= f
    M = hl.SeriesMatrix(dates, [(f"F{i % 2}", f"S{i:04d}") for i in range(n)], rng.poisson(lam).astype(np.float32))
    p = hl.Params()
    exd = hl.excluded_days(CAL, p)
    lt = hl.learn_type([hl.observe_holiday(M, t, s, ln, exd, p) for t, s, ln in CAL], p)
    assert lt.window == (-2, L + 1)
    return lt


@pytest.fixture(scope="module")
def m():
    spec = importlib.util.spec_from_file_location("le_daily_ab_snapshot", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.NOTIFY_SCRIPT = None                       # a test never sends a real notification (toast / phone)
    return mod


def _official_rows(fc):
    rng = np.random.default_rng(1 if fc == "F0" else 2)
    rows = []
    for j in range(N_SKU):
        sku = f"S{2 * j + (0 if fc == 'F0' else 1):04d}" if j < N_SKU - 1 else "MEDX.NEW-1"   # last: not learned
        kind = "OASPMMM"[j % 7]                # M model, P previous run, O outside scope, A AVG_DEMAND, S stale
        for h, td in enumerate(DAYS, start=1):
            raw = float(rng.choice([0.15, 0.2, 1.0, 2.0, 7.3, 15.2, 40.0])) if j % 3 else \
                float(np.round(rng.uniform(0, 30), 4))
            src, reason, lg = "LIGHTGBM", None, raw
            if kind == "O":
                reason, raw, lg, used = pe.REASON_OUT_ZERO, None, None, 0
            elif kind == "A":
                src, used, raw, lg = "AVG_DEMAND", pe._roundup(3.4), None, None
            elif kind == "S":
                reason, raw, lg, used = "STALE", None, None, pe._roundup(3.4)
            else:
                reason = pe.REASON_PREVIOUS if kind == "P" else None
                used = pe._roundup(raw)
            rows.append([sku, f"Ten {sku}", "S", sku, fc, "G1", TODAY, td, h, None if lg is None else int(round(lg)),
                         3.4, src, used, reason, "V33" if raw is not None else None, raw, "MV-1",
                         TODAY - timedelta(days=1), 0, None, "SEL2"])
    return rows


def _write_official(path: Path, fcs=("F0", "F1")):
    path.parent.mkdir(parents=True, exist_ok=True)
    sheets = []
    for fc in fcs:
        rows = _official_rows(fc)
        sheets.append(Sheet(f"DU_BAO_{fc}", list(pe.OFFICIAL_COLUMNS20), rows, len(rows), freeze_header=True))
    summ = [["forecast_date", str(TODAY)], ["data_cutoff_date", str(TODAY - timedelta(days=1))]]
    sheets.append(Sheet("TOM_TAT", ["muc", "gia_tri"], summ))
    write_xlsx(path, sheets)


@pytest.fixture()
def env(tmp_path, learned):
    """data dir with the official Excel of TODAY (aged 10 min), factors, calendar, the run dir and the output dir."""
    data = tmp_path / "datadir"                    # not tmp_path/data: the conftest data dir lives there
    off = data / "exports" / "du_bao" / YMD / f"du_bao_{YMD}_v1.xlsx"
    _write_official(off)
    old = time.time() - 600
    os.utime(off, (old, old))
    fac = tmp_path / "factors"
    store.to_csv_dir([learned], fac)
    cal = tmp_path / "lich.csv"
    cal.write_text("year,holiday_type,date_from,date_to,note\n" + "".join(
        f"{r['year']},{r['holiday_type']},{r['date_from']},{r['date_to']},x\n" for r in CALENDAR), encoding="utf-8")
    (tmp_path / "run").mkdir()
    return {"tmp": tmp_path, "data": data, "official": off, "factors": fac, "calendar": cal, "run": tmp_path / "run",
            "out": tmp_path / "out"}


def _args(env, *extra, date=YMD):
    return ["--data-dir", str(env["data"]), "--date", date, "--factors-dir", str(env["factors"]),
            "--calendar", str(env["calendar"]), "--out-dir", str(env["out"]), "--run-dir", str(env["run"]),
            *extra]


def _sheets(path: Path) -> dict:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        out = {}
        for nm in wb.sheetnames:
            ws = wb[nm]
            ws.reset_dimensions()
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            w = len(rows[0]) if rows else 0
            out[nm] = [r + [None] * (w - len(r)) for r in rows]                    # empty cells are not written
        return out
    finally:
        wb.close()


def _du_rows(book: dict) -> list:
    return [r for nm, rows in book.items() if nm.startswith("DU_BAO_") for r in rows[1:]]


def _tree(p: Path) -> dict:
    return {str(f.relative_to(p)): (f.stat().st_size, f.stat().st_mtime_ns) for f in p.rglob("*") if f.is_file()}


# ------------------------------------------------------------------ snapshot
def test_snapshot_rows_are_the_window_rows_and_b_equals_parallel_export(m, env, learned):
    before = _tree(env["data"])
    assert m.main(_args(env, "--min-age", "0")) == 0
    assert _tree(env["data"]) == before                                  # nothing written into the data folder
    book = _sheets(env["out"] / f"{YMD}.xlsx")
    assert list(book) == ["TOM_TAT", "DU_BAO_F0", "DU_BAO_F1"]
    hdr = book["DU_BAO_F0"][0]
    assert tuple(hdr) == m.OUT_COLUMNS
    rows = _du_rows(book)
    assert rows and all(r[hdr.index("actual_qty")] is None for r in rows)
    tds = {r[hdr.index("target_date")].date() for r in rows}
    assert tds == IN_WINDOW                                              # only the days inside the learned window

    # the parallel workbook of the same official file: same rows, same B, same factor, rows with B == A included
    par = env["tmp"] / "par.xlsx"
    pe.build_parallel_workbook(env["official"], [learned], CALENDAR, par, TODAY, overwrite=True)
    pbook = _sheets(par)
    ph = pbook["DU_BAO_F0"][0]
    want = {}
    for nm in ("DU_BAO_F0", "DU_BAO_F1"):
        for r in pbook[nm][1:]:
            if r[ph.index("trong_khung")] == 1:
                want[(r[ph.index("sku_code")], r[ph.index("fc_code")], r[ph.index("target_date")].date())] = (
                    r[ph.index("forecast_used")], r[ph.index("forecast_used_le")], r[ph.index("he_so_le")],
                    r[ph.index("k")], r[ph.index("loai_le")])
    got = {}
    for r in rows:
        key = (r[hdr.index("sku_code")], r[hdr.index("fc_code")], r[hdr.index("target_date")].date())
        assert key not in got
        got[key] = (r[hdr.index("A_forecast_used")], r[hdr.index("B_forecast_with_holiday")],
                    r[hdr.index("factor")], r[hdr.index("rel_day")], r[hdr.index("holiday_type")])
    assert got.keys() == want.keys() and len(got) == 2 * N_SKU * len(IN_WINDOW)
    for key, g in got.items():                                           # factor: same value up to the last float digit
        w = want[key]
        assert (g[0], g[1], g[3], g[4]) == (w[0], w[1], w[3], w[4]) and g[2] == pytest.approx(w[2], rel=1e-12)
    assert any(a == b for a, b, *_ in got.values()) and any(a != b for a, b, *_ in got.values())
    assert not any(r[hdr.index("target_date")].date() not in IN_WINDOW for r in rows)

    summ = book["TOM_TAT"]
    info = {r[1]: r[17] for r in summ[1:] if r[0] == "THONG_TIN"}
    assert info["official_path"] == str(env["official"]) and info["official_size_bytes"] == str(
        env["official"].stat().st_size)
    assert info["factors_sha256"] == m.factors_hash(env["factors"]) and len(info["factors_sha256"]) == 64
    assert int(info["so_dong_ghi"]) == len(rows) and info["target_min"] == "2027-02-02"
    wins = [r for r in summ[1:] if r[0] == "KHUNG_LE"]
    assert [w[1] for w in wins] == [f"{learned.holiday_type} 2027-02-04"]
    assert wins[0][5] == len(rows) and wins[0][7] == sum(a for a, *_ in got.values())
    assert wins[0][8] == sum(b for _a, b, *_ in got.values())
    days = [r for r in summ[1:] if r[0] == "NGAY"]
    assert len(days) == 2 * len(IN_WINDOW) and sum(r[5] for r in days) == len(rows)


def test_limit_days_and_no_window_and_idempotent_rewrite(m, env):
    assert m.main(_args(env, "--min-age", "0", "--limit-days", "5")) == 0
    hz = [r for r in _du_rows(_sheets(env["out"] / f"{YMD}.xlsx"))]
    assert {r[4] for r in hz} == {3, 4, 5}                               # horizon 3..5 = 02/02 .. 02/04
    first = _sheets(env["out"] / f"{YMD}.xlsx")
    assert m.main(_args(env, "--min-age", "0", "--limit-days", "5")) == 0   # same day again: replaced atomically
    again = _sheets(env["out"] / f"{YMD}.xlsx")
    assert {k: v for k, v in again.items() if k != "TOM_TAT"} == {k: v for k, v in first.items() if k != "TOM_TAT"}
    assert not [p for p in env["out"].glob(".*") if p.is_file()]         # no temporary / spool file left
    # a day after the window is over: nothing written, exit 0
    other = env["data"] / "exports" / "du_bao" / "20270301"
    _write_official(other / "du_bao_20270301.xlsx")
    old = time.time() - 600
    os.utime(other / "du_bao_20270301.xlsx", (old, old))
    assert m.main(_args(env, "--min-age", "0", date="20270301")) == 0
    assert not (env["out"] / "20270301.xlsx").exists()


def test_sheet_split_small_limit(m, env, learned):
    cal_rows = store.read_calendar_csv(env["calendar"])
    out = env["tmp"] / "split" / f"{YMD}.xlsx"
    st = m.build_snapshot(env["official"], [learned], cal_rows, TODAY, out, factors=env["factors"], sheet_limit=100,
                          block_rows=50)
    n = 2 * N_SKU * len(IN_WINDOW)
    assert st["written"] and st["kept_rows"] == n
    book = _sheets(out)
    sizes = {nm: len(r) - 1 for nm, r in book.items() if nm != "TOM_TAT"}
    per = N_SKU * len(IN_WINDOW)                                          # 540 rows per kho -> 5 x 100 + 40
    want = {}
    for fc in ("F0", "F1"):
        want.update({f"DU_BAO_{fc}" + ("" if i == 0 else f"_{i + 1}"): min(100, per - 100 * i) for i in range(6)})
    assert sizes == want and per == 540
    info = {r[1]: r[17] for r in book["TOM_TAT"][1:] if r[0] == "THONG_TIN"}
    assert "DU_BAO_F0_2" in info["cat_sheet"]
    # same rows as one big sheet, same order
    out1 = env["tmp"] / "one" / f"{YMD}.xlsx"
    m.build_snapshot(env["official"], [learned], cal_rows, TODAY, out1, factors=env["factors"], block_rows=70)
    split_rows = [r for nm in ("DU_BAO_F0", *(f"DU_BAO_F0_{i}" for i in range(2, 7))) for r in book[nm][1:]]
    assert split_rows == _sheets(out1)["DU_BAO_F0"][1:]


# ------------------------------------------------------------------ readiness (exit code 3)
def test_exit_3_when_the_official_excel_is_missing_recent_or_locked(m, env):
    other = "20270101"
    assert m.main(_args(env, "--min-age", "0", date=other)) == 3          # no folder / file for that day
    assert not env["out"].joinpath(f"{other}.xlsx").exists()
    # written a moment ago
    now = time.time()
    os.utime(env["official"], (now - 5, now - 5))
    assert m.main(_args(env)) == 3
    old = now - 600
    os.utime(env["official"], (old, old))
    # an export still running (reserved / temporary file next to it)
    tmpf = env["official"].parent / f".du_bao_{YMD}_v2.reserved"
    tmpf.write_text("")
    assert m.main(_args(env)) == 3
    tmpf.unlink()
    # HEAVY_LOCK held by a live process / OPS_LOCK without a pid
    created = m._proc_info(os.getpid())[1]
    (env["run"] / "HEAVY_LOCK").write_text(json.dumps({"run": "night", "pid": os.getpid(), "pid_created": created}))
    assert m.main(_args(env)) == 3
    assert m.main(_args(env, "--ignore-locks")) == 0                       # a read-only job may ignore them
    (env["run"] / "HEAVY_LOCK").write_text(json.dumps({"run": "x", "pid": os.getpid(), "pid_created": (created or 1) + 1}))
    assert m.main(_args(env)) == 0                                         # pid reused by another process = no holder
    (env["run"] / "HEAVY_LOCK").write_text(json.dumps({"run": "x", "pid": 4_000_000, "pid_created": 1}))
    assert m.main(_args(env)) == 0                                         # holder gone
    (env["run"] / "OPS_LOCK").write_text(json.dumps({"session": "s", "job": "j"}))
    assert m.main(_args(env)) == 3
    (env["run"] / "OPS_LOCK").unlink()
    (env["run"] / "HEAVY_LOCK").write_text("{broken")
    assert m.main(_args(env)) == 3                                         # an unreadable lock is treated as held


def test_incomplete_workbook_is_exit_3_and_newest_version_is_chosen(m, env):
    day = env["official"].parent
    (day / f"du_bao_{YMD}.xlsx").write_bytes(b"x")
    (day / f"du_bao_{YMD}_v2.xlsx").write_bytes(b"not a workbook")
    (day / f"du_bao_{YMD}_v3_bo.xlsx").write_bytes(b"x")
    (day / f"du_bao_{YMD}_TAM.xlsx").write_bytes(b"x")
    assert m.newest_official(day, YMD).name == f"du_bao_{YMD}_v2.xlsx"
    old = time.time() - 600
    os.utime(day / f"du_bao_{YMD}_v2.xlsx", (old, old))
    assert m.main(_args(env, "--min-age", "0")) == 3                       # not a complete workbook (still written)
    (day / f"du_bao_{YMD}_v2.xlsx").unlink()
    assert m.newest_official(day, YMD).name == f"du_bao_{YMD}_v1.xlsx"
    assert m.newest_official(day.parent / "nope", YMD) is None


# ------------------------------------------------------------------ actuals, metrics
def _make_db(path: Path, learned, table="demand_daily", with_runs=True):
    """Actuals of 02/02..02/04: F0 loaded all 3 days, F1 loaded 02/02 and 02/04 only; some SKUs without a row (= 0)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    if table == "demand_daily":
        if with_runs:
            con.execute("CREATE TABLE forecast_refresh_runs (id TEXT PRIMARY KEY, scope_key TEXT NOT NULL, "
                        "status TEXT NOT NULL, created_at TEXT NOT NULL)")
            con.execute("INSERT INTO forecast_refresh_runs VALUES ('r1', 'BIGQUERY:x.y.z', 'PUBLISHED', '2027-01-30T01:00:00+00:00')")
        con.execute("CREATE TABLE demand_daily (scope_key TEXT NOT NULL, data_source TEXT, order_date TEXT NOT NULL, "
                    "sku_id TEXT NOT NULL, fc_id TEXT NOT NULL, qty REAL NOT NULL, n_orders INTEGER, loaded_at TEXT, "
                    "PRIMARY KEY (scope_key, order_date, sku_id, fc_id))")
    else:
        con.execute("CREATE TABLE daily (order_date TEXT NOT NULL, fc_code TEXT NOT NULL, sku_code TEXT NOT NULL, "
                    "qty REAL, n_orders INTEGER, PRIMARY KEY (order_date, fc_code, sku_code)) WITHOUT ROWID")
    rng = np.random.default_rng(7)
    for d in ("2027-02-02", "2027-02-03", "2027-02-04"):
        for fc in ("F0", "F1"):
            if fc == "F1" and d == "2027-02-03":
                continue
            for j in range(N_SKU - 1):
                if j % 5 == 0:
                    continue                                              # loaded day, no row: demand 0
                sku = f"S{2 * j + (0 if fc == 'F0' else 1):04d}"
                q = float(rng.integers(1, 40))
                if table == "demand_daily":
                    con.execute("INSERT INTO demand_daily VALUES (?,?,?,?,?,?,?,?)",
                                ("BIGQUERY:x.y.z", "BIGQUERY", d, sku, fc, q, 1, "t"))
                    con.execute("INSERT INTO demand_daily VALUES (?,?,?,?,?,?,?,?)",     # never read (other scopes)
                                ("DEMO-1", "DEMO", d, sku, fc, 9999.0, 1, "t"))
                    if with_runs:
                        con.execute("INSERT INTO demand_daily VALUES (?,?,?,?,?,?,?,?)",
                                    ("BIGQUERY:x.y.other", "BIGQUERY", d, sku, fc, 5555.0, 1, "t"))
                else:
                    con.execute("INSERT INTO daily VALUES (?,?,?,?,?)", (d, fc, sku, q, 1))
    con.commit()
    con.close()


def _cells(path: Path):
    book = _sheets(path)
    h = book["DU_BAO_F0"][0]
    ix = {c: h.index(c) for c in h}
    return {(r[ix["sku_code"]], r[ix["fc_code"]], r[ix["target_date"]].date()): r for r in _du_rows(book)}, ix


def test_fill_actual_metrics_atomic_and_idempotent(m, env, learned, monkeypatch):
    assert m.main(_args(env, "--min-age", "0")) == 0
    day_file = env["out"] / f"{YMD}.xlsx"
    before, ix = _cells(day_file)
    db = env["data"] / "db" / "app.db"
    _make_db(db, learned)
    tree = _tree(env["data"])
    today = "20270205"                                                    # target days 02/02..02/04 are complete
    assert m.main(_args(env, "--fill-actual", date=today)) == 0
    assert _tree(env["data"]) == tree                                     # the DB was only read
    after, _ = _cells(day_file)
    assert after.keys() == before.keys()
    for k, r in after.items():
        b = before[k]
        assert [r[i] for i in range(len(r)) if i != ix["actual_qty"]] == [b[i] for i in range(len(b))
                                                                          if i != ix["actual_qty"]]   # A, B untouched
        td = k[2]
        if td > date(2027, 2, 4):
            assert r[ix["actual_qty"]] is None                            # not complete yet
        elif k[1] == "F1" and td == date(2027, 2, 3):
            assert r[ix["actual_qty"]] is None                            # that day is not loaded for F1
        else:
            assert r[ix["actual_qty"]] is not None
    # the rule of the tiny DB: no row on a loaded day = 0; only the published scope is read (other BIGQUERY scope and DEMO never)
    j0 = ("S0000", "F0", date(2027, 2, 2))
    assert after[j0][ix["actual_qty"]] == 0.0
    con = sqlite3.connect(db)
    exp = con.execute("SELECT SUM(qty) FROM demand_daily WHERE scope_key = 'BIGQUERY:x.y.z' AND order_date='2027-02-02' "
                      "AND fc_id='F0' AND sku_id='S0002'").fetchone()[0]
    con.close()
    assert after[("S0002", "F0", date(2027, 2, 2))][ix["actual_qty"]] == exp < 5555

    # metrics = the project rule on the filled cells
    rows = [r for r in after.values() if r[ix["actual_qty"]] is not None]
    A = np.array([r[ix["A_forecast_used"]] for r in rows], dtype=float)
    B = np.array([r[ix["B_forecast_with_holiday"]] for r in rows], dtype=float)
    act = np.array([r[ix["actual_qty"]] for r in rows], dtype=float)
    abcmap = m.abc_maps([learned])[learned.holiday_type]
    abc = [abcmap.get((r[ix["fc_code"]], r[ix["sku_code"]])) for r in rows]
    dA = float((classify_cells(A, act, abc) == "DUNG").mean())
    dB = float((classify_cells(B, act, abc) == "DUNG").mean())
    s2A = float(((classify_cells(A, act, abc) == "DUNG") & ~((act == 0) & (A > 0))).mean())
    s2B = float(((classify_cells(B, act, abc) == "DUNG") & ~((act == 0) & (B > 0))).mean())
    import csv
    with open(env["out"] / m.CSV_NAME, encoding="utf-8-sig", newline="") as f:
        csvrows = list(csv.DictReader(f))
    allr = [r for r in csvrows if r["pham_vi"] == "TAT_CA" and r["forecast_date"] == "2027-01-31"]
    assert len(allr) == 1
    r = allr[0]
    assert r["cua_so_le"].endswith(" 2027-02-04") and int(r["so_o"]) == len(rows) and int(r["so_ngay"]) == 3
    assert float(r["WAPE_A"]) == pytest.approx(np.abs(A - act).sum() / act.sum(), abs=1e-6)
    assert float(r["WAPE_B"]) == pytest.approx(np.abs(B - act).sum() / act.sum(), abs=1e-6)
    assert float(r["ty_le_A"]) == pytest.approx(A.sum() / act.sum(), abs=1e-6)
    assert float(r["ty_le_B"]) == pytest.approx(B.sum() / act.sum(), abs=1e-6)
    assert float(r["dung_A"]) == pytest.approx(dA, abs=1e-6) and float(r["dung_B"]) == pytest.approx(dB, abs=1e-6)
    assert float(r["dung_s2_A"]) == pytest.approx(s2A, abs=1e-6) and float(r["dung_s2_B"]) == pytest.approx(s2B, abs=1e-6)
    assert float(r["dung_s2_A"]) <= float(r["dung_A"]) and float(r["dung_s2_B"]) <= float(r["dung_B"])
    assert r["dat_dung_s2"] == str(int(round(s2B, 6) >= round(s2A, 6)))
    assert r["dat_WAPE"] == str(int(float(r["WAPE_B"]) < float(r["WAPE_A"])))
    assert [x for x in csvrows if x["pham_vi"] == "MO_HINH" and x["forecast_date"] == "TAT_CA"]
    tot = [x for x in csvrows if x["forecast_date"] == "TAT_CA" and x["pham_vi"] == "TAT_CA"]
    assert len(tot) == 1 and tot[0]["so_ngay"] == ""

    # second run: nothing new -> the file is not touched
    snap = (day_file.stat().st_size, day_file.stat().st_mtime_ns)
    assert m.main(_args(env, "--fill-actual", date=today)) == 0
    assert (day_file.stat().st_size, day_file.stat().st_mtime_ns) == snap
    # a later day fills the rest; --force rewrites
    assert m.main(_args(env, "--fill-actual", "--force", date=today)) == 0
    assert (day_file.stat().st_mtime_ns) != snap[1]

    # atomic rewrite: a failure while replacing leaves the old file byte for byte and no temporary file
    keep = day_file.read_bytes()
    monkeypatch.setattr(m.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        m.fill_file(day_file, m.load_actuals([date(2027, 2, 2)], db_path=db), date(2027, 2, 5), m.abc_maps([learned]),
                    force=True)
    monkeypatch.undo()
    assert day_file.read_bytes() == keep
    assert not [p for p in env["out"].glob(".*") if p.is_file()]


def test_history_source_gives_the_same_actuals_and_split_sheets_are_filled(m, env, learned):
    cal_rows = store.read_calendar_csv(env["calendar"])
    out_dir = env["out"]
    out_dir.mkdir()
    st = m.build_snapshot(env["official"], [learned], cal_rows, TODAY, out_dir / f"{YMD}.xlsx", factors=env["factors"],
                          sheet_limit=150)
    assert st["written"] and len(st["sheets"]) > 2
    hist = env["tmp"] / "history.sqlite"
    _make_db(hist, learned, table="daily")
    assert m.main(_args(env, "--fill-actual", "--history", str(hist), "--sheet-limit", "150", date="20270205")) == 0
    book = _sheets(out_dir / f"{YMD}.xlsx")
    assert sorted(book) == sorted(["TOM_TAT"] + list(st["sheets"]))
    h = book["DU_BAO_F0"][0]
    rows = _du_rows(book)
    filled = [r for r in rows if r[h.index("actual_qty")] is not None]
    assert filled and {r[h.index("target_date")].date() for r in filled} <= {date(2027, 2, d) for d in (2, 3, 4)}
    info = {r[1]: r[17] for r in book["TOM_TAT"][1:] if r[0] == "THONG_TIN"}
    assert info["actual_filled_until"] == "2027-02-04" and "history.sqlite" in info["actual_source"]
    assert [r for r in book["TOM_TAT"][1:] if r[0] == "CHAM"]


def test_all_mode_skips_a_day_already_done(m, env):
    assert m.main(_args(env, "--min-age", "0", "--all")) == 0
    f = env["out"] / f"{YMD}.xlsx"
    snap = f.stat().st_mtime_ns
    # the day is done: the snapshot is skipped (no day of the file is over yet, so the fill needs no DB)
    assert m.main(_args(env, "--min-age", "0", "--all")) == 0
    assert f.stat().st_mtime_ns == snap
    log = (env["out"] / "log.txt").read_text(encoding="utf-8")
    assert "already done" in log and "peak RAM" in log


# ------------------------------------------------------------------ pure pieces
def test_classify_rule_and_metric_sums(m):
    maps = {"X": {("F0", "C1"): "C", ("F0", "A1"): "A"}}
    met = m.Metrics(maps)
    td = date(2027, 2, 2)
    # group C tolerance 1: |dev| 1 is Dung; group A/B: tolerance 3 or 20 % of the actual
    met.add("W", "X", "F0", "C1", td, 2, 3, 3.0, True)        # A: dev 1 Dung; B: 0 Dung
    met.add("W", "X", "F0", "C1", td, 1, 3, 3.0, True)        # A: dev 2 not Dung; B Dung
    met.add("W", "X", "F0", "A1", td, 119, 121, 100.0, False)  # A ratio 0.19 Dung; B 0.21 not
    met.add("W", "X", "F0", "A1", td, 2, 0, 0.0, False)       # actual 0: A=2 Dung (tolerance 3) but NOT Dung S2; B=0 both
    met.add("W", "X", "F0", "Z", td, 5, 5, float("nan"), False)  # no actual number: skipped, never 0
    assert met.skipped == 1
    rows = met.rows(date(2027, 1, 31))
    allr = next(r for r in rows if r[4] == m.SCOPE_ALL)
    mod = next(r for r in rows if r[4] == m.SCOPE_MODEL)
    # n, so_ngay, tong_A, tong_B, chenh, thuc_te, sai_A, sai_B, dung_A, dung_B, dung_s2_A, dung_s2_B
    assert allr[5:17] == [4, 1, 124, 127, None, 106, 1 + 2 + 19 + 2, 0 + 0 + 21 + 0, 3, 3, 2, 3]
    assert mod[5] == 2 and mod[13:17] == [1, 2, 1, 2]


def test_csv_flags(m):
    good = m._csv_row("W", "2027-01-31", "TAT_CA", [10, 3, 100.0, 150.0, 110.0, 80.0, 40.0, 4, 6, 3, 5])
    c = dict(zip(m.CSV_COLUMNS, good))
    assert (c["WAPE_A"], c["WAPE_B"], c["dung_A"], c["dung_B"], c["ty_le_A"], c["ty_le_B"]) == (0.8, 0.4, 0.4, 0.6, 1.5,
                                                                                                1.1)
    assert (c["dung_s2_A"], c["dung_s2_B"]) == (0.3, 0.5)
    assert (c["dat_WAPE"], c["dat_dung"], c["dat_dung_s2"], c["dat_ty_le"]) == (1, 1, 1, 1)
    bad = dict(zip(m.CSV_COLUMNS, m._csv_row("W", "d", "TAT_CA", [10, 3, 100.0, 90.0, 60.0, 30.0, 50.0, 6, 4, 5, 2])))
    assert (bad["dat_WAPE"], bad["dat_dung"], bad["dat_dung_s2"], bad["dat_ty_le"]) == (0, 0, 0, 0)
    none = dict(zip(m.CSV_COLUMNS, m._csv_row("W", "d", "TAT_CA", [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])))
    assert none["WAPE_A"] is None and none["dat_WAPE"] is None


def test_register_script_is_ascii_and_plan_only_text():
    p = SCRIPT.with_name("register-song-song-task.ps1")
    data = p.read_bytes()
    data.decode("ascii")
    text = data.decode("ascii")
    assert "DemandForecastSongSong" in text and "07:20" in text and "09:30" in text
    assert "[switch]$Plan" in text and "[switch]$Unregister" in text and "-ExecutionTimeLimit (New-TimeSpan -Hours 2)" in text


# ------------------------------------------------------------------ scope of the actuals
def test_actual_scope_is_one_exact_key_and_refuses_ambiguity(m, learned, tmp_path):
    days = [date(2027, 2, 2)]
    db = tmp_path / "a" / "app.db"
    _make_db(db, learned)                                  # published scope BIGQUERY:x.y.z (+ other scope, DEMO rows)
    act = m.load_actuals(days, db_path=db)
    assert "BIGQUERY:x.y.z" in act.source and max(act.qty.values()) < 5555
    # no published row: the only BIGQUERY scope with rows in the range is taken ...
    db2 = tmp_path / "b" / "app.db"
    _make_db(db2, learned, with_runs=False)
    act2 = m.load_actuals(days, db_path=db2)
    assert act2.qty and max(act2.qty.values()) < 9999 and "BIGQUERY:x.y.z" in act2.source
    # ... and two of them are refused (never summed, never guessed)
    con = sqlite3.connect(db2)
    con.execute("INSERT INTO demand_daily VALUES ('BIGQUERY:x.y.other','BIGQUERY','2027-02-02','S0002','F0',5.0,1,'t')")
    con.commit()
    con.close()
    with pytest.raises(ValueError, match="BIGQUERY scopes"):
        m.load_actuals(days, db_path=db2)
    # a published scope that is not a BIGQUERY one is refused too
    con = sqlite3.connect(db)
    con.execute("INSERT INTO forecast_refresh_runs VALUES ('r2', 'DEMO-1', 'PUBLISHED', '2027-01-31T01:00:00+00:00')")
    con.commit()
    con.close()
    with pytest.raises(ValueError, match="not a BIGQUERY"):
        m.load_actuals(days, db_path=db)


# ------------------------------------------------------------------ late actuals
def _add_late_f1(db: Path):
    con = sqlite3.connect(db)
    for sku, q in (("S0001", 7.0), ("S0003", 11.0)):
        con.execute("INSERT INTO demand_daily VALUES ('BIGQUERY:x.y.z','BIGQUERY','2027-02-03',?,'F1',?,1,'t')", (sku, q))
    con.commit()
    con.close()


def _f1_actual(day_file: Path, sku: str):
    cells, ix = _cells(day_file)
    return cells[(sku, "F1", date(2027, 2, 3))][ix["actual_qty"]]


def test_late_actuals_refill_a_recent_day_then_leave_it(m, env, learned):
    assert m.main(_args(env, "--min-age", "0")) == 0
    day_file = env["out"] / f"{YMD}.xlsx"
    db = env["data"] / "db" / "app.db"
    _make_db(db, learned)
    assert m.main(_args(env, "--fill-actual", date="20270205")) == 0
    assert _f1_actual(day_file, "S0001") is None                       # F1 not loaded for 03/02 yet
    info = m.info_of(m.read_summary(day_file))
    rec = json.loads(info["actual_days"])
    assert rec["2027-02-03"] == ["F0"] and rec["2027-02-02"] == ["F0", "F1"] and info["khos"] == '["F0", "F1"]'
    snap = day_file.stat().st_mtime_ns
    assert m.main(_args(env, "--fill-actual", date="20270205")) == 0   # nothing new loaded: not rewritten
    assert day_file.stat().st_mtime_ns == snap
    _add_late_f1(db)                                                   # F1 of 03/02 arrives late (2 days after)
    assert m.main(_args(env, "--fill-actual", date="20270205")) == 0
    assert day_file.stat().st_mtime_ns != snap
    assert _f1_actual(day_file, "S0001") == 7.0 and _f1_actual(day_file, "S0003") == 11.0
    assert _f1_actual(day_file, "S0005") == 0.0                        # a loaded day without a row of the SKU = 0
    assert json.loads(m.info_of(m.read_summary(day_file))["actual_days"])["2027-02-03"] == ["F0", "F1"]
    snap = day_file.stat().st_mtime_ns
    assert m.main(_args(env, "--fill-actual", date="20270205")) == 0   # complete now: never touched again
    assert day_file.stat().st_mtime_ns == snap


def test_late_actuals_older_than_three_days_are_not_refilled(m, env, learned):
    assert m.main(_args(env, "--min-age", "0")) == 0
    day_file = env["out"] / f"{YMD}.xlsx"
    db = env["data"] / "db" / "app.db"
    _make_db(db, learned)
    assert m.main(_args(env, "--fill-actual", date="20270210")) == 0   # 03/02 is 7 days old, F1 missing
    snap = day_file.stat().st_mtime_ns
    _add_late_f1(db)
    assert m.main(_args(env, "--fill-actual", date="20270210")) == 0
    assert day_file.stat().st_mtime_ns == snap and _f1_actual(day_file, "S0001") is None
    assert m.main(_args(env, "--fill-actual", "--force", date="20270210")) == 0   # the owner can still force it
    assert _f1_actual(day_file, "S0001") == 7.0


# ------------------------------------------------------------------ file in use, --all, repeated exit 3
def test_oserror_is_exit_3_and_all_still_fills(m, env, learned, monkeypatch):
    # snapshot: the output cannot be replaced (owner has it open) -> 3, nothing raised
    real = m.build_snapshot
    monkeypatch.setattr(m, "build_snapshot", lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "in use")))
    assert m.main(_args(env, "--min-age", "0")) == 3
    monkeypatch.setattr(m, "build_snapshot", real)
    assert m.main(_args(env, "--min-age", "0")) == 0
    day_file = env["out"] / f"{YMD}.xlsx"
    _make_db(env["data"] / "db" / "app.db", learned)
    # fill: the day file is open in Excel (os.replace refused) -> that file is skipped, exit 3, CSV still rebuilt
    real_replace = os.replace

    def deny(src, dst, *a, **k):
        if Path(dst).name == day_file.name:
            raise PermissionError(13, "in use")
        return real_replace(src, dst, *a, **k)
    monkeypatch.setattr(m.os, "replace", deny)
    assert m.main(_args(env, "--fill-actual", date="20270205")) == 3
    monkeypatch.undo()
    assert (env["out"] / m.CSV_NAME).exists() and _f1_actual(day_file, "S0001") is None
    # --all: the day's official Excel does not exist (snapshot 3) but the fill of the older file still runs
    assert m.main(_args(env, "--all", "--min-age", "0", date="20270205")) == 3
    assert _f1_actual(day_file, "S0001") is None and _cells(day_file)[0][("S0000", "F0", date(2027, 2, 2))][12] == 0.0
    assert not [p for p in env["out"].glob(".*") if p.is_file() and p.name.endswith((".tmp", ".spool"))]


def test_three_exit_3_runs_leave_a_notice_and_one_notification(m, env, monkeypatch):
    fake = env["tmp"] / "fake_notify.py"
    sink = env["tmp"] / "notified.txt"
    fake.write_text("import sys\nopen(sys.argv[0].replace('fake_notify.py','notified.txt'),'a',encoding='utf-8')"
                    ".write('|'.join(sys.argv[1:]) + '\\n')\n", encoding="utf-8")
    monkeypatch.setattr(m, "NOTIFY_SCRIPT", fake)
    args = _args(env, date="20270101")                                  # no official Excel that day: exit 3
    notice = env["out"] / m.NOTICE_NAME
    assert m.main(args) == 3 and m.main(args) == 3
    assert not notice.exists() and not sink.exists()
    assert m.main(args) == 3                                           # third in a row
    assert len(notice.read_text(encoding="utf-8").splitlines()) == 1 and "3 lan" in notice.read_text(encoding="utf-8")
    assert len(sink.read_text(encoding="utf-8").splitlines()) == 1 and "Song song" in sink.read_text(encoding="utf-8")
    assert m.main(args) == 3                                           # fourth: no second line, no second message
    assert len(notice.read_text(encoding="utf-8").splitlines()) == 1 and len(sink.read_text().splitlines()) == 1
    assert json.loads((env["out"] / m.STATE_NAME).read_text(encoding="utf-8"))["consecutive_exit3"] == 4
    assert m.main(_args(env, "--min-age", "0")) == 0                   # a good run resets the streak
    assert json.loads((env["out"] / m.STATE_NAME).read_text(encoding="utf-8"))["consecutive_exit3"] == 0
    assert m.main(args) == 3 and m.main(args) == 3
    assert len(notice.read_text(encoding="utf-8").splitlines()) == 1   # streak of 2 only
    # a notification script that cannot run never fails the job
    monkeypatch.setattr(m, "NOTIFY_SCRIPT", env["tmp"] / "missing.py")
    assert m.main(args) == 3
    assert len(notice.read_text(encoding="utf-8").splitlines()) == 2   # new streak reached 3: notice line, no crash


def test_clean_stale_only_removes_own_old_temp_names(m, tmp_path):
    old = time.time() - 3 * 86400
    own = [".20270131.xlsx.123.tmp", ".20270131.DU_BAO_F0.123.spool", ".ket_qua_cham.csv.123.tmp"]
    other = [".keep.tmp", ".20270131.xlsx", ".notes.spool", "log.txt", ".trang_thai.json.5.tmp"]
    for n in own + other:
        f = tmp_path / n
        f.write_text("x")
        os.utime(f, (old, old))
    fresh = tmp_path / ".20270201.xlsx.9.tmp"
    fresh.write_text("x")
    m.clean_stale(tmp_path)
    assert [n for n in own if (tmp_path / n).exists()] == []
    assert all((tmp_path / n).exists() for n in other) and fresh.exists()
