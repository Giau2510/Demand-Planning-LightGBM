import { useState } from "react";
import { post } from "../api";
import { useI18n } from "../i18n";
import { Card, DateInput, Field, Pill, fmtBytes, fmtDate, fmtDuration, fmtTime, useAction } from "./ui";
import { Icon } from "./icons";
import { DescriptionList, ErrorDetails, OpsLockLine, TypedConfirm, reasonLen, useServerConfirmText, useTr } from "./guardedShared";

// 1.4.16 (lot C): card "Đánh dấu đơn đột biến (SPIKE_LINES)" of the page "Job & Scheduler", under the estimate card: a
// read-only preview (POST /api/spike-lines/run/preview: conditions, effects, duration, optional BigQuery dry run), then a typed
// confirmation + reason that starts ONE SPIKE_LINES job (POST /api/spike-lines/run; the server checks everything again).
// The full-history mode (--initial) is not offered here.

type Msg = { code?: string; vi?: string; en?: string };
interface Check { code: string; ok: boolean | null; detail: string | null; reason: string | null; message: Msg | null }
interface RunRow { id: string; idempotency_key: string; trigger: string; status: string; created_at: string | null; finished_at: string | null; reason_code: string | null }
interface BqEstimate { skipped?: boolean; error?: Msg & { detail?: string | null }; read_start?: string; read_end?: string; estimated_bytes?: number; cap_bytes?: number }
interface Preview {
  date: string; today: string; checks: Check[]; can_run: boolean; existing_runs: RunRow[];
  timeout_seconds: number | null; estimate_seconds: number | null; estimate_runs: number;
  bq_estimate: BqEstimate | null; confirm_phrase: string; reason_min_length: number; effects: Msg[];
  ops_lock_checked: boolean; ops_lock_source?: string | null; ops_locks?: { env: string; path: string }[]; no_login_warning: boolean;
}
interface RunResult { job: { id: string; status: string; idempotency_key: string }; date: string; already_active: boolean; message: Msg }

// an unexpected (e.g. empty) preview answer gets safe defaults: a card must never throw on API data
const normPreview = (p: Preview): Preview => ({
  ...p, checks: Array.isArray(p.checks) ? p.checks : [], existing_runs: Array.isArray(p.existing_runs) ? p.existing_runs : [], effects: Array.isArray(p.effects) ? p.effects : [],
});

function CheckPill({ ok }: { ok: boolean | null }) {
  const { t } = useI18n();
  if (ok === true) return <Pill status="OK" label={t("srun.ok")} />;
  if (ok === false) return <Pill status="FAILED" label={t("srun.blocked")} />;
  return <Pill status="INSUFFICIENT" label={t("srun.unchecked")} />;
}

