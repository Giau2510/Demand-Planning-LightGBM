"""Tet 2026 SEL2 backtest: build a NEW sandbox database and load it from BigQuery (read only), never the real app.db.

    python -X utf8 scripts/le/bt_sandbox_load.py --plan-only
    python -X utf8 scripts/le/bt_sandbox_load.py [--sbx D:\\Buymed\\tmp\\le_bt_sbx] [--settings-json F | --settings-url U]
           --dry-run            sandbox DB + settings, then the BigQuery DRY RUNS (bytes) of every batch; nothing loaded
    python -X utf8 scripts/le/bt_sandbox_load.py ... --yes     the load

Steps (LE2-BT-SBX 1.1-1.4):
1. Environment: bt_common.setup_env (DF_DATA_DIR, LOCALAPPDATA, logs / backups / reports, TEMP / TMP / SQLITE_TMPDIR all
   inside --sbx on drive D:, DF_DISABLE_SCHEDULER=1); the configured DB path must lie inside --sbx; db.migrate() creates
   the new DB; copy_info.json is written next to it (it is a sandbox, not the installation).
2. Settings (settings_service.save, sandbox only): the BigQuery connection / mapping and the SQL sources are copied from
   the read-only GET /api/settings of the running app (or a saved JSON of it); the client id is copied, nothing secret
   exists there and nothing is printed (OAuth uses the Windows sign-in of this user). Overrides: general.active_source
   BIGQUERY, bigquery.history_start_date "" (else 2026-01-01 cuts the read silently), maximum_bytes_billed 5 GiB,
   query_timeout_seconds 1800, production_enabled False; data_policy.window_start_date 2025-01-08;
   sel2_pipeline.open_hours_history_start 2025-10-12, spike_cleaning False (sandbox only); holiday_effect OFF;
   daily_forecast.openhours_table / seller_code copied. A SERVICE_ACCOUNT_FILE connection is refused.
3. Demand, 4 batches of ~105 days (2025-01-08 .. 2026-02-28): per batch drive D >= 38 GiB, the time gate, dry runs of
   the aggregated read and of the exact-duplicate gate (STOP when one is > 5 GiB), then connector.fetch_daily ->
   sync.check_output -> history_sync.prepare -> open_hours_override.verify_load -> history_sync.write (the D-1 load path
   of the app without the signal / state / backup parts) + the row / qty reconciliation of sync.run_d1_sync.
4. Open hours: count check of the source (MIN(open_date), rows) for the seller and range, then
   pipeline.openhours_backfill(2025-10-12, 2026-02-28) (= app.cli sel2-openhours-backfill --start --end --yes).
5. Read-only checks: open_hours_status counts of demand_daily, open_hours_daily range, verify_load of the approved keys.
HEAVY_LOCK is held during --yes (released while the time gate sleeps). load_state.json in --sbx records finished
batches (a new start skips them). Exit 0 ok, 1 failed, 2 refused, 3 stopped (drive D / RAM / battery / bytes)."""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bt_common as bc  # noqa: E402

RUN_NAME = "LE2_BT_LOAD"
BATCHES = (("2025-01-08", "2025-04-22"), ("2025-04-23", "2025-08-05"), ("2025-08-06", "2025-11-18"),
           ("2025-11-19", "2026-02-28"))
WINDOW_START = "2025-01-08"
OH_START, OH_END = "2025-10-12", "2026-02-28"
MAX_GIB = 5.0
BATCH_ETA_S = 1800
OH_ETA_S = 1800
SETTINGS_URL = "http://127.0.0.1:8765/api/settings"
# sections / keys copied from the app's settings (everything else stays at the sandbox defaults)
DAILY_KEYS = ("openhours_table", "seller_code")


