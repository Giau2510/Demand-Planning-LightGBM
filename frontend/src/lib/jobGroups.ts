// 1.4.16 (lot H): pure helpers of the Jobs page list - collapse repeated rows and "failures only" filter.
// Display only: nothing here reads or writes data; the rows are the ones `GET /api/jobs` already returned.

export type JobRow = {
  id: string; job_type: string; status: string; reason_code?: string | null; created_at?: string | null;
  stale?: boolean; result?: any;
};
export type JobGroup = { key: string; rows: JobRow[]; count: number; latest: string | null; earliest: string | null };

/** Rows still in progress (or waiting for a retry): never hidden by the filter and never collapsed. */
export const ACTIVE_STATUSES = ["RUNNING", "PENDING", "RETRY_WAIT"];
export const isActiveJob = (j: JobRow) => ACTIVE_STATUSES.includes(j.status);

/**
 * Failure-like rows: status FAILED, a SUCCEEDED job whose own result says FAILED / REJECTED (same reading as `jobOutcome`
 * in components/ui.tsx: "bad" / "warn"), or a row marked stale (state unknown). The real job_runs statuses are PENDING,
 * RUNNING, RETRY_WAIT, SUCCEEDED, FAILED, SKIPPED (INTERRUPTED is a reason / stage, CANCELLED is not a job status).
 */
export function isFailureLike(j: JobRow): boolean {
  if (j.status === "FAILED" || j.stale) return true;
  const r = j.result?.result?.status;
  return j.status === "SUCCEEDED" && (r === "FAILED" || r === "REJECTED");
}

/** Rows are merged only when adjacent AND equal in (job_type, status, reason_code) and in the failure reading; active rows stay single. */
const sameKind = (a: JobRow, b: JobRow) =>
  !isActiveJob(a) && !isActiveJob(b) && a.job_type === b.job_type && a.status === b.status &&
  (a.reason_code ?? "") === (b.reason_code ?? "") && isFailureLike(a) === isFailureLike(b) &&
  (a.result?.result?.status ?? "") === (b.result?.result?.status ?? "") && !!a.stale === !!b.stale;

const ms = (s: string | null | undefined) => { const n = s ? Date.parse(s) : NaN; return Number.isNaN(n) ? null : n; };

/** Collapses ADJACENT rows (in the order given) of the same kind; a group of one is a normal row. */
export function groupJobs(rows: JobRow[]): JobGroup[] {
  const out: JobGroup[] = [];
  if (!Array.isArray(rows)) return out;     // an unexpected answer shape shows an empty list, never a crash
  for (const r of rows) {
    const last = out[out.length - 1];
    if (last && sameKind(last.rows[0], r)) last.rows.push(r);
    else out.push({ key: r.id, rows: [r], count: 0, latest: null, earliest: null });
  }
  for (const g of out) {
    g.count = g.rows.length;
    const times = g.rows.map((x) => x.created_at ?? null).filter((x): x is string => !!x && ms(x) != null);
    times.sort((a, b) => ms(a)! - ms(b)!);
    g.earliest = times[0] ?? null;
    g.latest = times[times.length - 1] ?? null;
  }
  return out;
}

/**
 * "Failures only": keeps groups that are failure-like or active (a running job is never hidden), plus the group that holds
 * `keepId` (a deep link ?job=<id> must stay visible). `hiddenRows` counts the raw rows left out.
 */
export function filterGroups(groups: JobGroup[], failuresOnly: boolean, keepId?: string | null): { shown: JobGroup[]; hiddenRows: number } {
  if (!failuresOnly) return { shown: groups, hiddenRows: 0 };
  const shown: JobGroup[] = [];
  let hiddenRows = 0;
  for (const g of groups) {
    const r = g.rows[0];
    if (isActiveJob(r) || isFailureLike(r) || (keepId && g.rows.some((x) => x.id === keepId))) shown.push(g);
    else hiddenRows += g.count;
  }
  return { shown, hiddenRows };
}
