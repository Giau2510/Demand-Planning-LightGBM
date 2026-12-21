# Data model, lifecycle and data rules (current state, schema 6 since 1.2.6: end-of-day forecast backup, actual close and the 90-day backup retention added; schema 4 since 1.2.5: D+1 forecast history; source after 1.2.8, not deployed: schema 8, SKU open hours (0007) and customer counts (0008) on `demand_daily`)

Status: verified against the code in `backend/app` and a read-only copy of the live database on 2026-10-15
(application 1.1.6 deployed, 1.1.7 source; schema version 3). Column-level detail: [DATA-DICTIONARY.md](DATA-DICTIONARY.md).
Storage locations: [LUU-TRU.md](LUU-TRU.md). BigQuery: [BIGQUERY.md](BIGQUERY.md).
Anything marked **UNKNOWN** could not be verified from the code or the database and must not be assumed.

## 1. Sources of truth

| Data | Authoritative store | Notes |
|---|---|---|
| Order lines of a DEMO / Excel dataset | `order_lines` (per `batch_id`) | Each `.xlsx` import = one independent batch; DEMO = generated batch |
| Daily demand used for training | `demand_daily` (per `scope_key`) | Built from `order_lines` (DEMO / MANUAL_IMPORT) or loaded from BigQuery (D-1 sync) |
| BigQuery history (intended primary source) | `lakehouse-prod-394907.gold_buymed_vn2.demand_planing_lightgbm` (or a validated history SQL) | Read-only. The app keeps only the daily aggregate in `demand_daily`; it never writes to BigQuery |
| Intraday (D0) demand | `d0_snapshots` + `d0_snapshot_values` | One immutable snapshot per successful read |
| Models | `training_runs` row + file `<models>/<model_version>.txt` | File integrity: `training_runs.model_sha256` |
| Published forecasts | `forecast_runs` + `forecast_values` + `forecast_series_meta` | Immutable (triggers) |
| D+1 forecast history (1.2.5, schema 4) | `forecast_history_sessions` + `forecast_history_values` + `forecast_history_days` | Copy of the D+1 values of the official session per run date, taken from `forecast_values`; sessions / values immutable, only the per-day pointer moves (audited). Actual is NOT stored: read from `demand_daily` / `d0_snapshots`. Rules: [LICH-SU-FORECAST.md](LICH-SU-FORECAST.md) |
| End-of-day forecast backup (1.2.6, schema 5) | `forecast_eod_snapshots` + `forecast_eod_snapshot_values` | Per scope and business day S, a copy of S+1..S+7 of the official session of the newest run date <= S; values only for a COMPLETE snapshot; never changed. Used for display only for a run date without an official session. NOT a source of truth: `forecast_values` stays it. Kept 90 days (schema 6, below): deleted only by the operator's retention run |
| Backup retention record (1.2.6, schema 6) | `forecast_eod_snapshot_retention` | One permanent row per deleted snapshot (what, when, cutoff, backup). Its DELETING row is also the only permit the triggers accept for a DELETE, for a business date older than today (Vietnam) - 90 days. Never deleted; DELETING -> DELETED once (`eod_retention.py`, LICH-SU-FORECAST.md section 14) |
| Actual close at 23:59 (1.2.6, schema 5) | `actual_closes` + `actual_close_values` | Independent copy of the day's actual as shown at the close (revision 1) and immutable, consecutive revisions for late data. The figure on screen is still read from `demand_daily` / `d0_snapshots`; the close adds the status CLOSED and the trace |
| Finalized actual (1.2.9, schema 9) | `actual_finals` + `actual_final_values` | Frozen copy of a completed day's actual (SKU x FC) written from the verified D-1 load that wrote it, with that load's provenance; sealed, immutable (triggers). BLOCKED days carry the reason. The history page shows a finalized day from this copy only (docs/02_kien_truc_du_lieu/LICH-SU-FORECAST.md section 15) |
| Settings | `app_settings` (+ `settings_history`) **and code defaults** | See section 9 |
| Storage location | `%LOCALAPPDATA%\DemandForecast\storage.json` + `storage-id.json` in the data folder | Per Windows user; `paths.py` is the only resolver |
| Google OAuth client secret + refresh token | Windows Credential Manager of the Windows user running the app | Never in the DB, files, logs or backups (`bq/secret_store.py`) |
| Active data source | `app_settings.general.active_source` | Changed by the user in the UI only |

There is one SQLite database per installation (WAL mode). Splitting it or changing the engine is **not** justified by
any finding below.

## 2. Entity-relationship diagram (verified)

Solid lines are real `FOREIGN KEY` constraints (`PRAGMA foreign_keys=ON` on every connection, `db.connect`).
Dotted lines are logical references held only by convention in code (no constraint).

```mermaid
erDiagram
    import_batches ||--o{ order_lines : "batch_id (FK)"
    import_batches ||--o{ import_row_errors : "batch_id (FK)"
    import_batches |o--o| import_batches : "replaces_batch_id / replaced_by_batch_id (FK)"
    training_runs ||--o{ backtest_runs : "training_run_id (FK)"
    training_runs ||--o{ forecast_runs : "training_run_id (FK)"
    forecast_runs ||--o{ forecast_values : "run_id (FK)"
    forecast_runs ||--o{ forecast_series_meta : "run_id (FK)"
    d0_snapshots ||--o{ d0_snapshot_values : "snapshot_id (FK)"
    forecast_runs ||--o| forecast_history_sessions : "forecast_run_id (FK, 1.2.5)"
    forecast_history_sessions ||--o{ forecast_history_values : "forecast_run_id (FK)"
    forecast_history_sessions ||--o{ forecast_history_days : "official session (FK)"
    forecast_runs |o--o{ forecast_eod_snapshots : "source_run_id (FK, 1.2.6)"
    forecast_eod_snapshots ||--o{ forecast_eod_snapshot_values : "snapshot_id (FK)"
    actual_closes ||--o{ actual_close_values : "close_id (FK, 1.2.6)"
    actual_closes |o--o| actual_closes : "previous_id (revision n-1)"
    actual_finals ||--o{ actual_final_values : "final_id (FK, 1.2.9)"
    import_batches ||..o{ demand_daily : "id = scope_key (logical)"
    import_batches ||..o{ training_runs : "id = scope_key (logical)"
    import_batches ||..o{ d0_snapshots : "DEMO id = scope_key (logical)"
    forecast_runs |o..o{ forecast_runs : "derived_from_run_id (logical)"
    job_runs ||..o{ training_runs : "job_id (logical)"
    job_runs ||..o{ forecast_runs : "job_id (logical)"
    job_runs ||..o{ d0_snapshots : "job_id (logical)"
```

