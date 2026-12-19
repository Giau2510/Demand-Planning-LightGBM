import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { get, post, put } from "../api";
import { useI18n } from "../i18n";
import { Card, Confirm, DateInput, ErrorBox, Field, Loading, OkBox, PageHeader, Term, fmtDate, fmtDatesInText, fmtPct, fmtTime, useAction, useAsync } from "../components/ui";
import { Icon } from "../components/icons";
import DataPolicyGuarded from "../components/DataPolicyGuarded";
import PresetsCard from "../components/PresetsCard";
import HolidayCalendarCard from "../components/HolidayCalendarCard";

type Setter = (patch: Record<string, any>) => void;

/** Section "Lưu" with a confirmation box: `ignore` = keys the server does not take from this card (not listed), `labels` = names shown */
interface ConfirmDiff { ignore: string[]; labels: Record<string, string> }

function Section({ section, title, children, warning, confirmDiff }: { section: string; title: ReactNode; warning?: ReactNode; confirmDiff?: ConfirmDiff; children: (v: any, set: Setter) => ReactNode }) {
  const { t } = useI18n();
  const remote = useAsync(() => get("/api/settings"), []);
  const [v, setV] = useState<any>(null);
  const [showHist, setShowHist] = useState(false);
  const hist = useAsync(() => (showHist ? get(`/api/settings/${section}/history`) : Promise.resolve(null)), [showHist]);
  const act = useAction();
  const [base, setBase] = useState<any>(null);   // the values as last loaded / saved: the "old" side of the confirmation box
  const [pending, setPending] = useState<[string, string, string][] | null>(null);
  useEffect(() => {
    if (remote.data) { setV(remote.data[section]); setBase(remote.data[section]); }
  }, [remote.data, section]);
  if (!v) return <Card title={title}><Loading /></Card>;
  const set: Setter = (patch) => setV({ ...v, ...patch });
  const send = async () => {
    const r = await act.run(() => put(`/api/settings/${section}`, v), t("common.saved"));
    if (r) {
      setV(r);
      setBase(r);
      hist.reload();
    }
  };
  const fmtVal = (k: string, x: unknown) => {
    if (x === null || x === undefined || x === "") return "—";
    if (Array.isArray(x)) return x.join(", ") || "—";
    if (typeof x === "boolean") return x ? t("common.yes") : t("common.no");
    return k === "min_date" ? fmtDate(String(x)) : String(x);
  };
  const save = async () => {
    if (!confirmDiff) { await send(); return; }
    // card with a confirmation box: only the fields that really changed are listed; nothing changed = nothing is sent
    const rows: [string, string, string][] = Object.keys(v)
      .filter((k) => !confirmDiff.ignore.includes(k) && JSON.stringify(v[k]) !== JSON.stringify(base?.[k]))
      .map((k): [string, string, string] => [confirmDiff.labels[k] ?? k, fmtVal(k, base?.[k]), fmtVal(k, v[k])]);
    if (!rows.length) {
      act.setError(null);
      act.setOk(t("cfg.nothing_to_save"));
      return;
    }
    setPending(rows);
  };
  const reset = async () => {
    const r = await act.run(() => post(`/api/settings/${section}/reset`), t("common.saved"));
    if (r) { setV(r); setBase(r); }
  };
  return (
    <Card title={title} actions={<>
      <button onClick={() => setShowHist(!showHist)} aria-expanded={showHist}><Icon name="settingsHistory" />{t("common.history")}</button>
      <button onClick={reset} disabled={act.busy}><Icon name="reset" />{t("common.reset")}</button>
      <button className="primary" onClick={save} disabled={act.busy}><Icon name="save" />{t("common.save")}</button>
    </>}>
      {warning}
      <ErrorBox error={act.error} />
      <OkBox text={act.ok} />
      <div className="form-grid">{children(v, set)}</div>
      <Confirm open={!!pending} title={t("cfg.save_confirm_title")} confirmLabel={t("cfg.save_confirm_btn")}
        onCancel={() => setPending(null)} onConfirm={() => { setPending(null); void send(); }}>
        <p className="small">{t("cfg.save_confirm_intro")}</p>
        <ul className="small" data-testid="cfg-save-diff">
          {(pending ?? []).map(([n, o, w]) => <li key={n}>{n}: {o} → <b>{w}</b></li>)}
        </ul>
      </Confirm>
      {showHist && hist.data && (
        <details open className="hist">
          <summary>{t("common.history")}</summary>
          <table className="tbl small">
            <tbody>
              {hist.data.map((h: any) => (
                <tr key={h.id}><td className="nowrap">{fmtTime(h.changed_at)}</td><td className="mono">{fmtDatesInText(JSON.stringify(h.value).slice(0, 220))}</td><td>{h.note}</td></tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </Card>
  );
}

const Num = ({ v, k, set, step = 1, min }: { v: any; k: string; set: Setter; step?: number; min?: number }) => (
  <input type="number" step={step} min={min} value={v[k] ?? ""} onChange={(e) => set({ [k]: e.target.value === "" ? null : Number(e.target.value) })} />
);
const Bool = ({ v, k, set }: { v: any; k: string; set: Setter }) => (
  <input type="checkbox" checked={!!v[k]} onChange={(e) => set({ [k]: e.target.checked })} />
);

function HorizonEditor({ v, set }: { v: any; set: Setter }) {
  const { t } = useI18n();
  const [custom, setCustom] = useState("");
  const [err, setErr] = useState(false);
  const toggle = (h: number) => set({ enabled: v.enabled.includes(h) ? v.enabled.filter((x: number) => x !== h) : [...v.enabled, h].sort((a: number, b: number) => a - b) });
  const add = () => {
    const n = Number(custom);
    if (!Number.isInteger(n) || n < 1 || n > v.max_allowed_days) {
      setErr(true);
      return;
    }
    setErr(false);
    set({ choices: Array.from(new Set([...v.choices, n])).sort((a, b) => a - b), enabled: Array.from(new Set([...v.enabled, n])).sort((a, b) => a - b) });
    setCustom("");
  };
  return (
    <div className="full">
      <p className="small">{t("cfg.horizons_help")}</p>
      <div className="chips">
        {v.choices.map((h: number) => (
          <label key={h} className={v.enabled.includes(h) ? "chip on" : "chip"}>
            <input type="checkbox" checked={v.enabled.includes(h)} onChange={() => toggle(h)} /> {h} {t("common.days")}
          </label>
        ))}
      </div>
      <div className="row">
        <Field label={t("cfg.add_custom")} help={err ? <span className="bad-t">{t("cfg.invalid_int")}</span> : undefined}>
          <input type="number" min={1} step={1} value={custom} onChange={(e) => setCustom(e.target.value)} />
        </Field>
        <button onClick={add}><Icon name="save" />{t("cfg.add")}</button>
        <Field label={t("cfg.max_allowed")}><Num v={v} k="max_allowed_days" set={set} min={1} /></Field>
      </div>
    </div>
  );
}

/** 1.2.0 feature groups. Historical demand = lags + rolling statistics of the demand; price = quantity-weighted unit
 * price of the order lines. Calendar and SKU / FC codes are always part of the model. A group that is on but has no data
 * in the active source is left out of the next training (shown here). Changes apply to the NEXT training only: a model
 * in use keeps the exact feature list it was trained with. */
export function FeatureGroups({ v, set }: { v: any; set: Setter }) {
  const { t } = useI18n();
  const reg = useAsync(() => get("/api/features/registry"), []);
  const price = reg.data?.decisions?.price;
  const hist = !!(v.feature_lags || v.feature_rolling);
  const none = !v.feature_lags && !v.feature_rolling && !v.feature_price;
  return (
    <>
      <div className="full"><b>{t("cfg.feature_groups")}</b> <span className="small muted">{t("cfg.fg_note")}</span></div>
      <Field label={t("cfg.fg_history")}>
        <label className="row small">
          <input type="checkbox" data-testid="fg-history" checked={hist}
            onChange={(e) => set({ feature_lags: e.target.checked, feature_rolling: e.target.checked })} />{t("cfg.fg_history_desc")}
        </label>
      </Field>
      <Field label={t("cfg.fg_price")}>
        <label className="row small">
          <input type="checkbox" data-testid="fg-price" checked={!!v.feature_price} onChange={(e) => set({ feature_price: e.target.checked })} />{t("cfg.fg_price_desc")}
        </label>
        {v.feature_price && price && !price.used && (
          <div className="alert warn small" data-testid="fg-price-nodata">{t("cfg.fg_price_nodata").replace("{c}", fmtPct(price.coverage ?? 0))}</div>
        )}
      </Field>
      <Field label={t("cfg.fg_weekday")}>
        <label className="row small">
          {/* 1.2.8: own switch; not saved yet (null) = follows the calendar group, i.e. on - as every earlier model */}
          <input type="checkbox" data-testid="fg-weekday" checked={v.feature_weekday ?? v.feature_calendar ?? true}
            onChange={(e) => set({ feature_weekday: e.target.checked })} />{t("cfg.fg_weekday_desc")}
        </label>
        <div className="small muted">{t("cfg.fg_weekday_note")}</div>
      </Field>
      <Field label={t("cfg.fg_open_hours")}>
        {/* 1.2.9: mandatory input of the BigQuery source - shown, never a switch (the API refuses a value) */}
        <label className="row small">
          <input type="checkbox" data-testid="fg-open-hours" checked disabled />{t("cfg.fg_open_hours_desc")}
        </label>
      </Field>
      <Field label={t("cfg.fg_customer")}>
        {/* 1.2.9b: OFF by default; used only when ON and the source rows carry the aggregates of a mapped customer column */}
        <label className="row small">
          <input type="checkbox" data-testid="fg-customer" checked={!!v.feature_customer}
            onChange={(e) => set({ feature_customer: e.target.checked })} />{t("cfg.fg_customer_desc")}
        </label>
        {v.feature_customer && reg.data?.decisions?.customer && !reg.data.decisions.customer.used && (
          <div className="alert warn small" data-testid="fg-customer-nodata">{t("cfg.fg_customer_nodata")}</div>
        )}
      </Field>
      <div className="full small muted">{t("cfg.fg_always")}</div>
      {none && <div className="full alert error small" data-testid="fg-empty">{t("cfg.fg_empty")}</div>}
      <Field label={t("cfg.strategy")}>
        <select data-testid="strategy" value={v.forecast_strategy ?? "RECURSIVE"} onChange={(e) => set({ forecast_strategy: e.target.value })}>
          <option value="RECURSIVE">{t("cfg.strategy.RECURSIVE")}</option>
          <option value="DIRECT">{t("cfg.strategy.DIRECT")}</option>
        </select>
      </Field>
      {v.forecast_strategy === "DIRECT" && (
        <>
          <Field label={t("cfg.direct_origins")}><Num v={v} k="direct_origins" set={set} min={1} /></Field>
          <Field label={t("cfg.direct_origin_step_days")}><Num v={v} k="direct_origin_step_days" set={set} min={1} /></Field>
        </>
      )}
    </>
  );
}

// the data_policy fields that the guarded card below edits; the generic Save / Reset of the old card never changes them
const GUARDED_KEYS = ["window_start_date", "history_change_policy", "history_day_check", "source_time_travel_hours", "training_start_rule"];

export default function Config() {
  const { t } = useI18n();
  return (
    <div className="stack">
      <PageHeader icon="config" title={t("nav.config")} desc={t("page.config.desc")} />
      <Section section="horizons" title={t("cfg.horizons")}>{(v, set) => <HorizonEditor v={v} set={set} />}</Section>

      <Section section="quality" title={<Term id="quality_gate">{t("cfg.quality")}</Term>} warning={<div className="alert warn">{t("cfg.quality_warning")}</div>}>
        {(v, set) => (
          <>
            <Field label={<Term id="wape">{t("cfg.wape_max")}</Term>}><Num v={v} k="wape_max" set={set} step={0.01} /></Field>
            <Field label={<Term id="bias">{t("cfg.bias_max")}</Term>}><Num v={v} k="abs_bias_max" set={set} step={0.01} /></Field>
            <Field label={t("cfg.min_points")}><Num v={v} k="min_backtest_points" set={set} /></Field>
            <Field label={<Term id="mape">{t("cfg.mape_min")}</Term>}><Num v={v} k="mape_min_actual" set={set} step={0.5} /></Field>
            <Field label={t("cfg.beat_baseline")}><Bool v={v} k="require_beat_baseline" set={set} /></Field>
            <Field label={t("cfg.approved")}><Bool v={v} k="approved_by_business" set={set} /></Field>
            <Field label={t("cfg.below_policy")}>
              <select data-testid="below-policy" value={v.below_threshold_policy ?? "PUBLISH_WITH_WARNING"} onChange={(e) => set({ below_threshold_policy: e.target.value })}>
                <option value="PUBLISH_WITH_WARNING">{t("cfg.below_policy.PUBLISH_WITH_WARNING")}</option>
                <option value="BLOCK">{t("cfg.below_policy.BLOCK")}</option>
              </select>
            </Field>
          </>
        )}
      </Section>

      <Section section="model" title={<Term id="features">{t("cfg.model")}</Term>}>
        {(v, set) => (
          <>
            <FeatureGroups v={v} set={set} />
            <div className="full"><b><Term id="fallback">{t("cfg.fallback")}</Term></b></div>
            {["min_total_history_days", "min_series_history_days", "inactive_days", "fallback_window_days"].map((k) => (
              <Field key={k} label={t(`cfg.${k}`)}><Num v={v} k={k} set={set} /></Field>
            ))}
            <Field label={t("cfg.intermittent_zero_share")}><Num v={v} k="intermittent_zero_share" set={set} step={0.05} /></Field>
            <div className="full"><b><Term id="backtesting">{t("cfg.backtest")}</Term></b></div>
            {["backtest_folds", "backtest_horizon_days", "backtest_step_days"].map((k) => (
              <Field key={k} label={t(`cfg.${k}`)}><Num v={v} k={k} set={set} /></Field>
            ))}
            <div className="full"><b>{t("cfg.lgbm")}</b></div>
            <Field label={t("cfg.num_boost_round")}><Num v={v} k="num_boost_round" set={set} /></Field>
            <Field label={t("cfg.learning_rate")}><Num v={v} k="learning_rate" set={set} step={0.01} /></Field>
            <Field label={t("cfg.num_leaves")}><Num v={v} k="num_leaves" set={set} /></Field>
            <Field label={t("cfg.max_train_days")}><Num v={v} k="max_train_days" set={set} /></Field>
            <Field label={t("cfg.objective")}>
              <select value={v.objective} onChange={(e) => set({ objective: e.target.value })}>
                {["tweedie", "poisson", "regression", "regression_l1"].map((o) => <option key={o}>{o}</option>)}
              </select>
            </Field>
          </>
        )}
      </Section>

      <Section section="data_policy" title={t("cfg.data_policy")}
        confirmDiff={{ ignore: GUARDED_KEYS, labels: { stale_check_sources: t("cfg.stale_sources"), max_data_lag_days: t("cfg.max_lag"), late_data_lookback_days: t("cfg.late_lookback"),
          min_date: t("cfg.min_date"), price_outlier_factor: t("cfg.price_outlier") } }}
        warning={<>
          <p className="small muted" data-testid="cfg-guarded-note">{t("gp.old_note")}</p>
          <p className="small muted" data-testid="cfg-old-undo-note">{t("cfg.old_undo_note")}</p>
          <div className="alert info small" data-testid="cfg-guarded-reset-note">
            <b>{t("cfg.guarded_reset_title")}</b>
            <ul>
              {["gp.policy", "gp.window", "gp.day_check", "gp.hours", "gp.tsr"].map((k) => <li key={k}>{t("cfg.guarded_reset_item").replace("{n}", t(k))}</li>)}
            </ul>
          </div>
        </>}>
        {(v, set) => (
          <>
            <Field label={<Term id="freshness">{t("cfg.stale_sources")}</Term>}>
              <div className="row">
                {["DEMO", "MANUAL_IMPORT", "BIGQUERY"].map((s) => (
                  <label key={s} className="row small">
                    <input type="checkbox" checked={v.stale_check_sources.includes(s)}
                      onChange={(e) => set({ stale_check_sources: e.target.checked ? [...v.stale_check_sources, s] : v.stale_check_sources.filter((x: string) => x !== s) })} />{s}
                  </label>
                ))}
              </div>
            </Field>
            <Field label={t("cfg.max_lag")}><Num v={v} k="max_data_lag_days" set={set} /></Field>
            <Field label={t("cfg.late_lookback")}><Num v={v} k="late_data_lookback_days" set={set} /></Field>
            <Field label={t("cfg.min_date")}><DateInput value={v.min_date ?? ""} onChange={(d) => set({ min_date: d || null })} /></Field>
            <Field label={t("cfg.training_start_rule")}>
              <select data-testid="cfg-training-start-rule" value={v.training_start_rule ?? "WINDOW_START"} disabled>
                <option value="WINDOW_START">{t("cfg.tsr.WINDOW_START")}</option>
                <option value="OPEN_HOURS_COVERAGE">{t("cfg.tsr.OPEN_HOURS_COVERAGE")}</option>
              </select>
              <span className="small muted">{t("cfg.training_start_rule_desc")}</span>
              <span className="small muted" data-testid="cfg-tsr-moved">{t("cfg.tsr_moved")}</span>
            </Field>
            <Field label={t("cfg.price_outlier")}><Num v={v} k="price_outlier_factor" set={set} step={0.5} /></Field>
          </>
        )}
      </Section>

      <DataPolicyGuarded />

      <Section section="import" title={t("cfg.import")}>
        {(v, set) => (
          <>
            <Field label={t("cfg.max_file_mb")}><Num v={v} k="max_file_mb" set={set} /></Field>
            <Field label={t("cfg.max_rows")}><Num v={v} k="max_rows" set={set} /></Field>
            <Field label={t("cfg.grain_policy")}>
              <select value={v.grain_conflict_policy} onChange={(e) => set({ grain_conflict_policy: e.target.value })}>
                <option value="ERROR">{t("cfg.grain.ERROR")}</option>
                <option value="SUM">{t("cfg.grain.SUM")}</option>
              </select>
            </Field>
          </>
        )}
      </Section>

      <Section section="schedule" title={t("cfg.schedule")} warning={<p className="small muted">{t("job.offline_note")}</p>}>
        {(v, set) => (
          <>
            <div className="full alert info small" data-testid="cfg-schedules-link">
              {t("cfg.schedules_moved")} <Link to="/schedules">{t("nav.schedules")} →</Link>
            </div>
            <Field label={t("cfg.grace")}><Num v={v} k="slot_grace_minutes" set={set} /></Field>
            <div className="full"><b><Term id="retry">{t("cfg.retry")}</Term></b></div>
            <Field label={t("cfg.max_attempts")}><Num v={v} k="max_attempts" set={set} /></Field>
            <Field label={t("cfg.retry_base")}><Num v={v} k="retry_base_seconds" set={set} /></Field>
            <Field label={t("cfg.retry_max")}><Num v={v} k="retry_max_seconds" set={set} /></Field>
            <Field label={t("cfg.timeout")}><Num v={v} k="timeout_seconds" set={set} /></Field>
          </>
        )}
      </Section>

      <HolidayCalendarCard />

      <PresetsCard />
    </div>
  );
}
