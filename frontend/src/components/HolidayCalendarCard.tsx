import { useState } from "react";
import { ApiError, get, post, put } from "../api";
import { useI18n } from "../i18n";
import { Card, Confirm, ErrorBox, Field, Loading, OkBox, fmtDate, fmtTime, parseDmy, useAction, useAsync } from "./ui";
import { Icon } from "./icons";
import { HolidayRunsBlock, HolidaySettingsBlock, RUNS_PATH, holidayCfg, useFmtX, type Async, type AdvLite, type RunsResp } from "./HolidayAutoBlocks";

// 1.4.17: card "Lịch ngày lễ" of the page "Cấu hình dự báo" (backend: app/api/holiday_routes.py). The table is grouped by year (newest
// year first); add / edit / delete always open a confirmation box first and only then call the API with confirm=true.
// The change history (who, when, action, old -> new) is read only when it is opened. Nothing here changes a forecast.
// 1.4.18: optional anchor day per row (empty = first day; an untouched box keeps the stored one), warnings (no learned data -> x1.0,
// calendar changed since the learning), the learning settings and the learning runs with undo / approve (HolidayAutoBlocks.tsx).

const TYPE_MAX = 60, NOTE_MAX = 300, YEAR_MIN = 2000, YEAR_MAX = 2100;

interface Item { id: number; year: number; holiday_type: string; date_from: string; date_to: string; note: string; anchor_date?: string | null }
interface ListResponse { items: Item[]; type_suggestions: string[] }
interface HistItem { id: number; calendar_id: number; action: "CREATE" | "UPDATE" | "DELETE"; old?: Partial<Item> | null; new?: Partial<Item> | null;
  old_json?: string | null; new_json?: string | null; actor: string; at: string }
// anchor_date: ISO day, or null = no anchor (first day); undefined = not sent / not shown
interface Body { year: number; holiday_type: string; date_from: string; date_to: string; note: string; anchor_date?: string | null }
// anchor: DD/MM/YYYY text; anchorTouched: the box was edited (an untouched box of an edit keeps the stored anchor day)
interface Draft { year: string; yearTouched: boolean; type: string; from: string; to: string; note: string; anchor?: string; anchorTouched?: boolean }
interface Pending { kind: "add" | "edit" | "delete"; id?: number; body: Body; old?: Item; keepAnchor?: boolean }

const EMPTY: Draft = { year: "", yearTouched: false, type: "", from: "", to: "", note: "", anchor: "", anchorTouched: false };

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
  const anchorText = (d.anchor ?? "").trim();
  const anchor = anchorText ? parseDmy(anchorText) : null;
  if (anchorText && (!anchor || (from && anchor < from) || (to && anchor > to))) errors.anchor = "hc.err_anchor";
  if (Object.keys(errors).length) return { body: null, errors };
  return { body: { year, holiday_type: type, date_from: from!, date_to: to!, note, ...(anchor ? { anchor_date: anchor } : {}) }, errors };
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
// 1.4.18 part "auto" of the status: upcoming periods (learned or x1.0), types to learn again, ceiling in use
interface AutoUpcoming { holiday_type: string; date_from: string; date_to: string; days_to_start?: number; learned?: boolean; no_learned_data?: boolean; due_reasons?: string[] }
// A2 (22/12/2026): the latest learning was applied by the tool itself; ceiling_change = { type: { old, new } }, ceiling_changed_types = the types whose ceiling in use changed with it
interface AutoAppliedRun { run_id: string; at: string | null; ceiling_change?: Record<string, { old?: number | null; new?: number | null }> | null; ceiling_changed_types?: string[] | null }
interface AutoInfo {
  auto_applied_run?: AutoAppliedRun | null;
  enabled?: boolean; days_before?: number; relearn_types?: Record<string, string>; relearn_warning?: boolean; upcoming?: AutoUpcoming[];
  ceiling_mode?: "auto" | "fixed"; ceiling_in_use?: { default?: number; by_type?: Record<string, number> };
}
interface LearnStatus {
  last_run: { run_id: string; status: string; started_at: string | null; finished_at: string | null; summary?: { error?: string; skipped_types?: Record<string, string> } } | null;
  types: LearnType[]; history: { min_date: string | null; max_date: string | null; n_rows: number; n_days: number } | null;
  running: boolean; applied_to_forecast?: boolean; auto?: AutoInfo | null;
}
const nfc = (s: string) => (s ?? "").normalize("NFC").trim();

const fmtK = (k: number) => (k > 0 ? `+${k}` : String(k));

