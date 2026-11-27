import { get } from "../api";
import { useI18n } from "../i18n";
import { Card, ErrorBox, Loading, Pill, fmtDuration, fmtNum, fmtTime, useAsync } from "./ui";
import { Icon } from "./icons";
import { useTr } from "./guardedShared";

// 1.4.16 (lot A): card "Việc nặng" of the page "Job & Scheduler": the heavy jobs running or waiting, what today's weekly training and
// forecast refresh wait for, the free RAM / commit against the thresholds, the production window and the operations locks
// (GET /api/heavy-work, read only, no background polling: the button reloads it).

interface Job {
  id: string; job_type: string; status: string; elapsed_seconds: number | null; stage: string | null; reason: string | null; next_attempt: string | null;
}
interface Waiting { job_type: string; state: string; wait_for: string | null; detail: string | null; until: string | null; job: { id: string; status: string } | null }
interface HeavyResponse {
  today: string; jobs: Job[]; jobs_total: number; stale_ignored_total: number; waiting: Waiting[];
  resources: { free_ram_mb: number | null; free_commit_mb: number | null; ram_ok: boolean | null; commit_ok: boolean | null };
  window: { active: boolean; name: string | null; windows: string[]; now_vn: string };
  locks: { ops_lock_checked: boolean; ops_lock_source?: string | null; present: { env: string; name: string | null }[] };
  thresholds: { min_free_ram_mb: number; min_free_commit_mb: number };
  banner: { no_login_warning: boolean };
}

function MemRow({ label, free, need, ok, testid }: { label: string; free: number | null; need: number; ok: boolean | null; testid: string }) {
  const { t } = useI18n();
  return (
    <div className="row wrap small" data-testid={testid}>
      <b>{label}:</b>
      <span>{free === null ? "—" : `${fmtNum(free)} MB`}</span>
      <span className="muted">({t("hv.need").replace("{n}", fmtNum(need))})</span>
      {ok === null ? <Pill status="INSUFFICIENT" label={t("hv.mem.unknown")} /> : ok ? <Pill status="OK" label={t("hv.mem.ok")} /> : <Pill status="FAILED" label={t("hv.mem.low")} />}
    </div>
  );
}

export default function HeavyWorkCard() {
  const { t } = useI18n();
  const tr = useTr();
  const data = useAsync(() => get<HeavyResponse>("/api/heavy-work"), []);
  // an unexpected payload (missing arrays / blocks) renders nothing instead of throwing: a card must never blank the page
  const raw = data.data;
  const d = raw && Array.isArray(raw.jobs) && Array.isArray(raw.waiting) && raw.resources && raw.thresholds && raw.window && Array.isArray(raw.window.windows)
    && raw.locks && Array.isArray(raw.locks.present) ? raw : null;
  const waitText = (w: Waiting) => {
    if (w.state === "WAIT") {
      const why = w.wait_for ? tr("hv.w.for", w.wait_for) : w.state;
      return w.until ? `${why} · ${t("hv.w.until").replace("{t}", fmtTime(w.until))}` : why;
    }
    const base = tr("hv.w.state", w.state);
    return w.detail ? `${base}: ${tr("hv.w.detail", w.detail)}` : base;
  };

  return (
    <Card icon="jobs" title={t("hv.title")} actions={<button onClick={() => void data.reload()} disabled={data.loading} data-testid="hv-reload"><Icon name="refresh" />{t("hv.refresh")}</button>}>
      <div className="stack">
        <p className="small muted">{t("hv.intro")}</p>
        {data.error ? <ErrorBox error={data.error} /> : !d ? (data.loading ? <Loading /> : null) : (
          <>
            {d.banner?.no_login_warning && <div className="alert warn small" data-testid="hv-banner"><b>{t("hv.banner")}</b></div>}

            <h4>{t("hv.jobs")}</h4>
            {d.jobs.length === 0 ? <p className="small muted" data-testid="hv-no-jobs">{t("hv.no_jobs")}</p> : (
              <div className="scroll">
                <table className="tbl small" data-testid="hv-jobs">
                  <thead><tr><th>{t("hv.col.job")}</th><th>{t("hv.col.status")}</th><th>{t("hv.col.elapsed")}</th><th>{t("hv.col.stage")}</th><th>{t("hv.col.reason")}</th><th>{t("hv.col.next")}</th></tr></thead>
                  <tbody>
                    {d.jobs.map((j) => (
                      <tr key={j.id} data-testid="hv-job">
                        <td>{tr("hv.type", j.job_type)}<div className="mono muted">{j.id}</div></td>
                        <td><Pill status={j.status} /></td>
                        <td className="nowrap">{j.elapsed_seconds == null ? "—" : fmtDuration(j.elapsed_seconds)}</td>
                        <td>{j.stage ?? "—"}</td>
                        <td>{j.reason ?? "—"}</td>
                        <td className="nowrap">{fmtTime(j.next_attempt)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {d.stale_ignored_total > 0 && <div className="small muted" data-testid="hv-stale">{t("hv.stale").replace("{n}", String(d.stale_ignored_total))}</div>}

            <h4>{t("hv.waiting")}</h4>
            <div className="stack tight" data-testid="hv-waiting">
              {d.waiting.map((w) => (
                <div key={w.job_type} className="small" data-testid={`hv-wait-${w.job_type}`}><b>{tr("hv.type", w.job_type)}:</b> {waitText(w)}</div>
              ))}
            </div>

            <h4>{t("hv.resources")}</h4>
            <MemRow label={t("hv.ram")} free={d.resources.free_ram_mb} need={d.thresholds.min_free_ram_mb} ok={d.resources.ram_ok} testid="hv-ram" />
            <MemRow label={t("hv.commit")} free={d.resources.free_commit_mb} need={d.thresholds.min_free_commit_mb} ok={d.resources.commit_ok} testid="hv-commit" />
            {(d.resources.ram_ok === null || d.resources.commit_ok === null) && <div className="alert info small" data-testid="hv-mem-unknown">{t("hv.mem.unknown_note")}</div>}
            <div className="small muted" data-testid="hv-basis">{t("hv.basis")}</div>

            <h4>{t("hv.window")}</h4>
            {d.window.active
              ? <div className="alert warn small" data-testid="hv-window"><b>{t("hv.window_in").replace("{w}", d.window.name ?? "")}</b></div>
              : <div className="small" data-testid="hv-window">{t("hv.window_out").replace("{list}", d.window.windows.join(", ")).replace("{t}", d.window.now_vn)}</div>}

            {!d.locks.ops_lock_checked && <div className="alert info small" data-testid="hv-lock-unchecked">{t("hv.lock_unchecked")}</div>}
            {d.locks.ops_lock_checked && d.locks.present.length === 0 && <div className="small muted" data-testid="hv-lock-ok">{t("hv.lock_ok")}</div>}
            {d.locks.present.length > 0 && <div className="alert warn small" data-testid="hv-locks">{t("hv.lock_present").replace("{names}", d.locks.present.map((x) => (x.name ? `${x.env} (${x.name})` : x.env)).join(", "))}</div>}
          </>
        )}
      </div>
    </Card>
  );
}
