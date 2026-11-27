import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { get, post, put, qs } from "../api";
import { useI18n } from "../i18n";
import { Card, Code, Empty, ErrorBox, Field, FilterBar, Loading, OkBox, PageHeader, Pill, Term, fmtDatesInText, fmtDuration, fmtTime, jobOutcome, useAction, useAsync } from "../components/ui";
import { Icon } from "../components/icons";
import SpikeEstimateCard from "../components/SpikeEstimateCard";
import HeavyWorkCard from "../components/HeavyWorkCard";
import SpikeCoverageCard from "../components/SpikeCoverageCard";
import SpikeRunCard from "../components/SpikeRunCard";
import TrainWeekCard from "../components/TrainWeekCard";
import WeeklyModelsCard from "../components/WeeklyModelsCard";
import { filterGroups, groupJobs } from "../lib/jobGroups";

const TYPES = ["D1_SYNC", "D0_SYNC", "TRAIN_PUBLISH"];
/** Pill tone per effective flow state (same as the schedule page). */
const STATE_PILL: Record<string, string> = { OFF: "SKIPPED", ON: "OK", ON_NOT_READY: "RETRY_WAIT", ON_NOT_LOADED: "PENDING",
  ON_SCHEDULER_STOPPED: "FAILED" };
const ALL_TYPES = [...TYPES, "FORECAST_EXTEND", "EOD_FORECAST_SNAPSHOT", "ACTUAL_CLOSE", "CANDIDATE_TRAIN", "SPIKE_LINES", "FORECAST_REFRESH", "FORECAST_EXPORT", "ACCURACY_REPORT"];
/** The read-only remote link (scripts/remote/readonly_proxy.py) injects this banner: no write is offered there. */
const isRemote = () => typeof document !== "undefined" && !!document.getElementById("df-remote-banner");

