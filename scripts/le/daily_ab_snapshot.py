"""Holiday effect: save every day the official numbers (A) and the holiday-factor numbers (B) of the holiday windows.

    python -X utf8 scripts/le/daily_ab_snapshot.py [--date YYYYMMDD] [--data-dir <dir>] [--factors-dir <dir>]
           [--calendar <lich_le_seed.csv>] [--out-dir <dir>] [--limit-days N]          snapshot of the day
    python -X utf8 scripts/le/daily_ab_snapshot.py --fill-actual [--history <history.sqlite>]   fill the actuals
    python -X utf8 scripts/le/daily_ab_snapshot.py --all                               snapshot (once per official file) + fill

Snapshot: reads the NEWEST official daily Excel of the day (exports\\du_bao\\YYYYMMDD\\du_bao_YYYYMMDD[_vN].xlsx, never a
_bo file) read-only and streamed, computes B exactly like app.holiday.parallel_export (same rows, raw_value x factor
BEFORE the rounding, the nearer holiday of two) and writes <out-dir>\\YYYYMMDD.xlsx: TOM_TAT + one sheet DU_BAO_<kho> per
warehouse (DU_BAO_<kho>_2 ... when a sheet would exceed the Excel row limit) holding ONLY the rows whose target_date is
inside a learned holiday window (rows with B == A included). actual_qty stays empty. Exit 3 = the official file is not
ready (missing, written in the last 60 s, a temporary file next to it, OPS_LOCK / HEAVY_LOCK held by a live process,
unreadable): run again later. Never writes into the data folder, never holds HEAVY_LOCK, never writes the DB.

--fill-actual: for every <out-dir>\\YYYYMMDD.xlsx that still lacks actuals of a COMPLETE target day (target_date < today,
Vietnam time) fills actual_qty from demand_daily (SQLite mode=ro, ONE exact scope_key = the latest PUBLISHED forecast_refresh_runs row; without it the only BIGQUERY: scope with rows, two = refused; qty summed by day x FC x SKU) or
from --history (table daily), rewrites the file atomically (A and B untouched) and rebuilds <out-dir>\\ket_qua_cham.csv
(per window and forecast day: WAPE, 'Dung' and 'Dung S2' rates (S2 = Dung and not (actual 0 and forecast > 0)), sum forecast /
sum actual of A and B; classify_cells rule; the bars of the owner as 0 / 1 columns). A day is refilled up to 3 days after it
while an FC of the file was not loaded yet. Three exit-3 runs in a row: line in LUU_Y.txt + one notify.py message. A SKU x FC without a row on a day
that IS loaded for that FC has demand 0 (the app's actual_daily rule); a day not loaded stays empty.
Nothing here changes an official number, a setting or a model."""
from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import itertools
import json
import math
import os
import pickle
import re
import sqlite3
import subprocess
import sys
import time
import zipfile
from collections import defaultdict
from ctypes import wintypes
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import numpy as np  # noqa: E402

from app.holiday import learn as hl  # noqa: E402
from app.holiday import parallel_export as pe  # noqa: E402
from app.holiday import store  # noqa: E402
from app.ml.accuracy_report import classify_cells  # noqa: E402
from app.ml.sel2.xlsx_stream import MAX_DATA_ROWS, Sheet, write_xlsx  # noqa: E402
from app.timeutil import now_vn, today_vn  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))
import ops_config  # noqa: E402  (machine paths)

VERSION_NOTE = "daily_ab_snapshot v1 (B = app.holiday.parallel_export, reused unchanged)"
ROOT = ops_config._main_root(ops_config.PROJECT_ROOT)   # the MAIN working tree even from a git worktree (run\ is shared)
NOTIFY_SCRIPT: Path | None = ROOT / "scripts" / "ops" / "runner" / "notify.py"
DEFAULT_FACTORS = ROOT / "reports" / "le-tet" / "ket-qua" / "learned_2026only_group"
DEFAULT_CALENDAR = ROOT / "reports" / "le-tet" / "lich_le_seed.csv"
DEFAULT_OUT = ROOT / "reports" / "le-tet" / "song-song"
DEFAULT_RUN_DIR = ROOT / "run"
EX_OK, EX_ERROR, EX_NOT_READY = 0, 2, 3
MIN_AGE_SECONDS = 60
TEMP_MAX_AGE = 3600                         # a .du_bao_* temporary / reserved file younger than this = an export is running

OUT_COLUMNS = ("forecast_date", "sku_code", "fc_code", "target_date", "horizon", "forecast_source", "fallback_reason",
               "A_forecast_used", "B_forecast_with_holiday", "factor", "holiday_type", "rel_day", "actual_qty")
(I_FD, I_SKU, I_FC, I_TD, I_HZ, I_SRC, I_REASON, I_A, I_B, I_F, I_TYPE, I_K, I_ACT) = range(13)
SUMMARY_COLUMNS = ("muc", "khoa", "ngay", "kho", "pham_vi", "so_dong", "so_ngay", "tong_A", "tong_B", "chenh_B_A",
                   "thuc_te", "sai_so_A", "sai_so_B", "dung_A", "dung_B", "dung_s2_A", "dung_s2_B", "ghi_chu")
NOTE = SUMMARY_COLUMNS.index("ghi_chu")
INFO, WINDOW, DAY, CHAM = "THONG_TIN", "KHUNG_LE", "NGAY", "CHAM"
ACTUAL_KEYS = ("actual_filled_until", "actual_source", "actual_filled_at", "actual_rule", "actual_days", "actual_fcs")
REFILL_DAYS = 3                             # a complete day with an empty cell is refilled until this many days after it
STATE_NAME, NOTICE_NAME = "trang_thai.json", "LUU_Y.txt"
NOT_READY_ALERT = 3                         # consecutive exit-3 runs before the visible notice
SCOPE_ALL, SCOPE_MODEL = "TAT_CA", "MO_HINH"
CSV_NAME = "ket_qua_cham.csv"
CSV_COLUMNS = ("cua_so_le", "forecast_date", "pham_vi", "so_o", "so_ngay", "thuc_te", "tong_A", "tong_B", "ty_le_A",
               "ty_le_B", "WAPE_A", "WAPE_B", "dung_A", "dung_B", "dung_s2_A", "dung_s2_B", "dat_WAPE", "dat_dung",
               "dat_dung_s2", "dat_ty_le")
