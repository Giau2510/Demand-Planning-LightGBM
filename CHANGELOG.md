# Changelog

Versions of the portable package `DemandForecast-<version>-win64-portable.zip`. Details and evidence for each version
are in the report named in brackets (folder `reports/`). "Changed defaults" lists settings whose code default changed:
they take effect without any data change for every section/key that was never saved (see
[docs/data/DATA-MODEL.md](docs/data/DATA-MODEL.md) section 9).

## 1.4.20 (not released, not installed)

Branch `feature/1420` from the 1.4.19 commit; the version files are set to 1.4.20. Lint is not configured.

* Holiday learning gate, base check (task 1420-1; backend in `backend\app\holiday`, page `HolidayAutoBlocks.tsx`): the
  gate item `du_lieu_day_du` now means only "days / rows missing" (still hard, never approved by hand); the base-check
  warning (`base_check_warning`) is a new item `nen_on_dinh` that the owner may approve by hand after reading the numbers
  of each holiday type and year (largest gap to the base and its day, base level, 27-day trend, gap left after removing
  level and trend, threshold). The held-run warning and the approval box show one plain sentence per year and one
  explanation: the 10 % threshold was set by Claude Code on 19/12/2026 and not measured from data, and a measurement of
  24/12/2026 showed the check also fires in windows without a holiday (median 0.42 in ln, about 34-52 %), so it almost always fires and a
  person has to read the numbers and decide. A first learning (no run in use) also shows its day changes against x1.0 next
  to the base check, for reference only. The approve button stays off while days or rows are missing and while the tool will
  learn the run again by itself (`gate.recheck`; the backend refuses both). The gaps are stored as |ln f| and shown as an
  approximate % range (both directions), the level as "actual x % above / below the base"; a missing or non-finite number
  is a neutral sentence, never "- %" or NaN. A record stored before 1.4.20 (no `gate_version`) held on `du_lieu_day_du`
  shows its own label ("days not loaded or the base check, then one item"). The explanation says the evidence that a high
  base makes the factors worse rests on only 2 comparisons, so no automatic rule is implied. A record without the numbers
  shows one sentence; text keys `hl.st.HELD`, `hl.st.UNDONE`, `hl.st.CHECKING` added. The gate also stores
  `recheck_items` (failed items that time fixes, e.g. the total not compared yet): approval is refused while any is left,
  even beside another approvable failure, and the page receives `recheck` / `recheck_items` and keeps the button off;
  such a HELD run is no longer the reference (learned again later) only when every hard failure of it is one of those
  items (none, or days missing), beside another hard failure it stays the reference as in 1.4.19.
