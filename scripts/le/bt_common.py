"""Shared helpers of the Tet 2026 SEL2 backtest sandbox scripts (bt_sandbox_load.py, bt_replay_run.py).

Nothing here imports the app: the sandbox environment (DF_DATA_DIR, LOCALAPPDATA, TEMP ...) must be set BEFORE the
first `import app...` (setup_env), so the app never sees the real data folder or storage.json.

* setup_env(sbx): refuses a sandbox folder that is not on drive D:, or lies inside data\\runtime, a backups folder or
  %LOCALAPPDATA%\\DemandForecast; then points every app folder and TEMP / TMP / SQLITE_TMPDIR into the sandbox.
* gate(now, eta_s, excel_ready_today): PURE decision "start a work unit now or sleep" (Vietnam wall clock): a unit must
  not overlap 23:40-00:20, nor 00:40 -> the moment the day's official Excel exists (at the latest 12:00).
* in_hard_window(now): the production windows 23:45-00:15 and 00:45-03:45 (safety net between two LightGBM fits).
* excel_ready(exports_dir, day): du_bao_YYYYMMDD_v*.xlsx (or du_bao_YYYYMMDD.xlsx) in <exports_dir>\\YYYYMMDD
  (directory listing only, no file is opened).
* Checkpoint: JSON written whole (temporary file + os.replace), never a half-written file.
* HeavyLock: the machine-wide HEAVY_LOCK of scripts\\ops\\runner\\common.py (acquire waits, release on sleep / end).
* free_gib(path), memory_mb(), on_ac_power(): resource readings (Windows API; None when unknown)."""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))
import ops_config  # noqa: E402  (machine paths: DF_OPS_* env > scripts\ops\ops_config.json > computed default)

VN = ZoneInfo("Asia/Ho_Chi_Minh")
GIB = 1024 ** 3
# the MAIN working tree even when run from a git worktree: HEAVY_LOCK / OPS_LOCK / run\ are not split per worktree
_MAIN_ROOT = ops_config._main_root(ops_config.PROJECT_ROOT)
DEFAULT_SBX = ops_config.get("tmp", _MAIN_ROOT.parent / "tmp") / "le_bt_sbx"     # outside the git tree
DEFAULT_RUNNER_DIR = _MAIN_ROOT / "scripts" / "ops" / "runner"
MIN_FREE_GIB = 38.0          # owner: drive D floor 37 GiB (as Windows shows it) + 1 GiB margin before each unit / batch
MIN_RAM_MB = 3072
POLL_S = 600                 # re-check of the "Excel exported" signal while inside 00:40 -> Excel

# (start "HH:MM", end "HH:MM", end on the next day, reason); W2 ends early once the day's Excel exists
W1 = ((23, 40), (0, 20), True, "NIGHT_2340_0020")
W2 = ((0, 40), (12, 0), False, "NIGHT_0040_TO_EXCEL")
HARD = (((23, 45), (0, 15), True), ((0, 45), (3, 45), False))


def now_vn() -> datetime:
    """Vietnam wall clock, naive (the gate works on naive Vietnam times)."""
    return datetime.now(VN).replace(tzinfo=None)


def __getattr__(name: str):
    """DEFAULT_EXPORTS_DIR = <app data folder>\\exports\\du_bao (DF_OPS_DATA_DIR / ops_config.json "data_dir" / storage.json,
    read only), resolved on first use so that importing this module needs no storage.json; never a guessed path."""
    if name == "DEFAULT_EXPORTS_DIR":
        try:
            return ops_config.data_dir() / "exports" / "du_bao"
        except (OSError, ValueError, RuntimeError) as e:
            raise RuntimeError("DEFAULT_EXPORTS_DIR: the data folder is unknown (" + str(e) + "); set DF_OPS_DATA_DIR "
                               "or pass --exports-dir") from e
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ------------------------------------------------------------------ environment
def _parts(p: Path) -> list[str]:
    return [x.casefold() for x in Path(p).resolve().parts]


def _inside(p: Path, root: Path) -> bool:
    a, b = _parts(p), _parts(root)
    return len(a) >= len(b) and a[:len(b)] == b


