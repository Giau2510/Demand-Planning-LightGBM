"""Read-only data invariants of the application database (`python -m app.cli data-check`).

Opens the database with mode=ro, so it is safe on the live database while the app runs and on copies. It checks rules
that the schema does not enforce by itself (they live in importer / demand / pipeline code) and reports violations;
it never repairs, deletes or merges anything. Status per check: OK | WARN (explainable, needs a look) | FAIL (an
invariant the code relies on is broken). Output contains ids and counts only, never settings values or secrets.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

CLOSED = ("REPLACED", "DELETED", "CANCELLED")
STUCK_AFTER = timedelta(hours=6)
# 1.2.6: triggers that make the end-of-day backup / actual closes immutable (0005) and allow only the 90-day retention
# to delete a backup (0006, which replaced trg_fes_no_delete / trg_fes_values_no_delete)
EOD_TRIGGERS = ("trg_fes_complete_fixed", "trg_fes_keys_fixed", "trg_fes_values_no_update", "trg_fes_values_complete_only",
                "trg_actual_closes_no_update", "trg_actual_closes_no_delete", "trg_actual_close_values_no_update",
                "trg_actual_close_values_no_delete", "trg_actual_closes_consecutive")
RETENTION_TRIGGERS = ("trg_fes_delete_retention_only", "trg_fes_values_delete_retention_only", "trg_fesr_insert_checked",
                      "trg_fesr_keys_fixed", "trg_fesr_finish_only", "trg_fesr_no_delete", "trg_fesr_no_replace",
                      "trg_fes_no_replace", "trg_fes_values_no_replace", "trg_actual_closes_no_replace",
                      "trg_actual_close_values_no_replace")
# 1.2.9 (seventh batch, migration 0009): triggers that keep a finalized actual frozen
FINAL_TRIGGERS = ("trg_afn_no_delete", "trg_afn_keys_fixed", "trg_afn_born_unsealed", "trg_afn_no_replace",
                  "trg_afn_final_fixed", "trg_afn_seal_checked", "trg_afv_no_update", "trg_afv_no_delete",
                  "trg_afv_open_only", "trg_afv_no_replace")
# 1.2.13 (migration 0010): held lines, change log, sync runs and their per-key decisions are append-only
HISTORY_SYNC_TRIGGERS = ("trg_dhl_no_delete", "trg_dhl_fixed", "trg_dcl_no_update", "trg_dcl_no_delete", "trg_dsr_no_delete",
                         "trg_dsr_fixed", "trg_dsk_no_update", "trg_dsk_no_delete")
# 1.3.1 (migration 0011): the forecast refresh runs and values are immutable, the source-read records append-only
REFRESH_TRIGGERS = ("trg_frr_no_update", "trg_frr_no_delete", "trg_frv_no_update", "trg_asr_no_update", "trg_asr_no_delete")
REFRESH_RECENT_DAYS = 7         # the row checks of forecast_refresh_values cover the runs of the last 7 forecast days (size)
EXPORT_KEEP_DAYS = 30           # 1.4.8: export_files_exist checks the newest Excel of the days the cleanup keeps (30 days)
REFRESH_GROUPS = ("A", "B", "C")
# 1.4.0 (migration 0012): the history of the forecast source is append-only
SEL2_TRIGGERS = ("trg_fsch_no_update", "trg_fsch_no_delete")
SEL2_CANDIDATES = ("MOC", "V33_L112", "V36_two_stage@0.6", "TSB", "DOW4", "AVG7")
SEL2_RECENT_DAYS = 7            # candidate days checked against their runs (seeks, newest first)
SEL2_SAMPLE_ROWS = 200_000      # rows of the newest candidate day read for the target-day rule (about 75 M rows in all)
SEL2_TRAIN_STUCK_AFTER = timedelta(hours=12)


def _refresh_run_ids(c) -> list[str]:
    """Distinct run_id of forecast_refresh_values by seeks on its primary key (one seek per run, never a full scan)."""
    out, last = [], ""
    while True:
        r = c.execute("SELECT run_id FROM forecast_refresh_values WHERE run_id > ? ORDER BY run_id LIMIT 1",
                      (last,)).fetchone()
        if r is None:
            return out
        out.append(r[0])
        last = r[0]


def _refresh_checks(c) -> list[dict]:
    """1.3.1 (migration 0011, ml/daily_refresh.py): protection triggers; every refresh value belongs to an existing run;
    the row rules of the runs of the last REFRESH_RECENT_DAYS forecast days (target day, integer quantity >= 0) in one
    pass; SKU group codes; open hours in range. Skipped before migration 0011."""
    if not _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_refresh_values'"):
        return []
    have = {r[0] for r in _q(c, "SELECT name FROM sqlite_master WHERE type='trigger'")}
    out = [_check("refresh_protection_triggers", "every trigger that keeps the forecast refresh runs and values immutable "
                  "and the source read records append-only exists (migration 0011)",
                  [(t,) for t in sorted(set(REFRESH_TRIGGERS) - have)])]
    runs = {r[0] for r in _q(c, "SELECT id FROM forecast_refresh_runs")}         # about one run a day: small
    from .timeutil import today_vn
    since = str(today_vn() - timedelta(days=REFRESH_RECENT_DAYS))
    recent = ("FROM forecast_refresh_runs r CROSS JOIN forecast_refresh_values v ON v.run_id = r.id "
              "WHERE r.forecast_date >= ?")
    bad = {
        "target": "v.target_date IS NOT date(r.forecast_date, '+' || (v.horizon - 1) || ' days')",
        "final": "v.final_qty IS NULL OR typeof(v.final_qty) != 'integer' OR v.final_qty < 0",
    }
    n = dict(zip(bad, c.execute("SELECT " + ", ".join(f"TOTAL({e})" for e in bad.values()) + " " + recent,
                                (since,)).fetchone()))

    def ex(k):
        return _q(c, f"SELECT v.run_id, r.forecast_date, v.target_date, v.horizon, v.fc_code, v.sku_code, v.final_qty "
                     f"{recent} AND ({bad[k]}) LIMIT 5", (since,)) if n[k] else []
    out.append(_check("refresh_values_run_reference",
                      "every forecast_refresh_values row belongs to an existing forecast_refresh_runs record",
                      [(rid, "no such run") for rid in _refresh_run_ids(c) if rid not in runs]))
    out.append(_check("refresh_values_target_date",
                      f"target_date = forecast_date of the run + horizon - 1 (runs since {since})", int(n["target"]),
                      examples=ex("target")))
    out.append(_check("refresh_values_final_qty", f"final_qty is an integer >= 0 (runs since {since})", int(n["final"]),
                      examples=ex("final")))
    out.append(_check("sku_group_codes", f"sku_group group_code is one of {', '.join(REFRESH_GROUPS)}",
                      _q(c, "SELECT scope_key, fc_code, sku_code, computed_for, group_code FROM sku_group WHERE group_code "
                            f"IS NULL OR group_code NOT IN ({', '.join(repr(x) for x in REFRESH_GROUPS)}) LIMIT 50")))
    out.append(_check("open_hours_daily_range", "open_hours_daily total_open_hours is NULL (unknown) or a number in 0..24 "
                      "(a value outside comes from the source: check it)",
                      _q(c, "SELECT source_table, seller_code, fc_code, sku_code, open_date, total_open_hours FROM "
                            "open_hours_daily WHERE total_open_hours IS NOT NULL AND (typeof(total_open_hours) NOT IN "
                            "('real', 'integer') OR total_open_hours < 0 OR total_open_hours > 24) LIMIT 50"), fail=False))
    return out


def _candidate_days(c, n: int) -> list[str]:
    """The newest n distinct forecast_date of candidate_forecasts by seeks on its primary key (never a full scan)."""
    out, last = [], None
    while len(out) < n:
        r = c.execute("SELECT MAX(forecast_date) FROM candidate_forecasts" + (" WHERE forecast_date < ?" if last else ""),
                      (last,) if last else ()).fetchone()
        if r[0] is None:
            return out
        out.append(r[0])
        last = r[0]
    return out


def _sel2_checks(c, data_dir: Path | None) -> list[dict]:
    """1.4.0 (migration 0012, ml/sel2): protection triggers; candidate runs use data before their forecast day; target
    day rule on a bounded sample of the newest candidate day; the candidate values of the last SEL2_RECENT_DAYS days
    have a SUCCEEDED run per model, all in one scope; no training left RUNNING; the current forecast source equals the
    latest history row of its key; the daily Excel files of export_runs exist. Skipped before migration 0012."""
    if not _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_forecasts'"):
        return []
    have = {r[0] for r in _q(c, "SELECT name FROM sqlite_master WHERE type='trigger'")}
    out = [_check("sel2_protection_triggers", "every trigger that keeps forecast_source_config_history append-only "
                  "exists (migration 0012)", [(t,) for t in sorted(set(SEL2_TRIGGERS) - have)])]
    out.append(_check("candidate_runs_data_before_day", "candidate_runs data_as_of is a day before its forecast_date",
                      _q(c, "SELECT id, scope_key, model, forecast_date, data_as_of FROM candidate_runs WHERE "
                            "date(data_as_of) IS NULL OR data_as_of >= forecast_date LIMIT 50")))
    days = _candidate_days(c, SEL2_RECENT_DAYS)
    bad_target = []
    if days:
        bad_target = _q(c, "SELECT forecast_date, sku_code, fc_code, model, horizon, target_date FROM (SELECT * FROM "
                           "candidate_forecasts WHERE forecast_date = ? LIMIT ?) WHERE target_date IS NOT "
                           "date(forecast_date, '+' || (horizon - 1) || ' days') LIMIT 50", (days[0], SEL2_SAMPLE_ROWS))
    out.append(_check("candidate_forecasts_target_date",
                      f"candidate_forecasts target_date = forecast_date + horizon - 1 (newest day "
                      f"{days[0] if days else '-'}, first {SEL2_SAMPLE_ROWS} rows)", bad_target))
    bad_runs = []
    for d in days:
        models = [m for m in SEL2_CANDIDATES
                  if c.execute("SELECT 1 FROM candidate_forecasts WHERE forecast_date = ? AND model = ? LIMIT 1",
                               (d, m)).fetchone()]
        runs = _q(c, "SELECT model, scope_key FROM candidate_runs WHERE forecast_date = ? AND status = 'SUCCEEDED'", (d,))
        missing = sorted(set(models) - {m for m, _ in runs})
        scopes = {s for m, s in runs if m in models}
        if missing:
            bad_runs.append((d, "no SUCCEEDED candidate_runs", ", ".join(missing)))
        if len(scopes) > 1:
            bad_runs.append((d, "more than one scope", ", ".join(sorted(scopes))))
    out.append(_check("candidate_forecasts_runs",
                      f"every model with candidate values on the newest {SEL2_RECENT_DAYS} candidate days has a "
                      "SUCCEEDED candidate_runs record of that day, all in one scope", bad_runs))
    now = datetime.now(timezone.utc)
    stuck = []
    for rid, model, origin, ts in _q(c, "SELECT id, model, origin_date, created_at FROM candidate_train_runs "
                                        "WHERE status = 'RUNNING'"):
        try:
            t = datetime.fromisoformat(ts)
            t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
            if now - t > SEL2_TRAIN_STUCK_AFTER:
                stuck.append((rid, model, origin, ts))
        except (TypeError, ValueError):
            stuck.append((rid, model, origin, ts))
    out.append(_check("candidate_train_runs_stuck", f"no candidate training RUNNING for more than "
                      f"{SEL2_TRAIN_STUCK_AFTER} (its process stopped; a later training of that origin runs it again)",
                      stuck, fail=False))
    out.append(_check(
        "forecast_source_config_history",
        "every forecast_source_config row equals the latest forecast_source_config_history row of its SKU x FC "
        "(source, note, actor, time)",
        _q(c, "SELECT f.sku_code, f.fc_code, f.forecast_source, h.new_source, h.id FROM forecast_source_config f "
              "LEFT JOIN (SELECT sku_code, fc_code, MAX(id) AS id FROM forecast_source_config_history GROUP BY 1, 2) m "
              "ON m.sku_code = f.sku_code AND m.fc_code = f.fc_code LEFT JOIN forecast_source_config_history h "
              "ON h.id = m.id WHERE h.id IS NULL OR h.new_source IS NOT f.forecast_source OR h.ghi_chu IS NOT f.ghi_chu "
              "OR h.changed_by IS NOT f.updated_by OR h.changed_at IS NOT f.updated_at LIMIT 50")))
    missing_files = []
    if data_dir is not None:
        from .timeutil import today_vn
        base = Path(data_dir).resolve()
        # 1.4.8 (owner cleanup rule 08/11/2026): the periodic cleanup keeps the daily Excel folders of the last
        # EXPORT_KEEP_DAYS days and deletes retired versions (_bo); only the newest version of a kept day must exist
        since = str(today_vn() - timedelta(days=EXPORT_KEEP_DAYS))
        for rid, day, version, rel in _q(c, "SELECT id, forecast_date, version, path FROM export_runs e "
                                            "WHERE forecast_date >= ? AND version = (SELECT MAX(version) FROM "
                                            "export_runs x WHERE x.forecast_date = e.forecast_date) "
                                            "ORDER BY forecast_date, version", (since,)):
            parts = [x for x in str(rel or "").replace("\\", "/").split("/") if x]
            p = base.joinpath(*parts).resolve() if parts else None
            if p is None or ".." in parts or not p.is_relative_to(base):
                missing_files.append((rid, day, version, "path outside the data folder"))
            elif not p.is_file():
                missing_files.append((rid, day, version, "missing"))
    out.append(_check("export_files_exist", "the newest daily Excel of each forecast day of the last "
                      f"{EXPORT_KEEP_DAYS} days recorded in export_runs exists in the data folder"
                      + ("" if data_dir is not None else " (skipped: no data folder given)"), missing_files, fail=False))
    return out


def _scopes(c, table: str) -> list[str]:
    """The distinct scope_key of a table whose primary key starts with scope_key, by seeks (never a full scan)."""
    out = []
    while True:
        r = c.execute(f"SELECT MIN(scope_key) FROM {table}" + (" WHERE scope_key > ?" if out else ""),
                      (out[-1],) if out else ()).fetchone()
        if r[0] is None:
            return out
        out.append(r[0])


def _spike_checks(c) -> list[dict]:
    """1.4.8 (migration 0013, ml/sel2/spike.py): the SO lines, spike flags and excess belong to BIGQUERY scopes only;
    every excess row of a scope x level x E4 N is of one run (one as-of day); an excess day has a demand row of at least
    that quantity (informative: the cleaning clips at 0). Day order (flags and excess before their run day), value
    ranges and keys are CHECK / PRIMARY KEY constraints of the tables. Skipped before migration 0013."""
    if not _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='spike_flag_lines'"):
        return []
    tables = ("so_lines_cache", "spike_flag_lines", "demand_excess_daily")
    out = [_check("spike_tables_scope", "so_lines_cache, spike_flag_lines and demand_excess_daily hold BIGQUERY scopes "
                  "only (the SO lines are read from BigQuery; sources never mixed)",
                  [(t, s) for t in tables for s in _scopes(c, t) if not s.startswith("BIGQUERY:")])]
    out.append(_check("demand_excess_one_run", "every demand_excess_daily row of a scope x level x e4_n has the same "
                      "as-of day (the rows of the latest run only)",
                      _q(c, "SELECT scope_key, level, e4_n, COUNT(DISTINCT asof) FROM demand_excess_daily "
                            "GROUP BY 1, 2, 3 HAVING COUNT(DISTINCT asof) > 1")))
    out.append(_check(
        "demand_excess_within_demand",
        "every demand_excess_daily row has a demand_daily row of its day with qty >= the excess (else the cleaned "
        "demand is clipped at 0: SO lines and demand rows of that day differ)",
        _q(c, "SELECT x.scope_key, x.d, x.sku_code, x.fc_code, x.level, x.e4_n, x.excess, d.qty FROM demand_excess_daily x "
              "LEFT JOIN demand_daily d ON d.scope_key = x.scope_key AND d.order_date = x.d AND d.sku_id = x.sku_code "
              "AND d.fc_id = x.fc_code WHERE d.qty IS NULL OR d.qty < x.excess - 1e-6 LIMIT 50"), fail=False))
    # 1.4.8 C-2: the SO-line read uses the D-1 filters, so per day x SKU x FC of the cache window (first .. last cached
    # day of the scope) the summed lines equal the stored demand. One pass over each table per scope (lines and demand
    # rows unioned, grouped once): mismatching cells counted, their distinct days counted, the first 50 as examples
    # (scope, day, SKU, FC, lines qty or None, demand qty or None); keys and quantities only, never a customer id
    n_cells = n_days = 0
    examples = []
    for s in _scopes(c, "so_lines_cache"):
        lo, hi = _q(c, "SELECT MIN(order_date), MAX(order_date) FROM so_lines_cache WHERE scope_key=?", (s,))[0]
        rows = _q(c, "WITH x AS (SELECT d, sku, fc, SUM(lq) AS lq, SUM(mq) AS mq FROM (SELECT order_date AS d, sku_code "
                     "AS sku, fc_code AS fc, qty AS lq, NULL AS mq FROM so_lines_cache WHERE scope_key=? UNION ALL "
                     "SELECT order_date, sku_id, fc_id, NULL, qty FROM demand_daily WHERE scope_key=? AND order_date "
                     "BETWEEN ? AND ?) GROUP BY 1, 2, 3 HAVING ABS(COALESCE(SUM(lq), 0) - COALESCE(SUM(mq), 0)) > 1e-6) "
                     "SELECT ?, d, sku, fc, lq, mq, COUNT(*) OVER (), DENSE_RANK() OVER (ORDER BY d DESC) FROM x "
                     "ORDER BY d, sku, fc LIMIT 50", (s, s, lo, hi, s))
        if rows:
            n_cells += rows[0][6]
            n_days += rows[0][7]
            examples += [tuple(r[:6]) for r in rows]
    chk = _check("so_lines_cache_matches_demand", "per day x SKU x FC of the cache window the summed SO lines of "
                 "so_lines_cache equal demand_daily of the BIGQUERY scope (same D-1 filters; a difference = late data, a "
                 "D-1 not reloaded, or a source change; examples: scope, day, SKU, FC, lines qty, demand qty)",
                 n_cells, fail=False)
    chk.update(days=n_days, examples=[list(x) for x in examples[:50]])
    out.append(chk)
    return out


def _holiday_checks(c) -> list[dict]:
    """Migration 0014 (holiday/calendar.py): every calendar row has its CREATE in holiday_calendar_history (written in
    the same transaction), a last day on or after its first day and a non-empty type. Skipped before migration 0014.
    Migration 0015: an anchor day is empty or a YYYY-MM-DD day within date_from .. date_to (skipped before 0015).
    1.4.18: holiday_learn_runs status known, no RUNNING / CHECKING row older than 1 day, factor rows with their run, DONE
    run with factor rows (WARN only)."""
    if not _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='holiday_calendar'"):
        return []
    out = [
        _check("holiday_calendar_has_create", "every holiday_calendar row has at least one CREATE row in "
               "holiday_calendar_history",
               _q(c, "SELECT h.id, h.year, h.holiday_type, h.date_from, h.date_to FROM holiday_calendar h WHERE NOT EXISTS "
                     "(SELECT 1 FROM holiday_calendar_history x WHERE x.calendar_id = h.id AND x.action = 'CREATE') "
                     "ORDER BY h.id LIMIT 50")),
        _check("holiday_calendar_range", "holiday_calendar date_to >= date_from",
               _q(c, "SELECT id, year, holiday_type, date_from, date_to FROM holiday_calendar WHERE date_to < date_from "
                     "OR date_to IS NULL OR date_from IS NULL ORDER BY id LIMIT 50")),
        _check("holiday_calendar_type", "holiday_calendar holiday_type is not empty",
               _q(c, "SELECT id, year, holiday_type, date_from, date_to FROM holiday_calendar WHERE holiday_type IS NULL "
                     "OR TRIM(holiday_type) = '' ORDER BY id LIMIT 50")),
    ]
    if "anchor_date" in {r[1] for r in c.execute("PRAGMA table_info(holiday_calendar)")}:
        # date(x) IS NOT x: not a real YYYY-MM-DD day (SQLite moves 2027-02-30 to 03-02, gives NULL for other text)
        out.append(_check("holiday_calendar_anchor", "holiday_calendar anchor_date is empty or a real YYYY-MM-DD day "
                          "within date_from .. date_to",
                          _q(c, "SELECT id, year, holiday_type, date_from, date_to, anchor_date FROM holiday_calendar "
                                "WHERE anchor_date IS NOT NULL AND TRIM(anchor_date) != '' AND (date(anchor_date) IS NOT "
                                "anchor_date OR anchor_date < date_from OR anchor_date > date_to) ORDER BY id LIMIT 50")))
    if _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='holiday_learn_runs'"):
        # 1.4.18 (B-4): the learning runs, WARN only (never FAIL: data-check results of 1.4.17 stay as they were)
        out += [
            _check("holiday_learn_run_status", "holiday_learn_runs.status is one of " + ", ".join(HOLIDAY_RUN_STATUSES),
                   _q(c, "SELECT run_id, status, started_at FROM holiday_learn_runs WHERE status NOT IN ("
                         + ",".join("?" * len(HOLIDAY_RUN_STATUSES)) + ") ORDER BY started_at LIMIT 50",
                      HOLIDAY_RUN_STATUSES), fail=False),
            _check("holiday_learn_run_stuck", "no holiday_learn_runs row RUNNING / CHECKING for more than 1 day",
                   _q(c, "SELECT run_id, status, started_at FROM holiday_learn_runs WHERE status IN ('RUNNING', "
                         "'CHECKING') AND julianday(started_at) < julianday('now') - 1 ORDER BY started_at LIMIT 50"),
                   fail=False),
            _check("holiday_factor_rows_have_run", "every holiday_factors / holiday_sku_multipliers row has its "
                   "holiday_learn_runs row",
                   _q(c, "SELECT 'holiday_factors', run_id, COUNT(*) FROM holiday_factors f WHERE NOT EXISTS (SELECT 1 "
                         "FROM holiday_learn_runs r WHERE r.run_id = f.run_id) GROUP BY run_id UNION ALL "
                         "SELECT 'holiday_sku_multipliers', run_id, COUNT(*) FROM holiday_sku_multipliers m WHERE NOT "
                         "EXISTS (SELECT 1 FROM holiday_learn_runs r WHERE r.run_id = m.run_id) GROUP BY run_id LIMIT 50"),
                   fail=False),
            _check("holiday_done_run_has_factors", "every DONE holiday_learn_runs row has holiday_factors rows",
                   _q(c, "SELECT run_id, started_at FROM holiday_learn_runs r WHERE status = 'DONE' AND NOT EXISTS "
                         "(SELECT 1 FROM holiday_factors f WHERE f.run_id = r.run_id) ORDER BY started_at LIMIT 50"),
                   fail=False),
        ]
    return out


HOLIDAY_RUN_STATUSES = ("RUNNING", "DONE", "FAILED", "SKIPPED", "CHECKING", "HELD", "UNDONE")


def _history_sync_checks(c) -> list[dict]:
    """1.2.13 (migration 0010, data/history_sync.py): every ACTIVE held line sits inside a stored row that holds at least
    its units; the protection triggers exist; finalized days whose stored total differs from the frozen actual (changed
    after finalization, informative); history days the source changed since the last check (a controlled backfill is
    due, informative)."""
    if not _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='demand_held_lines'"):
        return []
    out = [_check(
        "held_lines_in_demand",
        "every ACTIVE held line belongs to a stored row whose quantity is at least the units held for that row",
        _q(c, "SELECT h.scope_key, h.order_date, h.sku_id, h.fc_id, TOTAL(h.qty) AS held, d.qty FROM demand_held_lines h "
              "LEFT JOIN demand_daily d ON d.scope_key = h.scope_key AND d.order_date = h.order_date AND d.sku_id = h.sku_id "
              "AND d.fc_id = h.fc_id WHERE h.status = 'ACTIVE' GROUP BY 1, 2, 3, 4 "
              "HAVING d.qty IS NULL OR d.qty < TOTAL(h.qty) - 1e-6"))]
    have = {r[0] for r in _q(c, "SELECT name FROM sqlite_master WHERE type='trigger'")}
    out.append(_check("history_sync_protection_triggers",
                      "every trigger that keeps the held lines, the change log and the sync runs append-only exists "
                      "(migration 0010)", [(t,) for t in sorted(set(HISTORY_SYNC_TRIGGERS) - have)]))
    if _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='actual_finals'"):
        out.append(_check(
            "finalized_days_changed",
            "finalized days whose stored demand total now differs from the frozen actual (the source changed them after "
            "finalization; the frozen actual stays the KPI snapshot, the demand follows the history policy)",
            _q(c, "SELECT f.business_date, f.total_qty, d.q FROM actual_finals f JOIN (SELECT scope_key, order_date, "
                  "TOTAL(qty) AS q FROM demand_daily GROUP BY 1, 2) d ON d.scope_key = f.scope_key AND d.order_date = "
                  "f.business_date WHERE f.status = 'FINALIZED' AND ABS(d.q - f.total_qty) > 1e-6 ORDER BY 1"), fail=False))
    out.append(_check(
        "history_source_drift",
        "no stored history day differs from the source at its last daily check (DIFF = the source changed it: run a "
        "backfill preview of those days)",
        _q(c, "SELECT order_date, source_keys, stored_keys, source_qty, stored_qty, checked_at FROM source_day_checks "
              "WHERE status = 'DIFF' ORDER BY order_date"), fail=False))
    return out


def _q(c, sql, params=()):
    return [tuple(r) for r in c.execute(sql, params).fetchall()]


def _final_sha(c, days: int = 14) -> list[tuple]:
    """(id, day, stored sha256, recomputed sha256) of the finalized days of the last `days` days (actual_final._sha)."""
    from .actual_final import _sha
    out = []
    for fid, day, sha in _q(c, "SELECT id, business_date, values_sha256 FROM actual_finals WHERE status = 'FINALIZED' "
                               "AND business_date >= date('now', '+7 hours', ?)", (f"-{days} days",)):
        rows = _q(c, "SELECT sku_id, fc_id, qty, n_orders FROM actual_final_values WHERE final_id=?", (fid,))
        out.append((fid, day, sha, _sha(rows)))
    return out


def _baseline_only(c, training_run_id: str) -> bool:
    """Every forecast run of this training run was produced by the 28-day baseline only (1.2.2)."""
    runs = _q(c, "SELECT method_counts_json FROM forecast_runs WHERE training_run_id=?", (training_run_id,))
    return bool(runs) and all(set(json.loads(m or "{}")) == {"BASELINE_MOVING_AVERAGE"} for (m,) in runs)


def _check(name, rule, bad, fail=True, examples=None):
    n = len(bad) if isinstance(bad, list) else int(bad)
    return {"check": name, "status": "OK" if n == 0 else ("FAIL" if fail else "WARN"), "count": n, "rule": rule,
            "examples": [list(x) if isinstance(x, tuple) else x for x in (examples or (bad if isinstance(bad, list) else []))[:5]]}


def _open_hours_checks(c) -> list[dict]:
    """1.2.9: SKU open hours of the day (BigQuery D-1 total_open_hours, app/data/open_hours.py). Skipped on a database
    before migration 0007 (no such columns)."""
    cols = {r[1] for r in c.execute("PRAGMA table_info(demand_daily)")}
    if not {"open_hours", "open_hours_status"} <= cols:
        return []
    out = [
        _check("open_hours_status_values", "open_hours_status is NULL or one of OK, MISSING, OUT_OF_RANGE, CONFLICT, MULTI_ITEM",
               _q(c, "SELECT scope_key, open_hours_status, COUNT(*) FROM demand_daily WHERE open_hours_status IS NOT NULL "
                     "AND open_hours_status NOT IN ('OK', 'MISSING', 'OUT_OF_RANGE', 'CONFLICT', 'MULTI_ITEM') GROUP BY 1, 2")),
        _check("open_hours_value_matches_status",
               "open_hours is a number between 0 and 24 exactly when open_hours_status = 'OK', and NULL otherwise "
               "(never an invented value)",
               _q(c, "SELECT scope_key, order_date, sku_id, fc_id, open_hours, open_hours_status FROM demand_daily NOT INDEXED "
                     "WHERE (open_hours_status = 'OK' AND (open_hours IS NULL OR typeof(open_hours) NOT IN ('real', 'integer') "
                     "OR open_hours < 0 OR open_hours > 24)) OR (IFNULL(open_hours_status, '') != 'OK' AND open_hours IS NOT NULL) "
                     "LIMIT 50")),
        _check("open_hours_source_scope", "only BIGQUERY rows carry open hours or a status (DEMO / Excel sources have no such column)",
               _q(c, "SELECT scope_key, data_source, COUNT(*) FROM demand_daily NOT INDEXED WHERE data_source != 'BIGQUERY' "
                     "AND (open_hours IS NOT NULL OR open_hours_status IS NOT NULL) GROUP BY 1, 2")),
    ]
    from .settings_service import DataPolicySettings
    from pydantic import ValidationError
    from .data import open_hours_override
    p = c.execute("SELECT value_json FROM app_settings WHERE section='data_policy'").fetchone()
    pol = DataPolicySettings.model_validate(json.loads(p[0])) if p else DataPolicySettings()
    start = pol.window_start_date
    end = str((datetime.now(timezone.utc) + timedelta(hours=7)).date() - timedelta(days=1))      # yesterday, Vietnam
    # 1.2.12: rows covered by the owner's adhoc rule for six exact keys (the same check as the training) do not count as
    # not ready; they are listed by open_hours_owner_override below, the keys it does not cover with their reason
    # 1.4.9: the scope of the configured D-1 table; a stored bigquery section that fails validation does not stop the
    # data check: the scope the evidence was read from is used then
    try:
        ovr_scope = open_hours_override.current_scope_key(c)
    except ValidationError:
        ovr_scope = open_hours_override.SCOPE_KEY
    ovr = open_hours_override.resolve(c, ovr_scope, start, end, rule_scope=ovr_scope)
    keys = [(a["business_date"], a["sku_id"], a["fc_id"]) for a in ovr["applied"]]
    skip, skip_p = "", []
    if keys:
        skip = (" AND NOT (scope_key = ? AND open_hours_status = 'MULTI_ITEM' AND (order_date, sku_id, fc_id) IN "
                f"(VALUES {', '.join(['(?, ?, ?)'] * len(keys))}))")
        skip_p = [ovr["scope_key"], *(x for k in keys for x in k)]
    has_scope = c.execute("SELECT 1 FROM demand_daily WHERE scope_key=? LIMIT 1", (ovr["scope_key"],)).fetchone()
    # outside the window, no such row, or OK on its own (the source now gives one value): nothing to cover, nothing
    # blocks; the warning is for an approved row that exists but no longer matches its approval (it still blocks)
    uncovered = [[a["business_date"], a["sku_id"], a["fc_id"], a["not_applied_reason"]] for a in ovr["not_applied"]
                 if has_scope and a["not_applied_reason"] not in ("NOT_IN_WINDOW", "ROW_NOT_FOUND", "STORED_STATUS_OK")]
    out.append(_check("open_hours_owner_override",
                      "1.2.12 owner-approved adhoc rule (data/open_hours_override.py): exactly the approved MULTI_ITEM "
                      "keys get the maximum of their valid listing values at training time, stored rows unchanged; "
                      "count = approved keys of the window NOT covered (they still block); examples = those keys, or "
                      "the covered keys with their value",
                      uncovered, fail=False,
                      examples=uncovered or [[a["business_date"], a["sku_id"], a["fc_id"], a["selected_hours"]]
                                             for a in ovr["applied"]]))
    if pol.training_start_rule == "OPEN_HOURS_COVERAGE":
        # 1.2.9b: the model input of each BIGQUERY scope starts at its first stored day with open hours
        rows = _q(c, "SELECT d.scope_key, COALESCE(d.open_hours_status, 'NOT_LOADED'), COUNT(*), MIN(d.order_date), "
                     "MAX(d.order_date) FROM demand_daily AS d NOT INDEXED JOIN (SELECT scope_key, MIN(order_date) AS cs "
                     "FROM demand_daily NOT INDEXED WHERE data_source='BIGQUERY' AND order_date BETWEEN ? AND ? AND "
                     "open_hours_status IS NOT NULL AND open_hours_status <> 'MISSING' GROUP BY 1) AS s USING (scope_key) "
                     "WHERE d.data_source='BIGQUERY' AND d.order_date BETWEEN s.cs AND ? "
                     "AND IFNULL(d.open_hours_status, '') != 'OK'" + skip.replace("scope_key", "d.scope_key")
                     .replace("open_hours_status", "d.open_hours_status").replace("(order_date, sku_id, fc_id)",
                                                                                  "(d.order_date, d.sku_id, d.fc_id)")
                     + " GROUP BY 1, 2", (start, end, end, *skip_p))
        rule = (f"every BIGQUERY demand row from the first stored day with open hours (training_start_rule "
                f"OPEN_HOURS_COVERAGE, not before {start}) to {end} has open hours (status OK)")
    else:
        rows = _q(c, "SELECT scope_key, COALESCE(open_hours_status, 'NOT_LOADED'), COUNT(*), MIN(order_date), MAX(order_date) "
                     "FROM demand_daily NOT INDEXED WHERE data_source='BIGQUERY' AND order_date BETWEEN ? AND ? "
                     "AND IFNULL(open_hours_status, '') != 'OK'" + skip + " GROUP BY 1, 2", (start, end, *skip_p))
        rule = f"every BIGQUERY demand row of the data window {start}..{end} has open hours (status OK)"
    out.append(_check("open_hours_window_ready",
                      rule + "; otherwise the BigQuery training stops with OPEN_HOURS_INVALID (NOT_LOADED = loaded "
                      "before 1.2.9)", sum(r[2] for r in rows), fail=False, examples=rows))
    return out


def _customer_checks(c) -> list[dict]:
    """1.2.9b: aggregate customer counts (app/data/customers.py). Skipped on a database before migration 0008."""
    cols = {r[1] for r in c.execute("PRAGMA table_info(demand_daily)")}
    if not {"customer_count", "repeat_customer_count", "repeat_interval_days_sum"} <= cols:
        return []
    return [
        _check("customer_counts_consistent",
               "customer_count, repeat_customer_count, repeat_interval_days_sum are all NULL (unknown) or all set, with "
               "customer_count >= 1, 0 <= repeat_customer_count <= customer_count, repeat_interval_days_sum >= 0 and = 0 "
               "when there is no repeat customer",
               _q(c, "SELECT scope_key, order_date, sku_id, fc_id, customer_count, repeat_customer_count, "
                     "repeat_interval_days_sum FROM demand_daily NOT INDEXED WHERE NOT ("
                     "(customer_count IS NULL AND repeat_customer_count IS NULL AND repeat_interval_days_sum IS NULL) OR "
                     "(customer_count >= 1 AND repeat_customer_count BETWEEN 0 AND customer_count "
                     "AND repeat_interval_days_sum >= 0 AND (repeat_customer_count > 0 OR repeat_interval_days_sum = 0))) "
                     "LIMIT 50")),
        _check("customer_counts_source_scope", "only BIGQUERY rows carry customer counts (DEMO / Excel have no customer column)",
               _q(c, "SELECT scope_key, data_source, COUNT(*) FROM demand_daily NOT INDEXED WHERE data_source != 'BIGQUERY' "
                     "AND customer_count IS NOT NULL GROUP BY 1, 2")),
    ]


def run(db_path: Path, models_dir: Path | None = None) -> dict:
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(db_path)
    c = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return _run(c, db_path, models_dir)
    finally:
        c.close()


def _run(c, db_path: Path, models_dir: Path | None) -> dict:
    out = []
    integ = [r[0] for r in c.execute("PRAGMA quick_check").fetchall()]
    out.append(_check("sqlite_integrity", "PRAGMA quick_check = ok", [] if integ == ["ok"] else integ))
    out.append(_check("foreign_keys", "PRAGMA foreign_key_check returns nothing", _q(c, "PRAGMA foreign_key_check")))
    out.append(_check("one_active_demo", "at most one ACTIVE DEMO batch (0002)",
                      _q(c, "SELECT id FROM import_batches WHERE data_source='DEMO' AND status='ACTIVE'")[1:]))
    ph = ",".join("?" * len(CLOSED))
    out.append(_check(
        "closed_batches_hold_no_rows",
        "REPLACED / DELETED / CANCELLED batches keep metadata only: no order_lines and no demand_daily rows",
        _q(c, f"SELECT b.id, b.status, (SELECT COUNT(*) FROM order_lines o WHERE o.batch_id=b.id), "
              f"(SELECT COUNT(*) FROM demand_daily d WHERE d.scope_key=b.id) FROM import_batches b "
              f"WHERE b.status IN ({ph}) AND (EXISTS (SELECT 1 FROM order_lines o WHERE o.batch_id=b.id) "
              f"OR EXISTS (SELECT 1 FROM demand_daily d WHERE d.scope_key=b.id))", CLOSED)))
    out.append(_check(
        "demand_matches_order_lines",
        "for every ACTIVE batch demand_daily = aggregate of its order_lines (row groups and total quantity)",
        _q(c, """SELECT b.id, o.groups, o.qty, d.n, d.qty FROM import_batches b
                 LEFT JOIN (SELECT batch_id, COUNT(*) AS groups, SUM(q) AS qty FROM (SELECT batch_id, SUM(order_qty) AS q
                            FROM order_lines GROUP BY batch_id, order_date, sku_id, fc_id) GROUP BY batch_id) o ON o.batch_id=b.id
                 LEFT JOIN (SELECT scope_key, COUNT(*) AS n, SUM(qty) AS qty FROM demand_daily GROUP BY scope_key) d
                        ON d.scope_key=b.id
                 WHERE b.status='ACTIVE' AND (IFNULL(o.groups,0) != IFNULL(d.n,0)
                       OR ABS(IFNULL(o.qty,0) - IFNULL(d.qty,0)) > 1e-6 * MAX(1, ABS(IFNULL(o.qty,0))))""")))
    out.append(_check(
        "demand_scope_owner",
        "every demand_daily scope is an ACTIVE batch or a BIGQUERY:<project>.<dataset>.<table> scope",
        _q(c, "SELECT d.scope_key, COUNT(*) FROM demand_daily d LEFT JOIN import_batches b ON b.id=d.scope_key "
              "WHERE d.scope_key NOT LIKE 'BIGQUERY:%' AND (b.id IS NULL OR b.status != 'ACTIVE') GROUP BY d.scope_key"),
        fail=False))
    g = c.execute("SELECT value_json FROM app_settings WHERE section='general'").fetchone()
    active_id = json.loads(g[0]).get("active_import_batch_id") if g else None
    bad = []
    if active_id:
        b = c.execute("SELECT status, data_source FROM import_batches WHERE id=?", (active_id,)).fetchone()
        if not b or tuple(b) != ("ACTIVE", "MANUAL_IMPORT"):
            bad = [(active_id, tuple(b) if b else "not found")]
    out.append(_check("active_dataset_setting", "general.active_import_batch_id is empty or an ACTIVE MANUAL_IMPORT batch",
                      bad))
    out.append(_check(
        "business_dates_and_quantities",
        "order_date is a valid YYYY-MM-DD date and quantities are >= 0 (order_lines, demand_daily)",
        _q(c, "SELECT 'order_lines', batch_id, order_date, order_qty FROM order_lines WHERE order_qty < 0 "
              "OR date(order_date) IS NULL OR date(order_date) != order_date LIMIT 50")
        + _q(c, "SELECT 'demand_daily', scope_key, order_date, qty FROM demand_daily WHERE qty < 0 "
                "OR date(order_date) IS NULL OR date(order_date) != order_date LIMIT 50")))
    out += _open_hours_checks(c)
    out += _customer_checks(c)
    out.append(_check(
        "order_grain_duplicates",
        "order_id x SKU x FC appears once per ACTIVE batch (several lines are kept only if the import policy summed them)",
        _q(c, "SELECT o.batch_id, COUNT(*) FROM (SELECT batch_id FROM order_lines WHERE order_id IS NOT NULL "
              "GROUP BY batch_id, order_id, sku_id, fc_id HAVING COUNT(*) > 1) o JOIN import_batches b ON b.id=o.batch_id "
              "WHERE b.status='ACTIVE' GROUP BY o.batch_id"), fail=False))
    out.append(_check(
        "forecast_runs_complete",
        "each published run holds n_series x max_horizon forecast values",
        _q(c, "SELECT r.id, r.n_series * r.max_horizon, (SELECT COUNT(*) FROM forecast_values v WHERE v.run_id=r.id) AS n "
              "FROM forecast_runs r WHERE n != r.n_series * r.max_horizon")))
    out.append(_check(
        "forecast_series_meta",
        "each run has one explanation row per series (runs published before migration 0003 have none)",
        _q(c, "SELECT r.id, r.n_series, (SELECT COUNT(*) FROM forecast_series_meta m WHERE m.run_id=r.id) AS n "
              "FROM forecast_runs r WHERE n != r.n_series"), fail=False))
    has_history = bool(_q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_history_days'"))
    if has_history:     # 1.2.5 (migration 0004): D+1 forecast history
        out.append(_check(
            "forecast_history_values_unchanged",
            "every stored D+1 value equals the published forecast value (same run, SKU, FC, date, quantity, method)",
            _q(c, "SELECT h.forecast_run_id, COUNT(*) FROM forecast_history_values h LEFT JOIN forecast_values v "
                  "ON v.run_id = h.forecast_run_id AND v.sku_id = h.sku_id AND v.fc_id = h.fc_id AND v.target_date = h.target_date "
                  "WHERE v.run_id IS NULL OR ABS(v.yhat - h.yhat) > 1e-9 OR v.method != h.method GROUP BY h.forecast_run_id")))
        out.append(_check(
            "forecast_history_d1_only",
            "history keeps only D+1: target_date = run_date + 1 (sessions and values)",
            _q(c, "SELECT 'session', forecast_run_id, run_date, target_date FROM forecast_history_sessions "
                  "WHERE target_date != date(run_date, '+1 day') UNION ALL SELECT 'value', forecast_run_id, run_date, "
                  "target_date FROM forecast_history_values WHERE target_date != date(run_date, '+1 day') LIMIT 50")))
        out.append(_check(
            "forecast_history_selected_complete",
            "a session selected when recorded holds all its D+1 rows (n_rows values)",
            _q(c, "SELECT s.forecast_run_id, s.n_rows, (SELECT COUNT(*) FROM forecast_history_values v "
                  "WHERE v.forecast_run_id = s.forecast_run_id) AS n FROM forecast_history_sessions s "
                  "WHERE s.decision = 'SELECTED' AND n != s.n_rows")))
        out.append(_check(
            "forecast_history_official_is_newest",
            "per scope and run date the official session is the newest eligible one (session time, publish time, run order)",
            _q(c, "SELECT d.scope_key, d.run_date, d.forecast_run_id, x.forecast_run_id FROM forecast_history_days d "
                  "JOIN forecast_history_sessions s ON s.forecast_run_id = d.forecast_run_id "
                  "JOIN forecast_runs fs ON fs.id = s.forecast_run_id "
                  "JOIN forecast_history_sessions x ON x.scope_key = d.scope_key AND x.run_date = d.run_date "
                  "AND x.eligible = 1 AND x.forecast_run_id != d.forecast_run_id "
                  "JOIN forecast_runs fx ON fx.id = x.forecast_run_id "
                  "WHERE x.session_started_at > s.session_started_at OR (x.session_started_at = s.session_started_at "
                  "AND (x.published_at > s.published_at OR (x.published_at = s.published_at AND fx.rowid > fs.rowid)))")))
        out.append(_check(
            "forecast_history_all_runs_recorded",
            "every published forecast run is recorded in the history (missing ones are recorded at the next publish, "
            "app start or 'app.cli history-reconcile')",
            _q(c, "SELECT r.id, r.created_at FROM forecast_runs r LEFT JOIN forecast_history_sessions s "
                  "ON s.forecast_run_id = r.id WHERE s.forecast_run_id IS NULL"), fail=False))
    has_eod = bool(_q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_eod_snapshots'"))
    if has_eod:         # 1.2.6 (migration 0005): end-of-day forecast backup + actual close
        out.append(_check(
            "eod_snapshot_complete",
            "a COMPLETE end-of-day snapshot covers every day with n_days x source series rows (values counted for the "
            "last 14 business days); any other snapshot holds no value",
            _q(c, "SELECT s.id, s.status, s.n_rows FROM forecast_eod_snapshots s WHERE s.status = 'COMPLETE' AND "
                  "(s.n_rows != s.n_days * s.source_n_series OR s.days_covered != s.n_days)")
            + _q(c, "SELECT s.id, s.status, s.n_rows, (SELECT COUNT(*) FROM forecast_eod_snapshot_values v "
                    "WHERE v.snapshot_id = s.id) AS n FROM forecast_eod_snapshots s "
                    "WHERE s.business_date >= date('now', '-14 days') AND s.status = 'COMPLETE' AND n != s.n_rows")
            + _q(c, "SELECT s.id, s.status FROM forecast_eod_snapshots s WHERE s.status != 'COMPLETE' "
                    "AND EXISTS (SELECT 1 FROM forecast_eod_snapshot_values v WHERE v.snapshot_id = s.id)")))
        out.append(_check(
            "eod_snapshot_values_match_source",
            "every value of the snapshots of the last 14 business days equals the published forecast value of its "
            "source run (same SKU, FC, date, quantity, method)",
            _q(c, "SELECT s.id, COUNT(*) FROM forecast_eod_snapshots s JOIN forecast_eod_snapshot_values v "
                  "ON v.snapshot_id = s.id LEFT JOIN forecast_values f ON f.run_id = s.source_run_id "
                  "AND f.sku_id = v.sku_id AND f.fc_id = v.fc_id AND f.target_date = v.target_date "
                  "WHERE s.business_date >= date('now', '-14 days') AND (f.run_id IS NULL OR ABS(f.yhat - v.yhat) > 1e-9 "
                  "OR f.method != v.method) GROUP BY s.id")))
        out.append(_check(
            "actual_close_revisions",
            "per scope and day the close revisions are 1..n without gap and each holds its n_rows values",
            _q(c, "SELECT scope_key, business_date, MIN(revision), MAX(revision), COUNT(*) FROM actual_closes "
                  "GROUP BY scope_key, business_date HAVING MIN(revision) != 1 OR MAX(revision) != COUNT(*)")
            + _q(c, "SELECT a.id, a.n_rows, (SELECT COUNT(*) FROM actual_close_values v WHERE v.close_id = a.id) AS n "
                    "FROM actual_closes a WHERE n != a.n_rows")))
        from .eod_retention import dry_run
        plan = dry_run(db_path)              # the same read-only plan as scripts\eod-retention.ps1 (held ones excluded)
        out.append(_check(
            "eod_snapshot_retention_due",
            "no end-of-day snapshot older than 90 days (Vietnam business date) waits for deletion: run "
            "scripts\\eod-retention.ps1 (dry run first, then -Apply -Plan <plan_id>); a snapshot still shown as backup "
            "inside the 90 days is held and not listed",
            [(i["id"], i["scope_key"], i["business_date"], i["status"]) for i in plan["delete"]["items"]], fail=False))
    has_ret = bool(_q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_eod_snapshot_retention'"))
    if has_eod:
        want = set(EOD_TRIGGERS) | (set(RETENTION_TRIGGERS) if has_ret else {"trg_fes_no_delete", "trg_fes_values_no_delete"})
        have = {r[0] for r in _q(c, "SELECT name FROM sqlite_master WHERE type='trigger'")}
        out.append(_check(
            "eod_backup_protection_triggers",
            "every trigger that protects the end-of-day backup, the actual closes and the retention records exists "
            "(migrations 0005 / 0006)", [(t,) for t in sorted(want - have)]))
    if has_ret:         # 1.2.6 (migration 0006): 90-day retention records
        out.append(_check(
            "eod_snapshot_retention_records",
            "every retention record is DELETED (an open DELETING permit never outlives its transaction), its snapshot "
            "and values are gone and its business date is before its cutoff",
            _q(c, "SELECT r.snapshot_id, r.state, r.business_date, r.cutoff_date FROM forecast_eod_snapshot_retention r "
                  "WHERE r.state != 'DELETED' OR r.business_date >= r.cutoff_date "
                  "OR EXISTS (SELECT 1 FROM forecast_eod_snapshots s WHERE s.id = r.snapshot_id) "
                  "OR EXISTS (SELECT 1 FROM forecast_eod_snapshot_values v WHERE v.snapshot_id = r.snapshot_id) "
                  "OR r.rows_deleted IS NOT r.n_rows")))
    has_final = bool(_q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='actual_finals'"))
    if has_final:       # 1.2.9 (seventh batch, migration 0009): finalized (frozen) actual of a day
        out.append(_check(
            "actual_final_sealed",
            "every FINALIZED actual is sealed and holds exactly its n_rows values with its total and sha256 (a BLOCKED "
            "day holds no value)",
            _q(c, "SELECT f.id, f.business_date, f.status, f.sealed FROM actual_finals f WHERE f.status = 'FINALIZED' "
                  "AND f.sealed != 1")
            + _q(c, "SELECT f.id, f.business_date, f.n_rows, COUNT(v.sku_id), f.total_qty, TOTAL(v.qty) FROM actual_finals f "
                    "LEFT JOIN actual_final_values v ON v.final_id = f.id WHERE f.status = 'FINALIZED' GROUP BY f.id "
                    "HAVING COUNT(v.sku_id) != f.n_rows OR ABS(TOTAL(v.qty) - f.total_qty) > 1e-6 * MAX(1.0, ABS(f.total_qty))")
            + _q(c, "SELECT f.id, f.business_date, f.status FROM actual_finals f WHERE f.status != 'FINALIZED' "
                    "AND EXISTS (SELECT 1 FROM actual_final_values v WHERE v.final_id = f.id)")
            + [(fid, day, "sha256 differs") for fid, day, sha, got in _final_sha(c) if sha != got]))
        have = {r[0] for r in _q(c, "SELECT name FROM sqlite_master WHERE type='trigger'")}
        out.append(_check("actual_final_protection_triggers",
                          "every trigger that keeps a finalized actual frozen exists (migration 0009)",
                          [(t,) for t in sorted(set(FINAL_TRIGGERS) - have)]))
    out.extend(_history_sync_checks(c))
    out.extend(_refresh_checks(c))
    # 1.4.0: the daily Excel paths are relative to the data folder (= the parent of the models folder)
    out.extend(_sel2_checks(c, Path(models_dir).parent if models_dir is not None else None))
    out.extend(_spike_checks(c))          # 1.4.8
    out.extend(_holiday_checks(c))        # migration 0014
    model_bad = []
    if models_dir is not None:
        for rid, mv, mp, sha in _q(c, "SELECT id, model_version, model_path, model_sha256 FROM training_runs "
                                      "WHERE status='ACCEPTED'"):
            f = Path(models_dir) / (mp or "")
            if not mp and _baseline_only(c, rid):
                continue        # 1.2.2: a published 28-day baseline (LightGBM not trained) has no model file by design
            if not mp or not f.is_file():
                model_bad.append((rid, mv, "missing"))
            elif sha and hashlib.sha256(f.read_bytes()).hexdigest() != sha:
                model_bad.append((rid, mv, "sha256 differs"))
    out.append(_check("accepted_model_files", "every ACCEPTED training run has its model file with the recorded SHA-256"
                      + ("" if models_dir is not None else " (skipped: no models folder given)"), model_bad))
    now = datetime.now(timezone.utc)
    stuck = []
    for jid, jt, st, ts in _q(c, "SELECT id, job_type, status, COALESCE(started_at, created_at) FROM job_runs "
                                 "WHERE status IN ('PENDING','RUNNING')"):
        try:
            t = datetime.fromisoformat(ts)
            t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
            if now - t > STUCK_AFTER:
                stuck.append((jid, jt, st, ts))
        except (TypeError, ValueError):
            stuck.append((jid, jt, st, ts))
    out.append(_check("stuck_jobs", f"no job PENDING/RUNNING for more than {STUCK_AFTER}", stuck, fail=False))
    status = "FAIL" if any(x["status"] == "FAIL" for x in out) else ("WARN" if any(x["status"] == "WARN" for x in out)
                                                                       else "OK")
    ver = c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    counts = {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in
              ("import_batches", "order_lines", "demand_daily", "training_runs", "forecast_runs", "forecast_values",
               "d0_snapshots", "job_runs") + (("forecast_history_sessions", "forecast_history_values",
                                                "forecast_history_days") if has_history else ())
              + (("forecast_eod_snapshots", "forecast_eod_snapshot_values", "actual_closes", "actual_close_values")
                 if has_eod else ()) + (("forecast_eod_snapshot_retention",) if has_ret else ())
              + (("actual_finals", "actual_final_values") if has_final else ())
              + (("demand_held_lines", "demand_change_log", "demand_sync_runs")
                 if _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='demand_held_lines'") else ())
              + (("holiday_calendar", "holiday_calendar_history", "holiday_learn_runs", "holiday_factors",
                  "holiday_sku_multipliers")
                 if _q(c, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='holiday_calendar'") else ())}
    return {"db": str(db_path), "schema_version": ver, "checked_at": now.isoformat(timespec="seconds"),
            "status": status, "row_counts": counts, "checks": out}
