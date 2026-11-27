import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { get, post } from "../api";
import { DICT, useI18n } from "../i18n";
import { Card, ErrorBox, Field, Loading, fmtDate, fmtDuration, fmtNum, useAction, useAsync } from "./ui";
import { Icon } from "./icons";
import { DescriptionList, ErrorDetails, TypedConfirm, normReason, reasonLen, useServerConfirmText } from "./guardedShared";

// 1.4.16 (lot B): card "Học bù / học tuần mô hình" of the page "Job & Scheduler": choose a weekly origin of the last 8 weeks
// (GET /api/training/weekly-models), preview the checks (POST /api/training/week/preview, writes nothing), then the typed text +
// reason and the run (POST /api/training/week/run: one manual CANDIDATE_TRAIN job; it runs in the background).

interface OriginRow { origin: string; complete: boolean; state: string }
interface WeeklyResponse { origins: OriginRow[]; scope: { label: string } | null }
interface Check { code: string; ok: boolean | null; blocks: boolean; detail: string | null; vi: string; en: string }
interface ModelState { model: string; state: string; attempts: number; last_error: string | null }
interface EstModel { model: string; runs: number; train_seconds: number | null; peak_ram_mb: number | null }
interface Estimate { per_model: EstModel[]; total_train_seconds: number | null; peak_ram_mb: number | null; runs_max: number }
interface Preview {
  origin: string | null; can_run: boolean; checks: Check[]; models: ModelState[] | null; missing_models: string[]; estimate: Estimate | null;
  timeout_seconds: number; child_timeout_seconds: number; confirm_phrase: string; reason_min_length: number; ops_lock_checked: boolean;
  no_login_warning: boolean; effects: { code: string; vi: string; en: string }[]; windows: string[]; window: string | null;
  resources: { free_ram_mb: number | null; free_commit_mb: number | null }; thresholds: { min_free_ram_mb: number; min_free_commit_mb: number };
}
interface RunResult { job_id: string; origin: string; already_active: boolean; active_origin: string | null; audit_logged: boolean; message: { code: string; vi: string; en: string } }

// an unexpected (e.g. empty) preview answer gets safe defaults: a card must never throw on API data
const normPreview = (p: Preview): Preview => ({
  ...p,
  checks: Array.isArray(p.checks) ? p.checks : [], effects: Array.isArray(p.effects) ? p.effects : [], windows: Array.isArray(p.windows) ? p.windows : [],
  missing_models: Array.isArray(p.missing_models) ? p.missing_models : [], models: Array.isArray(p.models) ? p.models : null,
  estimate: p.estimate && Array.isArray(p.estimate.per_model) ? p.estimate : null,
  resources: p.resources ?? { free_ram_mb: null, free_commit_mb: null }, thresholds: p.thresholds ?? { min_free_ram_mb: 0, min_free_commit_mb: 0 },
});

const TONE = (c: Check) => (!c.blocks ? "info" : c.ok === true ? "ok" : c.ok === false ? "bad" : "warn");
const RES = (c: Check) => (!c.blocks ? "info" : c.ok === true ? "ok" : c.ok === false ? "block" : "unknown");