def refused_sbx(sbx: Path) -> str | None:
    """Why `sbx` may not be the sandbox folder (None = allowed)."""
    p = Path(sbx).resolve()
    if p.drive.upper() != "D:":
        return "the sandbox must be on drive D: (owner: never drive C)"
    parts = _parts(p)
    for i in range(len(parts) - 1):
        if parts[i:i + 2] == ["data", "runtime"]:
            return "the sandbox may not lie inside data\\runtime"
    if any(x in ("backups", "checkpoints") for x in parts):
        return "the sandbox may not lie inside a backups / checkpoints folder"
    la = os.environ.get("DF_REAL_LOCALAPPDATA") or os.environ.get("LOCALAPPDATA")
    if la and (_inside(p, Path(la) / "DemandForecast") or _inside(p, Path(la) / "Programs" / "DemandForecast")):
        return "the sandbox may not lie inside %LOCALAPPDATA%\\DemandForecast"
    return None


def sandbox_dirs(sbx: Path) -> dict:
    sbx = Path(sbx)
    return {"data": sbx / "data", "local": sbx / "local", "tmp": sbx / "tmp", "logs": sbx / "logs",
            "backups": sbx / "sbx_bk", "reports": sbx / "reports", "holiday": sbx / "holiday", "out": sbx / "out"}


def setup_env(sbx: Path) -> dict:
    """Point the app and the temporary files into the sandbox (call BEFORE importing app). Raises SystemExit(2) when
    refused_sbx refuses the folder."""
    why = refused_sbx(sbx)
    if why:
        raise SystemExit(f"refused: {why}")
    d = sandbox_dirs(sbx)
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DF_REAL_LOCALAPPDATA", os.environ.get("LOCALAPPDATA", ""))
    os.environ.pop("DF_STORAGE_CONFIG", None)
    env = {"DF_DATA_DIR": d["data"], "LOCALAPPDATA": d["local"], "DF_LOGS_DIR": d["logs"],
           "DF_BACKUPS_DIR": d["backups"], "DF_REPORTS_DIR": d["reports"], "DF_HOLIDAY_DIR": d["holiday"],
           "TEMP": d["tmp"], "TMP": d["tmp"], "SQLITE_TMPDIR": d["tmp"]}
    for k, v in env.items():
        os.environ[k] = str(v)
    os.environ["DF_DISABLE_SCHEDULER"] = "1"
    os.environ.setdefault("PYTHONUTF8", "1")
    import tempfile
    tempfile.tempdir = str(d["tmp"])
    return d


def check_db_in_sandbox(sbx: Path) -> Path:
    """The app's database path after setup_env; SystemExit when it is not inside the sandbox (never the real DB)."""
    from app import paths
    db = Path(paths.db_path())
    if not _inside(db, Path(sbx)):
        raise SystemExit(f"refused: the configured database is not inside the sandbox ({db})")
    return db


def add_backend_path() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))


# ------------------------------------------------------------------ resources
def free_gib(path) -> float:
    return shutil.disk_usage(str(Path(path).anchor or path)).free / GIB


