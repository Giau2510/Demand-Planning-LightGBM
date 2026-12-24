import { useState, type ReactNode } from "react";
import { post } from "../api";
import { DICT, numberLocale, useI18n } from "../i18n";
import { Confirm, ErrorBox, Field, Loading, OkBox, fmtDate, fmtTime, useAction } from "./ui";
import { Icon } from "./icons";
import { BusyNotice, normReason, reasonLen, stable, type BusyInfo } from "./guardedShared";

// 1.4.18: two blocks of the card "Lịch ngày lễ" (HolidayCalendarCard.tsx).
// HolidaySettingsBlock: the holiday-learning settings (automatic learning, days before, increase ceiling mode / fixed value, the two
//   change thresholds of the safety check) with a plain description each. They are registry fields (settings_registry.py): saved through the SAME guarded preview -> typed confirmation ->
//   apply of "Cài đặt nâng cao" (POST /api/settings-advanced/preview + apply); the hard ceiling is edited there only.
// HolidayRunsBlock: GET /api/holiday-effect/runs (learning runs), POST /undo and POST /approve (a HELD run), each behind a confirmation box.
// Nothing here changes a forecast by itself.

export interface Async<T> { data: T | null; error: unknown; loading: boolean; reload: () => Promise<void> }
interface AdvEntryLite { section: string; key: string; value: unknown; default: unknown }
export interface AdvLite { entries: AdvEntryLite[]; reason_min_length?: number }

const SECTION = "holiday_effect";
const FIELDS = ["enabled", "auto_learn_enabled", "auto_learn_days_before", "max_increase_mode", "max_increase",
  "auto_learn_max_total_change_pct", "auto_learn_max_day_change_pct"] as const;
type FieldKey = (typeof FIELDS)[number];

/** the holiday_effect values of GET /api/settings-advanced: { key: { value, default } } */
export function holidayCfg(adv: AdvLite | null): Record<string, { value: unknown; default: unknown }> {
  const out: Record<string, { value: unknown; default: unknown }> = {};
  for (const e of adv?.entries ?? []) if (e.section === SECTION) out[e.key] = { value: e.value, default: e.default };
  return out;
}

/** number as shown to the user (vi: 1,5 - en: 1.5) */
export const fmtN = (n: unknown, digits = 2) => (typeof n === "number" && Number.isFinite(n) ? n.toLocaleString(numberLocale(), { maximumFractionDigits: digits }) : "—");

/** a field row that is not a <label> (it holds its own labels: a nested label would toggle a switch twice) */
function Box({ label, help, children }: { label: string; help?: ReactNode; children: ReactNode }) {
  return <div className="field"><span className="field-l">{label}</span>{children}{help && <span className="field-h">{help}</span>}</div>;
}

/** "x1,5", or "chưa có" when there is no number (never "x—") */
export function useFmtX() {
  const { t } = useI18n();
  return (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? `x${fmtN(v)}` : t("hr.none"));
}

/** a safety-check code of the gate (failed[]) as a plain sentence: known codes, `kiem_chung:<x>` (the check of the parallel Excel), unknown codes in a readable form */
function useGateText() {
  const { t } = useI18n();
  return (name: string): string => {
    if (`hr.gate.${name}` in DICT) return t(`hr.gate.${name}`);
    const readable = name.replace(/[:_]+/g, " ").trim();
    if (name.startsWith("kiem_chung:")) {
      const x = name.slice("kiem_chung:".length);
      return `hr.gate.kc.${x}` in DICT ? t(`hr.gate.kc.${x}`) : t("hr.gate.kc_generic").replace("{x}", x.replace(/[:_]+/g, " ").trim());
    }
    return t("hr.gate_unknown").replace("{x}", readable);
  };
}

interface Change { section: string; key: string; value: unknown }
interface PlanRow { section: string; key: string; from: unknown; to: unknown; changed?: boolean }
interface Preview { changes: PlanRow[]; changed: string[]; needs_confirm_text: boolean; needs_reason: boolean; needs_acknowledged: boolean;
  confirm_text: string | null; warnings: string[]; busy: BusyInfo | null }
interface PendingSave { preview: Preview; changes: Change[]; expected: Record<string, Record<string, unknown>> }