* Behaviour to know before asking the tech to install: because the base check almost always warns, the FIRST learning on
  a new PC (tool of the tech included) is HELD and does not apply by itself. This is not new in 1.4.20: since 1.4.18 a
  base warning already failed the gate item `du_lieu_day_du` (see 1.4.19: "no run passes: du_lieu_day_du still holds runs
  with base-check warnings"), so the decision A2 of 22/12/2026 ("the first learning is applied by itself") was already
  not met in practice, and such a run could not be approved by hand. What 1.4.20 changes: the run is held under its own
  item `nen_on_dinh` and the owner CAN approve it by hand after reading the numbers (and a new learning judges days
  missing and the base separately). No switch, no migration; forecast numbers do not change until the owner approves a
  held run.
* Effect right after the install (found by review): a HELD record of 1.4.19 whose `du_lieu_day_du` failed beside a base
  warning (the production run of 24/12/2026 is one) is no longer the reference run, so the next scheduler check may start
  ONE new automatic learning job while a holiday is near (it goes through the RAM gate; its gate is the 1.4.20 one, so it
  is applied by itself only if every item passes, otherwise HELD for the owner). That legacy rule cannot loop: every new
  record carries `gate_version` (a new HELD record is skipped again only under `recheck` / `recheck_items` above).
  Measured on a read-only subset copy of the production database (24/12/2026): with the 1.4.19 code the reference is the
  HELD run of 24/12 and nothing is due; with the 1.4.20 code the reference becomes the manual run of 21/12 (ceiling 1.9)
  and Tet Duong lich is due once (reason `TRAN_CHUA_TINH`, the ceiling is not computed by the tool). A run held only for
  `recheck_items` is learned again on each later day (once a day, RAM gate) until its cause is gone.
* Rollback to 1.4.19 (`rollback-version.ps1 -To 1.4.19`, no migration): the extra keys of 1.4.20 in the stored gate
  records are ignored there; a HELD run that 1.4.20 skipped as reference (legacy or with `recheck_items`) may become
  the reference again, and 1.4.19 may then let the owner approve a run that 1.4.20 would refuse. 1.4.19 does not know
  `nen_on_dinh`: it treats it as a hard item (approve fails closed).

## 1.4.19 (not released, not installed)

Branch `feature/1419` from the 1.4.18 commit; no version file is changed yet. Lint is not configured.

* Cleaner keep list (`scripts\ops\don_dep_dinh_ky.ps1`, `docs\quy-tac\keep_list.txt`): a line `keep_list_format:2` (not
  an entry) lets the lines after it start with `%LOCALAPPDATA%\` or `%USERPROFILE%\`, read from the environment of the
  run (full path with a drive, no `*` `?`); any other variable, an empty or unexpanded one, or `%` before the format
  line is a bad line (fail-closed: nothing deleted, exit 1). The three lines of the keep list that named the Windows
  account now start with `%LOCALAPPDATA%\` and keep the same folders on the owner's PC. A cleaner older than 1.4.19
  (the installed 1.4.18 copy run by `don_dep_current.ps1`) rejects the format line and so deletes nothing until 1.4.19
  is installed. A list without `%` and without the format line behaves as before.
* Cleaner tmp folder (`scripts\ops\don_dep_dinh_ky.ps1`): no fixed default `-TmpRoot D:\Buymed\tmp` any more. The
  folder is `-TmpRoot`, else env `DF_OPS_TMP`, else key `"tmp"` of `scripts\ops\ops_config.json` (full path); none ->
  the default run skips the tmp group (one line, exit unchanged) and `-Groups tmp` / `-TmpKeep` are refused (exit 2);
  report `tmp_root_source`. A UNC share root (`\\server\share`) is refused like a drive root and a path with invalid
  characters is refused (exit 2), whatever the source. Same folder = same PLAN_HASH as before. On the owner's PC the
  tmp group deletes nothing until the owner creates `scripts\ops\ops_config.json` with `{"tmp": "D:\\Buymed\\tmp"}` (or
  adds `-TmpRoot`); the release does not create it.
* Holiday learning page (`HolidayAutoBlocks.tsx`, UI only; the check `he_so_ve_0` itself is in `backend\app\holiday`):
  the held-run warning and the approval box list the entries that fell from above 0 to exactly 0 (type, kind, day,
  before -> after; the first 5 and "and N more" from `zero_items_total`; a record stored before 1.4.19 shows nothing);
  `he_so_ve_0` is a soft check (the owner may approve it by hand); a manual run with `zero_warning` gets one yellow line
  in the runs table (it stays applied). New alert text `HOLIDAY_LEARN_ZERO_FACTOR` (vi + en) in `messages.py`.
* Holiday automatic learning, new gate item `he_so_ve_0` (`backend\app\holiday\auto.py`, owner rule 22/12/2026): a
  group factor / SKU multiplier, or a (holiday type, day) total, that is above 0 in the run in use and exactly 0 in the
  new run HOLDS the run (the run in use stays applied, alert `HOLIDAY_LEARN_HELD`); > 0 -> > 0 and 0 -> 0 pass; a key
  absent from the run in use counts as x1.0. With no run in use (first learning) a 0 passes only when the actual of
  that type at that day was <= 0.01 of its base in every learned year (`summary_json["actual_by_year"]`, written for
  AUTOMATIC runs only; a missing type / year / day holds). The 0.01 (= `learn.LOG_FLOOR`) is a NEW threshold waiting
  for the owner's confirmation. The owner may approve the item by hand; the gate keeps `zero_items` (day totals first,
  at most 50) and `zero_items_total`. A MANUAL run passes no gate as before: only `summary_json["zero_warning"]` and
  one WARNING alert `HOLIDAY_LEARN_ZERO_FACTOR`, it stays DONE. No migration, no new setting (an item of the gate of
  `holiday_effect.auto_learn_enabled`). 1419-4b (owner decision 23/12/2026; 0.01 and the threshold 2 are numbers
  chosen by the owner, NOT measured or backtested): a GROUP factor at or below 0.01 (`ZERO_FACTOR_MAX` =
  `learn.LOG_FLOOR`, the learner's floor; SKU multipliers stay at exactly 0) counts as "to 0" (> 0.01 -> <= 0.01 holds,
  <= 0.01 -> <= 0.01 passes); and a ROW level, in the same streamed pass over the daily Excel: a model row SKU x FC x
  target day inside a holiday window whose number in use (roundup(raw_value x factor in use), x1.0 with no run in use,
  the forecast_used rounding) is >= 2 and whose new number is exactly 0 holds the run (entries `dong` in `zero_items`,
  `zero_items_total` counts every held row); rows 1 -> 0 and 0 -> up are only counted (`gate.zero_rows`, per holiday
  type, shown as information). A target day beyond the file has no row and is not checked at the row level (only its
  day-total estimate); a manual run has no Excel, so no row level (its `zero_warning` stays the factor level); a first
  learning exempts the rows of a day whose actual was ~0, as at the other levels; the number of exempt rows is named
  in the item text and on the information line of the held-run block. The group threshold <= 0.01 also applies to the
  warning shown after a MANUAL learn (`manual_zero_warning`; it never changes the run status).
* Holiday automatic learning, gate item `file_excel` (`backend\app\holiday\auto.py` `_newest_excel`, bug fix 1419-6):
  the gate now finds the daily Excel by its path RELATIVE to the data folder, as `export_runs.path` is stored (resolved
  against the data folder like `data-check` does, never the working directory; a RELATIVE path with `..` or resolving
  outside the data folder is skipped; an absolute stored path is read as is). Before, every automatic learn was held at
  `file_excel` ("chua co file Excel hang ngay nao") although the file existed. The fix itself writes nothing and
  changes no setting or migration, but it lets the rest of the gate run in production for the first time (day / row
  totals scan of the Excel, a temporary workbook in holiday_dir\gate, the 37 GiB free-space floor): an automatic run
  that passes EVERY item then becomes DONE and is the run in use, so its factors change lightgbm_forecast and
  forecast_used (the behaviour approved on 22/12/2026 with auto_learn_enabled). Today no run passes: `du_lieu_day_du`
  still holds runs with base-check warnings (Tet Duong 0.21-0.28, Tet Am 0.31-0.53 against 0.10).

## 1.4.18 (not released, not installed: code and documents for the tech compatibility table)

Branch `feature/1418` from the 1.4.17 commit; no version file is changed yet. Schema 15 (migration
`0015_holiday_anchor.sql`, one nullable column, additive). Lint is not configured.
Every behaviour below is unchanged by default except the old-path window start (second bullet).

* New key `schedule.ops_blocked_windows` (Advanced settings; description and warning in both languages): the time windows
  in which the heavy-work buttons, the data-write buttons and catch-up retries must not start, written
  `HH:MM-HH:MM,HH:MM-HH:MM` (Vietnam time, at most 6, a window may pass midnight). The default is exactly the two windows
  that were fixed in the code before, `23:45-00:15,00:45-03:45`; empty = no button is blocked by the time of day
  (`BLOCKED_WINDOWS_INVALID` for a malformed value). See [docs/NUT-MOI-1416.md](docs/NUT-MOI-1416.md).
* The OLD LightGBM path (training, the daily refresh panel, the feature preview and the data-quality report) starts its
  model input at `max(window start, sel2_pipeline.open_hours_known_from)` (default 2025-01-07; empty = no clamp), the rule
  the SEL2 path has had since 1.4.17, for the BIGQUERY source only. A window that starts BEFORE 07/01/2025 now changes
  its input (the source's NULL / 0 open hours of 12/2024 - 06/01/2025 are no value, no error, one INFO line); a window that
  starts on or after the date, another source, or the setting empty gives the same input as before. Stored data is not
  touched. End-to-end tests from the D-1 load path: `backend/tests/test_v1418_open_hours_load_e2e.py`.
* Documents no longer name the developer's machine, Windows account or drive (machine name, Windows account name, fixed drive path),
  EXCEPT the cleaner's keep list `docs\quy-tac\keep_list.txt` (5 lines; left as is because the cleaner reads it and its
  hash is approved; owner decision pending) and the GitHub repository address in `GITHUB_WORKFLOW.md` /
  `PHAT-TRIEN-QA-PHAT-HANH.md`; DATA-MODEL section 15 describes `history.sqlite` (holiday-effect history cache, a separate file).
* Backtest scripts (`scripts/le/`): optional environment variable `BT_NO_NEW_UNIT_AFTER` ("YYYY-MM-DD HH:MM", Vietnam
  time) stops a run from starting a new unit after that moment (finished units are kept; a later run continues).
* Holiday calendar: optional anchor day `anchor_date` per row (owner decision Q5, 21/12/2026; migration 0015, column
  `holiday_calendar.anchor_date TEXT NULL`, the seeded rows stay empty, no value is filled in). EMPTY = 1.4.17 exactly:
  the days relative to the holiday are counted from `date_from` (same factors, same Excel numbers, same pin and
  `calendar_hash`, same `calendar_json`). When set (`date_from <= anchor_date <= date_to`, else `HOLIDAY_ANCHOR_INVALID`
  422), learning (`holiday/learn.reanchor`, each year at its own shift) and applying (`holiday/adjust.py`,
  `store.calendar_tuples(..., anchored=True)`) use k = day - anchor_date; the base period and the excluded days stay on
  `date_from .. date_to`; the days between `date_from` and the anchor are in phase PRE (k < 0). API
  `POST/PUT /api/holiday-calendar` take `anchor_date` (optional; a PUT without the field KEEPS the stored anchor, an
  explicit null or "" clears it), the list and the change history carry it (null when empty). A learning run records
  the anchor days it used (`summary_json` diagnostics `frame`, only when one was used; `calendar_json` rows). A learned
  type whose anchor days no longer match the calendar (anchor set after learning, cleared, moved, or rows with and
  without anchor mixed) is NOT applied (factor 1, `ngoai_khung`) until it is learned again; the export pin lists it
  under `relearn_types` and a warning is logged; the export does not fail. The pin of an export gets a 4th element only
  for a row with an anchor; old pins and old calendar CSV files (without the column) are still read. New data-check
  `holiday_calendar_anchor` (a real day within the period; '' counts as empty). The parallel workbook
  (`holiday/parallel_export.py`) and `scripts/le/daily_ab_snapshot.py` count k from the anchor as the app does;
  `scripts/le/bt_score_ab.py` and `scripts/le/validate.py` still learn and apply from `date_from` only: block them (do
  not run them) on a calendar with anchor days. No UI yet (separate task). Tests: `backend/tests/test_holiday_anchor.py`.
* Holiday factor: AUTOMATIC ceiling, AUTOMATIC learning, safety gate, history + undo, forced re-read (owner requests
  A1 / A2 / Q7, 21/12/2026; backend only, no UI yet; no migration: `holiday_learn_runs.status` is free text).
  - Ceiling (`holiday/ceiling.py`): after EVERY learning run the ceiling of the increasing part is computed per type
    (Q85 of the learned factors > 1 over every SKU x FC x day of the window; 1 year: 1 + 0.8 x (Q85 - 1), 2+ years: Q85;
    clamped to [1.5, `max_increase_hard`]) and stored in `summary_json["ceiling"]` with its reason. New keys
    `holiday_effect.max_increase_mode` (`auto` default / `fixed` = 1.4.17) and `max_increase_hard` (2.0). A run stored by
    1.4.17 has no ceiling: `max_increase` is used (same numbers). The export pin gets `max_increase_by_type` only when a
    computed ceiling is used. Reduction exponent and forecast_used rule unchanged.
  - Automatic learning (`holiday/auto.py`, scheduler action, see SCHEDULER.md): keys `auto_learn_enabled` (ON),
    `auto_learn_days_before` (31, 1..120). A holiday type with no past period gets factor 1.0, flagged in
    `GET /api/holiday-effect/status` (`auto.upcoming[].factor_note = "x1.0"`).
  - Safety gate of an automatic run (stored CHECKING, then DONE or HELD): learned window, frame matches the calendar,
    factors finite >= 0, the newest daily Excel exists, the 9 KIEM_CHUNG rows of the parallel workbook on it, 0 rows
    changed outside a window, 20-day total of forecast_used (recomputed from raw_value with the factors as used) within
    `auto_learn_max_total_change_pct` (5 %) of the run in use. HELD keeps the previous DONE run and writes alert
    `HOLIDAY_LEARN_HELD`. A manual run is DONE at once as before (its ceiling is computed too).
  - `GET /api/holiday-effect/runs`, `POST /api/holiday-effect/undo` (newest DONE -> UNDONE; `HOLIDAY_UNDO_NOTHING` 409).
  - Q7: `POST /api/holiday-effect/learn {force_reload: true | [[from, to], ...]}` re-reads days the history cache has
    (dry runs first, at most 4 GiB estimated per run `HOLIDAY_LEARN_BUDGET`, disk floor 37 GB, replaced in one transaction
    only when the answer passes the row / quantity check). There is no holiday CLI, so no CLI flag. The automatic learning
    never forces a re-read (a BigQuery change cannot be seen from the loads table).
  - Tests: `backend/tests/test_holiday_ceiling.py`, `backend/tests/test_holiday_auto.py`.
  - Fix round B-2 (advice LE22-B-ADV-1, "auto-learn safety gate", see SCHEDULER.md): K1 the total change is compared
    over the target days inside a holiday window (+- 2 days; item `tong_ngay_le`, was `tong_20_ngay` over the first 20
    days); no such day = NOT CHECKED -> HELD, learned again on a later day. K2 the Excel must be at most 3 days old with
    DU_BAO rows; new mandatory `lam_tron_file` (rows with a factor in the file: forecast_used = roundup(raw x he_so_le))
    and `he_so_file_bang_lan_dang_dung` (mandatory when the file pins the run in use). K3 `du_lieu_day_du` (no missing
    day, no base warning); an AUTO learning reads only up to the last day the D-1 load synced. K4 the scheduler starts
    the automatic learning only after today's Excel exists, never next to D-1 / SEL2 / Excel / heavy jobs, never within
    4 hours of the night slot (earliest of the D-1 poll start and the blocked windows, from the settings); a learning
    under way (live job) is never closed FAILED by another start; a run's status changes only CHECKING -> DONE / HELD
    and HELD -> DONE. K5 an AUTO run stops FAILED `HOLIDAY_RAM_LOW` between seasons below 2560 MB free RAM; the FIRST
    automatic learning is HELD `cho_duyet` until `POST /api/holiday-effect/approve`; the only DONE run can be undone
    (no run in use: every factor 1.0). (a) `GET /api/holiday-effect/status` `auto.relearn_types` / `relearn_warning`
    for types whose anchor days changed (applied as x1.0), and the due rule learns them again (NEO_DOI). HELD writes the
    alert `HOLIDAY_LEARN_HELD` and the status flags; the app has no phone / Windows notification of its own. Manual runs
    are unchanged (no gate, no RAM stop, data to yesterday). Tests: `backend/tests/test_holiday_auto_gate2.py`.
  - Fix round B-3 (reviewer LE22-B-REV-1): the night-slot rule never blocks a whole day (less than 4 hours to the next
    night slot = looked at again 30 minutes later; a late D-1 poll such as 05:00 is fine a few hours later). K3 counts as
    missing only days NOT covered by an OK load of the history cache; a loaded day without any row (every warehouse
    closed at Tet) is not missing (`n_days_no_rows`, information); a run without the count fails the gate (fail-closed).
    A gate error (disk below 37 GB, unreadable workbook) is HELD with `recheck` (learned again later). New due reason
    `TRAN_CHUA_TINH`: in mode auto a reference run without a computed ceiling (learned by 1.4.17) is learned once more so
    the coming holiday (Tet 2027) gets its automatic ceiling; that run goes through the gate like any automatic run and,
    compared with the 1.5 ceiling in use, MAY be HELD (> 5 %) for the owner to approve; never repeated once a run has a
    ceiling. The 4 GiB budget counts the force_reload ranges only; the usual missing-days load stays one query bounded by
    its own dry run and the app's per-query cap (`maximum_bytes_billed`). Description of
    `auto_learn_max_total_change_pct` corrected (holiday days +-2, first automatic learning waits for approval). Tests:
    `backend/tests/test_holiday_auto_gate4.py`.
  - Fix round B-4 (data-reviewer LE22-B-DREV-1): missing days are counted up to the end of each season (a period that
    just became past whose last observed day is not loaded yet -> HELD, learned again later). `approve` refuses
    (`HOLIDAY_APPROVE_REFUSED`) a run that failed a hard item; only `cho_duyet`, `tong_ngay_le` and
    `he_so_file_bang_lan_dang_dung` can be overridden. The first automatic learning after an undo waits for approval as
    well. Closing a run (FAILED / SKIPPED) merges its `job` key into `summary_json` (types / ceiling kept). New data
    checks (WARN only) on `holiday_learn_runs` / factor rows; status contract in DATA-MODEL section 15.
  - Operating notes: exporting again a forecast_date that was already exported, after a new automatic learning became
    DONE, uses the NEW factors (as a manual learning did in 1.4.17; the earlier file keeps its pin). A manual learning
    with force_reload has its own 4 GiB budget per run; there is no cumulative cap over several runs.
  - Fix round B-5 (advisor LE22-B-ADV-2: a Tet peak day could rise ~27 % while the holiday total stayed under 5 %): new
    gate item `doi_lon_nhat_ngay` compares the day total per holiday type and per day (window +-2; days beyond the
    Excel estimated from the file's base forecast x the factors) against the new setting
    `holiday_effect.auto_learn_max_day_change_pct` (default 15); not checkable -> HELD and learned again; only a failure
    on the threshold can be approved. New item `cho_duyet_tran`: an automatic run that changes the ceiling in use of a
    type is HELD once for approval (old -> new ceiling per type recorded). An automatic run applies its new ceiling only
    to the types its gate compared (`ceiling.applies_to`; the others keep the ceiling in use, `carried`), and
    TRAN_CHUA_TINH is due per type. `GET /runs` / status show the total and largest day change, the ceiling change and
    the forecast date of the Excel compared. Tests: `backend/tests/test_holiday_auto_gate6.py`.
  - Fix round B-6 (reviewer LE22-FINAL-REV-1): a day whose total in use is 0 and the new one above 0 is an unbounded
    change, counted above the threshold (approvable, never a stuck reference). `approve` refuses
    (`HOLIDAY_APPROVE_STALE`) when the run in use is no longer the one the gate compared with (e.g. undone since). The
    gate view adds `day_methods`, `unchecked_days` (days without a change % and why) and `prev_run_id`. In mode fixed no
    own ceiling is applied and every type carries the ceiling stored by the run in use (a later switch to auto never
    drops a type to max_increase without a gate). Switched-off types (`disabled_types`) are neither compared nor held.
    Tests: `backend/tests/test_holiday_auto_gate8.py`.
  - 22/12/2026: the automatic learning is never planned while D-0 is paused for maintenance (`d0_pause.is_paused`, `jobs/scheduler.py::_plan_holiday_auto`; looked at again after HOLIDAY_AUTO_RECHECK): the first learning of a fresh install cannot start inside the install chain.
  - Owner decision 22/12/2026 (round A2, replaces the approval rules of rounds B-2 / B-4 / B-5 above; the risk "applied
    without waiting for approval" was accepted by the owner in writing): (a) NO approval gate for the first automatic
    learning ("lan tu hoc dau tien luon HELD") nor for a ceiling change (the item `cho_duyet_tran` is removed): a run
    that passes every other item is DONE and applied by itself (`gate.auto_applied`, `gate.at`,
    `gate.ceiling_changed_types`, status `auto.auto_applied_run`); a threshold reached keeps the factors of the previous
    run (HELD), shows a warning in the card with "x % against the threshold y %" and the alert `HOLIDAY_LEARN_HELD`;
    approving a held run by hand stays possible but optional (`awaiting_approval`). The hard ceiling (setting, default
    2.0) still bounds the ceiling. (b) The wait for approval stays ONLY for the first learning after the owner pressed
    Undo (`cho_duyet`, "sau-hoan-tac"). Card "Lich ngay le": line "applied by itself at <time>" with the ceiling that
    changed (old -> new) and a note that the next learning after an undo waits; texts of the settings, the history and
    the held warning say "learns N days before a holiday and applies by itself when the safety check passes; a threshold
    reached keeps the old factors and warns". Tests: backend `test_holiday_auto*.py`, frontend
    `src/v1418-holiday-auto.test.tsx`.

## Unreleased / 1.4.17 (holiday effect: calendar, factor learning, parallel Excel - not released, not installed)

Owner 19/12/2026 (progress `reports/le-tet/TIEN_DO_20261219.md`; branch `feature/le-tet-20261219`, from tag v1.4.16).
The version number is the planned one: NO version file is changed yet (`__version__` stays 1.4.16). Schema 14 (migration
`0014_holiday_effect.sql`, additive, section "Holiday effect" of [docs/02_kien_truc_du_lieu/DATA-MODEL.md](docs/02_kien_truc_du_lieu/DATA-MODEL.md)).
The holiday factor IS applied to the official numbers from this version (owner 19/12/2026, switch ON by default; see the
entry "Holiday factor in the official numbers" below; with the switch OFF, or without a stored learning run, the numbers
are those of 1.4.16 cell for cell). The learning job and the calendar themselves change no forecast number. Lint is not
configured.

* Calendar of holiday periods (card "Lich ngay le" in "Cau hinh du bao"; `GET/POST/PUT/DELETE /api/holiday-calendar`,
  `GET /api/holiday-calendar/history`): one row = year, free-text type, first and last Vietnam day, note; every change
  needs `confirm=true` and writes one history row in the same transaction. The migration seeds six periods given by the
  owner on 19/12/2026 (Tet Duong lich and Tet Am lich of 2025, 2026 and 2027).
* Learning job `HOLIDAY_LEARN` (`app/holiday/job.py`, `POST /api/holiday-effect/learn`, `GET /api/holiday-effect/status`,
  `GET /api/holiday-effect/factors`): started ONLY by hand (button; no schedule, never retried), heavy (one heavy job at
  a time, behind `heavy_guard`: lock files, production windows 23:45-00:15 and 00:45-03:45, free RAM / commit), at most
  ONE BigQuery query per run, with a dry run first. It learns, from the PAST periods of the calendar, factors per holiday
  type x day relative to the holiday (levels ALL / FC / ABC / FC x ABC) and a multiplier per SKU x FC and phase
  (before / during / after), the SKU's own where it has enough history, else shrunk to its group. The result is stored
  in `holiday_learn_runs`, `holiday_factors`, `holiday_sku_multipliers`; it is applied nowhere by the job.
* History cache `<data>\le-tet\history.sqlite` (`app/holiday/history.py`): the BigQuery aggregate per day x FC x SKU (the
  configured history SQL, wrapped as one grouped read by `bq/connector.fetch_daily_agg`: dry run first, refused above the
  byte cap, no DML / DDL; no new SQL setting, no new table name in the code). It is a cache
  that the job can rebuild from the source, kept outside `app.db`; a second run of the same season reads nothing, a new
  holiday reads only the new days. A broken-looking answer (no row, or below half of the stored total of the same days)
  never replaces stored days (`HOLIDAY_HISTORY_EMPTY`).
* Parallel Excel "ban co he so le" (`scripts/le/parallel_export.py`, `app/holiday/parallel_export.py`): a SEPARATE path,
  not part of the nightly chain and not part of `ml/sel2/export.py`. It reads an official daily file read-only and writes
  a NEW file elsewhere (refuses the official export folders): the official columns unchanged, plus `he_so_le`,
  `forecast_used_le`, `chenh_le`, `k`, `trong_khung`, `loai_le`, `ly_do_le`, and the sheets `TONG_HOP_NGAY`,
  `GIAI_THICH_HE_SO`, `KIEM_CHUNG`. Only rows of the model (LIGHTGBM, with `raw_value`, no out-of-scope / fallback
  reason other than `DUNG_SO_LAN_CHAY_TRUOC`) inside a holiday window change: `raw_value` x factor, rounded like
  `forecast_used`. Out-of-scope codes stay 0; every other row keeps the official `forecast_used`.
* Approvals (owner 19/12/2026, only for the holiday factors): (1) holiday factors per group / warehouse, with the SKU's own
  multiplier shrunk to the group when the SKU has little history (exception to the per-SKU x warehouse rule, section 13
  of the project rules); (2) reading BigQuery days BEFORE `data_policy.window_start_date` (2025) to learn them (section
  4 of the rules). The data window stays 01/01/2026; 2025 never enters the SEL2 training, the weekly learning or the
  official numbers.
* Known limits: the factors are learned on demand that is NOT cleaned of spike orders; the out-of-sample check compares
  with a simple baseline (same-weekday median before the holiday), NOT with LightGBM; each holiday type has few
  observations (a few years), so a type seen once is marked as such (`THAP_1_NAM`) and a factor that does not repeat is not
  applied (`KHONG_LAP_LAI`).
* Release and rollback (NOT done): a release needs free space on drive D (the upgrade gate is 3 x DB + 2 x package) and the
  owner's approval. After schema 14, version 1.4.16 cannot open the database (it refuses a newer schema): going back
  means restoring the backup taken before the upgrade, or, on a copy only, the reverse statements written in
  `0014_holiday_effect.sql` (drop the five `holiday_*` tables, delete `schema_migrations` version 14).
* Switch `sel2_pipeline.horizon_days` (20 default, or 31; "Cach A", NO new model, NO migration; shown by itself on the
  advanced settings screen as a choice box, level PURCHASE): 31 adds horizon 21..31 to the daily Excel and to the forecast
  pages by the SAME weekly rule as days 8..20 (`cach_tinh = UOC_TINH_THEO_TUAN`, template = the row of horizon
  (h - 1) % 7 + 1, `forecast_used` by the unchanged `derive_used`); days 1..20 stay cell by cell; days 21..31 only repeat the
  first week and their accuracy is NOT measured. At 20 (default) the file, TOM_TAT and pages are exactly the 1.4.16 ones.
  A warehouse with more than 33,825 SKU x FC makes the WHOLE file fall back to 20 days (sheet limit 1,048,575 rows; file
  flag `HORIZON_31_TO_20_ROW_LIMIT`, log warning from 32,500 per warehouse). Tests `test_v1417_horizon31*.py`,
  `v1417-horizon31.test.tsx`. `scripts/ops/excel20.py` (old ops script) is unchanged and stays 20 days.
* Holiday factor in the official numbers (owner 19/12/2026; `app/holiday/adjust.py`, `ml/sel2/export.py`
  `apply_holiday` / `_rows20`, `api/sel2_view.py`; NO new migration, 0014 stays the only one). New section
  `holiday_effect` on the advanced settings screen (level PURCHASE, Vietnamese + English texts, changed without editing a
  file): `holiday_effect.enabled` (default ON), `holiday_effect.reduction_strength` (0..1, default 0.25) and
  `holiday_effect.max_increase` (1..5, default 1.5). A learned factor f is USED as `f ** reduction_strength` when f < 1 and
  as `min(f, max_increase)` when f >= 1 (1 = the learned factor as it is / no increase; 0 = no reduction). For every row of
  the model (LIGHTGBM, `fallback_reason` empty or `DUNG_SO_LAN_CHAY_TRUOC`, `raw_value` a number) whose TARGET day lies in
  the window of a learned holiday: `lightgbm_forecast` = `forecast_used` = round-up of `raw_value` x factor used (the
  multiplication is on the original number, then the unchanged rounding rule: below 0.2 -> 0, else rounded up), at every
  horizon (days 1-7 SEL2, days >= 8 weekly estimate, also with `horizon_days` = 31). Avg rows, out-of-scope rows (0),
  STALE / no-number rows and days outside every window are not changed; `raw_value` stays the model's original number; the
  rule of `forecast_used` is unchanged. Only while ON and with a stored learning run: six columns at the end of every
  DU_BAO_* sheet (`he_so_le` = used, `he_so_hoc` = learned, `loai_le`, `k`, `ly_do_le`, `so_goc_truoc_he_so`), the flag
  `HE_SO_LE` on every row whose number changed, `TOM_TAT` lines `holiday_*`, and the block `holiday` (`on`, `learn_run_id`,
  `calendar_hash`, calendar rows, `today`, `strength`, `max_increase`, `n_rows_changed`) in `export_runs.summary_json`;
  the forecast pages rebuild the same numbers from that block, so page = Excel even after a later change of the settings
  (a run without an Excel follows the settings). The sheet `GIAI_THICH` explains the model's number BEFORE the factor.
  The accuracy report (`accuracy_report.py`, KPI) and the per-run Excel `/api/daily-forecast/export.xlsx` still read the
  original model numbers (`forecast_refresh_values`): the KPI measures the model, not the factor. A failure to load the
  factors writes the file without them and flags it `HOLIDAY_LOAD_FAILED`; since the review the table of every target day
  (d .. d+h-1) is built inside that same guard before the workbook is written, so a failing look-up can no longer lose the
  file (the pages do the same: the model's numbers). Which learning run is used: the NEWEST DONE run of the scope is used
  automatically while the switch is ON (no promotion step) and is pinned in `summary_json.holiday`, so a later learning run
  changes only the files written after it. The temporary file of the first start (`write_temp_export`, `*_TAM.xlsx`) does NOT
  apply the factors. A page of a run takes the pin of the Excel of the run's own forecast day (a STALE file of the next day
  that carries the same `refresh_run_id` is not used). The texts of the card "Lich ngay le" and the answers of
  `/api/holiday-effect/learn` and `/status` no longer say that nothing is applied: `applied_to_forecast` is the real value
  of `holiday_effect.enabled`.
  **How to turn it off:** Advanced settings > "Hệ số ngày lễ" > `holiday_effect.enabled` = off (or set
  `max_increase` = 1 and `reduction_strength` = 0 for factors of exactly 1). Tests `test_v1417_holiday_official.py`.
* Per-type switch of the holiday factor: new setting `holiday_effect.disabled_types` (text, holiday type names exactly as in
  the holiday calendar separated by commas, e.g. `Tết Dương lịch`; default empty = every learned type is applied; compared
  without regard to case; level PURCHASE, shown on the advanced settings screen). The days of a disabled type get factor 1
  (the model's number, `ly_do_le` = `loai_tat`, no `HE_SO_LE` flag, `he_so_hoc` still shown); the other types are applied as
  before. Pinned in `summary_json.holiday.disabled_types` and `TOM_TAT` line `holiday_disabled_types` (only when something is
  disabled; empty = files and pins exactly as before). Tests in `test_v1417_holiday_official.py`.
* Open hours 0 of the source before 2025-01-07 are no longer learned as "closed all day": new setting
  `sel2_pipeline.open_hours_known_from` (YYYY-MM-DD, default `2025-01-07`, empty = off; level PURCHASE, advanced settings
  screen). The BigQuery source writes `total_open_hours` = 0 (not NULL) where it has no value (every line of 01/12/2024 -
  05/01/2025, ~92 % of 06/01/2025; from 07/01/2025 only 0.1 - 1 % are real closed days). Such a 0 has status OK, so nothing
  stopped it. The SEL2 data window is now `max(data_policy.window_start_date, open_hours_known_from)` (`data.load_inputs`,
  the training-ready check `jobs.open_hours_ready`, the open-hours read floor and `openhours_backfill` default start;
  `data_window` with `OPEN_HOURS_COVERAGE` no longer lets `coverage_start` go back before it): no demand row, calendar cell,
  group, scope or feature (`open_hours_last` / `open_hours_mean_7`) of an earlier day is read. No error, no alert, ONE INFO
  log line when the window is moved; `detail.open_hours_known_from` of the inputs counts the rows left out and kept (only
  then). A window that starts on or after the date (production: 2026-01-01) is read exactly as before (identical inputs,
  test). Not covered: the emergency 1.3.1 trainer (`sel2_pipeline.enabled` = false) keeps its own window rule.
  Tests `test_v1417_open_hours_known_from.py`.
* Bilingual texts (`frontend/src/i18n1417_holiday.ts`, `i18n.tsx`) and messages (`messages.py`: `HOLIDAY_*`,
  `CONFIRMATION_REQUIRED`); new `paths.holiday_dir()` (`DF_HOLIDAY_DIR` only for trials and tests).

## 1.4.16 (UI to run, catch up, adjust and watch the weekly training and the spike-flag step - in preparation, not installed)

Owner 25/11/2026 (inventory `reports/bao-cao/KIEM_KE_UI_1416_20261125.md`; user guide [docs/NUT-MOI-1416.md](docs/NUT-MOI-1416.md)).
No schema change, no change of any default value, no change of the forecast calculation. Two new buttons start heavy work
(they change models / flags, hence the numbers of the NEXT "Refresh"; the owner waived the "switch OFF by default" rule for
exactly these two buttons in writing on 25/11/2026: see the user guide, section "Warnings").
Status at the time of writing (25/11/2026 evening): the tests are WRITTEN but NOT RUN; real results will be recorded in
Part 3. Lint is not configured.

* Page "Job & Scheduler" (`/jobs`), card "Heavy work" (read only, `GET /api/heavy-work`): heavy jobs running / waiting,
  what today's weekly training and forecast refresh wait for (the scheduler's own conditions, read only), free physical RAM
  and free commit against the thresholds, the production windows, the operations lock files, the "no login" banner.
* Same page, card "Weekly trained models" (read only, `GET /api/training/weekly-models?weeks=8`, 1..26): per weekly origin
  and per model (MOC, V33_L112, V36_two_stage) the status, finish time, duration, peak RAM, source (weekly schedule /
  catch-up schedule / by hand in the UI / command line) and the days of the origin's week that used the previous week's
  models (flag `MODEL_PREV_WEEK`).
* Same page, card "Catch-up / weekly model training" (`POST /api/training/week/preview` reads only; `POST
  /api/training/week/run` WRITES): chooses one of the last 8 weekly origins, preview of every check, the missing models
  and a measured estimate, then the typed text `HOC-BU-<day>` + a reason of at least 10 characters; starts ONE manual
  `CANDIDATE_TRAIN` job (key `CANDIDATE_TRAIN:MANUAL:<id>`) through the application's job runner. A model already trained
  for the origin is skipped. It does not change the published numbers; the new models are used by the next "Refresh".
* Same page, card "Spike-order flags (SPIKE_LINES)" (`POST /api/spike-lines/run/preview` reads only, BigQuery dry run only
  when asked; `POST /api/spike-lines/run` WRITES): runs the nightly SO-line step for TODAY only (Vietnam day), with the
  typed text `CHAY-SPIKE-<day>` + a reason; refused when the scope has no finished full flag run (`--initial` is not in the
  UI), when flags for a later day exist, or when a SPIKE_LINES / refresh / training job of today is under way.
* Shared gate of both buttons (`api/heavy_guard.py`): operations lock files, one heavy job at a time, the production
  windows 23:45-00:15 and 00:45-03:45 (Vietnam time), free physical RAM and free commit against the settings below
  (a reading that cannot be taken never blocks and is shown as "not measured"), one press at a time (a process-wide lock
  around "check again + submit"), a ghost row (a job row nobody runs) is refused with `HEAVY_JOB_GHOST_ROW`, one audit
  row per press (`TRAIN_WEEK_RUN`, `SPIKE_RUN`). No cancel button and no undo: stated on the screen.
* 15 new settings (Advanced settings, risk HIGH, `DOI-CAI-DAT-AN-<day>`), constants of their modules before; the default
  equals the old constant, so nothing changes until a value is saved (`settings_service.tunable`):

  | Key | Default | Range |
  |---|---|---|
  | `schedule.ops_min_free_ram_mb` | 3072 | 512 - 262144 |
  | `schedule.ops_min_free_commit_mb` | 5120 | 512 - 262144 |
  | `schedule.ops_held_max_lines` | 450 | 1 - 50000 |
  | `schedule.ops_held_max_units` | 6000 | 1 - 5000000 |
  | `schedule.ops_held_daily_max_releases` | 3 | 1 - 50 |
  | `schedule.ops_held_daily_max_lines` | 1350 | 1 - 500000 |
  | `schedule.ops_open_hours_max_days` | 60 | 1 - 365 |
  | `schedule.ops_rollback_max_entries` | 20000 | 100 - 200000 |
  | `sel2_pipeline.spike_timeout_seconds` | 2700 | 300 - 14400 |
  | `sel2_pipeline.spike_first_run_timeout_seconds` | 7200 | 600 - 43200 (not below `spike_timeout_seconds` when saved) |
  | `sel2_pipeline.spike_wait_max_minutes` | 45 | 5 - 720 |
  | `sel2_pipeline.min_commit_mb` | 3072 | 512 - 65536 |
  | `sel2_pipeline.day_min_commit_mb` | 1500 | 256 - 65536 |
  | `sel2_pipeline.job_margin_seconds` | 120 | 30 - 1800 |
  | `sel2_pipeline.model_max_age_days` (lot J) | 7 | 7, 14, 21, 28 (whole weeks) |

* Lot J (27/11/2026): `model_max_age_days` = oldest LightGBM training origin a SEL2 day may use, in days before the day's
  own origin (`ml/sel2/pipeline.usable_origins` / `find_train`); default 7 = this week, else last week with
  `MODEL_PREV_WEEK`, else `SEL2_NO_MODEL` (the 1.4.15 rule, same error detail; its text now names the allowed age and the
  setting instead of "this week or the week before"); any older model keeps the same flag. Card
  "Weekly trained models" gets a read-only line (`GET /api/model-age-status`): a warning when a model has no usable
  training, an info line when only this week's is missing. Texts of `spike_timeout_seconds` corrected: since lot S a run
  stopped at its limit leaves the stored flags unchanged (older flags used, `SPIKE_FLAGS_STALE`; partial flags of 1.4.15 or
  older reported as `SPIKE_FLAGS_PARTIAL`).

* Page "BigQuery connection" (`/bigquery`): the "Save" button of the connection card asks for the typed text
  `LUU-KET-NOI-<day>`, lists the changed fields (current -> new) and, when production mode is ON and a connection field
  changes, warns that the server switches production mode OFF (existing rule of `PUT /api/settings/bigquery`, unchanged).
  "Save" with nothing changed no longer sends the `PUT` (the screen says so). The typed text is checked on the screen only;
  the request sent is the same as before.
* Lot H (27/11/2026, UI only, no data read or written beyond what the page already reads): the job list of the page "Job &
  Scheduler" opens on "Failures only" (FAILED, a job whose own result is FAILED / REJECTED, stale rows; running / pending /
  retry-wait rows are always shown; not persisted; one click to "All") with the line "Hiding N succeeded / skipped rows";
  ADJACENT rows of the same job type + status + reason are collapsed into one row "x N times" with the first and last time,
  expandable to the raw rows (`frontend/src/lib/jobGroups.ts`, texts `jobsgrp.*`). Context: on the technician's server >100
  skipped "Refresh" rows every 10 minutes buried two failed weekly trainings.
* Job labels: the job list of the page "Job & Scheduler" has a label for `CANDIDATE_TRAIN` and its type filter lists
  `CANDIDATE_TRAIN`, `SPIKE_LINES`, `FORECAST_REFRESH`, `FORECAST_EXPORT`, `ACCURACY_REPORT`.
* Runner / scheduler fix: a manual `CANDIDATE_TRAIN` / `SPIKE_LINES` job (key with `:MANUAL:`) is never left waiting for a
  retry (it ends FAILED / SKIPPED) and the scheduler never retries it, because a retry would start later, at any hour,
  without the checks of the buttons. Other manual jobs are unchanged.
* Scheduler, lot G (27/11/2026): a catch-up weekly training that FAILED with `OPEN_HOURS_INVALID` (input not ready, not a
  training error) gets at most two more attempts, keys `CANDIDATE_TRAIN:<origin>:CATCHUP2` / `:CATCHUP3`, at most one
  attempt of the chain per Vietnam day, under the conditions of the first catch-up (not on the retraining weekday, models
  of the origin still missing, nothing of the weekly / catch-up chain under way, today's Excel exists or `export_deadline`
  passed) plus: outside the production windows, no operations lock file, free RAM / commit at the heavy-job thresholds,
  and a read-only check that the open hours now pass the training's rule (`ml/sel2/jobs.open_hours_ready`, the rule of
  `data.load_inputs`; checked at most every 30 minutes; an error = not retried). Any other failure reason is never
  retried. The job's params record `retry_of`, `retry_n`, `reason_was`. A SUCCEEDED retry counts for the forced re-run of
  the day. Constants only, no new setting.
* Lot S (27/11/2026, owner rule "current set"): SPIKE_LINES flags written ATOMICALLY (`spike_lines.py`). The flags are
  computed first and their rows staged in a temporary table, then ONE write transaction (SQL only: delete + insert from
  the staged rows, next-purchase updates, marker) replaces the flags of the run's days. A run that fails, is stopped at its time limit or is refused leaves the stored flags exactly as they
  were (1.4.15 left a mix of new and old rows under the new day). `demand_excess_daily` (derived, not read by the
  forecast) is written after it; a run stopped in between leaves it one run behind until the next success. The write
  transaction is longer than before (measured as `swap_seconds`, WARNING log above 20 s; another writer waits up to
  30 s). The final contents of
  a normal run are unchanged (identity test with the old order); forecast numbers are unchanged.
* Lot S: flags already stored for a LATER day -> the run writes nothing and the job ends SKIPPED
  `SPIKE_LINES_SUPERSEDED` (no failure alert); the same day -> the later success replaces the earlier one. One run per
  scope at a time: OS lock `spike.lock` in the scope's model folder, a second run -> `SPIKE_LINES_BUSY` (nothing read or
  written).
* Lot S: SPIKE_LINES measured per phase (read BigQuery, replace cache, prepare, groups, flag chunk i/N,
  flags / next-day staging, swap, excess): seconds, CPU seconds, process private MB + peak, peak working set, free physical MB; result `phases` + one
  INFO line each in `spike-lines.log`. No default and no time limit changed.
* Lot S: flags partly written by an interrupted 1.4.15 (or older) run are detected (`flags_state`: MAX(computed_for)
  after the marker's last day): ONE WARNING alert `SPIKE_FLAGS_PARTIAL` per day + `partial_before` in the result. The
  next successful run makes the set consistent again: a run of the stopped run's own day recomputes every day it wrote;
  a run of a later day (its window starts one day later) does NOT recompute the oldest day(s) the stopped run wrote: those
  keep whole flags computed for the stopped run's day (each 7-day write chunk of 1.4.15 was atomic) and only get their
  next purchase day refreshed. The replaced old values cannot be restored.
* New API: GET `/api/training/weekly-models`, `/api/heavy-work`; preview (reads only): POST `/api/training/week/preview`,
  `/api/spike-lines/run/preview`; WRITE: POST `/api/training/week/run`, `/api/spike-lines/run`.
* Lot I (read only, `GET /api/spike-coverage`, card "Spike flag coverage" on the page "Job & Scheduler" next to the SPIKE_LINES
  card; no button that writes, no BigQuery call): the model's data window against the stored flags (marker `spike_flags_full:<scope>`,
  `spike_flag_lines`, `so_lines_cache`, `flags_state` of lot S) with counts and dates only, and warnings `NO_MARKER`, `NO_FLAGS`,
  `PARTIAL`, `STALE` (newest flags older than 2 days), `SHORT_HISTORY` (flags start later than the 210-day design explains by more
  than 7 days, or the cache span is under 80 % of the design), `LOW_SKU_COVERAGE` (under 5 % of the cached SKU x warehouse have a
  flag, judged from 100 cached SKU x warehouse). The thresholds are starting points (constants of `api/spike_coverage_routes.py`).
  The flag figures count only the logic / history the model reads (`spike.LOGIC`, `spike.HISTORY_DAYS`, as `spike.read_flags`);
  the cached SKU x warehouse count covers at most 1000 warehouses (`MAX_FC`): beyond, `cache.truncated` is true, the SKU share is
  not given and `LOW_SKU_COVERAGE` is not judged.
  Made to catch the case of a SPIKE_LINES run that was short (2 min 42 s on the technician's server) because the historical flags
  were missing. Not a BigQuery scope: "not applicable". New files: `api/spike_coverage_routes.py`, `components/SpikeCoverageCard.tsx`,
  `i18n1416_f.ts` (prefix `spkcov.`), tests `test_v1416_spike_coverage.py`, `v1416-spike-coverage.test.tsx` (written, not run).

Not done / postponed (inventory section 0): H1 `sel2-bootstrap` from the UI; H2 the CLI commands that write
(`attest-training-data`, `history-reconcile`, `eod-retention`, `actual-finalize`, `sel2-replay`,
`sel2-published-backfill`, `product-names-refresh`, `sel2-avg-read`); H3 `history-check`; H4 SPIKE_LINES `--initial`;
H5 opening `window_start_date`; H6 `runner_alarm` extension of the D-0 pause beyond 8 hours; H7 the internal memory
estimate factors (`MEMORY_MARGIN`, `MEMORY_HISTORY_RUNS`); H8 operations locks on a machine without the lock variables;
H9 the Excel export step inside the install chain (`cai_1416`).

Tests: written, NOT run at the time of writing (25/11/2026 evening); the real results will be recorded in Part 3.

## 1.4.15 (cleanup script: plan lock and master keep list; advanced settings and guarded data tools - in preparation, not installed)

Owner 18/11/2026 (master keep list) and 19/11/2026 (plan lock), with the fixes approved 22/11/2026. Only the cleanup
script `scripts\ops\don_dep_dinh_ky.ps1`, its launcher `scripts\ops\don_dep_current.ps1`, `scripts\ops\README.md` and
their tests change: no application, schema, data or forecast number change.

* **Master keep list** `docs\quy-tac\keep_list.txt` (owner 18/11/2026), checked by the script right before every
  deletion of every group and before `prune-artifacts.ps1 -Apply`: a kept path or pattern (and what contains it) is never
  deleted and is listed as `KEEP_LIST`. Fail-closed: a missing, empty or unreadable list deletes nothing (exit 1, one
  notice with `-Apply`).
* **Plan lock** (owner 19/11/2026): a dry run prints `PLAN_HASH` (SHA-256 of the plan text, saved as `.plan.txt`) and
  `KEEP_LIST_SHA256`; `-Apply` needs `-PlanHash` and `-KeepListHash` and computes the plan again. A missing / malformed
  hash, a changed plan or a changed keep list -> `APPLY_REFUSED`, exit 2, nothing archived or deleted.
* `-Apply` reads only the master keep list of the project (`-KeepListMaster` empty or that file, else exit 2). The
  launcher refuses `-Apply` (exit 2, nothing run) when the installed script is older (no keep list / plan lock
  parameters, 1.4.0 - 1.4.14).
* Group `dist`: `prune-artifacts.ps1 -Apply` runs only when its dry run lists exactly the planned candidates that still
  exist; anything else under `dist\` / `release\` that disappears -> error, exit 1.
* A folder candidate written at or after the start of the run (itself or anything in it) is skipped (`changed after the
  plan`).
* Fail-closed apply (S-a, 22/11/2026): a keep list check that throws deletes nothing for that entry (error, exit 1); an
  unexpected error that is not handled per entry stops every further deletion (`apply_stopped`), the `.json` / `.txt` /
  `.plan.txt` reports are still written (entries deleted before are listed) and the exit code is 1. Errors handled per
  entry (an entry that cannot be deleted, a keep list check that throws) and per archive (group `logs`) are recorded and
  the next entry is still checked; the failed entry itself is never deleted.
* Companions (22/11/2026): a `.sha256` / `config-*` companion of a backup zip is deleted only when its main zip is gone
  right before (checked for every order); a zip that was not deleted (error, locked, skipped, blocked, changed after the
  plan) keeps its companions (`main zip not deleted: companion kept`). The plan (`.txt` section `TEP DI KEM /
  companions`, report `companions` / `companions_kept` of group `backups`) lists per zip candidate the companions deleted
  with it (or `none`) and every `.sha256` / `config-*` kept with the reason (names are only shown: the matching rule is
  unchanged). The plan hash does not change.
* Items log (22/11/2026): with `-Apply`, `logs\don_dep\don_dep-<stamp>.items.jsonl` (report `items_log`, `.txt`
  `ITEMS_LOG:`), one JSON line appended per event: `start`, an `intent` / `deleting` line BEFORE each deletion and a
  `result` line per entry (`deleted`, `not_deleted`, `blocked`, `skipped`, `error`; `archived` for a logs archive),
  `prune_start` (with `entries`: the planned paths it is about to delete) / `prune_end` around
  `prune-artifacts.ps1 -Apply`, `end`. Fail-closed: log not writable at the start -> nothing archived or deleted, exit 1;
  an intent line (or `prune_start`) not written -> not deleted (error); any other line not written -> error, exit 1 (an
  entry already deleted gets action `deleted` when the fallback line can be written; a log that fails twice for the same entry
  may leave an `error` line for an entry that was deleted: the log line is wrong, nothing is lost; known limit). No file in a dry run.
* S1 (22/11/2026): a backtick in a folder name before the first wildcard of a keep list pattern is escaped too
  (`WildcardPattern.Escape` of PS 5.1 leaves it, so such a pattern never matched).
* S5 (comments only): the script header describes `contains kept (pattern)`, `notice_status`, S-a, companions and the
  items log; no behaviour change.
* Launcher `-Groups a,b` (22/11/2026): passed on to the installed script as one comma list; refused (exit 2, never the
  default groups instead) when empty or when the installed script has no `-Groups` parameter. The plan hash depends on
  the groups: `-Apply` takes the same `-Groups` as the dry run.

Not included: S2 as a separate change (covered by S-a); S3; S4 beyond tests (S4 was tests only; they are added); the
total budget part of S5 (only its comments are done); the wrong reason printed for a group deleted completely before a
later group fails; handling of a folder whose deletion stops half way; the 7
proposed keep list lines; any change of the scheduled task `DemandForecastCleanup` (it stays DISABLED; it still calls
the 1.4.0 script with `-Apply` directly, which bypasses the keep list and the plan lock).

**Application: advanced settings and guarded data tools** (owner 22-23/11/2026, `reports/ban-1415/KE_HOACH_GIAO_DIEN_1415.md`;
user guide [docs/CAI-DAT-NANG-CAO.md](docs/CAI-DAT-NANG-CAO.md)). No schema change. Every write path below has: a
read-only preview, a typed text of the Vietnam day + a reason of at least 10 characters (or "I understand" for a LOW
key), a check of the values seen at the preview (409 `SETTINGS_CHANGED_ELSEWHERE` / a stale signature), a busy gate
(active jobs and the production windows 23:45-00:15 / 00:45-03:45), an audit row and an undo path. Status at the time of
writing (23/11/2026 05:00, on the PC of the release, integration tests with fakes on temporary databases; no real BigQuery, no real
installation): backend full suite 2529 passed, 80 skipped, 1 failed only because the temporary folder was inside "Lightgbm AI"
(`test_v123_source_ready`, 7/7 passed with a temporary folder outside the project); frontend vitest 365 passed (47 files), typecheck
exit 0; install chain tests (`scripts/ops/runner/tests`) 2019 passed, 3 skipped. Lint is not configured. Package: built by the release
script from the final commit (see the release report).

* Data policy (lot 1): the generic editor `PUT /api/settings/data_policy` and its reset keep `window_start_date`,
  `history_change_policy`, `history_day_check`, `source_time_travel_hours`; these change only through
  `/api/data-policy/guarded` (preview, expected value, `DOI-CHINH-SACH-DU-LIEU-<day>` for `history_change_policy` /
  `training_start_rule`). `window_start_date` stays LOCKED (`DATA_POLICY_FIELD_LOCKED`: it is part of the BigQuery
  mapping hash, a change forces a full validation and a full reload).
* Settings registry + `/api/settings-advanced` (lot 2): every setting without a box of its own, with its risk level -
  LOW ("Tôi hiểu"), HIGH (`DOI-CAI-DAT-AN-<day>`), PURCHASE (`DOI-CAI-DAT-ANH-HUONG-MUA-HANG-<day>`; changes the forecast /
  purchase numbers), READONLY (fixed rule or system state), OWN_PATH (changed on its own page). A retention can only be
  increased. Undo by audit row. The generic editor refuses a changed registry key (`SETTINGS_FIELD_GUARDED`).
  `spike_cleaning` / `spike_e4_n` editable at PURCHASE level (owner decision 23/11/2026).
* Settings export / import (lot 2B, API + CLI `settings-export` / `settings-import`): a JSON file with a SHA-256; never
  secrets, OAuth, the BigQuery connection / mapping / paths, SQL sources, flow switches, D-0 pause, trial mode;
  import = preview, then all selected sections or none with `NHAP-CAI-DAT-<day>` (+ the PURCHASE / HIGH texts for those
  keys); undo of one import.
* Release of held lines (lot 3, `/api/held-lines`): preview with a signature of the selected lines, at most 450 lines /
  6,000 units per release, `NHA-DONG-GIU-<day>`, automatic backup first (free space >= 1.5 x (database + WAL + estimated
  zip)), background thread (one at a time, heartbeat, an interrupted task never blocks), every gate checked again inside
  the write transaction. `history_sync.release_holds` gains `expected_ids` / `before_write` (None = the CLI behaviour).
* Read the open hours again (lot 4, `/api/open-hours-reread`): only days with NO stored open-hours row, at most 60 days,
  `DOC-LAI-GIO-MO-BAN-<day>`, read-only BigQuery (dry run + byte cap), insert-only (a stored value is never overwritten;
  a source NULL stays MISSING, never 0); the refresh watermark (`aux_source_reads`) is not touched.
* Undo of one history-sync run (lot 5, `/api/sync-runs`, `/api/sync-rollback`): `rollbackable` per run, preview,
  `QUAY-LAI-DONG-BO-<day>`, automatic backup, background thread; restores the demand rows of that run only (models and
  forecasts trained on the changed data are not undone). `history_sync.rollback` gains `before_write`.
* Presets and spike estimate (lot 6, `/api/presets`, `/api/spike-lines/estimate`): `AP-DUNG-PRESET-LGBM-CHOT-<day>`, a
  flow not ready refuses the whole apply; the preset no longer sets `log_retention_days` and never lowers a retention
  (also in the CLI); the editable keys are undone by the Advanced settings Undo. The spike estimate is a BigQuery dry run
  only.
* Operations locks: the write buttons refuse while a lock file named by `DF_OPS_LOCK`, `DF_HEAVY_LOCK` or
  `DF_RUN_DIR\OPS_LOCK|HEAVY_LOCK` exists; when none of these variables is set the locks are not checked
  (`ops_lock_checked: false`).

Not included (postponed, reasons in the user guide): #16 `sel2-bootstrap` from the UI; #21 the other CLI commands
(`history-check`, `sel2-avg-read` and the write commands); opening `window_start_date`; operations locks on a machine
without the lock variables; undo of the old generic settings card.

## 1.4.14 (Forecast Results merged into Daily forecast)

Owner order 15/11/2026 (Task 8): the page "Kết quả dự báo" (Results, `/results`) is merged into "Dự báo hằng ngày"
(`/daily-forecast`) and removed from the menu. UI only: no backend, schema or data change; forecast numbers are
unchanged (official source stays `forecast_used` of SEL2; the new tab calls the same `sel2-summary` API as before).

* "Dự báo hằng ngày", card "Số dự báo": two tabs (SEL2 run only) - "Dự báo chi tiết từng ngày" (the existing table,
  unchanged) and "Tổng theo SKU × kho" (horizon picker, cards, daily trend, totals per SKU × FC with search, filters and
  pages: what Results showed in SEL2 mode). The tab follows the run chosen on the page; `?tab=tong` opens it.
* Menu: "Kết quả dự báo" removed. `/results` redirects to `/daily-forecast?tab=tong` when SEL2 runs are published and the
  newest run is a SEL2 run; otherwise (DEMO / manual import / before the first SEL2 run / newest run not SEL2) the legacy
  Results page still renders there, and the dashboard links to it in those modes. The dashboard link in SEL2 mode now
  reads "Dự báo hằng ngày →". The tab keeps its state (horizon, search, filters) when switching tabs.
* What the old Results page had in SEL2 mode and is gone or moved: its own run picker (now the "Lần làm mới" filter of the
  "Số dự báo" card; the totals tab follows it); its "Xuất Excel" button (now the export of the "Số dự báo" card and the
  "Excel hằng ngày" card); its detail tab on `sel2-values` with the per-row "Thứ" and "Thực tế đến hiện tại" and the
  exact SKU / FC filters (now the daily page table and its filters); the empty explainer column; the "Độ chính xác"
  card (always empty in SEL2 mode) and the inactive horizon-extend box; the separate trend card, page title and menu entry
  (the trend is a heading inside the tab).
* Cells / notices shared by the pages moved to `components/forecastCells.tsx` (Results re-exports them); the totals view
  is `components/Sel2Totals.tsx`.

## 1.4.13 (D-0 maintenance pause)

Owner 14/11/2026: the D-0 pause lasts at most 6 h and is NOT renewed automatically inside an install chain (backup to post-install check); the DB comparison before the install is NOT relaxed. Tạm dừng D-0 tối đa 6 giờ, KHÔNG gia hạn tự động trong chuỗi cài (từ lúc sao lưu tới kiểm sau cài); phép so DB trước khi cài KHÔNG nới (chủ dự án 14/11/2026).

Owner order 14/11/2026 (Task 10): D-0 is an auxiliary monitoring job and must never slow an install. A configuration
switch pauses ONLY the D-0 slots (job `D0_SYNC`) for maintenance. Default = not paused: D-0 runs exactly as before.
No schema change. Forecast numbers, D-1, weekly training, day-end jobs and the forecast refresh are unchanged (they
never look at the pause). No UI change.

* **Settings** (`schedule` group): `d0_paused_until` (UTC ISO-8601, "" = not paused) and `d0_paused_by` (short text).
  The validator refuses a value more than 6 hours ahead when it is saved; a stored value is read back as it is.
  Saved through `settings_service` (history kept); the 6-hour limit is checked only when `d0_paused_until` itself
  changes (another schedule save never re-rejects a stored pause). `d0_pause_windows` keeps the `[from, until)` windows
  of the pauses (~15 days; `d0-resume` closes the open one): a past D-0 slot inside a window is recorded
  `PAUSED_FOR_MAINTENANCE`, not missed, even when evaluated after a restart. A D-0 job already RUNNING is not
  cancelled; a D-0 job waiting for its retry (any trigger) is skipped inside the pause. Only a slot whose own time fell
  inside a window is `PAUSED_FOR_MAINTENANCE`: a slot really missed BEFORE the pause stays `MISSED_SLOT_NO_BACKFILL`
  (the install gate sees it); no catch-up is queued while the pause is active. Windows are merged (overlapping /
  adjacent), at most 50; a new pause during an active one extends the open window.
  **Rollback to 1.4.12**: that version does not know the pause (D-0 runs at once) and drops the 3 new keys
  (`d0_paused_until`, `d0_paused_by`, `d0_pause_windows`) on its next schedule save; no schema change to undo. Expiry resumes by itself
  (nothing is written). The generic settings
  editor (`PUT /api/settings/schedule`, reset) never changes the pause.
* **Scheduler**: while now < `d0_paused_until`, a due D-0 slot is recorded SKIPPED `PAUSED_FOR_MAINTENANCE` and is never
  run later (not a "missed" slot: no catch-up after the pause); a scheduled / catch-up / retried D-0 job that reaches
  the runner inside the pause is skipped the same way. Manual "run now" of D-0 while paused: refused, `D0_PAUSED` (409).
* **CLI** `d0-pause --hours H [--by TEXT]` (1..6, default 6), `d0-resume [--by TEXT]`, `d0-status` (paused?, until in
  Vietnam time, by, remaining minutes). `d0-resume --expect-by TEXT` / `POST /api/d0/resume {by, expect_by}` end the pause
  only when it was set by that text (else 409 `D0_PAUSE_NOT_OWNER`, nothing changed). Exit 0 ok, 2 refused. **API** `GET /api/d0/pause`, `POST /api/d0/pause
  {hours, by}`, `POST /api/d0/resume {by}`. Module `app/d0_pause.py`.
* **Package**: `scripts/d0-pause.ps1`, `scripts/d0-resume.ps1` and the launchers `Tam-dung-D0.bat` (pause 6 h, prints
  the end time) / `Bat-lai-D0.bat` (resume), generated by `scripts/build-package.ps1` like the other launchers.
* Version 1.4.12 -> 1.4.13 (`backend/app/__init__.py`, `frontend/package.json`, `package-lock.json`). Test:
  `backend/tests/test_v1413_d0_pause.py`.

## 1.4.12 (Dashboard forecast numbers from SEL2 forecast_used)

Owner order 14/11/2026. No schema change, no backend change. The forecast block of Tổng quan (Dashboard) shows the
official numbers (`forecast_used`, the same as the Dự báo hằng ngày page and the daily Excel) instead of the legacy
LightGBM run. Layout unchanged: same cards, same chart, same top-10 list, same method table, same horizon picker. The
numbers themselves are unchanged (nothing is recomputed; the page only reads the existing SEL2 summary).

* **Source of the numbers**: when a published SEL2 run exists (detected as the Results page does: `GET
  /api/daily-forecast/sel2-runs` not empty), the block reads `GET /api/daily-forecast/sel2-summary?horizon=<h>&limit=10`
  (horizon 1..20, the picker offers the enabled horizons capped at 20): total = `grand_total`, dates = start / end of
  the SEL2 window, origin = `run.forecast_date` (data as of `run.data_as_of`), run id = `run.id`, chart = daily totals,
  top 10 = first 10 series by total. The "model version" card shows the SEL2 run's version. Without a SEL2 run (DEMO,
  manual import, before the first SEL2 run) the old 1.3.x summary is used, unchanged.
* **Method table** (SEL2 mode): the API gives methods per SKU x FC only page by page, never counts over all series,
  so the table has one row per calculation way (`cach_tinh`: SEL2 days / weekly-estimate days 8..20) with the exact
  totals from the daily totals. The legacy WAPE assessment box is replaced by the neutral SEL2 notice of the Results page.
* **Banner**: the 1.4.11 "being updated" banner is removed from the Dashboard when the numbers come from SEL2 (kept
  there otherwise, and kept on Forecast explainer and Model quality).
* Test: `v1412-dashboard-sel2.test.tsx` (SEL2 active / inactive). Version 1.4.11 -> 1.4.12 (`backend/app/__init__.py`,
  `frontend/package.json`, `package-lock.json`).

## 1.4.11 ("being updated" banner on three pages)

Owner order 14/11/2026. No schema change. Forecast numbers, layout, menu and API are unchanged: one warning banner
("Đang cập nhật: số liệu kiểu cũ, chưa cập nhật theo SEL2. Số chính thức xem ở trang Dự báo hằng ngày.") is shown at
the top of exactly three pages: Tổng quan (Dashboard), Giải thích cách tính Forecast and Chất lượng mô hình. The page
name in the text is a link to `/daily-forecast`; the banner is not dismissible.

* **Frontend**: new component `components/LegacyDataBanner.tsx` (existing `alert warn` style), used by `Dashboard.tsx`,
  `ForecastExplainer.tsx` and `Performance.tsx`; texts in `i18n.tsx` (`legacy.banner_before`, `legacy.banner_after`;
  the link text reuses `nav.daily`). Test: `v1411-legacy-banner.test.tsx`.
* Version 1.4.10 -> 1.4.11 (`backend/app/__init__.py`, `frontend/package.json`, `package-lock.json`).

## 1.4.10 (product names from the Avg Demand tables; dim_sku optional)

Owner order 13/11/2026. The number 1.4.10 was cancelled earlier (the 4b test did not pass, nothing was installed under
it) and is now reused for this change. No schema change. Forecast numbers are unchanged: the names only affect the
`ten_san_pham` column of the Excel files and the product text shown next to the SKU (display and search).

* **Name order per SKU** (`bq/product_names.py`): (1) the newest non-empty `product_name` of the SKU in the local
  `avg_demand_daily` (copy of today's `fact_avg_demand_sku`); (2) only for SKUs still without a name, the latest
  non-empty name of the historical Avg Demand table (last 60 days of `transformed_at`, `sku_code IN UNNEST(@skus)`,
  dry run + byte cap, read-only; a failure of this read is logged and never fails the refresh); (3) the name stored by
  the previous refresh (a SKU that had a name is never blanked); (4) the optional `bigquery.product_names_table`
  (`dim_sku`), read only when it is set AND SKUs are still without a name (a SKU with several names there stays
  without a name from it). The SKU set is the local BIGQUERY data plus the SKUs of the newest Avg Demand day. The
  state / `status()` keep their keys and add `skus_by_source` {avg, hist, stored, dim}; `source` names the sources
  actually used; `rows_read` / `estimated_bytes` count the BigQuery reads (0 when there are none).
* **Excel (SEL2 export)**: the Avg Demand name of the export day is used first; the stored mapping only fills the SKUs
  without one (before, the dim_sku name overrode it). An empty text is never a name.
* **Page "Kết nối BigQuery", "Bảng phụ"**: the product names table is optional; an empty id means "không dùng" and is
  accepted by "Kiểm tra" and "Kiểm tra & lưu" without any BigQuery call (status PASSED, `optional_empty`); a non-empty
  id is checked and saved exactly as in 1.4.9. New one-line description (texts in `i18n.tsx`).
* Changed defaults: `bigquery.product_names_table` `lakehouse-prod-394907.gold_buymed_vn2.dim_sku` -> `""` (not used);
  it takes effect only for installations that never saved this key - the production installation stores its own value
  and keeps it. The validator now accepts an empty value.

## 1.4.9 (configurable BigQuery source tables)

Owner order 08/11/2026 ~21:40. No schema change; with the tables as configured today every read, forecast number and
file is that of 1.4.8.

* **Page "Kết nối BigQuery", section "Bảng nguồn D-1 / D-0"**: four more fields under "Bảng phụ" (full id
  project.dataset.table, one-line purpose, "Kiểm tra" and "Kiểm tra & lưu" like the D-1 / D-0 fields):
  `daily_forecast.openhours_table`, `sel2_pipeline.avg_demand_table`, `sel2_pipeline.avg_demand_hist_table`,
  `bigquery.product_names_table`. The check (`bq/source_tables.py`, kinds `openhours`, `avg_demand`,
  `avg_demand_hist`, `product_names`) reads metadata only (no query, no cost): the table exists, is readable, has the
  configured location and every column the app reads with a compatible type; a table is saved (settings history kept)
  only after a PASSED check of that exact id; no production lock for these tables.
* **Product names table as a full id**: the code default is now `lakehouse-prod-394907.gold_buymed_vn2.dim_sku` (the
  table the short default `dim_sku` resolved to with the production D-1 table); a stored short name keeps working
  (joined with project / dataset of the D-1 table) and is shown as its effective full id.
* **Open-hours owner rule (six keys)**: `data/open_hours_override.py` applies to the scope of the CONFIGURED D-1 table
  (`current_scope_key`) instead of the fixed production table name; the six keys, the rule and its checks are
  unchanged (with the production D-1 table the scope is identical).
* Changed defaults: `bigquery.product_names_table` `dim_sku` -> `lakehouse-prod-394907.gold_buymed_vn2.dim_sku` (same
  table on the production installation, which stores its own value).

## 1.4.8 (SO-line cache + spike flags v3 + spike excess; spike cleaning switch OFF)

Owner rules 07-08/11/2026 (spike cleaning v3 + E4, B3 of the decision log). Schema 13 (migration
`0013_spike_lines.sql`, additive: `so_lines_cache`, `spike_flag_lines`, `demand_excess_daily`). With the switch OFF
(default) every forecast number, the published runs, the daily Excel and the night timing are those of 1.4.7; the fixed
forecast_used rule is unchanged.

* **Nightly job `SPIKE_LINES`** (`backend/app/spike_lines.py`, one per day, child process, 45 min limit (120 min for
  the first full flag run of the scope, about 50 min on the owner's PC; both switch states), free commit
  >= 3 GB): read-only BigQuery read of the SO lines (`bq/connector.fetch_so_lines`: the D-1 source, filters and
  exact-duplicate rule; one row = day x FC x SKU x so_code x customer, source rows summed; dry run first, refused above
  min(5 GB, `maximum_bytes_billed`); about **3.1 GB scanned per night**, the source has no date pruning) into
  `so_lines_cache` (210 days, the only pruned table: a re-readable working copy, owner 08/11), then the spike flags of
  the lines (`ml/sel2/spike.py`, logic v3, H180; first run: every cached line; later nights: D-30 .. D-1 recomputed,
  from the day of the last flag run after a gap of more than 30 nights, older stored lines only get their next purchase day; the full derivation runs until it has once finished for the
  scope, so a night whose flags failed heals the next night; `--initial` refuses once flags exist unless `--reflag`)
  and the excess as of D (level 1, E4 = `spike_e4_n`). Separate
  from D-1 (never delays it); a failure = job FAILED + one WARNING alert `SPIKE_LINES_FAILED`, nothing else.
  Scheduling: switch OFF -> after today's forecast refresh (every other plan exactly as 1.4.7); switch ON -> right
  after D-1, the refresh and the trainings wait for it at most 45 minutes after it was planned (a first full run
  with the switch ON keeps them queued behind it, one heavy job at a time: the rollout does the first full run with
  the switch OFF right after the install). It runs in its own
  scheduler worker (D-0 and the exports never queue behind it), is a heavy job (one heavy job at a time) and its cache
  / flag writes are short 7-day transactions. CLI `spike-lines --date D [--initial [--reflag]]
  [--dry-run] [--yes]`.
* **Next-purchase refresh set-based** (task C-148P, proof on a DB copy): the later nights' refresh of the stored
  lines' next purchase day used a correlated subquery over the cache per row (> 3 h on 5.5 M lines, 75 k rows ->
  TIMEOUT); now the rows that can still change go into a TEMP table, their purchase days come from one pass over
  the scope's cache, the first later day per row by an index seek on a TEMP table, then `UPDATE ... FROM` in
  transactions of 50,000 rows. Same results (test against the former query); no new index on the database.
  The runner's own limit of the job covers the 120 min.
* **Switch `sel2_pipeline.spike_cleaning`** (OFF): ON -> the SEL2 LightGBM training (as of its origin) and candidates
  (as of D) read the demand minus the excess; TSB / DOW4 / AVG7 read the cleaned daily demand; actuals, groups, open
  hours and scope stay raw; run detail `spike_cleaning` (e4_n, excess total), `config_version` includes the switch only
  when ON. Flags of an earlier night (at most 7 days old) -> cleaning with the excess as of the night they were
  computed for, flag `SPIKE_FLAGS_STALE`; flags missing, older or undecidable -> no cleaning + flag
  `SPIKE_CLEANING_SKIPPED` (+ WARNING alert). Only flags of days in the data window are read.
* **Rollback** of 1.4.8: restore the pre-upgrade backup (the application refuses a database newer than it knows;
  writes made after the upgrade are lost), or - approved separately, on the database itself - drop the 3 new
  tables (`demand_excess_daily`, `spike_flag_lines`, `so_lines_cache`) and the `schema_migrations` row 13.
* **Customer ids** are stored in `so_lines_cache` / `spike_flag_lines` and therefore in the database backups; never in
  logs, job results, alerts or reports.
* `data-check`: `so_lines_cache_matches_demand` (WARN, per day x SKU x FC of the cache window) and the spike checks.
* **Periodic cleanup** (`scripts/ops/don_dep_dinh_ky.ps1`, owner rules 08/11/2026; DRY RUN unless `-Apply`; when
  unsure an entry is KEPT and listed): daily Excel folders kept 30 days (was 90), retired `_bo` versions deleted after
  3 days when a newer version of the day exists; concluded experiments (`scripts/ops/don_dep_ket_luan.txt`) lose their
  intermediate data and superseded `_vN` files (code / text / final Excel kept); install folders and `dist` packages:
  only the current and the previous version are kept (newer versions never deleted; `dist` packages now deleted with
  `-Apply` alone); `%TEMP%\DemandForecast-deploy-*` older than 1 day deleted; backups: the newest pre-install backup
  of the current and previous version + every backup of the last 7 days are kept (replaces 7 manual / 7 cli / 30
  days). New wrapper `don_dep_current.ps1` runs the script of the installed version (`current.txt`) with the lists of
  `<project>\scripts\ops`; `register-don-dep-task.ps1` registers it by default.
* **Cleanup script: scoped runs** (owner 08/11/2026 ~19:10): `don_dep_dinh_ky.ps1 -Groups <names>` runs only the named
  groups (default unchanged); `tmp` gains `-TmpMinAgeHours` (default 24) and `-TmpKeep`; new group `claude_temp`
  (finished Claude Code session folders `%TEMP%\claude\<project>\<GUID>`: folder and session transcript older than
  `-ClaudeMinAgeHours`, `-ClaudeKeep`), run only when named in `-Groups`, never by the weekly task; a keep entry that
  matches nothing refuses the run; tmp and claude_temp candidates are re-checked right before deletion; with `-Apply`
  the `.txt` report lists every candidate as deleted or not deleted (with the reason).
* `data-check` `export_files_exist` checks the newest Excel of each day of the last 30 days only (retired / cleaned
  files are expected to be gone).

## 1.4.7 (web pages: 20 days + target-date filter, C4)

Owner approval 08/11/2026 ~11:00 (C4, approved for now - layout to be optimised later). UI and read-only API only: no
schema change (schema 12), no change to any forecast number, to the daily Excel or to the fixed forecast_used rule.
Screenshots before / after and the page-vs-Excel check (1,174,380 / 1,174,380 rows, 20 / 20 daily totals):
`reports/1.4.6-ui/`.

* **Kết quả dự báo** (Results): horizon 1..20; days 8..20 labelled "Ước tính theo tuần"; column `Cách tính`; filter
  from date - to date (`api/sel2_view.py`, `api/daily_routes.py`).
* **Dự báo hằng ngày** (Daily forecast): date filter, day 1..20 selector, column `Cách tính`.
* **Lịch sử**: the from date - to date fields are always shown.
* Menu, page names and the 17 other pages unchanged.

## 1.4.6 (08/11/2026) (daily Excel: sheet GIAI_THICH explaining the number of day D)

Owner decision 06/11/2026 21:20 (C3). No schema change (schema 12). The fixed forecast_used rule (CLAUDE.md) and every
cell of the sheets `DU_BAO_<fc_code>` / `CONFIG` are unchanged; TOM_TAT only gets lines at its end when the new sheet
is written.

* **Sheet `GIAI_THICH`** (`ml/sel2/giai_thich.py`, `export.py`), after the `DU_BAO_*` sheets: one row per SKU x FC with
  a `lightgbm_forecast` at horizon 1 - model used, the raw forecast of D of each of the 6 SEL2 candidates (the stored
  `candidate_forecasts`), their DUNG / scored cells in the selection window (the scoring of `select.py`), the FALLBACK
  reason, history (D-1, mean 7 / 28 days, median 28 days, open / selling days, last sale), the 3 strongest TreeSHAP
  factors of the LightGBM model (Vietnamese feature names, multipliers) and `ly_do` when `forecast_used` = 0. How to
  read it: the `giai_thich*` lines of TOM_TAT. Docs: `docs/06_ban_giao/09_file_xuat.md` 2.4.
  / Sheet GIAI_THICH: giải thích số dự báo ngày D cho từng SKU × kho.
* **Explanation sidecar** `<models>\sel2\<scope hash>\giai_thich\<D>_<run id>.json.gz` written by `pipeline.run_day`
  after the publication, in a **child process** (inputs freed first; free commit < 3,072 MB -> skipped; killed after
  20 minutes). Skipped / failed / timed out -> `<D>_<run id>.status.json`, the file is written without the sheet and
  with the file flag `GIAI_THICH_SKIPPED`; the run and its export never fail because of it. Runs published before 1.4.6
  have no sidecar: no sheet, no flag. `select.select_day(detail=...)` / `_scores(counts=...)` expose the selection
  arrays without changing the selection.
* **Retention / backups**: sidecars are derived files, kept **7 days** only (owner 07/11/2026: forecast days before
  D - 7 deleted by `pipeline.run_day`, `GIAI_THICH_RETENTION_DAYS`; the daily Excel keeps its GIAI_THICH sheet, export
  folders are kept 90 days) and **excluded from the database backups** (`backup.py`).

## 1.4.5 (07/11/2026) (daily Excel: rounded LightGBM column, one final file per day, FALLBACK shares; history horizon 1)

Owner decisions 06/11/2026 21:20 and 07/11/2026 00:55 / 01:10. No schema change (schema 12). The fixed forecast_used
rule (CLAUDE.md) is unchanged: `forecast_used` / `fallback_reason` are derived from the same numbers as in 1.4.4.

* **`lightgbm_forecast` rounded at every horizon 1..20** (`ml/sel2/export.py`, `round_lgbm`): below 0.2 -> 0, else
  rounded up (6-decimal rounding first, the rule of the SEL2 published quantity); `raw_value` keeps the original number.
  Horizon 1..7 showed the stored number of the run used (today's run or, with `DUNG_SO_LAN_CHAY_TRUOC`, a previous
  run), normally the published integer; it is now written through the same rounding, so a stored non-integer number
  can no longer appear. Horizon 8..20 (`UOC_TINH_THEO_TUAN`) showed the template's unrounded `raw_value` and now shows
  it rounded. The forecast pages (`sel2_view`, `export._rows`) show the same numbers as the Excel.
  / Cột `lightgbm_forecast` làm tròn ở mọi horizon (< 0,2 -> 0, còn lại làm tròn lên); `raw_value` giữ số gốc.
* **History page: the run of day D for target D (horizon 1)** instead of horizon 2 (target D + 1)
  (`ml/sel2/published.py` `HISTORY_HORIZONS = (1,)`, `api/history_routes.py`). The sidecar files keep their name; a
  1.4.4 sidecar (`horizons` [2]) is stale and rebuilt from its xlsx when read or by
  `python -m app.cli sel2-published-backfill --start D --end D --yes`.
  / Trang Lịch sử: lần chạy ngày D cho chính ngày D (horizon 1).
* **One final file per forecast day**: when a new version `du_bao_YYYYMMDD_vN.xlsx` is written, the earlier versions of
  the day are renamed `du_bao_YYYYMMDD_vK_bo.xlsx` (never deleted, content unchanged) and their `export_runs.path` is
  updated in the transaction of the new record (renamed back when that record fails); a file open in Excel keeps its
  name, logged, flag `OLD_VERSION_RENAME_FAILED`, the export never fails; a record left on the old name after a crash is
  repaired by the next export. The latest copy `du_bao_YYYYMMDD.xlsx` is unchanged.
  / Mỗi ngày một file cuối: phiên bản cũ đổi tên `_bo`, không xoá.
* **TOM_TAT: FALLBACK shares** (after `sku_fc_model_used:*`): `fallback_window`, `sku_fc_fallback`,
  `fallback_pct_all_sku_fc` (denominator: every SKU x FC in the reference run's scope), `sku_fc_open_in_window`,
  `fallback_pct_open_sku_fc` (denominator: only those with an open day, open hours > 0, in D-28 .. D-1),
  `sku_fc_fallback:khong_mo_ban_28_ngay` (no open day in the window) and `sku_fc_fallback:co_mo_ban_thieu_ngay`.
  Stored in `export_runs.summary_json.fallback`.
* **OPEN_HOURS_LAG reminder**: with the flag `OPEN_HOURS_LAG` TOM_TAT gets `open_hours_lag_note`: newest open-hours day
  stored, the build times (VN) of the open-hours table (`aux_source_reads.source_modified`) and of the demand table
  (`demand_sync_runs.source_version` of the newest D-1 load) and which was built first (`khong ro` when unknown); no new
  BigQuery call (`summary_json.source_build`). New ops script `scripts/ops/open_hours_notice.py` (read-only DB, one
  phone notice per day when today's newest Excel has the flag) and `scripts/ops/register-open-hours-notice.ps1` (task
  `DemandForecastOpenHoursNotice`, daily 07:30; not registered by the release).
* **An explicit forecast source set is always recorded**: setting AVG_DEMAND (the default) on a SKU x FC without a
  configuration row, by the UI / API or an upload row, now writes the row + a history row (was: no change), so a code a
  user kept on Avg is never switched automatically (below).
* **New codes switch to LIGHTGBM automatically** (owner decision 07/11/2026 01:10): a SKU x FC on AVG_DEMAND by default
  (no configuration row and no history row: never set by a user) that has a number in the day's SEL2 run is switched
  to LIGHTGBM right after the publication, before the day's Excel (`export.auto_switch_new_codes`, called by
  `pipeline._export_hook`); written as a normal change with history (`changed_by` = `system`, `ghi_chu` =
  `AUTO_LIGHTGBM_KHI_CO_SO`, channel `API`, one `batch_id`, audit `FORECAST_SOURCE_AUTO_LIGHTGBM`). A code set by a
  user (any history row) is never touched; a manual / AVG re-export never changes the configuration.
  / Mã mới (mặc định Avg, chưa ai cấu hình) có số LightGBM thì tự chuyển sang LIGHTGBM, có lịch sử.

## 1.4.4 (06/11/2026) (daily Excel in the 20-day layout, written by the app)

Owner decision 05/11/2026 evening (docs/05_nhat_ky_quyet_dinh.md), until now applied by the ops script
`scripts/ops/excel20.py` rewriting the latest copy.

* **Daily Excel, 20-day layout written directly** (`backend/app/ml/sel2/export.py`, daily file and the temporary
  `_TAM` file): one sheet per warehouse `DU_BAO_<fc_code>` (sorted by `fc_code`, e.g. `DU_BAO_BD`, `DU_BAO_HN`), then
  `TOM_TAT`, `CONFIG`; every SKU x FC x horizon 1..20 (D .. D+19), the 1.4.3 columns + last column `cach_tinh`. Horizon
  1..7 = the 1.4.3 rows (`SEL2`, forecast_used rule unchanged); horizon 8..20 = `UOC_TINH_THEO_TUAN`: the row of the
  same weekday (horizon `((h - 1) % 7) + 1`) with `lightgbm_forecast` = its `raw_value` and `forecast_used` re-derived
  with the owner's fixed rule. Same cell values as the ops script for the same input (acceptance test
  `backend/tests/test_v144_excel20.py`). TOM_TAT: the 1.4.3 rows (`rows_total` and the reason / flag counts = horizon
  1..7) + `layout`, `horizon_8_20`, `rows:<sheet>`, `sku_fc:<sheet>`, `source` (the app version), `generated_at`; every
  sheet has a frozen header and an autofilter. The 1.4.3 sheet `DU_BAO` is gone.
* `export_runs.n_rows` and the `n_rows` of the export result = rows of every `DU_BAO_*` sheet (SKU x FC x 20; was x 7).
* A warehouse with more than 50,000 SKU x FC (Excel row limit) or clashing sheet names: no file and no version are
  written; error log flag `TOO_MANY_SKU_FC` / `SHEET_NAME_CLASH`, `SEL2_EXPORT_WRITE_FAILED`.
* After installing 1.4.4 the ops task `DemandForecastExcel20` must be disabled: the app's file no longer has the sheet
  `DU_BAO` the script reads (it would report `INPUT_INVALID` and leave the file unchanged).
* **Forecast pages read the published SEL2 numbers** (owner 06/11/2026; same menu, page names and layout). New
  `backend/app/api/sel2_view.py` builds the rows with `export._rows` (the fixed forecast_used rule, never
  re-implemented) from the same inputs as the daily Excel; horizon 1..7 shown (8..20 = weekly estimate, Excel only).
  *Dự báo hằng ngày*: a SEL2 run shows the Excel rows (`final_qty` = `forecast_used`, method = `model_used`, the
  source column = the file's `forecast_source`) in the 1.4.3 columns (no column added; the API rows also carry
  `lightgbm_forecast`, `avg_demand`, `forecast_source`, `fallback_reason`); a 1.3.1 run is unchanged. *Kết quả dự báo*: with a
  published SEL2 run the page lists the SEL2 runs (`/api/daily-forecast/sel2-runs`, `sel2-summary`, `sel2-values`),
  totals / chart / daily detail from `forecast_used` in the 1.4.3 columns, export link = the daily Excel of the run
  day; no SEL2 run -> the 1.3.x page as before. The only visible addition on these pages is the info line. A run with a daily Excel uses the forecast source configuration AS OF that file (today's
  table with the later changes of `forecast_source_config_history` undone; `CONFIG_HISTORY_INCOMPLETE` in the info
  line when a later change has no history row) and the AVG_DEMAND read and seller rule that file recorded
  (`summary_json.avg`), so a later Avg read of the day never changes the page; when that read's rows were replaced by
  a later read of the same table, or the export did not record it, the page uses the day's newest read and the API
  sets `avg_flag` = `AVG_READ_NOT_PINNED`. *Lịch sử Forecast & Thực tế*: from 04/11/2026 a run date shows the
  STORED published number (`forecast_used` of the target day run date + 1 = horizon 2, as written in the newest daily
  Excel of that day; never recomputed) vs the actual (same actual rule as before), source label SEL2; a day without a
  SEL2 publication keeps its 1.3.x row (label `LightGBM cũ (1.3.x)`, e.g. after the emergency switch-off); earlier run
  dates unchanged. The SEL2 days are read day by day (per-day aggregates; a page reads only the days that hold it;
  no view: 30 days x 58k SKU x FC stay below 150 MiB in the test); every sort of the page (date, forecast, abs_error,
  actual, sku) works; rows: SEL2 rows first, then the 1.3.x rows. The history Excel export has the same rows, days and
  KPI as the page (source labels SEL2 / LightGBM cũ); sort date streams day by day, the other sorts sort the rows of
  the range in memory (at most 1,000,000 rows, refused above).
* **History sidecar files, no schema change** (owner decision 06/11/2026, database size; `ml/sel2/published.py`):
  each daily Excel version gets `<export root>\.published\YYYYMMDD\du_bao_YYYYMMDD_vN.h2.json.gz` (outside the day folder) (gzip JSON: export_run_id,
  forecast_date, horizons [2], sha256_of_xlsx, rows [sku, fc, target_date, forecast_used, forecast_source,
  fallback_reason]), written atomically by `write_daily_export` right after the version file from the rows it built;
  a failure = flag `SIDECAR_WRITE_FAILED`, never a failed export; the `_TAM` file has none. A missing / stale sidecar is
  rebuilt from the recorded xlsx (sha256 = `export_runs.sha256`; 1.4.2 / 1.4.3 sheet `DU_BAO`, 1.4.4 sheets
  `DU_BAO_<fc>`; a row without `forecast_used` is counted, never stored as 0; 1.4.2 fractional numbers kept and
  counted); a history request may write that sidecar file (never the database), one rebuild per export at a time.
  Not in the database backups (regenerable). Days exported before 1.4.4: `python -m app.cli
  sel2-published-backfill --start D --end D [--yes]` (xlsx only read; dry run without `--yes`; idempotent).
* **Info line** on Tổng quan, Kết quả dự báo, Lịch sử Forecast & Thực tế, Dự báo hằng ngày: `Nguồn: <SEL2 run id |
  LightGBM cũ (1.3.x) | Avg> - làm mới lúc <giờ VN> - dữ liệu đến <ngày>` (`GET /api/forecast-info`; the history page
  gets it from `/api/history/overview`): the run the Daily Forecast page shows (newest published refresh run; a 1.3.1
  refresh run after the emergency switch-off is labelled LightGBM cũ), else the newest 1.3.x run, else Avg.
* **Kết quả dự báo in SEL2 mode keeps the 1.4.3 blocks and order** (QA before/after screenshots 06/11/2026): the
  "Tổng theo SKU x FC" table is sorted as in 1.4.3 (total DESC, then SKU, FC) and the daily detail by SKU, FC, date;
  "Khoảng có trong lần chạy này" = horizons 1..7 the page offers vs the configured ones (no extension: a SEL2 run is
  always 1..7); "Dữ liệu đã dùng" = source + table of the scope + the input window recorded with the run
  (`detail_json.inputs`; no sync time: not recorded with a SEL2 run); the quality box shows a neutral text (no WAPE
  of this kind for a SEL2 run, no number); "Thực tế hôm nay đến hiện tại" and its column/chart point = the same
  read-only D0 snapshot as 1.4.3; the product-name source line is shown; the explainer cell shows "—" (the explainer
  is for 1.3.x models). *Lịch sử Forecast & Thực tế*: a run date with a SEL2 publication is no longer listed as a day
  using the backup snapshot (overview, summary), and today's banner names the SEL2 publication (`today_sel2`).
* Page view cache (`sel2_view.py`): at most one view (about 115 MiB at 58k SKU x FC, 10 minutes); its signature
  includes the newest id of `forecast_source_config_history` and the export used, so two source changes in the same
  second or a new export are seen.
* **actual_daily refreshed in SEL2 mode** (`ml/sel2/jobs.actual_refresh`): the FORECAST_REFRESH job rewrites D-14 ..
  D-1 from `demand_daily` (the 1.3.1 `refresh_actual_daily`, one transaction, clipped to the data window, no day
  outside the range touched) before the SEL2 child; a failure = flag `DAILY_ACTUAL_FAILED` + one WARNING alert, never
  blocks the forecast. Until 1.4.4 actual_daily stopped when SEL2 replaced the 1.3.1 refresh.
* **Database writes of 1.4.4** (no schema change, schema stays 12): the pages and the history never write the
  database; the jobs write what 1.4.3 wrote (`export_runs`, the SEL2 tables) plus `actual_daily` D-14 .. D-1 of the
  scope (rewritten by the SEL2 refresh with the same function as 1.3.1; `actual_daily` is not a training input).
* Known limits: the in-process LRU of published rows holds about 10 days (600,000 rows), a longer history range
  re-reads the sidecar files of the older days on each request; the default range of the history page is unchanged
  (`forecast_history._range`).

## 1.4.3 (05/11/2026) (forecast_used always a rounded whole number; no repeated backups on upgrade)

Owner decisions 05/11/2026 (docs/05_nhat_ky_quyet_dinh.md).

* **Daily Excel, forecast_used = owner's FINAL fixed rule 05/11/2026** (also in CLAUDE.md;
  `backend/app/ml/sel2/export.py`): configured LIGHTGBM with a LightGBM number of the day (0 included) -> that number,
  never replaced by Avg; configured LIGHTGBM outside the scope of the run -> 0 for EVERY sku prefix
  (`NGOAI_PHAM_VI_GAN_0`; `KHONG_CO_DU_LIEU_DEMAND` of 1.4.1 / 1.4.2 is gone). No number inside the scope, or no run for the
  day (failed): the number of the most recent successful SEL2 run of the last 3 days that has that target day
  (`DUNG_SO_LAN_CHAY_TRUOC`, flag `LAN_CHAY_TRUOC:<date>`); on a failed day the scope is that of the most recent run of
  the last 3 days (outside it -> 0); only without any run in the last 3 days -> AVG_DEMAND (`STALE` / `KHONG_CO_SO`). Runs
  older than 3 days never supply numbers (TOM_TAT row `previous_runs`). Configured AVG_DEMAND without an AVG_DEMAND value but with a
  LightGBM number -> the LightGBM number (`KHONG_CO_AVG_DUNG_LIGHTGBM`). forecast_used is always rounded (below 0.2 -> 0,
  else rounded up; 6 decimals first, the same rule as the SEL2 publication) and never empty (no number at all -> 0,
  `KHONG_CO_SO_NAO`). `lightgbm_forecast` and `avg_demand` keep the original values.
* **Daily Excel, two new columns `seller_code`, `product_code`** (owner 05/11/2026) right after `ten_san_pham` in
  `DU_BAO` and `CONFIG`: `sku_code` split at its FIRST dot (`MEDX.ABC-ABC-010` -> `MEDX` / `ABC-ABC-010`); without a dot
  `seller_code` is empty and `product_code` is the whole `sku_code`. Every other column keeps its order.
* **Upgrade without repeated backups**: `deploy-upgrade.ps1 -VerifiedBackup <zip> -RestoreReport <json>` skips the online
  backup and the `install.ps1` pre-upgrade backup when the zip is a backup of the live DB (same DB path and schema) in
  the backups folder, restore-tested OK (DB + models, `passed`), at most 6 hours old by its name stamp; otherwise the
  normal backups run. `install.ps1 -SkipBackup` works only when called by deploy-upgrade. The restore point is then that
  backup: writes after it are not in it (docs/03_van_hanh/VAN-HANH.md).

## 1.4.2 (04/11/2026) (SEL2: daily open-hours read; SEL2 models in backups)

Owner decision 04/11/2026.

* **Open hours in SEL2 mode**: with `sel2_pipeline.enabled` the daily `FORECAST_REFRESH` of a BIGQUERY scope reads the
  open hours up to D-1 in stage SYNCING, before the `sel2-day` child (the 1.3.1 read `daily_refresh.sync_open_hours`:
  incremental from the last completed read, skipped when the table did not change). Before, no scheduled job wrote
  `open_hours_daily` in SEL2 mode and `sel2-day` stopped with `OPEN_HOURS_INVALID` once the stored hours ended more
  than `open_hours_lag_days` before D-1. Never blocking: an error is the flag `OPEN_HOURS_READ_FAILED` + one WARNING
  alert per day; the result holds `open_hours` (`backend/app/ml/sel2/jobs.py`).
* **Backups include the SEL2 models**: the backup zip also holds the nested files under the models folder
  (`models/sel2/<scope hash>/<origin>/*`, not `.tmp` nor `train.lock`) at their relative path; a restore writes them
  back at the same path, never outside the models folder; backups made before 1.4.2 restore as before
  (`backend/app/backup.py`).
* **Deploy**: `scripts/deploy-upgrade.ps1` waits up to 3600 s (was 600 s) for the official online backup; the 1.4.1
  deploy of 04/11/2026 stopped there with "The operation has timed out" (9.4 GB database, low free memory).
* **pyarrow 26.0.0** in `backend/requirements.txt` and `requirements.lock.txt` (portable package included): the tests
  and `sel2-replay` (parquet) need it; it was missing from the 1.4.0 / 1.4.1 requirements (owner 04/11/2026).

## 1.4.1 (04/11/2026) (daily Excel: owner rule for LIGHTGBM SKU x FC outside the scope of the run)

* **Daily Excel, forecast_used of a LIGHTGBM SKU x FC outside the scope of the run** (owner decision 04/11/2026,
  [docs/05_nhat_ky_quyet_dinh.md](docs/05_nhat_ky_quyet_dinh.md)): sku_code prefix `MEDX` -> 0 with fallback_reason
  `NGOAI_PHAM_VI_GAN_0`; any other prefix -> AVG_DEMAND with `KHONG_CO_DU_LIEU_DEMAND` (temporary). Replaces
  `NGOAI_PHAM_VI`. Unchanged: a LightGBM number (0 included) is used; in the scope without a number for the day, or no
  SEL2 run at all -> AVG_DEMAND with `KHONG_CO_SO` / `STALE`, never 0 (`backend/app/ml/sel2/export.py`).

## 1.4.0 (03/11/2026) (SEL2: per-SKU model selection among 6 candidates, forecast source per SKU x FC, daily Excel)

User guide: [docs/03_van_hanh/HUONG-DAN-NGUON-DU-BAO.md](docs/03_van_hanh/HUONG-DAN-NGUON-DU-BAO.md); upload template
`docs/mau/mau_cau_hinh_nguon_du_bao.xlsx`. Owner decisions: [docs/05_nhat_ky_quyet_dinh.md](docs/05_nhat_ky_quyet_dinh.md);
documentation index: [docs/README.md](docs/README.md) (documents restructured into docs/01_quy_tac .. 05, _luu_tru).

* **SEL2 pipeline** (`backend/app/ml/sel2/`): 6 candidates per SKU x FC (MOC, V33_L112, V36_two_stage@0.6 = LightGBM,
  retrained weekly; TSB, DOW4, AVG7); scope = >= 1 sale day and >= 1 open-hours day in D-90..D-1; SEL2 = mean of the
  2 candidates with the best share of "Đúng" over target days D-28..D-1 (tie -> lower shortage), < 14 days ->
  V33_L112; published = 0 below 0.2, else rounded up. Published into `forecast_refresh_runs` with config_version
  `SEL2:<hash>`. Open-hours lag rule (at most 2 days, flag `OPEN_HOURS_LAG`).
* **Forecast source per SKU x FC** (AVG_DEMAND default / LIGHTGBM): page Nguồn dự báo (`/forecast-source`),
  `/api/sel2/source-config` (list, one change with confirmation, Excel upload preview + apply in one transaction,
  download, history); append-only history.
* **AVG_DEMAND** read-only from BigQuery (`fact_avg_demand_sku`, `..._historical`): one seller row per SKU x FC is
  expected and used as is (owner 03/11: checked 0 SKU x FC with more than one row, current table and 36 days of
  history); more than one row -> no value under `avg_seller_rule` = PENDING + WARNING alert
  `AVG_DEMAND_MULTI_SELLER` (count, 10 examples, rule) with the read; never chosen automatically.
* **Daily Excel** `<data>\exports\du_bao\YYYYMMDD\du_bao_YYYYMMDD_vN.xlsx` (+ latest copy `du_bao_YYYYMMDD.xlsx`),
  sheets DU_BAO / TOM_TAT / CONFIG; a stale file at 06:30 when today has no SEL2 run and no file.
* **First start** (`sel2-bootstrap`, owner 03/11): 28 past days by default (was 35); today's origin is trained first,
  then a temporary `du_bao_YYYYMMDD_TAM.xlsx` (V33_L112 for every SKU x FC, published rounding, TOM_TAT "bản tạm – chưa
  chọn mô hình theo SKU", trigger `BOOTSTRAP_TEMP`; not a version, not the latest copy, not published, not in
  `export_runs`; replaced by a re-run of the same day; a failure never fails the bootstrap), then the other origins,
  the past days and today's SEL2 + official export; result fields `temp_export`, `timings`.
* **Migration 0012_sel2_pipeline.sql** (additive): `candidate_train_runs`, `candidate_runs`, `candidate_forecasts`,
  `forecast_source_config` (+ `_history`, triggers `trg_fsch_*`), `avg_demand_daily`, `avg_demand_reads`,
  `export_runs`. Rollback = restore the pre-upgrade backup.
* **Settings** section `sel2_pipeline` (ON by default; `enabled = False` = emergency switch, exact 1.3.1 behaviour).
* **Jobs**: `CANDIDATE_TRAIN` (retraining weekday after D-1, one catch-up per week, child process), `FORECAST_EXPORT`
  (stale / AVG re-export); `FORECAST_REFRESH` runs SEL2; `TRAIN_PUBLISH` skipped `SEL2_PIPELINE_ACTIVE`; at 06:20 the
  previous week's models (`MODEL_PREV_WEEK`) + one forced re-run after the training. CLI `sel2-*` (plan only without
  `--yes`).
* **Manual export** (`POST /api/sel2/export`, `confirm=true`) = a `FORECAST_EXPORT` background job (mode `MANUAL`,
  trigger `MANUAL`); an export already queued / running is returned (`already_active`) instead of a second one.
* **Trainings**: model files per run id under `<models>/sel2/<scope hash>/<origin>/` (`<model>_<run id>.txt`, two-stage
  `<model>_clf_<run id>.txt` + `<model>_reg_<run id>.txt`; paths + sha256 in `model_files_json`); one training of a
  scope at a time across processes (OS lock `train.lock` in the scope folder, else `SEL2_TRAIN_BUSY`, retryable);
  the RUNNING record holds its pid, a RUNNING training whose process is gone or older than `train_timeout_seconds` +
  10 min becomes FAILED (`INTERRUPTED`). `CANDIDATE_TRAIN` runner timeout = `train_timeout_seconds` + 120 s.
* **Child processes** (Windows): a Job Object with KILL_ON_JOB_CLOSE, the children end with the server process.
* **Memory** (03/11): the open-hours calendar is read with one sequential scan (`NOT INDEXED`: the date index read
  ~15 M rows one by one, 8,142 s -> 147 s); `sel2-replay` computes FIXED groups first from a separate read and frees
  it, and writes `candidates.parquet` in row groups through `candidates.parquet.part` (was one fetchall of every
  candidate row: > 9.8 GB at 27.6 M rows; now peak 1,562 MB private for the 15/07 replay at full scale); per-step lines
  `sel2 <run> step` (seconds, private MB now / peak) in `<logs>/<command>.log` of each `sel2-*` child (never on its
  stdout, never in app.log). A day's run starts only with >= 1500 MB free commit (else `SEL2_LOW_MEMORY`, retryable); each training
  needs >= 3072 MB; `FORECAST_REFRESH` may run next to `CANDIDATE_TRAIN` only after `prev_week_deadline` with >= 3072
  MB free commit.
* **Export versions across processes**: version reserved with an exclusive `.du_bao_YYYYMMDD_vN.reserved` file
  (`.reserved` / `.tmp` older than 1 hour removed before reserving); after the latest copy the highest recorded version
  is checked again and copied again when newer. `export_runs.flags`: `STALE` / `NO_SEL2_RUN`, `AVG_NO_READ` (day
  without a completed AVG_DEMAND read), `LATEST_COPY_LOCKED` (latest file open, e.g. in Excel: version kept, latest
  copy updated at the next export), `LATEST_COPY_FAILED`, plus the row flags. Job result flag `AVG_READ_FAILED` (the
  AVG_DEMAND read of the job failed; never blocks).
* **sel2-replay** `--yes` runs only on a DB copy: `copy_info.json` next to `app.db`, or `--copy-ok`; else
  `SEL2_REPLAY_NOT_A_COPY`. `sel2-avg-read --date` = today only (`AVG_CURRENT_ONLY_TODAY`); past days with
  `--hist-from` / `--hist-to`.
* **Error codes**: `SEL2_*` (DISABLED, PIPELINE_DISABLED, NO_MODEL, EMPTY_SCOPE, MISSING_FORECAST, HISTORY_INVALID,
  MODEL_FILE_MISMATCH, LOW_MEMORY, TRAIN_FAILED, ORIGIN_INVALID, SCOPE_CONFLICT, WINDOW_NOT_COVERED, CONFIRM_REQUIRED,
  PIPELINE_ACTIVE, CHILD_FAILED / TIMEOUT / CANCELLED, AVG_UNCHANGED, AVG_REEXPORT_DAY_PASSED, EXPORT_NOT_FOUND /
  CONFIRM_REQUIRED / PATH_INVALID / WRITE_FAILED, STALE_EXPORT_NOT_NEEDED, TRAIN_BUSY, INTERNAL_ERROR,
  REPLAY_NOT_A_COPY, PUBLISHED), `SOURCE_CONFIG_*`, `AVG_DEMAND_CONFLICTING_ROWS`, `AVG_CURRENT_ONLY_TODAY`.
* **data-check**: 7 new checks for migration 0012 (triggers, data cut-off, target days, runs per candidate day, stuck
  trainings, config vs history, export files).
* **Periodic cleanup** (owner 03/11): `scripts/ops/don_dep_dinh_ky.ps1` (dry run unless `-Apply`: backups, daily
  exports older than 90 days, logs older than 30 days archived first, `-TmpRoot` entries older than 1 day, data files of
  packaged reports, dist plan) and `scripts/ops/register-don-dep-task.ps1` (weekly task, `-Plan` / `-Unregister`).
  Never through a junction / symlink (group root, candidate, log archive or any parent: reported, skipped);
  `prune-artifacts.ps1` is not run at all while anything under dist\ / release\ is a junction or unreadable;
  `-IncludeDist` only with `-DistKeep <rollback version>`; refused (exit 2): a ProjectRoot inside
  `%LOCALAPPDATA%\Programs\DemandForecast` or `%LOCALAPPDATA%\DemandForecast` (8.3 short names expanded first) or an
  installed version folder (VERSION + current.txt), a `-TmpRoot` that is a drive root or the project / data /
  %LOCALAPPDATA% folder or one of their parents. See docs/03_van_hanh/VAN-HANH.md "Dọn dung lượng định kỳ".
* **Known limits**: AVG re-export off (`avg_reexport_time` None); about 75 M candidate
  rows at 120 days of retention; the reproduction test against the research package (D3: 15/07 and 15/10 on a copy of the production DB) is
  reported in docs/05_nhat_ky_quyet_dinh.md;
  Excel holds at most 32,767 characters per cell: a longer `ghi_chu` is written untruncated in the downloaded
  configuration file (Excel cannot show it whole); a sheet holds at most 1,048,575 data rows (Excel's limit): a bigger
  sheet is refused before any row beyond the limit is written (no version recorded).

## 1.3.1 - 2026-10-29 (LightGBM chốt: daily forecast refresh, ROUNDUP above 0.2, 35 features without sku_code, no fallback rules, accuracy report, feature table, trial mode) [reports/lgbm-chot-20261029/ + docs/bao_cao_lgbm_chot_20261029.md]

Branch `feature/lgbm-chot-20261029` from 1.2.14 (`af835b8`); the frozen 1.3.0 branch is not used. Design and file:function
list: [docs/ke_hoach_lgbm_chot.md](docs/ke_hoach_lgbm_chot.md); state before the change:
[docs/kiem_tra_hien_trang_20261029.md](docs/kiem_tra_hien_trang_20261029.md).

**Every change sits behind configuration whose default is the 1.2.14 behaviour.** The release sets the owner's plan
(PHƯƠNG ÁN CHỐT) once with `python -m app.cli apply-preset lgbm-chot --apply` (through `settings_service`: validated,
history kept). Migration **0011_lgbm_chot.sql** (additive only: new tables, indexes, triggers). Rollback to 1.2.14 =
restore the pre-upgrade backup (the 1.2.14 code refuses schema 11).

* **B1 model** (`ml/features.py`, `ml/model.py`): `model.feature_sku_code` (default True; preset False) drops the
  `sku_code` feature - DIRECT model with exactly 35 features; `model.horizon_weight_short` / `horizon_weight_cutoff`
  (default None; preset 3.0 / 7) give the training rows with horizon <= 7 the sample weight 3.0. Columns are only left
  out, never recomputed or re-ordered: on the backtest DB copy the new code trains models byte-identical to the
  backtest variant G2 (`reports/backtest-lgbm7-20261029`).
* **B2** `model.fallback_enabled` (default True; preset False): no INACTIVE / NEW_SERIES / INTERMITTENT rule, LightGBM
  forecasts every series; the rule code stays.
* **B11 feature table** (settings section `feature_table`, `GET/PUT /api/feature-table`, page Biến đầu vào): on / off
  and priority coefficient (`feature_contri`) per feature, default on / 1.0 (= B1, same fingerprint and model); a
  change needs a confirmation, is kept in the settings history, is copied into the next training run's configuration
  and changes its fingerprint. The config fingerprint leaves every new key out while it is at its default, so every
  1.2.14 configuration keeps its fingerprint (production `8468ebe66d1706f7`).
* **B5 "Làm mới dự báo"** (job `FORECAST_REFRESH`, `ml/daily_refresh.py`, flow `refresh`, `POST
  /api/daily-forecast/refresh`, page **Dự báo hằng ngày**): right after today's D-1 succeeded (or by hand) the model IN
  USE forecasts from the data up to D-1 - never a training, never a write of `forecast_runs`; retried every
  `refresh_retry_minutes` until `schedule.refresh_deadline` (default 12:00); past it the last numbers stay, ONE
  STALE_FORECAST record + alert, and the page shows "Số dự báo lập ngày X, dữ liệu đến ngày Y".
* **B3 published number** = 0 when the LightGBM value rounded to 6 decimals is below `daily_forecast.rounding_threshold`
  (0.2), else rounded UP; the raw value (float) is stored with it. The 1.2.14 Results page keeps its own rounding.
* **B6** `openhours_by_sku` -> `open_hours_daily` (read-only BigQuery, dry run + cap), incremental, read only when the
  source table changed since the last completed read; never blocks the forecast.
* **B7** groups A / B / C per month (90 days, open days only), report only.
* **B8 log**: `forecast_refresh_runs` + `forecast_refresh_values` (raw, published, group, model, config version) and
  `actual_daily`; retention `daily_forecast.log_retention_days` (120): days 8+ of superseded runs and everything older
  than the retention are removed, run records are kept.
* **B9 accuracy report** (job `ACCURACY_REPORT`, Monday 09:30 + button): Đúng / Dư nhiều / Dư ít / Thiếu nhiều / Thiếu
  ít against the actual of the same day, open days only, by month and whole period, day 1 and 7 days, groups A / B / C;
  `.xlsx` into `<reports>\theo-doi\`. Reproduces the backtest scoring exactly (11 587 SKU/day, Qty lệch 10 813 068,
  demand 16 710 161).
* **B10** feature importance of every training with a model while `daily_forecast.enabled` is on (gain, split count,
  shares, by feature group): table `training_feature_importance`, `.xlsx` in `<reports>\theo-doi\`, API + UI; with the
  default (off) nothing new is written.
* **B12 trial mode** `daily_forecast.trial_mode` (default ON): banner "Chạy thử – chưa dùng để mua hàng" on every page
  and on every new export; switched off only through `POST /api/daily-forecast/trial-mode` with the typed confirmation
  `TAT-CHAY-THU-<day>` (history + audit).
* Schedules: two new flows (`refresh`, `report`), OFF by default; D-1, D-0, training, end-of-day backup and actual close
  are unchanged.

## 1.2.14 - 2026-10-26 (LightGBM forecast explainer screen; managed deploy staging folder; deploy preflight and confirmation) [reports/forecast-explainer-20261026/FINAL_REPORT.md]

No migration (the schema stays 10) and no change to the forecast pipeline, the features, the settings or the
schedules. Rollback to 1.2.13: `rollback-version.ps1 -To 1.2.13` (same schema, no restore).

* New page **"Giải thích cách tính Forecast"** (`/forecast-explainer`, menu Dự báo), independent of the forecast pages.
  * For ONE LightGBM value of the forecast in use, it shows five steps:
    1. the source rows;
    2. the 36 features, each with its general formula and the real values substituted;
    3. the path of every one of the model's trees (feature, threshold, real value, branch, leaf);
    4. the sum of the leaves and the objective's link (`exp` for tweedie);
    5. the published post-processing and the whole number of `qty.py`.
  * It is compared with the STORED value. A difference is shown as a warning with its cause; nothing is adjusted.
  * The SKU is chosen automatically: the LightGBM series of the run in use with the most days of data in the last 28
    days (then the largest forecast of that day), on the first forecast day from today. `?sku_id=&fc_id=&target_date=`
    selects another.
  * Demo data is never explained.
* Backend: `app/ml/forecast_explainer.py` and `GET /api/forecast-explainer` (+ `/trees?offset&limit`). It is read-only:
  no training, no job, no write, GET only.
  * Inputs: the production `build_panel` / `origin_features` / `direct_extra` run on one series, plus the scope's list
    of days with data. Category codes come from the model sidecar, and the owner's open-hours override recorded with
    the run is applied. The full-scope panel is never built.
  * The series rows, the scope's days and the change log are read with one primary-key lookup per day, not a range
    over the whole window: the first open fell from 31.9 s (file cache of the PC cold) to about 2.5 s.
  * Changes logged after the run (`demand_change_log`) are undone, so the inputs are those at the run. A change of a
    column that is not an input (e.g. `n_orders`) is listed as such.
  * Trees are walked with LightGBM's own decision rule (`treeshap_trace`). Each step is checked against LightGBM:
    `pred_leaf`, `raw_score` and the prediction.
  * Cache: 4 explanations keyed by run, model, series data and day; it is dropped after 30 minutes without use.
  * Response size: about 55 KB without the tree paths.
* `scripts/deploy-upgrade.ps1` unpacks the package into ONE managed folder, `%TEMP%\DemandForecast-deploy\<stamp>`,
  marked with `.df-deploy-staging.json` (new helper `scripts/_deploy_staging.ps1`, packaged).
  * The folder is removed at the end only if all of these hold: the post-checks passed, `current.txt` = the new
    version, the installed copy has its runtime, the rollback version is installed, no process runs from the folder,
    and nothing in it is open.
  * A failed deploy keeps it for the investigation.
  * Old `%TEMP%\DemandForecast-deploy-<stamp>` folders and folders without this run's marker are never touched.
  * A cleanup that cannot complete is a warning in the log; the exit codes are unchanged.
* Tests:
  * `test_v1214_deploy_staging.py`: 24 tests (helper cases and the real script in the isolated fake installation);
  * `test_v1214_forecast_explainer.py`: 12 tests (a real DIRECT model trained in the test database);
  * `v1214.test.tsx`: 6 tests.

### Deploy preflight and confirmation (repository script since 22/10/2026, packaged from 1.2.14) [reports/release-1.2.13-20261022/FINAL_REPORT.md]

`scripts/deploy-upgrade.ps1` ran from the repository from 22/10/2026 on (the 1.2.13 package itself was not rebuilt);
1.2.14 is the first package that contains it.
* **Root cause** of the CheckOnly failure of 22/10/2026: it was started from ANOTHER Windows account (Administrator), whose
  `%LOCALAPPDATA%` holds an older, separate 1.1.0 installation (its CLI has no `storage-verify`) and its own
  `storage.json`, while the app on port 8765 is 1.2.11 of the account that runs it. The precheck was right to stop
  (version mismatch, `storage-verify` failed, nothing changed), but did not name the cause.
* New check: the running app must be THIS account's installation (same database and `storage.json` as reported by
  `GET /api/system/paths`); otherwise `[FAIL] ... run the upgrade as the Windows user that runs the app`. This also blocks
  the case the version comparison alone let through (another account's installation reporting the same version).
* The CLI of the installed version now always runs from its own `backend` folder: `python -m app.cli` puts the current
  folder first on `sys.path`, so an `app` package in the caller's folder (a source checkout) used to shadow it.
* A CLI that returns no storage paths stops the precheck at once (before, it went on with empty paths and the default
  port 8765). Clearer messages: Windows account and installation folder printed; a missing `storage-verify` is reported
  as an older, separate installation. No existing check removed or relaxed.
* Tests: `backend/tests/test_v1213_deploy_preflight.py` (6) run the real script `-CheckOnly` against a fake
  installation in a temporary `LOCALAPPDATA` and a stub app on a random port. The first 5 all fail with the previous
  script. The 6th (no storage paths) was not run against it, because the old script would have fallen back to port 8765,
  i.e. queried the real app.
* **Confirmation** (22/10/2026 23:10): the first upgrade on this PC confirmed by typing (every earlier one passed
  `-ConfirmToken` on the command line) stopped "not confirmed - nothing was stopped or installed". The answer was read
  about 3 s after the question appeared, after the online backup, and nothing recorded what it was: a transcript keeps
  neither a `Read-Host` prompt nor its answer. Now keys typed before the question are discarded, the question is printed
  with `Write-Host` (so it is in `deploy-<time>.log`), the answer is trimmed, a refused answer is reported
  (`not confirmed (answer '...', N characters, expected UPGRADE-<v>)`) and `confirmed: UPGRADE-<v>` is logged. The word,
  its comparison and the order (backup, question, install) are unchanged; `-ConfirmToken` works as before.
* Tests: `test_v1213_deploy_preflight.py` also runs the whole upgrade (no `-CheckOnly`) with a fake package whose
  `install.ps1` only reports stop/start to the stub app (fake versions 9.8.6 -> 9.8.7, so no typed answer can confirm a
  real package). Wrong, empty or impossible answer (no console) -> exit 1, nothing stopped or installed; answer with
  spaces around it, or `-ConfirmToken` -> installed; install failure and post-check failure -> exit 1. 15 tests; the 5
  about the answer fail with the previous script. Not covered: discarding keys typed early needs a real console (the
  tests type through stdin).
* The owner scripts of the release (`reports/release-1.2.13-20261022/OWNER_*.ps1`, not versioned) now ask for the word
  right after the CheckOnly, pass it to `deploy-upgrade -ConfirmToken`, and stop with the exit code of any step that
  fails; their tests are in that folder.
* 23/10/2026 00:13, Customer ID step of the owner release: "Cannot bind parameter 'Headers' ... PSCustomObject ... to
  IDictionary". The header table `$H` of `OWNER_CUSTOMER_ID` (and of the TRAIN request of `OWNER_RELEASE`) was replaced
  by `$h = <health answer>`: PowerShell variable names ignore case. The binding failed before any request was sent
  (nothing changed). Fixed in those scripts (`$WebHeaders`), with read-back checks before the reload and a step that
  is already done not repeated. The stub app of `test_v1213_deploy_preflight.py` now refuses a write without
  `X-DF-Client` like the real app (`app/security.py`) and records the header of every request. All `-Headers` of
  `scripts/` pass a hashtable literal (checked).

## 1.2.13 - 2026-10-22 (history sync: changes after the order day, cancelled orders, held lines, change log, rollback) [reports/history-sync-20261022/FINAL_REPORT.md]

Migration 0010 (additive: five new tables and their protection triggers, nothing existing changed). Rollback to 1.2.12
needs the pre-upgrade backup (a database at schema 10 is refused by 1.2.12). Changed defaults: new
`data_policy.history_change_policy` = `KEEP_OBSERVED_LINES`, `data_policy.history_day_check` = true,
`data_policy.source_time_travel_hours` = 160 (none of them in the BigQuery mapping hash: no full reload).

* **Root cause** (read-only evidence 22/10/2026, docs/BIGQUERY.md section 11g): the D-1 load re-read and replaced only
  its window (`watermark - late_data_lookback_days` .. yesterday) exactly as the source has it, and never compared older
  days; the source is rebuilt every morning WITHOUT cancelled orders (no cancel status: every line of a cancelled
  order leaves it) and with its current product scope (whole SKU histories added / removed). So a cancellation inside the
  window reduced the stored demand while any change of an older day was never seen (841 keys before 17/10 on 22/10).
* **Owner rule (22/10/2026): the target is the order quantity of the orders placed.** New `app/data/history_sync.py`:
  the stored row = the source now + the order lines seen earlier and later dropped by the source without a proven move
  (held lines, `demand_held_lines`: ORDER_GONE / LINE_GONE / PENDING_GONE / QTY_REDUCED / NO_EVIDENCE). Line evidence
  from BigQuery time travel (`bq/source_lines.py`: the version the row was written from vs now, plus the other lines of
  the same order) tells a cancellation or removal (kept) from a move to another SKU / FC / day (taken; FC only from
  `fc_code`), a confirmed WAIT_TO_CONFIRM request (taken) and new orders / lines / bigger quantities (taken); a held line
  that reappears is released (never counted twice; also a pending request, a QTY_REDUCED difference when the line grows
  again, a key-level NO_EVIDENCE hold when the source is back to its level). A move needs the same order line proven NEW
  in another key of the same run. Evidence that does not add up to the aggregates, or a base version older than the
  time-travel window, keeps the decrease (fail-safe); a failed evidence read stops the run before any write; more than
  50,000 changed keys in one run stops it (`HISTORY_CHANGE_TOO_LARGE`); a full reload that holds lines raises
  `FULL_RELOAD_HELD_LINES`. `FOLLOW_SOURCE` restores the rule before 1.2.13.
* Every write (regular D-1 load, backfill) goes through one plan and one transaction: run record (`demand_sync_runs`),
  per-key decisions (`demand_sync_run_keys`), full before / after of every changed row (`demand_change_log`,
  append-only, `finalized` flag when the day has a frozen actual), the stored state re-checked under the write lock
  (`STORED_DATA_CHANGED`), the source version stable during the read (`SOURCE_CHANGED_DURING_READ`: nothing written,
  the job retries), an empty read never replaces stored days. A backfill now rewrites only the rows that change (an
  unchanged row keeps its `loaded_at`: the six-key open-hours approval of 1.2.12 stays valid; a day not finalized yet is
  rewritten whole so it can still be finalized); its preview reports the
  held lines and causes and the backfill must find the same plan (digest).
* History outside the D-1 window: after every regular load the stored days before the window are compared with the
  source (one capped query; `source_day_checks`; alert `HISTORY_SOURCE_CHANGED`; result `history_check` of the job);
  the controlled path is a backfill preview + backfill of those days. Finalized days are not immutable for the demand:
  their changes are written and marked; the frozen actual (KPI snapshot) never changes; `data-check`
  `finalized_days_changed` lists them.
* New CLI: `sync-runs`, `sync-rollback --run <id> [--apply]` (restores the rows of one run exactly, refused when a later
  run changed them), `held-lines [--release --cause ... --sku ... --apply]` (explicit owner decision, logged, reversible),
  `history-check`. New data checks: `held_lines_in_demand` (FAIL), `history_sync_protection_triggers` (FAIL),
  `finalized_days_changed` (WARN), `history_source_drift` (WARN). An older training's data can be rebuilt from the log
  (`history_sync.window_identity_as_of`).
* **Six-key open-hours rule across reloads** (owner rule restated 22/10/2026: the MAX applies "only if the source values
  still match the recorded evidence"). Every D-1 load / backfill verifies, before writing, the approved keys inside its
  range against the evidence (`open_hours_override.verify_load`): same quantity and orders, every line with a value and
  an item code, as many items and distinct (item, value) pairs as approved listings, same minimum and maximum. The result
  is stored with the run record. The training gate accepts a later load of a key only through such a matching record of
  the load that wrote the row; a load without one (older version) or with other values still blocks
  (`RELOADED_SINCE_APPROVAL`, `LISTING_VALUES_CHANGED`). Needed because mapping the customer column changes the mapping
  hash, so the next D-1 reloads (rewrites) every row. Read-only check of 22/10 (07:10:45 version): the six keys still
  match listing by listing. Tests: `test_v1213_six_key_reverify.py`.
* Not changed: grain day x SKU x FC, `item_code` never a key, WAIT_TO_CONFIRM duplicate exemption, exact-duplicate guard,
  open hours never filled, the six-key MAX rule itself, Price ON, schedules, training / promotion / forecasts (a history
  change never triggers any of them).
* Customer ID (owner requirement, release batch of 22/10/2026): the 1.2.9b customer path (column mapping
  `bigquery.customer_id_column`, aggregates per day x SKU x FC computed in BigQuery from earlier days only, features
  `cust_mean_28` / `cust_repeat_share_28` / `cust_repeat_interval_28` from the 28 days before the target, the identifier
  never leaves BigQuery) is ready to be switched on in production with this version. Read-only source check of 22/10:
  INTEGER, 0 NULL / blank of 9,000,299 lines, 35,092 customers, every one of 974,552 orders has exactly one customer,
  100 % of 1,363,690 keys covered.
* Independent data review (data-reviewer, 22/10): held-line ids collided in a tight loop (now run id + counter), several
  held lines could not be released when the line came back, weak move proof, zero-unit holds, the history CLI
  migrated the database (now refused below schema 10, never migrates), memory of the evidence reads (exact key filter,
  streamed day check, cheap stale-state marker), finalization of non-finalized days after a backfill - all fixed, with
  tests. The identity cache key includes the newest change-log entry.
* Tests: `test_v1213_history_sync.py`. Existing tests: migration-path expectations now include 0010; two tests of
  the 1.2.9 replacement mechanics run under `FOLLOW_SOURCE` (their assertions unchanged; the default policy is tested on
  the same scenarios in the new file).

Resource audit of the same day (RAM, CPU, disk; [reports/resource-audit-20261022/FINAL_REPORT.md]), no migration, no
setting, no change of any result:

* **Resources of every job attempt** (`app/jobs/resources.py`: Win32 API on Windows, `/proc` on Linux, no new package):
  `resources` in the job result (PID, wall time, CPU user / kernel and utilisation, private bytes and working set at
  start / peak / mean / end, page faults, MB read / written, the machine's lowest available memory and commit headroom,
  other jobs running at the same time) and a `job resources` log line.
* **No duplicate heavy work.** A job thread that outlives its timeout now keeps its job type's lock (refreshed) until it
  really ends; before, the retry could start while the old thread still ran (two trainings at once). Training, forecast
  extension and a D-1 backfill never run two at a time in the server process, scheduled runs included (before, only the
  manual buttons checked it).
* **Memory guard of heavy jobs.** Need = the largest private-memory growth measured on the last 10 runs of the same job
  type (no absolute threshold). Commit headroom (RAM + page file) below 1.25 x the need: the job does not start
  (`INSUFFICIENT_MEMORY`, counted as an attempt: backoff, then FAILED + `RETRIES_EXHAUSTED`); physical memory below the
  need: the job runs and records `PAGING_EXPECTED` (on this PC about 1 GB is free most of the time).
* **Training memory, same models.** The loaded demand frame is released once the panel is built; the raw training
  matrix once LightGBM has binned it; training matrices are filled into one preallocated array instead of stacking every
  piece and then copying them (identical arrays and boosters: tests).
* **Explanation caches.** Entries of an older run / data version no longer keep that version's whole panel (~190 MB on
  the production data) alive; the panel and the SHAP traces are released after 30 minutes without a request.
* Tests: `test_v1213_job_resources.py`.

## 1.2.12 - 2026-10-21 (owner-approved open-hours rule for six exact keys; weekday names of forecast dates) [reports/release-1.2.12-20261021/FINAL_REPORT.md]

No migration (schema 9, as 1.2.11), no settings change, no change of any default. Rollback to 1.2.11 =
`rollback-version.ps1 -To 1.2.11` without a restore (same schema); 1.2.11 blocks the six keys again (nothing to repair).

* **Owner-approved ADHOC open-hours rule for exactly six keys** (owner decision 21/10/2026): for the six day x SKU x FC
  keys that stopped the BIGQUERY training with `OPEN_HOURS_INVALID` (status `MULTI_ITEM`: two listings of the SKU sold
  through the same FC with different `total_open_hours`), the representative value is the MAXIMUM of the valid
  listing-level values (24, 24, 24, 24, 24, 22.85). New `app/data/open_hours_override.py`: key = scope x date x SKU x FC
  (item codes only label the evidence); the listing values (read-only, source snapshot 21/10 07:10:38, the one the rows
  were loaded from) are validated at every use (present, numeric, finite, 0..24, at least two) and the maximum computed
  in code; applied only while the stored row is still `MULTI_ITEM` without a value with the approved quantity and
  number of orders, from the very D-1 load the evidence was verified against (`APPROVED_LOADED_AT`; a later reload of
  those days needs a new read-only verification) - otherwise that key keeps blocking with its reason; an approved key
  without a stored row gets nothing and is reported with the run (`ROW_NOT_FOUND`: no row, nothing guessed), and the
  loaded frame is checked again when the value is applied (independent data review 21/10, findings S1-S3; a first
  variant that blocked on `ROW_NOT_FOUND` stopped every BIGQUERY test scope with the production table name and was
  withdrawn before any package). Not a general rule: every other multi-listing,
  conflicting or missing row still blocks; the D-1 classification and `demand_daily` are unchanged (the six rows stay
  `MULTI_ITEM` / NULL). Applied to the frame the training reads, recorded with the run
  (`feature_decisions.open_hours.override`: listing values, maximum, rule, version, reason, time) and in the audit log
  (`OPEN_HOURS_OVERRIDE_APPLIED`); `panel_for_run` rebuilds a run's panel with the values recorded with it. The training
  gate, the feature registry (`next_training.blocked_by`) and `data-check` (`open_hours_window_ready`, new
  `open_hours_owner_override`) apply the same check. Tests: `test_v1212_open_hours_override.py` (22). On a copy of
  production: 6 / 6 keys covered, no other not-OK row, `demand_daily` hash unchanged, data-check open-hours checks OK.
* **Weekday of forecast dates in one Vietnamese form "Thứ 2" ... "Chủ nhật"** (owner requirement): the explanation panel
  used "Thứ Hai" ... "Chủ Nhật"; the forecast trend chart tooltip (Results, Dashboard), the history page (target dates in
  the summary, run-date list, chart tooltip, sessions / backups / rows tables) and the SHAP trace subtitle now show the
  weekday of the forecast date (`fmtDateWd`). The model input was already the ISO weekday of the TARGET date (`dow` 1..7,
  `is_weekend`; models before 1.2.9 keep 0..6): new parity tests `test_v1212_weekday_parity.py` (all seven days, month /
  year / leap boundaries, every training row, every walk-forward fold's training rows and the rows actually passed to
  `predict()`, inference rows = forecast dates, fitted booster feature names) and `v1212-weekday.test.tsx`; existing
  frontend tests updated for the new texts.

## 1.2.11 - 2026-10-21 (duplicate rule by order status; item_code never a uniqueness criterion) [reports/release-1.2.11-20261021/FINAL_REPORT.md]

No migration (schema 9, as 1.2.10), no settings change, no change of any default. Rollback to 1.2.10 =
`rollback-version.ps1 -To 1.2.10` without a restore (same schema).

* **Pending orders are exempt from the exact-duplicate rule** (owner rule 21/10/2026; supersedes fix 7.1 of 1.2.10):
  rows of status `WAIT_TO_CONFIRM` (`connector.PENDING_STATUSES`, compared after `UPPER(TRIM())`, **with or without**
  `so_code`) are never a duplicate - the gate, the full-period validation and the D-1 control rows do not count them,
  `DROP_EXACT` keeps all of them; no order code is required or invented, rows are never merged, a repeated
  `customer_id` or other matching columns are no reason to reject them. They are counted apart (`pending_orders`: rows,
  quantity, rows without order code, rows identical in every compared column, rows identical in EVERY source column -
  informative, the sign of a possible join fan-out; BigQuery page, duplicate report Summary). Fix 7.1 blocked pending
  rows identical in every source column; they are now exempt by the owner's rule.
* **item_code is never a uniqueness criterion**: rows of every other status keep the exact-duplicate protection on the
  compared columns = the mapped columns except `item_code` (`connector.DUP_NOT_COMPARED_FIELDS`); two order lines that
  differ only in their item code (e.g. one line fanned out over the SKU's listings by a join) are duplicates. The
  status is a compared column, so a group never mixes pending and other statuses. `DROP_EXACT` keeps one row per group
  (`ROW_NUMBER` over the compared columns, deterministic) and every pending row. The D-1 aggregation and the validation
  no longer read the whole source row (1.35 GB instead of 1.70 GB on the 21/10 table); the gate still does (1.70 GB).
  Real table 01/01-20/10 (21/10 07:10 snapshot): 0 duplicate groups; 904 pending rows / 12,933 units exempt (46 groups /
  136 rows identical in the compared columns, 0 identical in every source column); comparing item_code too also gives 0
  non-pending groups.
* Tests: `test_v129h_pending_orders_grain.py` rewritten for the rule (+ proof that whether an open-hours key blocks never
  depends on its item codes), `test_v129h_real_bq_pending_grain.py` (+2 real BigQuery: an order line fanned out over item
  codes blocks; mixed statuses / status spelling; pending rows identical in every source column, with an order code and
  with a repeated customer are exempt; DROP_EXACT), `test_bq_real_semantics.py`, `test_v118_bq_ingest.py`,
  `test_bigquery.py`, `v129h-pending.test.tsx`.
* **The 6 `MULTI_ITEM` keys stay blocked (owner decision 21/10/2026).** Read-only check of the 21/10 07:10 source: each
  key = two items of the SKU that are its listings in two sales regions (source column `sales_region_code`, never the
  suffix), fulfilled by the same FC; an item's `total_open_hours` = time in status `NORMAL` or `LIMIT` that day (rebuilt
  from the item status log on 2,190 / 2,191 item-days). No JOIN fan-out, no inconsistent value, no mapping error; no
  aggregation rule exists in the source or the repository, so none is applied: the BIGQUERY training keeps stopping with
  `OPEN_HOURS_INVALID`. New regression tests `test_v1210_multi_item_open_hours.py` (the six real patterns, the other-FC
  keys, one value for valid keys, inconsistent hours detected, demand kept, training gate) and
  `test_v1210_real_bq_multi_item_regions.py` (real BigQuery on inline rows: FC from `fc_code`, statuses, quantities, the
  customer-count join changes nothing). Docs: [docs/BIGQUERY.md](docs/BIGQUERY.md) 11f, DATA-MODEL, `open_hours.py` note.

## 1.2.10 - 2026-10-21 (restore D-1: pending orders without order code compared on the whole source row; faster whole-scope reads) [reports/master-audit-20261021/FINAL_REPORT.md, release: reports/fix71-restore-d1-20261021/FINAL_REPORT.md]

Contains everything of 1.2.9 (never installed) plus the master audit of 21/10/2026 and fix 7.1. No migration beyond
1.2.9 (schema 9; upgrade from 1.2.8 runs 0007-0009), no settings change, no change of any default. Rollback to 1.2.8 =
restore the pre-upgrade backup (1.2.8 refuses schema 9), as for 1.2.9.

* **Fix 7.1 - a pending order is a duplicate only when identical in EVERY source column** (`connector._pending_raw_expr`,
  `_src_cte` column `_praw`): the 21/10 rule below exempted every pending row without order code from the exact-duplicate
  check, so a real duplicate or a join fan-out among them (rows identical in every source column) could never be found.
  Such rows are now compared on their whole source row (every column of the table / user SQL, mapped or not; the row
  never leaves BigQuery): rows that differ in any source column (e.g. another `customer_id`) are separate orders, kept and
  counted apart as before; rows identical in every source column stay exact duplicates (BLOCK stops, `DROP_EXACT` drops,
  report column `compared_on = whole source row`, `pending_no_order_code.duplicate_groups / duplicate_rows`, BigQuery page
  line). No column is used as an order key; non-pending rows keep the mapped-column rule unchanged. Cost: when both
  `order_id` and `order_status` are mapped, the gate and the aggregation read every column (production table 21/10:
  1.70 GB instead of 1.35 GB per query). Real source 21/10 07:10 (01/01-20/10, 8,979,752 rows): 0 duplicate groups;
  904 pending rows, 46 groups / 136 rows identical in the 15 mapped columns, every row a different customer, 0 identical
  in every source column. Tests: `test_v129h_pending_orders_grain.py` (+2), `test_v129h_real_bq_pending_grain.py` (+2:
  whole-row duplicates block; the customer-count join never multiplies demand), `test_bq_real_semantics.py` (inline rows
  carry a customer column), `test_v118_bq_ingest.py` (GROUP BY ends with `_praw`), `v129h-pending.test.tsx` (+1).
* **Pending orders without order code are never exact duplicates** (owner rule 21/10/2026, `connector.PENDING_STATUSES`;
  refined by fix 7.1 above):
  an order `WAIT_TO_CONFIRM` has no `so_code` yet. Rows with a NULL order reference and that status were compared like
  any row (NULL = NULL), so pending orders of different customers for the same day x SKU x FC x quantity x price looked
  like exact duplicates and the BLOCK policy stopped every D-1 / backfill read that contains them (source rebuilt 20/10
  22:18: 18 groups / 67 rows on 16/10 and 19/10, every row of a group from a different customer). The duplicate gate
  (`_dup_sql`), the full-period validation summary and the D-1 control rows now leave these rows out of the duplicate
  count; `DROP_EXACT` keeps them; they are counted apart (`pending_no_order_code`: rows, qty, identical groups / rows) on
  the BigQuery page and in the Summary sheet of the duplicate report. Every other row keeps the exact-duplicate rule
  (a NULL `so_code` with another status still compares equal). Only when both `order_id` and `order_status` are mapped.
  The expectations of the opt-in real-BigQuery test `test_bq_real_semantics.py` changed accordingly (its WAIT_TO_CONFIRM
  pair is now kept; a new non-pending NULL pair keeps the NULL = NULL check).
* **Regression tests** for the grain rules (FC only from `fc_code`, item suffixes never create or merge a key, full SKU
  codes never merged, no quantity duplicated or lost) and the pending rule: `test_v129h_pending_orders_grain.py`
  (offline), `test_v129h_real_bq_pending_grain.py` (opt-in, inline rows, 0 bytes), `v129h-pending.test.tsx`.
* **Faster whole-scope reads** (same results, measured on a copy of production with 1.36 M demand rows): three reads now
  run as ONE sequential scan (`NOT INDEXED`, as `ops_routes` 1.2.7 and `demand.fingerprint` 1.2.8) instead of the key
  index that fetched every row again: `feature_registry.coverage` 8.3 s -> 0.47 s (Feature registry page
  `GET /api/features/registry` 9.0 s -> 1.5 s on the same copy, identical response; 13.5 s median on the production PC),
  `pipeline.data_lineage` 8.6 s -> 1.0 s, `demand.load_demand` 15.3 s -> 6.2 s (now sorted in the key order: identical
  DataFrame). Test: `test_v129h_perf_scans.py`.

## 1.2.9 - 2026-10-20 (day of week 1-7, SKU open hours as a mandatory BigQuery input, roles of every D-1 column, weekday names, controlled backfill, finalized actual on the history page; migrations 0007-0009, schema 9) [reports/weekday_total_open_hours_mapping_fix.md ... reports/demandforecast_upgrade_backfill_rehearsal_20261020.md, release: reports/demandforecast_release_20261020_final_report.md]

Released 2026-10-20 from the eight source batches below (first batch text kept as written). Upgrade from 1.2.8 runs
migrations 0007, 0008 and 0009 (schema 6 -> 9, additive); rollback to 1.2.8 = restore the pre-upgrade backup (1.2.8
refuses schema 9; rehearsed). **Migration 0007** (schema 7, additive: two nullable columns of `demand_daily`); going back to
1.2.8 needs the pre-upgrade backup (1.2.8 refuses a schema newer than 6), as for 0004-0006.

* **Day of week: one convention** (`backend/app/weekday.py`): Monday = 1 ... Sunday = 7, from the calendar date itself.
  Models trained from 1.2.9 store `weekday_encoding = "ISO"` (`dow` 1-7); older models keep the 0-6 code they were trained
  with (same function, ISO - 1), so no model changes behaviour. The explanation's history days carry the ISO weekday.
  The switch `model.feature_weekday` (1.2.8) is now also on the **Field mapping** page (card "Day of week", label
  "Sử dụng thứ trong tuần khi dự báo", says "not saved" until saved; same setting as the Model configuration page).
  Root cause of "not saved": production ran 1.2.6 until 19/10 20:08 - that version has no such key and Pydantic ignored it;
  after the 1.2.8 deploy it was never saved (settings history of `model`: one save, 17/10).
* **SKU open hours (`total_open_hours`) - mandatory model input of the BigQuery D-1 source** (`backend/app/data/open_hours.py`):
  D-1 reads, per day x SKU x FC, lines without a value + MIN / MAX; stored value only when every line has one, they agree
  and lie within 0-24 (status OK); otherwise no value and status MISSING / OUT_OF_RANGE / CONFLICT - never 0, never a carried
  or averaged value; the demand itself is written as before. Features `open_hours_last` (day before the target / origin) and
  `open_hours_mean_7` (known days of the 7 before); the target day's own hours are never used. Training of the BIGQUERY source
  stops with `OPEN_HOURS_INVALID` (rows and day range per status) while any demand row of the data window is not OK; DEMO /
  Excel: not applicable. Not a user switch (`PUT /api/settings/model` refuses `feature_open_hours`: `OPEN_HOURS_MANDATORY`);
  the resolved value is stored with each training run, older models keep their list. Data identity of a run that used open
  hours also hashes them; identities recorded before keep their own column list (a D-1 reload that adds open hours does not
  make older runs "data changed"). Full-period validation reports `OPEN_HOURS_MISSING` / `OPEN_HOURS_OUT_OF_RANGE` as warnings.
* **Roles of every D-1 field and column**: key / target / mandatory input / optional input / reference (`FIELD_ROLES`); the
  mapping page lists every source column with its role, "not classified" until marked reference
  (`bigquery.extra_reference_columns`, never read, never an input, not part of the mapping hash); `REQUIRED_NOT_MAPPED` for
  open hours, `COLUMN_ROLE_CONFLICT` when one column feeds two of key / target / input. `open_hours` stays in
  `reference_mapping`, so the saved production mapping and its hash are unchanged (no re-validation caused by the upgrade).
* **Daily forecast table: weekday names** ("Thứ 2" ... "Chủ nhật") of each target date in place of the number. That number was
  `horizon_day` (position in the forecast period, 1 = first forecast day - not a weekday); it stays as the cell's tooltip.
  `/values` rows carry `weekday` (1-7). Excel export **format 6**: column "Thứ trong tuần" / "Weekday" after the date; the
  numeric "Ngày thứ" / "Day #" column is unchanged.
* Real-data facts (read-only BigQuery profile 01/01-18/10/2026): `total_open_hours` NULL for every line before 2026-03-19
  and none after; min 0, max 24; 2 day x SKU x FC keys in August with differing values. After deploying this version the
  BigQuery training stays blocked until a D-1 full reload AND an owner decision on the missing period / the 2 conflicting
  keys (or a later `window_start_date`).
* Tests: backend `test_v129_weekday_open_hours.py`, real BigQuery (opt-in) `test_v129_real_bq_open_hours.py`, frontend
  `v129.test.tsx`; earlier fixtures that simulate D-1 data now carry the open hours a 1.2.9 D-1 writes.

Second batch (19/10/2026 evening) [reports/demandforecast_comprehensive_upgrade_review.md]:

* **Controlled history backfill: preview, preview id, backup.** `POST /api/sync/backfill/preview` (button "Preview (no
  write)") runs the checks and the BigQuery read of the load. The read is read-only, dry run first, capped, with the
  exact-duplicate gate. It reports new / changed / unchanged / removed day x SKU x FC rows, the quantity before and after,
  the open-hours status each row would get and the 23:59-closed days whose actual would change. It writes no demand; the
  result is kept in `sync_state bq_backfill_preview` and audited `D1_BACKFILL_PREVIEW`.
  `POST /api/sync/backfill` now needs the `preview_id` of a READY preview of the same window, mapping and SQL. The preview
  must be at most 6 h old and is used once; otherwise `BACKFILL_PREVIEW_REQUIRED` (checked by the API and again by the
  job). The job makes a verified online backup (`backup-...-pre-backfill.zip`) right before it replaces the window; a
  failed backup gives `BACKFILL_BACKUP_FAILED` and nothing is written. The job result names the preview and the backup.
  The page enables "Re-read this window" only for the previewed dates and asks for confirmation with the counts.
  Inside the write transaction, before the DELETE, the job checks again that the preview is still READY, that no D-1
  load ran since and that the new / updated / removed counts are the previewed ones. An empty read is BLOCKED already in
  the preview. A window ending yesterday without a completion signal gets the warning `YESTERDAY_NOT_CONFIRMED`.
* **Backups are written atomically**: zip under a temporary name, `testzip`, then renamed. A failed write leaves no
  `backup-*.zip`. Backtest groups are stored as small integer codes; an error in them never stops a training.
* **Forecast & actual history: whole numbers.** The page shows, sums, sorts and exports the forecast quantity of
  `app/qty.py` (round half up, never below 0, zero allowed) - the number of the Results page. Its deviation and WAPE
  compare that number with the actual. The stored `yhat` is unchanged and still returned; the hover shows it. Model accuracy
  (backtest, quality gate, Results accuracy card) still uses `yhat`. History Excel **format H3** (same columns).
  This closes A5 of 1.2.8 (owner instruction of 19/10: integers consistently across details, totals, exports and history).
* **Backtest accuracy per group** (`ml/demand_patterns.py`, `backtest_runs.metrics_json.segments`, training explanation
  `backtest.segments`). The same walk-forward points are split by demand pattern (Syntetos-Boylan: smooth / erratic /
  intermittent / lumpy / inactive / short history, from the 91 days before each fold origin), volume tier, spike day
  (relative to the series' own history before the origin) and horizon days 1-7 / 8-15 / 16-30. Each group has model and
  baseline metrics, and the 7 / 15 / 30-day per-series total WAPE is reported. Evaluation only: no value is removed,
  clipped or re-weighted, nothing is a model input, and pooled metrics / quality gate are unchanged.

Third batch (20/10/2026) [reports/demandforecast_dq_spike_customer_20261020.md]. **Migration 0008** (schema 8, additive:
three nullable columns of `demand_daily`); same rollback rule as 0007. Every new behaviour is OFF by default.

* **Open hours are measured per item** (read-only check of the real source, 20/10): the same item has the same hours in
  every FC on a day; an item (`<sku_code>.<n>`) belongs to one SKU. (Corrected in the fifth batch: the suffix `<n>` is
  the order in which the SKU was opened for sale in the regions, not a region code; nothing is inferred from it.)
  New status **`MULTI_ITEM`**: the values of a day x SKU x FC differ only BETWEEN items (each item one value,
  item_code mapped) - still no value at the SKU x FC grain (no aggregation rule approved), so it still
  stops the BigQuery training like the other non-OK statuses. `CONFLICT` now means a disagreement not explained by the items
  (the same item with two values, or lines without item code). D-1 reads three counts more (items, item / value pairs,
  lines without item code); without the item_code mapping it behaves as before.
* **Open hours a reload would lose**: the source keeps open hours for about its last 7 months (first day with a value moved
  from 19/03 to 20/03 between the refreshes of 19/10 and 20/10). The backfill preview warns `OPEN_HOURS_WOULD_BE_LOST`
  (rows, first / last day, now missing / removed) and every D-1 / backfill result counts `open_hours_lost`.
* **Model-input start rule** `data_policy.training_start_rule` (Configuration > Data policy, default `WINDOW_START` = as
  before). `OPEN_HOURS_COVERAGE` (BigQuery source only): training, backtest, forecast panel, open-hours check, data-quality
  report and data-check start at the first STORED day with open hours, recomputed at each use (no date in the code); the
  earlier days stay stored and are still read by D-1 / backfill (read floor = `window_start_date`, mapping hash unchanged).
  Each training stores `data_window.excluded_summary` (days, rows, series, series only in the excluded days, quantity and
  its share). Status pages show the rule without scanning.
* **customer_id (OFF by default)**: optional source column `bigquery.customer_id_column` (mapping page, "" = none; part of
  the mapping hash only when set, so an unmapped installation keeps its validated state). D-1 reduces it INSIDE BigQuery to
  `customer_count`, `repeat_customer_count` (ordered the same SKU x FC in the 90 days before) and
  `repeat_interval_days_sum` per day x SKU x FC; no identifier is fetched, stored, logged or exported; NULL = unknown.
  Model switch `model.feature_customer` (default false) adds `cust_mean_28`, `cust_repeat_share_28`,
  `cust_repeat_interval_28` (known days of the 28 before the target / origin) only when the stored rows carry the counts
  (coverage rule of the optional groups). Output grain stays SKU x FC. data-check `customer_counts_consistent`.
* **Spike-aware training weights - experiment code only** (`ml/spike_weights.py`, `model.train(weights=...)`,
  `training_matrix(..., with_index=True)`): the owner's one-day / two-day / third-day hypothesis as loss weights computed
  from the days before the cutoff only; targets, features and stored data unchanged. The application's training never
  passes weights (test). Results of the bounded experiments in the report.
* Tests: backend `test_v129c_window_spike_customer.py`, real BigQuery (opt-in, inline rows, 0 bytes)
  `test_v129c_real_bq_items_customers.py`, frontend `v129c.test.tsx`; expectations of `test_v129_weekday_open_hours.py`
  (D-1 query width 17 -> 20, status counts with `MULTI_ITEM`, migration to 8) and `test_v129_backfill_history_patterns.py`
  updated.

Fourth batch (20/10/2026) [reports/demandforecast_multi_item_overforecast_20261020.md]. No migration, no change of
settings or stored demand data; one fix of the backfill preview re-check (below), otherwise evaluation code only.

* **MULTI_ITEM review workbook** (report output, not versioned): `reports/demandforecast_multi_item_review_20261020.xlsx`,
  built from read-only BigQuery rows - the two keys of 26/08 at FC BD are one FC, two item codes (`.1` with lines only
  at FC BD, `.2` with almost all lines at FC HN) and different orders; both `.2` lines are one order. The aggregation
  rule stays an owner decision. (The workbook's hypothesis "`.2` = a listing of the HN region" is withdrawn in the fifth
  batch; the original file is kept unchanged.)
* **Over / under-forecast metrics - evaluation and experiment code only** (`ml/overforecast.py`): bias, over-only,
  under-only, WAPE and forecast / actual ratio on one set of observations (undefined when the actual total is 0), the
  published whole-number rule, the normal-day label (not a spike day of `demand_patterns`; needs the day's actual, never
  a model input) and walk-forward calibration factors from earlier evaluation windows only, with a shrunk segment factor
  and a fallback to the global factor. Not used by training, forecast or publication (test).
* **Fix (backfill preview re-check, second batch code):** a regular D-1 load after the preview was recognised only by its
  one-second `synced_at`; two loads in the same second let a stale preview through (seen once in a fast full-suite run of
  `test_the_preview_is_checked_again_under_the_write_lock`). Each D-1 load now stores a unique `load_id`, the preview
  keeps it and the re-check compares both (loads stored before the change have none: same result as before).
* Tests: backend `test_v129d_overforecast.py`; deterministic same-second case in `test_v129_backfill_history_patterns.py`.

Fifth batch (20/10/2026) [reports/demandforecast_data_recovery_learning_readiness_20261020.md]. No migration, no change of
settings, behaviour or stored data; text corrections and tests only.

* **Owner rule on item codes:** the suffix of `<sku_code>.<n>` is the order in which the SKU was opened for sale in the
  regions, not a region code. The earlier wording "an item is a listing of one sales region" (open_hours.py docstring,
  the open-hours text of the feature catalog, docs, CHANGELOG of the third / fourth batch) is corrected; the code never
  parsed the suffix (now covered by tests). The 20/10 MULTI_ITEM workbook is kept unchanged; a corrected
  `reports/demandforecast_multi_item_review_20261020_v2.xlsx` (not versioned) withdraws the region hypothesis.
* **Open hours after the owner's fix** (read-only, source refresh 20/10 15:05): a value on every line 01/01-19/10/2026;
  6 day x SKU x FC keys `MULTI_ITEM` (rule pending), 0 missing / conflicting / out of range. The open_hours.py note on
  the source keeping only its last ~7 months is updated accordingly.
* Tests: backend `test_v129e_item_suffix.py` (the D-1 query only counts item codes; status independent of the item
  names; feature text), real BigQuery opt-in `test_v129e_real_bq_item_suffix.py` (inline rows, 0 bytes).

Sixth batch (20/10/2026) [reports/demandforecast_zero_hours_followup_audit_20261020.md]. No migration, no change of code,
settings, behaviour or stored data; one test file.

* **Zero open hours with orders** (931 day x SKU x FC keys of the 15:05 refresh, 25,542 units): exported for the owner's
  review (`reports/demandforecast_zero_open_hours_with_orders_20261020.xlsx`, not versioned). They stay a value: stored
  `0` / `OK`, no training stop, `0` in `open_hours_last` / `open_hours_mean_7`, never carried to a day without a value -
  now covered by `test_v129f_zero_open_hours.py`.
* Read-only facts (docs/BIGQUERY.md §11e): the 71,834-unit line of 28/08 has 19.25 open hours (not 0); `open_date` /
  `total_open_days` say nothing about days without orders; candidate availability tables of the same dataset are listed
  (meaning not confirmed, not used).

Seventh batch (20/10/2026) [reports/demandforecast_actual_finalization_20261020.md]. **Migration 0009** (schema 9,
additive: two tables + protection triggers, nothing written by the migration).

* **Finalized (frozen) actual - owner rule 20/10/2026** (`backend/app/actual_final.py`): after each successful D-1 load
  (after its commit, never failing it) every completed Vietnam business day whose stored rows trace to ONE verified D-1
  load (same loaded_at = the load's synced_at in audit `D1_SYNC`; mode SIGNAL / FALLBACK_TIME_VERIFIED / BACKFILL; the
  load's window covers the day; the load ran after the day ended) is copied SKU x FC into `actual_finals` /
  `actual_final_values` with the load's provenance, row count, total and sha256, one immediate transaction per day,
  checked then sealed. A sealed day never changes (triggers): a later reload, correction, cancellation or missing key
  leaves it as it is, and it never goes back to provisional. Days that cannot be finalized are BLOCKED with a reason and
  keep their live figure. Idempotent; a failed day rolls back alone (alert `ACTUAL_FINALIZE_FAILED`) and is retried by
  the next run. `python -m app.cli actual-finalize` = read-only dry run (also on a database before 0009); `--apply`
  finalizes. BIGQUERY only.
* **Forecast history page** (root cause: "complete" required a completion-signal D-1 that production never has, and
  the figure was always re-read from the mutable demand_daily): COMPLETE now means finalized and its figure comes from
  the frozen copy; actual total, deviation, WAPE and bias of the main cards use the finalized rows only (formulas
  unchanged); provisional and end-of-day closed rows are reported apart (`kpi.provisional` / `kpi.closed`, card "Actual
  not finalized", not model quality); `kpi.coverage` and `n_zero_absent` show the evaluation base; "No finalized actual
  yet" when there is none. Excel format **H4** (Info sheet rows appended). The 23:59 close keeps its own rule.
* `data-check`: `actual_final_sealed`, `actual_final_protection_triggers`. Tests: backend `test_v129g_actual_final.py`,
  frontend `v129g-final.test.tsx`; earlier history / migration tests updated to the new rule and schema 9.

## 1.2.8 - 2026-10-19 (explanation never loads endlessly, Results page accuracy, whole-number forecasts, day-of-week switch; includes 1.2.7; no migration, schema 6 unchanged) [reports/demandforecast_fix_and_deploy_20261019.md]

No migration and no change to stored data: going back to 1.2.6 / 1.2.7 needs no restore. Contains every 1.2.7 change
(1.2.7 was packaged but never deployed).

* **"How is this calculated" never waits endlessly.** Root causes measured on a copy of the production database:
  (1) every request first computed the data fingerprint through the key index (SQLite fetched every row again for
  `qty` / `loaded_at`): about 30-42 s per request, even for a cached explanation; (2) requests arriving while the run's
  input panel was being built (modal opened again, previous / next day) each built the same ~40 s panel and ran the
  model again in parallel - with several of them the production PC ran out of memory (> 30 min). Now the fingerprint
  is one sequential scan (`NOT INDEXED`, same hash: stored training fingerprints keep matching; a scope with
  fractional quantities keeps the original key-order statement), and one reproduction runs at a time - the others
  wait and reuse it. First explanation 125 s -> 70 s, three at once 77.6 s each -> 3.3 s, cached 30.7 s -> 2.5 s.
  The modal stops waiting after 180 s with `REQUEST_TIMEOUT` and "Try again"; closing it or choosing another day
  cancels the request and ignores its late answer. Nothing is recomputed or published by opening it.
* **Results page: accuracy card in milliseconds.** `/api/forecast-runs/{id}/accuracy` joined `demand_daily` as the
  outer loop (every row of the scope before today): 4.6-26 s; now the run's own rows are the outer loop (`CROSS JOIN`,
  same rows for every run): about 50 ms. WAPE / bias still computed from the stored values.
* **An older answer never replaces a newer one** (`useAsync`): changing the horizon or the day quickly always shows the
  figures of the last choice; the page keeps loading until that answer arrives.
* **Forecast quantities are whole numbers** (Results, Dashboard, explanation headline, `/values` `forecast_qty`,
  `/summary`, Excel export of a run): round half up of the stored value, never below 0 (`backend/app/qty.py`); every
  total is the sum of the rounded daily values. The stored `yhat` and every accuracy figure are unchanged. Not changed
  yet: the "Forecast & actual history" page (its deviation and row WAPE are computed from the stored value; showing a
  rounded forecast next to them needs an owner decision).
* **Day-of-week feature switch** `model.feature_weekday` (Configuration > model): `dow` + `is_weekend` of the TARGET
  day, separately from the other calendar features. Not saved (every configuration before 1.2.8) = as before, so the
  model in use and older models keep their exact feature list; a change applies from the next training. Training,
  backtest and forecast (RECURSIVE and DIRECT) share one definition (`calendar_names`).
* Not done (blocked, see the report): `total_open_hours` as a required model feature (no approved aggregation /
  future-value rule; `demand_daily` has no such column - needs a migration and a full D-1 reload) and free mapping
  of every D-1 column with roles (needs a storage decision, a D-1 query change and a reload).
* Tests: backend `test_v128_fixes.py` (29), frontend `v128.test.tsx` (10); `test_v111.py` export check now expects the
  whole number shown on the page.

## 1.2.7 - 2026-10-19 (dashboard load hotfix; no migration, schema 6 unchanged; not deployed, owner approval pending) [reports/demandforecast_v126_post_deployment_operations.md, reports/demandforecast_v127_readiness_review.md]

No migration and no settings change: going back to 1.2.6 needs no restore.

* **System status no longer reads `demand_daily` row by row.** The freshness aggregate of `system_status()` (every page
  through `/api/system/status`, and `/api/dashboard`) used the primary-key index, which does not hold `loaded_at`, so
  SQLite fetched every row of the scope again: 1.5 M page reads (6.2 GB through the OS cache) per call, 7.5 s on a warm
  copy of the production database and 45-66 s on the production PC. It is now one sequential scan (`NOT INDEXED`) that
  also gives the model-window figures: 55 k page reads (225 MB). Same values (old statements kept as the reference in
  `test_v126_status_perf.py`); no schema, API or business-rule change.
* **Dashboard page loads part by part and computes the status once.** The page no longer calls `/api/dashboard` (which
  computed the status a second time, in parallel with the shell's `/api/system/status`): it uses the shell's status,
  asked again when the page opens and shared with a request already running, and loads the forecast card from
  `/api/forecast-runs/{id}/summary?horizon=min(h, run max)&limit=10` (same figures; already allowed by the read-only
  proxy). Header at once; each card shows its own loading state or error; nothing shows 0 or "needs configuration"
  in place of data. `/api/dashboard` is unchanged for other callers.
* Measured on an isolated copy of the production database (same PC, before and after measured back to back): dashboard
  content 60.6 s -> 3.5 s (median), page complete 60.6 s -> 5.3 s, server CPU per page open 83 s -> 5.3 s, read
  operations per page open 3.1 M -> 0.11 M (12.1 GB -> 0.42 GB). The first open after a server start (cold cache) still
  takes about 20 s.

## 1.2.6 - 2026-10-18 (end-of-day forecast backup + 23:59 actual close + 90-day backup retention; new flows OFF by default; not deployed, owner approval pending) [reports/demandforecast_v125_eod_backup_actual_finalization.md, reports/demandforecast_v126_blocker_resolution_release_rehearsal.md]

Rules in [docs/LICH-SU-FORECAST.md](docs/LICH-SU-FORECAST.md) sections 10-14.

* Migration **0005** (additive, schema 4 -> 5): `forecast_eod_snapshots` / `forecast_eod_snapshot_values` and
  `actual_closes` / `actual_close_values`, with immutability triggers. No existing table or row changed (verified on a
  copy of the production database: 8 table fingerprints identical before / after).
* Migration **0006** (schema 5 -> 6): table `forecast_eod_snapshot_retention` and the two 0005 triggers that refused
  every DELETE on the backup tables replaced, in the same transaction, by triggers that refuse every DELETE except the
  90-day retention path (owner-approved trigger change, B1). Also refuses `INSERT OR REPLACE` over an existing key on
  the five 1.2.6 tables (REPLACE deletes without firing delete triggers). No row is changed or deleted by the
  migration.
* **90-day retention of the end-of-day backup** (owner decision 18/10/2026; `eod_retention.py`, CLI `eod-retention`,
  `scripts\eod-retention.ps1`, packaged).
  - Expired = business date (Vietnam) < today - 90 days; a snapshot exactly 90 days old is kept. A snapshot still
    shown as backup for a run date inside the 90 days is held.
  - Dry run by default (read-only plan with `plan_id`); deletion only with `--apply --plan <plan_id>` of the reviewed
    plan, after a verified backup; one transaction per snapshot; permanent record per deleted snapshot + audit; a
    failure rolls that snapshot back and stops the run (ERROR alert `EOD_RETENTION_FAILED`).
  - The database refuses any deletion younger than 90 days or without a permit of the same connection. Never touches
    forecasts, the D+1 history or actual closes. Not scheduled: an operator step.
  - After a snapshot is deleted, a run date that only had that backup shows no forecast (never 0).
* **Schedule configuration of the two day-end flows** (owner request 18/10/2026 15:4x; schedules page, one card each).
  - Persistent switch, time and timezone (`eod_timezone` / `close_timezone`, only `Asia/Ho_Chi_Minh` accepted),
    defaults defined once in `ScheduleSettings` (OFF, 23:55 / 23:59) and returned as `defaults`; last configuration
    change (`config_updated`) and scheduler runtime state (`REGISTERED` / `NOT_REGISTERED` / active job).
  - Validation (422, nothing saved): HH:MM between 20:00 and 23:59, Vietnam timezone only, the two flows never at the
    same minute (also refused in the UI before sending).
  - Switching `eod` / `close` ON is kept only when the running scheduler confirms it (`Scheduler.reload()`); otherwise
    it is switched back OFF with an audit entry and the API answers 409 `SCHEDULE_NOT_REGISTERED`: no false ON.
  - Dry run `GET /api/schedules/{eod|close}/preview` (button "Chạy thử (không ghi)"): what the next run would record
    today, computed read-only with the job's rules (no job, no write, no BigQuery). Not reachable through the remote
    link (proxy unchanged: 403).
  - No time is hard-coded in the logic any more (`actual_close.close_day` takes `close_time`); texts say "cuối ngày" /
    "end of the day" instead of "23:59".
* **End-of-day forecast backup** (job `EOD_FORECAST_SNAPSHOT`, flow `eod`, 23:55 Vietnam time, **OFF by default**).
  - Copies the next 7 forecast days (S+1..S+7) of the official session of the newest run date <= S.
  - COMPLETE only when every series has all 7 days, verified in the same transaction. Otherwise the snapshot is
    INCOMPLETE / NO_SOURCE without any value, with a WARNING alert.
  - A failed verification (`EOD_SNAPSHOT_VERIFY_FAILED`) rolls back, stores nothing and ends the job FAILED with an
    ERROR alert; it is **not retried automatically** (earlier text of this entry said it retried: corrected).
  - One snapshot per scope and day. A complete one is never changed.
  - Waits for a running training / forecast job. Never trains, forecasts, publishes or reads BigQuery.
* **Backup in the history**: a run date WITHOUT an official session shows the D+1 of the newest COMPLETE snapshot that
  covers it.
  - Labelled "Dự phòng" with the snapshot day, time made and source run. Chart: dashed segment.
  - New filter `forecast_source`; new columns at the end of the Excel sheets (format H2).
  - The official forecast always wins. No covering snapshot = an empty day, never 0.
* **Actual close at 23:59** (job `ACTUAL_CLOSE`, flow `close`, 23:59 Vietnam time, **OFF by default**).
  - Revision 1 is an independent copy of the actual shown at the close (D-1 if loaded, else the last D0 snapshot). It
    covers only the SKU x FC rows present in the source; a day without data is CLOSED_NO_DATA, never 0.
  - Without the source's completion signal the day is "Đã chốt – cần xác minh" (CLOSED), never "Đã hoàn tất".
  - Late data (after each D-1 load and in each close job, last 14 days) appends a revision with before / after totals
    and changed / added / removed counts. Revisions are immutable and consecutive.
  - The figure shown, the deviation and the WAPE formula are unchanged: the close only adds the status and the trace.
* **WAPE during the day:** unchanged, still recomputed after each D-0 read (owner accepted cumulative vs full-day).
  Pinned by a regression test against `ml/metrics.py`.
* **Schedule:** the two day-end jobs carry the business date of their slot (Vietnam date).
  - Yesterday's missed slot is caught up once; older days are recorded as missed.
  - Slots before this version first ran are never run (`sync_state` `flows_first_seen`).
  - Times must be 20:00-23:59.
  - D-0 / D-1 / training schedules unchanged.
  - Both day-end flows are **OFF by default** (owner decision 18/10/2026): switched on on the Schedules page only after
    the post-deployment check. A stored schedule without their keys (every installation upgraded from 1.2.5) reads OFF;
    the migrations write no setting; a saved choice is kept.
* `data-check`: 6 new checks (`eod_snapshot_complete`, `eod_snapshot_values_match_source`, `actual_close_revisions`,
  `eod_snapshot_retention_due` (WARN), `eod_snapshot_retention_records`, `eod_backup_protection_triggers`).
* Changed defaults: new schedule keys `eod_enabled` / `close_enabled` = **false**, `eod_time` = 23:55,
  `close_time` = 23:59.
* Storage: about 11.8 MB per day for the backup with the current 17,127 series; about 1.1 GB with the 90-day retention
  run regularly.
* Rollback to 1.2.5 = restore the pre-upgrade backup (schema 6) with **1.2.5's** `restore.ps1`, then
  `rollback-version.ps1 -To 1.2.5`; everything written after that backup is lost (kept in the automatic `pre-restore`
  backup).

## 1.2.5 - 2026-10-18 (Forecast & actual history D+1 + UI redesign, released together) [reports/demandforecast_v125_history_ui_20261018.md]

### A. Forecast & actual history (new page `/forecast-history`, rules in [docs/LICH-SU-FORECAST.md](docs/LICH-SU-FORECAST.md))

* Migration **0004** (additive, schema 3 -> 4): `forecast_history_sessions` / `forecast_history_values` (immutable) and
  `forecast_history_days` (official session per scope and run date; only the pointer moves, audited). No existing table
  or row changed; forecast, model, snapshot, job, settings and scheduler unchanged.
* Each published forecast run is recorded right after its commit (never inside it: a history failure cannot undo a
  forecast; alert `FORECAST_HISTORY_CAPTURE_FAILED`), only its D+1 values (target = run date + 1, Vietnam date of the
  job start / publish). The newest valid session of a run date is official; a session that started earlier never
  replaces a newer one; a run without D+1 values replaces nothing. Idempotent retry from the immutable runs at the
  next publish, at app start and with `python -m app.cli history-reconcile`. Runs published before 1.2.5 are recorded
  from their stored values (`RECOVERED`), nothing is invented for days without a run.
* Actual is read when shown (never stored with the forecast, never changes it): loaded D-1 day (no row = 0 on a loaded
  day, as in the training panel), else the latest D0 snapshot, else "no actual data yet" (never 0). "Complete" only when
  the D-1 load of that day ran on the configured completion signal; otherwise "Provisional" - on production no signal
  is configured, so every actual is provisional and the page says why.
* Page: own menu entry; run date and forecast date shown apart; filters (run date / range, FC, SKU or name without
  accents, actual status) shared by KPI (stored forecast, actual available, deviation, WAPE = sum|F-A| / sum A on the
  rows that have an actual, "Tạm tính" marks), chart (`CompareChart`: blue forecast, orange actual, gaps never joined,
  hollow provisional points), sessions (official + traced others), paged SKU x FC table (11 columns, server sort) and
  Excel (format H1, all filtered rows, refused - never cut - above 1,000,000 rows).
* API (GET only): `/api/history/overview|summary|rows|export.xlsx`; the read-only remote proxy (1.2.5) allows exactly
  these. `data-check`: 5 new `forecast_history_*` checks.
* Tests: backend `test_v125_forecast_history.py` (20), frontend `v125-history.test.tsx` (8).

### B. UI redesign (scope D)

No API, SQL, forecast formula, scheduler condition, permission or data change. Design system in
[docs/UI-DESIGN-SYSTEM.md](docs/UI-DESIGN-SYSTEM.md).

* New dependency **lucide-react 1.48.0** (ISC, pinned; the project had no icon library): one semantic icon set
  (`components/icons.tsx`), notice in [docs/THIRD-PARTY-NOTICES.md](docs/THIRD-PARTY-NOTICES.md). Emoji / bare tick
  glyphs used as controls replaced (calendar button, close buttons, yes / no marks).
* Tokens for colour (fixed meanings: blue primary + forecast, orange actual, green / amber / red / blue states, purple
  DEMO; text pairs >= 4.5:1), type scale, spacing, radius, shadow, icon sizes; every status badge, alert and banner
  carries an icon next to its text.
* Shell: sidebar with icons and a clear current page, collapsible on desktop (per-browser choice), drawer below 900 px;
  sticky top bar; skip link; visible keyboard focus.
* Shared components: `PageHeader` on all 16 pages (title, purpose, actions; kept while loading / failing), `Card` /
  `Stat` icons, `FilterBar` (filters in effect + clear), `SearchInput`, `Pager`, `IconButton`, `YesNo`, `Empty` with
  guidance, spinner `Loading`, `Confirm` labelled + Escape; production-affecting buttons marked with a shield icon and
  tooltip (confirmations unchanged).
* Tables: sticky distinct header, row hover, tabular numbers, SKU on one line, wrapping product names, frames that
  scroll; Results no longer cuts off the "how it was computed" column. Chart drawn in real pixels: dates never overlap,
  the last date is always labelled, value labels sized to the largest total, tooltip box, a dot per day.
* Small fixes found in the review: `.alert.error` (not usable model, empty feature groups) had no style; the Features
  page coverage line was Vietnamese only; SQL source column headers and "line" were not translated.
* Tests: `v125.test.tsx` (11): all routes render with header + active sidebar item, every button named, icons hidden
  from screen readers, contrast of token pairs, no emoji icons, filter count / clear, sidebar collapse with and without
  storage, drawer, dialog, chart labels. Existing tests unchanged (86 -> 97 passed).

## 1.2.4 - 2026-10-17 (explanation survives a reload of identical data, product names + search, D-1 / D-0 switches) [reports/demandforecast_v124_history_names_schedules_20261017.md]

Database schema unchanged (3); settings: new keys `bigquery.product_names_table / _key_column / _name_column` (defaults
`dim_sku` / `sku_code` / `product_name`, ignored by 1.2.3: rollback needs no restore). Cause of the empty "How was the
forecast produced?" and "Demand history and Excel export" areas: the manual D-1 of 17/10 19:58 rewrote every row with
identical values; the data fingerprint includes `MAX(loaded_at)`, so the published run was declared "data changed".
Package built 2026-10-17 22:30 from local commit 1750f8d (SHA-256 030418A5...1F2D; QA 418 + 7 real BigQuery + 86 vitest
+ build; the first 1.2.4 build from addbfb9 was only rehearsed and is kept as `...-superseded-20261017-223024`).
Rehearsal with its own Quick Tunnel 34/34. Deployed 22:52-22:59 (backups backup-20261017-225247-manual.zip +
-225648-cli.zip): shared link, proxy (pid 13024) and cloudflared (pid 31076) kept; the link answered 502 for ~130 s
(22:56:47-22:58:58). Then on production: TRN-20261017101340-EEDA47 attested from backup-20261017-193147-manual.zip
(SAME_CONTENT, 1,349,388 rows), product names read (9,657 / 9,657 SKUs, 22.9 MB), D-1 and D-0 switched ON
(owner request; times unchanged). Demand data unchanged; no job, training or forecast was started.

* Data identity (`data/identity.py`): SHA-256 of the values the model reads, per day and per window, never loaded_at.
  Stored with each training run; explanations (calculation, history + Excel, TreeSHAP trace) and the model page's
  backtest points accept a reload with identical values (`SAME_CONTENT`), name the changed days otherwise. Older runs:
  `app.cli attest-training-data --training-run <id> --backup <zip>` (only from a backup whose fingerprint equals the
  run's). The cache of explanations includes the verdict.
* Explanation speed (the remote link cuts a request after 100 s): the run's panel / classification / model are built
  once per run and content version (not once per series; ~40 s on the real data), the fingerprint is computed once per
  check; a D-1 that only adds days after the window keeps them. Measured on a production copy: first explanation
  ~90 s (cold, copy on C:), next series ~19 s.
* Product names: `bq/product_names.py`, one name per SKU from `dim_sku` (ambiguous / missing -> "Chưa có tên sản phẩm"),
  refreshed after each D-1 or by hand (`POST /api/bigquery/product-names/refresh`, `app.cli product-names-refresh`).
  Results: name column, keyword search (`q`: parts of SKU / name, case- and accent-insensitive, all words, combined
  with the FC / SKU filters; totals and pages follow it). Excel export (format 5): "Product name" after the SKU,
  source + read time on the Info sheet; rows and numbers unchanged.
* Jobs page: D-1 and D-0 switches (existing `PUT /api/schedules/{flow}`, readiness checked), showing only the saved
  state; disabled on the read-only remote link.
* Tests: `test_v124_history_names_schedules.py` (13), `v124.test.tsx` (6); export column positions in test_v111 /
  test_v112 shifted by one (product name inserted after the SKU, format 5).

## 1.2.3 - 2026-10-17 (P0: SOURCE_NOT_READY explained, effective flow state, manual training not tied to schedules) [reports/demandforecast_v123_p0_source_not_ready_20261017.md]

Database schema unchanged (3); no new setting (rollback to 1.2.2 needs no restore). Root cause of the skipped manual
trainings JOB-20261017121625-661B96 / -121820-57FB9B / -122150-90EEDA (19:16-19:22 VN): the BigQuery field mapping was
saved at 17:32 (unit_price OPTIONAL -> REQUIRED); a mapping save always switches production mode off and changes the
mapping hash (new full-period validation + activation needed). The job reported a bare code after ~35 s of data
fingerprint, and the Jobs page showed "On - loaded by the scheduler" for the training flow from its switch alone.
Package built 2026-10-17 20:21 from local commit 87f6fce (SHA-256 39C1DA4A...3410; QA 405 + 7 real BigQuery + 80 vitest
+ build). Rehearsal with its own Quick Tunnel 22/22 (one check re-run with Python to read the 409 body). Deployed to
production 20:32-20:37 (deploy-upgrade.ps1, backups backup-20261017-203230-manual.zip + -203501-cli.zip): shared link,
proxy (pid 13024) and cloudflared (pid 31076) kept; the link answered 502 for ~87 s (20:35:00-20:36:28). Data and
settings unchanged by the deploy; rollback to 1.2.2 needs no restore.

* `SOURCE_NOT_READY` now says since when and by which saved change production mode is off and how to fix it (settings
  history); `BQ_VALIDATION_REQUIRED` names the mapping hash. The training checks the BigQuery source BEFORE the data
  fingerprint.
* A manual training (Overview, Model performance, Jobs) on a BigQuery source that is not ready is refused at once
  (409 + reason), no skipped job is created. The schedule switches never block a manual run: "Run once now" of the
  training flow ignores the schedule-only condition "waits for today's D-1" (`manual_readiness` in `/api/schedules`).
* Jobs page and `/api/scheduler/status` (`flow_states`): the EFFECTIVE state per flow (ON / ON_NOT_READY / ...) with
  the reason, never the switch alone.
* Mapping page: confirmation before a save that switches production off, message after it, permanent note of the
  production state (`production_switched_off` in the save response).
* "Disable production mode" keeps the active source (it used to switch to DEMO silently) and asks for confirmation.
* Tests: conftest keeps process-wide temporary `DF_DATA_DIR` / `DF_STORAGE_CONFIG`, so a test that calls
  `monkeypatch.undo()` can never resolve the real installation (incident 17/10 19:49: one settings write reached the
  live database, see the report).

## 1.2.2 - 2026-10-17 (P0: BigQuery end to end, quality gate = assessment, best evaluated candidate) [reports/demandforecast_v122_p0_bigquery_20261017.md]

Database schema unchanged (3); settings: new key `quality.below_threshold_policy` (ignored by 1.2.1: rollback needs no
restore, checked). Root cause of "DEMO on the dashboard": the quality gate was a publish switch, so no BIGQUERY run was
ever published (WAPE 0.807 > 0.60), and the Results page opened the newest run of ANY source (an old DEMO run).
Package built 2026-10-17 18:30 from local commit 7053999 (SHA-256 7AA7D910...0F95; QA 405 incl. real BigQuery + 75
vitest + build). Deployed to production 18:53-18:57 (deploy-upgrade.ps1, backup backup-20261017-185319-manual.zip) after
an isolated rehearsal with its own Quick Tunnel (17/17 checks): the shared link, the read-only proxy and cloudflared kept
running (same PIDs, same URL); the link answered 502 "app down" for ~82 s during the restart. Data and settings
unchanged. Publishing the waiting BIGQUERY run (TRN-20261017101340-EEDA47) is left to the owner ("Use this model").

* Quality policy `quality.below_threshold_policy` = `PUBLISH_WITH_WARNING` (owner decision 17/10/2026; changed default)
  or `BLOCK` (behaviour before 1.2.2). Thresholds and gate results unchanged and shown honestly. A technically sound run
  is used with a warning (`FORECAST_PUBLISHED_WITH_WARNING`, WARNING alert + audit); blocking only for technical reasons
  (no data / too short history, stale data policy, forecast not computable, BigQuery not ready). Never a DEMO fallback.
* Candidate selection on the SAME backtest points: LightGBM (+ fallback rules) vs the 28-day baseline, lower pooled WAPE
  wins (tie / undefined WAPE keeps LightGBM). A selected baseline is published as `BASELINE_MOVING_AVERAGE` (version
  `BL28-...`, no model file; explanation and extension supported). Selection, rejected candidate and reason are stored.
* Assessment stored per run (`quality_gate.assessment`): technical / quality (PASS, BELOW_THRESHOLD, NOT_EVALUATED) /
  confidence (NORMAL, LOW) / usage (USABLE, USABLE_WITH_WARNING, NOT_USABLE); APIs `/api/training-runs*`,
  `/api/forecast-runs*`, `/api/system/status` (`forecast_state`) carry it; lineage of the data used on the forecast run.
* A model in use is still never replaced automatically (review + "Use this model"); "Use this model" also publishes a run
  rejected before 1.2.2 / under BLOCK only for thresholds or confidence, without retraining, when the data is unchanged.
* UI: Results opens on the newest run of the ACTIVE source (other sources labelled "other source", never the default);
  Overview says "No forecast from BIGQUERY yet" with the cause; D-0 snapshot history opens on the active source;
  assessment box (Overview, Results, Model performance); policy selector in Configuration.
* Changed defaults: `quality.below_threshold_policy="PUBLISH_WITH_WARNING"` (new key; production never saved the
  `quality` section, so the new default applies there as soon as 1.2.2 runs).

## 1.2.1 - 2026-10-17 (D-0 own mapping + real BigQuery validation, training follows today's D-1, read-only remote link) [reports/demandforecast_v121_d0_d1_remote_20261017.md]

Database schema unchanged (3); settings: new key `bigquery.d0_mapping` (ignored by 1.2.0: rollback to 1.2.0 needs no
restore, checked). Package built 2026-10-17 16:46 from local commit 94fd17b (SHA-256 1BE9E270...4DC7; QA 391 incl. real
BigQuery + 69 vitest). Deployed to production 2026-10-17 16:48-16:52 (deploy-upgrade.ps1, backup
backup-20261017-164813-manual.zip); data and every settings section unchanged. Before the deploy the training catch-up
policy was set to SKIP (owner's instruction), so today's missed 09:00 slot was recorded SKIPPED, no training ran. D-0
SQL / key policy / schedule untouched (D-0 still OFF, SQL_NOT_VALIDATED until a version is validated).

* D-0 feed: its own mapping `bigquery.d0_mapping` (SKU, FC, quantity, day; optional order id / update time), edited on
  *SQL sources -> D-0 -> D-0 mapping* (`GET/PUT /api/bigquery/d0-mapping`, suggestion from the real schema
  `POST /api/bigquery/d0-mapping/suggest`). The D-0 SQL output / table no longer needs the D-1 columns, names or partition
  column. Saving it never touches the D-1 mapping, hash or production mode.
* D-0 validation = dry run + output check against the D-0 mapping + a REAL execution of today's aggregate (nothing
  written); the validation records the SQL sha256 and the D-0 mapping hash. A mapping / key change makes the version
  stale (`D0_REVALIDATE_REQUIRED`, job SKIPPED with that reason); validations recorded by 1.2.0 must be redone.
* D-0 job: only rows of today (Vietnam, `@day`) count; rows of another day / without day / SKU / FC / quantity are counted
  by reason; duplicates measured on today's rows; `forecast_match` (series and quantity without a forecast for today) in the
  job result. Never writes `demand_daily`; never falls back to the D-1 table. Changed: in SQL mode rows of another day were
  summed with a warning before; now they are excluded (OTHER_DAY).
* Daily training on BIGQUERY follows today's successful D-1 - scheduled OR manual (not a backfill) ending yesterday. Before,
  only the scheduled D-1 counted, so a successful manual D-1 still left the training "waiting for D-1". Readiness shows the
  D-1 of today (`D1_TODAY_SUCCEEDED`, `TRAIN_WAITING_FOR_TODAY_D1`, `TRAIN_WAITS_FOR_D1`); quality gate unchanged.
* Readiness reasons and notes show their detail in the UI; `SQL_NOT_VALIDATED` lists the status of each version.
* BigQuery error "Not found: Table ... in location X" is `BQ_NOT_FOUND` (was misreported as `BQ_LOCATION_MISMATCH`).
* Remote read-only link (no app change needed, works with 1.2.0): `Start-DemandForecast-Remote.bat` /
  `Stop-DemandForecast-Remote.bat`, `scripts/remote/remote-access.ps1` (Cloudflare Quick Tunnel, cloudflared downloaded from
  the official release with SHA-256 + signature check) and `scripts/remote/readonly_proxy.py` (GET/HEAD only, allow-list,
  local paths removed, rate limit). Guide: `REMOTE_ACCESS_GUIDE.md`.

## 1.2.0 - 2026-10-17 (L7_direct strategy, quality-gate exception record, D-1 / D-0 source tables, feature groups) [experiments/final_release_20261017/]

Database schema unchanged (3): rollback to 1.1.9 / 1.1.8 needs no restore. A DIRECT model published with 1.2.0 is
displayed by older versions but cannot be explained or extended by them (they refuse it; see docs/VAN-HANH.md).
Package built 2026-10-17 01:56 from commit 577b925 (SHA-256 2343261C...F666; QA 324 + 66 passed); isolated rehearsal on a
copy of the real DB with prices passed (upgrade, price training, exception release, restart, rollback, restore).
Deployed to production 2026-10-17 08:16 (deploy-upgrade.ps1, backup backup-20261017-081320-manual.zip); price mapping
saved and D-1 full reload 01/01-16/10 with prices (coverage 99.98%). Production training / model release not done yet
(training on production not authorised in that session); no model in use for the BigQuery scope.

* Forecast strategy `model.forecast_strategy`: RECURSIVE (default, every earlier model, DEMO) | DIRECT (experiment
  L7_direct, 16/10/2026). DIRECT = one LightGBM model for every horizon day: features at the forecast origin (data before
  it only), calendar of the target day and the horizon; trained on `direct_origins` (12) origins every
  `direct_origin_step_days` (7) days. Horizons above the backtest horizon are refused (DIRECT_HORIZON_EXCEEDS_TRAINING).
  Production implementation reproduces the experiment harness exactly (0 difference, 7 folds, real data).
* Quality gate: a run rejected only on the metric thresholds keeps its model file for review. One such run can be
  published with `POST /api/training-runs/{id}/release-with-exception` (approver, business reason, review date, restated
  WAPE / bias, `EXCEPTION-<run id>`); recorded in `quality_gate.exception`, the audit log and a WARNING alert. The
  standard thresholds are never changed; every later run goes through the normal gate.
* BigQuery: separate D-1 / D-0 source tables (`bigquery.d0_table_id`, new), metadata-only checks, saved only after a
  passed check; the D-1 table cannot change while production mode is on. The D-0 feed in TABLE mode now reads the D-0
  table (before: the D-1 table, which never has today's rows). D-0 readiness needs a passed D-0 table check.
* Feature groups in Configuration: Historical demand (lags + rolling) and Price (quantity-weighted unit price); at least
  one on (FEATURE_GROUPS_EMPTY). Each training run records the groups (switch / used), the strategy and a configuration
  fingerprint.
* Price group: owner decision 17/10/2026, ON for the release model (`model.feature_price = true`, saved explicitly). A
  group that is on but has no data in the scope is still left out of a training (recorded `used: false`, reason
  `NO_DATA`); for BigQuery the price exists only after mapping `unit_price <- sales_price` and a full reload. Tests
  `test_v120_price.py`: mapped price -> demand_daily (missing price stays NULL) -> registry -> DIRECT training (trees
  split on the price) -> published forecast and explanation read the last known price; the switch survives a restart,
  a BigQuery load, other settings saves and a 1.1.9 settings row. Backtest on real data (7 folds): demand only WAPE
  0.805953 / bias +0.068976, demand + price WAPE 0.808117 / bias +0.071829 (no gain from these two price features).
* Scheduler: a tick blocked by a long write transaction is deferred with a WARNING (SCHEDULER_TICK_DEFERRED) instead of
  an ERROR "database is locked".
* Changed defaults: `bigquery.d0_table_id` (new key) = `lakehouse-prod-394907.gold_buymed_vn2.demand_planing_lightgbm_D0`.

## 1.1.9 - built and deployed 2026-10-16 16:31 (Vietnam time) (audit + BigQuery ingest + storage/release) [demandforecast_v119_production_ingest_training_20261016_171500.md, demandforecast_audit_v118_20261016.md, demandforecast_bq_ingest_20261016.md, demandforecast_storage_release_20261016.md]

Package `DemandForecast-1.1.9-win64-portable.zip`, built from the release commit (tag `v1.1.9`). Database schema unchanged (3): rollback to 1.1.8 / 1.1.6 needs no restore.
First BigQuery production load 16/10/2026 16:43-16:49 (source BIGQUERY, 01/01-15/10: 1,347,346 day x SKU x FC rows, 41,722,635); first training on real data REJECTED by the quality gate (WAPE 1.017, bias +0.399), no model in use for the BigQuery scope.

Storage / release / VPS preparation (late afternoon; tooling and docs, no change to forecasting, BigQuery or schedules):
* `scripts\release.ps1`: clean commit -> QA (`run-tests.ps1`) -> package -> verification (SHA-256, `VERSION`,
  `BUILD-INFO.json`) -> retention plan. A failed QA builds nothing.
* `scripts\build-package.ps1`: records version, git commit, dirty flag and a source fingerprint (`BUILD-INFO.json` in the
  package, manifest); refuses a dirty tree unless `-AllowDirty`; the same sources are not rebuilt ("Up to date"); an
  existing package of the same version is never silently replaced (`-Force` renames it `...-superseded-<time>`); the
  staging folder `dist\DemandForecast-<version>\` is removed after zipping (`-KeepFolder`).
* `scripts\prune-artifacts.ps1`: retention of `dist\` / `release\` (keeps the running version, the `-Keep` rollback
  version and the newest one); a folder is removed only when every file is identical (SHA-256) in its package; dry run
  unless `-Apply`; never touches installed versions, data or backups.
* Cleanup 16/10/2026: project 6,876 MB -> 988 MB; `dist\` keeps 1.1.8 (running) and 1.1.6 (rollback) packages.
* `scripts\vps\`: Linux VPS kit (artifact build, `install-server.sh`, `deploy.sh` with SHA-256 / schema guard / online
  backup / health check / automatic switch-back, `rollback.sh`, systemd unit, Caddy example, `app.env.example`).
  Prepared, NOT run on Linux yet.
* `app.cli` "is the app running" check also works off Windows (signal 0), so a second `serve` / a `restore` on the
  running app is refused on Linux too.
* Docs: `docs/PHAT-TRIEN-QA-PHAT-HANH.md`, `docs/TRIEN-KHAI-VPS.md`; `.gitignore` ignores `*.tar.gz` artifacts.

BigQuery ingest (afternoon):
* Exact-duplicate gate on the RAW source rows, BEFORE aggregation, in the D-1 sync, the full-period validation and the
  new dry run: rows equal in every mapped column (BigQuery GROUP BY on native values: NULL = NULL, no text
  serialisation). Counts `duplicate_groups` / `duplicate_rows` / `extra_duplicate_rows`. With the default policy BLOCK
  the load stops with `BQ_DATA_DUPLICATES` and nothing is written.
* Downloadable duplicate report `<reports_dir>/bigquery-duplicates/bq-trung-lap_<start>_<end>_<time>.xlsx` (sheets
  Summary, Duplicate_Rows with every row + `duplicate_group_id` / `duplicate_occurrence`, Duplicate_Groups); never
  overwritten; CSV fallback when the workbook cannot be written. API: `GET /api/bigquery/duplicate-reports[/{name}]`.
* Mapping is checked against the live source before any data query (`BQ_MAPPING_INVALID` with the field list); the
  aggregated day x SKU x FC rows are checked before writing (`BQ_AGGREGATE_INVALID`, nothing turned into zero).
* New "Kiểm tra trùng & thử tổng hợp (không ghi)" on the BigQuery page (`POST /api/bigquery/ingest-check`): every
  step of the next D-1 load, read-only comparison with the stored days, nothing written.
* Changed default: history feed `sql_sources.history.key_duplicate_policy` BLOCK -> **SUM_ALL** (several lines of one
  order x SKU x FC x day are summed; business rule confirmed 16/10/2026). D0 feed unchanged. Takes effect only where
  `sql_sources` was never saved (true on the real DB on 16/10/2026).
* Opt-in real-BigQuery test on inline rows (`backend/tests/test_bq_real_semantics.py`, `DF_REAL_BQ=1`, 0 bytes).

Audit (morning):

* D-1 sync: a read that returns no rows while the app holds rows for that window no longer deletes them; the job
  stops before any write with `SOURCE_INCOMPLETE` (reason `EMPTY_READ`), retries, then fails with an alert.
* Data schedules page: a job that SUCCEEDED while its result was REJECTED / FAILED (e.g. training rejected by the
  quality gate) shows that outcome; "Run once now" follows the job until it ends, blocks a second click meanwhile,
  re-reads the page afterwards and says when a job of the flow was already running. API: each job row of
  `/api/schedules` carries `result_status`.
* Docs corrected against the code: full reload scope, `BQ_AUTH_MISSING` retry, D-1 cost on an unpartitioned table,
  training outcome vs job status, D-1 missed days, `NO_NEW_DATA` with BigQuery, cancelled-order rule for BigQuery,
  broken `STORAGE_NOT_FOUND` row; verified facts of the real source table (docs/BIGQUERY.md section 12).

## 1.1.8 - built 2026-10-16, deployed 2026-10-16 08:34 (Vietnam time) [demandforecast_v118_schedules_report_20261016.md, docs/TRIEN-KHAI-1.1.8.md]

Package SHA-256 `0DFDEC86042767AB5E8A8545C990BEF5D2E8B87AB465A970F1642D4DB9F15EE0`. After the deployment the user switched
D-0 back on (DEMO, every 2 h 08:00-18:00); see Part II of the report.

* Separate schedules for the automatic flows, each with its OWN switch: D-1 closed days (`schedule.d1_enabled`),
  D-0 today (`schedule.d0_enabled`) and daily training (`schedule.train_enabled`). The single global switch
  `schedule.enabled` is no longer used for planning (kept only for rollback compatibility).
* New page **Lịch chạy dữ liệu / Data schedules** (`/schedules`): one card per flow with switch, times, time zone,
  readiness and reasons, last run / result, next runs, log, *save times*, *switch on/off*, *run once now*. Config page,
  Jobs page and Source SQL page now link to it (no duplicated controls; the old D0 toggle on the SQL page is gone).
* API: `GET /api/schedules`, `GET|PUT /api/schedules/{d1|d0|train}`, `POST /api/schedules/{flow}/run`. Switching ON
  requires readiness (409 `FLOW_NOT_READY` with reasons); saving never runs a job; the generic settings editor and the
  schedule *reset* cannot change switches (`SCHEDULE_SWITCH_VIA_FLOW_API`); `PUT /api/sql-sources/d0/options
  {schedule_enabled}` maps to the same D-0 switch.
* Scheduler: plans only flows that are ON; slots before the switch-on time (`*_enabled_at`) are neither run nor "missed";
  scheduled / catch-up / retry runs of a flow that is OFF are skipped (`D1|D0|TRAIN_SCHEDULE_DISABLED`); `reload()` lets
  the UI confirm the running scheduler loaded the new state; state per flow (`ON`, `ON_NOT_READY`, `ON_NOT_LOADED`,
  `ON_SCHEDULER_STOPPED`, `OFF`).
* Audit `SCHEDULE_CHANGED` per flow; settings history as before.
* Changed defaults / upgrade: D-1 and D-0 OFF; training takes the old global switch. Nothing turns from OFF to ON.
  On DEMO, the synthetic D0 snapshots that ran under the old global switch stop until D-0 is switched on.
* No schema change (still schema 3).

## 1.1.7 - 2026-10-15 [demandforecast_v117_release_report_20261015.md, docs/TRIEN-KHAI-1.1.7.md]

* Data window: model input (training, backtest, forecast panel, data-quality report) = complete Vietnam days from
  `data_policy.window_start_date` (2026-01-01) to yesterday; today is D0-only, future dates never used; stored history
  outside the window is kept, counted and reported. BigQuery reads start at the window (no 730-day look-back); a D-1 full
  reload keeps rows stored before the window. Panels of existing runs are rebuilt from their own stored
  train_start..train_end (explanations, extension, backtest points no longer depend on current settings).
* Backtest: up to 12 consecutive 30-day folds (~12 months), shortened to the longest span the data allows; measured
  span reported (`span_days`, first/last day) with note `BACKTEST_SPAN_BELOW_6_MONTHS`.
* Incumbent protection: with a model in use, a new model that passes the gate is kept as a candidate
  (`PROMOTION_REVIEW_REQUIRED`) with a same-fold comparison (incumbent configuration re-fitted walk-forward on the same
  folds; BETTER / WORSE / EQUAL / INSUFFICIENT_DATA); publication only through `POST /api/training-runs/{id}/promote`
  (UI button). The first model of a scope is published as before.
* OAuth / BigQuery: the `auth` gate obtains a real access token (revoked/expired token no longer reported at the dataset
  gate); new codes `OAUTH_CLIENT_INVALID`, `OAUTH_SCOPE_NOT_GRANTED` (vs IAM), `OAUTH_CLIENT_CHANGED`,
  `OAUTH_CLIENT_WRONG_TYPE`; OAuth client JSON import (Desktop app only); changing the client revokes and removes the
  old sign-in; `verified_at`; actionable messages for every OAuth code; administrator checklist in the UI;
  `python -m app.cli bq-check`.
* Fix: every "newest first" query adds `rowid DESC` as tie-breaker (one-second timestamps; rowid = insertion order,
  tables involved are append-only and never VACUUMed); found through an intermittent failure of
  `test_v111.py::test_publish_failure_after_training_keeps_previous_forecast`.
* New: `python -m app.cli data-check [--db FILE] [--models-dir DIR]` - read-only data invariants.
* Tests isolate Windows Credential Manager (memory store) by default.
* Engineering documentation: `AGENTS.md`, `CLAUDE.md`, `docs/data/`, `docs/agents/GOVERNANCE.md`, `.claude/`.
* No schema change (still schema 3). Changed defaults: `data_policy.window_start_date="2026-01-01"` (new),
  `model.backtest_folds` 3 -> 12, `model.backtest_horizon_days` 14 -> 30, `model.backtest_step_days` 7 -> 30;
  `bigquery.initial_history_days` is no longer used.

## 1.1.6 - built 2026-10-15, deployed 2026-10-15 18:05 (Vietnam time)

Package SHA-256 `A2E0345CEB654A281557BA1DA825E31E4DFD0A1DCA6C851166B9C144B3A19561`
[demandforecast_v116_production_readiness_report_20261015_171500.md, demandforecast_v116_oauth_sql_scheduler_report_20261015_145500.md].

* In-app "Sign in with Google" (OAuth installed-app flow: loopback, state, PKCE); client secret and refresh token in
  Windows Credential Manager only.
* SQL sources: versioned history / D0 SQL with validation, preview, test, restore; activation only after a successful
  BigQuery validation; jobs capture the SQL snapshot they use. D0 SQL of 15/10/2026 stored verbatim as v1; corrected
  proposal stored as v2 (not active).
* BigQuery access check by gates (auth, API + dataset, location, table metadata, query job, schema mapping).
* D-1 sync: bounded backfill, new/updated/unchanged/removed counts; key gate `BQ_KEY_NOT_UNIQUE`.
* Installer: restarts the previous version if the upgrade stops after it was stopped; `current.txt` written only after
  a successful migration; refuses when a data folder is inside the program folder.
* New scripts `deploy-upgrade.ps1` and `rollback-version.ps1`; package manifest + `.sha256`.
* Schema 3 (no migration). Changed defaults: `bigquery.oauth_enabled=false`, `bigquery.oauth_client_id=""`, new section
  `sql_sources` (history TABLE mode; D0 v1 + v2, no active version, `schedule_enabled=false`).

## 1.1.5 - installed 2026-10-15 12:18 [demandforecast_v115_bigquery_feature_registry_report_20261015_122500.md]

* BigQuery table `gold_buymed_vn2.demand_planing_lightgbm`: suggested mapping, full-period validation bound to a
  mapping hash, sync reconciliation, exact-duplicate policy.
* Feature registry (ACTIVE / DISABLED / PLANNED / UNAVAILABLE), `feature_set_version` and lineage stored per training
  run; price/discount/promotion groups used only with enough coverage.
* Changed defaults (new keys): `bigquery.history_start_date="2026-01-01"`, `exact_duplicate_policy="BLOCK"`,
  `max_retries=2`, `max_null_share=0.05`, `reference_mapping`; `model.feature_min_coverage=0.5`.

## 1.1.4 - installed 2026-10-15 01:22 [demandforecast_v114_treeshap_audit_report_20261015_013000.md]

* Auditable TreeSHAP trace (exact port of LightGBM 4.7.0 TreeSHAP, identical to `pred_contrib`), "Why?" per feature,
  trace export to Excel/CSV.

## 1.1.3 - installed 2026-10-15 00:11 [demandforecast_v113_explainability_report_20261015_001500.md]

* Three-level forecast explanation, feature catalogue, history by weekday + Excel, WAPE/bias/points explained, training
  explanation page, backtest points export.

## 1.1.2 - installed 2026-10-14 22:36 [demandforecast_v112_fix_report_20261014_224500.md]

* Dates shown as DD/MM/YYYY everywhere; compact number format.

## 1.1.1 - installed 2026-10-14 17:35 [demandforecast_v111_report_20261014_162031.md, demandforecast_v111_acceptance_20261014_174000.md]

* Migration 0003 (additive): job stages + stage history, `forecast_runs.derived_from_run_id` (forecast extension to a
  longer horizon from an accepted model), immutable `forecast_series_meta`. After this migration versions 1.1.0 and
  older cannot open the database (rollback below 1.1.1 = restore `backup-20261014-173454-pre-migration-v2.zip`).

## 1.1.0 - 2026-10-14 [upgrade_storage_fix_report_20261014_144908.md, demandforecast_fix_storage_report_20261014_102811.md]

* Configurable storage location (`storage.json`, storage id, verify / migrate / rollback / repair commands); the app
  refuses to create an empty database when the configured one is missing. Database schema 2.

## 1.0.0 - 2026-10-14

* First portable release: DEMO data, Excel import batches, LightGBM training with backtest and quality gate, immutable
  published forecasts, D0 snapshots, scheduler, backups.