Not drawn: `validation_reports.scope_key`, `forecast_runs.scope_key` (logical, same rule as `demand_daily`);
`alerts.entity_*` and `audit_log.entity_*` (polymorphic: batch, job, forecast run, scope, snapshot); `app_settings`,
`settings_history`, `sync_state`, `job_locks`, `schema_migrations` (stand-alone). `forecast_runs.model_version` duplicates
`training_runs.model_version` (UNIQUE) on purpose: published runs are self-describing.

`scope_key` = exactly one dataset: the ACTIVE DEMO batch id, the MANUAL_IMPORT batch id chosen in settings, or
`BIGQUERY:<project>.<dataset>.<table>`. Every query, aggregate, training, forecast and snapshot is filtered by it;
sources are never mixed.

## 3. Lifecycle

```mermaid
flowchart LR
    X[.xlsx upload] --> V[validate: PENDING_REVIEW batch + order_lines + import_row_errors]
    V -->|confirm, 1 transaction| A[batch ACTIVE + demand_daily for that batch only]
    V -->|cancel| C[CANCELLED: lines purged, metadata kept]
    A -->|replace by new upload| R[old batch REPLACED: its lines + demand purged]
    A -->|delete, typed confirmation| D[DELETED: lines + demand purged, metadata/audit kept]
    G[DEMO generation] --> A
    BQ[(BigQuery, read-only)] -->|D-1 sync: window replace + reconciliation| DD[demand_daily BIGQUERY scope]
    BQ -->|D0 job, schedule OFF by default| S[d0_snapshots + values]
    A --> Q[validation_reports]
    DD --> Q
    Q --> T[training_runs RUNNING]
    T --> B[backtest_runs, quality gate]
    B -->|REJECTED / FAILED| T2[training_runs closed, no forecast]
    B -->|passed| P[1 transaction: training_runs ACCEPTED + forecast_runs + values + series_meta]
    P --> E[explanations / SHAP trace / Excel exports - read-only]
    S --> I[intraday view vs latest forecast]
```

Guarantees verified in code and tests:

* Confirm, replace, delete and cancel run in one `BEGIN IMMEDIATE` transaction (`importer.py`).
* Replacing or deleting batch A deletes only rows whose `batch_id` / `scope_key` is A, even when other batches have the
  same dates, SKU, FC and order ids. Tests: `test_import.py::test_replace_batch_only_affects_selected_batch` and
  `test_replace_and_delete_keep_other_batches_with_identical_dates_sku_fc`.
* Published forecasts survive replacement or deletion of their batch (`test_api.py::test_published_forecast_survives_batch_replacement`).
* A training run is ACCEPTED only together with its forecast run, in one transaction
  (`test_v111.py::test_publish_failure_after_training_keeps_previous_forecast`).
* The D-1 sync writes the date window in one transaction and rolls back unless the written rows and quantity equal what
  was read (`BQ_SYNC_RECONCILIATION_FAILED`). A change of mapping, range or history SQL forces a full reload of the scope.
* 1.2.9: a history **backfill** (user request) replaces only its window and only after a READY read-only preview of the
  same window, mapping and SQL (`sync_state bq_backfill_preview`, at most 6 h old, used once). Inside the write
  transaction the job checks again that the preview is still READY, that no D-1 load ran since, and that the
  new / updated / removed rows equal the previewed counts; otherwise `BACKFILL_PREVIEW_REQUIRED` and nothing is written.
  A verified online backup is made right before the write (`BACKFILL_BACKUP_FAILED` = nothing written). A backfill never
  moves the D-1 watermark and never triggers a training. Tests: `test_v129_backfill_history_patterns.py`.
* 1.2.9: a backup zip is written under a temporary name, checked (`testzip`) and only then renamed `backup-*.zip`.
* 1.2.9b: a reload (backfill, full D-1 reload) that would turn stored OK open hours into another status or remove the row
  is announced by the preview (`OPEN_HOURS_WOULD_BE_LOST`) and counted in the result (`open_hours_lost`): the source keeps
  open hours for about its last 7 months only, so re-reading older days replaces stored values by MISSING.
* A D0 snapshot is written only after a successful read; a retried job never writes a second snapshot (`job_id`).
* 1.2.13 (migration 0010, `data/history_sync.py`, owner rule of 22/10/2026): the BIGQUERY demand is
  **source + held lines** under the default policy `KEEP_OBSERVED_LINES`. The source drops a cancelled order, an
  unconfirmed WAIT_TO_CONFIRM line or a product leaving its scope; such a line, once stored, stays in
  `demand_held_lines` (ACTIVE) and in the stored row until it reappears (REAPPEARED), a rollback, or an explicit owner
  release. Line evidence (BigQuery time travel) separates these from moves to another SKU / FC / day (taken). Every write
  (regular load, backfill, release, rollback) is one transaction with a run record (`demand_sync_runs`, only
  COMMITTED -> ROLLED_BACK may change), per-key decisions (`demand_sync_run_keys`) and the full before / after of every
  changed row (`demand_change_log`, append-only, `finalized` flag for a day with a frozen actual); the stored state the plan
  was computed on is checked again under the write lock (`STORED_DATA_CHANGED`), the source version must not change while
  read (`SOURCE_CHANGED_DURING_READ`). A backfill rewrites only the rows that change. After each regular load the history
  before its window is compared with the source (`source_day_checks`, alert `HISTORY_SOURCE_CHANGED`). Rollback restores
  the rows of one run exactly (`app.cli sync-rollback`); an older training's data can be rebuilt from the log
  (`window_identity_as_of`). Tests: `test_v1213_history_sync.py`.

## 4. Keys, uniqueness and deduplication

| Level | Key | Enforced by |
|---|---|---|
| Batch | `import_batches.id` | PK |
| One ACTIVE DEMO batch | `data_source='DEMO' AND status='ACTIVE'` | partial UNIQUE index (0002) |
| Order line | grain order_id x SKU x FC within a batch | import validation: exact duplicates -> `DUPLICATE`, grain conflicts -> ERROR or SUM (`import.grain_conflict_policy`, default ERROR). Not a DB constraint |
| Daily demand | scope_key x order_date x SKU x FC | PK |
| BigQuery rows | candidate key (order, SKU, FC, date) derived from the mapping, or `sql_sources.*.key_columns` | key gate in `bq/connector.py` (BLOCK by default -> `BQ_KEY_NOT_UNIQUE`); exact duplicates per `exact_duplicate_policy` (BLOCK/KEEP/DROP_EXACT); 1.2.11 (owner rule 21/10/2026, supersedes fix 7.1 of 1.2.10): rows of status `WAIT_TO_CONFIRM` (`connector.PENDING_STATUSES`, with or without order reference) are exempt from the exact-duplicate rule - kept and counted apart; every other row is compared on the mapped columns except `item_code` (never a uniqueness criterion) |
| Forecast value | run x SKU x FC x target_date | PK + immutability triggers |
| D0 value | snapshot x SKU x FC | PK + no-update trigger |
| Job | `idempotency_key` (e.g. `D0_SYNC:2026-10-15T16:00`) | UNIQUE |
| Model | `model_version` | UNIQUE; file hash `model_sha256` |