export function HolidaySettingsBlock({ adv, onSaved }: { adv: Async<AdvLite>; onSaved: () => void }) {
  const { t } = useI18n();
  const act = useAction();
  const cfg = holidayCfg(adv.data);
  const [draft, setDraft] = useState<Partial<Record<FieldKey, unknown>>>({});
  const [raw, setRaw] = useState<{ days?: string; fixed?: string; total?: string; dayc?: string }>({});
  const [pending, setPending] = useState<PendingSave | null>(null);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");

  const cur = (k: FieldKey) => cfg[k]?.value;
  const eff = (k: FieldKey) => (k in draft ? draft[k] : cur(k));
  const dflt = (k: FieldKey) => cfg[k]?.default;
  const daysText = raw.days ?? String(cur("auto_learn_days_before") ?? "");
  const fixedText = raw.fixed ?? String(cur("max_increase") ?? "");
  const totalText = raw.total ?? String(cur("auto_learn_max_total_change_pct") ?? "");
  const daycText = raw.dayc ?? String(cur("auto_learn_max_day_change_pct") ?? "");
  const daysNum = Number(daysText), fixedNum = Number(fixedText), totalNum = Number(totalText), daycNum = Number(daycText);
  const daysOk = daysText.trim() !== "" && Number.isInteger(daysNum) && daysNum >= 1 && daysNum <= 120;
  const fixedOk = fixedText.trim() !== "" && Number.isFinite(fixedNum) && fixedNum >= 1 && fixedNum <= 5;
  const pctOk = (s: string, n: number) => s.trim() !== "" && Number.isFinite(n) && n > 0 && n <= 100;
  const totalOk = pctOk(totalText, totalNum), daycOk = pctOk(daycText, daycNum);
  const mode = eff("max_increase_mode");

  const changes: Change[] = [];
  for (const k of FIELDS) {
    const rawOf = k === "auto_learn_days_before" ? raw.days : k === "max_increase" ? raw.fixed : k === "auto_learn_max_total_change_pct" ? raw.total
      : k === "auto_learn_max_day_change_pct" ? raw.dayc : undefined;
    const isNum = k === "auto_learn_days_before" || k === "max_increase" || k === "auto_learn_max_total_change_pct" || k === "auto_learn_max_day_change_pct";
    if (isNum ? rawOf === undefined || (k === "max_increase" && mode !== "fixed") : !(k in draft)) continue;
    const v = k === "auto_learn_days_before" ? daysNum : k === "max_increase" ? fixedNum : k === "auto_learn_max_total_change_pct" ? totalNum
      : k === "auto_learn_max_day_change_pct" ? daycNum : draft[k];
    if (stable(v) !== stable(cur(k))) changes.push({ section: SECTION, key: k, value: v });
  }
  const invalid = (raw.days !== undefined && !daysOk) || (raw.fixed !== undefined && mode === "fixed" && !fixedOk)
    || (raw.total !== undefined && !totalOk) || (raw.dayc !== undefined && !daycOk);
  const dirty = changes.length > 0 || invalid;

  const discard = () => { setDraft({}); setRaw({}); act.setError(null); act.setOk(null); };
  const setBool = (k: FieldKey, v: unknown) => setDraft((d) => ({ ...d, [k]: v }));

  const save = async () => {
    act.setOk(null);
    const expected: Record<string, Record<string, unknown>> = { [SECTION]: Object.fromEntries(changes.map((c) => [c.key, cur(c.key as FieldKey)])) };
    const p = await act.run(() => post<Preview>("/api/settings-advanced/preview", { changes }));
    if (!p) return;
    if (!p.changed?.length) { act.setOk(t("hs.no_change")); return; }
    setTyped("");
    setReason("");
    setPending({ preview: p, changes, expected });
  };
  const minReason = adv.data?.reason_min_length ?? 10;
  const pv = pending?.preview;
  const ready = !!pv && !pv.busy?.busy && (!pv.needs_confirm_text || typed.trim() === (pv.confirm_text ?? "")) && (!pv.needs_reason || reasonLen(reason) >= minReason);
  const apply = async () => {
    const p = pending;
    if (!p || !ready) return;
    const r = await act.run(() => post("/api/settings-advanced/apply", {
      changes: p.changes, expected: p.expected, confirm_text: p.preview.needs_confirm_text ? typed.trim() : null,
      reason: normReason(reason), acknowledged: p.preview.needs_acknowledged }));
    setPending(null);
    if (!r) { void adv.reload(); return; }       // an error stays visible; the values are read again (SETTINGS_CHANGED_ELSEWHERE)
    act.setOk(t("hs.ok_saved"));
    setDraft({});
    setRaw({});
    await adv.reload();
    onSaved();
  };

  const show = (k: string, v: unknown) => (typeof v === "boolean" ? t(v ? "gp.on" : "gp.off") : k === "max_increase_mode" ? t(v === "fixed" ? "hs.mode_fixed" : "hs.mode_auto") : typeof v === "number" ? fmtN(v) : String(v ?? "—"));
  const defHint = (k: FieldKey) => (dflt(k) === undefined ? "" : ` (${t("hs.default")}: ${show(k, dflt(k))})`);

  return (
    <div className="stack tight" data-testid="hs-block">
      <b>{t("hs.title")}</b>
      <p className="small muted" data-testid="hs-intro">{t("hs.intro")}</p>
      <ErrorBox error={act.error} />
      <OkBox text={act.ok} />
      {adv.error ? <div data-testid="hs-load-error" className="alert bad small" role="alert">{t("hs.load_error")} <button onClick={() => void adv.reload()}>{t("hc.retry")}</button></div>
        : !adv.data ? <Loading /> : (
        <div className="stack tight">
          <div className="form-grid">
            <Box label={t("hs.enabled")} help={t("hs.enabled_help")}>
              <label className="row small">
                <input type="checkbox" role="switch" data-testid="hs-enabled" checked={!!eff("enabled")} onChange={(e) => setBool("enabled", e.target.checked)} />{eff("enabled") ? t("gp.on") : t("gp.off")}{defHint("enabled")}
              </label>
            </Box>
            <Box label={t("hs.auto")} help={t("hs.auto_help")}>
              <label className="row small">
                <input type="checkbox" role="switch" data-testid="hs-auto" checked={!!eff("auto_learn_enabled")} onChange={(e) => setBool("auto_learn_enabled", e.target.checked)} />{eff("auto_learn_enabled") ? t("gp.on") : t("gp.off")}{defHint("auto_learn_enabled")}
              </label>
            </Box>
            <Field label={t("hs.days")} help={raw.days !== undefined && !daysOk ? <span className="bad-t" data-testid="hs-err-days">{t("hs.err_days")}</span> : t("hs.days_help")}>
              <input type="number" min={1} max={120} step={1} data-testid="hs-days" value={daysText} aria-invalid={raw.days !== undefined && !daysOk}
                onChange={(e) => setRaw((r) => ({ ...r, days: e.target.value }))} />
            </Field>
            <Box label={t("hs.mode")} help={t("hs.mode_help")}>
              <div className="row" role="radiogroup" aria-label={t("hs.mode")} data-testid="hs-mode">
                {(["auto", "fixed"] as const).map((m) => (
                  <label key={m} className="row small">
                    <input type="radio" name="hs-mode" data-testid={`hs-mode-${m}`} checked={mode === m} onChange={() => setBool("max_increase_mode", m)} />{t(m === "auto" ? "hs.mode_auto" : "hs.mode_fixed")}
                  </label>
                ))}
              </div>
            </Box>
            {mode === "fixed" && (
              <Field label={t("hs.fixed")} help={raw.fixed !== undefined && !fixedOk ? <span className="bad-t" data-testid="hs-err-fixed">{t("hs.err_fixed")}</span> : t("hs.fixed_help")}>
                <input type="number" min={1} max={5} step="any" data-testid="hs-fixed" value={fixedText} aria-invalid={raw.fixed !== undefined && !fixedOk}
                  onChange={(e) => setRaw((r) => ({ ...r, fixed: e.target.value }))} />
              </Field>
            )}
            <Box label={t("hs.hard")} help={t("hs.hard_help")}>
              <span data-testid="hs-hard">{fmtN(cfg.max_increase_hard?.value)}</span>
            </Box>
            {cfg.auto_learn_max_total_change_pct && (
              <Field label={t("hs.total")} help={raw.total !== undefined && !totalOk ? <span className="bad-t" data-testid="hs-err-total">{t("hs.err_pct")}</span> : t("hs.total_help")}>
                <input type="number" min={0} max={100} step="any" data-testid="hs-total" value={totalText} aria-invalid={raw.total !== undefined && !totalOk}
                  onChange={(e) => setRaw((r) => ({ ...r, total: e.target.value }))} />
                <span className="small muted" data-testid="hs-total-default"> %{defHint("auto_learn_max_total_change_pct")}</span>
              </Field>
            )}
            {cfg.auto_learn_max_day_change_pct && (
              <Field label={t("hs.dayc")} help={raw.dayc !== undefined && !daycOk ? <span className="bad-t" data-testid="hs-err-dayc">{t("hs.err_pct")}</span> : t("hs.dayc_help")}>
                <input type="number" min={0} max={100} step="any" data-testid="hs-dayc" value={daycText} aria-invalid={raw.dayc !== undefined && !daycOk}
                  onChange={(e) => setRaw((r) => ({ ...r, dayc: e.target.value }))} />
                <span className="small muted" data-testid="hs-dayc-default"> %{defHint("auto_learn_max_day_change_pct")}</span>
              </Field>
            )}
          </div>
          <div className="row">
            <button className="primary" data-testid="hs-save" onClick={() => void save()} disabled={act.busy || !dirty || invalid}><Icon name="save" />{t("hs.btn_save")}</button>
            {dirty && <button data-testid="hs-discard" onClick={discard} disabled={act.busy}>{t("hs.btn_reset")}</button>}
          </div>
        </div>
      )}
      <Confirm open={!!pending} title={t("hs.confirm_title")} confirmLabel={t("hs.confirm_btn")} disabled={!ready}
        onCancel={() => setPending(null)} onConfirm={() => void apply()}>
        {pv && (
          <div className="stack tight" data-testid="hs-confirm-text">
            <ul className="small">
              {pv.changes.filter((c) => c.changed !== false).map((c) => (
                <li key={c.key}>{t(`hs.f.${c.key}`)}: {show(c.key, c.from)} → <b>{show(c.key, c.to)}</b></li>
              ))}
            </ul>
            {pv.warnings.includes("PURCHASE_NUMBERS_CHANGE") && <div className="alert warn small">{t("hs.confirm_warn")}</div>}
            <BusyNotice busy={pv.busy} />
            {pv.needs_confirm_text && (
              <Field label={t("hs.confirm_type")} help={<code data-testid="hs-confirm-line">{pv.confirm_text}</code>}>
                <input type="text" data-testid="hs-typed" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
              </Field>
            )}
            {pv.needs_reason && (
              <Field label={t("hs.confirm_reason").replace("{n}", String(minReason))}>
                <textarea rows={2} data-testid="hs-reason" value={reason} onChange={(e) => setReason(e.target.value)} />
              </Field>
            )}
          </div>
        )}
      </Confirm>
    </div>
  );
}