export default function TrainWeekCard() {
  const { t, lang } = useI18n();
  const weekly = useAsync(() => get<WeeklyResponse>("/api/training/weekly-models?weeks=8"), []);
  const origins = Array.isArray(weekly.data?.origins) ? weekly.data!.origins : [];   // an unexpected payload means no origins, never a throw
  const [origin, setOrigin] = useState("");
  const act = useAction();
  const [pv, setPv] = useState<Preview | null>(null);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");
  const [done, setDone] = useState<RunResult | null>(null);
  const serverText = useServerConfirmText(act.error, "CONFIRM_REQUIRED_1416", () => setTyped(""));

  // default: the newest origin that is not complete (else the newest)
  useEffect(() => {
    if (!origin && origins.length) setOrigin((origins.find((o) => !o.complete) ?? origins[0]).origin);
  }, [origins, origin]);

  // codes of the schedule view (api/heavy_guard.py detail codes) inside a detail string -> their texts (hv.w.detail.<code>, lot A / G)
  const detailText = (d: string) => d.replace(/[A-Z][A-Z0-9_]{5,}/g, (tok) => (`hv.w.detail.${tok}` in DICT ? t(`hv.w.detail.${tok}`) : tok));
  const label = (c: Check) => (`tw.check.${c.code}` in DICT ? t(`tw.check.${c.code}`) : c.code);
  const confirmText = serverText ?? pv?.confirm_phrase ?? "";
  const minReason = pv?.reason_min_length ?? 10;
  const canRun = !!pv && pv.can_run && !act.busy && typed.trim() === confirmText && confirmText !== "" && reasonLen(reason) >= minReason;
  const mb = (v: number | null | undefined) => (v == null ? t("tw.unknown") : `${fmtNum(v)} MB`);

  const choose = (o: string) => { setOrigin(o); setPv(null); setDone(null); act.setError(null); act.setOk(null); };
  const doPreview = async () => {
    setTyped(""); setReason(""); setDone(null);
    const r = await act.run(() => post<Preview>("/api/training/week/preview", { origin }));
    setPv(r ? normPreview(r) : null);
  };
  const doRun = async () => {
    if (!pv?.origin) return;
    const r = await act.run(() => post<RunResult>("/api/training/week/run", { origin: pv.origin, confirm: typed.trim(), reason: normReason(reason) }));
    if (r) { setDone(r); setPv(null); setTyped(""); setReason(""); void weekly.reload(); }
  };

  return (
    <Card icon="model" title={t("tw.title")} actions={<button onClick={() => void weekly.reload()} disabled={weekly.loading} data-testid="tw-reload"><Icon name="refresh" />{t("tw.reload")}</button>}>
      <div className="stack">
        <p className="small muted">{t("tw.intro")}</p>
        <p className="small muted" data-testid="tw-today-rule">{t("tw.today_rule")}</p>
        <div className="alert warn small" data-testid="tw-no-login">{t("tw.no_login")}</div>
        {/* FIX1 Q3: a training never changes the published / purchase numbers; the Refresh that does is the user's decision */}
        <div className="alert warn" data-testid="tw-no-number-change"><b>{t("tw.no_number_change")}</b></div>
        {weekly.error ? <ErrorBox error={weekly.error} /> : !weekly.data ? <Loading /> : origins.length === 0 ? (
          <p className="small muted" data-testid="tw-no-origins">{t("tw.no_origins")}</p>
        ) : (
          <div className="row wrap">
            <Field label={t("tw.origin")}>
              <select data-testid="tw-origin" value={origin} onChange={(e) => choose(e.target.value)}>
                {origins.map((o) => <option key={o.origin} value={o.origin}>{`${fmtDate(o.origin)} — ${t(o.complete ? "tw.origin_complete" : "tw.origin_missing")}`}</option>)}
              </select>
            </Field>
            <button className="primary" data-testid="tw-preview" onClick={doPreview} disabled={act.busy || !origin}><Icon name="search" />{t("tw.preview")}</button>
          </div>
        )}

        <ErrorDetails error={act.error} />

        {done && (
          <div className={`alert ${done.already_active ? "warn" : "ok"} small`} data-testid="tw-done">
            <b>{lang === "vi" ? done.message?.vi : done.message?.en}</b>
            <div data-testid="tw-done-job">{t(done.already_active ? "tw.already" : "tw.started").replace("{j}", done.job_id).replace("{o}", fmtDate(done.already_active ? done.active_origin : done.origin))}</div>
            <div>{t("tw.follow")}</div>
            <div data-testid="tw-after">{t("tw.after")} <Link to="/daily-forecast">{t("tw.go_daily")} →</Link></div>
            {!done.audit_logged && <div className="bad-t" data-testid="tw-audit-missing">{t("tw.audit_missing")}</div>}
          </div>
        )}

        {pv && (
          <div className="stack tight" data-testid="tw-preview-area">
            <b>{t("tw.checks_title").replace("{o}", fmtDate(pv.origin))}</b>
            <div className={`alert ${pv.can_run ? "ok" : "bad"} small`} data-testid="tw-verdict">{t(pv.can_run ? "tw.can_run" : "tw.cannot_run")}</div>
            {!pv.ops_lock_checked && <div className="alert warn small" data-testid="tw-lock-unchecked">{t("tw.lock_unchecked")}</div>}
            <div className="scroll">
              <table className="tbl small" data-testid="tw-checks">
                <thead><tr><th>{t("tw.col.check")}</th><th>{t("tw.col.result")}</th><th>{t("tw.col.detail")}</th></tr></thead>
                <tbody>{pv.checks.map((c) => (
                  <tr key={c.code} data-testid={`tw-check-${c.code}`}>
                    <td>{label(c)}</td>
                    <td><span className={`pill ${TONE(c)}`} data-testid={`tw-res-${c.code}`}>{t(`tw.res.${RES(c)}`)}</span></td>
                    <td>{c.ok !== true && <div>{lang === "vi" ? c.vi : c.en}</div>}{c.detail && <div className="mono small muted">{detailText(c.detail)}</div>}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>

            {pv.models && (
              <div className="small" data-testid="tw-models"><b>{t("tw.models_title")}</b>
                <ul>{pv.models.map((m) => (
                  <li key={m.model} data-testid={`tw-model-${m.model}`}><span className="mono">{m.model}</span>: {t(`tw.mstate.${m.state}`)}
                    {m.last_error && <span className="mono muted"> · {m.last_error}</span>}</li>
                ))}</ul>
              </div>
            )}

            {pv.estimate && pv.missing_models.length > 0 && (
              <div className="small" data-testid="tw-estimate"><b>{t("tw.est_title")}</b>
                <ul>
                  <li data-testid="tw-est-total">{pv.estimate.total_train_seconds == null ? t("tw.est_none") : t("tw.est_total").replace("{t}", fmtDuration(pv.estimate.total_train_seconds))}</li>
                  {pv.estimate.peak_ram_mb != null && <li data-testid="tw-est-ram">{t("tw.est_ram").replace("{n}", fmtNum(pv.estimate.peak_ram_mb))}</li>}
                  {pv.estimate.per_model.map((m) => (
                    <li key={m.model} className="muted">{m.train_seconds == null && m.peak_ram_mb == null ? t("tw.est_model_none").replace("{m}", m.model)
                      : t("tw.est_model").replace("{m}", m.model).replace("{n}", String(m.runs)).replace("{t}", m.train_seconds == null ? "—" : fmtDuration(m.train_seconds)).replace("{r}", mb(m.peak_ram_mb))}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="small" data-testid="tw-guard">
              <div>{t("tw.timeout").replace("{t}", fmtDuration(pv.timeout_seconds)).replace("{c}", fmtDuration(pv.child_timeout_seconds))}</div>
              <div>{t("tw.window").replace("{w}", pv.windows.join(", "))}{pv.window && <b className="bad-t"> {t("tw.window_now").replace("{w}", pv.window)}</b>}</div>
              <div data-testid="tw-resources">{t("tw.resources").replace("{r}", mb(pv.resources.free_ram_mb)).replace("{rm}", fmtNum(pv.thresholds.min_free_ram_mb))
                .replace("{c}", mb(pv.resources.free_commit_mb)).replace("{cm}", fmtNum(pv.thresholds.min_free_commit_mb))}</div>
            </div>

            <b className="small">{t("tw.effects_title")}</b>
            <DescriptionList items={pv.effects} testid="tw-effects" />

            {pv.can_run && (
              <div className="stack tight" data-testid="tw-confirm-area">
                <TypedConfirm id="tw" text={confirmText} minReason={minReason} typed={typed} setTyped={setTyped} reason={reason} setReason={setReason} />
                <div className="row">
                  <button className="primary" data-testid="tw-run" onClick={doRun} disabled={!canRun}><Icon name="run" />{t("tw.run")}</button>
                  <button data-testid="tw-cancel" onClick={() => { setPv(null); act.setError(null); }}>{t("common.cancel")}</button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}