Rows that are not in `demand_daily` mean "no recorded demand" for that day; the training panel treats days without rows
of an active series as zero demand (business rule of the original specification: target = quantity ordered at order
creation, cancellations not subtracted). Invalid input rows are never converted to zero: they are rejected and listed in
`import_row_errors` (Excel) or counted as `rows_error` / `excluded_by_reason` (BigQuery).

SKU open hours (schema 7, migration 0007, `app/data/open_hours.py`): a day without a row has **unknown** open hours
(never 0). `demand_daily.open_hours` holds a value only with `open_hours_status = 'OK'` (every order line of the day x
SKU x FC has a value, all equal, within 0..24); MISSING / OUT_OF_RANGE / CONFLICT rows keep NULL; a NULL status means
not loaded (rows written before 1.2.9) or not applicable (DEMO / Excel sources have no such column). The BigQuery
training stops (`OPEN_HOURS_INVALID`) while any row of the data window is not OK. `data-check` verifies the status
values, value-only-when-OK, BIGQUERY-only and reports the window state (`open_hours_*`).
1.2.9b: `MULTI_ITEM` = the lines differ only between items (open hours are measured per item code `<sku_code>.<n>` and
day; several items of the SKU served by the FC that day). The suffix `<n>` is the order in which the SKU was opened for
sale in the regions, not a region code (owner, 20/10/2026; 21/10/2026: the warehouse where the SKU was first created,
not the one fulfilling the order): nothing (FC, region, hours) is inferred from it. No value at this grain, still not OK
for the training until an aggregation rule is approved. 21/10/2026 (read-only, docs/02_kien_truc_du_lieu/BIGQUERY.md 11f): the 6 MULTI_ITEM
keys of the source are two items = the SKU's listings in two sales regions (source column `sales_region_code`, not the
suffix) fulfilled by the same FC; an item's hours = time in status NORMAL or LIMIT that day. The owner decided to keep
them blocked (no aggregation rule). 1.2.12 (owner decision, 21/10/2026 evening): for exactly these six keys the training
uses the MAXIMUM of the valid listing-level values (app/data/open_hours_override.py; checked at each use, applied to the
frame the training reads, recorded with the run); the stored rows stay `MULTI_ITEM` / NULL and every other not-OK row still
blocks. Model-input start rule `data_policy.training_start_rule`:
`OPEN_HOURS_COVERAGE` starts training, backtest, forecast panel and the checks at the first STORED day with open hours
(computed from the rows at each use); the earlier days stay stored and loaded (never deleted), each run records what was
left out (`data_window.excluded_summary`).
1.4.18: the OLD LightGBM path (training `ml/pipeline.train_and_publish`, the daily refresh panel
`ml/daily_refresh.build_refresh_panel`, the feature preview and the data-quality report; one function,
`ml/pipeline.model_window`) also starts its model input at `max(window start, sel2_pipeline.open_hours_known_from)`
(default 2025-01-07; the setting empty = no clamp), the rule the SEL2 path has had since 1.4.17: the BIGQUERY source writes
NULL (2024) or 0 (01-06/01/2025) for open hours it does not know, which is no value. Only the BIGQUERY source (the
one with open hours) is clamped; a window that starts on or after the date is unchanged. Only the model input changes:
the stored rows are never touched, and the window of a run records the date, the start before and the demand rows left
out (`data_window.open_hours_known_from`).

Customer counts (schema 8, migration 0008, `app/data/customers.py`): `customer_count`, `repeat_customer_count`,
`repeat_interval_days_sum` per day x SKU x FC, computed inside BigQuery from the optional `bigquery.customer_id_column`
(default none); NULL = unknown. No customer identifier is stored or fetched. Used as model input only with
`model.feature_customer` ON (default OFF) and enough coverage. `data-check customer_counts_consistent`.

## 5. Time and timezone

| Item | Interpretation | Where |
|---|---|---|
| Stored timestamps (`*_at`, `created_at` of app rows) | UTC ISO-8601 with offset, second resolution | `timeutil.now_iso` |
| Business dates (`order_date`, `target_date`, `forecast_origin`, `data_as_of`) | Vietnam calendar date `YYYY-MM-DD` | `timeutil.today_vn`, VN_TZ = Asia/Ho_Chi_Minh |
| Excel `created_at` without offset | Asia/Ho_Chi_Minh; with offset converted to VN | `data/validation.py` |
| Excel `order_date` | taken as given; else date of `created_at` in VN | `data/validation.py` |
| BigQuery history `order_date` | `DATE(order_date_column)` if mapped, else from `created_at`: `DATE(TIMESTAMP(col), 'Asia/Ho_Chi_Minh')` when `created_at_is_utc=true` (default), else `DATE(col)` | `connector._order_date_expr` |
| Day of `total_open_hours` (1.2.9) | the `order_date` of its order line (production: the DATE column `created_date`). The source's own day basis for the hours is **UNKNOWN until confirmed** by the table owner | `connector._daily_sql` |
| Day of week (1.2.9) | 1 = Monday ... 7 = Sunday of the business date itself (never a timestamp); models before 1.2.9 keep dow 0..6 | `app/weekday.py`, `ml/features.dow_value` |
| BigQuery D0 SQL v1 (user, verbatim) | `DATE(a.created_at)` - correct only if `created_at` is a VN-local DATETIME. **UNKNOWN until the real column type is read** | `bq/d0_user_sql_20261015.sql` |
| BigQuery D0 SQL v2 (proposal) | `DATE(a.created_at, 'Asia/Ho_Chi_Minh')` - correct only if `created_at` is TIMESTAMP | `bq/d0_proposed_v2_20261015.sql` |
| Scheduler slots, `scheduled_for` | VN local time (`+07:00`) | `jobs/scheduler.py`, `timeutil.vn_slot` |
| Training / backtest / forecast | VN business dates; forecast origin = last complete VN date + 1 | `ml/pipeline.py` |
| Application logs | UTC (`ts` in JSON logs) | `logging_setup.py` |
| Backup file names | VN local time | `backup.py` |
| 1.3.1 `open_hours_daily.open_date` | the BigQuery `openhours_by_sku.open_date` column, type DATE (read from INFORMATION_SCHEMA in the backtest of 27/10/2026, `reports/backtest-prereg-v2-20261027/open_date_type.json`), stored as `YYYY-MM-DD` without conversion | `bq/aux_sources.fetch_open_hours` |
| 1.3.1 `forecast_refresh_runs.forecast_date` / `data_as_of`, `forecast_refresh_values.target_date`, `actual_daily.date`, `sku_group.computed_for` | Vietnam calendar dates (day D of the refresh = `timeutil.today_vn()`; data up to D-1) | `ml/daily_refresh.py`, `ml/sku_group.py` |