// ---------------------------------------------------------------- learning runs: history, undo, approve
interface RunType { holiday_type: string; window: [number, number] | null; years?: number[] | null; ceiling?: number | null }
interface RunCeil { value?: number | null; reason_vi?: string; reason_en?: string }
interface GateItem { name: string; ok: boolean; detail?: string; kind?: string; nen?: BaseYear[] | null }
interface DayChange { holiday_type: string; day: string; pct: number | null; method?: string }
interface UncheckedDay { holiday_type?: string; day?: string; reason_vi?: string; reason_en?: string }
interface CeilChange { old?: number | null; new?: number | null; applied?: boolean }
// what the gate measured (backend holiday/auto.py _gate_view): total change, largest (type, day) change, top days, ceiling in use -> new
interface Gate {
  ok?: boolean | null; failed?: string[] | null; change_pct?: number | null; threshold_pct?: number | null; day_threshold_pct?: number | null;
  max_day_change?: DayChange | null; day_changes_top?: DayChange[] | null; ceiling_change?: Record<string, CeilChange> | null;
  forecast_date?: string | null; items?: GateItem[] | null;
  unchecked_days?: (UncheckedDay | string)[] | null;
  // 1.4.19 he_so_ve_0: the first entries that dropped to 0 (factor / day total > 0 -> 0, group factor <= 0.01, forecast row >= 2 -> 0; at most 50) and their number; absent / null in a record stored before 1.4.19
  zero_items?: ZeroItem[] | null; zero_items_total?: number | null;
  // 1.4.19 (1419-4b): row counters of the official Excel (rows 1 -> 0 and 0 -> up are information only); absent / null = not checked or an older record
  zero_rows?: ZeroRows | null;
  // 1420-1: null = no run in use when the gate ran (the first learning: the day changes are against x1.0, for reference only)
  prev_run_id?: string | null;
  // 1420-1: the tool learns this run again on a later day (the backend refuses to approve it); gate_version = version of the gate that judged it (absent = stored before 1.4.20)
  recheck?: boolean | null; gate_version?: string | null;
  // 1420-1 (data review DR2): the failed items time fixes (e.g. the total not compared yet), also beside another approvable failure (recheck false then): the backend refuses to approve; absent in a record stored before
  recheck_items?: string[] | null;
}
/** one (holiday type, learned year) entry of the gate item nen_on_dinh (backend holiday/auto.py _base_entries); every number can be null */
interface BaseYear {
  holiday_type?: string; year?: string | number; warned?: boolean; base_check?: number | null; max_abs_ln?: number | null; max_day?: string | null;
  max_k?: number | null; level_f?: number | null; drift_pct?: number | null; detrended_max?: number | null; n_days?: number | null; thr?: number | null;
}
interface ZeroRows { rows_hold?: number | null; rows_1_to_0?: number | null; rows_0_to_up?: number | null; rows_total_model?: number | null; rows_exempt?: number | null }
/** one entry of he_so_ve_0 (backend holiday/auto.py _zero_factors / _zero_days / _tally_rows): cap = he_so_nhom | he_so_sku | tong_ngay | dong; truoc null = no run in use (x1.0) */
interface ZeroItem {
  cap?: string; holiday_type?: string; k?: number | null; level?: string | null; fc_id?: string | null; abc?: string | null; sku_id?: string | null;
  phase?: string | null; day?: string | null; truoc?: number | null; moi?: number | null; truoc_vang?: boolean;
}
export interface RunItem {
  run_id: string; started_at: string | null; finished_at: string | null; status: string; active: boolean; trigger: string;
  types: RunType[]; ceiling: Record<string, RunCeil> | null;
  gate: Gate | null; error?: string | null;
  // 1.4.19: a MANUAL run applied at once (no gate) that has factors fallen to 0 against the previous run: { n, items, text }
  zero_warning?: { n?: number | null; items?: ZeroItem[] | null } | null;
}
// checks a held run may wait on without being a real failure: the owner can approve them (the backend refuses any other).
// A2 (owner 22/12/2026): no approval gate for the first learning or a ceiling change any more ("cho_duyet_tran" is gone); "cho_duyet" is only the first learning after an undo
// 1.4.19: "he_so_ve_0" (a factor / day total / forecast row dropped to 0) is soft too: the owner reads the list and may approve it
// 1.4.20: "nen_on_dinh" (the base check of a learned year warned) is soft: the owner reads the numbers of each year; "du_lieu_day_du" (days / rows missing) stays hard
// (this set must equal APPROVABLE of backend holiday/auto.py: v1420-holiday-base.test.tsx compares them)
export const SOFT_GATE = new Set(["cho_duyet", "tong_ngay_le", "doi_lon_nhat_ngay", "he_so_file_bang_lan_dang_dung", "he_so_ve_0", "nen_on_dinh"]);
/** entries of he_so_ve_0 shown before "and N more" */
const ZERO_SHOW = 5;
/** kind of the failed day check (backend holiday/auto.py DAY_THRESHOLD / DAY_NOT_CHECKED / DAY_ERROR): only "nguong" (over the threshold) can be approved */
const dayKind = (r: RunItem) => (r.gate?.items ?? []).find((i) => i.name === "doi_lon_nhat_ngay" && !i.ok)?.kind;
/** the day check failed on something other than its threshold (not checkable / not computable / unknown): the backend refuses to approve the run */
const dayRefused = (r: RunItem) => (r.gate?.failed ?? []).includes("doi_lon_nhat_ngay") && dayKind(r) !== "nguong";
/** the history misses days or rows (hard, never approvable; the backend refuses): the approve button stays disabled */
const dataRefused = (r: RunItem) => (r.gate?.failed ?? []).includes("du_lieu_day_du");
/** the tool learns this run again by itself on a later day (gate.recheck), or a failed item is one time fixes (gate.recheck_items, e.g. the total not compared yet): the backend refuses to approve it, the approve button stays disabled */
const recheckRefused = (r: RunItem) => r.gate?.recheck === true || (Array.isArray(r.gate?.recheck_items) && r.gate!.recheck_items!.length > 0);
/** any reason the backend refuses an approval of this run */
const approveRefused = (r: RunItem) => dayRefused(r) || dataRefused(r) || recheckRefused(r);
/** a record stored before 1.4.20 (no gate_version) that failed du_lieu_day_du: then the item still held "days not loaded" and the base check together, so its text says that */
const legacyData = (r: RunItem) => !r.gate?.gate_version && dataRefused(r)
  && !(r.gate?.items ?? []).some((i) => i && i.name === "nen_on_dinh" && !i.ok && Array.isArray(i.nen) && i.nen.length > 0);
