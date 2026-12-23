"""Tet 2026 SEL2 backtest: replay of the SEL2 pipeline on the SANDBOX DB, in small work units with a checkpoint.

    python -X utf8 scripts/le/bt_replay_run.py [--sbx D:\\Buymed\\tmp\\le_bt_sbx] [--start 2026-01-11] [--end 2026-02-19]
           [--retention-days 36] [--dry-run] [--yes]

Calls the same functions as `app.cli sel2-replay` (pipeline.train_week / candidates_for_day / select_and_publish with
publish=False) but one unit at a time, in week order:
    train:<monday>:<model>   one LightGBM model of one weekly origin (MOC, V33_L112, V36_two_stage)
    cand:<day>               the 6 candidate forecasts of one day (candidate days = start - 34 .. end)
    sel:<day>                SEL2 of one forecast day of [start, end] -> out\\sel_<day>.parquet + out\\groups_<day>.parquet,
                             then store.apply_retention(day, 36) (owner-approved rolling deletion of the sandbox's
                             candidate_forecasts older than day - 36; the selection of later days never reads them)
Never writes candidates.parquet, never publishes, never exports.

Before EVERY unit: (a) Vietnam time gate (bt_common.gate): a unit expected to overlap 23:40-00:20 or 00:40 -> the day's
official Excel (du_bao_YYYYMMDD_v*.xlsx in data\\runtime\\exports\\du_bao\\YYYYMMDD, at the latest 12:00) does not start:
HEAVY_LOCK is released, the inputs are freed, the script sleeps and goes on by itself; (b) HEAVY_LOCK (waits);
(c) free RAM >= 3072 MB and drive D >= 38 GiB, (d) AC power: otherwise STOP (exit 3) with a stop note in the checkpoint.
A training is also stopped cleanly between two fits inside 23:45-00:15 / 00:45-03:45 (model.Cancelled, retried later).
The checkpoint (out\\checkpoint.json) records every finished unit: a new start skips them (and the DB skips trainings /
candidate days already SUCCEEDED). Nothing kills a process; Ctrl+C stops between units at the latest.
--dry-run: the plan (units, estimated hours), nothing imported from the app, nothing written."""
from __future__ import annotations

import argparse
import gc
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bt_common as bc  # noqa: E402

RUN_NAME = "LE2_BT_REPLAY"
TRAIN_ORDER = ("MOC", "V33_L112", "V36_two_stage")        # = pipeline.TRAIN_ORDER (checked at run time)
WINDOW_DAYS, HORIZONS = 28, 7                             # candidate history of a selection: D-34 .. D-1
# base seconds per unit (MEASURED on production 14/12/2026 and 15/10/2026, LE2-BT-SBX 3.2); the gate uses
# ETA_FACTOR x max(base, the slowest measured run of the same kind in this replay)
BASE_S = {"train:MOC": 120, "train:V33_L112": 480, "train:V36_two_stage": 900, "cand": 100, "sel": 140}
ETA_FACTOR = 1.5
EXIT_STOP = 3


