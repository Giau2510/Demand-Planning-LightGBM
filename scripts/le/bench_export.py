"""Benchmark of the daily Excel export (ml/sel2/export.write_daily_export) on a FAKE database of production size.

    python -X utf8 scripts/le/bench_export.py --out <NEW empty folder> [--configs a,b,c,d] [--lock-wait-s 900]

a = 20 days, holiday factors OFF   b = 31 days, OFF   c = 20 days, ON   d = 31 days, ON (the SAME data for all four).
Fake data (integration with fakes, NOT a measurement of the real installation): ~33,000 SKU x FC in four warehouses
(BD 32,389), a SEL2 run of 17,102 keys with 7 horizons, a previous run (R3'), AVG_DEMAND rows, forecast_source_config
rows, and a stored holiday learning run (one type, window k -12..+12 around a 5-day holiday at D+17, group factors at the
levels ALL / FC / FC_ABC for every k, SKU multipliers for a quarter of the run keys).
Each configuration runs ONCE in its own child process (the peak counters of Windows - PeakWorkingSetSize and
PeakPagefileUsage = peak commit - are per process); the whole run holds HEAVY_LOCK (scripts/ops/runner/common.heavy_lock).
Everything is written under --out only (data dir, logs, bootstrap, LOCALAPPDATA of the children): never the installation.
Result: <out>\\results.json (one record per configuration) and a table on the screen. Nothing here touches a real database."""
from __future__ import annotations

import argparse
import ctypes
import gc
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
D = date(2026, 12, 19)                      # forecast day of the fake run
SCOPE = "SC-BENCH"
TYPE = "T\u1ebft \u00c2m l\u1ecbch"             # the holiday type of the fake learning run (Tet Am lich)
FCS = {"BD": 32389, "HN": 360, "DN": 150, "CT": 101}                  # SKU x FC per warehouse (total 33,000)
RUN_KEYS = {"BD": 16720, "HN": 220, "DN": 100, "CT": 62}              # keys of the SEL2 run (total 17,102)
_SCALE = float(os.environ.get("BENCH_SCALE", "1"))                      # smoke tests only (e.g. 0.01); 1 = production size
if _SCALE != 1:
    FCS = {k: max(10, int(v * _SCALE)) for k, v in FCS.items()}
    RUN_KEYS = {k: max(5, int(v * _SCALE)) for k, v in RUN_KEYS.items()}
CONFIGS = {"a": (20, False), "b": (31, False), "c": (20, True), "d": (31, True)}
EXCEL_ROW_LIMIT = 1_048_575                 # data rows of one sheet (plus the header)
K_LO, K_HI, HOLIDAY_START, HOLIDAY_LEN = -12, 12, D + timedelta(days=17), 5   # window D+5 .. D+29
MB = 2 ** 20


# ------------------------------------------------------------------ process memory (Windows counters)
class _PMC(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


def mem() -> dict:
    """Own process: working set / peak working set / commit (PagefileUsage) / peak commit, in MB."""
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = ctypes.c_void_p
    p = _PMC()
    p.cb = ctypes.sizeof(p)
    ps = ctypes.WinDLL("psapi", use_last_error=True)
    ps.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]
    if not ps.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(p), p.cb):
        raise OSError("GetProcessMemoryInfo failed")
    return {"ws": p.WorkingSetSize / MB, "peak_ws": p.PeakWorkingSetSize / MB, "commit": p.PagefileUsage / MB,
            "peak_commit": p.PeakPagefileUsage / MB}


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def machine_free() -> tuple[int, int]:
    """(free RAM MB, free commit MB) of the machine."""
    m = _MemStatus()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return round(m.ullAvailPhys / MB), round(m.ullAvailPageFile / MB)