const finite = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
/** a gap |ln f| = v on the log scale as an approximate % range: e^v - 1 above the base or 1 - e^-v below it (the stored gap has no sign, so both ends are shown); no number = a dash */
const lnRange = (v: unknown): string => {
  if (!finite(v) || v < 0) return "—";
  const lo = fmtN((1 - Math.exp(-v)) * 100, 0), hi = fmtN((Math.exp(v) - 1) * 100, 0);
  return lo === hi ? hi : `${lo}–${hi}`;
};
/** a failed check that makes approving a risk: any outside SOFT_GATE, and a day check that did not fail on its threshold */
const hardGate = (r: RunItem, n: string) => !SOFT_GATE.has(n) || (n === "doi_lon_nhat_ngay" && dayRefused(r));
/** types whose ceiling in use changes when the run is applied: [type, old, new] */
const ceilChanges = (g: Gate | null | undefined): [string, number, number][] => Object.entries(g?.ceiling_change ?? {})
  .filter(([, c]) => c.applied !== false && typeof c.old === "number" && typeof c.new === "number" && Math.abs(c.new - c.old) > 1e-4)
  .map(([ty, c]) => [ty, c.old as number, c.new as number]);
/** a percentage with its sign (+12,3 %) */
const fmtPct = (v: number) => `${v > 0 ? "+" : ""}${fmtN(v)} %`;