def say(msg: str) -> None:
    print(f"{bc.now_vn():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


# ------------------------------------------------------------------ plan (pure)
def origin_of(d: date, weekday: int = 1) -> date:
    return d - timedelta(days=(d.isoweekday() - weekday) % 7)


def plan_units(start: date, end: date, weekday: int = 1, window_days: int = WINDOW_DAYS,
               horizons: int = HORIZONS) -> list[str]:
    """Units in execution order: per weekly origin (ascending) its 3 trainings, its candidate days, its SEL2 days."""
    first = start - timedelta(days=window_days + horizons - 1)
    days = [first + timedelta(days=i) for i in range((end - first).days + 1)]
    units = []
    for o in sorted({origin_of(d, weekday) for d in days}):
        units += [f"train:{o}:{m}" for m in TRAIN_ORDER]
        units += [f"cand:{d}" for d in days if origin_of(d, weekday) == o]
        units += [f"sel:{d}" for d in days if origin_of(d, weekday) == o and d >= start]
    return units


def kind_of(unit: str) -> str:
    p = unit.split(":")
    return f"train:{p[2]}" if p[0] == "train" else p[0]


def eta_s(unit: str, durations: dict) -> float:
    k = kind_of(unit)
    seen = durations.get(k) or []
    return ETA_FACTOR * max([BASE_S.get(k, 300)] + [float(x) for x in seen])


# ------------------------------------------------------------------ driver loop (testable: every effect injected)
class Stop(Exception):
    pass


def run_units(units: list[str], ckpt_path: Path, execute, *, clock=bc.now_vn, sleep=time.sleep,
              excel_ready=lambda day: False, resources=lambda: None, lock=None, on_sleep=lambda: None,
              monotonic=time.monotonic, max_units: int | None = None) -> dict:
    """Run the units not yet done in the checkpoint. execute(unit) does the work (exceptions propagate, except
    Retry -> the unit is tried again after the gate). Returns the checkpoint dict. Raises Stop on a resource block."""
    ck = bc.read_json(ckpt_path, None) or {"version": 1, "done": [], "durations": {}, "stops": []}
    done = set(ck["done"])
    n = 0
    for u in units:
        if u in done:
            continue
        if max_units is not None and n >= max_units:
            break
        while True:
            now = clock()
            ok, wake, why = bc.gate(now, eta_s(u, ck["durations"]), excel_ready(now.date()))
            if ok:
                break
            if lock is not None:
                lock.release()
            on_sleep()
            secs = max(1.0, (wake - now).total_seconds())
            say(f"{u}: not started ({why}); sleeping until {wake:%Y-%m-%d %H:%M}")
            sleep(secs)
        blk = resources()
        if blk:
            ck["stops"].append({"at": str(clock()), "unit": u, "reason": blk})
            bc.write_json(ckpt_path, ck)
            if lock is not None:
                lock.release()
            raise Stop(blk)
        if lock is not None:
            lock.acquire(u)
        t0 = monotonic()
        try:
            execute(u)
        except Retry as e:
            say(f"{u}: stopped cleanly ({e}); retried after the gate")
            if lock is not None:
                lock.release()
            on_sleep()
            return run_units(units, ckpt_path, execute, clock=clock, sleep=sleep, excel_ready=excel_ready,
                             resources=resources, lock=lock, on_sleep=on_sleep, monotonic=monotonic,
                             max_units=None if max_units is None else max_units - n)
        ck["durations"].setdefault(kind_of(u), []).append(round(monotonic() - t0, 1))
        ck["done"].append(u)
        done.add(u)
        ck["updated_at"] = str(clock())
        bc.write_json(ckpt_path, ck)
        n += 1
    return ck


class Retry(Exception):
    """A unit stopped cleanly (training cancelled inside a production window): run again after the gate."""


# ------------------------------------------------------------------ real execution (app imported lazily)
class Replay:
    def __init__(self, sbx: Path, out: Path, start: date, end: date, retention_days: int):
        from app.ml import model
        from app.ml.sel2 import pipeline, store
        self.pipeline, self.store, self.model = pipeline, store, model
        self.s = pipeline.settings()
        if self.s.spike_cleaning:
            raise SystemExit("refused: spike_cleaning is ON in the sandbox (the backtest runs with it OFF)")
        if tuple(pipeline.TRAIN_ORDER) != TRAIN_ORDER or self.s.window_days != WINDOW_DAYS:
            raise SystemExit("refused: the app's TRAIN_ORDER / window_days differ from this script's plan")
        self.scope = pipeline._scope(None)
        self.out, self.start, self.end, self.retention = out, start, end, retention_days
        self.inputs = None

    def _inputs(self):
        if self.inputs is None:
            say(f"loading the inputs up to {self.end}")
            self.inputs = self.pipeline.load(self.scope, self.end + timedelta(days=1), self.s)
        return self.inputs

    def free(self) -> None:
        if self.inputs is not None:
            self.inputs = None
            gc.collect()

    def __call__(self, unit: str) -> None:
        p = unit.split(":")
        if p[0] == "train":
            o, m = date.fromisoformat(p[1]), p[2]
            try:
                r = self.pipeline.train_week(o, models=[m], cancel=lambda: bc.in_hard_window(bc.now_vn()),
                                             inputs=self._inputs(), scope_key=self.scope)
            except self.model.Cancelled as e:
                raise Retry("production window") from e
            say(f"{unit}: trained {r['trained']} skipped {r['skipped']}")
        elif p[0] == "cand":
            r = self.pipeline.candidates_for_day(date.fromisoformat(p[1]), inputs=self._inputs(), scope_key=self.scope)
            say(f"{unit}: {r['status']} rows {r.get('rows')}")
        else:
            d = date.fromisoformat(p[1])
            inp = self._inputs()
            groups = inp.groups(d, self.s.group_mode, self.s.group_fixed_start, self.s.group_fixed_end)
            r = self.pipeline.select_and_publish(d, publish=False, inputs=inp, scope_key=self.scope,
                                                 fixed_groups=groups)
            sel = r["selection"].assign(forecast_date=str(d))
            import pandas as pd
            sel["target_date"] = pd.to_datetime(sel["target_date"]).dt.strftime("%Y-%m-%d")
            _atomic_parquet(sel, self.out / f"sel_{d}.parquet")
            g = groups.rename("group_code").reset_index()
            g.columns = ["sku_code", "fc_code", "group_code"]
            _atomic_parquet(g, self.out / f"groups_{d}.parquet")
            ret = self.store.apply_retention(d, self.retention)
            say(f"{unit}: {len(sel)} rows; retention cutoff {ret['cutoff']} days {ret['days']} rows {ret['rows']}")


def _atomic_parquet(df, path: Path) -> None:
    tmp = path.with_name(path.name + ".part")
    df.to_parquet(tmp, index=False)
    import os
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sbx", default=str(bc.DEFAULT_SBX))
    ap.add_argument("--start", default="2026-01-11")
    ap.add_argument("--end", default="2026-02-19")
    ap.add_argument("--retention-days", type=int, default=36)
    ap.add_argument("--exports-dir", default=None,
                    help="official export root (folder listing only: the 'Excel exported' signal); default: <app data folder>\\exports\\du_bao")
    ap.add_argument("--runner-dir", default=str(bc.DEFAULT_RUNNER_DIR))
    ap.add_argument("--min-free-gib", type=float, default=bc.MIN_FREE_GIB)
    ap.add_argument("--max-units", type=int, help="stop after this many units (a batch <= 4 hours)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan only")
    ap.add_argument("--yes", action="store_true", help="run (without it: the plan only)")
    a = ap.parse_args(argv)
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    if a.retention_days < WINDOW_DAYS + HORIZONS:
        say(f"refused: --retention-days {a.retention_days} < {WINDOW_DAYS + HORIZONS} (selection history)")
        return 2
    units = plan_units(start, end)
    sbx = Path(a.sbx)
    out = sbx / "out"
    ck = bc.read_json(out / "checkpoint.json", None) or {"done": [], "durations": {}}
    todo = [u for u in units if u not in set(ck["done"])]
    tot = sum(BASE_S.get(kind_of(u), 300) for u in todo)
    counts = {}
    for u in units:
        counts[u.split(":")[0]] = counts.get(u.split(":")[0], 0) + 1
    say(f"plan {start}..{end}: {len(units)} units {counts}; done {len(units) - len(todo)}, left {len(todo)}; "
        f"estimated {tot / 3600:.1f} h of compute (base times, no margin); first {todo[:1]}, last {todo[-1:]}")
    if a.dry_run or not a.yes:
        for u in todo:
            print(f"  {u}  eta {eta_s(u, ck.get('durations', {})) / 60:.0f} min")
        return 0
    bc.setup_env(sbx)
    bc.add_backend_path()
    dbp = bc.check_db_in_sandbox(sbx)
    if not (dbp.parent / "copy_info.json").exists():
        say("refused: copy_info.json missing next to the sandbox app.db (run bt_sandbox_load.py first)")
        return 2
    from app.logging_setup import setup_logging
    setup_logging(console=False, filename="bt-replay.log")
    rep = Replay(sbx, out, start, end, a.retention_days)
    lock = bc.HeavyLock(RUN_NAME, Path(a.runner_dir), say=say)
    exports = Path(a.exports_dir or bc.DEFAULT_EXPORTS_DIR)   # default looked up only when the option is not given
    try:
        ck = run_units(units, out / "checkpoint.json", rep, excel_ready=lambda d: bc.excel_ready(exports, d),
                       resources=lambda: bc.resource_block(sbx, a.min_free_gib), lock=lock, on_sleep=rep.free,
                       max_units=a.max_units)
    except Stop as e:
        say(f"STOPPED: {e} (checkpoint kept; start again when fixed)")
        return EXIT_STOP
    except Exception as e:  # noqa: BLE001 - e.g. SEL2_LOW_MEMORY / OPEN_HOURS_INVALID: the finished units stay recorded
        say(f"FAILED: {type(e).__name__}: {getattr(e, 'code', '')} {str(getattr(e, 'detail', '') or e)[:300]} "
            "(checkpoint kept)")
        return 1
    finally:
        lock.release()
    left = [u for u in units if u not in set(ck["done"])]
    say(f"done {len(units) - len(left)} / {len(units)} units" + ("" if left else " - replay complete"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