DAY_FILE = re.compile(r"^(\d{8})\.xlsx$")
OFFICIAL_FILE = re.compile(r"^du_bao_(\d{8})(?:_v(\d+))?\.xlsx$")
METRIC_BLOCK = 50_000

_T0 = time.perf_counter()
_LOG: Path | None = None


class NotReady(Exception):
    """The official file of the day is not ready: exit 3, the task runs again later."""


# ------------------------------------------------------------------ log / RAM
def say(msg: str) -> None:
    line = f"{now_vn():%Y-%m-%d %H:%M:%S} [{time.perf_counter() - _T0:7.1f}s] {msg}"
    if sys.stderr:
        print(line, file=sys.stderr, flush=True)
    if _LOG is not None:
        with open(_LOG, "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def peak_ram_mb() -> tuple[int, int] | None:
    """(peak working set, peak commit) of this process in MB; None where it cannot be read."""
    if sys.platform != "win32":
        return None
    c = _PMC()
    c.cb = ctypes.sizeof(c)
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = wintypes.HANDLE
    f = ctypes.windll.psapi.GetProcessMemoryInfo
    f.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    if not f(k.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None
    return c.PeakWorkingSetSize // 2 ** 20, c.PeakPagefileUsage // 2 ** 20


# ------------------------------------------------------------------ locations and readiness
def storage_data_dir() -> Path:
    """data_dir of storage.json (read only; only this key is looked at)."""
    la = os.environ.get("LOCALAPPDATA")
    if not la:
        raise ValueError("LOCALAPPDATA is not set: pass --data-dir")
    try:
        d = json.loads((Path(la) / "DemandForecast" / "storage.json").read_text(encoding="utf-8-sig"))["data_dir"]
    except Exception as e:  # noqa: BLE001 - never print more than the kind of error
        raise ValueError(f"cannot read data_dir from storage.json ({type(e).__name__}): pass --data-dir") from None
    return Path(d)


def newest_official(day_dir: Path, ymd: str) -> Path | None:
    """The highest du_bao_<ymd>_vN.xlsx of the day folder, else du_bao_<ymd>.xlsx; never a _bo or _TAM file."""
    best = None
    if day_dir.is_dir():
        for p in day_dir.iterdir():
            m = OFFICIAL_FILE.match(p.name)
            if m and m[1] == ymd and p.is_file():
                key = int(m[2]) if m[2] else 0
                if best is None or key > best[0]:
                    best = (key, p)
    return best[1] if best else None


def _proc_info(pid: int):
    """(running, creation FILETIME) of a process."""
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, int(pid))              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False, None
    try:
        ft = [wintypes.FILETIME() for _ in range(4)]
        created = None
        if k.GetProcessTimes(h, *[ctypes.byref(x) for x in ft]):
            created = (ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime
        code = wintypes.DWORD()
        running = bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
        return running, created
    finally:
        k.CloseHandle(h)


def pid_alive(pid, created=None) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    running, c = _proc_info(pid)
    if not running:
        return False
    return not (isinstance(created, int) and c is not None and created != c)      # pid reused by another process


def lock_holder(path: Path) -> str | None:
    """None = no lock or its holder is gone; else a short text. A lock file without a pid (OPS_LOCK) counts as held."""
    if not path.exists():
        return None
    try:
        d = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return f"{path.name} unreadable"
    if not isinstance(d, dict):
        return f"{path.name} unreadable"
    what = d.get("run") or d.get("session") or d.get("job") or "?"
    if "pid" in d and not pid_alive(d.get("pid"), d.get("pid_created")):
        return None
    return f"{path.name} held ({what})"


def check_ready(official: Path | None, run_dir: Path, *, ignore_locks=False, min_age=MIN_AGE_SECONDS,
                now: float | None = None) -> None:
    """Raises NotReady with the reason when the official file cannot be read yet."""
    if official is None:
        raise NotReady("the official Excel of the day does not exist yet")
    now = time.time() if now is None else now
    if not ignore_locks:
        for nm in ("OPS_LOCK", "HEAVY_LOCK"):
            why = lock_holder(Path(run_dir) / nm)
            if why:
                raise NotReady(why)
    try:
        st = official.stat()
    except OSError as e:
        raise NotReady(f"cannot stat {official.name}: {type(e).__name__}") from None
    if now - st.st_mtime < min_age:
        raise NotReady(f"{official.name} was written {now - st.st_mtime:.0f} s ago (< {min_age} s)")
    for p in official.parent.glob(".du_bao_*"):
        try:
            if now - p.stat().st_mtime < TEMP_MAX_AGE:
                raise NotReady(f"an export is running ({p.name})")
        except OSError:
            continue
    try:
        with zipfile.ZipFile(official):                    # a workbook still being written has no central directory
            pass
    except (OSError, zipfile.BadZipFile) as e:
        raise NotReady(f"{official.name} is locked or not a complete workbook ({type(e).__name__})") from None


# ------------------------------------------------------------------ helpers
def _hash_files(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda x: x.name):
        h.update(p.name.encode("utf-8"))
        with open(p, "rb") as f:
            for blk in iter(lambda: f.read(1 << 20), b""):
                h.update(blk)
    return h.hexdigest()


def factors_hash(folder: Path) -> str:
    return _hash_files([p for p in Path(folder).iterdir() if p.is_file() and p.suffix in (".csv", ".json")])


def code_note() -> str:
    mods = [Path(pe.__file__), Path(hl.__file__), Path(__file__)]
    return VERSION_NOTE + "; " + ", ".join(f"{p.name} sha256:{_hash_files([p])[:12]}" for p in mods)


def window_days(learned: list, cal: list, today: date | None) -> set:
    """Days inside a window apply_factors can use: the calendar start after the data learned and the window not over
    before `today` (None = every window, also those over: the actuals need them)."""
    out = set()
    for lt in learned:
        if lt.window is None:
            continue
        wlo, whi = lt.window
        for t, s, _n in cal:
            if t != lt.holiday_type or s <= lt.last_data_day:
                continue
            if today is not None and s + hl._td(whi) < hl._day(today):
                continue
            for k in range(wlo, whi + 1):
                out.add(pe._as_date(s + hl._td(k)))
    return out


def window_label(td: date, typ: str, k: int) -> str:
    return f"{typ} {td - timedelta(days=int(k)):%Y-%m-%d}"


def _num(v) -> float | None:
    return pe._num(v)


def _srow(muc, khoa=None, ngay=None, kho=None, pham_vi=None, so_dong=None, so_ngay=None, tong_A=None, tong_B=None,
          chenh=None, thuc_te=None, sai_A=None, sai_B=None, dung_A=None, dung_B=None, s2_A=None, s2_B=None,
          ghi_chu=None) -> list:
    return [muc, khoa, ngay, kho, pham_vi, so_dong, so_ngay, tong_A, tong_B, chenh, thuc_te, sai_A, sai_B, dung_A,
            dung_B, s2_A, s2_B, ghi_chu]


def _info(key, value) -> list:
    return _srow(INFO, khoa=key, ghi_chu=None if value is None else str(value))


class Spool:
    """Rows kept on disk (pickled blocks) between the pass that reads and the pass that writes: a sheet needs its row
    count before it is written, and the rows are never all in memory."""

    def __init__(self, path: Path):
        self.path, self.n = Path(path), 0
        self._f = open(self.path, "wb")

    def add(self, rows: list) -> None:
        if rows:
            pickle.dump(rows, self._f, protocol=pickle.HIGHEST_PROTOCOL)
            self.n += len(rows)

    def close(self) -> None:
        if not self._f.closed:
            self._f.close()

    def rows(self):
        self.close()
        with open(self.path, "rb") as f:
            while True:
                try:
                    blk = pickle.load(f)
                except EOFError:
                    return
                yield from blk

    def remove(self) -> None:
        self.close()
        self.path.unlink(missing_ok=True)


def split_parts(name: str, spool: Spool, limit: int) -> list:
    """[(sheet name, rows, n)] of one spool: DU_BAO_<kho>, then DU_BAO_<kho>_2 ... when more than `limit` rows."""
    n, it = spool.n, spool.rows()
    k = max(1, -(-n // limit))
    return [(name if i == 0 else f"{name}_{i + 1}", itertools.islice(it, min(limit, n - i * limit)),
             min(limit, n - i * limit)) for i in range(k)]


def write_book(out_path: Path, summary_rows: list, parts: list) -> None:
    """TOM_TAT first, then the DU_BAO parts; a temporary file in the same folder, then an atomic replace."""
    tmp = out_path.with_name(f".{out_path.name}.{os.getpid()}.tmp")
    sheets = [Sheet(pe.SHEET_SUMMARY, SUMMARY_COLUMNS, summary_rows, len(summary_rows), freeze_header=True,
                    autofilter=True)]
    sheets += [Sheet(nm, OUT_COLUMNS, rows, n, freeze_header=True, autofilter=True) for nm, rows, n in parts]
    try:
        write_xlsx(tmp, sheets)
        os.replace(tmp, out_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read_summary(path: Path) -> list | None:
    """TOM_TAT rows (padded to SUMMARY_COLUMNS) of a day file; None when unreadable."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        return None
    try:
        if pe.SHEET_SUMMARY not in wb.sheetnames:
            return None
        ws = wb[pe.SHEET_SUMMARY]
        ws.reset_dimensions()
        rows = []
        for i, r in enumerate(ws.iter_rows(values_only=True)):
            if i == 0:
                continue
            r = list(r)[:len(SUMMARY_COLUMNS)]
            rows.append(r + [None] * (len(SUMMARY_COLUMNS) - len(r)))
        return rows
    finally:
        wb.close()


def info_of(rows: list) -> dict:
    return {r[1]: r[NOTE] for r in rows if r and r[0] == INFO}


_OWN_TEMP = re.compile(r"^\.(\d{8}(\.xlsx\.\d+\.tmp|\.[^.]+\.\d+\.spool)|ket_qua_cham\.csv\.\d+\.tmp)$")


def clean_stale(out_dir: Path, now: float | None = None) -> None:
    """Temporary files of a killed run of THIS script (its own names with a pid), older than a day."""
    now = time.time() if now is None else now
    for p in out_dir.glob(".*"):
        if _OWN_TEMP.match(p.name) and p.is_file():
            try:
                if now - p.stat().st_mtime > 86400:
                    p.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ snapshot
def build_snapshot(official: Path, learned: list, cal_rows: list, today: date, out_path: Path, *, factors: Path,
                   calendar_csv: str = "", limit_days: int | None = None, block_rows: int = pe.BLOCK_ROWS,
                   sheet_limit: int = MAX_DATA_ROWS, progress=None) -> dict:
    """Write out_path (see the module docstring); returns the statistics ({"written": False} when no row of the
    official file lies inside a window: nothing is written then)."""
    from openpyxl import load_workbook
    t0 = time.perf_counter()
    cal = store.calendar_tuples(cal_rows, anchored=True)    # 1.4.18: k from the anchor day when set (as the app)
    days = window_days(learned, cal, today)
    run = pe._Run(list(learned), cal, today, max(1, int(block_rows)), None)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    spools: dict[str, Spool] = {}
    tot: dict = defaultdict(lambda: [0, 0.0, 0.0])           # (window, target day, kho) -> rows, sum A, sum B
    read_rows = kept = 0
    official_summary: dict = {}
    wb = load_workbook(official, read_only=True, data_only=True)
    try:
        if pe.SHEET_SUMMARY in wb.sheetnames:
            for r in wb[pe.SHEET_SUMMARY].iter_rows(min_row=2, values_only=True):
                if r and r[0] in ("forecast_date", "data_cutoff_date"):
                    official_summary[r[0]] = str(r[1])[:10]
        for nm in wb.sheetnames:
            if not nm.startswith(pe.SHEET_PREFIX):
                continue
            kho = nm[len(pe.SHEET_PREFIX):]
            ws = wb[nm]
            header = pe._header(ws, strip=True)
            miss = [c for c in pe.REQUIRED if c not in header]
            if miss:
                raise ValueError(f"{nm}: missing columns {miss}")
            col = {h: i for i, h in enumerate(header)}
            width, i_td, i_hz = len(header), col["target_date"], col.get("horizon")
            c_fd = col.get("forecast_date")
            spool = spools.setdefault(kho, Spool(out_path.parent / f".{out_path.stem}.{kho}.{os.getpid()}.spool"))
            buf: list = []

            def flush():
                nonlocal kept
                out = []
                for o in run.block(buf, col, nm):
                    f, le, k, in_w, typ = o[width], o[width + 1], o[width + 3], o[width + 4], o[width + 5]
                    if not in_w:
                        continue
                    td = o[i_td]
                    row = [o[c_fd] if c_fd is not None else today, o[col["sku_code"]], o[col["fc_code"]], td,
                           o[i_hz] if i_hz is not None else None, o[col["forecast_source"]],
                           o[col["fallback_reason"]], o[col["forecast_used"]], le, f, typ, k, None]
                    out.append(row)
                    t = tot[(window_label(pe._as_date(td), typ, k), pe._as_date(td), kho)]
                    t[0] += 1
                    t[1] += _num(row[I_A]) or 0.0
                    t[2] += _num(le) or 0.0
                spool.add(out)
                kept += len(out)
                buf.clear()

            for values in ws.iter_rows(min_row=2, values_only=True):
                read_rows += 1
                if len(values) <= i_td or pe._as_date(values[i_td]) not in days:
                    continue
                if limit_days is not None and i_hz is not None and len(values) > i_hz:
                    h = _num(values[i_hz])
                    if h is not None and h > limit_days:
                        continue
                buf.append(pe._row(values, width, nm))
                if len(buf) >= run.block_rows:
                    flush()
                    if progress:
                        progress(f"{nm}: {read_rows} dong doc, {kept} dong giu")
            if buf:
                flush()
    except BaseException:
        for s in spools.values():
            s.remove()
        raise
    finally:
        wb.close()
    stats = {"written": False, "read_rows": read_rows, "kept_rows": kept, "official": official.name}
    if kept == 0:
        for s in spools.values():
            s.remove()
        return stats
    st = official.stat()
    parts = []
    split_note = []
    for kho, s in spools.items():
        ps = split_parts(pe.SHEET_PREFIX + kho, s, sheet_limit)
        parts += ps
        if len(ps) > 1:
            split_note.append(f"{kho}: {s.n} dong -> {', '.join(f'{nm} ({n})' for nm, _it, n in ps)}")
    c = run.c
    wins: dict = defaultdict(lambda: [0, 0.0, 0.0])
    for (w, _d, _k), (n, a, b) in tot.items():
        x = wins[w]
        x[0] += n
        x[1] += a
        x[2] += b
    tds = sorted({d for (_w, d, _k) in tot})
    summary = [_info("forecast_date", f"{today:%Y-%m-%d}"), _info("official_path", official),
               _info("official_size_bytes", st.st_size),
               _info("official_mtime", datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")),
               _info("official_tom_tat", json.dumps(official_summary)), _info("factors_dir", factors),
               _info("factors_sha256", factors_hash(factors)), _info("calendar_csv", calendar_csv),
               _info("code_version", code_note()),
               _info("created_at", f"{now_vn():%Y-%m-%d %H:%M:%S}"),
               _info("limit_days", limit_days if limit_days is not None else "horizon of the file"),
               _info("so_dong_doc", read_rows), _info("so_dong_ghi", kept),
               _info("so_dong_ap_he_so", c["applied"]), _info("so_dong_doi", c["changed"]),
               _info("so_dong_nam_trong_khung_2_loai_le", c["overlap"]),
               _info("he_so_loi", c["factor_bad"]), _info("lam_tron_khac_ban_chinh_thuc", c["round_mismatch"]),
               _info("khos", json.dumps(sorted(spools))), _info("target_min", tds[0].isoformat()),
               _info("target_max", tds[-1].isoformat()), _info("target_days", json.dumps([d.isoformat() for d in tds])),
               _info("cat_sheet", "; ".join(split_note) if split_note else
                     f"khong (gioi han {sheet_limit} dong moi sheet)")]
    for w, (n, a, b) in sorted(wins.items()):
        summary.append(_srow(WINDOW, khoa=w, so_dong=n, tong_A=_i(a), tong_B=_i(b), chenh=_i(b - a)))
    for (w, d, k), (n, a, b) in sorted(tot.items(), key=lambda x: (x[0][0], x[0][1], x[0][2])):
        summary.append(_srow(DAY, khoa=w, ngay=d.isoformat(), kho=k, so_dong=n, tong_A=_i(a), tong_B=_i(b),
                             chenh=_i(b - a)))
    try:
        write_book(out_path, summary, parts)
    finally:
        for s in spools.values():
            s.remove()
    stats.update({"written": True, "out_path": str(out_path), "bytes": out_path.stat().st_size,
                  "sheets": {nm: n for nm, _it, n in parts}, "seconds": round(time.perf_counter() - t0, 1),
                  "windows": {w: [n, _i(a), _i(b)] for w, (n, a, b) in sorted(wins.items())},
                  "n_applied": c["applied"], "n_changed": c["changed"]})
    return stats


def _i(x):
    return int(x) if float(x).is_integer() else round(float(x), 6)


# ------------------------------------------------------------------ actuals
class Actuals:
    """qty per (day, FC, SKU) of the complete days of the windows, and the (day, FC) pairs that are loaded."""

    def __init__(self):
        self.qty: dict = {}
        self.loaded: set = set()
        self.source = ""

    def get(self, td: date, fc, sku):
        """None when the day is not loaded for that FC; 0.0 for a loaded day without a row of the SKU."""
        key = (td.isoformat(), fc)
        if key not in self.loaded:
            return None
        return self.qty.get((td.isoformat(), fc, sku), 0.0)

    def fcs_of(self, day: str) -> set:
        return {fc for d, fc in self.loaded if d == day}


def _ranges(days: list) -> list:
    out = []
    for d in sorted(days):
        if out and (d - out[-1][1]).days <= 1:
            out[-1][1] = d
        else:
            out.append([d, d])
    return out


def resolve_scope(con: sqlite3.Connection, ranges: list) -> str | None:
    """The ONE scope_key whose demand_daily rows are the actuals: the scope of the latest PUBLISHED row of
    forecast_refresh_runs; without such a row the only BIGQUERY: scope that has rows in the ranges (more than one: ValueError;
    none: None). Primary key prefix (scope_key, order_date) only, no LIKE scan."""
    try:
        row = con.execute("SELECT scope_key FROM forecast_refresh_runs WHERE status = 'PUBLISHED' "
                          "ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
    except sqlite3.OperationalError:                       # no such table (a DB before 1.3.1)
        row = None
    if row and row[0]:
        if not str(row[0]).startswith("BIGQUERY:"):
            raise ValueError("the data scope in use is not a BIGQUERY one: actuals not read")
        return row[0]
    keys = [r[0] for r in con.execute("SELECT scope_key FROM demand_daily WHERE scope_key >= 'BIGQUERY:' "
                                      "AND scope_key < 'BIGQUERY;' GROUP BY scope_key")]
    have = [k for k in keys if any(con.execute("SELECT 1 FROM demand_daily WHERE scope_key = ? AND order_date "
                                               "BETWEEN ? AND ? LIMIT 1", (k, lo.isoformat(), hi.isoformat())).fetchone()
                                   for lo, hi in ranges)]
    if len(have) > 1:
        raise ValueError(f"{len(have)} BIGQUERY scopes have rows in the window days and no published scope is "
                         "recorded: actuals not read")
    return have[0] if have else None


def load_actuals(days: list, *, db_path: Path | None = None, history: Path | None = None) -> Actuals:
    """Read-only (mode=ro, query_only) actuals of `days`: demand_daily of the app DB (one exact scope_key) or the daily
    table of history."""
    a = Actuals()
    if not days:
        return a
    src = Path(history) if history else Path(db_path)
    if not src.is_file():
        raise ValueError(f"actual source not found: {src.name}")
    ranges = _ranges(days)
    con = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        con.execute("PRAGMA query_only = 1")
        if history:
            sql, scope = ("SELECT order_date, fc_code, sku_code, SUM(qty) FROM daily WHERE order_date BETWEEN ? AND ? "
                          "GROUP BY order_date, fc_code, sku_code"), None
            a.source = f"{src.name} table daily"
        else:
            scope = resolve_scope(con, ranges)
            sql = ("SELECT order_date, fc_id, sku_id, SUM(qty) FROM demand_daily WHERE scope_key = ? "
                   "AND order_date BETWEEN ? AND ? GROUP BY order_date, fc_id, sku_id")
            a.source = f"demand_daily (mode=ro, scope_key {scope})"
            if scope is None:
                return a
        for lo, hi in ranges:
            args = (lo.isoformat(), hi.isoformat()) if scope is None else (scope, lo.isoformat(), hi.isoformat())
            for d, fc, sku, q in con.execute(sql, args):
                a.loaded.add((d, fc))
                a.qty[(d, fc, sku)] = float(q or 0.0)
    finally:
        con.close()
    return a


# ------------------------------------------------------------------ metrics
class Metrics:
    """Sums per (window, scope) of the cells that have an actual. 'Dung' = classify_cells(...) == DUNG; 'Dung S2' = Dung
    and not (actual 0 and forecast > 0) (reports\\4b-theo-sku-20261120\\code\\a2_do_thoi_gian_theo_sku.py)."""

    def __init__(self, abc_maps: dict):
        self.abc_maps = abc_maps
        self.sums: dict = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0])
        self.days: dict = defaultdict(set)
        self.skipped = 0
        self._buf: list = []

    def add(self, label, typ, fc, sku, td, a, b, act, model) -> None:
        a, b = _num(a), _num(b)
        if a is None or b is None or act is None or not math.isfinite(act):
            self.skipped += 1
            return
        self._buf.append((label, self.abc_maps.get(typ, {}).get((fc, sku)), td, a, b, act, model))
        if len(self._buf) >= METRIC_BLOCK:
            self.flush()

    def flush(self) -> None:
        if not self._buf:
            return
        labels = np.array([x[0] for x in self._buf], dtype=object)
        abc = np.array([x[1] for x in self._buf], dtype=object)
        A = np.array([x[3] for x in self._buf], dtype=float)
        B = np.array([x[4] for x in self._buf], dtype=float)
        act = np.array([x[5] for x in self._buf], dtype=float)
        model = np.array([x[6] for x in self._buf], dtype=bool)
        dA = classify_cells(A, act, abc) == "DUNG"
        dB = classify_cells(B, act, abc) == "DUNG"
        sA = dA & ~((act == 0) & (A > 0))
        sB = dB & ~((act == 0) & (B > 0))
        for w in set(labels.tolist()):
            m = labels == w
            self.days[w].update(x[2] for x, mm in zip(self._buf, m) if mm)
            for scope, mm in ((SCOPE_ALL, m), (SCOPE_MODEL, m & model)):
                if not mm.any():
                    continue
                s = self.sums[(w, scope)]
                s[0] += int(mm.sum())
                s[1] += float(act[mm].sum())
                s[2] += float(A[mm].sum())
                s[3] += float(B[mm].sum())
                s[4] += float(np.abs(A[mm] - act[mm]).sum())
                s[5] += float(np.abs(B[mm] - act[mm]).sum())
                s[6] += int(dA[mm].sum())
                s[7] += int(dB[mm].sum())
                s[8] += int(sA[mm].sum())
                s[9] += int(sB[mm].sum())
        self._buf = []

    def rows(self, forecast_date: date) -> list:
        self.flush()
        out = []
        for (w, scope), s in sorted(self.sums.items()):
            n, act, a, b, ea, eb, da, db, s2a, s2b = s
            nd = len(self.days[w]) if scope == SCOPE_ALL else None
            out.append(_srow(CHAM, khoa=w, ngay=forecast_date.isoformat(), pham_vi=scope, so_dong=n, so_ngay=nd,
                             tong_A=_i(a), tong_B=_i(b), thuc_te=_i(act), sai_A=_i(ea), sai_B=_i(eb), dung_A=da,
                             dung_B=db, s2_A=s2a, s2_B=s2b))
        return out


def abc_maps(learned: list) -> dict:
    out = {}
    for lt in learned:
        sa = lt.sku_abc
        out[lt.holiday_type] = {(str(f), str(s)): str(a) for f, s, a in zip(sa["fc_id"], sa["sku_id"], sa["abc"])}
    return out


def _is_model(row) -> bool:
    return row[I_SRC] == pe.LIGHTGBM and row[I_REASON] in (None, "", pe.REASON_PREVIOUS)


# ------------------------------------------------------------------ fill actuals
def _fill_sheets(wb, path: Path, actuals: Actuals, today: date, met: Metrics, spools: list, progress):
    """Every DU_BAO_* sheet of the open day file -> a spool with the actuals filled; the metrics of the filled cells
    go to `met`. Returns (last target day that got an actual or None, {complete target day: set of FCs seen},
    every FC seen)."""
    filled_to, days, fcs = None, defaultdict(set), set()
    for nm in wb.sheetnames:
        if not nm.startswith(pe.SHEET_PREFIX):
            continue
        ws = wb[nm]
        ws.reset_dimensions()
        it = ws.iter_rows(values_only=True)
        hdr = list(next(it, []))
        if tuple(h for h in hdr if h is not None) != OUT_COLUMNS:
            raise ValueError(f"{path.name}/{nm}: unexpected columns")
        sp = Spool(path.parent / f".{path.stem}.{nm}.{os.getpid()}.spool")
        spools.append((nm, sp))
        blk: list = []
        for v in it:
            r = [pe._cell(x) for x in list(v)[:len(OUT_COLUMNS)]]
            r += [None] * (len(OUT_COLUMNS) - len(r))
            td = pe._as_date(r[I_TD])
            fcs.add(r[I_FC])
            if td is not None and td < today:
                days[td.isoformat()].add(r[I_FC])
                q = actuals.get(td, r[I_FC], r[I_SKU])
                if q is not None:
                    r[I_ACT] = q
                    filled_to = td if filled_to is None or td > filled_to else filled_to
            else:
                r[I_ACT] = None
            if r[I_ACT] is not None and r[I_K] is not None and r[I_TYPE]:
                met.add(window_label(td, r[I_TYPE], r[I_K]), r[I_TYPE], r[I_FC], r[I_SKU], td, r[I_A], r[I_B],
                        float(r[I_ACT]), _is_model(r))
            blk.append(r)
            if len(blk) >= 20_000:
                sp.add(blk)
                blk = []
        sp.add(blk)
        if progress:
            progress(f"{path.name} {nm}: {sp.n} dong")
    return filled_to, days, fcs


def needs_fill(info: dict, actuals: Actuals, today: date, force: bool = False) -> str | None:
    """None = rewrite the file; else why not. A complete target day is (re)filled when it was never recorded, or when
    its record lacks an FC that is loaded now and the day is at most REFILL_DAYS old (late loads); a day that is
    complete (every FC of the file loaded) is never touched again."""
    try:
        tmin = date.fromisoformat(info["target_min"])
        tmax = date.fromisoformat(info["target_max"])
    except (KeyError, ValueError, TypeError):
        return "no target_min / target_max in TOM_TAT"
    last_complete = today - timedelta(days=1)
    if tmin > last_complete:
        return "no complete target day yet"
    if force:
        return None
    try:
        rec = json.loads(info.get("actual_days") or "{}")
        khos = json.loads(info.get("khos") or "null") or json.loads(info.get("actual_fcs") or "null")
        tdays = json.loads(info.get("target_days") or "null")
    except ValueError:
        return None
    if not khos or not tdays:
        return None
    for key in tdays:
        if key > last_complete.isoformat():
            continue
        if key not in rec:
            return None
        got = set(rec[key])
        if got != set(khos) and (today - date.fromisoformat(key)).days <= REFILL_DAYS and actuals.fcs_of(key) - got:
            return None
    return "already filled"


def fill_file(path: Path, actuals: Actuals, today: date, maps: dict, *, force=False, sheet_limit=MAX_DATA_ROWS,
              progress=None) -> str:
    """Fill actual_qty of one day file; returns "filled" or "skipped: <why>" (see needs_fill)."""
    from openpyxl import load_workbook
    summary = read_summary(path)
    if summary is None:
        return "skipped: unreadable summary"
    info = info_of(summary)
    try:
        fdate = date.fromisoformat(path.stem[:4] + "-" + path.stem[4:6] + "-" + path.stem[6:8])
    except ValueError:
        return "skipped: not a day file"
    why = needs_fill(info, actuals, today, force)
    if why:
        return f"skipped: {why}"
    met = Metrics(maps)
    spools: list = []
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        try:
            filled_to, days, fcs = _fill_sheets(wb, path, actuals, today, met, spools, progress)
        finally:
            wb.close()                                       # the file is replaced below: it must not be open
        rec = {d: sorted(f for f in fs if (d, f) in actuals.loaded) for d, fs in sorted(days.items())}
        keep = [r for r in summary if not (r[0] == CHAM or (r[0] == INFO and r[1] in ACTUAL_KEYS))]
        new = keep + [_info("actual_filled_until", filled_to.isoformat() if filled_to else None),
                      _info("actual_days", json.dumps(rec)), _info("actual_fcs", json.dumps(sorted(fcs))),
                      _info("actual_source", actuals.source),
                      _info("actual_filled_at", f"{now_vn():%Y-%m-%d %H:%M:%S}"),
                      _info("actual_rule", "ngay hoan tat = target_date < hom nay (gio VN) va kho do da nap ngay do; "
                                           "SKU x kho khong co dong trong ngay da nap = 0 (quy tac actual_daily); ngay "
                                           "chua nap = de trong, nap lai den " + str(REFILL_DAYS) + " ngay sau ngay do"),
                      ] + met.rows(fdate)
        parts = []
        for nm, sp in spools:
            parts += split_parts(nm, sp, sheet_limit) if sp.n > sheet_limit else [(nm, sp.rows(), sp.n)]
        write_book(path, new, parts)
    finally:
        for _nm, sp in spools:
            sp.remove()
    return "filled"


def day_files(out_dir: Path) -> list:
    return sorted(p for p in Path(out_dir).iterdir() if p.is_file() and DAY_FILE.match(p.name))


def rebuild_csv(out_dir: Path) -> int:
    """<out-dir>\\ket_qua_cham.csv from the CHAM rows of every day file (rebuilt, written atomically)."""
    rows, tot = [], defaultdict(lambda: [0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0])
    for p in day_files(out_dir):
        s = read_summary(p)
        for r in s or []:
            if r[0] != CHAM:
                continue
            w, fd, scope = r[1], r[2], r[4]
            vals = [r[5] or 0, r[6] or 0, r[10] or 0, r[7] or 0, r[8] or 0, r[11] or 0, r[12] or 0, r[13] or 0,
                    r[14] or 0, r[15] or 0, r[16] or 0]
            rows.append((w, fd, scope, vals))
            t = tot[(w, scope)]
            for i, v in enumerate(vals):
                t[i] += v
    out = [_csv_row(w, fd, sc, v) for w, fd, sc, v in sorted(rows, key=lambda x: (x[0], x[1], x[2]))]
    for (w, sc), v in sorted(tot.items()):
        out.append(_csv_row(w, "TAT_CA", sc, v, days=False))
    path = Path(out_dir) / CSV_NAME
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(CSV_COLUMNS)
            wr.writerows(out)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return len(out)


def _csv_row(w, fd, scope, v, days=True) -> list:
    n, nd, act, a, b, ea, eb, da, db, s2a, s2b = v
    r = lambda x, y: round(x / y, 6) if y else None            # noqa: E731
    wa, wb_, ra, rb = r(ea, act), r(eb, act), r(a, act), r(b, act)
    pa, pb, qa, qb = r(da, n), r(db, n), r(s2a, n), r(s2b, n)

    def flag(x, y, ok):
        return None if x is None or y is None else int(ok(x, y))
    return [w, fd, scope, n, nd if nd and days else None, _i(act), _i(a), _i(b), ra, rb, wa, wb_, pa, pb, qa, qb,
            flag(wa, wb_, lambda x, y: y < x), flag(pa, pb, lambda x, y: y >= x), flag(qa, qb, lambda x, y: y >= x),
            flag(ra, rb, lambda x, y: abs(y - 1) < abs(x - 1))]


# ------------------------------------------------------------------ command line
def _load_learned(factors: Path, calendar: Path):
    cal_rows = store.read_calendar_csv(calendar)
    learned = store.from_csv_dir(factors, cal_rows)
    if not learned:
        raise ValueError("no learned holiday type in the factors folder")
    return cal_rows, learned


def snapshot_main(a, today: date, data_dir: Path | None) -> int:
    ymd = f"{today:%Y%m%d}"
    day_dir = data_dir / "exports" / "du_bao" / ymd
    official = newest_official(day_dir, ymd)
    check_ready(official, Path(a.run_dir), ignore_locks=a.ignore_locks, min_age=a.min_age)
    cal_rows, learned = _load_learned(Path(a.factors_dir), Path(a.calendar))
    out_dir = Path(a.out_dir)
    out_path = out_dir / f"{ymd}.xlsx"
    try:
        if a.skip_if_done and out_path.exists():
            info = info_of(read_summary(out_path) or [])
            st = official.stat()
            if (info.get("official_path") == str(official) and info.get("official_size_bytes") == str(st.st_size)
                    and info.get("official_mtime") == datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                    and info.get("factors_sha256") == factors_hash(Path(a.factors_dir))):
                say(f"snapshot {out_path.name}: already done for {official.name}, nothing to do")
                return EX_OK
        say(f"snapshot {ymd}: {official.name} ({official.stat().st_size / 2 ** 20:.1f} MB), {len(learned)} loai le")
        stats = build_snapshot(official, learned, cal_rows, today, out_path, factors=Path(a.factors_dir),
                               calendar_csv=str(a.calendar), limit_days=a.limit_days, progress=say,
                               sheet_limit=a.sheet_limit)
    except (OSError, zipfile.BadZipFile) as e:      # a file in use (Excel open on the output, official being replaced)
        raise NotReady(f"file access failed ({type(e).__name__}: {getattr(e, 'strerror', None) or e})") from None
    if not stats["written"]:
        say(f"snapshot {ymd}: no row of {official.name} inside a holiday window ({stats['read_rows']} rows read): "
            "nothing written")
        return EX_OK
    say(f"snapshot {ymd}: {stats['kept_rows']} dong / {stats['read_rows']} doc, {stats['bytes'] / 2 ** 20:.1f} MB, "
        f"{stats['seconds']} s, ap he so {stats['n_applied']}, doi {stats['n_changed']}")
    for w, (n, x, y) in stats["windows"].items():
        say(f"  {w}: {n} dong, A {x}, B {y}")
    return EX_OK


def fill_main(a, today: date, data_dir: Path | None) -> int:
    out_dir = Path(a.out_dir)
    cal_rows, learned = _load_learned(Path(a.factors_dir), Path(a.calendar))
    cal = store.calendar_tuples(cal_rows, anchored=True)    # 1.4.18: k from the anchor day when set (as the app)
    days = [d for d in window_days(learned, cal, None) if d < today]
    files = day_files(out_dir)
    if not files:
        say("fill-actual: no day file in the output folder")
        return EX_OK
    try:
        actuals = load_actuals(days, db_path=None if a.history else data_dir / "db" / "app.db",
                               history=Path(a.history) if a.history else None)
    except sqlite3.OperationalError as e:               # database locked / busy: run again later
        raise NotReady(f"actual source busy ({e})") from None
    say(f"fill-actual: {len(files)} file(s), {len(actuals.loaded)} (day, kho) loaded, {len(actuals.qty)} cells, "
        f"source {actuals.source}")
    maps = abc_maps(learned)
    res, busy = defaultdict(int), False
    for p in files:
        t = time.perf_counter()
        try:
            r = fill_file(p, actuals, today, maps, force=a.force, sheet_limit=a.sheet_limit, progress=None)
        except (OSError, zipfile.BadZipFile) as e:      # e.g. the owner has the file open in Excel: later run retries
            r, busy = f"skipped: file in use ({type(e).__name__})", True
        res[r.split(":")[0]] += 1
        say(f"  {p.name}: {r} ({time.perf_counter() - t:.1f} s)")
    try:
        n = rebuild_csv(out_dir)
    except OSError as e:
        say(f"fill-actual: {CSV_NAME} not written ({type(e).__name__})")
        n, busy = "not written:", True
    say(f"fill-actual: {dict(res)}; {CSV_NAME} {n} row(s)")
    return EX_NOT_READY if busy else EX_OK


# ------------------------------------------------------------------ repeated exit 3
def notify_owner(title: str, text: str) -> bool:
    """One message through scripts\\ops\\runner\\notify.py (toast + phone), best effort: never raises. Status text only."""
    try:
        if NOTIFY_SCRIPT is None or not Path(NOTIFY_SCRIPT).is_file():
            return False
        subprocess.run([sys.executable, "-X", "utf8", str(NOTIFY_SCRIPT), title, text, "--priority", "high"],
                       timeout=60, check=False, creationflags=0x08000000 if sys.platform == "win32" else 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def update_state(out_dir: Path, rc: int, reason: str = "") -> None:
    """Counts consecutive exit-3 runs in <out-dir>\\trang_thai.json; the third one appends a line to LUU_Y.txt and sends
    ONE notification (once per streak). A run that ends 0 resets the count; an error run (2) leaves it. Never raises."""
    try:
        path = Path(out_dir) / STATE_NAME
        try:
            st = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(st, dict):
                st = {}
        except (OSError, ValueError):
            st = {}
        n, alerted = int(st.get("consecutive_exit3", 0)), bool(st.get("alerted", False))
        if rc == EX_NOT_READY:
            n += 1
            st["last_reason"] = reason[:200]
            if n >= NOT_READY_ALERT and not alerted:
                msg = (f"{now_vn():%Y-%m-%d %H:%M}: {n} lan chay lien tiep chua doc duoc Excel chinh thuc "
                       f"(thoat ma 3): {reason[:200]}")
                with open(Path(out_dir) / NOTICE_NAME, "a", encoding="utf-8", newline="\n") as f:
                    f.write(msg + "\n")
                notify_owner("[Song song A/B] Chua luu duoc so A/B",
                             f"{n} lan chay lien tiep chua doc duoc Excel chinh thuc: {reason[:120]}. Xem {NOTICE_NAME}.")
                alerted = True
        elif rc == EX_OK:
            n, alerted = 0, False
        st.update(consecutive_exit3=n, alerted=alerted, updated_at=f"{now_vn():%Y-%m-%d %H:%M:%S}")
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - the job never fails because of its own bookkeeping
        pass


def _stage(fn, a, today, data_dir, what: str):
    """(exit code, reason) of one stage: NotReady -> 3, a bad input -> 2 (logged); other errors propagate."""
    try:
        return fn(a, today, data_dir), ""
    except NotReady as e:
        say(f"{what}: not ready (exit 3, run again later): {e}")
        return EX_NOT_READY, str(e)
    except (ValueError, FileNotFoundError) as e:
        say(f"{what}: error: {e}")
        return EX_ERROR, str(e)


def main(argv: list[str] | None = None) -> int:
    global _LOG
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", help="data folder (default: data_dir of storage.json, read only)")
    ap.add_argument("--date", help="day of the run YYYYMMDD (default: today, Vietnam time)")
    ap.add_argument("--factors-dir", default=str(DEFAULT_FACTORS))
    ap.add_argument("--calendar", default=str(DEFAULT_CALENDAR), help="calendar CSV (year,holiday_type,date_from,...)")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--limit-days", type=int, help="keep rows with horizon <= N (default: every horizon of the file)")
    ap.add_argument("--fill-actual", action="store_true", help="fill actual_qty of the day files and rebuild the CSV")
    ap.add_argument("--all", action="store_true", help="snapshot (skipped when already done) then --fill-actual")
    ap.add_argument("--history", help="actuals from this history.sqlite (table daily) instead of the app DB")
    ap.add_argument("--force", action="store_true", help="--fill-actual: rewrite files even when already filled; "
                    "snapshot: ignore the 'already done' check")
    ap.add_argument("--skip-if-done", action="store_true", help="snapshot: nothing to do when the day file was built "
                    "from this very official file and factors")
    ap.add_argument("--ignore-locks", action="store_true", help="do not look at OPS_LOCK / HEAVY_LOCK (read only job)")
    ap.add_argument("--run-dir", default=str(DEFAULT_RUN_DIR), help="folder of OPS_LOCK / HEAVY_LOCK")
    ap.add_argument("--min-age", type=float, default=MIN_AGE_SECONDS, help="seconds since the official file changed")
    ap.add_argument("--sheet-limit", type=int, default=MAX_DATA_ROWS, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.date and not re.fullmatch(r"\d{8}", a.date):
        print("--date must be YYYYMMDD", file=sys.stderr)
        return EX_ERROR
    today = datetime.strptime(a.date, "%Y%m%d").date() if a.date else today_vn()
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _LOG = out_dir / "log.txt"
    clean_stale(out_dir)
    if a.all:
        a.skip_if_done = not a.force
    snap = not a.fill_actual or a.all
    rcs, reason = [], ""
    try:
        data_dir = Path(a.data_dir) if a.data_dir else None
        if data_dir is None and not (a.fill_actual and a.history):
            data_dir = storage_data_dir()
        if snap:
            rc, reason = _stage(snapshot_main, a, today, data_dir, "snapshot")
            rcs.append(rc)
        if a.fill_actual or a.all:                           # the fill runs even when the snapshot ended 3 (or 2)
            rcs.append(_stage(fill_main, a, today, data_dir, "fill-actual")[0])
    except ValueError as e:
        say(f"error: {e}")
        rcs.append(EX_ERROR)
    finally:
        pk = peak_ram_mb()
        if pk:
            say(f"peak RAM: working set {pk[0]} MB, commit {pk[1]} MB")
    rc = next((x for x in rcs if x), EX_OK)
    if snap and rcs:
        update_state(out_dir, rcs[0], reason)
    return rc


if __name__ == "__main__":
    sys.exit(main())
