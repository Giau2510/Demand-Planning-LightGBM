import { useState } from "react";
import { ApiError, get, post, put } from "../api";
import { useI18n } from "../i18n";
import { Card, Confirm, ErrorBox, Field, Loading, OkBox, fmtDate, fmtTime, parseDmy, useAction, useAsync } from "./ui";
import { Icon } from "./icons";

// 1.4.17: card "Lịch ngày lễ" of the page "Cấu hình dự báo" (backend: app/api/holiday_routes.py). The table is grouped by year (newest
// year first); add / edit / delete always open a confirmation box first and only then call the API with confirm=true.
// The change history (who, when, action, old -> new) is read only when it is opened. Nothing here changes a forecast.

const TYPE_MAX = 60, NOTE_MAX = 300, YEAR_MIN = 2000, YEAR_MAX = 2100;

interface Item { id: number; year: number; holiday_type: string; date_from: string; date_to: string; note: string }
interface ListResponse { items: Item[]; type_suggestions: string[] }
interface HistItem { id: number; calendar_id: number; action: "CREATE" | "UPDATE" | "DELETE"; old?: Partial<Item> | null; new?: Partial<Item> | null;
  old_json?: string | null; new_json?: string | null; actor: string; at: string }
interface Body { year: number; holiday_type: string; date_from: string; date_to: string; note: string }
interface Draft { year: string; yearTouched: boolean; type: string; from: string; to: string; note: string }
interface Pending { kind: "add" | "edit" | "delete"; id?: number; body: Body; old?: Item }

const EMPTY: Draft = { year: "", yearTouched: false, type: "", from: "", to: "", note: "" };

/** Validate a draft as the backend does; returns the request body (iso days) or the error text keys per field. */
export function checkDraft(d: Draft): { body: Body | null; errors: Record<string, string> } {
  const errors: Record<string, string> = {};
  const from = parseDmy(d.from), to = parseDmy(d.to);
  if (!from) errors.from = "hc.err_from";
  if (!to) errors.to = "hc.err_to";
  if (from && to && to < from) errors.to = "hc.err_range";
  const type = d.type.trim();
  if (!type) errors.type = "hc.err_type_empty";
  else if (type.length > TYPE_MAX) errors.type = "hc.err_type_long";
  const note = d.note.trim();
  if (note.length > NOTE_MAX) errors.note = "hc.err_note";
  const yearText = d.yearTouched ? d.year : d.year || (from ? from.slice(0, 4) : "");
  const year = /^\d{4}$/.test(yearText.trim()) ? Number(yearText) : NaN;
  const years = [from, to].filter(Boolean).map((x) => Number(x!.slice(0, 4)));
  if (!(year >= YEAR_MIN && year <= YEAR_MAX) || (years.length > 0 && !years.includes(year))) errors.year = "hc.err_year";
  if (Object.keys(errors).length) return { body: null, errors };
  return { body: { year, holiday_type: type, date_from: from!, date_to: to!, note }, errors };
}

/** DELETE is not in the thin API client (src/api.ts): same header and error handling as post / put. */
async function del(path: string): Promise<any> {
  const res = await fetch(path, { method: "DELETE", headers: { "X-DF-Client": "web" } });
  const ct = res.headers.get("content-type") || "";
  if (!res.ok) throw new ApiError(res.status, ct.includes("application/json") ? await res.json() : { code: `HTTP_${res.status}` });
  return ct.includes("application/json") ? await res.json() : undefined;
}

const parse = (s?: string | null) => { try { return s ? JSON.parse(s) : null; } catch { return null; } };

// 1.4.17 block "Học hệ số lễ" (backend: app/api/holiday_effect_routes.py, job HOLIDAY_LEARN). The button opens a confirmation box
// first; the job only learns the factors (holiday_learn_runs / holiday_factors); the factors reach the official forecast only through the export (holiday/adjust.py) when holiday_effect.enabled is ON.
interface LearnType { holiday_type: string; window: [number, number] | null; confidence_levels: Record<string, number>;
  n_sku_own: number | null; n_sku_group: number | null; years: number[]; last_data_day: string | null }
interface LearnStatus {
  last_run: { run_id: string; status: string; started_at: string | null; finished_at: string | null; summary?: { error?: string; skipped_types?: Record<string, string> } } | null;
  types: LearnType[]; history: { min_date: string | null; max_date: string | null; n_rows: number; n_days: number } | null;
  running: boolean; applied_to_forecast?: boolean;
}

const fmtK = (k: number) => (k > 0 ? `+${k}` : String(k));