/** one entry of he_so_ve_0 as a plain sentence: type, kind (group factor / SKU factor / day total), where, before -> after */
function useZeroText() {
  const { t } = useI18n();
  const dash = (v: unknown) => (v == null || v === "" ? "—" : String(v));
  return (z: ZeroItem): string => {
    // a day total and a forecast row ("dong", 1419-4b) are quantities; the others are factors (x...)
    const factor = z.cap !== "tong_ngay" && z.cap !== "dong";
    const before = z.truoc_vang ? t("hr.z_absent") : z.truoc == null ? t("hr.z_none") : factor ? `x${fmtN(z.truoc)}` : fmtN(z.truoc);
    const after = factor ? `x${fmtN(z.moi ?? 0)}` : fmtN(z.moi ?? 0);
    const key = z.cap === "tong_ngay" ? "hr.z_day" : z.cap === "dong" ? "hr.z_row" : z.cap === "he_so_sku" ? "hr.z_sku" : "hr.z_group";
    return t(key).replace("{type}", dash(z.holiday_type)).replace("{k}", dash(z.k)).replace("{level}", dash(z.level)).replace("{fc}", dash(z.fc_id))
      .replace("{abc}", dash(z.abc)).replace("{sku}", dash(z.sku_id)).replace("{phase}", dash(z.phase)).replace("{day}", z.day ? fmtDate(z.day) : "—")
      .replace("{from}", before).replace("{to}", after);
  };
}