**Model-input window (1.1.7).** Training, backtest, forecast panels and the data-quality report use only complete
Vietnam days from `data_policy.window_start_date` (default 2026-01-01) to yesterday (`data.demand.data_window`;
1.4.18: for the BIGQUERY source the start is never before `sel2_pipeline.open_hours_known_from`, default 2025-01-07, empty =
no clamp, through `ml/pipeline.model_window`: the open hours before it are no value; stored data does not change).
A day closes at 00:00 Asia/Ho_Chi_Minh; today's partial day is D0-only; future dates are never used. Rows stored
outside the window are kept and counted (`demand_rows_before_window`, `demand_rows_after_window_end`). The window used
is stored per training run (`feature_config_json.data_window`) and the run's own `train_start..train_end` is used to
rebuild its panel later (explanations, extension, backtest points), independent of later settings changes.

**Newest-first tie-break (1.1.7).** Timestamps have one-second resolution. Every "latest" query orders by its
timestamp and then `rowid DESC`. `rowid` is the insertion order and therefore a meaningful tie-breaker for these
tables, because none of them is ever deleted from (forecast tables are protected by triggers; job, training,
snapshot, report and batch rows are only inserted/updated), the app never runs `VACUUM`, and backups / storage
migration copy pages with the SQLite backup API (rowids preserved):

| Table | Timestamp | Inserted when | Tie-break meaning |
|---|---|---|---|
| `job_runs` | `created_at` | job created | later-created job |
| `training_runs` | `started_at` | training starts | later-started attempt |
| `forecast_runs` | `created_at` | publish transaction | later publication (also the incumbent rule) |
| `validation_reports` | `created_at` | report built | later report |
| `d0_snapshots` | `snapshot_at` (read time) | after the read, D0 jobs serialized by the job lock | later read |
| `import_batches` | `created_at` | validation of an upload | later upload (display order only) |

Limitation: if the system clock moves backwards, timestamp order and insertion order can disagree; the timestamp
stays the primary key of the ordering.


## 6. Configuration and secrets

* Settings: one JSON document per section in `app_settings`, validated by Pydantic on read and write; each change is
  appended to `settings_history`. Settings never contain secrets: BigQuery stores the OAuth **client ID** only; the
  client secret and refresh token are in Windows Credential Manager (DPAPI, per Windows user); the access token stays in
  memory. A service-account key is referenced by path only (`service_account_file`), never copied.
* SQL sources (`sql_sources` section, 1.1.6): saved SQL versions with SHA-256, last validation result, the active version
  (only a version that passed BigQuery validation can be active), key columns and the D0 schedule switch (default OFF).
  A job captures the SQL snapshot (version id + SHA-256) at start and records it in its result / D0 `source_batch_id`.
* Backups (`backup.py`) contain `db/app.db` (SQLite online-backup copy, integrity-checked) and `models/*`; no settings
  outside the DB, no Credential Manager content (`test_v116.py::test_backup_zip_never_contains_oauth_secrets`).
  1.4.2: also the nested SEL2 model files `models/sel2/<scope hash>/<origin>/*` at their relative path (not the `.tmp`
  file of a model being written nor `train.lock`); a restore writes them back at the same path, never outside the
  models folder (a backup made before 1.4.2 has the top-level files only).

## 7. Files outside the database

| Path (default via `storage.json`) | Content | Lifecycle |
|---|---|---|
| `<data>\db\app.db` (+ `-wal`, `-shm`) | the database | never deleted by install/upgrade; `paths.py` refuses to create an empty DB when the configured one is missing |
| `<data>\models\<model_version>.txt` | LightGBM models | written at training; no cleanup (all versions kept) |
| `<data>\uploads\<id>.xlsx/.json` | uploads not yet confirmed/cancelled | removed on confirm/cancel; stale ones after 24 h |
| `<data>\storage-id.json` | storage identity (must match `storage.json`) | written by storage init / migration |
| `<backups>\backup-*.zip` | DB + models | **no automatic retention** (20 files, ~9 MB each on 2026-10-15) |
| `<logs>`, `<reports>` | JSON logs, deploy transcripts, diagnostics, reports | no automatic retention |
| `%LOCALAPPDATA%\Programs\DemandForecast\<version>` | program files (side by side) | replaced only for the version being installed; install refuses (exit 5) if any data folder lies inside it |
| `<data>\<sel2 export_subdir>\.published\YYYYMMDD\du_bao_YYYYMMDD_vN.h2.json.gz` (outside the day folder the purchasing team browses) | 1.4.4 history sidecar of one daily Excel version: gzip JSON {export_run_id, forecast_date, horizons [1] (1.4.5; [2] up to 1.4.4: such a sidecar is stale and rebuilt at the same path), sha256_of_xlsx, rows [[sku, fc, target_date, forecast_used, forecast_source, fallback_reason]], flags} = the horizon-1 rows exactly as written in the file (`ml/sel2/published.py`; a version renamed `_bo` keeps the sidecar name of `vN`) | written atomically right after the version file (a failure = flag `SIDECAR_WRITE_FAILED`, never a failed export; the `_TAM` file has none); derived data: NOT in the database backups, rebuilt from the recorded xlsx (sha256 = `export_runs.sha256`) when missing / stale, or by `python -m app.cli sel2-published-backfill --start D --end D --yes`; never deleted by the app |
| `<models>\sel2\<scope hash>\giai_thich\<D>_<run id>.json.gz` (+ `<D>_<run id>.status.json`) | 1.4.6 explanation sidecar of one published SEL2 run (sheet `GIAI_THICH` of the daily Excel, `ml/sel2/giai_thich.py`): gzip JSON per series of the run's scope - model used, FALLBACK code, the 6 candidates' stored values of D (horizon 1) with their DUNG / scored cells of the selection window, history of the 28 days, V36 probability, top-3 TreeSHAP factors; the status file records a skipped / failed / timed-out build | written by `pipeline.run_day` after the publication, in a child process (free-commit gate, 20-minute timeout), atomically; a failure never fails the run or its export (file flag `GIAI_THICH_SKIPPED`); derived data: NOT in the backups (`backup.py` skips `models/sel2/*/giai_thich/`), kept 7 days only (owner 07/11: forecast days before D - 7 deleted by `pipeline.run_day`, `GIAI_THICH_RETENTION_DAYS`; the daily Excel keeps its sheet) |
| `<data>\le-tet\history.sqlite` (+ `-wal`, `-shm`) | 1.4.17 (not released): holiday-effect history cache, a SEPARATE SQLite file (never `app.db`): tables `daily` (order day x FC x SKU: `qty`, `n_orders`), `loads`, `meta`, `stage_daily` (`app/holiday/history.py`); it also holds days before `data_policy.window_start_date` (owner 19/12/2026, only for learning holiday factors) | created and filled by the job `HOLIDAY_LEARN`; derived data the job rebuilds from the source: NOT in the database backups, NOT in the DB comparisons of the install chain; listed in `docs/quy-tac/keep_list.txt` so the cleaner never deletes it; `DF_HOLIDAY_DIR` moves it, for trials only |