def say(msg: str) -> None:
    print(f"{bc.now_vn():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def gib(n) -> str:
    return "-" if n is None else f"{n / bc.GIB:.3f} GiB"


# ------------------------------------------------------------------ settings (pure part)
def source_settings(path: str | None, url: str | None) -> dict:
    """The app settings JSON: a saved file, or GET (read-only) of the local app at 127.0.0.1."""
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not url.startswith("http://127.0.0.1:") and not url.startswith("http://localhost:"):
        raise SystemExit("refused: --settings-url must be the local app (http://127.0.0.1:<port>/api/settings)")
    with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def sandbox_settings(src: dict, max_gib: float = MAX_GIB) -> dict:
    """section -> full value to save in the sandbox (see the module text). Raises SystemExit on a refused source."""
    bq = dict(src["bigquery"])
    if bq.get("auth_method") == "SERVICE_ACCOUNT_FILE" and not bq.get("oauth_enabled"):
        raise SystemExit("refused: the app uses a service-account file; the sandbox uses the Windows OAuth sign-in only")
    if not (bq.get("dataset_id") and bq.get("source_table")):
        raise SystemExit("refused: the app settings have no BigQuery dataset / source table")
    bq.update({"history_start_date": "", "maximum_bytes_billed": int(max_gib * bc.GIB), "query_timeout_seconds": 1800,
               "production_enabled": False, "service_account_file": ""})
    out = {"bigquery": bq, "sql_sources": src["sql_sources"]}
    gen = dict(src.get("general") or {})
    gen["active_source"] = "BIGQUERY"
    out["general"] = gen
    out["_patch"] = {
        "data_policy": {"window_start_date": WINDOW_START},
        "daily_forecast": {k: src["daily_forecast"][k] for k in DAILY_KEYS},
        "sel2_pipeline": {"open_hours_history_start": OH_START, "spike_cleaning": False, "enabled": True},
        "holiday_effect": {"enabled": False},
    }
    return out


def plan_text(batches=BATCHES) -> list[str]:
    lines = [f"sandbox load plan: window {WINDOW_START}; demand {len(batches)} batches:"]
    for s, e in batches:
        n = (date.fromisoformat(e) - date.fromisoformat(s)).days + 1
        lines.append(f"  demand {s} .. {e} ({n} days; the customer counts read 90 days more)")
    n = (date.fromisoformat(OH_END) - date.fromisoformat(OH_START)).days + 1
    lines.append(f"  open hours {OH_START} .. {OH_END} ({n} days, reads of 15 days)")
    lines.append(f"  caps: every query <= {MAX_GIB} GiB (dry run first); drive D >= {bc.MIN_FREE_GIB} GiB before each batch")
    return lines


# ------------------------------------------------------------------ app part (after setup_env)
def build_db(sbx: Path, settings: dict) -> Path:
    from app import db
    from app import settings_service as ss
    dbp = bc.check_db_in_sandbox(sbx)
    res = db.migrate()
    (dbp.parent / "copy_info.json").write_text(json.dumps(
        {"kind": "SANDBOX", "purpose": "LE2 Tet 2026 SEL2 backtest", "created_by": "scripts/le/bt_sandbox_load.py",
         "source": "BigQuery (read only); not a copy of app.db"}, indent=1), encoding="utf-8", newline="\n")
    for sec in ("general", "sql_sources", "bigquery"):
        ss.save(sec, settings[sec], note="LE2 sandbox: copied from the app (read-only GET)")
    for sec, patch in settings["_patch"].items():
        ss.update(sec, patch, note="LE2 sandbox")
    say(f"sandbox DB ready ({dbp.name}, migrations {len(res.get('applied', []) or [])}); settings saved")
    return dbp


def dry_runs(s: str, e: str) -> dict:
    """Estimated bytes of the aggregated read and of the duplicate gate of one batch (BigQuery dry runs, free)."""
    from app import settings_service as ss
    from app.bq import connector, sql_sources
    bq = ss.get("bigquery")
    snap = sql_sources.snapshot("history")
    a, b = date.fromisoformat(s), date.fromisoformat(e)
    est = connector.estimate_daily_query(a, b)["estimated_bytes"]
    dup = connector._run(connector._client(bq), bq, "dup_check_estimate", connector._dup_sql(bq, snap),
                         [("start", "DATE", a), ("end", "DATE", b)], dry_run_only=True)["estimated_bytes"]
    return {"daily": est, "dup": dup}


OH_COUNT_SQL = ("SELECT CAST(MIN(open_date) AS STRING) AS first_day, CAST(MAX(open_date) AS STRING) AS last_day, "
                "COUNT(*) AS n_rows, COUNT(DISTINCT open_date) AS n_days FROM `{table}` "
                "WHERE open_date BETWEEN @start AND @end AND seller_code = @seller")
# same text as aux_sources.fetch_open_hours (kept in step by hand; used only for the dry run of one 15-day read)
OH_READ_SQL = ("SELECT fc_code, sku_code, CAST(open_date AS STRING) AS open_date, MAX(total_open_hours) AS total_open_hours, "
               "COUNT(DISTINCT item_code) AS n_items FROM `{table}` "
               "WHERE open_date BETWEEN @start AND @end AND seller_code = @seller "
               "AND fc_code IS NOT NULL AND sku_code IS NOT NULL GROUP BY fc_code, sku_code, open_date "
               "ORDER BY open_date, fc_code, sku_code")


def open_hours_query(sql: str, start: str, end: str, dry: bool) -> dict:
    from app import settings_service as ss
    from app.bq import connector
    cfg, bq = ss.get("daily_forecast"), ss.get("bigquery")
    prm = [("start", "DATE", date.fromisoformat(start)), ("end", "DATE", date.fromisoformat(end)),
           ("seller", "STRING", cfg.seller_code)]
    return connector._run(connector._client(bq), bq, "le_bt_open_hours", sql.format(table=cfg.openhours_table), prm,
                          dry_run_only=dry)


def load_batch(s: str, e: str) -> dict:
    """One batch through the app's D-1 load path (sync.run_d1_sync without signal / state / backup)."""
    from app import db
    from app import settings_service as ss
    from app import sync
    from app.bq import connector, sql_sources
    from app.data import history_sync, open_hours_override
    from app.data.demand import bigquery_scope_key
    from app.timeutil import now_iso
    bq = ss.get("bigquery")
    scope_key = bigquery_scope_key(bq)
    snap = sql_sources.snapshot("history")
    started = now_iso()
    res = connector.fetch_daily(date.fromisoformat(s), date.fromisoformat(e), snap, context=f"LE2 sandbox {s}..{e}")
    sync.check_output(res["rows"])
    w0 = res["window"]["start"]
    if w0 != s:
        raise RuntimeError(f"read window starts {w0}, expected {s} (history_start_date / window_start_date)")
    plan = history_sync.prepare(scope_key, res["rows"], w0, e, w0, e, snap)
    plan["summary"]["open_hours_override"] = open_hours_override.verify_load(scope_key, res["rows"], w0, e)
    with db.tx() as c:
        wr = history_sync.write(c, plan, res["rows"], run_id=db.new_id("D1L"), run_kind="D1_SYNC", loaded=now_iso(),
                                data_source="BIGQUERY", source_version=None, job_id=None, backup=None, preview_id=None,
                                started=started, rewrite_all=True)
        w = c.execute("SELECT COUNT(*), COALESCE(SUM(qty), 0) FROM demand_daily WHERE scope_key=? AND order_date "
                      "BETWEEN ? AND ?", (scope_key, w0, e)).fetchone()
        want = res["qty_valid"] + plan["summary"]["held_units_after"]
        tol = 1e-6 * max(1.0, abs(want))
        if w[0] != wr["rows_written"] or abs(float(w[1]) - wr["qty_written"]) > tol or abs(wr["qty_written"] - want) > tol:
            raise RuntimeError(f"reconciliation failed: written {w[0]} rows / {w[1]} qty; read {len(res['rows'])} rows / "
                               f"{res['qty_valid']} qty")
    ov = plan["summary"]["open_hours_override"] or {}
    return {"window": [w0, e], "rows_read": res["rows_read"], "rows_valid": res["rows_valid"], "rows_written": w[0],
            "qty_written": float(w[1]), "estimated_bytes": res["estimated_bytes"],
            "excluded_by_reason": res["excluded_by_reason"],
            "approved_keys": [{"key": k["key"], "match": k["match"], "reason": k.get("reason")} for k in ov.get("keys", [])]}


def checks() -> dict:
    """Read-only SQL on the sandbox: open-hours status of the demand rows, open_hours_daily range."""
    from app import db
    from app.bq.aux_sources import open_hours_source
    tbl, seller = open_hours_source()
    with db.read() as c:
        st = {str(r[0]): r[1] for r in c.execute(
            "SELECT open_hours_status, COUNT(*) FROM demand_daily NOT INDEXED GROUP BY 1")}
        rng = c.execute("SELECT MIN(order_date), MAX(order_date), COUNT(*), COALESCE(SUM(qty),0) FROM demand_daily").fetchone()
        oh = c.execute("SELECT MIN(open_date), MAX(open_date), COUNT(*) FROM open_hours_daily WHERE source_table=? AND "
                       "seller_code=?", (tbl, seller)).fetchone()
        bad = c.execute("SELECT order_date, sku_id, fc_id, open_hours_status FROM demand_daily NOT INDEXED WHERE "
                        "open_hours IS NULL ORDER BY order_date LIMIT 20").fetchall()
    return {"open_hours_status": st, "demand": {"first": rng[0], "last": rng[1], "rows": rng[2], "qty": rng[3]},
            "open_hours_daily": {"first": oh[0], "last": oh[1], "rows": oh[2]},
            "rows_without_open_hours_first20": [list(r) for r in bad]}


def wait_gate(eta: float, exports: Path, lock) -> None:
    while True:
        now = bc.now_vn()
        ok, wake, why = bc.gate(now, eta, bc.excel_ready(exports, now.date()))
        if ok:
            return
        if lock is not None:
            lock.release()
        say(f"not started ({why}); sleeping until {wake:%Y-%m-%d %H:%M}")
        time.sleep(max(1.0, (wake - now).total_seconds()))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sbx", default=str(bc.DEFAULT_SBX))
    ap.add_argument("--settings-json", help="saved GET /api/settings JSON of the app (instead of --settings-url)")
    ap.add_argument("--settings-url", default=SETTINGS_URL)
    ap.add_argument("--max-gib", type=float, default=MAX_GIB)
    ap.add_argument("--min-free-gib", type=float, default=bc.MIN_FREE_GIB)
    ap.add_argument("--exports-dir", default=None)   # default: bc.DEFAULT_EXPORTS_DIR, looked up only when needed
    ap.add_argument("--runner-dir", default=str(bc.DEFAULT_RUNNER_DIR))
    ap.add_argument("--skip-demand", action="store_true")
    ap.add_argument("--skip-openhours", action="store_true")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--plan-only", action="store_true", help="print the plan; nothing created, nothing read")
    g.add_argument("--dry-run", action="store_true", help="sandbox DB + settings + BigQuery dry runs; nothing loaded")
    g.add_argument("--yes", action="store_true", help="load")
    a = ap.parse_args(argv)
    for line in plan_text():
        say(line)
    if a.plan_only or not (a.dry_run or a.yes):
        return 0
    sbx = Path(a.sbx)
    bc.setup_env(sbx)
    bc.add_backend_path()
    from app.logging_setup import setup_logging
    setup_logging(console=False, filename="bt-sandbox-load.log")
    from app.messages import AppError
    cap = a.max_gib * bc.GIB
    state_path = sbx / "load_state.json"
    state = bc.read_json(state_path, None) or {"batches": {}, "open_hours": None, "dry_runs": {}}
    build_db(sbx, sandbox_settings(source_settings(a.settings_json, None if a.settings_json else a.settings_url), a.max_gib))
    exports = Path(a.exports_dir or bc.DEFAULT_EXPORTS_DIR)
    lock = None
    try:
        if a.dry_run:
            for s, e in BATCHES:
                est = dry_runs(s, e)
                state["dry_runs"][f"{s}..{e}"] = est
                say(f"dry run {s}..{e}: read {gib(est['daily'])}, duplicate gate {gib(est['dup'])}")
            est = open_hours_query(OH_COUNT_SQL, OH_START, OH_END, True)["estimated_bytes"]
            est15 = open_hours_query(OH_READ_SQL, OH_START, str(date.fromisoformat(OH_START) + timedelta(days=14)),
                                     True)["estimated_bytes"]
            state["dry_runs"]["open_hours"] = {"count": est, "read_15_days": est15}
            say(f"dry run open hours: count {gib(est)}, one 15-day read {gib(est15)} (x10 reads)")
            say(f"drive D free {bc.free_gib(sbx):.2f} GiB (floor {a.min_free_gib} GiB)")
            bc.write_json(state_path, state)
            return 0
        lock = bc.HeavyLock(RUN_NAME, Path(a.runner_dir), say=say)
        if not a.skip_demand:
            for s, e in BATCHES:
                key = f"{s}..{e}"
                if key in state["batches"]:
                    say(f"batch {key}: already loaded, skipped")
                    continue
                wait_gate(BATCH_ETA_S, exports, lock)
                blk = bc.resource_block(sbx, a.min_free_gib)
                if blk:
                    say(f"STOPPED before batch {key}: {blk}")
                    return 3
                est = dry_runs(s, e)
                if max(est.values()) > cap:
                    say(f"STOPPED: batch {key} estimated {gib(max(est.values()))} > {a.max_gib} GiB")
                    return 3
                lock.acquire(f"demand {key}")
                t0 = time.monotonic()
                r = load_batch(s, e)
                r["seconds"] = round(time.monotonic() - t0, 1)
                state["batches"][key] = r
                bc.write_json(state_path, state)
                bad = [k for k in r["approved_keys"] if not k["match"]]
                say(f"batch {key}: {r['rows_written']} rows, qty {r['qty_written']:.0f}, {gib(r['estimated_bytes'])}, "
                    f"{r['seconds']} s; approved open-hours keys not matching: {len(bad)}")
        if not a.skip_openhours and not state.get("open_hours"):
            wait_gate(OH_ETA_S, exports, lock)
            blk = bc.resource_block(sbx, a.min_free_gib)
            if blk:
                say(f"STOPPED before the open hours: {blk}")
                return 3
            cnt = open_hours_query(OH_COUNT_SQL, OH_START, OH_END, False)["rows"]
            cnt = cnt[0] if cnt else {}
            say(f"open hours source {OH_START}..{OH_END}: first {cnt.get('first_day')}, last {cnt.get('last_day')}, "
                f"{cnt.get('n_rows')} rows, {cnt.get('n_days')} days")
            if not cnt.get("n_rows") or str(cnt.get("first_day")) > OH_START or str(cnt.get("last_day")) < OH_END:
                say("STOPPED: the open-hours source does not cover the range (nothing is filled in)")
                state["open_hours_source"] = cnt
                bc.write_json(state_path, state)
                return 3
            lock.acquire("open hours")
            from app.ml.sel2 import pipeline
            t0 = time.monotonic()
            r = pipeline.openhours_backfill(date.fromisoformat(OH_START), date.fromisoformat(OH_END))
            r["seconds"] = round(time.monotonic() - t0, 1)
            state["open_hours"], state["open_hours_source"] = r, cnt
            bc.write_json(state_path, state)
            say(f"open hours: {r.get('reads')} reads, {r.get('rows')} rows, last day {r.get('last_day')}, {r['seconds']} s")
        state["checks"] = checks()
        bc.write_json(state_path, state)
        st = state["checks"]["open_hours_status"]
        say(f"checks: open_hours_status {st}; drive D free {bc.free_gib(sbx):.2f} GiB; details in {state_path.name}")
        others = {k: v for k, v in st.items() if k != "OK"}
        if sum(others.values()) > 2:
            say("WARNING: more than 2 demand rows are not OK in open hours: do NOT start the replay; report first")
            return 1
        return 0
    except AppError as e:
        say(f"FAILED: {e.code} {str(getattr(e, 'detail', '') or '')[:300]}")
        return 3 if e.code == "BQ_QUERY_TOO_EXPENSIVE" else 1
    finally:
        if lock is not None:
            lock.release()


if __name__ == "__main__":
    sys.exit(main())
