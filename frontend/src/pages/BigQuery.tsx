import { useEffect, useRef, useState } from "react";
import { get, post, put } from "../api";
import { useSystem } from "../App";
import { useI18n } from "../i18n";
import GoogleAuth from "./GoogleAuth";
import { Card, Confirm, DateInput, ErrorBox, Field, Loading, OkBox, PageHeader, Pill, YesNo, fmtBytes, fmtDate, fmtNum, fmtPct, fmtTime, useAction, useAsync } from "../components/ui";
import { Icon } from "../components/icons";
import { stable, useFmt } from "../components/guardedShared";

// 1.4.16: the Save of the connection card asks for a typed confirmation (it writes the whole `bigquery` settings section).
/** the fields of PUT /api/settings/bigquery that turn production mode OFF when they change (BQ_CONNECTION_KEYS, api/data_routes.py) */
const BQ_CONNECTION_KEYS = ["project_id", "dataset_id", "location", "source_table", "field_mapping", "auth_method", "service_account_file",
  "created_at_is_utc", "partition_column", "reference_mapping", "history_start_date", "exact_duplicate_policy", "oauth_enabled", "oauth_client_id"];
/** sent with the Save but ignored by the server (changed only by the activate / mapping endpoints): never shown as a change */
const BQ_NOT_SAVED = ["production_enabled", "schema_snapshot", "oauth_enabled"];
const BQ_LABELS: Record<string, string> = { project_id: "bq.project", dataset_id: "bq.dataset", location: "bq.location", source_table: "bq.table",
  partition_column: "bq.partition", created_at_is_utc: "bq.utc", auth_method: "bq.auth", service_account_file: "bq.sa_file", maximum_bytes_billed: "bq.max_bytes",
  initial_history_days: "bq.initial_days", history_start_date: "bq.history_start", exact_duplicate_policy: "bq.dup_policy", completion_table: "bq.completion_table",
  completion_date_column: "bq.completion_date", completion_status_column: "bq.completion_status", completion_status_value: "bq.completion_value" };