# ------------------------------------------------------------------ child environment
def _child_env(out: Path) -> dict:
    env = dict(os.environ)
    env.update({"DF_DATA_DIR": str(out / "data"), "DF_LOGS_DIR": str(out / "logs"),
                "DF_STORAGE_CONFIG": str(out / "bootstrap" / "storage.json"), "LOCALAPPDATA": str(out / "localappdata"),
                "DF_DISABLE_SCHEDULER": "1", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    for k in ("DF_BACKUPS_DIR", "DF_REPORTS_DIR"):
        env.pop(k, None)
    return env


def _boot(out: Path):
    """Child side: the app imported with every location inside `out` (checked), the credential store in memory."""
    sys.path.insert(0, str(BACKEND))
    from app import paths
    loc = paths.resolve_all()                           # pure: creates nothing
    assert all(loc[k].resolve().is_relative_to(out.resolve()) for k in ("data_dir", "logs_dir", "db_path")), \
        "a location is outside the benchmark folder"
    from app.bq import secret_store
    secret_store.set_store(secret_store.MemoryStore())


# ------------------------------------------------------------------ child: build the fake database
def build(out: Path) -> dict:
    import numpy as np
    import pandas as pd

    _boot(out)
    from app import db
    from app import settings_service as ss
    from app.holiday import calendar, store
    from app.holiday import learn as hl
    t0 = time.perf_counter()
    db.migrate()
    ss.update("sel2_pipeline", {"enabled": True}, note="bench")
    rng = np.random.default_rng(20261219)
    n_sku = max(FCS.values())
    skus = [f"S{i:05d}.{1 + i % 3}" for i in range(n_sku)]
    keys = {}
    for fc, n in FCS.items():
        idx = np.arange(n_sku) if n == n_sku else np.sort(rng.choice(n_sku, n, replace=False))
        keys[fc] = [skus[i] for i in idx]
    run_keys = {fc: [keys[fc][i] for i in np.sort(rng.choice(len(keys[fc]), RUN_KEYS[fc], replace=False))] for fc in FCS}
    methods = ["MOC+DOW4", "V36_two_stage@0.6+TSB", "FALLBACK:V33_L112"]
    abc_of: dict = {}

    def values(run_id, fday, ks_by_fc, partial, flags_share, lag_share):
        rows = []
        for fc, ks in ks_by_fc.items():
            mu = rng.gamma(0.5, 4.0, len(ks))
            order = np.argsort(-mu)
            grade = np.empty(len(ks), dtype=object)
            grade[order[:int(0.2 * len(ks))]] = "A"
            grade[order[int(0.2 * len(ks)):int(0.5 * len(ks))]] = "B"
            grade[order[int(0.5 * len(ks)):]] = "C"
            meth = rng.choice(methods, len(ks), p=[0.6, 0.3, 0.1])
            short = rng.random(len(ks)) < partial
            lag = rng.random(len(ks)) < lag_share
            for j, sku in enumerate(ks):
                abc_of[(fc, sku)] = grade[j]
                for h in range(1, (5 if short[j] else 8)):
                    raw = float(mu[j] * (0.7 + 0.6 * rng.random()))
                    qty = 0 if raw < 0.2 else int(np.ceil(raw))
                    rows.append((run_id, h, (fday + timedelta(days=h - 1)).isoformat(), fc, sku, raw, qty, str(meth[j]),
                                 str(grade[j]), flags_share if lag[j] else None))
        return rows

    def insert_run(run_id, fday, ks_by_fc, partial, created):
        n = sum(len(v) for v in ks_by_fc.values())
        rows = values(run_id, fday, ks_by_fc, partial, "OPEN_HOURS_LAG", 0.3)
        with db.tx() as c:
            c.execute("INSERT INTO forecast_refresh_runs(id, scope_key, forecast_date, data_as_of, status, trigger, "
                      "model_version, config_version, trial_mode, horizon, n_series, n_lightgbm, n_fallback, created_at, "
                      "detail_json) VALUES (?,?,?,?, 'PUBLISHED', 'bench', ?, 'SEL2:abcdef012345', 1, 7, ?, ?, 0, ?, '{}')",
                      (run_id, SCOPE, fday.isoformat(), (fday - timedelta(days=1)).isoformat(), f"MV-{run_id}", n, n,
                       created))
            c.executemany("INSERT INTO forecast_refresh_values(run_id, horizon, target_date, fc_code, sku_code, lgb_raw, "
                          "final_qty, method, group_code, flags) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        return len(rows)

    prev_keys = {fc: [k for k in ks if rng.random() < 0.95] for fc, ks in run_keys.items()}
    n_prev = insert_run("RP", D - timedelta(days=1), prev_keys, 0.0, "2026-12-18T00:30:00+00:00")
    n_run = insert_run("R1", D, run_keys, 0.03, "2026-12-18T23:30:00+00:00")   # 3 %: horizons 5..7 from the previous run
    table = ss.get("sel2_pipeline").avg_demand_table
    in_run = {(fc, sku) for fc, ks in run_keys.items() for sku in ks}
    avg_rows, cfg_rows = [], []
    for fc, ks in keys.items():
        for sku in ks:
            u = rng.random()
            if u < 0.03 and (fc, sku) in in_run:
                continue                                           # no AVG_DEMAND row (the key stays: it is in the run)
            avg_rows.append((D.isoformat(), sku, fc, "SL1", None if u < 0.04 else float(rng.gamma(0.8, 3.0)),
                             f"Thuoc bench {sku}", table, "2026-12-19T03:15:00+00:00", "2026-12-19T03:20:00+00:00"))
            if u < 0.97:
                cfg_rows.append((sku, fc, "LIGHTGBM", None))
    with db.tx() as c:
        c.executemany("INSERT INTO avg_demand_daily(business_date, sku_code, fc_code, seller_code, avg_demand, "
                      "product_name, source_table, source_modified, loaded_at) VALUES (?,?,?,?,?,?,?,?,?)", avg_rows)
        c.execute("INSERT INTO avg_demand_reads(id, source_table, business_date, kind, n_rows, source_modified, "
                  "completed_at) VALUES (?,?,?, 'CURRENT', ?, ?, ?)",
                  (db.new_id("ADR"), table, D.isoformat(), len(avg_rows), "2026-12-19T03:15:00+00:00",
                   "2026-12-19T03:20:00+00:00"))
        c.executemany("INSERT INTO forecast_source_config(sku_code, fc_code, forecast_source, ghi_chu, updated_by, "
                      "updated_at) VALUES (?,?,?,?, 'bench', '2026-12-01T01:00:00+00:00')", cfg_rows)

    # the stored holiday learning run (fake): pre-holiday rise, during-holiday drop, post-holiday recovery
    def shape(k):
        if k < 0:
            return 1.0 + 0.9 * (k - K_LO) / (-K_LO - 1)
        if k < HOLIDAY_LEN:
            return 0.2 + 0.1 * k
        return 0.6 + 0.4 * (k - HOLIDAY_LEN) / (K_HI - HOLIDAY_LEN)

    g = []

    def add(level, fc, abc, jit):
        for k in range(K_LO, K_HI + 1):
            f = shape(k) * jit
            g.append(dict(holiday_type=TYPE, level=level, fc_id=fc, abc=abc, rel_day=k, factor=f, applied_factor=f,
                          base_units=50.0, n_series=100, n_years=2, confidence="CAO", in_window=True))
    add("ALL", None, None, 1.0)
    for fc in FCS:
        add("FC", fc, None, 0.95 + 0.1 * rng.random())
        for a in "ABC":
            add("FC_ABC", fc, a, 0.9 + 0.2 * rng.random())
    mult_keys = {(fc, sku) for fc, ks in run_keys.items() for sku in ks[::4]}      # a quarter of the run keys
    sm = []
    for fc, sku in sorted(mult_keys):
        for ph in hl.PHASES:
            sm.append(dict(holiday_type=TYPE, fc_id=fc, sku_id=sku, phase=ph, multiplier=float(rng.lognormal(0, 0.2)),
                           base_units=10.0, own_level=True))
    lt = hl.LearnedType(TYPE, hl.Params(), (K_LO, K_HI), store._group_frame(pd.DataFrame(g)),
                        store._sku_frame(pd.DataFrame(sm)) if sm else pd.DataFrame(columns=hl.SKU_COLS),
                        store._abc_frame([[fc, sku, a] for (fc, sku), a in sorted(abc_of.items())]),
                        np.datetime64("2025-02-10", "D"), [2025], {})
    calendar.create(HOLIDAY_START.year, TYPE, HOLIDAY_START.isoformat(),
                    (HOLIDAY_START + timedelta(days=HOLIDAY_LEN - 1)).isoformat(), "bench", True)
    conn = db.connect()
    try:
        store.write_learned(conn, "HL-BENCH", SCOPE, [lt], [(TYPE, np.datetime64(HOLIDAY_START, "D"), HOLIDAY_LEN)], {})
    finally:
        conn.close()
    return {"seconds": round(time.perf_counter() - t0, 1), "n_keys": sum(len(v) for v in keys.values()),
            "keys_by_fc": {fc: len(v) for fc, v in keys.items()},
            "run_keys": sum(len(v) for v in run_keys.values()), "run_value_rows": n_run, "prev_value_rows": n_prev,
            "avg_rows": len(avg_rows), "config_rows": len(cfg_rows), "sku_multiplier_rows": len(sm),
            "sku_abc_rows": len(abc_of), "peak": mem()}


# ------------------------------------------------------------------ child: one configuration
def run_one(out: Path, name: str) -> dict:
    horizon, holiday_on = CONFIGS[name]
    _boot(out)
    from app import paths
    from app import settings_service as ss
    from app.ml.sel2 import export
    ss.update("sel2_pipeline", {"horizon_days": horizon}, note="bench")
    ss.update("holiday_effect", {"enabled": holiday_on}, note="bench")
    spans: dict = {}

    def timed(label, fn):
        def w(*a, **kw):
            t = time.perf_counter()
            try:
                return fn(*a, **kw)
            finally:
                spans[label] = spans.get(label, 0.0) + time.perf_counter() - t
        return w
    export._holiday_for_file = timed("holiday_load_and_warm_s", export._holiday_for_file)
    export._write_book = timed("write_book_s", export._write_book)
    gc.collect()
    before = mem()
    top = {"ws": 0.0, "commit": 0.0}
    stop = threading.Event()

    def sample():
        while not stop.is_set():
            m = mem()
            top["ws"], top["commit"] = max(top["ws"], m["ws"]), max(top["commit"], m["commit"])
            stop.wait(0.05)
    th = threading.Thread(target=sample, daemon=True)
    th.start()
    c0, t0 = time.process_time(), time.perf_counter()
    res = export.write_daily_export(D, trigger="BENCH", scope_key=SCOPE)
    wall, cpu = time.perf_counter() - t0, time.process_time() - c0
    stop.set()
    th.join()
    after = mem()
    summ = res["summary"]
    path = paths.data_dir() / res["path"]
    hol = summ.get("holiday") or {}
    return {"config": name, "horizon_days": horizon, "holiday_on": holiday_on, "seconds": round(wall, 1),
            "cpu_seconds": round(cpu, 1), **{k: round(v, 1) for k, v in spans.items()},
            "baseline_before_export_mb": {k: round(v) for k, v in before.items()},
            "peak_rss_mb": round(after["peak_ws"]), "peak_commit_mb": round(after["peak_commit"]),
            "sampled_peak_rss_during_export_mb": round(top["ws"]), "sampled_peak_commit_during_export_mb": round(top["commit"]),
            "n_rows": res["n_rows"], "sheets": summ["layout"]["sheets"], "file": str(path),
            "file_bytes": path.stat().st_size, "flags": res["flags"], "horizon_summary": summ.get("horizon"),
            "holiday_rows_changed": hol.get("n_rows_changed"), "holiday_pinned": bool(hol)}


# ------------------------------------------------------------------ parent
def sheet_dimensions(p: Path) -> dict:
    """{sheet: last row number of the sheet} read from the <dimension> tag of every worksheet (first bytes only)."""
    with zipfile.ZipFile(p) as z:
        wb = z.read("xl/workbook.xml").decode("utf-8")
        out = {}
        for n, i in re.findall(r'<sheet name="([^"]*)" sheetId="(\d+)"', wb):
            with z.open(f"xl/worksheets/sheet{i}.xml") as f:
                m = re.search(rb'<dimension ref="[A-Z]+1:[A-Z]+(\d+)"', f.read(2048))
            out[n] = int(m.group(1)) if m else None
        return out


def _load_common():
    ops = str(REPO / "scripts" / "ops")
    if ops not in sys.path:
        sys.path.insert(0, ops)
    import ops_config
    main_root = ops_config._main_root(ops_config.PROJECT_ROOT)        # the main working tree when run from a worktree
    for base in (REPO / "scripts" / "ops" / "runner", main_root / "scripts" / "ops" / "runner"):
        f = base / "common.py"
        if f.is_file() and "def heavy_lock" in f.read_text(encoding="utf-8"):
            dont0, path0 = sys.dont_write_bytecode, list(sys.path)
            sys.dont_write_bytecode = True
            try:
                spec = importlib.util.spec_from_file_location("ops_common", f)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode, sys.path[:] = dont0, path0
            return mod
    raise RuntimeError("scripts/ops/runner/common.py with heavy_lock not found")


def _wait_machine(min_ram_mb=3000, min_commit_mb=5000, wait_s=600):
    t0 = time.time()
    while True:
        ram, commit = machine_free()
        if ram >= min_ram_mb and commit >= min_commit_mb:
            return ram, commit
        if time.time() - t0 > wait_s:
            raise RuntimeError(f"machine memory too low to start: free RAM {ram} MB, free commit {commit} MB")
        time.sleep(15)


def _child(out: Path, *args) -> dict:
    ram, commit = _wait_machine()
    p = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--out", str(out), *args],
                       env=_child_env(out), capture_output=True, text=True, encoding="utf-8", cwd=str(out))
    line = next((x for x in reversed(p.stdout.splitlines()) if x.startswith("RESULT ")), None)
    if p.returncode != 0 or line is None:
        raise RuntimeError(f"child {args} failed (rc {p.returncode}): {p.stderr[-1500:]}")
    r = json.loads(line[7:])
    r["machine_free_before_mb"] = {"ram": ram, "commit": commit}
    return r


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--configs", default="a,b,c,d")
    ap.add_argument("--lock-wait-s", type=float, default=900)
    ap.add_argument("--child", choices=["build", "run"])
    ap.add_argument("--config", default="a")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if a.child:
        r = build(out) if a.child == "build" else run_one(out, a.config)
        print("RESULT " + json.dumps(r, default=str))
        return 0
    if out.exists() and any(out.iterdir()):
        print(f"--out must be a new or empty folder: {out}")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    common = _load_common()
    results = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": "integration with fakes (fake database, one run each)"}
    with common.heavy_lock("LE2-BENCH-1", "bench_export", poll_s=15.0, timeout_s=a.lock_wait_s):
        results["build"] = _child(out, "--child", "build")
        print("build:", json.dumps(results["build"]), flush=True)
        results["runs"] = []
        for name in a.configs.split(","):
            r = _child(out, "--child", "run", "--config", name)
            dims = sheet_dimensions(Path(r["file"]))
            r["sheet_last_row"] = {k: v for k, v in dims.items() if k.startswith("DU_BAO_")}
            r["max_sheet_data_rows"] = max((v - 1 for v in r["sheet_last_row"].values() if v), default=None)
            r["row_limit"] = EXCEL_ROW_LIMIT
            r["margin_rows_to_limit"] = EXCEL_ROW_LIMIT - r["max_sheet_data_rows"]
            results["runs"].append(r)
            print(name, json.dumps({k: r[k] for k in ("seconds", "peak_rss_mb", "peak_commit_mb", "n_rows", "file_bytes",
                                                      "holiday_rows_changed", "max_sheet_data_rows")}), flush=True)
            (out / "results.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    (out / "results.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
