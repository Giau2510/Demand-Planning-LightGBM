-- 0014: holiday effect - the holiday calendar kept by the user (screen "Cau hinh du bao"), its change history, and the
-- tables a later holiday-factor learning job writes into (runs, factors per FC x ABC x day relative to the holiday,
-- multipliers per SKU x FC x phase). Nothing in the forecast reads these tables yet: the numbers stay those of 1.4.16.
--
-- Additive only: new tables, no foreign key to an existing table, no existing row or table is changed. Dates are
-- Vietnam calendar days (YYYY-MM-DD); timestamps are UTC ISO-8601.
--   holiday_calendar          one row = one holiday period (type, first and last day); seeded below with the six
--                             periods given by the owner on 19/12/2026 (reports\le-tet\lich_le_seed.csv)
--   holiday_calendar_history  every CREATE / UPDATE / DELETE of a calendar row (old / new row as JSON, actor, time),
--                             written in the same transaction as the change; the seed rows have one CREATE by 'system'
--   holiday_learn_runs        one row per learning run of the holiday factors (empty until that job exists), with the
--                             data scope it read (scope_key) and the calendar rows it used (calendar_json)
--   holiday_factors           factors of a run x scope per holiday type x level (FC / ABC) x day relative to the holiday
--   holiday_sku_multipliers   multipliers of a run x scope per holiday type x FC x SKU x phase (PRE / DURING / POST)
-- scope_key = the data source the factors were learned from ('BIGQUERY' by default; sources are never mixed).
--
-- Rollback: the application refuses a database newer than it knows, so going back means restoring the pre-upgrade
-- backup (as for 0004-0013). Reverse statements, for a copy only: DROP TABLE holiday_sku_multipliers,
-- holiday_factors, holiday_learn_runs, holiday_calendar_history, holiday_calendar
-- then DELETE FROM schema_migrations WHERE version = 14

CREATE TABLE IF NOT EXISTS holiday_calendar (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    year          INTEGER NOT NULL,
    holiday_type  TEXT NOT NULL,                      -- free text (suggestions in the API), at most 60 characters
    date_from     TEXT NOT NULL,                      -- first Vietnam day of the period
    date_to       TEXT NOT NULL,                      -- last Vietnam day of the period (inclusive)
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,                      -- UTC
    updated_at    TEXT NOT NULL,                      -- UTC
    UNIQUE (holiday_type, date_from, date_to),
    CHECK (date_to >= date_from)
);

CREATE TABLE IF NOT EXISTS holiday_calendar_history (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    calendar_id  INTEGER NOT NULL,                    -- holiday_calendar.id (kept after a DELETE)
    action       TEXT NOT NULL CHECK (action IN ('CREATE', 'UPDATE', 'DELETE')),
    old_json     TEXT,                                -- row before the change (NULL for CREATE)
    new_json     TEXT,                                -- row after the change (NULL for DELETE)
    actor        TEXT NOT NULL,
    at           TEXT NOT NULL                        -- UTC
);

CREATE TABLE IF NOT EXISTS holiday_learn_runs (
    run_id        TEXT PRIMARY KEY,
    started_at    TEXT NOT NULL,                      -- UTC
    finished_at   TEXT,                               -- UTC, NULL while running
    status        TEXT NOT NULL,
    scope_key     TEXT NOT NULL DEFAULT 'BIGQUERY',   -- data source the run read
    params_json   TEXT NOT NULL DEFAULT '{}',
    summary_json  TEXT NOT NULL DEFAULT '{}',
    calendar_json TEXT NOT NULL DEFAULT '[]'          -- the holiday_calendar rows used by the run
);

CREATE TABLE IF NOT EXISTS holiday_factors (
    run_id        TEXT NOT NULL,
    scope_key     TEXT NOT NULL DEFAULT 'BIGQUERY',
    holiday_type  TEXT NOT NULL,
    level         TEXT NOT NULL,
    fc_id         TEXT NOT NULL DEFAULT '',
    abc           TEXT NOT NULL DEFAULT '',
    rel_day       INTEGER NOT NULL,                   -- day relative to the holiday period
    factor        REAL NOT NULL,
    base_units    REAL NOT NULL DEFAULT 0,
    n_series      INTEGER NOT NULL DEFAULT 0,
    confidence    TEXT NOT NULL DEFAULT '',
    in_window     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, scope_key, holiday_type, level, fc_id, abc, rel_day)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS holiday_sku_multipliers (
    run_id        TEXT NOT NULL,
    scope_key     TEXT NOT NULL DEFAULT 'BIGQUERY',
    holiday_type  TEXT NOT NULL,
    fc_id         TEXT NOT NULL,
    sku_id        TEXT NOT NULL,
    phase         TEXT NOT NULL CHECK (phase IN ('PRE', 'DURING', 'POST')),
    multiplier    REAL NOT NULL,
    base_units    REAL NOT NULL DEFAULT 0,
    own_level     INTEGER NOT NULL DEFAULT 0,         -- 1 = the SKU x FC's own history, 0 = shrunk to its group
    abc           TEXT NOT NULL DEFAULT '',           -- ABC class of the SKU x FC in the run ('' = not known)
    PRIMARY KEY (run_id, scope_key, holiday_type, fc_id, sku_id, phase)
) WITHOUT ROWID;

INSERT OR IGNORE INTO holiday_calendar (year, holiday_type, date_from, date_to, note, created_at, updated_at) VALUES
    (2025, 'Tết Dương lịch', '2025-01-01', '2025-01-01', 'Chủ dự án cung cấp 19/12/2026',
     strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    (2025, 'Tết Âm lịch', '2025-01-27', '2025-02-01', 'Chủ dự án cung cấp 19/12/2026',
     strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    (2026, 'Tết Dương lịch', '2026-01-01', '2026-01-01', 'Chủ dự án cung cấp 19/12/2026',
     strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    (2026, 'Tết Âm lịch', '2026-02-14', '2026-02-19', 'Chủ dự án cung cấp 19/12/2026',
     strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    (2027, 'Tết Dương lịch', '2027-01-01', '2027-01-01', 'Chủ dự án cung cấp 19/12/2026 (kỳ cần dự báo)',
     strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')),
    (2027, 'Tết Âm lịch', '2027-02-04', '2027-02-09', 'Chủ dự án cung cấp 19/12/2026 (kỳ cần dự báo)',
     strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'));

-- one CREATE by 'system' per seeded row (a row that already has a history entry gets none)
INSERT INTO holiday_calendar_history (calendar_id, action, old_json, new_json, actor, at)
SELECT h.id, 'CREATE', NULL,
       json_object('id', h.id, 'year', h.year, 'holiday_type', h.holiday_type, 'date_from', h.date_from,
                   'date_to', h.date_to, 'note', h.note, 'created_at', h.created_at, 'updated_at', h.updated_at),
       'system', h.created_at
FROM holiday_calendar h
WHERE NOT EXISTS (SELECT 1 FROM holiday_calendar_history x WHERE x.calendar_id = h.id)
ORDER BY h.id;