/** what a run changes, in plain words: total change, largest single-day change, ceiling old -> new per type, the Excel compared, top days */
function GateDetail({ gate, testid }: { gate: Gate | null | undefined; testid: string }) {
  const { t, pick } = useI18n();
  const zeroText = useZeroText();
  if (!gate) return null;
  // he_so_ve_0 entries: only when the backend recorded the total (a record stored before 1.4.19 has none: nothing is shown)
  const zeroTotal = typeof gate.zero_items_total === "number" && gate.zero_items_total > 0 ? gate.zero_items_total : 0;
  const zero = zeroTotal > 0 && Array.isArray(gate.zero_items) ? gate.zero_items.filter((z) => z && typeof z === "object") : [];
  // 1419-4b: rows 1 -> 0 and 0 -> up of the Excel, information only (never a hold reason); shown when the backend counted at least one
  const zr = gate.zero_rows && typeof gate.zero_rows === "object" ? gate.zero_rows : null;
  const cnt = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);
  const rows10 = cnt(zr?.rows_1_to_0), rows0up = cnt(zr?.rows_0_to_up);
  // rows >= 2 -> 0 waved through at a first learning because the actual of the past years was ~ 0 (rows_exempt)
  const rowsExempt = cnt(zr?.rows_exempt);
  const rowsInfo = rows10 > 0 || rows0up > 0 || rowsExempt > 0;
  const rowsInfoText = [rows10 > 0 || rows0up > 0 ? t("hr.z_rows_info").replace("{a}", fmtN(rows10)).replace("{b}", fmtN(rows0up)) : "",
    rowsExempt > 0 ? t("hr.z_rows_exempt").replace("{n}", fmtN(rowsExempt)) : ""].filter(Boolean).join("; ");
  const dayText = (x: DayChange) => `${x.holiday_type}, ${t("hr.d_day")} ${fmtDate(x.day)}: ${x.pct == null ? t("hr.d_nocalc") : fmtPct(x.pct)}${x.method === "thay_the" ? ` (${t("hr.d_est")})` : x.method === "khong_kiem_duoc" ? ` (${t("hr.d_unchecked")})` : ""}`;
  const top = (gate.day_changes_top ?? []).slice(0, 5);
  const cc = ceilChanges(gate);
  const mx = gate.max_day_change;
  // days that could not be checked (only when the backend sends them): at most 5, in plain words (never a raw reason code)
  const unchecked = (Array.isArray(gate.unchecked_days) ? gate.unchecked_days : []).map((u) => (typeof u === "string" ? { day: u } : u ?? {}) as UncheckedDay);
  const uncheckedText = (u: UncheckedDay) => {
    const why = pick(u.reason_vi || u.reason_en ? { vi: u.reason_vi ?? u.reason_en ?? "", en: u.reason_en ?? u.reason_vi ?? "" } : null) || t("hr.d_u_why");
    return `${u.holiday_type ? `${u.holiday_type}, ` : ""}${t("hr.d_day")} ${fmtDate(u.day)}: ${why}`;
  };
  // 1420-1 base check: one line per holiday type and year; a record without "nen" (stored before 1.4.20 / a manual run) shows one sentence
  const baseItem = (gate.items ?? []).find((i) => i && i.name === "nen_on_dinh" && !i.ok);
  const baseYears = baseItem && Array.isArray(baseItem.nen) ? baseItem.nen.filter((b) => b && typeof b === "object") : [];
  // the gaps (max_abs_ln, detrended_max) are |ln f| (f = actual / base), shown as an approximate % range; level_f = exp(median ln f) = actual / base,
  // so the actual is (level_f - 1) above the base; drift_pct is already a % over the 27 days; a number that is missing or not finite never becomes a "- %"
  const baseText = (b: BaseYear): string => {
    const type = b.holiday_type ?? "—", year = String(b.year ?? "—");
    const ln = b.max_abs_ln ?? b.base_check;
    if (!finite(ln)) return t("hr.n_short").replace("{type}", type).replace("{year}", year);
    const lf = finite(b.level_f) && b.level_f > 0 ? b.level_f : null;
    const lvl = lf == null ? t("hr.n_lvl_na") : t(lf >= 1 ? "hr.n_lvl_up" : "hr.n_lvl_down").replace("{y}", fmtN(Math.abs(lf - 1) * 100, 1));
    const drift = finite(b.drift_pct) ? b.drift_pct : null;
    const trend = drift == null ? t("hr.n_trend_na") : t("hr.n_trend").replace("{dir}", t(drift < 0 ? "hr.n_down" : "hr.n_up")).replace("{z}", fmtN(Math.abs(drift), 1));
    const resid = finite(b.detrended_max) ? t("hr.n_resid").replace("{w}", lnRange(b.detrended_max)) : t("hr.n_resid_na");
    return t("hr.n_year").replace("{type}", type).replace("{year}", year).replace("{day}", b.max_day ? fmtDate(b.max_day) : "—")
      .replace("{x}", lnRange(ln)).replace("{lvl}", lvl).replace("{trend}", trend).replace("{resid}", resid)
      .replace("{t}", finite(b.thr) ? fmtN(b.thr * 100, 0) : "10") + " " + t(b.warned ? "hr.n_warned" : "hr.n_not_warned");
  };
  // the first learning (no run in use): the day changes against x1.0 sit next to the base check, for reference only
  const firstDays = !!baseItem && gate.prev_run_id === null;
  const firstList = top.length ? top : mx ? [mx] : [];
  if (gate.change_pct == null && !mx && !top.length && !cc.length && !gate.forecast_date && !unchecked.length && !zero.length && !rowsInfo && !baseItem) return null;
  return (
    <ul className="small" data-testid={testid}>
      {baseItem && (
        <li data-testid={`${testid}-nen`}><b>{t("hr.n_title")}</b>
          {baseYears.length > 0
            ? <ol data-testid={`${testid}-nen-years`}>{baseYears.map((b, i) => <li key={`${b.holiday_type}|${b.year}|${i}`}>{baseText(b)}</li>)}</ol>
            : <p data-testid={`${testid}-nen-none`}>{t("hr.n_none")}</p>}
          <p className="muted" data-testid={`${testid}-nen-why`}>{t("hr.n_why")}</p>
          {baseYears.length > 0 && <p className="muted" data-testid={`${testid}-nen-approx`}>{t("hr.n_approx")}</p>}
          {firstDays && firstList.length > 0 && (
            <div data-testid={`${testid}-nen-first`}>{t("hr.n_first")}
              <ol>{firstList.map((x) => <li key={`${x.holiday_type}|${x.day}`}>{dayText(x)}</li>)}</ol>
            </div>
          )}
        </li>
      )}
      {zero.length > 0 && (
        <li data-testid={`${testid}-zero`}>{t("hr.z_title").replace("{n}", String(zeroTotal))}
          <ol>{zero.slice(0, ZERO_SHOW).map((z, i) => <li key={`${z.cap}|${z.holiday_type}|${z.k ?? z.day}|${z.sku_id ?? ""}|${i}`}>{zeroText(z)}</li>)}</ol>
          {zeroTotal > Math.min(ZERO_SHOW, zero.length) && <span data-testid={`${testid}-zero-more`}>{t("hr.z_more").replace("{n}", String(zeroTotal - Math.min(ZERO_SHOW, zero.length)))}</span>}
        </li>
      )}
      {rowsInfo && <li data-testid={`${testid}-zero-rows`}>{rowsInfoText}</li>}
      {gate.change_pct != null && <li data-testid={`${testid}-total`}>{t("hr.d_total").replace("{p}", fmtPct(gate.change_pct)).replace("{t}", fmtN(gate.threshold_pct))}</li>}
      {mx && !firstDays && <li data-testid={`${testid}-maxday`}>{t("hr.d_maxday").replace("{x}", dayText(mx)).replace("{t}", fmtN(gate.day_threshold_pct))}</li>}
      {cc.length > 0 && (
        <li data-testid={`${testid}-ceil`}>{t("hr.d_ceil")}{" "}
          {cc.map(([ty, o, n]) => t("hr.d_ceil_item").replace("{type}", ty).replace("{old}", fmtN(o)).replace("{new}", fmtN(n))).join("; ")}</li>
      )}
      {gate.forecast_date && <li data-testid={`${testid}-file`}>{t("hr.d_file").replace("{d}", fmtDate(gate.forecast_date))}</li>}
      {unchecked.length > 0 && (
        <li data-testid={`${testid}-unchecked`}>{t("hr.d_u_title").replace("{n}", String(unchecked.length))}
          <ol>{unchecked.slice(0, 5).map((u, i) => <li key={`${u.holiday_type}|${u.day}|${i}`}>{uncheckedText(u)}</li>)}</ol>
          {unchecked.length > 5 && <span>{t("hr.d_u_more").replace("{n}", String(unchecked.length - 5))}</span>}
        </li>
      )}
      {top.length > 0 && !firstDays && (
        <li data-testid={`${testid}-top`}>{t("hr.d_top").replace("{n}", String(top.length))}
          <ol>{top.map((x) => <li key={`${x.holiday_type}|${x.day}`}>{dayText(x)}</li>)}</ol>
        </li>
      )}
    </ul>
  );
}