export function HolidayLearnBlock() {
  const { t } = useI18n();
  const st = useAsync(() => get<LearnStatus>("/api/holiday-effect/status"), []);
  const act = useAction();
  const [asking, setAsking] = useState(false);
  const run = async () => {
    setAsking(false);
    const r = await act.run(() => post<{ job_id: string; already_active: boolean }>("/api/holiday-effect/learn", { confirm: true }));
    if (!r) return;
    act.setOk(t(r.already_active ? "hl.ok_already" : "hl.ok_started"));
    void st.reload();
  };
  const last = st.data?.last_run;
  const types = Array.isArray(st.data?.types) ? st.data!.types : [];   // a payload without the list (old / empty answer) shows none
  const conf = (c: Record<string, number>) => Object.entries(c ?? {}).map(([k, n]) => `${t(`hl.conf.${k}`)} (${n})`).join(", ") || "—";
  return (
    <div className="stack tight" data-testid="hl-block">
      <b>{t("hl.title")}</b>
      <p className="small muted" data-testid="hl-intro">{t("hl.intro")}</p>
      <ErrorBox error={act.error} />
      <OkBox text={act.ok} />
      {st.error ? <div data-testid="hl-load-error"><ErrorBox error={st.error} /></div> : !st.data ? <Loading /> : (
        <div className="stack tight">
          <p className="small" data-testid="hl-last">
            {st.data.running ? t("hl.running") : !last ? t("hl.never") :
              `${t("hl.last")}: ${t(`hl.st.${last.status}`)} · ${t("hl.started")} ${fmtTime(last.started_at)}${last.finished_at ? ` · ${t("hl.finished")} ${fmtTime(last.finished_at)}` : ""}${last.summary?.error ? ` · ${last.summary.error}` : ""}`}
          </p>
          {st.data.history?.min_date && (
            <p className="small muted" data-testid="hl-history">{t("hl.history").replace("{from}", fmtDate(st.data.history.min_date)).replace("{to}", fmtDate(st.data.history.max_date)).replace("{days}", String(st.data.history.n_days))}</p>
          )}
          {types.length > 0 && (
            <div className="scroll">
              <table className="tbl small" data-testid="hl-types">
                <thead><tr><th>{t("hl.col_type")}</th><th>{t("hl.col_window")}</th><th>{t("hl.col_conf")}</th><th>{t("hl.col_own")}</th><th>{t("hl.col_group")}</th><th>{t("hl.col_years")}</th></tr></thead>
                <tbody>
                  {types.map((x) => (
                    <tr key={x.holiday_type} data-testid="hl-type-row">
                      <td>{x.holiday_type}</td>
                      <td className="nowrap">{x.window ? t("hl.window").replace("{lo}", fmtK(x.window[0])).replace("{hi}", fmtK(x.window[1])) : t("hl.no_window")}</td>
                      <td>{conf(x.confidence_levels)}</td><td>{x.n_sku_own ?? "—"}</td><td>{x.n_sku_group ?? "—"}</td><td>{(x.years ?? []).join(", ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
      <div className="row">
        <button data-testid="hl-learn" onClick={() => { act.setError(null); act.setOk(null); setAsking(true); }} disabled={act.busy || !!st.data?.running}><Icon name="running" />{t("hl.btn")}</button>
        <button data-testid="hl-reload" onClick={() => void st.reload()} disabled={st.loading}><Icon name="refresh" />{t("hc.retry")}</button>
      </div>
      <Confirm open={asking} title={t("hl.confirm_title")} confirmLabel={t("hl.confirm_btn")} onCancel={() => setAsking(false)} onConfirm={() => void run()}>
        <ul className="small" data-testid="hl-confirm-text">
          <li>{t("hl.confirm_1")}</li><li>{t("hl.confirm_2")}</li><li><b>{t("hl.confirm_3")}</b></li>
        </ul>
      </Confirm>
    </div>
  );
}

export default function HolidayCalendarCard() {
  const { t } = useI18n();
  const list = useAsync(() => get<ListResponse>("/api/holiday-calendar"), []);
  const [showHist, setShowHist] = useState(false);
  const hist = useAsync(() => (showHist ? get<{ items: HistItem[] } | HistItem[]>("/api/holiday-calendar/history?limit=100") : Promise.resolve(null)), [showHist]);
  const act = useAction();
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<Item | null>(null);
  const [tried, setTried] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);

  const items = [...(list.data?.items ?? [])].sort((a, b) => b.year - a.year || a.date_from.localeCompare(b.date_from) || a.id - b.id);
  const years = Array.from(new Set(items.map((i) => i.year)));
  const checked = checkDraft(draft);
  const yearShown = draft.yearTouched ? draft.year : draft.year || (parseDmy(draft.from)?.slice(0, 4) ?? "");
  const err = (k: string) => (tried && checked.errors[k] ? <span className="bad-t" data-testid={`hc-err-${k}`}>{t(checked.errors[k])}</span> : undefined);

  const reset = () => { setDraft(EMPTY); setEditing(null); setTried(false); };
  const startEdit = (i: Item) => {
    setEditing(i);
    setTried(false);
    setDraft({ year: String(i.year), yearTouched: true, type: i.holiday_type, from: fmtDate(i.date_from), to: fmtDate(i.date_to), note: i.note ?? "" });
    act.setError(null);
    act.setOk(null);
  };
  const submit = () => {
    setTried(true);
    if (!checked.body) return;
    act.setError(null);
    act.setOk(null);
    setPending(editing ? { kind: "edit", id: editing.id, body: checked.body, old: editing } : { kind: "add", body: checked.body });
  };
  const askDelete = (i: Item) => {
    act.setError(null);
    act.setOk(null);
    setPending({ kind: "delete", id: i.id, old: i, body: { year: i.year, holiday_type: i.holiday_type, date_from: i.date_from, date_to: i.date_to, note: i.note ?? "" } });
  };
  // the API is called only from here, i.e. only after "Xác nhận" in the box
  const confirm = async () => {
    const p = pending;
    setPending(null);
    if (!p) return;
    const r = await act.run(async () => {
      if (p.kind === "add") return post("/api/holiday-calendar", { ...p.body, confirm: true });
      if (p.kind === "edit") return put(`/api/holiday-calendar/${p.id}`, { ...p.body, confirm: true });
      return del(`/api/holiday-calendar/${p.id}?confirm=true`);
    });
    if (!r) return;
    act.setOk(t(p.kind === "add" ? "hc.ok_add" : p.kind === "delete" ? "hc.ok_delete" : r.changed === false ? "hc.ok_edit_same" : "hc.ok_edit"));
    if (p.kind !== "delete") reset();
    else if (editing?.id === p.id) reset();
    void list.reload();
    if (showHist) void hist.reload();
  };

  const fill = (s: string, b: Partial<Body>) => s.replace("{type}", b.holiday_type ?? "").replace("{from}", fmtDate(b.date_from)).replace("{to}", fmtDate(b.date_to));
  const diffs = (o: Partial<Item>, n: Partial<Item>) => ([["hc.col_year", "year"], ["hc.col_type", "holiday_type"], ["hc.col_from", "date_from"], ["hc.col_to", "date_to"], ["hc.col_note", "note"]] as const)
    .filter(([, k]) => (o[k] ?? "") !== (n[k] ?? ""))
    .map(([lab, k]) => {
      const show = (x: unknown) => (k === "date_from" || k === "date_to" ? fmtDate(String(x ?? "")) : x === "" || x == null ? "—" : String(x));
      return `${t(lab)}: ${show(o[k])} → ${show(n[k])}`;
    });
  const summary = (h: HistItem) => {
    const o = h.old ?? parse(h.old_json), n = h.new ?? parse(h.new_json);
    if (h.action === "UPDATE" && o && n) return diffs(o, n).join("; ") || "—";
    const x = (n ?? o) as Partial<Item> | null;
    return x ? `${x.holiday_type ?? ""} · ${fmtDate(x.date_from)} – ${fmtDate(x.date_to)}${x.note ? ` · ${x.note}` : ""}` : "—";
  };
  const histItems: HistItem[] = Array.isArray(hist.data) ? hist.data : hist.data?.items ?? [];

  return (
    <Card icon="calendar" title={t("hc.title")} actions={<button onClick={() => void list.reload()} disabled={list.loading} data-testid="hc-reload"><Icon name="refresh" />{t("hc.retry")}</button>}>
      <div className="stack">
        <p className="small muted" data-testid="hc-intro">{t("hc.intro")}</p>
        <ErrorBox error={act.error} />
        <OkBox text={act.ok} />

        {list.error ? (
          <div className="alert bad small" role="alert" data-testid="hc-load-error">{t("hc.loading_error")} <button onClick={() => void list.reload()}>{t("hc.retry")}</button><ErrorBox error={list.error} /></div>
        ) : !list.data ? <Loading /> : items.length === 0 ? (
          <p className="small muted" data-testid="hc-empty">{t("hc.empty")}</p>
        ) : (
          <div className="stack tight" data-testid="hc-groups">
            {years.map((y) => (
              <div key={y} data-testid="hc-year-group" data-year={y}>
                <b data-testid="hc-year-title">{t("hc.year_group").replace("{y}", String(y))}</b>
                <div className="scroll">
                  <table className="tbl small">
                    <thead><tr><th>{t("hc.col_year")}</th><th>{t("hc.col_type")}</th><th>{t("hc.col_from")}</th><th>{t("hc.col_to")}</th><th>{t("hc.col_note")}</th><th>{t("hc.col_action")}</th></tr></thead>
                    <tbody>
                      {items.filter((i) => i.year === y).map((i) => (
                        <tr key={i.id} data-testid="hc-row">
                          <td>{i.year}</td><td>{i.holiday_type}</td><td className="nowrap">{fmtDate(i.date_from)}</td><td className="nowrap">{fmtDate(i.date_to)}</td><td>{i.note}</td>
                          <td className="nowrap">
                            <button data-testid={`hc-edit-${i.id}`} onClick={() => startEdit(i)} disabled={act.busy}>{t("hc.edit")}</button>{" "}
                            <button data-testid={`hc-delete-${i.id}`} onClick={() => askDelete(i)} disabled={act.busy}>{t("hc.delete")}</button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>
        )}

        <div className="stack tight" data-testid="hc-form">
          <b>{editing ? t("hc.form_edit") : t("hc.form_add")}</b>
          <div className="form-grid">
            <Field label={t("hc.f_year")} help={err("year")}>
              <input type="text" inputMode="numeric" data-testid="hc-f-year" value={yearShown} aria-invalid={tried && !!checked.errors.year}
                onChange={(e) => setDraft({ ...draft, year: e.target.value, yearTouched: true })} />
            </Field>
            <Field label={t("hc.f_type")} help={err("type") ?? t("hc.f_type_help")}>
              <input type="text" list="hc-type-list" data-testid="hc-f-type" value={draft.type} aria-invalid={tried && !!checked.errors.type}
                onChange={(e) => setDraft({ ...draft, type: e.target.value })} />
              <datalist id="hc-type-list">{(list.data?.type_suggestions ?? []).map((s) => <option key={s} value={s} />)}</datalist>
            </Field>
            <Field label={t("hc.f_from")} help={err("from")}>
              <input type="text" inputMode="numeric" placeholder="DD/MM/YYYY" data-testid="hc-f-from" value={draft.from} aria-invalid={tried && !!checked.errors.from}
                onChange={(e) => setDraft({ ...draft, from: e.target.value })} />
            </Field>
            <Field label={t("hc.f_to")} help={err("to")}>
              <input type="text" inputMode="numeric" placeholder="DD/MM/YYYY" data-testid="hc-f-to" value={draft.to} aria-invalid={tried && !!checked.errors.to}
                onChange={(e) => setDraft({ ...draft, to: e.target.value })} />
            </Field>
            <Field label={t("hc.f_note")} help={err("note") ?? t("hc.f_note_help")}>
              <input type="text" data-testid="hc-f-note" value={draft.note} aria-invalid={tried && !!checked.errors.note}
                onChange={(e) => setDraft({ ...draft, note: e.target.value })} />
            </Field>
          </div>
          <div className="row">
            <button className="primary" data-testid="hc-submit" onClick={submit} disabled={act.busy}><Icon name="save" />{editing ? t("hc.btn_save") : t("hc.btn_add")}</button>
            {editing && <button data-testid="hc-cancel-edit" onClick={reset}>{t("hc.btn_cancel_edit")}</button>}
          </div>
        </div>

        <div className="stack tight">
          <div>
            <button data-testid="hc-hist-toggle" onClick={() => setShowHist(!showHist)} aria-expanded={showHist}><Icon name="settingsHistory" />{t("hc.history")}</button>
          </div>
          {showHist && (hist.error ? <ErrorBox error={hist.error} /> : !hist.data ? <Loading /> : histItems.length === 0 ? (
            <p className="small muted" data-testid="hc-hist-empty">{t("hc.hist_empty")}</p>
          ) : (
            <div className="scroll">
              <table className="tbl small" data-testid="hc-hist">
                <thead><tr><th>{t("hc.hist_col_time")}</th><th>{t("hc.hist_col_who")}</th><th>{t("hc.hist_col_action")}</th><th>{t("hc.hist_col_change")}</th></tr></thead>
                <tbody>
                  {histItems.map((h) => (
                    <tr key={h.id} data-testid="hc-hist-row">
                      <td className="nowrap">{fmtTime(h.at)}</td><td>{h.actor}</td><td>{t(`hc.act.${h.action}`)}</td><td>{summary(h)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>

        <HolidayLearnBlock />

        <Confirm open={!!pending} danger={pending?.kind === "delete"}
          title={pending ? t(`hc.confirm_${pending.kind}_title`) : ""} confirmLabel={pending ? t(`hc.confirm_btn_${pending.kind}`) : undefined}
          onCancel={() => setPending(null)} onConfirm={() => void confirm()}>
          {pending && (
            <div data-testid="hc-confirm-text">
              <p className="small">{fill(t(`hc.confirm_${pending.kind}`), pending.kind === "edit" ? (pending.old ?? pending.body) : pending.body)}</p>
              {pending.kind === "edit" && pending.old && (
                <ul className="small">{diffs(pending.old, pending.body).map((d) => <li key={d}>{d}</li>)}</ul>
              )}
            </div>
          )}
        </Confirm>
      </div>
    </Card>
  );
}
