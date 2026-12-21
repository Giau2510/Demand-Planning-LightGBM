"""Centralised, validated, persisted configuration (one JSON document per section + full history).

Nothing in here is secret: BigQuery uses Application Default Credentials (or the *path* to a key file
kept outside the repository). Secrets are never stored in the DB or sent to the frontend.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from . import db
from .messages import AppError, msg
from .timeutil import now_iso, now_utc

log = logging.getLogger("df.settings")

DEFAULT_HORIZON_CHOICES = [1, 3, 7, 14, 15, 21, 28, 30, 45, 60, 90, 180, 365]
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DAY_END_TIMEZONE = "Asia/Ho_Chi_Minh"       # 1.2.6 day-end flows: the only timezone of business dates
D0_PAUSE_MAX_HOURS = 6                      # 1.4.13: longest D-0 maintenance pause
BLOCKED_WINDOWS_DEFAULT = "23:45-00:15,00:45-03:45"     # 1.4.18: the production slots the heavy buttons keep out of (VN)
BLOCKED_WINDOWS_MAX = 6                                 # at most this many windows in schedule.ops_blocked_windows
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,299}$")
PROJECT_RE = re.compile(r"^[a-z][a-z0-9\-]{4,61}[a-z0-9]$")
INTERNAL_FIELDS = ["order_id", "created_at", "order_date", "sku_id", "fc_id", "order_qty", "unit_price",
                   "discount_amount", "promotion_flag", "promotion_id", "voucher_flag", "voucher_amount",
                   "source_updated_at", "batch_id"]
# Reference columns: read for validation / reconciliation / future features only. They are NEVER the target and
# never a model input until a feature using them is explicitly activated (see ml/feature_registry.py).
REFERENCE_FIELDS = ["product_id", "item_code", "outbound_qty", "order_status", "sales_price", "price_after_discount",
                    "seller_code", "sku_status", "open_date", "open_hours", "open_days"]
# 1.2.9: role of every D-1 mapping field. KEY = grain / source-line identity, TARGET = what is forecast,
# REQUIRED_FEATURE = model input that must be mapped and present, OPTIONAL_FEATURE = model input behind a model switch
# (price, discount, promotion), REFERENCE = read for validation / reconciliation / lineage only, never a model input.
# A column of the source that no field uses is UNCLASSIFIED (or an extra REFERENCE column, BigQuerySettings).
ROLES = ("KEY", "TARGET", "REQUIRED_FEATURE", "OPTIONAL_FEATURE", "REFERENCE")
FIELD_ROLES = {
    "order_id": "KEY", "created_at": "KEY", "order_date": "KEY", "sku_id": "KEY", "fc_id": "KEY",
    "order_qty": "TARGET",
    "unit_price": "OPTIONAL_FEATURE", "discount_amount": "OPTIONAL_FEATURE", "promotion_flag": "OPTIONAL_FEATURE",
    "promotion_id": "REFERENCE", "voucher_flag": "REFERENCE", "voucher_amount": "REFERENCE",
    "source_updated_at": "REFERENCE", "batch_id": "REFERENCE",
    **{f: "REFERENCE" for f in REFERENCE_FIELDS},
    # SKU open hours of the day (total_open_hours): mandatory model input. Kept in reference_mapping, where it was
    # mapped before 1.2.9, so a saved mapping (and its hash, i.e. the validated production state) stays unchanged
    "open_hours": "REQUIRED_FEATURE",
}
MANDATORY_REFERENCE_FIELDS = ("open_hours",)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# full BigQuery table id project.dataset.table (1.2.0 source tables of the D-1 and D-0 feeds)
TABLE_ID_RE = re.compile(r"^([a-z][a-z0-9\-]{4,61}[a-z0-9])\.([A-Za-z_][A-Za-z0-9_]{0,1023})\.([A-Za-z_][A-Za-z0-9_]{0,1023})$")
# 1.2.1: fields the D-0 feed reads, mapped to the D-0 output's OWN column names (never through the D-1 mapping).
# Essential: SKU, FC, quantity and the day of the line (order_date, or created_at when only a timestamp exists).
D0_FIELDS = ["sku_id", "fc_id", "order_qty", "order_date", "created_at", "order_id", "source_updated_at"]
D0_ESSENTIAL = ("sku_id", "fc_id", "order_qty")
# 1.3.1 (B11): name of a model feature in the feature table (ml/features.py names)
FEATURE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class GeneralSettings(BaseModel):
    active_source: Literal["DEMO", "MANUAL_IMPORT", "BIGQUERY"] = "DEMO"
    active_import_batch_id: str | None = None
    timezone: Literal["Asia/Ho_Chi_Minh"] = "Asia/Ho_Chi_Minh"


class HorizonSettings(BaseModel):
    choices: list[int] = Field(default_factory=lambda: list(DEFAULT_HORIZON_CHOICES))
    enabled: list[int] = Field(default_factory=lambda: [7, 15, 30])
    max_allowed_days: int = Field(365, ge=1, le=730)
    max_forecast_rows: int = Field(5_000_000, ge=1000)

    @model_validator(mode="after")
    def _check(self):
        for v in self.choices + self.enabled:
            if v < 1 or v > self.max_allowed_days:
                raise ValueError(f"horizon {v} must be an integer between 1 and {self.max_allowed_days}")
        self.choices = sorted(set(self.choices))
        self.enabled = sorted(set(self.enabled))
        missing = [v for v in self.enabled if v not in self.choices]
        if missing:
            raise ValueError(f"enabled horizons {missing} are not in the choice list")
        if not self.enabled:
            raise ValueError("at least one horizon must be enabled")
        return self


class QualitySettings(BaseModel):
    """Quality gate. Initial values are EXAMPLES for testing only — not business-approved.

    below_threshold_policy (1.2.2) decides what a run that misses the thresholds may still be used for:
      PUBLISH_WITH_WARNING - owner decision of 2026-10-17: the real (BigQuery) data must be used even when it is not
                             clean. A technically sound run is used with its warning recorded: the best evaluated
                             candidate is published when the scope has no model in use, or kept for review when it has.
      BLOCK                - the behaviour before 1.2.2: a failed gate rejects the run.
    The thresholds themselves and the gate result are never changed by the policy."""
    wape_max: float = Field(0.60, gt=0, le=10)
    abs_bias_max: float = Field(0.20, ge=0, le=10)
    min_backtest_points: int = Field(200, ge=1)
    require_beat_baseline: bool = False
    mape_min_actual: float = Field(1.0, gt=0)
    approved_by_business: bool = False
    below_threshold_policy: Literal["PUBLISH_WITH_WARNING", "BLOCK"] = "PUBLISH_WITH_WARNING"


class FeatureRule(BaseModel):
    """1.3.1 (B11): one row of the feature table. enabled=False drops the feature from the model input; contri != 1 is
    passed to LightGBM as its feature_contri. The default row (on, 1.0) is the behaviour before 1.3.1."""
    enabled: bool = True
    contri: float = Field(1.0, gt=0, le=10)


def _check_feature_table(table: dict[str, FeatureRule]) -> dict[str, FeatureRule]:
    """1.3.1 (B11): rules of a feature table (section feature_table and the snapshot model.feature_table): sku_code is
    switched by model.feature_sku_code (B1), never by the table; the horizon of the DIRECT model is never switched off."""
    for name, rule in table.items():
        if not FEATURE_NAME_RE.match(name):
            raise ValueError(f"FEATURE_UNKNOWN: invalid feature name {name!r} (lowercase letters, digits and '_', "
                             "starting with a letter, at most 64 characters)")
        if name == "sku_code":
            raise ValueError("FEATURE_NOT_IN_TABLE: sku_code is switched by model.feature_sku_code, not by the feature "
                             "table")
        if name == "horizon" and not rule.enabled:
            raise ValueError("FEATURE_REQUIRED: horizon cannot be switched off")
    return table


class ModelSettings(BaseModel):
    feature_lags: bool = True
    feature_rolling: bool = True
    feature_calendar: bool = True
    feature_price: bool = True
    feature_promotion: bool = True
    # None = legacy behaviour (disc_last follows feature_price); training stores the resolved True/False
    feature_discount: bool | None = None
    # 1.2.8: day of week of the TARGET day (dow, is_weekend) as its own switch. None = legacy behaviour (part of the
    # calendar group, as for every model trained before 1.2.8)
    feature_weekday: bool | None = None
    # 1.2.9: SKU open hours of the day (BigQuery total_open_hours): mandatory model input of the BIGQUERY source. Set by
    # the training on the copy stored with its run (True = the run used it); never a user switch - PUT
    # /api/settings/model refuses a value (OPEN_HOURS_MANDATORY). None = not an input (every model before 1.2.9)
    feature_open_hours: bool | None = None
    # 1.2.9: encoding of the dow feature stored with each training run: "ISO" = 1 Monday ... 7 Sunday, the application's
    # one convention (app/weekday.py). None = models trained before 1.2.9 (0 Monday ... 6 Sunday). Set by the training
    weekday_encoding: Literal["ISO"] | None = None
    # 1.2.9b: aggregate customer features (repeat purchases, data/customers.py) - OFF by default; used only when ON *and*
    # the stored rows carry the aggregates of a mapped customer column (feature_registry.resolve). Models trained before
    # have no value: not an input
    feature_customer: bool = False
    # a price/discount/promotion group is used only when at least this share of the scope's demand rows has the value
    feature_min_coverage: float = Field(0.5, gt=0, le=1)
    min_total_history_days: int = Field(56, ge=14)
    min_series_history_days: int = Field(28, ge=7)
    intermittent_zero_share: float = Field(0.80, gt=0, le=1)
    inactive_days: int = Field(60, ge=7)
    fallback_window_days: int = Field(28, ge=7)
    # 1.1.7: walk-forward over up to 12 consecutive 30-day windows (up to ~12 months); folds whose origin has less than
    # min_total_history_days of history are skipped, so the span is the longest one the data window allows
    backtest_folds: int = Field(12, ge=1, le=12)
    backtest_horizon_days: int = Field(30, ge=1, le=90)
    backtest_step_days: int = Field(30, ge=1, le=90)
    num_boost_round: int = Field(300, ge=10, le=5000)
    learning_rate: float = Field(0.05, gt=0, le=1)
    num_leaves: int = Field(31, ge=4, le=1024)
    objective: Literal["tweedie", "poisson", "regression", "regression_l1"] = "tweedie"
    max_train_days: int = Field(730, ge=60, le=3650)
    num_threads: int = Field(0, ge=0, le=64)
    # 1.2.0: how the multi-day forecast is produced. RECURSIVE (every model before 1.2.0): a one-day model whose own
    # forecasts feed the lags of the next days. DIRECT: one model for every horizon day - features computed at the
    # forecast origin, calendar of the target day and the horizon as a feature; trained on `direct_origins` origins
    # taken every `direct_origin_step_days` days before the end of the data (experiment L7_direct, 16/10/2026)
    forecast_strategy: Literal["RECURSIVE", "DIRECT"] = "RECURSIVE"
    direct_origins: int = Field(12, ge=1, le=52)
    direct_origin_step_days: int = Field(7, ge=1, le=30)
    # 1.3.1 (B1): DIRECT only - training rows whose horizon <= horizon_weight_cutoff get the sample weight
    # horizon_weight_short, the other rows 1.0 (chosen configuration: 3.0 for horizon <= 7). Both None = no weight
    # (every model before; left out of the config fingerprint so that it stays the same)
    horizon_weight_short: float | None = Field(None, gt=0, le=100)
    horizon_weight_cutoff: int | None = Field(None, ge=1)
    # 1.3.1 (B1): sku_code as a model input. True = every model before 1.3.1 (left out of the fingerprint when True)
    feature_sku_code: bool = True
    # 1.3.1 (B2): fallback rules INACTIVE -> NEW_SERIES -> INTERMITTENT. False = every series is forecast by LightGBM
    # (the explanation values are still computed). True = every model before 1.3.1
    fallback_enabled: bool = True
    # 1.3.1 (B11): the non-default rows of the feature table (section feature_table), copied by the training on the copy
    # stored with its run; never a user setting - PUT /api/settings/model refuses a value (FEATURE_TABLE_SET_BY_TRAINING).
    # None = every row at its default (every model before 1.3.1)
    feature_table: dict[str, FeatureRule] | None = None

    @model_validator(mode="after")
    def _feature_groups(self):
        # feature groups (1.2.0 UI): historical demand = lags + rolling statistics; price. Calendar and the SKU / FC
        # codes alone do not describe demand: at least one of the two groups must stay on
        if not (self.feature_lags or self.feature_rolling or self.feature_price):
            raise ValueError("FEATURE_GROUPS_EMPTY: turn on 'historical demand' or 'price'")
        return self

    @model_validator(mode="after")
    def _horizon_weight(self):
        if (self.horizon_weight_short is None) != (self.horizon_weight_cutoff is None):
            raise ValueError("HORIZON_WEIGHT_INCOMPLETE: set both horizon_weight_short and horizon_weight_cutoff, "
                             "or neither")
        # a RECURSIVE training ignores them, but they would still change the config fingerprint
        if self.horizon_weight_short is not None and self.forecast_strategy != "DIRECT":
            raise ValueError("HORIZON_WEIGHT_DIRECT_ONLY: horizon weights apply to forecast_strategy DIRECT only")
        return self

    @field_validator("feature_table")
    @classmethod
    def _feature_table(cls, v):
        return v if v is None else _check_feature_table(v)


class ImportSettings(BaseModel):
    max_file_mb: int = Field(50, ge=1, le=500)
    max_rows: int = Field(2_000_000, ge=10)
    grain_conflict_policy: Literal["ERROR", "SUM"] = "ERROR"
    column_aliases: dict[str, list[str]] = Field(default_factory=lambda: {
        "created_at": ["order_created_at", "created_time"],
        "sku_id": ["sku", "sku_code"],
        "fc_id": ["fc", "warehouse_id", "warehouse"],
        "order_qty": ["qty", "quantity"],
    })


class DataPolicySettings(BaseModel):
    stale_check_sources: list[Literal["DEMO", "MANUAL_IMPORT", "BIGQUERY"]] = Field(default_factory=lambda: ["BIGQUERY"])
    max_data_lag_days: int = Field(2, ge=1, le=60)
    late_data_lookback_days: int = Field(3, ge=0, le=60)
    min_date: str | None = None
    price_outlier_factor: float = Field(10.0, gt=1)
    # 1.1.7: first business date used as MODEL INPUT (training, backtest, forecast panel, data-quality report) and the
    # floor of BigQuery reads. Stored history before it is kept untouched - it is only not used. The window ends with
    # the last COMPLETE Vietnam day (yesterday): today's partial day is D0-only, future dates are never used.
    window_start_date: str = "2026-01-01"
    # 1.2.9b: first day of the MODEL INPUT (training, backtest, forecast panel, data-quality report). WINDOW_START =
    # window_start_date (default: the rule before). OPEN_HOURS_COVERAGE = the first stored day of the window whose
    # BigQuery rows carry the SKU open hours (data/open_hours.coverage_start), recomputed from the stored data at every
    # use - the owner's temporary choice of 20/10/2026 while the source has open hours for its last months only. The
    # earlier days stay stored and are still read by D-1 / backfill (read floor = window_start_date); they are only not
    # model input. Sources without open hours (DEMO / Excel) are not affected. Not part of the BigQuery mapping hash.
    training_start_rule: Literal["WINDOW_START", "OPEN_HOURS_COVERAGE"] = "WINDOW_START"
    # 1.2.13 (owner rule of 22/10/2026, data/history_sync.py): the target is the quantity of the orders placed, so an
    # order line the BigQuery source drops later (cancellation, unconfirmed WAIT_TO_CONFIRM, scope change) is KEPT in the
    # stored demand (KEEP_OBSERVED_LINES); FOLLOW_SOURCE = the rule before 1.2.13 (stored = source). Not in the mapping
    # hash: changing it never forces a full reload.
    history_change_policy: Literal["KEEP_OBSERVED_LINES", "FOLLOW_SOURCE"] = "KEEP_OBSERVED_LINES"
    # 1.2.13: after each regular D-1 load, compare the stored history before the D-1 window with the source (one capped
    # read-only query); a changed day is reported (alert HISTORY_SOURCE_CHANGED) for a controlled backfill
    history_day_check: bool = True
    # 1.2.13: oldest source version used as line evidence (BigQuery time travel of the dataset: 168 h)
    source_time_travel_hours: int = Field(160, ge=1, le=168)

    @field_validator("window_start_date")
    @classmethod
    def _window_start(cls, v):
        if not v or not DATE_RE.match(v):
            raise ValueError("window_start_date must be YYYY-MM-DD")
        from datetime import date as _d
        _d.fromisoformat(v)
        return v


def parse_blocked_windows(text) -> tuple[tuple[str, str], ...]:
    """1.4.18: schedule.ops_blocked_windows "HH:MM-HH:MM,HH:MM-HH:MM" (Vietnam time, the end excluded; a window may pass
    midnight, e.g. 23:45-00:15) -> (("23:45", "00:15"), ...). Empty = no window (). Spaces around the parts are ignored;
    a window must not be empty (start = end), the same window must not be listed twice, at most BLOCKED_WINDOWS_MAX.
    Anything else: AppError BLOCKED_WINDOWS_INVALID (422), nothing is guessed."""
    if not isinstance(text, str):
        raise AppError("BLOCKED_WINDOWS_INVALID", 422, detail=f"not a text: {type(text).__name__}")
    out: list[tuple[str, str]] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            if text.strip():                       # "a-b,,c-d" or a trailing comma: a typing slip, never guessed
                raise AppError("BLOCKED_WINDOWS_INVALID", 422, detail=f"empty part in {text!r}")
            continue
        bits = [x.strip() for x in part.split("-")]
        if len(bits) != 2 or not all(HHMM.match(x) for x in bits) or bits[0] == bits[1]:
            raise AppError("BLOCKED_WINDOWS_INVALID", 422, detail=f"{part!r}: expected HH:MM-HH:MM, start different from end")
        if (bits[0], bits[1]) in out:
            raise AppError("BLOCKED_WINDOWS_INVALID", 422, detail=f"{part!r} is listed twice")
        out.append((bits[0], bits[1]))
    if len(out) > BLOCKED_WINDOWS_MAX:
        raise AppError("BLOCKED_WINDOWS_INVALID", 422, detail=f"{len(out)} windows, at most {BLOCKED_WINDOWS_MAX}")
    return tuple(out)


class ScheduleSettings(BaseModel):
    """Automatic flows, each with its OWN switch (1.1.8): D-1 (closed days), D-0 (today) and daily training.
    Switches are changed only through /api/schedules (readiness checked), never by the generic settings editor."""
    # 1.1.6/1.1.7: ONE switch for every automatic job. Kept only so that a rollback to an older version behaves as
    # before; 1.1.8 does not use it for planning (it only seeds train_enabled when that key is missing).
    enabled: bool = True
    d1_enabled: bool = False      # OFF until the user turns it on (requires a ready BigQuery source)
    d0_enabled: bool = False      # OFF until the user turns it on
    train_enabled: bool = True    # missing in older stored settings -> takes the old `enabled` (never OFF -> ON)
    # moment each flow was switched ON (ISO, Vietnam time). Slots before it are neither run nor "missed": switching a
    # flow on never triggers a run by itself. None = ON since before 1.1.8 (old behaviour).
    d1_enabled_at: str | None = None
    d0_enabled_at: str | None = None
    train_enabled_at: str | None = None
    d0_times: list[str] = Field(default_factory=lambda: ["08:00", "10:00", "12:00", "14:00", "16:00", "18:00"])
    d1_signal_poll_start: str = "01:00"
    d1_poll_interval_minutes: int = Field(30, ge=5, le=240)
    d1_fallback_time: str = "06:00"
    train_time: str = "07:00"
    slot_grace_minutes: int = Field(20, ge=1, le=180)
    d0_catchup_policy: Literal["LATEST_ONCE", "SKIP"] = "LATEST_ONCE"
    train_catchup_policy: Literal["RUN_ONCE", "SKIP"] = "RUN_ONCE"
    max_attempts: int = Field(4, ge=1, le=20)
    retry_base_seconds: int = Field(60, ge=1, le=3600)
    retry_max_seconds: int = Field(1800, ge=1, le=86400)
    timeout_seconds: int = Field(3600, ge=30, le=6 * 3600)
    max_catchup_jobs_per_tick: int = Field(1, ge=1, le=10)
    # 1.2.6: end-of-day forecast backup (next 7 days) and actual close of the day. Local copies only (no BigQuery read,
    # no training, no forecast). OFF by default (owner decision 18/10/2026: switched on on /schedules only after the
    # post-deployment check): a stored schedule without these keys - every installation upgraded from 1.2.5 - reads
    # OFF, so nothing is planned until the operator switches a flow on (which records *_enabled_at; slots before it
    # are never run). Slots before this version first ran are never caught up either (sync_state
    # 'flows_first_seen'); a missed slot of yesterday is caught up once.
    eod_enabled: bool = False
    close_enabled: bool = False
    eod_enabled_at: str | None = None
    close_enabled_at: str | None = None
    eod_time: str = "23:55"
    close_time: str = "23:59"
    # each day-end flow stores its own timezone (shown and editable through /api/schedules); business dates are
    # Vietnam calendar dates, so Asia/Ho_Chi_Minh is the only accepted value
    eod_timezone: str = DAY_END_TIMEZONE
    close_timezone: str = DAY_END_TIMEZONE
    # 1.3.1: daily forecast flows, OFF by default (a stored schedule without these keys reads OFF): the forecast refresh
    # after the day's successful D-1 (retried every refresh_retry_minutes until refresh_deadline, Vietnam time; then one
    # STALE_FORECAST) and the accuracy report (ISO weekday 1 = Monday ... 7 = Sunday, at report_time)
    refresh_enabled: bool = False
    refresh_enabled_at: str | None = None
    refresh_deadline: str = "12:00"
    refresh_retry_minutes: int = Field(10, ge=1, le=60)
    report_enabled: bool = False
    report_enabled_at: str | None = None
    report_weekday: int = Field(1, ge=1, le=7)
    report_time: str = "09:30"
    # 1.4.13 (owner order 14/11/2026, Task 10): maintenance pause of ONLY the D-0 slots (job D0_SYNC). d0_paused_until =
    # UTC ISO-8601 moment the pause ends ("" = not paused, the default: D-0 runs exactly as before); at most
    # D0_PAUSE_MAX_HOURS from the moment it is set; expiry resumes by itself (nothing is written). A due D-0 slot
    # inside the pause is recorded SKIPPED PAUSED_FOR_MAINTENANCE and never run later. d0_paused_by = who set it.
    d0_paused_until: str = ""
    d0_paused_by: str = Field("", max_length=60)
    # windows [from, until) (UTC ISO) of the pauses set through app/d0_pause.py, kept ~15 days: a D-0 slot whose time
    # fell inside one is recorded PAUSED_FOR_MAINTENANCE even when the scheduler looks at it later (restart, next day)
    d0_pause_windows: list[list[str]] = Field(default_factory=list)
    # 1.4.16 (lot D): limits of the guarded operation buttons, constants of their modules before (defaults = the
    # 1.4.15 values; read through tunable()). Free RAM / free commit needed before a NEW heavy job started from a
    # button (owner 30/10/2026: start only with free commit >= 5 GB and free RAM >= 3 GB); held-lines release per run
    # and per Vietnam day (api/held_lines_routes.py), open-hours re-read days per run (api/open_hours_routes.py),
    # sync-rollback change-log entries (api/sync_rollback_routes.py)
    ops_min_free_ram_mb: int = Field(3072, ge=512, le=262144)
    ops_min_free_commit_mb: int = Field(5120, ge=512, le=262144)
    ops_held_max_lines: int = Field(450, ge=1, le=50000)
    ops_held_max_units: float = Field(6000.0, ge=1, le=5_000_000)
    ops_held_daily_max_releases: int = Field(3, ge=1, le=50)
    ops_held_daily_max_lines: int = Field(1350, ge=1, le=500000)
    ops_open_hours_max_days: int = Field(60, ge=1, le=365)
    ops_rollback_max_entries: int = Field(20000, ge=100, le=200000)
    # 1.4.18: the production windows (Vietnam time, "HH:MM-HH:MM,HH:MM-HH:MM", end excluded, a window may pass midnight)
    # in which the heavy-job buttons, the guarded write buttons and the catch-up retries do not start (api/data_policy_routes
    # blocked_windows()); the default is the two slots that were fixed in the code before 1.4.18; empty = no window. The
    # SCHEDULE of the production flows (D-0, D-1, training times) is not changed by this value
    ops_blocked_windows: str = Field(BLOCKED_WINDOWS_DEFAULT, max_length=200)

    @field_validator("d0_pause_windows")
    @classmethod
    def _d0_windows(cls, v):
        for w in v:
            if len(w) != 2:
                raise ValueError("a D-0 pause window is [from, until]")
            for x in w:
                datetime.fromisoformat(x)
        return v

    @field_validator("d0_paused_until")
    @classmethod
    def _d0_pause(cls, v, info):
        if v == "":
            return v
        try:
            until = datetime.fromisoformat(v)
        except ValueError:
            raise ValueError("d0_paused_until must be an ISO-8601 time or empty") from None
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        until = until.astimezone(timezone.utc)
        # the limit is checked when a value is SAVED; a stored value is read back as it is (a clock that moved must
        # never make the whole schedule unreadable)
        if not (info.context or {}).get("stored") and until > now_utc() + timedelta(hours=D0_PAUSE_MAX_HOURS, minutes=1):
            raise ValueError(f"d0_paused_until is more than {D0_PAUSE_MAX_HOURS} hours ahead")
        return until.isoformat(timespec="seconds")

    @field_validator("eod_timezone", "close_timezone")
    @classmethod
    def _vn_only(cls, v):
        if v != DAY_END_TIMEZONE:
            raise ValueError(f"timezone must be {DAY_END_TIMEZONE} (business dates are Vietnam calendar dates)")
        return v

    @field_validator("d1_signal_poll_start", "d1_fallback_time", "train_time", "eod_time", "close_time",
                     "refresh_deadline", "report_time")
    @classmethod
    def _hhmm(cls, v):
        if not HHMM.match(v):
            raise ValueError("time must be HH:MM (24h)")
        return v

    @field_validator("ops_blocked_windows")
    @classmethod
    def _blocked_windows(cls, v):
        try:
            wins = parse_blocked_windows(v)
        except AppError as e:
            m = msg(e.code)           # a ValueError so that every caller of model_validate reports it as a bad value
            raise ValueError(f"{e.code}: {m['vi']} / {m['en']} ({e.detail})") from None
        return ",".join(f"{a}-{b}" for a, b in wins)       # stored normalised (no spaces)

    @field_validator("d0_times")
    @classmethod
    def _times(cls, v):
        for t in v:
            if not HHMM.match(t):
                raise ValueError(f"invalid time {t!r}, expected HH:MM")
        if len(set(v)) > 24:
            raise ValueError("at most 24 D-0 times per day")
        return sorted(set(v))

    @model_validator(mode="before")
    @classmethod
    def _upgrade(cls, data):
        # settings saved by 1.1.7 or older have no per-flow switches: training keeps the state of the old global
        # switch; D-1 and D-0 stay OFF (defaults). Nothing that was OFF becomes ON.
        if isinstance(data, dict) and "train_enabled" not in data:
            data = {**data, "train_enabled": bool(data.get("enabled", True))}
        return data

    @model_validator(mode="after")
    def _d0_needs_times(self):
        if self.d0_enabled and not self.d0_times:
            raise ValueError("D-0 is enabled but has no time")
        return self

    @model_validator(mode="after")
    def _day_end_times(self):
        # 1.2.6: the backup snapshot and the close stand for the END of their business day; an earlier time would
        # snapshot / close a day that is still running (and both records are immutable once complete)
        for f in ("eod_time", "close_time"):
            if getattr(self, f) < "20:00":
                raise ValueError(f"{f} must be between 20:00 and 23:59 (end of the business day, Vietnam time)")
        # two jobs of the same minute would compete for the write lock and log in an unclear order: one time each
        if self.eod_time == self.close_time:
            raise ValueError(f"eod_time and close_time must differ (both {self.eod_time}): the end-of-day backup and "
                             "the actual close run at their own minute")
        return self


class FieldMapping(BaseModel):
    column: str | None = None
    usage: Literal["REQUIRED", "OPTIONAL", "UNUSED"] = "OPTIONAL"


def _default_reference_mapping() -> dict[str, FieldMapping]:
    return {f: FieldMapping(column=None, usage="OPTIONAL") for f in REFERENCE_FIELDS}


def _default_mapping() -> dict[str, FieldMapping]:
    req = {"created_at", "sku_id", "fc_id", "order_qty"}
    return {f: FieldMapping(column=None, usage="REQUIRED" if f in req else ("UNUSED" if f == "order_date" else "OPTIONAL"))
            for f in INTERNAL_FIELDS}


# Columns of the D-0 table demand_planing_lightgbm_D0 as read from BigQuery metadata on 17/10/2026 (12 columns:
# fc_code, created_date DATE, so_code, sku_code, demand_quantity INTEGER, ...). Only a pre-fill: every D-0 SQL
# validation and every D-0 table check compares the mapping with the REAL output schema again.
D0_DEFAULT_COLUMNS = {"sku_id": "sku_code", "fc_id": "fc_code", "order_qty": "demand_quantity",
                      "order_date": "created_date", "order_id": "so_code"}


def _default_d0_mapping() -> dict[str, FieldMapping]:
    return {f: FieldMapping(column=D0_DEFAULT_COLUMNS.get(f),
                            usage="REQUIRED" if f in D0_ESSENTIAL else ("UNUSED" if f == "created_at" else "OPTIONAL"))
            for f in D0_FIELDS}


class BigQuerySettings(BaseModel):
    project_id: str = "lakehouse-prod-394907"
    dataset_id: str = ""
    location: str = ""
    source_table: str = ""
    auth_method: Literal["ADC", "SERVICE_ACCOUNT_FILE"] = "ADC"
    service_account_file: str = ""   # path only; the key never enters the repo or the DB
    field_mapping: dict[str, FieldMapping] = Field(default_factory=_default_mapping)
    created_at_is_utc: bool = True
    partition_column: str = ""
    completion_table: str = ""
    completion_date_column: str = ""
    completion_status_column: str = ""
    completion_status_value: str = ""
    fallback_min_rows_ratio: float = Field(0.5, ge=0, le=1)
    initial_history_days: int = Field(730, ge=7, le=3650)
    maximum_bytes_billed: int = Field(20 * 1024 ** 3, ge=10 * 1024 ** 2)
    query_timeout_seconds: int = Field(300, ge=10, le=3600)
    preview_rows: int = Field(50, ge=1, le=500)
    production_enabled: bool = False
    schema_snapshot: list[dict] = Field(default_factory=list)
    # --- 1.1.5 (new top-level keys: older versions ignore them, so a rollback keeps working)
    reference_mapping: dict[str, FieldMapping] = Field(default_factory=_default_reference_mapping)
    history_start_date: str = "2026-01-01"     # first day read from the source ("" = no lower bound)
    exact_duplicate_policy: Literal["BLOCK", "KEEP", "DROP_EXACT"] = "BLOCK"
    max_retries: int = Field(2, ge=0, le=5)     # transient errors only (unavailable / rate limit)
    max_null_share: float = Field(0.05, ge=0, le=1)
    # --- 1.1.6 (top-level keys, ignored by older versions). OAuth "Sign in with Google" for the Windows user that runs
    # the app. Only the client ID is stored here; the client secret and the refresh token live in Windows Credential
    # Manager (DPAPI, per Windows account) and never in the DB, logs or the frontend.
    oauth_enabled: bool = False
    oauth_client_id: str = ""
    # --- 1.2.0: table of the D-0 feed (today, intraday), full id project.dataset.table; read only by D0_SYNC when the
    # D-0 feed is in TABLE mode. The D-1 table stays project_id / dataset_id / source_table (scope key unchanged).
    d0_table_id: str = "lakehouse-prod-394907.gold_buymed_vn2.demand_planing_lightgbm_D0"
    # --- 1.2.1: the D-0 feed's own mapping (output column per D0_FIELDS). Independent of field_mapping: the D-0 output
    # may have fewer / other columns than D-1. Not part of the D-1 mapping hash (changing it never touches D-1).
    d0_mapping: dict[str, FieldMapping] = Field(default_factory=_default_d0_mapping)
    # --- 1.2.4: product names shown next to the SKU in the forecast results (display / search only; bq/product_names).
    # A table of the same project.dataset or a full id; one row per key column value. Not part of any mapping hash.
    # 1.4.9: the default is the full id (the table the short default "dim_sku" resolved to with the production D-1
    # table); a stored short name keeps working (joined with project / dataset of the D-1 table, bq/product_names).
    # 1.4.10: OPTIONAL last fallback after the Avg Demand tables; "" (the default) = the table is never read. An
    # installation that saved its own value keeps it.
    product_names_table: str = ""
    product_names_key_column: str = "sku_code"
    product_names_name_column: str = "product_name"
    # --- 1.2.9: source columns classified as REFERENCE although no mapping field uses them (shown on the mapping page,
    # never read by D-1, never a model input). Any other unused column of the source is UNCLASSIFIED. Not part of the
    # mapping hash (it changes no read).
    extra_reference_columns: list[str] = Field(default_factory=list)
    # --- 1.2.9b: optional customer identifier column of the D-1 source ("" = none, the default). D-1 reduces it to
    # counts per day x SKU x FC inside BigQuery (data/customers.py); the identifier never leaves BigQuery. Part of the
    # mapping hash only when set, so a saved mapping without it keeps its hash (validated state unchanged).
    customer_id_column: str = ""

    @field_validator("customer_id_column")
    @classmethod
    def _customer_col(cls, v):
        v = (v or "").strip()
        if v and not IDENT.match(v):
            raise ValueError("invalid column name for customer_id")
        return v

    @field_validator("extra_reference_columns")
    @classmethod
    def _extra_refs(cls, v):
        out = []
        for c in v or []:
            if not c or not IDENT.match(c):
                raise ValueError(f"invalid column name {c!r}")
            if c not in out:
                out.append(c)
        return out

    @field_validator("product_names_table")
    @classmethod
    def _names_table(cls, v):
        v = (v or "").strip()
        if v and not (IDENT.match(v) or TABLE_ID_RE.match(v)):
            raise ValueError("product_names_table must be empty, a table name or project.dataset.table")
        return v

    @field_validator("product_names_key_column", "product_names_name_column")
    @classmethod
    def _names_cols(cls, v):
        if not v or not IDENT.match(v):
            raise ValueError("only letters, digits and underscore are allowed")
        return v

    @field_validator("d0_mapping")
    @classmethod
    def _d0_map(cls, v):
        for k, m in v.items():
            if k not in D0_FIELDS:
                raise ValueError(f"unknown D-0 field {k}")
            if m.column and not IDENT.match(m.column):
                raise ValueError(f"invalid column name for D-0 field {k}")
        for k in D0_FIELDS:
            v.setdefault(k, FieldMapping(column=None, usage="OPTIONAL"))
        return v

    @field_validator("d0_table_id")
    @classmethod
    def _d0_table(cls, v):
        v = (v or "").strip()
        if v and not TABLE_ID_RE.match(v):
            raise ValueError("d0_table_id must be project.dataset.table")
        return v

    @field_validator("oauth_client_id")
    @classmethod
    def _client_id(cls, v):
        v = (v or "").strip()
        if v and not re.match(r"^[0-9A-Za-z\-_.]+\.apps\.googleusercontent\.com$", v):
            raise ValueError("OAuth client ID must look like <id>.apps.googleusercontent.com")
        return v

    @field_validator("history_start_date")
    @classmethod
    def _start(cls, v):
        if v:
            if not DATE_RE.match(v):
                raise ValueError("history_start_date must be YYYY-MM-DD")
            from datetime import date as _d
            _d.fromisoformat(v)
        return v

    @field_validator("reference_mapping")
    @classmethod
    def _ref(cls, v):
        for k, m in v.items():
            if k not in REFERENCE_FIELDS:
                raise ValueError(f"unknown reference field {k}")
            if m.column and not IDENT.match(m.column):
                raise ValueError(f"invalid column name for {k}")
            if m.usage == "REQUIRED":
                raise ValueError(f"reference field {k} cannot be REQUIRED")
        for k in REFERENCE_FIELDS:
            v.setdefault(k, FieldMapping())
        return v

    @field_validator("project_id")
    @classmethod
    def _proj(cls, v):
        if v and not PROJECT_RE.match(v):
            raise ValueError("invalid GCP project id")
        return v

    @field_validator("dataset_id", "source_table", "partition_column", "completion_table",
                     "completion_date_column", "completion_status_column")
    @classmethod
    def _ident(cls, v):
        if v and not IDENT.match(v):
            raise ValueError("only letters, digits and underscore are allowed")
        return v

    @field_validator("field_mapping")
    @classmethod
    def _mapping(cls, v):
        for k, m in v.items():
            if k not in INTERNAL_FIELDS:
                raise ValueError(f"unknown internal field {k}")
            if m.column and not IDENT.match(m.column):
                raise ValueError(f"invalid column name for {k}")
        for k in INTERNAL_FIELDS:
            v.setdefault(k, FieldMapping())
        for k in ("sku_id", "fc_id", "order_qty"):
            if v[k].usage == "UNUSED":
                raise ValueError(f"{k} is mandatory and cannot be UNUSED")
        if v["created_at"].usage == "UNUSED" and v["order_date"].usage == "UNUSED":
            raise ValueError("either created_at or order_date must be used")
        return v


MAX_SQL_VERSIONS = 50
D0_USER_SQL_FILE = "d0_user_sql_20261015.sql"
D0_PROPOSED_SQL_FILE = "d0_proposed_v2_20261015.sql"


class SqlVersion(BaseModel):
    """One saved SQL text. Saving never activates it: only a successful BigQuery validation does."""
    id: int
    sql: str = Field(max_length=100_000)
    sha256: str
    saved_at: str | None = None
    note: str | None = None
    validation: dict | None = None      # {status: VALID|INVALID, checked_at, statement_type, estimated_bytes, columns, error}


class SqlSource(BaseModel):
    mode: Literal["TABLE", "SQL"] = "TABLE"
    versions: list[SqlVersion] = Field(default_factory=list)
    active_version_id: int | None = None       # last version that PASSED validation; used by the scheduler
    # candidate unique key (output column names); empty = derived from the field mapping (order, SKU, FC, date)
    key_columns: list[str] = Field(default_factory=list)
    key_duplicate_policy: Literal["BLOCK", "SUM_ALL"] = "BLOCK"
    # scheduled runs of this feed on BigQuery (D0): OFF until the user turns it on after a successful validation
    schedule_enabled: bool = False

    @field_validator("key_columns")
    @classmethod
    def _keys(cls, v):
        for k in v:
            if not IDENT.match(k):
                raise ValueError(f"invalid key column {k!r}")
        return v


def _sha(s: str) -> str:
    import hashlib
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _d0_seed() -> SqlSource:
    """The D0 SQL given by the user (15/10/2026), stored VERBATIM as version 1 and NOT validated / NOT active."""
    from pathlib import Path
    d = Path(__file__).resolve().parent / "bq"
    text = (d / D0_USER_SQL_FILE).read_text(encoding="utf-8").rstrip("\n")
    prop = (d / D0_PROPOSED_SQL_FILE).read_text(encoding="utf-8").rstrip("\n")
    return SqlSource(mode="SQL", versions=[
        SqlVersion(id=1, sql=text, sha256=_sha(text), saved_at=None,
                   note="SQL D0 do người dùng cung cấp (yêu cầu ngày 15/10/2026) — lưu nguyên văn, chưa kiểm tra"),
        SqlVersion(id=2, sql=prop, sha256=_sha(prop), saved_at=None,
                   note="ĐỀ XUẤT hiệu chỉnh (15/10/2026) — chưa xác nhận nghiệp vụ, chưa kiểm tra, KHÔNG tự kích hoạt")],
        key_columns=[])


class SqlSourcesSettings(BaseModel):
    # history = order LINES: several lines of one order x SKU x FC x day are normal and summed (business rule
    # confirmed 16/10/2026); only fully identical rows are a data error (exact-duplicate gate). BLOCK stays selectable.
    history: SqlSource = Field(default_factory=lambda: SqlSource(mode="TABLE", key_duplicate_policy="SUM_ALL"))
    d0: SqlSource = Field(default_factory=_d0_seed)


class FeatureTableSettings(BaseModel):
    """1.3.1 (B11): feature table, feature name -> {enabled, contri}; a missing name = the default row (on, 1.0).
    Changed only through PUT /api/feature-table (confirmation, history + audit), never by the generic settings editor.
    Takes effect at the next training, which copies the non-default rows into model.feature_table of its run."""
    features: dict[str, FeatureRule] = Field(default_factory=dict)

    @field_validator("features")
    @classmethod
    def _features(cls, v):
        return _check_feature_table(v)


class DailyForecastSettings(BaseModel):
    """1.3.1 (B3-B12): daily forecast refresh with the model in use, its log, the open hours read, the SKU groups and the
    accuracy / feature reports (docs/ke_hoach_lgbm_chot.md). OFF by default: nothing runs and nothing is written. The
    trial mode ("Chạy thử – chưa dùng để mua hàng") changes only through its own confirmed endpoint."""
    enabled: bool = False
    trial_mode: bool = True
    # B3: published quantity = 0 below the threshold, otherwise rounded up
    rounding_threshold: float = Field(0.2, ge=0, le=1)
    # B8: values and actuals older than this many days are deleted after a successful refresh (run records are kept)
    log_retention_days: int = Field(120, ge=14, le=3650)
    # B6: BigQuery open-hours table (read-only) and the seller filter of the read
    openhours_table: str = "lakehouse-prod-394907.gold_buymed_vn2.openhours_by_sku"
    seller_code: str = "MEDX"
    # B9: accuracy reports: <reports_dir>\<report_subdir>\
    report_subdir: str = "theo-doi"

    @field_validator("openhours_table")
    @classmethod
    def _table(cls, v):
        v = (v or "").strip()
        if not TABLE_ID_RE.match(v):
            raise ValueError("openhours_table must be project.dataset.table")
        return v

    @field_validator("seller_code", "report_subdir")
    @classmethod
    def _code(cls, v):
        if not re.match(r"^[A-Za-z0-9_\-]{1,64}$", v or ""):
            raise ValueError("only letters, digits, '-' and '_' are allowed (1-64 characters)")
        return v


# 1.4.0 (SEL2): the candidate forecasts of every SKU x FC, exact names used in the tables and files
CANDIDATE_MODELS = ("MOC", "V33_L112", "V36_two_stage@0.6", "TSB", "DOW4", "AVG7")
SELLER_RULE_RE = re.compile(r"^(PENDING|SUM|MAX|SELLER:[A-Za-z0-9_\-]{1,64})$")
SUBDIR_PART_RE = re.compile(r"^[A-Za-z0-9_\-. ]{1,64}$")


def _iso_date(v: str, name: str) -> str:
    from datetime import date as _d
    if not v or not DATE_RE.match(v):
        raise ValueError(f"{name} must be YYYY-MM-DD")
    try:
        _d.fromisoformat(v)
    except ValueError as e:
        raise ValueError(f"{name} is not a valid date: {v}") from e
    return v


class Sel2PipelineSettings(BaseModel):
    """1.4.0 (SEL2): daily pipeline of 6 candidate forecasts per SKU x FC (CANDIDATE_MODELS), the per-SKU selection
    SEL2, the published integer quantity and the daily Excel export; it replaces the 1.3.1 daily training + refresh.
    ON by default. enabled = False is the EMERGENCY switch: it restores the exact 1.3.1 behaviour (daily training and
    forecast refresh of the model in use; nothing of this section runs or is written)."""
    enabled: bool = True
    # selection: probability cut-off of the two-stage candidate (fixed: it is part of the candidate name
    # V36_two_stage@0.6 stored in the tables), selection window and minimum days of a series, candidate used when the
    # selection cannot choose
    p_threshold: Literal[0.6] = 0.6
    window_days: int = Field(28, ge=1, le=365)
    min_days: int = Field(14, ge=1, le=365)
    fallback_model: str = "V33_L112"
    # period of the selection: rolling (ROLLING_B7) or a fixed period (both dates required, Vietnam days)
    group_mode: Literal["ROLLING_B7", "FIXED"] = "ROLLING_B7"
    group_fixed_start: str | None = None
    group_fixed_end: str | None = None
    # days of candidate forecasts kept (at least the 28-day selection window + the 7 horizon days)
    retention_days: int = Field(120, ge=35, le=3650)
    # daily Excel: <data folder>\<export_subdir>\, deadlines in Vietnam time (prev_week_deadline before export_deadline)
    export_subdir: str = "exports\\du_bao"
    export_deadline: str = "06:30"
    prev_week_deadline: str = "06:20"
    # re-export of the day after the AVG_DEMAND table refresh (HH:MM, Vietnam time; None = off, pending owner approval):
    # from that time, once per day, a new Excel version when the table changed after the read used by the latest export
    avg_reexport_time: str | None = None
    # weekly retraining of the LightGBM candidates (ISO weekday 1 = Monday ... 7 = Sunday)
    retrain_weekday: int = Field(1, ge=1, le=7)
    # time limit (seconds) of the CANDIDATE_TRAIN child process (instead of schedule.timeout_seconds): 3 trainings
    train_timeout_seconds: int = Field(10800, ge=600, le=43200)
    # lag of the BigQuery open hours in days (0 = off) and the first day read
    open_hours_lag_days: int = Field(2, ge=0, le=2)
    open_hours_history_start: str = "2026-01-01"
    # 1.4.17: first day whose open hours are KNOWN. The source writes total_open_hours = 0 (not NULL) where it has no
    # value (every line of 01/12/2024 - 05/01/2025, ~92 % of 06/01/2025; from 07/01/2025 only 0.1 - 1 % are real closed
    # days). Days before this date are "no open hours": the SEL2 data window is max(data_policy.window_start_date, this
    # date), so no such 0 is learned as "closed all day" (data/open_hours.clamp_start). Empty = off. The default does
    # not change a window that starts on or after it (the production window starts 2026-01-01)
    open_hours_known_from: str = "2025-01-07"
    # TSB candidate (Teunter-Syntetos-Babai): smoothing of the demand probability and size, history start
    tsb_alpha: float = Field(0.1, gt=0, le=1)
    tsb_beta: float = Field(0.1, gt=0, le=1)
    tsb_start: str = "2026-01-01"
    # AVG_DEMAND source (read-only BigQuery): current and historical tables, rows per seller
    avg_demand_table: str = "lakehouse-prod-394907.gold_buymed_vn2.fact_avg_demand_sku"
    avg_demand_hist_table: str = "lakehouse-prod-394907.gold_buymed_vn2.fact_avg_demand_sku_historical"
    # how the seller rows of a SKU x FC x day become one value: PENDING = not approved by the owner yet, SUM, MAX, or
    # SELLER:<CODE> (one seller only)
    avg_seller_rule: str = "PENDING"
    # 1.4.8 spike cleaning (owner 08/11/2026; OFF by default, OFF = the numbers of 1.4.7: SEL2 does not read the
    # tables of migration 0013, which the nightly SPIKE_LINES job fills in either state): when ON the SEL2 training data
    # and candidate inputs read the demand minus the spike EXCESS of
    # the SO lines as of each day (ml/sel2/spike.py, logic v3, level 1); spike_e4_n = E4 rule: a SKU x FC with flagged
    # lines on >= N of the 30 days before the day is not cleaned. Part of config_version only when ON (store.config_version)
    spike_cleaning: bool = False
    spike_e4_n: int = Field(4, ge=1, le=30)
    # 1.4.16 (lot D): limits that were constants of their modules (defaults = the 1.4.15 values; read through
    # tunable()). SPIKE_LINES child time limit (later nights / first full flag run of the scope), how long the refresh /
    # training wait for it (spike_lines.py); free commit before a training, the SPIKE_LINES child and a day run next to
    # a training (ONE value: pipeline.MIN_COMMIT_MB, spike_lines.MIN_COMMIT_MB, jobs.OVERLAP_MIN_COMMIT_MB), before a
    # day run (pipeline.DAY_MIN_COMMIT_MB); seconds the runner adds to the child limits before its own TIMEOUT
    spike_timeout_seconds: int = Field(2700, ge=300, le=14400)
    spike_first_run_timeout_seconds: int = Field(7200, ge=600, le=43200)
    spike_wait_max_minutes: int = Field(45, ge=5, le=720)
    min_commit_mb: int = Field(3072, ge=512, le=65536)
    day_min_commit_mb: int = Field(1500, ge=256, le=65536)
    job_margin_seconds: int = Field(120, ge=30, le=1800)
    # 1.4.16 (lot J): oldest LightGBM training origin a forecast day may use, in days before the day's own origin
    # (pipeline.MODEL_MAX_AGE_DAYS; whole weeks: trainings exist on the retraining weekday only). 7 = the week before
    # (the rule of 1.4.0 - 1.4.15); at most 28 = four weeks (a model trained on data a month old)
    model_max_age_days: int = Field(7, ge=7, le=28, multiple_of=7)
    # 1.4.17 (Cach A): days per SKU x FC in the daily Excel and the forecast pages. 20 = the layout of 1.4.4 - 1.4.16
    # (default, nothing changes); 31 = the same file with horizon 21..31 added by the same weekly rule as 8..20
    # (export.py: _rows20; no model, no migration). A file whose warehouse would pass the sheet limit at 31 days is
    # written with 20 days (export.effective_horizon)
    horizon_days: Literal[20, 31] = 20

    @field_validator("fallback_model")
    @classmethod
    def _model(cls, v):
        if v not in CANDIDATE_MODELS:
            raise ValueError(f"fallback_model must be one of {', '.join(CANDIDATE_MODELS)}")
        return v

    @field_validator("group_fixed_start", "group_fixed_end")
    @classmethod
    def _group_date(cls, v, info):
        return None if v is None else _iso_date(v, info.field_name)

    @field_validator("open_hours_history_start", "tsb_start")
    @classmethod
    def _date(cls, v, info):
        return _iso_date(v, info.field_name)

    @field_validator("open_hours_known_from")
    @classmethod
    def _known_from(cls, v):
        v = (v or "").strip()
        return v if not v else _iso_date(v, "open_hours_known_from")

    @field_validator("export_subdir")
    @classmethod
    def _subdir(cls, v):
        # relative to the data folder: no drive, no root, no '..' (never written outside the data folder)
        parts = (v or "").replace("/", "\\").split("\\")
        if not v or any(not SUBDIR_PART_RE.match(p) or p.strip(" .") == "" for p in parts):
            raise ValueError("export_subdir must be a relative folder (letters, digits, ' ', '.', '-', '_'; "
                             "no drive, no leading '\\', no '..')")
        return v

    @field_validator("export_deadline", "prev_week_deadline")
    @classmethod
    def _hhmm(cls, v):
        if not HHMM.match(v):
            raise ValueError("time must be HH:MM (24h)")
        return v

    @field_validator("avg_reexport_time")
    @classmethod
    def _hhmm_opt(cls, v):
        if v is not None and not HHMM.match(v):
            raise ValueError("avg_reexport_time must be HH:MM (24h) or empty")
        return v

    @field_validator("avg_demand_table", "avg_demand_hist_table")
    @classmethod
    def _table(cls, v, info):
        v = (v or "").strip()
        if not TABLE_ID_RE.match(v):
            raise ValueError(f"{info.field_name} must be project.dataset.table")
        return v

    @field_validator("avg_seller_rule")
    @classmethod
    def _seller_rule(cls, v):
        if not SELLER_RULE_RE.match(v or ""):
            raise ValueError("avg_seller_rule must be PENDING, SUM, MAX or SELLER:<CODE>")
        return v

    @model_validator(mode="after")
    def _consistent(self):
        if self.min_days > self.window_days:
            raise ValueError(f"min_days ({self.min_days}) must not exceed window_days ({self.window_days})")
        if self.group_mode == "FIXED":
            if not (self.group_fixed_start and self.group_fixed_end):
                raise ValueError("group_mode FIXED needs group_fixed_start and group_fixed_end")
            if self.group_fixed_start > self.group_fixed_end:
                raise ValueError("group_fixed_start must not be after group_fixed_end")
        if self.prev_week_deadline >= self.export_deadline:
            raise ValueError("prev_week_deadline must be before export_deadline")
        if self.retention_days < self.window_days + 7:
            raise ValueError(f"retention_days ({self.retention_days}) must be at least window_days + 7 "
                             f"({self.window_days + 7}): the selection reads the forecasts of the last window + 7 days")
        return self

    @model_validator(mode="after")
    def _spike_limits(self, info: ValidationInfo):
        # 1.4.16: the first full flag run of a scope never gets a shorter time limit than the later nights. Checked when
        # a value is SAVED (settings_advanced, update / save); a stored document is read back as it is, so a document
        # stored before this check can never make the whole section unreadable (the runner takes the longer of the two)
        if not (info.context or {}).get("stored") \
                and self.spike_first_run_timeout_seconds < self.spike_timeout_seconds:
            raise ValueError(f"spike_first_run_timeout_seconds ({self.spike_first_run_timeout_seconds}) must be at least "
                             f"spike_timeout_seconds ({self.spike_timeout_seconds}): the first full flag run reads "
                             "more than a later night")
        return self


class HolidayEffectSettings(BaseModel):
    """1.4.17: the holiday factor (holiday/adjust.py) applied to the official forecast numbers (the daily Excel and the
    forecast pages), by TARGET day. No stored learning run or no factor for a target day = nothing changes, whatever
    these two values are. enabled False = the numbers of 1.4.16 cell for cell."""
    # ON from the 1.4.17 release (owner decision 19/12/2026); False = the factors are not applied anywhere
    enabled: bool = True
    # share of the REDUCING part of a factor that is applied: a learned factor f < 1 is used as f ** reduction_strength.
    # 1 = the learned factor as it is, 0.25 = the default (measured 19/12/2026: "a little over rather than under"),
    # 0 = no reduction (a factor below 1 is used as 1)
    reduction_strength: float = Field(0.25, ge=0, le=1)
    # cap of the INCREASING part: a learned factor f > 1 is used as min(f, max_increase); 1 = no increase
    max_increase: float = Field(1.5, ge=1, le=5)
    # holiday types (the `holiday_type` names of the holiday calendar / the learning run, e.g. "Tết Dương lịch") whose
    # factor is NOT applied, separated by commas; empty (default) = every learned type is applied. Stored normalised:
    # names trimmed, empty / repeated names dropped, joined by ", "
    disabled_types: str = Field("", max_length=1000)
    # 1.4.18 (owner request A1 21/12/2026): "auto" = the ceiling of the increasing part is computed after every learning
    # run (holiday/ceiling.py) and used for that run's types, never above max_increase_hard; "fixed" = max_increase for
    # every type (the behaviour of 1.4.17). A run learned before 1.4.18 has no computed ceiling: max_increase is used
    max_increase_mode: Literal["auto", "fixed"] = "auto"
    max_increase_hard: float = Field(2.0, ge=1.5, le=5)
    # 1.4.18 (owner request A2): the in-app scheduler learns the factors by itself before a holiday period starts within
    # auto_learn_days_before days (holiday/auto.py); an automatic run becomes active only after the safety gate (the total
    # forecast of the holiday days +-2 days of the newest Excel may change at most auto_learn_max_total_change_pct %
    # against the factors in use, else HELD); A2 (22/12/2026): the first automatic learning and a ceiling change are applied by
    # themselves when the gate passes; only the first learning after the owner's undo waits for approval
    auto_learn_enabled: bool = True
    auto_learn_days_before: int = Field(31, ge=1, le=120)
    auto_learn_max_total_change_pct: float = Field(5.0, gt=0, le=100)
    # B-5 (advisor LE22-B-ADV-2): the same comparison PER holiday type and PER day (a peak day can move far more than the
    # total): the largest change of one (type, day) may be at most auto_learn_max_day_change_pct %, else HELD
    auto_learn_max_day_change_pct: float = Field(15.0, gt=0, le=100)

    @field_validator("disabled_types")
    @classmethod
    def _disabled_types(cls, v):
        names = []
        for n in (v or "").split(","):
            n = " ".join(n.split())
            if n and n not in names:
                names.append(n)
        return ", ".join(names)


SECTIONS: dict[str, type[BaseModel]] = {
    "sql_sources": SqlSourcesSettings,
    "general": GeneralSettings,
    "horizons": HorizonSettings,
    "quality": QualitySettings,
    "model": ModelSettings,
    "import": ImportSettings,
    "data_policy": DataPolicySettings,
    "schedule": ScheduleSettings,
    "bigquery": BigQuerySettings,
    "daily_forecast": DailyForecastSettings,        # 1.3.1
    "feature_table": FeatureTableSettings,          # 1.3.1
    "sel2_pipeline": Sel2PipelineSettings,          # 1.4.0
    "holiday_effect": HolidayEffectSettings,        # 1.4.17
}


def get(section: str, conn=None):
    cls = SECTIONS[section]
    def _load(c):
        r = c.execute("SELECT value_json FROM app_settings WHERE section=?", (section,)).fetchone()
        if not r:
            return cls()
        data = json.loads(r[0])
        return cls.model_validate(data, context={"stored": True})
    if conn is not None:
        return _load(conn)
    with db.read() as c:
        return _load(c)


def tunable(section: str, key: str, fallback, conn=None):
    """1.4.16 (lot D): a limit that was a constant of its module, now a setting. Returns the stored value when it
    differs from the field's default; otherwise (default, key missing in settings stored by 1.4.15, settings unreadable) the
    module's own constant `fallback`, which equals that default: nothing changes until the user sets another value (and
    a test that patches the constant still gets its value)."""
    try:
        v = getattr(get(section, conn), key)
    except Exception as e:  # noqa: BLE001 - unreadable settings: the module constant
        if (section, key) not in _TUNABLE_WARNED:      # once per (section, key) and process: the log never floods
            _TUNABLE_WARNED.add((section, key))
            log.warning("setting %s.%s unreadable (%s): the module constant is used", section, key, type(e).__name__)
        return fallback
    return fallback if v is None or v == SECTIONS[section].model_fields[key].default else v


_TUNABLE_WARNED: set[tuple[str, str]] = set()


def save(section: str, value: dict | BaseModel, note: str | None = None, conn=None):
    cls = SECTIONS[section]
    ctx = None
    if section == "schedule" and not isinstance(value, cls):
        # 1.4.13: the 6-hour limit of d0_paused_until is checked only when that value itself changes; an already
        # stored pause is never re-rejected by another save (clock moved, time passed)
        if value.get("d0_paused_until") == get(section, conn).d0_paused_until:
            ctx = {"stored": True}
    model = value if isinstance(value, cls) else cls.model_validate(value, context=ctx)
    js = model.model_dump_json()

    def _save(c):
        c.execute("INSERT INTO app_settings(section, value_json, updated_at) VALUES (?,?,?) "
                  "ON CONFLICT(section) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                  (section, js, now_iso()))
        c.execute("INSERT INTO settings_history(section, value_json, changed_at, note) VALUES (?,?,?,?)",
                  (section, js, now_iso(), note))
        db.audit(c, "SETTINGS_SAVED", "settings", section, {"note": note})
    if conn is not None:
        _save(conn)
    else:
        with db.tx() as c:
            _save(c)
    return model


def update(section: str, patch: dict, note: str | None = None, conn=None):
    cur = get(section, conn).model_dump()
    cur.update(patch)
    return save(section, cur, note, conn)


def history(section: str, limit: int = 50) -> list[dict]:
    with db.read() as c:
        out = db.rows(c, "SELECT id, value_json, changed_at, note FROM settings_history WHERE section=? "
                         "ORDER BY id DESC LIMIT ?", (section, limit))
    for r in out:
        r["value"] = json.loads(r.pop("value_json"))
    return out


def reset(section: str, note: str = "reset to defaults"):
    return save(section, SECTIONS[section](), note)