## 8. BigQuery dependencies (to verify against the real table)

Configured on this machine (read from the DB copy, no secrets): project `lakehouse-prod-394907`, location
`asia-southeast1`, dataset `gold_buymed_vn2`, table `demand_planing_lightgbm`, partition column `created_date`,
`created_at_is_utc=true`, production disabled, **field mapping not yet set** (all columns empty), OAuth not configured.
The real schema, column types (in particular whether `created_at` is TIMESTAMP or DATETIME), partitioning, row
counts and key uniqueness are **UNKNOWN** until an authorised read-only query runs (see the 1.1.6 readiness report).
The app requires the mapped columns `created_at` or `order_date`, `sku_id`, `fc_id`, `order_qty`; optional price,
discount, promotion, voucher and source-update fields switch feature groups on only when their coverage is at least
`model.feature_min_coverage` (0.5).

## 9. Data and rules that live only in code (implicit)

1. **Settings defaults.** Sections never saved have no row in `app_settings` (4 rows on the live DB: horizons, schedule,
   general, bigquery). Their values - and every key missing from a stored section - come from the running version's code.
   A new version that changes a default changes behaviour without any data change. Examples: `history_start_date`
   (default `2026-01-01`), `exact_duplicate_policy`, `quality.*` thresholds, the D0 SQL seed (v1 verbatim + v2 proposal).
   Upgrades must list changed defaults in the CHANGELOG.
2. **scope_key ownership** of `demand_daily`, `validation_reports`, `training_runs`, `forecast_runs`, `d0_snapshots` is a
   naming convention, not a foreign key (BIGQUERY scopes have no owner row). `data-check` verifies it.
3. **"Closed batches hold no rows"** (REPLACED/DELETED/CANCELLED) is implemented by `_purge_lines`; checked by `data-check`.
4. **`demand_daily` = aggregate of `order_lines`** for DEMO/MANUAL_IMPORT batches; checked by `data-check`.
5. **Forecast completeness** (`n_series x max_horizon` values per run); checked by `data-check`.
6. **Quality-gate thresholds** (`wape_max` 0.6, `abs_bias_max` 0.2, `min_backtest_points` 200) are examples, flagged
   `approved_by_business=false`. They are not business standards. Since 1.2.2 `below_threshold_policy`
   (`PUBLISH_WITH_WARNING` default, owner decision 17/10/2026, or `BLOCK`) decides whether a run below them may be used;
   the per-run decision (selected candidate, technical / quality / confidence / usage) is stored in
   `training_runs.quality_gate_json` (`selection`, `assessment`); a published 28-day baseline has method
   `BASELINE_MOVING_AVERAGE`, `model_version` `BL28-...` and possibly no model file (`training_runs.model_path` NULL).
7. **Feature registry / feature_set_version** (`ml/feature_registry.py`) defines which features exist; the resolved set is
   stored per training run in `feature_config_json`.
8. **Data identity of a training run (1.2.4).** `demand.fingerprint` (rows, sum, first/last day, `MAX(loaded_at)`)
   changes whenever rows are rewritten, even with identical values. `data/identity.py` hashes the VALUES the model reads
   (order_date, sku_id, fc_id, qty, n_orders, prices, shares; never loaded_at) per day and per window; a training run
   stores the identity of its own window in `feature_config_json.data_identity`. Explanations accept the data when the
   fingerprint is unchanged OR the window identity is identical (`SAME_CONTENT`); a changed day inside the window is
   named and nothing is reproduced. A run trained before 1.2.4 gets an identity only by attestation from a backup whose
   fingerprint equals its `data_fingerprint` (`app.cli attest-training-data`; `sync_state training_data_identity:<id>`,
   written once, audit `TRAINING_DATA_ATTESTED`). No copy of the input data is stored per run.
9. **Product names (1.2.4)** are display / search data: `sync_state product_names` = one name per local BIGQUERY SKU
   (plus the SKUs of the newest `avg_demand_daily` day). 1.4.10 order: newest non-empty `product_name` in
   `avg_demand_daily` (copy of today's Avg Demand table) -> latest name in the historical Avg Demand table (60 days,
   only for SKUs still without a name; a read failure is only logged) -> the name stored by the previous refresh ->
   the OPTIONAL `bigquery.product_names_table` (`dim_sku`; empty default = never read; 1.4.9: full id, a stored short
   name still works; key `sku_code`; only when SKUs are still without a name). A SKU with several names in `dim_sku`
   gets none from it. The state also holds `skus_by_source` {avg, hist, stored, dim}. Refreshed after each successful D-1 sync (a failure never fails the sync) or by hand. Never joined into any
   quantity, metric or model input.

## 10. Business data contract vs current implementation

| Requirement | Current implementation | Status |
|---|---|---|
| Grain SKU x FC | `demand_daily` / forecasts per SKU x FC | matches |
| Target = customer order quantity at order creation | Excel/DEMO `order_qty` = ordered quantity, cancellations not subtracted; the user's D0 SQL v1 filters `a.order_status NOT IN ('CANCEL')` | **BigQuery: decided** - the user confirmed (16/10/2026) that the source table already excludes cancelled orders and that no further `order_status` filter is applied; the real table (read 16/10/2026) has no cancelled status. **Still open:** Excel/DEMO targets do not subtract cancellations, so targets differ by source, and the D0 SQL v1 `NOT IN ('CANCEL')` also drops NULL statuses |
| Horizons 7/15/30 default, more configurable | settings default `[7, 15, 30]`; live DB stores `[7, 15]` (user changed) with 30 used through a forecast extension | matches (user choice) |
| History window | 1.1.7: decided by the user - model input from 2026-01-01 to yesterday (`window_start_date`); BigQuery reads from the window; older stored data kept, not used | matches the 1.1.7 decision |
| Walk-forward backtest over 6-12 months | 1.1.7: up to 12 x 30-day folds, shortened to the data; 01/01-15/10/2026 gives 7 folds = 210 days; span reported | matches as far as the data allows (12 months only possible from 2027) |
| Daily and aggregate metrics | WAPE, MAE, bias, MAPE pooled + per fold; backtest points exported | matches |
| Do not replace the current model with a worse candidate | 1.1.7: with a model in use, a candidate is never published automatically; same-fold comparison stored; the user promotes explicitly | matches (safe default until a promotion rule is approved) |
| `.xlsx` imports, each an independent batch | yes; CSV is not accepted | matches |
| BigQuery primary source | implemented, read-only, production disabled until verified | blocked by external setup (OAuth client, IAM) |

## 11. Restructuring assessment (classes A-E)