/** the compact version for a row of the table: the largest day change and the ceiling change on one line each */
function GateBrief({ gate }: { gate: Gate | null | undefined }) {
  const { t } = useI18n();
  if (!gate) return null;
  const mx = gate.max_day_change;
  const cc = ceilChanges(gate);
  if (!mx && !cc.length) return null;
  return (
    <div className="small muted" data-testid="hr-brief">
      {mx && <div data-testid="hr-brief-day">{t("hr.b_day").replace("{x}", `${mx.holiday_type} ${fmtDate(mx.day)} ${mx.pct == null ? t("hr.d_nocalc") : fmtPct(mx.pct)}`)}</div>}
      {cc.length > 0 && <div data-testid="hr-brief-ceil">{t("hr.b_ceil").replace("{x}", cc.map(([ty, o, n]) => `${ty} ${fmtN(o)} → ${fmtN(n)}`).join("; "))}</div>}
    </div>
  );
}
export interface RunsResp { scope_key: string | null; active_run_id: string | null; items: RunItem[] }
const STATUS_TONE: Record<string, string> = { DONE: "ok", HELD: "warn", UNDONE: "muted", FAILED: "bad", SKIPPED: "muted", RUNNING: "info", CHECKING: "info" };

export const RUNS_PATH = "/api/holiday-effect/runs?limit=20";