class _MS(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def memory_mb() -> dict:
    """{"ram_free": MB of free physical memory, "commit_free": MB of free commit}; None values when unknown."""
    try:
        m = _MS()
        m.dwLength = ctypes.sizeof(_MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return {"ram_free": m.ullAvailPhys // 2 ** 20, "commit_free": m.ullAvailPageFile // 2 ** 20}
    except (AttributeError, OSError):
        pass
    return {"ram_free": None, "commit_free": None}


class _SPS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong)]


def on_ac_power() -> bool | None:
    """True on AC, False on battery, None when unknown (desktop / no reading: never blocks)."""
    try:
        s = _SPS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return {0: False, 1: True}.get(s.ACLineStatus)
    except (AttributeError, OSError):
        pass
    return None


def no_new_unit_after() -> datetime | None:
    """Optional Vietnam wall-clock deadline from the environment variable BT_NO_NEW_UNIT_AFTER ("YYYY-MM-DD HH:MM"): a
    unit / batch that has not started by then is not started (clean stop, exit 3, checkpoint kept). None when unset."""
    v = os.environ.get("BT_NO_NEW_UNIT_AFTER", "").strip()
    if not v:
        return None
    return datetime.strptime(v, "%Y-%m-%d %H:%M")


def resource_block(sbx: Path, min_free_gib: float = MIN_FREE_GIB, min_ram_mb: int = MIN_RAM_MB,
                   readings: dict | None = None) -> str | None:
    """None when a unit may start, else the STOP reason (drive D below the floor, RAM below the limit, battery).
    readings (tests): {"free_gib", "ram_free", "ac"} instead of the machine's."""
    stop = no_new_unit_after()
    if stop is not None and now_vn() >= stop:
        return f"STOP_AT: no new unit after {stop:%Y-%m-%d %H:%M} (BT_NO_NEW_UNIT_AFTER)"
    r = readings if readings is not None else {"free_gib": free_gib(sbx), **memory_mb(), "ac": on_ac_power()}
    if r.get("free_gib") is not None and r["free_gib"] < min_free_gib:
        return f"DISK_LOW: drive D free {r['free_gib']:.2f} GiB < {min_free_gib} GiB"
    if r.get("ram_free") is not None and r["ram_free"] < min_ram_mb:
        return f"RAM_LOW: free RAM {r['ram_free']} MB < {min_ram_mb} MB"
    if r.get("ac") is False:
        return "ON_BATTERY: plug the charger in, then start again"
    return None


# ------------------------------------------------------------------ time gate (pure)
def _at(day: date, hm) -> datetime:
    return datetime(day.year, day.month, day.day, hm[0], hm[1])


def windows_around(now: datetime, excel_ready_today: bool) -> list[tuple[datetime, datetime, str]]:
    """The blocked windows of yesterday, today and tomorrow (Vietnam time). W2 of TODAY is gone once today's Excel
    exists; W2 of tomorrow is always blocked (its Excel cannot exist yet)."""
    today = now.date()
    out = []
    for off in (-1, 0, 1):
        d = today + timedelta(days=off)
        s, e, nxt, why = W1
        out.append((_at(d, s), _at(d + timedelta(days=1) if nxt else d, e), why))
        s, e, nxt, why = W2
        if not (off == 0 and excel_ready_today) and off >= 0:
            out.append((_at(d, s), _at(d, e), why))
    return sorted(out)


def gate(now: datetime, eta_s: float, excel_ready_today: bool, poll_s: float = POLL_S) -> tuple[bool, datetime | None, str]:
    """(start now?, wake-up time when not, reason). A unit expected to run [now, now + eta_s) may start only when it
    overlaps no blocked window. Wake-up: the end of the first overlapping window (23:40-00:20), or the next re-check of
    the Excel signal (now + poll_s, at the latest 12:00) inside / before 00:40 -> Excel."""
    end = now + timedelta(seconds=max(0.0, float(eta_s)))
    for ws, we, why in windows_around(now, excel_ready_today):
        if now < we and end > ws:
            if why == W2[3]:
                return False, min(we, now + timedelta(seconds=poll_s)), why
            return False, we, why
    return True, None, "OK"


def in_hard_window(now: datetime) -> bool:
    """Inside 23:45-00:15 or 00:45-03:45 (production slots): a LightGBM training stops cleanly before its next fit."""
    t = (now.hour, now.minute)
    for s, e, nxt in HARD:
        if (nxt and (t >= s or t < e)) or (not nxt and s <= t < e):
            return True
    return False


def excel_ready(exports_dir: Path, day: date) -> bool:
    """The day's official Excel exists: <exports_dir>\\YYYYMMDD\\du_bao_YYYYMMDD[_v*].xlsx (names only)."""
    ymd = day.strftime("%Y%m%d")
    folder = Path(exports_dir) / ymd
    try:
        names = [p.name.casefold() for p in folder.iterdir() if p.is_file()]
    except OSError:
        return False
    stem = f"du_bao_{ymd}"
    return any(n.endswith(".xlsx") and (n == stem + ".xlsx" or n.startswith(stem + "_v")) for n in names)


# ------------------------------------------------------------------ checkpoint
def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=True, indent=1, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ------------------------------------------------------------------ HEAVY_LOCK
class HeavyLock:
    """HEAVY_LOCK of the runner (scripts\\ops\\runner\\common.py): acquire() waits while another run holds it,
    release() frees it (sleep windows, end). Holder = this process (the lock frees itself if the process dies)."""

    def __init__(self, run: str, runner_dir: Path = DEFAULT_RUNNER_DIR, poll_s: float = 60.0, say=print):
        self.run, self.poll_s, self.say, self.held = run, poll_s, say, False
        if str(runner_dir) not in sys.path:
            sys.path.insert(0, str(runner_dir))
        import common as rc                                   # noqa: PLC0415 - the runner's module, by path
        self.rc = rc

    def acquire(self, step: str) -> None:
        said = None
        while True:
            try:
                why = self.rc.heavy_acquire(self.run, step, os.getpid())
            except OSError as e:
                why = f"HEAVY_LOCK not available ({type(e).__name__})"
            if not why:
                self.held = True
                return
            if why != said:
                said = why
                self.say(f"waiting for HEAVY_LOCK: {why}")
            time.sleep(self.poll_s)

    def release(self) -> None:
        if self.held:
            try:
                self.rc.heavy_release(self.run, os.getpid())
            except OSError:
                pass
            self.held = False