| Class | Item | Decision in this batch |
|---|---|---|
| A - documentation | this document, data dictionary, timezone table, implicit rules | done |
| B - non-breaking code/validation | deterministic `rowid DESC` tie-break for newest-first queries; read-only `data-check` CLI (13 invariants); isolation test with identical keys; data window; incumbent protection (status REJECTED + reason `PROMOTION_REVIEW_REQUIRED`, so no CHECK-constraint rebuild) | released in 1.1.7 |
| C - additive schema | none required. Candidates considered and **rejected for now**: FK for `forecast_runs.derived_from_run_id` (SQLite cannot add an FK to an existing column without a table rebuild = class D), index on `job_runs(created_at)` (tables are tiny) | none |
| D - transformations | none needed: the live copy passes every invariant (one expected WARN: the first forecast run predates migration 0003 and has no series metadata; it is immutable and stays as is) | none |
| E - destructive / incompatible | none proposed | none |

Data validation on a read-only copy of the live DB (2026-10-15, `python -m app.cli data-check --db <copy>`): integrity
ok, 0 FK violations, 1 ACTIVE DEMO batch, closed batches hold no rows, demand = order lines (38,533 day rows,
1,015,057 units), forecasts complete (3 runs, 4,368 values), model file hash matches, no stuck jobs; WARN as noted above.

## 12. LightGBM chốt (1.3.1, migration 0011, additive)

New tables (nothing is written into them while `daily_forecast.enabled` is false; no existing table changes):
`open_hours_daily`, `aux_source_reads` (append-only), `sku_group` (A / B / C, reports only), `forecast_refresh_runs`
(immutable), `forecast_refresh_values` (never updated; rows deleted only by the log retention), `actual_daily`,
`accuracy_report_runs`, `training_feature_importance`. Columns: [DATA-DICTIONARY.md](DATA-DICTIONARY.md).

Invariants (`data_checks.py`): run / trigger protection present; every refresh value links to a run; `final_qty` integer
>= 0; `target_date` = forecast day + horizon - 1; group codes A / B / C; open hours in [0, 24] or NULL.

The refresh never writes `forecast_runs` / `forecast_values` / `training_runs`. New settings sections:
`daily_forecast` (enabled, trial_mode, rounding_threshold, log_retention_days, openhours_table, seller_code,
report_subdir) and `feature_table` (per-feature rules); new `model` keys `feature_sku_code`, `fallback_enabled`,
`horizon_weight_short`, `horizon_weight_cutoff`, `feature_table` (set by the training only); new `schedule` keys
`refresh_*`, `report_*`. Defaults = 1.2.14 behaviour.

**Retention and growth** (measured 29/10/2026 on a copy of the production DB, 17 161 series, page size 4 096):
- one refresh run with horizon 15 = 257 415 value rows = **21.2 MB**, written in one transaction in 3.1 s;
- a run trimmed to days 1-7 (every run but the latest of the scope) = **9.9 MB**; with
  `daily_forecast.log_retention_days` = 120 the log stays at about **1.2 GB** (values older than the retention are
  deleted after each refresh, run records are kept);
- `actual_daily`: one row per open day x series of the scope, same retention;
- `open_hours_daily` has **no retention** (a stored day is never deleted: it is source data, AGENTS.md section 4);
  about one row per FC x SKU x day of the seller;
- every online backup (before a migration / deploy) grows by the same amount.

**Whole-scope data gaps.** A day on which the scope has no demand row at all is unknown, never 0: it gets no
`actual_daily` row and does not count in the group computation (open days with at least one demand row of the scope).

## 13. SEL2 per-SKU model selection (1.4.0, migration 0012, additive)

* Tables and columns: [DATA-DICTIONARY.md](DATA-DICTIONARY.md) "1.4.0 tables". User guide:
  [HUONG-DAN-NGUON-DU-BAO.md](../03_van_hanh/HUONG-DAN-NGUON-DU-BAO.md).
