import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DICT, I18nProvider } from "./i18n";
import Jobs from "./pages/Jobs";
import { filterGroups, groupJobs, isFailureLike, type JobRow } from "./lib/jobGroups";

// 1.4.16 (lot H): Jobs page - repeated rows collapse into one "x N times" row; "failures only" is the default view.
// Display only. Backend mocked (unit, fake fetch, no network); the page keeps using the endpoint it already used.
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const wrap = (el: React.ReactNode, at = "/jobs") => <I18nProvider><MemoryRouter initialEntries={[at]}>{el}</MemoryRouter></I18nProvider>;
beforeEach(() => { localStorage.clear(); window.confirm = vi.fn(() => true); document.getElementById("df-remote-banner")?.remove(); });

const row = (id: string, job_type: string, status: string, reason_code: string | null, minute: number, extra: Record<string, any> = {}): JobRow & Record<string, any> => ({
  id, job_type, status, reason_code, created_at: `2026-11-26T10:${String(59 - minute).padStart(2, "0")}:00Z`, trigger: "SCHEDULED",
  attempt: 1, max_attempts: 1, stage: "DONE", ...extra,
});
// newest first (the order of the API): 1 running, 5 skipped refreshes, a failed training, 2 failed trainings with another reason, 1 success
const ROWS = [
  row("R1", "D1_SYNC", "RUNNING", null, 0, { stage: "STARTED" }),
  ...[1, 2, 3, 4, 5].map((i) => row(`S${i}`, "FORECAST_REFRESH", "SKIPPED", "NOT_READY", i)),
  row("F1", "CANDIDATE_TRAIN", "FAILED", "TRAIN_A", 6),
  row("F2", "CANDIDATE_TRAIN", "FAILED", "TRAIN_B", 7),
  row("F3", "CANDIDATE_TRAIN", "FAILED", "TRAIN_B", 8),
  row("OK1", "D1_SYNC", "SUCCEEDED", null, 9),
];

function backend(rows: unknown[] = ROWS) {
  const urls: string[] = [];
  globalThis.fetch = vi.fn(async (url: any) => {
    const u = String(url);
    urls.push(u);
    if (u.startsWith("/api/scheduler/status")) return json({ running: true, heartbeat: null, config: { d1_enabled: false, d0_enabled: false, train_enabled: false, d1_signal_poll_start: "03:00", d0_times: ["08:00"], train_time: "09:00" }, flow_states: {} });
    if (u.startsWith("/api/jobs")) return json(rows);
    return json({ code: "TEST_UNAVAILABLE" }, 503);
  }) as any;
  return urls;
}
const open = async (at = "/jobs") => { await act(async () => { render(wrap(<Jobs />, at)); }); await screen.findByTestId("jobs-view"); await screen.findByTestId("job-row-F1"); };
const times = (n: number) => DICT["jobsgrp.times"][0].replace("{n}", String(n));
const press = async (name: string) => { await act(async () => { fireEvent.click(screen.getByRole("button", { name })); }); };

describe("1.4.16 jobGroups helper", () => {
  it("merges only ADJACENT rows of the same (job_type, status, reason_code); a single row stays a group of one", () => {
    const g = groupJobs(ROWS);
    expect(g.map((x) => x.rows.map((r) => r.id).join("+"))).toEqual(["R1", "S1+S2+S3+S4+S5", "F1", "F2+F3", "OK1"]);
    expect(g[1].count).toBe(5);
    expect(g[0].count).toBe(1);
    // the same kind separated by another row is NOT merged
    const split = groupJobs([row("A", "D0_SYNC", "SKIPPED", "X", 0), row("B", "D1_SYNC", "SUCCEEDED", null, 1), row("C", "D0_SYNC", "SKIPPED", "X", 2)]);
    expect(split.length).toBe(3);
  });

  it("different reasons (or different statuses) are never merged, active rows are never merged", () => {
    expect(groupJobs([row("A", "CANDIDATE_TRAIN", "FAILED", "R1", 0), row("B", "CANDIDATE_TRAIN", "FAILED", "R2", 1)]).length).toBe(2);
    expect(groupJobs([row("A", "CANDIDATE_TRAIN", "FAILED", "R1", 0), row("B", "CANDIDATE_TRAIN", "SKIPPED", "R1", 1)]).length).toBe(2);
    expect(groupJobs([row("A", "D1_SYNC", "RUNNING", null, 0), row("B", "D1_SYNC", "RUNNING", null, 1)]).length).toBe(2);
    expect(groupJobs([row("A", "D1_SYNC", "RETRY_WAIT", "X", 0), row("B", "D1_SYNC", "RETRY_WAIT", "X", 1)]).length).toBe(2);
    // a SUCCEEDED job whose own result says FAILED is not merged with plain successes
    const bad = row("B", "FORECAST_REFRESH", "SUCCEEDED", null, 1, { result: { result: { status: "FAILED" } } });
    expect(groupJobs([row("A", "FORECAST_REFRESH", "SUCCEEDED", null, 0), bad]).length).toBe(2);
  });

  it("group first / last time: earliest and latest created_at", () => {
    const g = groupJobs(ROWS)[1];
    expect(g.latest).toBe(ROWS[1].created_at);
    expect(g.earliest).toBe(ROWS[5].created_at);
  });

  it("failure-like = FAILED, stale, or a SUCCEEDED job with a FAILED / REJECTED result; SKIPPED and plain SUCCEEDED are not", () => {
    expect(isFailureLike(row("a", "X", "FAILED", null, 0))).toBe(true);
    expect(isFailureLike(row("a", "X", "SUCCEEDED", null, 0, { stale: true }))).toBe(true);
    expect(isFailureLike(row("a", "X", "SUCCEEDED", null, 0, { result: { result: { status: "REJECTED" } } }))).toBe(true);
    expect(isFailureLike(row("a", "X", "SKIPPED", null, 0))).toBe(false);
    expect(isFailureLike(row("a", "X", "SUCCEEDED", null, 0))).toBe(false);
  });

  it("filter: failures + active rows stay, hidden raw rows are counted, 'all' hides nothing, keepId keeps its group", () => {
    const f = filterGroups(groupJobs(ROWS), true);
    expect(f.shown.map((g) => g.rows[0].id)).toEqual(["R1", "F1", "F2"]);
    expect(f.hiddenRows).toBe(6);
    expect(filterGroups(groupJobs(ROWS), false)).toEqual({ shown: groupJobs(ROWS), hiddenRows: 0 });
    expect(filterGroups(groupJobs(ROWS), true, "S3").shown.map((g) => g.rows[0].id)).toEqual(["R1", "S1", "F1", "F2"]);
  });
});