export function HolidayRunsBlock({ runs, onChanged }: { runs: Async<RunsResp>; onChanged: () => void }) {
  const { t } = useI18n();
  const gateText = useGateText();
  const fmtX = useFmtX();
  const act = useAction();
  const [askUndo, setAskUndo] = useState(false);
  // the run to approve is fixed when the box opens: a reload of the list while the box is open never changes which run is approved
  const [approving, setApproving] = useState<RunItem | null>(null);
  const items = runs.data?.items ?? [];
  const activeId = runs.data?.active_run_id ?? null;
  const activeIdx = items.findIndex((r) => r.run_id === activeId);
  // the run the server would approve: the newest HELD one, and only while no newer DONE run is in use
  const heldIdx = items.findIndex((r) => r.status === "HELD");
  const held = heldIdx >= 0 && (activeIdx < 0 || heldIdx < activeIdx) ? items[heldIdx] : null;
  const failedNames = (r: RunItem) => (r.gate?.failed ?? []);
  // du_lieu_day_du of a record stored before 1.4.20 has its own neutral label (it was one item with the base check then)
  const gateLabel = (r: RunItem, n: string) => (n === "du_lieu_day_du" && legacyData(r) ? t("hr.gate.du_lieu_day_du_legacy") : gateText(n));
  // the reason of a held run: each failed check as a sentence; a threshold reached also says "x % against the threshold y %"
  const heldReason = (r: RunItem) => {
    const g = r.gate;
    const names = failedNames(r);
    const f = names.map((n) => gateLabel(r, n));
    if (g?.change_pct != null && names.includes("tong_ngay_le")) {
      f.push(g.threshold_pct != null ? t("hr.gate_over_total").replace("{p}", fmtN(g.change_pct)).replace("{t}", fmtN(g.threshold_pct)) : t("hr.gate_change").replace("{p}", fmtN(g.change_pct)));
    }
    if (g?.max_day_change?.pct != null && g.day_threshold_pct != null && names.includes("doi_lon_nhat_ngay") && dayKind(r) === "nguong") {
      f.push(t("hr.gate_over_day").replace("{p}", fmtN(Math.abs(g.max_day_change.pct))).replace("{t}", fmtN(g.day_threshold_pct)));
    }
    return f.join("; ") || "—";
  };
  // the first learning after the owner's undo waits for approval (backend: the only remaining "cho_duyet")
  const afterUndo = !!held && failedNames(held).includes("cho_duyet");
  const danger = (r: RunItem) => failedNames(r).some((n) => hardGate(r, n));

  const done = async (path: string, body: object, okKey: string) => {
    setAskUndo(false);
    setApproving(null);
    const r = await act.run(() => post(path, body));
    if (!r) return;
    act.setOk(t(okKey));
    void runs.reload();
    onChanged();
  };
  const win = (m: RunType) => (m.window ? `${m.holiday_type}: ${m.window[0] > 0 ? "+" : ""}${m.window[0]} … ${m.window[1] > 0 ? "+" : ""}${m.window[1]}` : `${m.holiday_type}: ${t("hr.no_window")}`);
  const ceil = (r: RunItem) => (r.types ?? []).filter((m) => m.ceiling != null).map((m) => `${m.holiday_type}: ${fmtX(m.ceiling)}`).join("; ") || t("hr.none");
  // 1.4.19: a manual run (no gate) with factors fallen to 0 against the previous run: one yellow line, the run stays applied
  const zeroWarn = (r: RunItem) => {
    const w = r.zero_warning;
    const n = typeof w?.n === "number" && w.n > 0 ? w.n : 0;
    return n > 0 ? <div className="small warn-t" data-testid="hr-zero-warning">{t("hr.z_manual").replace("{n}", String(n))}</div> : null;
  };
  const gateCell = (r: RunItem) => {
    if (!r.gate) return r.zero_warning ? <span>—{zeroWarn(r)}</span> : "—";
    return (
      <span>
        <span className={`pill ${r.gate.ok ? "ok" : "bad"}`}>{t(r.gate.ok ? "hr.gate_ok" : "hr.gate_fail")}</span>
        {!r.gate.ok && <span className="small muted"> {failedNames(r).map((n) => gateLabel(r, n)).join("; ")}</span>}
        <GateBrief gate={r.gate} />
      </span>
    );
  };

  return (
    <div className="stack tight" data-testid="hr-block">
      <b>{t("hr.title")}</b>
      <p className="small muted" data-testid="hr-intro">{t("hr.intro")}</p>
      <ErrorBox error={act.error} />
      <OkBox text={act.ok} />
      {held && (
        <div className="alert warn small" role="alert" data-testid="hr-held">
          <b>{t("hr.held_title")}</b>
          <p data-testid="hr-held-reason">{t(activeId ? "hr.held_reason" : "hr.held_reason_none").replace("{r}", heldReason(held))}</p>
          {afterUndo && <p data-testid="hr-held-after-undo">{t("hr.held_after_undo")}</p>}
          {!danger(held) && !afterUndo && !recheckRefused(held) && <p className="muted" data-testid="hr-held-optional">{t("hr.held_optional")}</p>}
          <GateDetail gate={held.gate} testid="hr-held-detail" />
          {dayRefused(held) && <p className="bad-t" data-testid="hr-held-refused">{t("hr.refused")}</p>}
          {dataRefused(held) && <p className="bad-t" data-testid="hr-held-refused-data">{t("hr.refused_data")}</p>}
          {recheckRefused(held) && <p className="bad-t" data-testid="hr-held-refused-recheck">{t("hr.refused_recheck")}</p>}
          <div className="row">
            <button className="primary" data-testid="hr-approve" onClick={() => { act.setError(null); act.setOk(null); setApproving(held); }} disabled={act.busy || approveRefused(held)}><Icon name="promote" />{t("hr.btn_approve")}</button>
          </div>
        </div>
      )}
      {runs.error ? <div className="alert bad small" role="alert" data-testid="hr-load-error">{t("hr.load_error")} <button onClick={() => void runs.reload()}>{t("hc.retry")}</button><ErrorBox error={runs.error} /></div>
        : !runs.data ? <Loading /> : items.length === 0 ? <p className="small muted" data-testid="hr-empty">{t("hr.empty")}</p> : (
        <div className="scroll">
          <table className="tbl small" data-testid="hr-table">
            <thead><tr><th>{t("hr.col_time")}</th><th>{t("hr.col_trigger")}</th><th>{t("hr.col_factor")}</th><th>{t("hr.col_ceiling")}</th><th>{t("hr.col_check")}</th><th>{t("hr.col_status")}</th></tr></thead>
            <tbody>
              {items.map((r) => (
                <tr key={r.run_id} data-testid="hr-row" data-status={r.status} data-active={r.active ? "1" : "0"}>
                  <td className="nowrap">{fmtTime(r.started_at)}</td>
                  <td>{`hr.trig.${r.trigger}` in DICT ? t(`hr.trig.${r.trigger}`) : r.trigger}</td>
                  <td>{(r.types ?? []).map((m) => <div key={m.holiday_type}>{win(m)}</div>)}{(r.types ?? []).length === 0 && "—"}</td>
                  <td>{ceil(r)}</td>
                  <td>{gateCell(r)}</td>
                  <td><span className={`pill ${STATUS_TONE[r.status] ?? "muted"}`}>{`hr.st.${r.status}` in DICT ? t(`hr.st.${r.status}`) : t("hr.st_unknown")}</span>{r.active && <span className="small muted"> · {t("hr.active")}</span>}
                    {r.error && <details className="small bad-t" data-testid="hr-error"><summary>{t("hr.error_plain")}</summary><code>{r.error}</code></details>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="row">
        <button data-testid="hr-undo" onClick={() => { act.setError(null); act.setOk(null); setAskUndo(true); }} disabled={act.busy || !activeId}><Icon name="reset" />{t("hr.btn_undo")}</button>
      </div>
      <Confirm open={askUndo} danger title={t("hr.undo_title")} confirmLabel={t("hr.undo_btn")} onCancel={() => setAskUndo(false)}
        onConfirm={() => void done("/api/holiday-effect/undo", { confirm: true }, "hr.ok_undo")}>
        <ul className="small" data-testid="hr-undo-text"><li>{t("hr.undo_1")}</li><li>{t("hr.undo_2")}</li></ul>
      </Confirm>
      <Confirm open={!!approving} danger={!!approving && danger(approving)} title={t("hr.approve_title")} confirmLabel={t("hr.approve_btn")} disabled={!!approving && approveRefused(approving)}
        onCancel={() => setApproving(null)} onConfirm={() => approving && void done("/api/holiday-effect/approve", { confirm: true, run_id: approving.run_id }, "hr.ok_approve")}>
        {approving && (
          <div className="stack tight" data-testid="hr-approve-text">
            <ul className="small">
              <li data-testid="hr-approve-run">{t("hr.approve_run").replace("{time}", fmtTime(approving.started_at)).replace("{how}", `hr.trig.${approving.trigger}` in DICT ? t(`hr.trig.${approving.trigger}`) : approving.trigger)}</li>
              <li data-testid="hr-approve-types">{t("hr.approve_types").replace("{types}", (approving.types ?? []).map((m) => m.holiday_type).join(", ") || t("hr.none"))}</li>
              <li>{t("hr.approve_1")}</li><li>{t("hr.approve_2")}</li>
            </ul>
            <GateDetail gate={approving.gate} testid="hr-approve-detail" />
            {failedNames(approving).length > 0 && (
              <div className={`alert ${danger(approving) ? "bad" : "warn"} small`} data-testid="hr-approve-failed">
                <b>{t("hr.approve_failed")}</b>
                <ul>{failedNames(approving).map((n) => <li key={n}>{gateLabel(approving, n)}</li>)}</ul>
                {danger(approving) && <p>{t("hr.approve_danger")}</p>}
                {dayRefused(approving) && <p data-testid="hr-approve-refused">{t("hr.refused")}</p>}
                {dataRefused(approving) && <p data-testid="hr-approve-refused-data">{t("hr.refused_data")}</p>}
                {recheckRefused(approving) && <p data-testid="hr-approve-refused-recheck">{t("hr.refused_recheck")}</p>}
              </div>
            )}
          </div>
        )}
      </Confirm>
    </div>
  );
}