/** today in Vietnam (yyyy-mm-dd), for the text to type */
function vnToday(): string {
  try { return new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Ho_Chi_Minh" }); } catch { return new Date().toISOString().slice(0, 10); }
}

function Issues({ items, tone }: { items: any[]; tone: "bad" | "warn" }) {
  const { t } = useI18n();
  if (!items?.length) return null;
  return (
    <ul className={`small ${tone === "bad" ? "bad-t" : ""}`}>
      {items.map((x: any, i: number) => (
        <li key={i}><b>{t(`bq.code.${x.code}`)}</b> <span className="mono muted">{x.code}</span>
          {x.detail !== undefined && x.detail !== null && <span className="muted"> — {typeof x.detail === "object" ? JSON.stringify(x.detail) : String(x.detail)}</span>}</li>
      ))}
    </ul>
  );
}

export function ValidationView({ v, current }: { v: any; current: boolean }) {
  const { t } = useI18n();
  if (!v) return null;
  if (v.error) return <div className="alert bad" data-testid="bq-validation">{t("bq.failed")}: {v.error.code} — {v.error.detail ?? ""} ({fmtTime(v.checked_at)})</div>;
  const s = v.stats ?? {};
  const rec = v.reconciliation ?? {};
  return (
    <div className="stack" data-testid="bq-validation">
      <div className="row wrap">
        {v.passed ? <Pill status="OK" label={t("bq.passed")} /> : <Pill status="FAILED" label={t("bq.failed")} />}
        <span className="small">{t("bq.last_checked")}: <b>{fmtTime(v.checked_at)}</b> · {t("bq.range")}: <b>{fmtDate(v.range?.start)} – {fmtDate(v.range?.end)}</b> · {t("bq.est_bytes")}: {fmtBytes(v.estimated_bytes)} · {t("bq.mapping_hash")} <span className="mono">{v.mapping_hash}</span></span>
      </div>
      {!current && <div className="alert warn">{t("bq.validation_stale")}</div>}
      <table className="tbl small" data-testid="bq-validation-stats">
        <tbody>
          <tr><td>{t("bq.rows_read")}</td><td className="num">{fmtNum(rec.rows_read)}</td><td>{t("bq.rows_valid")}</td><td className="num">{fmtNum(rec.rows_valid)}</td><td>{t("bq.rows_excluded")}</td><td className="num">{fmtNum(rec.rows_excluded)}</td></tr>
          <tr><td>{t("bq.qty_read")}</td><td className="num">{fmtNum(rec.qty_read, 2)}</td><td>{t("bq.qty_valid")}</td><td className="num">{fmtNum(rec.qty_valid, 2)}</td><td>{t("bq.reconciliation")}</td><td>{rec.rows_ok && rec.qty_ok ? <Pill status="OK" /> : <Pill status="FAILED" />}</td></tr>
          <tr><td>{t("bq.n_sku")}</td><td className="num">{fmtNum(s.n_sku)}</td><td>{t("bq.n_fc")}</td><td className="num">{fmtNum(s.n_fc)}</td><td>{t("bq.n_series")}</td><td className="num">{fmtNum(s.n_series)}</td></tr>
          <tr><td>{t("bq.n_days")}</td><td className="num">{fmtNum(s.n_days)}</td><td>min</td><td>{fmtDate(s.min_date)}</td><td>max</td><td>{fmtDate(s.max_date)}</td></tr>
        </tbody>
      </table>
      {v.duplicate_check && <div><b className="small">{t("bq.code.EXACT_DUPLICATES")}</b><DupCounts d={v.duplicate_check} /></div>}
      <div>
        <b className="small">{t("bq.exclusions")}</b>
        <table className="tbl small"><tbody>
          {Object.entries(v.exclusions ?? {}).map(([k, x]: [string, any]) => (
            <tr key={k}><td>{t(`bq.code.${k}`)}</td><td className="mono">{k}</td><td className="num">{fmtNum(x.rows)}</td><td className="num">{fmtNum(x.qty, 2)}</td></tr>
          ))}
          <tr><td>{t("bq.code.NULL_DATE")}</td><td className="mono">NULL_DATE</td><td className="num">{fmtNum(rec.rows_null_date_outside_range)}</td><td /></tr>
        </tbody></table>
      </div>
      {v.blocking_issues?.length > 0 && <div className="alert bad" data-testid="bq-blocking"><b>{t("bq.blocking")}</b><Issues items={v.blocking_issues} tone="bad" /></div>}
      {v.warnings?.length > 0 && <div className="alert warn"><b>{t("bq.warnings")}</b><Issues items={v.warnings} tone="warn" /></div>}
      {v.missing_days?.count > 0 && <p className="small">{t("bq.missing_days")}: <b>{v.missing_days.count}</b> — {v.missing_days.days.slice(0, 31).map((d: string) => fmtDate(d)).join(", ")}{v.missing_days.count > 31 ? " …" : ""}</p>}
      {v.fc_gaps?.length > 0 && <p className="small">{t("bq.fc_gaps")}: {v.fc_gaps.slice(0, 10).map((g: any) => `${g.fc_id} (${g.days_without_rows})`).join(", ")}</p>}
      {v.outbound_vs_demand && <p className="small">{t("bq.outbound")}: Σ outbound <b>{fmtNum(v.outbound_vs_demand.sum_outbound_valid, 2)}</b> / Σ demand <b>{fmtNum(v.outbound_vs_demand.sum_demand_valid, 2)}</b> = <b>{fmtPct(v.outbound_vs_demand.ratio_outbound_to_demand)}</b></p>}
      {Object.keys(v.categories ?? {}).length > 0 && (
        <div className="row wrap">
          {Object.entries(v.categories).map(([f, items]: [string, any]) => (
            <table key={f} className="tbl small"><thead><tr><th colSpan={3}>{t("bq.categories")}: {f}</th></tr></thead><tbody>
              {items.slice(0, 15).map((c: any, i: number) => <tr key={i}><td className="mono">{c.value ?? "NULL"}</td><td className="num">{fmtNum(c.rows)}</td><td className="num">{fmtNum(c.qty_valid, 2)}</td></tr>)}
            </tbody></table>
          ))}
        </div>
      )}
      {Object.keys(v.reference_completeness ?? {}).length > 0 && (
        <table className="tbl small"><thead><tr><th colSpan={3}>{t("bq.refs")}</th></tr></thead><tbody>
          {Object.entries(v.reference_completeness).map(([f, r]: [string, any]) => (
            <tr key={f}><td className="mono">{f} ← {r.column}</td><td className="num">{fmtNum(r.non_null)}</td><td className="num">{fmtPct(r.share)}</td></tr>
          ))}
        </tbody></table>
      )}
    </div>
  );
}

const STEP_PILL: Record<string, string> = { PASSED: "OK", FAILED: "FAILED", BLOCKED: "FAILED", NOT_RUN: "PENDING", SKIPPED: "SKIPPED", WARNING: "WARNING" };
const RUN_PILL: Record<string, string> = { READY: "OK", SOURCE_INCOMPLETE: "WARNING", BLOCKED: "FAILED", FAILED: "FAILED" };
const reportUrl = (name: string) => `/api/bigquery/duplicate-reports/${encodeURIComponent(name)}`;

/** Duplicate report file(s) of a duplicate check: the .xlsx, or the CSV fallback when the workbook could not be written. */
export function DupReport({ rep }: { rep: any }) {
  const { t } = useI18n();
  if (!rep) return null;
  const files: string[] = rep.file ? [rep.file] : rep.files ?? [];
  return (
    <div className="stack small" data-testid="bq-dup-report">
      {rep.format === "csv" && <div className="alert warn">{t("bq.dup_report_csv")}: {rep.xlsx_error}</div>}
      {!files.length && <div className="alert bad">{t("bq.dup_report_failed")}: {rep.error ?? rep.xlsx_error}</div>}
      <div className="row wrap">{files.map((f) => <a key={f} className="btn" href={reportUrl(f)}><Icon name="download" />{t("bq.dup_report")}: {f}</a>)}</div>
    </div>
  );
}

/** Exact-duplicate counts (identical in every mapped column) + compared columns + report link. */
export function DupCounts({ d }: { d: any }) {
  const { t } = useI18n();
  if (!d) return null;
  return (
    <div className="stack" data-testid="bq-dup-check">
      <table className="tbl small"><tbody>
        <tr><td>{t("bq.dup_rows_checked")}</td><td className="num">{fmtNum(d.rows_checked)}</td><td>{t("bq.dup_groups")}</td><td className="num">{fmtNum(d.duplicate_groups)}</td></tr>
        <tr><td>{t("bq.dup_rows")}</td><td className="num">{fmtNum(d.duplicate_rows)}</td><td>{t("bq.dup_extra")}</td><td className="num">{fmtNum(d.extra_duplicate_rows)}</td></tr>
        {d.pending_orders?.rows > 0 && <tr data-testid="bq-dup-pending"><td>{t("bq.dup_pending")}</td><td className="num">{fmtNum(d.pending_orders.rows)}</td><td>{t("bq.dup_pending_identical")}</td><td className="num">{fmtNum(d.pending_orders.identical_rows)}</td></tr>}
        {d.pending_orders?.whole_row_rows > 0 && <tr data-testid="bq-dup-pending-whole"><td colSpan={3}>{t("bq.dup_pending_whole_row")}</td><td className="num">{fmtNum(d.pending_orders.whole_row_rows)}</td></tr>}
      </tbody></table>
      {d.pending_orders?.rows > 0 && <p className="small muted">{t("bq.dup_pending_note")}</p>}
      <p className="small muted">{t("bq.dup_compared")} ({d.columns?.length ?? 0}): <span className="mono">{(d.columns ?? []).map((c: any) => c.column).join(", ")}</span>
        {d.not_compared?.length > 0 && <> · {t("bq.dup_not_compared")}: <span className="mono">{d.not_compared.join(", ")}</span></>}</p>
      <DupReport rep={d.report} />
    </div>
  );
}

/** Result of "check duplicates & trial aggregation": every step of the next D-1 load, nothing written. */
export function IngestCheckView({ r }: { r: any }) {
  const { t, pick } = useI18n();
  if (!r) return null;
  const by: Record<string, any> = Object.fromEntries((r.steps ?? []).map((s: any) => [s.step, s]));
  const w = by.window ?? {}, a = by.aggregate ?? {}, rec = by.reconciliation ?? {}, cmp = by.compare ?? {};
  const dup = r.duplicate_check ?? (by.duplicates?.status === "PASSED" ? by.duplicates : null);
  const info = (s: any): string => {
    switch (["PASSED", "SKIPPED", "WARNING"].includes(s.status) ? s.step : "") {
      case "auth": return s.account ?? "";
      case "completeness": return s.completion_signal ? `${fmtDate(s.day)}: ${t("bq.ing.signal")}`
        : `${fmtDate(s.day)}: ${fmtNum(s.sufficiency?.rows_for_day)} ${t("bq.ing.rows")} (${t("bq.ing.avg7")} ${fmtNum(s.sufficiency?.avg_previous_7d, 0)}; ${t("bq.ing.min_ratio")} ${fmtPct(s.sufficiency?.ratio_required)})`;
      case "window": return `${fmtDate(s.start)} – ${fmtDate(s.end)}${s.full_reload ? ` · ${t("bq.ing.full")}` : ""}`;
      case "mapping": return `${s.compared_columns?.length ?? 0} ${t("bq.ing.cols")}`;
      case "duplicates": return s.status === "SKIPPED" ? `${t("bq.dup_policy")}: ${s.policy}` : `${fmtNum(s.duplicate_groups)} ${t("bq.dup_groups").toLowerCase()} · ${fmtNum(s.rows_checked)} ${t("bq.ing.rows")}`;
      case "aggregate": return `${fmtNum(s.rows_aggregated)} ${t("bq.ing.rows")} · Σ ${fmtNum(s.qty_total, 2)}`;
      case "reconciliation": return `${fmtNum(s.rows_read)} = ${fmtNum(s.rows_valid)} + ${fmtNum(s.rows_excluded)}`;
      default: return "";
    }
  };
  return (
    <div className="stack" data-testid="bq-ingest-result">
      <div className="row wrap">
        <Pill status={RUN_PILL[r.status] ?? "FAILED"} label={t(`bq.ing.${r.status}`)} />
        <span className="small">{t("bq.last_checked")}: <b>{fmtTime(r.checked_at)}</b> · <span className="mono">{r.table}</span>
          {w.start && <> · {t("bq.range")}: <b>{fmtDate(w.start)} – {fmtDate(w.end)}</b> ({t("bq.ing.today_excluded")} {fmtDate(w.today_excluded)})</>}</span>
      </div>
      <div className={`alert ${r.status === "READY" ? "info" : r.status === "BLOCKED" ? "bad" : "warn"} small`} data-testid="bq-ingest-note">{t(`bq.ing.${r.status}.note`)}</div>
      <table className="tbl small" data-testid="bq-ingest-steps"><tbody>
        {(r.steps ?? []).map((s: any) => (
          <tr key={s.step}>
            <td>{t(`bq.step.${s.step}`)}</td>
            <td><Pill status={STEP_PILL[s.status] ?? "PENDING"} label={t(`bq.stepst.${s.status}`)} /></td>
            <td>{s.error ? <span className="bad-t">{pick(s.error)}{s.error.detail ? <span className="muted"> — {s.error.detail}</span> : null}</span> : info(s)}</td>
          </tr>
        ))}
      </tbody></table>
      {dup && <DupCounts d={dup} />}
      {a.status === "PASSED" && (
        <table className="tbl small" data-testid="bq-ingest-numbers"><tbody>
          <tr><td>{t("bq.rows_read")}</td><td className="num">{fmtNum(rec.rows_read)}</td><td>{t("bq.rows_excluded")}</td><td className="num">{fmtNum(rec.rows_excluded)}</td></tr>
          <tr><td>{t("bq.ing.rows_aggregated")}</td><td className="num">{fmtNum(a.rows_aggregated)}</td><td>{t("bq.ing.qty_total")}</td><td className="num">{fmtNum(a.qty_total, 2)}</td></tr>
          {cmp.status === "PASSED" && <tr><td>{t("bq.ing.compare")}</td><td className="num" colSpan={3}>{fmtNum(cmp.series_days_new)} / {fmtNum(cmp.series_days_updated)} / {fmtNum(cmp.series_days_unchanged)} / {fmtNum(cmp.series_days_removed)}</td></tr>}
        </tbody></table>
      )}
      {r.readiness && <p className="small muted row wrap mid">{t("bq.ing.readiness")}: {t("bq.ing.r.source")} <b>{r.readiness.active_source}</b> · {t("bq.ing.r.production")} <YesNo v={!!r.readiness.production_enabled} /> · {t("bq.ing.r.validation")} <YesNo v={!!r.readiness.validation_current} /> · D-1 <YesNo v={!!r.readiness.d1_schedule_enabled} yes="ON" no="OFF" /></p>}
    </div>
  );
}

/** 1.4.9: the auxiliary tables (full id), checked and saved like the D-1 / D-0 tables (metadata only; the check requires
 * every column the app reads from the table). Shown only when the backend lists them. */
const AUX_TABLES = ["openhours", "avg_demand", "avg_demand_hist", "product_names"];

/** 1.2.0: the table of each feed, configured and checked separately (metadata only, no query, no cost). A table is saved
 * only after a PASSED check of that exact id; the D-1 table cannot change while production mode is on. */
/** `onSaved` (the page): the connection card reads its values again, so its next Save does not send the table that was just saved
 *  with its OLD value (the server refuses a changed registry key with 409 SETTINGS_FIELD_GUARDED). */
export function SourceTables({ onSaved }: { onSaved?: () => void } = {}) {
  const { t } = useI18n();
  const st = useAsync(() => get("/api/bigquery/source-tables"), []);
  const act = useAction();
  const [ids, setIds] = useState<Record<string, string>>({});
  const [res, setRes] = useState<Record<string, any>>({});
  useEffect(() => {
    if (st.data?.d1 && st.data?.d0) setIds(Object.fromEntries(["d1", "d0", ...AUX_TABLES].filter((k) => st.data[k]).map((k) => [k, st.data[k].table_id])));
  }, [st.data]);
  if (!st.data?.d1 || !st.data?.d0) return <Card icon="bigquery" title={t("bq.tables")}>{st.error ? <ErrorBox error={st.error} /> : <Loading />}</Card>;
  const aux = AUX_TABLES.filter((k) => st.data[k]);
  const row = (kind: string) => {
    const s = st.data[kind];
    const lc = res[kind] ?? s.last_check;
    return (
      <div key={kind} className="stack" data-testid={`table-${kind}`}>
        <Field label={t(`bq.table_${kind}`)} help={kind === "d1" || kind === "d0" ? undefined : <span data-testid={`table-${kind}-desc`}>{t(`bq.table_${kind}_desc`)}</span>}>
          <input data-testid={`table-${kind}-id`} value={ids[kind] ?? ""} onChange={(e) => setIds({ ...ids, [kind]: e.target.value })} />
        </Field>
        <div className="row wrap small">
          <button data-testid={`table-${kind}-check`} disabled={act.busy}
            onClick={async () => { const r = await act.run(() => post(`/api/bigquery/source-tables/${kind}/check`, { table_id: ids[kind] })); if (r) setRes({ ...res, [kind]: r }); }}><Icon name="quality" size={14} />{t("bq.table_check")}</button>
          <button className="primary" data-testid={`table-${kind}-save`} disabled={act.busy || (kind === "d1" && s.production_enabled && ids.d1 !== s.table_id)}
            onClick={async () => { const r = await act.run(() => put(`/api/bigquery/source-tables/${kind}`, { table_id: ids[kind] }), t("common.saved")); if (r) { setRes({}); st.reload(); onSaved?.(); } }}><Icon name="save" size={14} />{t("bq.table_save")}</button>
          {lc ? <Pill status={lc.status === "PASSED" ? "OK" : "FAILED"} label={`${lc.status} · ${fmtTime(lc.checked_at)}`} /> : <span className="muted">{t("bq.table_never_checked")}</span>}
          {s.optional && !(ids[kind] ?? "").trim() && <span className="muted" data-testid={`table-${kind}-unused`}>{t("bq.table_unused")}</span>}
          {kind === "d0" && <span className="muted">{t("bq.table_mode")}: <b>{s.mode}</b></span>}
        </div>
        {lc?.errors?.length > 0 && <Issues items={lc.errors.map((e: any) => ({ code: e.code, detail: e.column ? `${e.field ?? ""} → ${e.column}` : e.detail }))} tone="bad" />}
        {kind === "d1" && s.production_enabled && <div className="small muted">{t("bq.table_prod_lock")}</div>}
      </div>
    );
  };
  return (
    <Card icon="bigquery" title={t("bq.tables")}>
      <p className="small">{t("bq.tables_note")}</p>
      <ErrorBox error={act.error} />
      <OkBox text={act.ok} />
      {row("d1")}
      {row("d0")}
      {aux.length > 0 && <h4 data-testid="tables-aux">{t("bq.tables_aux")}</h4>}
      {aux.map(row)}
    </Card>
  );
}

export default function BigQuery() {
  const { t, pick } = useI18n();
  const sys = useSystem();
  const st = useAsync(() => get("/api/bigquery/status"), []);
  const [v, setV] = useState<any>(null);
  const [out, setOut] = useState<any>(null);
  const [est, setEst] = useState({ start: "", end: "" });
  const act = useAction();
  const [askReset, setAskReset] = useState(false);
  const [askSave, setAskSave] = useState(false);
  const [typed, setTyped] = useState("");
  const [phrase, setPhrase] = useState("");       // the text to type, fixed when the box opens
  const [noChange, setNoChange] = useState(false);
  const fmtVal = useFmt();
  const [kept, setKept] = useState<string[] | null>(null);
  const base = useRef<any>(null);      // the settings as last read: a field the user did not edit takes the new server value on every read
  useEffect(() => {
    if (!st.data) return;
    const fresh = st.data.settings;
    const prev = base.current;           // taken NOW: React may run the updater below later, after base.current was replaced
    setV((cur: any) => {
      if (!cur || !prev) return fresh;
      const merged = { ...fresh };
      for (const k of Object.keys(cur)) if (JSON.stringify(cur[k]) !== JSON.stringify(prev[k])) merged[k] = cur[k];   // an edit in progress stays
      return merged;
    });
    base.current = fresh;
  }, [st.data]);
  if (!v) return <div className="stack"><PageHeader icon="bigquery" title={t("nav.bigquery")} desc={t("page.bigquery.desc")} />{st.error ? <ErrorBox error={st.error} /> : <Loading />}</div>;
  const set = (p: any) => { setNoChange(false); setV({ ...v, ...p }); };
  // 1.4.16: only the fields that differ from the settings as last read are listed; nothing changed -> nothing is sent
  const saved: any = base.current ?? {};
  const changes = Object.keys(v).filter((k) => !BQ_NOT_SAVED.includes(k) && stable(v[k]) !== stable(saved[k]));
  const prodOff = !!saved.production_enabled && changes.some((k) => BQ_CONNECTION_KEYS.includes(k));
  const askSaving = () => {
    if (!changes.length) { setNoChange(true); return; }
    setNoChange(false);
    setTyped("");
    setPhrase(`LUU-KET-NOI-${vnToday()}`);
    setAskSave(true);
  };
  const cancelSave = () => { setAskSave(false); setTyped(""); };
  const save = async () => {
    setAskSave(false);
    setTyped("");
    const r = await act.run(() => put("/api/settings/bigquery", v), t("common.saved"));
    if (r) { setV(r); st.reload(); }
  };
  // 1.4.15: the reset puts back only what is NOT the connection (project, dataset, table, mapping, sign-in ... are kept)
  const doReset = async () => {
    setAskReset(false);
    const r = await act.run(() => post("/api/settings/bigquery/reset"), t("bq.reset_done"));
    if (r) {
      const { kept_keys, ...rest } = r;
      setV(rest);
      setKept(Array.isArray(kept_keys) ? kept_keys : []);
      st.reload();
    }
  };
  const call = async (path: string, body?: any) => {
    setOut(null);
    const r = await act.run(() => post(path, body));
    if (r) setOut({ path, r });
    st.reload();
    sys.reload();
  };
  const checks = st.data?.checks ?? {};
  const reqs = st.data?.activation?.requirements ?? {};
  const configured = v.dataset_id && v.source_table;
  const authErr = checks.auth?.error?.code;
  const needCreds = (!st.data?.adc_default_file_exists && !st.data?.adc_env_set && v.auth_method === "ADC" && st.data?.oauth?.status !== "SIGNED_IN")
    || authErr === "BQ_AUTH_MISSING" || authErr === "BQ_AUTH_EXPIRED";

  return (
    <div className="stack">
      <PageHeader icon="bigquery" title={t("nav.bigquery")} desc={t("page.bigquery.desc")} />
      {!configured && <div className="alert warn"><b>{t("bq.not_configured")}</b><br />{t("bq.blocked_note")}</div>}
      <ErrorBox error={act.error} />
      <OkBox text={act.ok} />
      {kept && (
        <div className="alert info small" data-testid="bq-reset-kept"><b>{t("bq.reset_kept")}</b> <span className="mono">{kept.join(", ")}</span></div>
      )}
      <Confirm open={askReset} title={t("bq.reset")} confirmLabel={t("bq.reset_confirm")} onCancel={() => setAskReset(false)} onConfirm={() => void doReset()}>
        <p className="small" data-testid="bq-reset-help">{t("bq.reset_help")}</p>
      </Confirm>
      {noChange && <div className="alert info small" data-testid="bqc-nochange">{t("bqc.no_change")}</div>}
      <Confirm open={askSave} title={t("bqc.title")} confirmLabel={t("bqc.confirm")} danger={prodOff} disabled={act.busy || typed.trim() !== phrase}
        onCancel={cancelSave} onConfirm={() => void save()}>
        <div className="stack">
          <p className="small">{t("bqc.intro")}</p>
          {prodOff && (
            <div className="alert bad" role="alert" data-testid="bqc-prod-off">
              <b>{t("bqc.prod_off_title")}</b>
              <p className="small">{t("bqc.prod_off_why")}</p>
              <p className="small">{t("bqc.prod_off_effect")}</p>
              <p className="small">{t("bqc.prod_off_fix")}</p>
            </div>
          )}
          <table className="tbl small" data-testid="bqc-changes">
            <thead><tr><th>{t("bqc.col_field")}</th><th>{t("bqc.col_current")}</th><th>{t("bqc.col_new")}</th></tr></thead>
            <tbody>
              {changes.map((k) => (
                <tr key={k} data-testid={`bqc-row-${k}`}>
                  <td>{BQ_LABELS[k] ? t(BQ_LABELS[k]) : ""} <span className="mono muted">{k}</span></td>
                  <td className="mono">{fmtVal(saved[k])}</td>
                  <td className="mono">{fmtVal(v[k])}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="alert warn small" data-testid="bqc-no-login">{t("bqc.no_login")}</div>
          <Field label={t("bqc.type_label")} help={<code className="code" data-testid="bqc-text">{phrase}</code>}>
            <input type="text" data-testid="bqc-input" autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} />
          </Field>
        </div>
      </Confirm>
      <GoogleAuth onChange={() => st.reload()} />
      <Card icon="config" title={t("bq.settings")} actions={<>
        <button data-testid="bq-reset" onClick={() => setAskReset(true)} disabled={act.busy}><Icon name="reset" />{t("bq.reset")}</button>
        <button className="primary" data-testid="bq-save" onClick={askSaving} disabled={act.busy}><Icon name="save" />{t("common.save")}</button>
      </>}>
        <div className="form-grid">
          <Field label={t("bq.project")}><input value={v.project_id} onChange={(e) => set({ project_id: e.target.value })} /></Field>
          <Field label={t("bq.dataset")}><input value={v.dataset_id} onChange={(e) => set({ dataset_id: e.target.value })} placeholder="(chưa có / not provided)" /></Field>
          <Field label={t("bq.location")}><input value={v.location} onChange={(e) => set({ location: e.target.value })} placeholder="asia-southeast1 / US / …" /></Field>
          <Field label={t("bq.table")}><input value={v.source_table} onChange={(e) => set({ source_table: e.target.value })} /></Field>
          <Field label={t("bq.partition")}><input value={v.partition_column} onChange={(e) => set({ partition_column: e.target.value })} /></Field>
          <Field label={t("bq.utc")}><input type="checkbox" checked={v.created_at_is_utc} onChange={(e) => set({ created_at_is_utc: e.target.checked })} /></Field>
          <Field label={t("bq.auth")}>
            <select value={v.auth_method} onChange={(e) => set({ auth_method: e.target.value })}>
              <option value="ADC">{t("bq.auth.ADC")}</option>
              <option value="SERVICE_ACCOUNT_FILE">{t("bq.auth.SERVICE_ACCOUNT_FILE")}</option>
            </select>
          </Field>
          {v.auth_method === "SERVICE_ACCOUNT_FILE" && (
            <Field label={t("bq.sa_file")}><input value={v.service_account_file} onChange={(e) => set({ service_account_file: e.target.value })} placeholder="C:\\keys\\bq-reader.json" /></Field>
          )}
          <Field label={t("bq.max_bytes")}><input type="number" value={v.maximum_bytes_billed} onChange={(e) => set({ maximum_bytes_billed: Number(e.target.value) })} /><span className="small">{fmtBytes(v.maximum_bytes_billed)}</span></Field>
          <Field label={t("bq.initial_days")}><input type="number" value={v.initial_history_days} onChange={(e) => set({ initial_history_days: Number(e.target.value) })} /></Field>
          <Field label={t("bq.history_start")}><input value={v.history_start_date ?? ""} onChange={(e) => set({ history_start_date: e.target.value })} placeholder="2026-01-01" /></Field>
          <Field label={t("bq.dup_policy")}>
            <select value={v.exact_duplicate_policy ?? "BLOCK"} onChange={(e) => set({ exact_duplicate_policy: e.target.value })}>
              {["BLOCK", "KEEP", "DROP_EXACT"].map((x) => <option key={x} value={x}>{t(`bq.dup.${x}`)}</option>)}
            </select>
          </Field>
          <div className="full"><b>{t("bq.completion")}</b></div>
          <Field label={t("bq.completion_table")}><input value={v.completion_table} onChange={(e) => set({ completion_table: e.target.value })} /></Field>
          <Field label={t("bq.completion_date")}><input value={v.completion_date_column} onChange={(e) => set({ completion_date_column: e.target.value })} /></Field>
          <Field label={t("bq.completion_status")}><input value={v.completion_status_column} onChange={(e) => set({ completion_status_column: e.target.value })} /></Field>
          <Field label={t("bq.completion_value")}><input value={v.completion_status_value} onChange={(e) => set({ completion_status_value: e.target.value })} /></Field>
        </div>
        <div className="alert info small">{t("bq.adc_help")}<br />ADC file: <YesNo v={!!st.data?.adc_default_file_exists} /> · GOOGLE_APPLICATION_CREDENTIALS: <YesNo v={!!st.data?.adc_env_set} /></div>
        <p className="small muted">{t("bq.cost_note")}</p>
      </Card>

      <SourceTables onSaved={() => st.reload()} />

      <Card icon="quality" title={t("bq.checks")}>
        <div className="row wrap">
          <button onClick={() => call("/api/bigquery/check-auth")} disabled={act.busy}><Icon name="key" />{t("bq.check_auth")}</button>
          <button onClick={() => call("/api/bigquery/test-connection")} disabled={act.busy || !v.dataset_id}><Icon name="bigquery" />{t("bq.test")}</button>
          <button onClick={() => call("/api/bigquery/schema")} disabled={act.busy || !configured}><Icon name="mapping" />{t("bq.schema")}</button>
          <button onClick={() => call("/api/bigquery/preview")} disabled={act.busy || !configured}><Icon name="search" />{t("bq.preview")}</button>
          <button onClick={() => call("/api/bigquery/profile", { days: 30 })} disabled={act.busy || !configured}><Icon name="chart" />{t("bq.profile")}</button>
          <button className="primary" data-testid="bq-validate" onClick={() => call("/api/bigquery/validate")} disabled={act.busy || !configured}><Icon name="quality" />{t("bq.validate")}</button>
          <button className="primary" data-testid="bq-ingest-check" onClick={() => call("/api/bigquery/ingest-check")} disabled={act.busy || !configured}><Icon name="ok" />{t("bq.ingest_check")}</button>
        </div>
        <p className="small muted">{t("bq.flow")}</p>
        <p className="small muted">{t("bq.ingest_check_note")}</p>
        {needCreds && <div className="alert warn" data-testid="bq-no-creds">{t("bq.no_creds")}</div>}
        <table className="tbl">
          <thead><tr><th>{t("bq.check_col")}</th><th>{t("common.status")}</th><th>{t("bq.last_checked")}</th><th>{t("common.details")}</th></tr></thead>
          <tbody>
            {["auth", "connection", "schema", "mapping", "profile", "validation"].map((k) => (
              <tr key={k}>
                <td>{t(`bq.check.${k}`)}</td>
                <td>{checks[k] ? <Pill status={checks[k].ok ? "OK" : "FAILED"} /> : <Pill status="PENDING" label="—" />}</td>
                <td className="small">{checks[k] ? `${t("bq.last_checked")}: ${fmtTime(checks[k].checked_at)}` : ""}</td>
                <td className="small">{checks[k]?.error ? pick(checks[k].error) + (checks[k].error.detail ? ` — ${checks[k].error.detail}` : "") : checks[k]?.location ? `location: ${checks[k].location}` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {Object.entries(checks.last_sync ?? {}).map(([k, s]: [string, any]) => (
          <p key={k} className="small">{t("bq.last_sync")}: <b>{fmtTime(s.synced_at)}</b> · watermark {s.watermark} · {s.rows_valid} rows · {fmtBytes(s.estimated_bytes)}</p>
        ))}
        <div className="row wrap">
          <Field label={t("common.from")}><DateInput value={est.start} onChange={(v) => setEst({ ...est, start: v })} ariaLabel={t("common.from")} /></Field>
          <Field label={t("common.to")}><DateInput value={est.end} onChange={(v) => setEst({ ...est, end: v })} ariaLabel={t("common.to")} /></Field>
          <button onClick={() => call("/api/bigquery/estimate", est)} disabled={act.busy || !configured || !est.start || !est.end}><Icon name="chart" />{t("bq.estimate")}</button>
        </div>
      </Card>

      {st.data?.validation && (
        <Card icon="quality" title={t("bq.validation")}>
          <ValidationView v={st.data.validation} current={!!st.data.validation_current} />
        </Card>
      )}

      {st.data?.ingest_check && (
        <Card icon="ok" title={t("bq.ingest_title")}>
          <IngestCheckView r={st.data.ingest_check} />
        </Card>
      )}

      {st.data?.duplicate_reports?.length > 0 && (
        <Card icon="file" title={t("bq.dup_reports")}>
          <ul className="small" data-testid="bq-dup-reports">
            {st.data.duplicate_reports.map((f: any) => <li key={f.name}><a href={reportUrl(f.name)}>{f.name}</a> · {fmtTime(f.modified)} · {fmtBytes(f.size)}</li>)}
          </ul>
        </Card>
      )}

      {out && out.path !== "/api/bigquery/validate" && out.path !== "/api/bigquery/ingest-check" && (
        <Card icon="file" title={out.path}>
          {out.r.estimated_bytes !== undefined && <p>{t("bq.est_bytes")}: <b>{fmtBytes(out.r.estimated_bytes)}</b></p>}
          {out.r.rows ? (
            <div className="scroll">
              <table className="tbl small">
                <thead><tr>{Object.keys(out.r.rows[0] ?? {}).map((k) => <th key={k}>{k}</th>)}</tr></thead>
                <tbody>{out.r.rows.map((row: any, i: number) => <tr key={i}>{Object.values(row).map((x: any, j) => <td key={j}>{String(x ?? "")}</td>)}</tr>)}</tbody>
              </table>
            </div>
          ) : <pre className="pre">{JSON.stringify(out.r, null, 2)}</pre>}
        </Card>
      )}

      <Card icon="prod" title={t("bq.production")}>
        <table className="tbl">
          <thead><tr><th>{t("bq.requirement")}</th><th>{t("common.status")}</th></tr></thead>
          <tbody>
            {Object.entries(reqs).map(([k, ok]) => (
              <tr key={k}><td>{t(`bq.check.${k}`)}</td><td>{ok ? <Pill status="OK" /> : <Pill status="NEEDS_CONFIG" />}</td></tr>
            ))}
          </tbody>
        </table>
        <div className="row wrap mid sep">
          {v.production_enabled ? <Pill status="ACTIVE" /> : <Pill status="NEEDS_CONFIG" />}
          <button className="primary prod" title={t("common.prod_action")} onClick={() => call("/api/bigquery/activate")} disabled={act.busy || !st.data?.activation?.ready || v.production_enabled}><Icon name="prod" />{t("bq.activate")}</button>
          <button className="prod" data-testid="bq-deactivate" title={t("common.prod_action")} onClick={() => { if (window.confirm(t("bq.deactivate_confirm"))) call("/api/bigquery/deactivate"); }}
            disabled={act.busy || !v.production_enabled}><Icon name="power" />{t("bq.deactivate")}</button>
        </div>
      </Card>
    </div>
  );
}