* Lifecycle: weekly trainings (`candidate_train_runs`, models under `<data>\models\sel2\<origin>\`) -> per forecast
  day D the 6 candidates of D (`candidate_runs` + `candidate_forecasts`, one day per transaction, a re-run replaces the
  day, a day of another scope is refused) -> SEL2 -> one immutable `forecast_refresh_runs` record (`SEL2:`
  config_version) -> a new `export_runs` version (file never overwritten). Retention: candidate days older than 120
  days are deleted; trainings, runs, history, AVG_DEMAND rows and exports are kept.
* Invariants (tested on synthetic data, `backend/tests/test_v140_t9_leak.py`): the candidates and the selection of D
  read only rows < D (rows on and after D, their order and new keys change nothing); a training of origin O reads only
  rows < O (same model files when rows >= O change); the days of one week share the trainings of their origin, each
  with its own cut-off D-1. Open hours of D-2 .. D-1 may be filled by the lag rule (`OPEN_HOURS_LAG`, at most 2 days);
  a filled value is never stored as source data. 1.4.2: the SEL2 `FORECAST_REFRESH` of a BIGQUERY scope reads the open
  hours into `open_hours_daily` up to D-1 before `sel2-day` (the 1.3.1 incremental read, never blocking).
* AVG_DEMAND rows are stored raw per seller; a missing or NULL value is never read as 0. The seller rule
  (`avg_seller_rule`) awaits the owner's approval (PENDING = no value when several sellers).
* Forecast source: a missing config row = AVG_DEMAND; every change writes the config row and a history row in one
  transaction; the history cannot be updated or deleted.
* Emergency switch `sel2_pipeline.enabled = False`: exact 1.3.1 behaviour, nothing written into these tables.
* 1.4.4 (no schema change): the forecast history page reads, from 04/11/2026, the published number of each run date (1.4.5: horizon 1 = target day = the run date; 1.4.4: horizon 2 = run date + 1; of the newest daily Excel of the day) from its sidecar file (section 7), never a number recomputed later; the Daily / Results pages of a run with an Excel use the forecast source configuration as of that file (today's table with the later `forecast_source_config_history` changes undone) and the AVG_DEMAND read + seller rule that file recorded (`export_runs.summary_json.avg`; when the read's rows were replaced by a later read of the same table - `avg_demand_daily` keeps the newest read per day and table - or the export did not record it: the newest read, API flag `AVG_READ_NOT_PINNED`). The pages and the history never write the database; a history request may write a missing / stale sidecar file (one rebuild per export at a time).
* 1.4.4 `actual_daily` in SEL2 mode: the SEL2 `FORECAST_REFRESH` rewrites D-14 .. D-1 of the scope from `demand_daily` (`ml/sel2/jobs.actual_refresh` -> `daily_refresh.refresh_actual_daily`: one transaction, range clipped to the data window, rows of the range deleted and written again, no day outside the range touched). Retention: the 1.3.1 log retention (`apply_retention`) is not run in SEL2 mode, so `actual_daily` is kept without limit there - OWNER TO DECIDE (open point).
* 1.4.5 (no schema change): the daily Excel writes `lightgbm_forecast` rounded at every horizon (below 0.2 -> 0, else rounded up; `raw_value` keeps the original; `forecast_used` unchanged); a new version renames the earlier version files of the day `du_bao_YYYYMMDD_vK_bo.xlsx` (never deleted) and updates their `export_runs.path` in the transaction of the new record (a file open in Excel keeps its name: flag `OLD_VERSION_RENAME_FAILED`); `export_runs.summary_json` gains `fallback` (FALLBACK shares) and `source_build` (open-hours / demand table build times as last recorded by the app).

## 14. Spike cleaning (1.4.8, migration 0013, additive; switch OFF by default)

* Tables and columns: [DATA-DICTIONARY.md](DATA-DICTIONARY.md) "1.4.8 tables". Code: `backend/app/ml/sel2/spike.py`
  (port of the research `flags.flag_lines` logic v3 + `bt17.Excess`; equality tested in
  `backend/tests/test_v148_spike.py`).
* Settings `sel2_pipeline.spike_cleaning` (False) and `spike_e4_n` (4, 1..30). OFF: SEL2 reads nothing of the new
  tables and the forecast numbers are those of 1.4.7 (the fields are part of the SEL2 `config_version` only when ON).
  The nightly job `SPIKE_LINES` (`backend/app/spike_lines.py`, docs/03_van_hanh/SCHEDULER.md) fills the tables in
  either state, so the flags are ready when the switch is turned on.
* Pruning (owner instruction 08/11/2026): `so_lines_cache` is a re-readable working copy of the BigQuery source and is
  pruned every night to its last 210 days (180 days of history + the 30 days of the E4 rule); `spike_flag_lines` and
  `demand_excess_daily` are NEVER pruned. Until a full flag run of the scope has finished (sync_state `spike_flags_full:<scope>`; or `--reflag`): flags of every cached line (a night whose cache load worked but whose flags failed is healed the next night); later nights: the lines
  of D-30 .. D-1 are recomputed (full 180-day history), older stored lines keep their values and only get their next
  purchase day (`next_day`, + `computed_for`) refreshed from the cache.
* Customer ids: `so_lines_cache` and `spike_flag_lines` hold `customer_id` (the source's customer column), so the
  database backups hold them too; they never appear in job results, alerts, logs or reports (only counts and keys).
* BigQuery: one read-only query per night (dry run first, refused above min(5 GB, `maximum_bytes_billed`)); the
  source has no date pruning for it, so each query scans about 3.1 GB (measured 07/11/2026) whatever the day range.
* Line identity (DR1, stated honestly): one cache row = day x FC x SKU x so_code x customer_id with the source rows
  summed. Source rows WITHOUT an order code AND without a customer of one SKU x FC x day therefore form ONE line
  (so_code '' and customer_id ''), the same grouping as the research extract the backtest used
  (reports/don-dot-bien/code/extract.py); such a line is its own unknown customer (never regular, no T1 / T7).
* Writes: the BigQuery rows are staged and grouped in a TEMP table, then the cache days are replaced in
  transactions of 7 days and pruned in their own transaction; flags are written in 7-day transactions (no long
  write lock on the database).
* Lifecycle: SO lines of the BIGQUERY scope (one row = day x FC x SKU x so_code x customer_id, source rows summed) ->
  `so_lines_cache` (working cache of the source, the only table pruned, to its last 210 days) -> flags per line (history
  180 days, every statistic per customer x SKU x FC or per SKU x FC) -> the flagged lines in `spike_flag_lines`
  (training data, never pruned; a run replaces the days it recomputed) -> excess per SKU x FC x day as of a day D
  (lines of days < D only; T7 recomputed with the next purchase seen before D; E4 counted on D-30 .. D-1) ->
  `demand_excess_daily` (derived, latest run only). The cleaned demand = demand - excess, clipped at 0, days < D only;
  the stored `demand_daily` is never changed.
* Invariants: flags and excess only of days before their run / as-of day (CHECK constraints); BIGQUERY scopes only;
  `customer_id` '' = unknown customer (its own customer per order, never merged with a known one); quantity 0 is not a
  purchase (ignored by the flags). `data-check` adds `spike_tables_scope`, `demand_excess_one_run`,
  `demand_excess_within_demand` (WARN), `so_lines_cache_matches_demand` (WARN: per day x SKU x FC of the cache window
  the summed lines differ from `demand_daily`; examples show keys and quantities only).

## 15. Holiday effect (1.4.17, migration 0014, additive; not released)

* Schema 14. Code: `backend/app/holiday/` ([KIEN-TRUC.md](KIEN-TRUC.md), "Hiệu ứng ngày lễ"). From 1.4.17 `ml/sel2/export.py` reads the latest learned run (via `holiday/adjust.py`) and multiplies the factor into `lightgbm_forecast` before rounding when `holiday_effect.enabled` is ON (default ON, owner 19/12/2026); `forecast_used` rules and the data window are unchanged, and with the switch OFF the output is identical to 1.4.16. New
  tables only, no foreign key to an existing table, no existing row or table is changed. Dates are Vietnam calendar days
  (`YYYY-MM-DD`), timestamps are UTC ISO-8601.
* `holiday_calendar` (`id` AUTOINCREMENT, `year`, `holiday_type` free text <= 60 characters, `date_from`, `date_to` inclusive,
  `note` default '', `created_at`, `updated_at`): `UNIQUE (holiday_type, date_from, date_to)`, `CHECK (date_to >= date_from)`.
  Two periods of the same type may not share a day: enforced by the service (`HOLIDAY_OVERLAP`), not by a constraint.
  1.4.18, migration 0015 (schema 15, additive): `anchor_date TEXT NULL` (no default, the seeded rows stay NULL), optional
  anchor day of the period; when set it must lie in `date_from .. date_to` (service `HOLIDAY_ANCHOR_INVALID`, data-check
  `holiday_calendar_anchor`; no constraint). NULL = the behaviour of 1.4.17 (k counted from `date_from`); set = the
  factors are learned and applied with k = day - `anchor_date`, the base period and the excluded days staying on
  `date_from .. date_to`; the days from `date_from` to the day before the anchor are phase PRE (k < 0). Not part of the
  unique key. `calendar_json` of a run and the export pin carry it only when set; `summary_json` of a run records the
  anchor days used per learned type (diagnostics `frame`, only when one was used). A learned type whose anchor days no
  longer match the calendar is not applied until learned again (export pin `relearn_types`). A PUT without the field
  keeps the stored anchor; null / "" clears it. Export pins with a 4th element (anchor) exist only from 1.4.18: 1.4.17
  cannot read them (the page then shows the model's numbers), which matters only if such pins survive a rollback; the
  rollback restores the pre-upgrade backup, which holds none.
  Rollback of 0015 alone, on a COPY only: `ALTER TABLE holiday_calendar DROP COLUMN anchor_date`, then
  `DELETE FROM schema_migrations WHERE version = 15`; 1.4.17 does not open a schema-15 database (restore the pre-upgrade
  backup).
* `holiday_calendar_history` (`id` AUTOINCREMENT, `calendar_id` kept after a DELETE, `action` CREATE / UPDATE / DELETE,
  `old_json`, `new_json`, `actor`, `at`): one row per change, written in the same transaction as the change.
* `holiday_learn_runs` (`run_id` PK, `started_at`, `finished_at` NULL while running, `status`, `scope_key` default
  'BIGQUERY', `params_json`, `summary_json`, `calendar_json` = the calendar rows the run used).
* `holiday_factors` (WITHOUT ROWID; PK `run_id, scope_key, holiday_type, level, fc_id, abc, rel_day`; `factor`,
  `base_units`, `n_series`, `confidence`, `in_window`): the applied factor per holiday type x level (ALL / FC / ABC /
  FC_ABC) x day relative to the holiday; `fc_id` / `abc` are '' for a level without them.
* `holiday_sku_multipliers` (WITHOUT ROWID; PK `run_id, scope_key, holiday_type, fc_id, sku_id, phase`; `phase` CHECK in
  PRE / DURING / POST; `multiplier`, `base_units`, `own_level` 1 = the SKU x FC's own history / 0 = shrunk to its group,
  `abc`).
* `scope_key` = the data source the factors were learned from ('BIGQUERY' by default; sources are never mixed, the
  same rule as for `demand_daily`).
* Seed (inside the migration, `INSERT OR IGNORE`): six calendar rows given by the owner on 19/12/2026 (Tết Dương lịch
  01/01 and Tết Âm lịch of 2025: 27/01-01/02, 2026: 14/02-19/02, 2027: 04/02-09/02; 2027 are the periods to forecast), each
  with one `holiday_calendar_history` CREATE by 'system'. Re-running the migration adds nothing.
* Rollback: the application refuses a database newer than it knows, so after schema 14 version 1.4.16 does NOT open the
  database. Going back to 1.4.16 means restoring the backup taken before the upgrade (as for 0004-0013). On a COPY only,
  the reverse statements are written at the top of `0014_holiday_effect.sql`: `DROP TABLE` of the five tables, then
  `DELETE FROM schema_migrations WHERE version = 14`.
* `history.sqlite` (outside the database; the file list is in section 7): the sales-history cache of the holiday-effect
  learning, `<data>\le-tet\history.sqlite` (+ `-wal`, `-shm`; `paths.holiday_dir()`, `holiday/history.py`). A SEPARATE SQLite file,
  never `app.db` (`open_history` refuses a path named `app.db*` or equal to the live database).
  * Content: the BigQuery aggregate of `connector.fetch_daily_agg` (same filters and exclusions as the D-1 demand), one row per
    order day x FC x SKU, including days before `data_policy.window_start_date` (owner 19/12/2026, only for learning the factors;
    nothing else reads those days). Tables: `daily` (`order_date`, `fc_code`, `sku_code`, `qty`, `n_orders`; PK on the first three),
    `stage_daily` (staging of the load being read, empty between loads), `loads` (one row per load: range, rows, qty,
    estimated bytes, status OK / FAILED / RUNNING / ABANDONED), `meta` (`schema_version` = '1', `last_ok_load_id`).
  * Who writes it: only the manual job `HOLIDAY_LEARN` (button "Lich ngay le" / `POST /api/holiday-effect/learn`; no schedule). The
    file is created by the first run (`open_history` creates the folder, the file and the tables when missing); the job reads from
    BigQuery only the days the OK loads do not cover yet (dry run first, `maximum_bytes_billed` cap, read-only), refuses the load when
    the disk has less than 37 GB free (default) and stops it when the file grows by more than 2 GB (default). A load replaces exactly its day range in one
    transaction; a broken-looking answer (no row, or a total below half of the stored one) is FAILED (`HOLIDAY_HISTORY_EMPTY`) and
    leaves `daily` unchanged.
  * Who reads it: the same job (`read_frame`, `coverage`) to compute the factors, and the status view of the card (`coverage`,
    read-only, empty when the file does not exist). The daily forecast and the Excel export (`holiday/adjust.py`) never open it: they
    use only the learned factors stored in `app.db` (`holiday_learn_runs`, `holiday_factors`, `holiday_sku_multipliers`).
  * Not required: an installation without the file works (no learning run yet = no factor applied, the numbers are unchanged).
    It is a rebuildable cache, not in the database backups and not in the DB comparisons of the install chain; losing it costs only a
    new read from BigQuery at the next `HOLIDAY_LEARN`. Never create or fill it by hand; `DF_HOLIDAY_DIR` moves it, for trials only.
* Status contract of `holiday_learn_runs.status` (1.4.18, no migration: the column is free text; data-check WARN
  `holiday_learn_run_status`): RUNNING (learning under way), CHECKING (automatic run stored, safety gate not done yet),
  DONE, HELD (automatic run that did not pass the gate - a threshold reached keeps the previous run; since 22/12/2026 only the first automatic run after the owner's undo waits for approval, the first learning of the tool is applied by itself),
  UNDONE (a DONE run the owner undid), FAILED, SKIPPED. ONLY the newest DONE run of a scope is ever applied
  (`store.latest_run`); the `holiday_factors` / `holiday_sku_multipliers` rows of a run in any other status are never
  applied and are NEVER deleted (an UNDONE run stays readable for the exports that pinned it: `adjust.from_pin`; a HELD
  run can become DONE through `POST /api/holiday-effect/approve`). Status changes: CHECKING -> DONE / HELD (gate),
  HELD -> DONE (approve), DONE -> UNDONE (undo), RUNNING / CHECKING -> FAILED (error, or a killed process at the next
  start). `summary_json` holds `types`, `ceiling` (automatic ceiling per type), `trigger`, `job`, `gate`, `undo` /
  `approve`; closing a row merges its `job` key, never replaces the document. B-5: `ceiling.applies_to` (AUTO runs
  only) lists the types whose own computed ceiling the run applies (those its gate compared day by day; `[]` until the
  gate ran); every other type uses `ceiling.carried` (the ceiling in use at gate time) or `max_increase`; a ceiling
  without `applies_to` (manual run, or stored before B-5) applies every type. B-6: in mode fixed an AUTO run applies
  no own ceiling (`applies_to` empty) and carries the ceiling stored by the run in use for every type. Data checks (WARN only): unknown status,
  RUNNING / CHECKING older than 1 day, factor rows without their run, DONE run without factor rows.
* Rollback to 1.4.17 (same schema 15): 1.4.17 ignores `summary_json["ceiling"]` and the HELD / UNDONE / CHECKING rows
  (it applies the newest DONE run), so the ceiling goes back to the fixed `holiday_effect.max_increase` and the unknown
  settings keys are ignored; nothing has to be converted.