export default function Jobs() {
  const { t } = useI18n();
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const jobs = useAsync(() => get(`/api/jobs${qs({ job_type: type, status, limit: 300 })}`), [type, status]);
  const sched = useAsync(() => get("/api/scheduler/status"), []);
  const act = useAction();
  const [params] = useSearchParams();
  const [open, setOpen] = useState<string | null>(params.get("job"));
  // 1.4.16 (lot H): repeated rows of the same kind are collapsed; "failures only" is the default view (not persisted).
  // An explicit status chosen in the filter above wins over it (the list was already narrowed by the server).
  const [failuresOnly, setFailuresOnly] = useState(true);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const view = failuresOnly && !status;
  const deepId = params.get("job");
  const { shown, hiddenRows } = filterGroups(groupJobs(jobs.data ?? []), view, deepId);
  // The open state of a group comes from `expanded` ONLY (a header click always toggles; closing a row never collapses its
  // group). The group of the deep-linked row is added once, as soon as the list holds that row.
  const seededFor = useRef<string | null>(null);
  useEffect(() => {
    if (!deepId || seededFor.current === deepId) return;
    const g = groupJobs(jobs.data ?? []).find((x) => x.count > 1 && x.rows.some((r) => r.id === deepId));
    if (!g) return;
    seededFor.current = deepId;
    setExpanded((p) => new Set(p).add(g.key));
  }, [jobs.data, deepId]);
  const toggleGroup = (k: string) => setExpanded((p) => { const n = new Set(p); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  const run = async (jt: string) => {
    const r = await act.run(() => post("/api/jobs/run", { job_type: jt }));
    if (r) act.setOk(`${t(`job.${jt}`)}: ${t(`status.${r.status}`)}`);
    jobs.reload();
  };
  const tick = async () => {
    await act.run(() => post("/api/scheduler/tick"), t("common.saved"));
    jobs.reload();
    sched.reload();
  };
  // 1.2.4: D-1 / D-0 switches. The box is driven by the SAVED state only: after the backend answers (success or
  // refusal) the scheduler status is read again, so the switch never shows a state the backend did not confirm.
  const sw = useAction();
  const remote = isRemote();
  const toggle = async (fl: "d1" | "d0", on: boolean) => {
    if (!on && fl === "d0" && !window.confirm(t("sch.d0.confirm_on"))) return;
    await sw.run(() => put(`/api/schedules/${fl}`, { enabled: !on }), t(on ? "sch.saved_off" : "sch.saved_on"));
    sched.reload();
  };
  const s = sched.data;
  // one raw job row with its detail line (also used for the rows inside an expanded group)
  const jobRow = (j: any, nested: boolean) => (
    <Fragment key={j.id}>
      <tr data-testid={`job-row-${j.id}`} className={nested ? "job-nested" : undefined} onClick={() => setOpen(open === j.id ? null : j.id)}>
        <td className="small nowrap" style={nested ? { paddingLeft: 28 } : undefined}>{fmtTime(j.created_at)}</td><td>{t(`job.${j.job_type}`)}</td><td>{t(`job.trigger.${j.trigger}`)}</td>
        <td className="small nowrap">{fmtTime(j.scheduled_for)}</td><td><Pill status={j.status} />{["bad", "warn"].includes(jobOutcome(j)) && j.status === "SUCCEEDED" && <span className={`pill ${jobOutcome(j)}`}>{t(`job.outcome.${jobOutcome(j)}`)}</span>}{j.stale && <span className="pill warn">{t("job.outcome.unknown")}</span>}</td>
        <td className="small">{t(`stage.${j.stage ?? "QUEUED"}`)}</td><td className="small nowrap">{j.elapsed_seconds != null ? fmtDuration(j.elapsed_seconds) : ""}</td><td className="num">{j.attempt}/{j.max_attempts}</td>
        <td className="small reason"><Code code={j.reason_code} /></td><td className="small nowrap">{fmtTime(j.next_attempt_at)}</td>
      </tr>
      {open === j.id && (
        <tr id={`job-${j.id}`}><td colSpan={10}>
          <div className="small mono">{j.id} · {j.idempotency_key}</div>
          {j.error && <div className="alert bad small">{fmtDatesInText(j.error)}</div>}
          {j.stage_history?.length > 0 && (<>
            <div className="small"><b>{t("job.stage_history")}</b></div>
            <ol className="stages small">
              {j.stage_history.map((h: any, i: number) => <li key={i}><b>{t(`stage.${h.stage}`)}</b> · {fmtTime(h.at)}{h.message ? ` · ${fmtDatesInText(h.message)}` : ""}</li>)}
            </ol>
          </>)}
          {j.result && <pre className="pre">{fmtDatesInText(JSON.stringify(j.result, null, 2))}</pre>}
        </td></tr>
      )}
    </Fragment>
  );
  return (
    <div className="stack">
      <PageHeader icon="jobs" title={t("nav.jobs")} desc={t("page.jobs.desc")} />
      <ErrorBox error={act.error || jobs.error} />
      <OkBox text={act.ok} />
      <Card icon="schedules" title={t("job.scheduler")} actions={<button onClick={tick} disabled={act.busy}><Icon name="refresh" />{t("job.evaluate")}</button>}>
        {s && (
          <p>
            {s.running ? <Pill status="RUNNING" label={t("job.sched_running")} /> : <Pill status="FAILED" label={t("job.sched_stopped")} />}{" "}
            <span className="small">{t("job.last_tick")}: {fmtTime(s.heartbeat?.at)}</span>
          </p>
        )}
        {s && (
          <div className="small flowlist" data-testid="jobs-flows">
            <b>{t("job.flows")}</b>
            {([["d1_enabled", "D1_SYNC", s.config.d1_signal_poll_start, "d1"], ["d0_enabled", "D0_SYNC", s.config.d0_times.join(", "), "d0"],
               ["train_enabled", "TRAIN_PUBLISH", s.config.train_time, "train"],
               ...(s.flow_states?.eod ? [["eod_enabled", "EOD_FORECAST_SNAPSHOT", s.config.eod_time, "eod"], ["close_enabled", "ACTUAL_CLOSE", s.config.close_time, "close"]] : [])
              ] as [string, string, string, string][]).map(([k, jt, times, fl]) => {
              // 1.2.3: the backend's EFFECTIVE state (switch + scheduler + readiness), never the switch alone
              const fs = s.flow_states?.[fl];
              const state = fs?.state ?? (s.config[k] ? "ON" : "OFF");
              const why = fs && !fs.readiness?.ready ? fs.readiness.reasons?.[0] : null;
              return (
                <div key={k} data-testid={`jobs-flow-${fl}`}><span className="flow-name">{t(`job.${jt}`)}</span> <Pill status={STATE_PILL[state] ?? "PENDING"} label={t(`sch.state.${state}`)} />
                  {" "}<span className="muted"><Icon name="clock" size={14} /> {times}</span>
                  {why && state !== "OFF" && <span className="small bad-t" title={why.detail ?? undefined} data-testid={`jobs-flow-why-${fl}`}> <Code code={why.code} /></span>}</div>
              );
            })}
            <Link to="/schedules">{t("nav.schedules")} →</Link>
          </div>
        )}
        {s && (
          <div className="small flow-switches" data-testid="jobs-switches">
            <ErrorBox error={sw.error} />
            <OkBox text={sw.ok} />
            {(["d1", "d0"] as const).map((fl) => {
              const fs = s.flow_states?.[fl];
              const on = !!fs?.enabled;
              const canOn = !!fs?.readiness?.ready;
              const why = !on && !canOn ? fs?.readiness?.reasons?.map((x: any) => x.code).join(", ") : "";
              const times = fl === "d1" ? s.config.d1_signal_poll_start : s.config.d0_times.join(", ");
              return (
                <label key={fl} className="flow-switch" title={remote ? t("job.switch_remote") : why || undefined}>
                  <input type="checkbox" role="switch" data-testid={`jobs-switch-${fl}`} checked={on}
                    disabled={remote || sw.busy || !fs || (!on && !canOn)} onChange={() => toggle(fl, on)} />
                  <b>{t(`job.switch.${fl}`)}</b>
                  <span className={`pill ${on ? "ok" : "muted"}`}>{on ? t("job.switch_on") : t("job.switch_off")}</span>
                  <span className="muted"><Icon name="clock" size={14} /> {times} (Asia/Ho_Chi_Minh)</span>
                  {remote && <span className="muted">· {t("job.switch_remote")}</span>}
                  {why && <span className="bad-t" data-testid={`jobs-switch-why-${fl}`}> · {why}</span>}
                </label>
              );
            })}
          </div>
        )}
        <p className="small muted">{t("job.offline_note")} <Term id="idempotency" /> <Term id="retry" /></p>
        <div className="row wrap">
          {TYPES.map((jt) => <button key={jt} className="prod" title={t("common.prod_action")} onClick={() => run(jt)} disabled={act.busy}><Icon name="run" />{t("job.run_now")}: {t(`job.${jt}`)}</button>)}
        </div>
      </Card>
      <HeavyWorkCard />
      <TrainWeekCard />
      <WeeklyModelsCard />
      <SpikeEstimateCard />
      <SpikeCoverageCard />
      <SpikeRunCard />

      <Card icon="jobs" title={t("job.list")}>
        <FilterBar active={[type, status].filter(Boolean).length} onClear={() => { setType(""); setStatus(""); }}
          extra={<button className="small" onClick={jobs.reload} disabled={jobs.loading}><Icon name="refresh" size={14} />{t("common.refresh")}</button>}>
          <Field label={t("job.type")}>
            <select value={type} onChange={(e) => setType(e.target.value)} aria-label={t("job.type")}>
              <option value="">{t("common.all")}</option>
              {ALL_TYPES.map((x) => <option key={x} value={x}>{t(`job.${x}`)}</option>)}
            </select>
          </Field>
          <Field label={t("common.status")}>
            <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label={t("common.status")}>
              <option value="">{t("common.all")}</option>
              {["SUCCEEDED", "FAILED", "RUNNING", "RETRY_WAIT", "SKIPPED", "PENDING"].map((x) => <option key={x} value={x}>{t(`status.${x}`)}</option>)}
            </select>
          </Field>
          <div className="field" data-testid="jobs-view">
            <span className="field-l">{t("jobsgrp.view")}</span>
            <div className="chips" title={status ? t("jobsgrp.view_off") : undefined}>
              <button type="button" className={`chip${view ? " on" : ""}`} aria-pressed={view} disabled={!!status} onClick={() => setFailuresOnly(true)}>{t("jobsgrp.failures")}</button>
              <button type="button" className={`chip${!view ? " on" : ""}`} aria-pressed={!view} disabled={!!status} onClick={() => setFailuresOnly(false)}>{t("jobsgrp.all")}</button>
            </div>
          </div>
        </FilterBar>
        {view && hiddenRows > 0 && (
          <p className="small muted" data-testid="jobs-hidden">{t("jobsgrp.hidden").replace("{n}", String(hiddenRows))} <button type="button" className="small" onClick={() => setFailuresOnly(false)}>{t("jobsgrp.show_all")}</button></p>
        )}
        {jobs.loading ? <Loading /> : !jobs.data?.length ? <Empty text={t("common.none")} hint={type || status ? t("fc.no_results_filter") : undefined} /> : !shown.length ? <Empty text={t("jobsgrp.none_failed")} /> : (
          <div className="scroll">
            <table className="tbl click">
              <thead><tr><th>{t("common.created")}</th><th>{t("job.type")}</th><th>{t("job.trigger")}</th><th>{t("job.scheduled_for")}</th><th>{t("common.status")}</th><th>{t("job.stage")}</th><th>{t("job.elapsed")}</th><th>{t("job.attempt")}</th><th>{t("job.reason")}</th><th>{t("job.next_attempt")}</th></tr></thead>
              <tbody>
                {shown.map((g) => {
                  if (g.count === 1) return jobRow(g.rows[0], false);
                  const j = g.rows[0];
                  const isOpen = expanded.has(g.key);
                  return (
                    <Fragment key={g.key}>
                      <tr data-testid="job-group" aria-expanded={isOpen} title={t(isOpen ? "jobsgrp.collapse" : "jobsgrp.expand")} onClick={() => toggleGroup(g.key)}>
                        <td className="small nowrap">{isOpen ? "▾" : "▸"} {t("jobsgrp.range").replace("{a}", fmtTime(g.earliest)).replace("{b}", fmtTime(g.latest))}</td>
                        <td>{t(`job.${j.job_type}`)} <span className="badge" data-testid="job-group-count">{t("jobsgrp.times").replace("{n}", String(g.count))}</span></td>
                        <td></td><td></td>
                        <td><Pill status={j.status} />{["bad", "warn"].includes(jobOutcome(j)) && j.status === "SUCCEEDED" && <span className={`pill ${jobOutcome(j)}`}>{t(`job.outcome.${jobOutcome(j)}`)}</span>}{j.stale && <span className="pill warn">{t("job.outcome.unknown")}</span>}</td>
                        <td></td><td></td><td></td>
                        <td className="small reason"><Code code={j.reason_code} /></td><td></td>
                      </tr>
                      {isOpen && g.rows.map((x: any) => jobRow(x, true))}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