export default function SpikeRunCard() {
  const { t, lang } = useI18n();
  const tr = useTr();
  const look = useAction();
  const go = useAction();
  const [date, setDate] = useState("");
  const [withBq, setWithBq] = useState(false);
  const [pv, setPv] = useState<Preview | null>(null);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");
  const [done, setDone] = useState<RunResult | null>(null);
  const serverText = useServerConfirmText(go.error, "CONFIRM_REQUIRED_1416", () => setTyped(""));
  const text = serverText ?? pv?.confirm_phrase ?? "";
  const minReason = pv?.reason_min_length ?? 10;
  const ready = !!pv?.can_run && !!text && typed.trim() === text && reasonLen(reason) >= minReason;
  const say = (m: Msg | null | undefined) => (m ? (lang === "vi" ? m.vi : m.en) ?? m.code : "");

  const preview = async () => {
    setDone(null);
    const r = await look.run(() => post<Preview>("/api/spike-lines/run/preview", { ...(date ? { date } : {}), with_bq_estimate: withBq }));
    setPv(r ? normPreview(r) : null);
    setTyped("");
  };
  const start = async () => {
    if (!pv) return;
    const r = await go.run(() => post<RunResult>("/api/spike-lines/run", { date: pv.date, confirm: typed.trim(), reason }));
    if (r) { setDone(r); setTyped(""); setReason(""); setPv(null); }
  };
  const bq = pv?.bq_estimate;

  return (
    <Card icon="chart" title={t("srun.title")}>
      <div className="stack">
        <p className="small muted" data-testid="srun-intro">{t("srun.intro")}</p>
        <div className="alert warn small" data-testid="srun-no-login"><b>{t("srun.no_login")}</b></div>
        <div className="small muted" data-testid="srun-no-initial">{t("srun.no_initial")}</div>
        <div className="form-grid">
          <Field label={t("srun.date")} help={t("srun.date_help")}><DateInput value={date} onChange={(v) => { setDate(v); setPv(null); }} ariaLabel={t("srun.date")} /></Field>
          <label className="row small"><input type="checkbox" data-testid="srun-with-bq" checked={withBq} onChange={(e) => setWithBq(e.target.checked)} />{t("srun.with_bq")}</label>
        </div>
        <div className="row wrap"><button data-testid="srun-preview" onClick={preview} disabled={look.busy || go.busy}><Icon name="search" />{t("srun.preview")}</button></div>
        <ErrorDetails error={look.error} />

        {pv && (
          <div className="stack tight" data-testid="srun-result">
            <div className="small" data-testid="srun-day">{t("srun.for_day").replace("{d}", fmtDate(pv.date)).replace("{t}", fmtDate(pv.today))}</div>
            {pv.ops_lock_checked === false
              ? <div className="alert info small" data-testid="srun-lock-unchecked">{t("srun.lock_unchecked")}</div>
              : <OpsLockLine checked={pv.ops_lock_checked} source={pv.ops_lock_source} locks={pv.ops_locks} prefix="srun" />}

            <h4>{t("srun.checks")}</h4>
            <div className="scroll">
              <table className="tbl small" data-testid="srun-checks">
                <thead><tr><th>{t("srun.col.check")}</th><th>{t("srun.col.state")}</th><th>{t("srun.col.detail")}</th></tr></thead>
                <tbody>
                  {pv.checks.map((c) => (
                    <tr key={c.code} data-testid={`srun-check-${c.code}`} data-ok={c.ok === null ? "unknown" : String(c.ok)}>
                      <td>{tr("srun.check", c.code)}</td>
                      <td><CheckPill ok={c.ok} /></td>
                      <td>{c.ok === false && c.message ? <div data-testid={`srun-reason-${c.code}`}>{say(c.message)}</div> : null}{c.detail ? <div className="mono muted">{c.detail}</div> : null}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <h4>{t("srun.existing")}</h4>
            {pv.existing_runs.length === 0 ? <div className="small muted" data-testid="srun-existing-none">{t("srun.existing_none")}</div> : (
              <ul className="small" data-testid="srun-existing">{pv.existing_runs.map((r) => (
                <li key={r.id}><span className="mono">{r.idempotency_key}</span> <Pill status={r.status} /> <span className="muted">{fmtTime(r.created_at)}</span>{r.reason_code ? <span className="mono muted"> {r.reason_code}</span> : null}</li>
              ))}</ul>
            )}

            <div className="small" data-testid="srun-estimate">{pv.estimate_seconds == null ? t("srun.estimate_none")
              : t("srun.estimate").replace("{t}", fmtDuration(pv.estimate_seconds)).replace("{n}", String(pv.estimate_runs))}</div>
            <div className="small" data-testid="srun-timeout">{pv.timeout_seconds == null ? t("srun.timeout_none") : t("srun.timeout").replace("{t}", fmtDuration(pv.timeout_seconds))}</div>
            {bq && (bq.skipped ? <div className="small muted" data-testid="srun-bq-skipped">{t("srun.bq_skipped")}</div>
              : bq.error ? <div className="alert bad small" data-testid="srun-bq-error">{t("srun.bq_error")} {say(bq.error)}{bq.error.detail ? <span className="mono"> {bq.error.detail}</span> : null}</div>
              : (
                <div className="small" data-testid="srun-bq">
                  {t("srun.bq").replace("{a}", fmtDate(bq.read_start)).replace("{b}", fmtDate(bq.read_end)).replace("{bytes}", fmtBytes(bq.estimated_bytes)).replace("{cap}", fmtBytes(bq.cap_bytes))}
                  {typeof bq.estimated_bytes === "number" && typeof bq.cap_bytes === "number" && bq.estimated_bytes > bq.cap_bytes && <div className="alert bad small" data-testid="srun-bq-over">{t("srun.bq_over")}</div>}
                </div>
              ))}

            <h4>{t("srun.effects")}</h4>
            <DescriptionList items={pv.effects} testid="srun-effects" />

            {!pv.can_run ? <div className="alert bad small" data-testid="srun-cannot-run">{t("srun.cannot_run")}</div> : (
              <div className="stack tight" data-testid="srun-confirm">
                <h4>{t("srun.confirm_title")}</h4>
                <TypedConfirm id="srun" text={text} minReason={minReason} typed={typed} setTyped={setTyped} reason={reason} setReason={setReason} />
                <div className="row wrap"><button className="primary" data-testid="srun-run" onClick={start} disabled={!ready || go.busy}><Icon name="run" />{t("srun.run")}</button></div>
              </div>
            )}
          </div>
        )}
        <ErrorDetails error={go.error} />

        {done && (
          <div className="alert ok small" data-testid="srun-done">
            <div data-testid="srun-done-message">{say(done.message)}</div>
            {done.already_active && <div data-testid="srun-already"><b>{t("srun.already")}</b></div>}
            <div data-testid="srun-done-job">{t("srun.done_job").replace("{j}", done.job?.id ?? "")} <span className="mono muted">{done.job?.idempotency_key}</span></div>
            <div>{t("srun.done_hint")}</div>
            <div data-testid="srun-done-refresh">{t("srun.done_refresh")}</div>
          </div>
        )}
      </div>
    </Card>
  );
}