describe("1.4.16 Jobs page list", () => {
  it("opens on 'failures only': failed rows and the running row are shown, skipped / succeeded rows hidden, with the count line", async () => {
    backend();
    await open();
    expect(screen.getByTestId("job-row-R1")).toBeTruthy();                              // a running job is never hidden
    expect(screen.getByTestId("job-row-F1")).toBeTruthy();
    expect(screen.queryByTestId("job-row-S1")).toBeNull();
    expect(screen.queryByTestId("job-row-OK1")).toBeNull();
    expect(screen.getByRole("button", { name: DICT["jobsgrp.failures"][0] }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByTestId("jobs-hidden").textContent).toContain(DICT["jobsgrp.hidden"][0].replace("{n}", "6"));
  });

  it("repeated failures with the same reason are one row 'x 2 times'; another reason is a separate row", async () => {
    backend();
    await open();
    const groups = screen.getAllByTestId("job-group");
    expect(groups.length).toBe(1);
    expect(groups[0].textContent).toContain(times(2));
    expect(screen.queryByTestId("job-row-F2")).toBeNull();                              // collapsed: raw rows not listed
    expect(screen.queryByTestId("job-row-F3")).toBeNull();
    expect(screen.getByTestId("job-row-F1")).toBeTruthy();                              // single row, shown normally
  });

  it("a click on a group shows its raw rows, a second click collapses them", async () => {
    backend();
    await open();
    await act(async () => { fireEvent.click(screen.getByTestId("job-group")); });
    expect(screen.getByTestId("job-row-F2")).toBeTruthy();
    expect(screen.getByTestId("job-row-F3")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByTestId("job-group")); });
    expect(screen.queryByTestId("job-row-F2")).toBeNull();
  });

  it("'All' shows everything, still collapsed (x 5 times, x 2 times), expandable; the count line disappears; 'Failures only' goes back", async () => {
    backend();
    await open();
    await press(DICT["jobsgrp.all"][0]);
    const groups = screen.getAllByTestId("job-group");
    expect(groups.length).toBe(2);
    expect(groups[0].textContent).toContain(times(5));
    expect(groups[1].textContent).toContain(times(2));
    expect(screen.getByTestId("job-row-OK1")).toBeTruthy();
    expect(screen.queryByTestId("jobs-hidden")).toBeNull();
    expect(screen.queryByTestId("job-row-S1")).toBeNull();
    await act(async () => { fireEvent.click(groups[0]); });
    for (const i of [1, 2, 3, 4, 5]) expect(screen.getByTestId(`job-row-S${i}`)).toBeTruthy();
    await press(DICT["jobsgrp.failures"][0]);
    expect(screen.queryByTestId("job-row-OK1")).toBeNull();
  });

  it("the link in the count line switches to 'All'", async () => {
    backend();
    await open();
    await press(DICT["jobsgrp.show_all"][0]);
    expect(screen.getByTestId("job-row-OK1")).toBeTruthy();
  });

  it("the choice is not persisted: nothing is stored and a new page opens on failures only", async () => {
    backend();
    await open();
    await press(DICT["jobsgrp.all"][0]);
    expect(JSON.stringify(Object.entries(localStorage))).not.toMatch(/fail|jobsgrp/i);
    cleanup();
    backend();
    await open();
    expect(screen.queryByTestId("job-row-OK1")).toBeNull();
  });

  it("a deep link ?job=<id> to a row inside a hidden / collapsed group keeps that row visible with its detail open", async () => {
    backend();
    await act(async () => { render(wrap(<Jobs />, "/jobs?job=S3")); });
    await screen.findByTestId("job-row-S3");
    expect(screen.getByTestId("job-row-S1")).toBeTruthy();                              // its group is expanded
    expect(document.getElementById("job-S3")).toBeTruthy();                             // and the detail line is open
  });

  it("a group opened only by the deep link still toggles on a header click; closing the open row never collapses its group", async () => {
    backend();
    await act(async () => { render(wrap(<Jobs />, "/jobs?job=S3")); });
    await screen.findByTestId("job-row-S3");
    // closing the open row: the detail goes away, the group stays expanded
    await act(async () => { fireEvent.click(screen.getByTestId("job-row-S3")); });
    expect(document.getElementById("job-S3")).toBeNull();
    expect(screen.getByTestId("job-row-S1")).toBeTruthy();
    expect(screen.getByTestId("job-row-S3")).toBeTruthy();
    // the header click collapses it, a second click opens it again
    const header = screen.getAllByTestId("job-group")[0];
    expect(header.getAttribute("aria-expanded")).toBe("true");
    await act(async () => { fireEvent.click(header); });
    expect(screen.queryByTestId("job-row-S1")).toBeNull();
    expect(screen.getAllByTestId("job-group")[0].getAttribute("aria-expanded")).toBe("false");
    await act(async () => { fireEvent.click(screen.getAllByTestId("job-group")[0]); });
    expect(screen.getByTestId("job-row-S1")).toBeTruthy();
  });

  it("with the deep-linked row's detail still open, a header click collapses the group (the open row does not force it open)", async () => {
    backend();
    await act(async () => { render(wrap(<Jobs />, "/jobs?job=S3")); });
    await screen.findByTestId("job-row-S3");
    expect(document.getElementById("job-S3")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getAllByTestId("job-group")[0]); });
    expect(screen.queryByTestId("job-row-S3")).toBeNull();
    expect(screen.getAllByTestId("job-group")[0].getAttribute("aria-expanded")).toBe("false");
  });

  it("no active row is ever hidden, whatever the number of successes; the list still comes from /api/jobs?...limit=300", async () => {
    const rows = [...Array.from({ length: 30 }, (_, i) => row(`K${i}`, "D0_SYNC", "SUCCEEDED", null, i)), row("P1", "D1_SYNC", "PENDING", null, 31), row("W1", "D1_SYNC", "RETRY_WAIT", "X", 32), row("F1", "D1_SYNC", "FAILED", "Y", 33)];
    const urls = backend(rows);
    await open();
    expect(screen.getByTestId("job-row-P1")).toBeTruthy();
    expect(screen.getByTestId("job-row-W1")).toBeTruthy();
    expect(screen.getByTestId("jobs-hidden").textContent).toContain("30");
    const lists = urls.filter((u) => u.startsWith("/api/jobs?"));
    expect(lists.length).toBeGreaterThan(0);
    expect(lists.every((u) => u.includes("limit=300"))).toBe(true);
  });

  it("nothing failed or running: an explanatory empty state and the count line", async () => {
    backend([row("OK1", "D1_SYNC", "SUCCEEDED", null, 0), row("OK2", "D0_SYNC", "SKIPPED", "Z", 1)]);
    await act(async () => { render(wrap(<Jobs />)); });
    await screen.findByText(DICT["jobsgrp.none_failed"][0]);
    expect(screen.getByTestId("jobs-hidden").textContent).toContain("2");
  });

  it("choosing a status in the filter above wins over the view toggle (the toggle is disabled)", async () => {
    backend();
    await open();
    await act(async () => { fireEvent.change(screen.getByLabelText(DICT["common.status"][0]), { target: { value: "SUCCEEDED" } }); });
    expect((screen.getByRole("button", { name: DICT["jobsgrp.failures"][0] }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("texts: both languages, own prefix jobsgrp.", () => {
    const keys = Object.keys(DICT).filter((x) => x.startsWith("jobsgrp."));
    expect(keys.length).toBeGreaterThan(5);
    for (const k of keys) {
      expect(DICT[k][0].trim().length, k).toBeGreaterThan(0);
      expect(DICT[k][1].trim().length, k).toBeGreaterThan(0);
    }
    expect(DICT["jobsgrp.times"]).toEqual(["× {n} lần", "× {n} times"]);
  });
});
