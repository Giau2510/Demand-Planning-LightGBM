-- 0015: holiday effect - an OPTIONAL anchor day per holiday calendar row (owner decision Q5, 21/12/2026). Empty (NULL,
-- the default; the seeded rows stay NULL) = the behaviour of 1.4.17: the days relative to the holiday are counted from
-- date_from. When set (date_from <= anchor_date <= date_to, checked by holiday/calendar.py), the holiday factors are
-- learned and applied with k = day - anchor_date; the base period and the excluded days stay on date_from .. date_to.
--
-- Additive only: one nullable column, no default value written into an existing row, no constraint added (the range
-- is checked by the application and by data-check holiday_calendar_anchor). Old CSV calendars without the column are
-- still read. The date is a Vietnam calendar day (YYYY-MM-DD).
--
-- Rollback: the application refuses a database newer than it knows, so going back means restoring the pre-upgrade
-- backup (as for 0004-0014). Reverse statements, for a copy only: ALTER TABLE holiday_calendar DROP COLUMN anchor_date
-- then DELETE FROM schema_migrations WHERE version = 15

ALTER TABLE holiday_calendar ADD COLUMN anchor_date TEXT NULL;