export function HolidayLearnBlock({ st, runs, cfg, onReload }: { st: Async<LearnStatus>; runs: Async<RunsResp>; cfg: Record<string, { value: unknown }>; onReload: () => void }) {
  const { t, pick } = useI18n();
  const act = useAction();
  const [asking, setAsking] = useState(false);
  const run = async () => {
    setAsking(false);
    const r = await act.run(() => post<{ job_id: string; already_active: boolean }>("/api/holiday-effect/learn", { confirm: true }));
    if (!r) return;
    act.setOk(t(r.already_active ? "hl.ok_already" : "hl.ok_started"));
    onReload();
  };
  const last = st.data?.last_run;
  const types = Array.isArray(st.data?.types) ? st.data!.types : [];   // a payload without the list (old / empty answer) shows none
  const auto = st.data?.auto ?? null;
  const fmtX = useFmtX();
  const hard = fmtX(cfg.max_increase_hard?.value);
  const activeRun = (runs.data?.items ?? []).find((r) => r.active);
  const byType = Object.entries(auto?.ceiling_in_use?.by_type ?? {});
  const ceilLine = !auto || !auto.ceiling_mode ? null
    : auto.ceiling_mode === "fixed" ? t("hl.ceil_fixed").replace("{fixed}", fmtX(auto.ceiling_in_use?.default)).replace("{hard}", hard)
    : byType.length === 0 ? t("hl.ceil_auto_none").replace("{fixed}", fmtX(auto.ceiling_in_use?.default)).replace("{hard}", hard)
    : t("hl.ceil_auto").replace("{hard}", hard).replace("{list}", byType.map(([ty, v]) => {
      const why = pick(activeRun?.ceiling?.[ty] ? { vi: activeRun.ceiling[ty].reason_vi, en: activeRun.ceiling[ty].reason_en } : null);
      return `${ty} = ${fmtX(v)}${why ? ` (${why})` : ""}`;
    }).join("; "));
  const applied = auto?.auto_applied_run ?? null;
  const changedCeil = applied ? (applied.ceiling_changed_types ?? []).map((ty) => [ty, applied.ceiling_change?.[ty]] as const)
    .filter(([, c]) => typeof c?.old === "number" && typeof c?.new === "number")
    .map(([ty, c]) => `${ty} ${fmtX(c!.old)} → ${fmtX(c!.new)}`) : [];
  const relearn = Object.keys(auto?.relearn_types ?? {});
  const upcoming = auto?.upcoming ?? [];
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
          {relearn.length > 0 && <div className="alert warn small" role="alert" data-testid="hl-relearn">{t("hl.relearn").replace("{types}", relearn.join(", "))}</div>}
          {auto && auto.ceiling_mode && (
            <div className="stack tight" data-testid="hl-auto">
              <b className="small">{t("hl.auto_title")}</b>
              {ceilLine && <p className="small" data-testid="hl-ceiling">{ceilLine}</p>}
              {applied && (
                <div className="alert info small" data-testid="hl-autoapplied">
                  <p>{t("hl.autoapplied").replace("{time}", fmtTime(applied.at))}</p>
                  {changedCeil.length > 0 && <p data-testid="hl-autoapplied-ceil">{t("hl.autoapplied_ceil").replace("{list}", changedCeil.join("; "))}</p>}
                  <p className="muted">{t("hl.autoapplied_undo")}</p>
                </div>
              )}
              <p className="small" data-testid="hl-up-title">{t(upcoming.length ? "hl.up_title" : "hl.up_none").replace("{d}", String(auto.days_before ?? ""))}</p>
              {upcoming.length > 0 && (
                <ul className="small" data-testid="hl-upcoming">
                  {upcoming.map((u) => (
                    <li key={`${u.holiday_type}|${u.date_from}`} data-testid="hl-up-row" data-nodata={u.no_learned_data ? "1" : "0"}>
                      {u.holiday_type} ({fmtDate(u.date_from)} – {fmtDate(u.date_to)}):{" "}
                      {u.no_learned_data ? <span className="pill warn" data-testid="hl-up-nodata">{t("hc.no_data")}</span> : <span className="pill ok">{t("hl.up_learned")}</span>}
                      {(u.due_reasons ?? []).length > 0 && <span className="small muted"> · {t("hl.up_due")}</span>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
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
        <button data-testid="hl-reload" onClick={onReload} disabled={st.loading}><Icon name="refresh" />{t("hc.retry")}</button>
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
  const st = useAsync(() => get<LearnStatus>("/api/holiday-effect/status"), []);
  const runs = useAsync(() => get<RunsResp>(RUNS_PATH), []);
  const adv = useAsync(() => get<AdvLite>("/api/settings-advanced"), []);
  const cfg = holidayCfg(adv.data);
  const reloadLearn = () => { void st.reload(); void runs.reload(); };
  const act = useAction();
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [editing, setEditing] = useState<Item | null>(null);
  const [tried, setTried] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);

  const items = [...(list.data?.items ?? [])].sort((a, b) => b.year - a.year || a.date_from.localeCompare(b.date_from) || a.id - b.id);
  const years = Array.from(new Set(items.map((i) => i.year)));
  const checked = checkDraft(draft);
  const yearShown = draft.yearTouched ? draft.year : draft.year || (parseDmy(draft.from)?.slice(0, 4) ?? "");
  // learned types (a window was found) and the upcoming periods that have no learned data (they run at x1.0)
  const learnedTypes = new Set((st.data?.types ?? []).filter((x) => x.window).map((x) => nfc(x.holiday_type)));
  const noData = new Set((st.data?.auto?.upcoming ?? []).filter((u) => u.no_learned_data).map((u) => `${nfc(u.holiday_type)}|${u.date_from}`));
  const err = (k: string) => (tried && checked.errors[k] ? <span className="bad-t" data-testid={`hc-err-${k}`}>{t(checked.errors[k])}</span> : undefined);

  const reset = () => { setDraft(EMPTY); setEditing(null); setTried(false); };
  const startEdit = (i: Item) => {
    setEditing(i);
    setTried(false);
    setDraft({ year: String(i.year), yearTouched: true, type: i.holiday_type, from: fmtDate(i.date_from), to: fmtDate(i.date_to), note: i.note ?? "",
      anchor: i.anchor_date ? fmtDate(i.anchor_date) : "", anchorTouched: false });
    act.setError(null);
    act.setOk(null);
  };
  const submit = () => {
    setTried(true);
    if (!checked.body) return;
    act.setError(null);
    act.setOk(null);
    // anchor_date: an add sends null when the box is empty; an edit sends it only when the box was touched (else the stored one is kept)
    const keepAnchor = !!editing && !draft.anchorTouched;
    const anchor_date = keepAnchor ? (editing.anchor_date ?? null) : (checked.body.anchor_date ?? null);
    setPending(editing ? { kind: "edit", id: editing.id, body: { ...checked.body, anchor_date }, old: editing, keepAnchor } : { kind: "add", body: { ...checked.body, anchor_date } });
  };
  const askDelete = (i: Item) => {
    act.setError(null);
    act.setOk(null);
    setPending({ kind: "delete", id: i.id, old: i, body: { year: i.year, holiday_type: i.holiday_type, date_from: i.date_from, date_to: i.date_to, note: i.note ?? "", anchor_date: i.anchor_date ?? null } });
  };
  // the API is called only from here, i.e. only after "Xác nhận" in the box
  const confirm = async () => {
    const p = pending;
    setPending(null);
    if (!p) return;
    const r = await act.run(async () => {
      if (p.kind === "add") return post("/api/holiday-calendar", { ...p.body, confirm: true });
      if (p.kind === "edit") {
        const { anchor_date: _kept, ...rest } = p.body;       // key left out = the backend keeps the stored anchor day
        return put(`/api/holiday-calendar/${p.id}`, { ...(p.keepAnchor ? rest : p.body), confirm: true });
      }
      return del(`/api/holiday-calendar/${p.id}?confirm=true`);
    });
    if (!r) return;
    act.setOk(t(p.kind === "add" ? "hc.ok_add" : p.kind === "delete" ? "hc.ok_delete" : r.changed === false ? "hc.ok_edit_same" : "hc.ok_edit"));
    if (p.kind !== "delete") reset();
    else if (editing?.id === p.id) reset();
    void list.reload();
    void st.reload();                       // the "learn again" warning depends on the calendar
    if (showHist) void hist.reload();
  };

  const fill = (s: string, b: Partial<Body>) => s.replace("{type}", b.holiday_type ?? "").replace("{from}", fmtDate(b.date_from)).replace("{to}", fmtDate(b.date_to));
  const diffs = (o: Partial<Item>, n: Partial<Item>) => ([["hc.col_year", "year"], ["hc.col_type", "holiday_type"], ["hc.col_from", "date_from"], ["hc.col_to", "date_to"], ["hc.col_anchor", "anchor_date"], ["hc.col_note", "note"]] as const)
    .filter(([, k]) => (o[k] ?? "") !== (n[k] ?? ""))
    .map(([lab, k]) => {
      const show = (x: unknown) => (k === "date_from" || k === "date_to" ? fmtDate(String(x ?? "")) : k === "anchor_date" ? (x ? fmtDate(String(x)) : t("hc.anchor_first")) : x === "" || x == null ? "—" : String(x));
      return `${t(lab)}: ${show(o[k])} → ${show(n[k])}`;
    });
  const summary = (h: HistItem) => {
    const o = h.old ?? parse(h.old_json), n = h.new ?? parse(h.new_json);
    if (h.action === "UPDATE" && o && n) return diffs(o, n).join("; ") || "—";
    const x = (n ?? o) as Partial<Item> | null;
    return x ? `${x.holiday_type ?? ""} · ${fmtDate(x.date_from)} – ${fmtDate(x.date_to)}${x.anchor_date ? ` · ${t("hc.col_anchor")} ${fmtDate(x.anchor_date)}` : ""}${x.note ? ` · ${x.note}` : ""}` : "—";
  };
  // notes in the confirmation box (display only): a learned type is renamed / deleted, or an anchor day changes
  const notes = (p: Pending): string[] => {
    const out: string[] = [];
    const learned = !!p.old && learnedTypes.has(nfc(p.old.holiday_type));
    if (p.kind === "delete" && learned) out.push(t("hc.warn_delete").replace("{type}", p.old!.holiday_type));
    if (p.kind === "edit" && p.old) {
      if (learned && nfc(p.old.holiday_type) !== nfc(p.body.holiday_type)) out.push(t("hc.warn_rename").replace("{type}", p.old.holiday_type));
      if ((p.old.anchor_date ?? null) !== (p.body.anchor_date ?? null)) out.push(t("hc.warn_anchor"));
    }
    return out;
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
                    <thead><tr><th>{t("hc.col_year")}</th><th>{t("hc.col_type")}</th><th>{t("hc.col_from")}</th><th>{t("hc.col_to")}</th><th>{t("hc.col_anchor")}</th><th>{t("hc.col_note")}</th><th>{t("hc.col_action")}</th></tr></thead>
                    <tbody>
                      {items.filter((i) => i.year === y).map((i) => (
                        <tr key={i.id} data-testid="hc-row">
                          <td>{i.year}</td>
                          <td>{i.holiday_type}{noData.has(`${nfc(i.holiday_type)}|${i.date_from}`) && <>{" "}<span className="pill warn" data-testid="hc-row-nodata">{t("hc.no_data")}</span></>}</td>
                          <td className="nowrap">{fmtDate(i.date_from)}</td><td className="nowrap">{fmtDate(i.date_to)}</td>
                          <td className="nowrap" data-testid="hc-row-anchor">{i.anchor_date ? fmtDate(i.anchor_date) : <span className="muted">{t("hc.anchor_first")}</span>}</td><td>{i.note}</td>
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
            <Field label={t("hc.f_anchor")} help={err("anchor") ?? (editing ? `${t("hc.f_anchor_help")} ${t("hc.f_anchor_help_edit")}` : t("hc.f_anchor_help"))}>
              <input type="text" inputMode="numeric" placeholder="DD/MM/YYYY" data-testid="hc-f-anchor" value={draft.anchor ?? ""} aria-invalid={tried && !!checked.errors.anchor}
                onChange={(e) => setDraft({ ...draft, anchor: e.target.value, anchorTouched: true })} />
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

        <HolidaySettingsBlock adv={adv} onSaved={reloadLearn} />

        <HolidayLearnBlock st={st} runs={runs} cfg={cfg} onReload={reloadLearn} />

        <HolidayRunsBlock runs={runs} onChanged={() => void st.reload()} />

        <Confirm open={!!pending} danger={pending?.kind === "delete"}
          title={pending ? t(`hc.confirm_${pending.kind}_title`) : ""} confirmLabel={pending ? t(`hc.confirm_btn_${pending.kind}`) : undefined}
          onCancel={() => setPending(null)} onConfirm={() => void confirm()}>
          {pending && (
            <div data-testid="hc-confirm-text">
              <p className="small">{fill(t(`hc.confirm_${pending.kind}`), pending.kind === "edit" ? (pending.old ?? pending.body) : pending.body)}</p>
              {pending.kind === "edit" && pending.old && (
                <ul className="small">{diffs(pending.old, pending.body).map((d) => <li key={d}>{d}</li>)}</ul>
              )}
              {notes(pending).map((n) => <div key={n} className="alert warn small" data-testid="hc-confirm-note">{n}</div>)}
            </div>
          )}
        </Confirm>
      </div>
    </Card>
  );
}
