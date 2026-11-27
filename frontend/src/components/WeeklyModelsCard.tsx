import { useState } from "react";
import { get } from "../api";
import { useI18n } from "../i18n";
import { Card, ErrorBox, Loading, Pill, fmtDate, fmtDuration, fmtNum, fmtTime, useAsync } from "./ui";
import { Icon } from "./icons";
import { useTr } from "./guardedShared";
import ModelAgeWarning from "./ModelAgeWarning";

// 1.4.16 (lot A): card "Mô hình học theo tuần" of the page "Job & Scheduler": per weekly origin, whether the 3 LightGBM models are
// trained (GET /api/training/weekly-models, read only), how each was trained and which days of the origin's own week (origin .. origin + 6)
// had to use the previous week's models because this origin's models were not ready.

type ModelStatus = "SUCCEEDED" | "FAILED" | "RUNNING" | "MISSING";
type State = "COMPLETE" | "MISSING" | "FAILED" | "RUNNING";
interface ModelRow {
  model: string; status: ModelStatus; finished_at: string | null; created_at?: string | null; train_seconds: number | null; peak_ram_mb: number | null;
  data_as_of: string | null; source: string | null; attempts: number; possibly_stale: boolean;
}
interface Origin { origin: string; state: State; complete: boolean; models: ModelRow[]; sources: string[]; days_using_prev_week: string[] }
interface WeeklyResponse {
  today: string; scope: { scope_key: string; data_source: string; label: string } | null; data_as_of: string | null;
  latest: { origin: string; state: State; complete: boolean } | null; origins: Origin[]; notes: string[];
}

// the tone of a Pill: a missing model / origin is a warning, not a neutral grey
const PILL: Record<string, string> = { SUCCEEDED: "SUCCEEDED", COMPLETE: "COMPLETE", FAILED: "FAILED", RUNNING: "RUNNING", MISSING: "INSUFFICIENT" };

function ModelCell({ m }: { m: ModelRow }) {
  const { t } = useI18n();
  return (
    <td data-testid={`wk-model-${m.model}`}>
      <Pill status={PILL[m.status]} label={t(`wk.status.${m.status}`)} />
      {m.status !== "MISSING" && (
        <div className="small muted">
          {m.status === "RUNNING"
            ? <>{t("wk.started").replace("{t}", fmtTime(m.created_at))}</>
            : <>{t("wk.finished").replace("{t}", fmtTime(m.finished_at))}{m.train_seconds != null && <> · {fmtDuration(m.train_seconds)}</>}</>}
          {m.peak_ram_mb != null && <> · {t("wk.ram").replace("{n}", fmtNum(m.peak_ram_mb))}</>}
          {m.attempts > 1 && <> · {t("wk.attempts").replace("{n}", String(m.attempts))}</>}
          {m.possibly_stale && <> · <span className="bad-t">{t("wk.stale")}</span></>}
        </div>
      )}
    </td>
  );
}

export default function WeeklyModelsCard() {
  const { t } = useI18n();
  const tr = useTr();
  const data = useAsync(() => get<WeeklyResponse>("/api/training/weekly-models"), []);
  // an unexpected payload (missing arrays) renders nothing instead of throwing: a card must never blank the page
  const raw = data.data;
  const d = raw && Array.isArray(raw.origins) && Array.isArray(raw.notes) && raw.origins.every((o) => o && Array.isArray(o.models) && Array.isArray(o.sources) && Array.isArray(o.days_using_prev_week)) ? raw : null;
  const models = d?.origins[0]?.models.map((m) => m.model) ?? [];
  const noteText = (n: string) => { const [code, num] = n.split(":"); return tr("wk.note", code).replace("{n}", num ?? ""); };
  const [ageKey, setAgeKey] = useState(0);        // 1.4.16 lot J: the refresh button also re-reads the model-age line

  return (
    <Card icon="model" title={t("wk.title")} actions={<button onClick={() => { setAgeKey((k) => k + 1); void data.reload(); }} disabled={data.loading} data-testid="wk-reload"><Icon name="refresh" />{t("wk.refresh")}</button>}>
      <div className="stack">
        <p className="small muted">{t("wk.intro")}</p>
        <ModelAgeWarning reloadKey={ageKey} />
        {data.error ? <ErrorBox error={data.error} /> : !d ? (data.loading ? <Loading /> : null) : (
          <>
            {d.latest
              ? <div className={`alert ${d.latest.complete ? "ok" : "warn"}`} data-testid="wk-answer"><b>{t(d.latest.complete ? "wk.answer.complete" : "wk.answer.incomplete").replace("{d}", fmtDate(d.latest.origin)).replace("{s}", t(`wk.state.${d.latest.state}`))}</b></div>
              : <div className="alert info" data-testid="wk-answer"><b>{t(d.scope ? "wk.answer.none" : "wk.no_scope")}</b></div>}
            {d.scope && <div className="small muted" data-testid="wk-context">{t("wk.context").replace("{s}", d.scope.label).replace("{t}", fmtDate(d.today)).replace("{a}", fmtDate(d.data_as_of))}</div>}
            {d.notes.filter((n) => n !== "NO_ACTIVE_SCOPE").map((n) => <div key={n} className="alert info small" data-testid="wk-note">{noteText(n)}</div>)}
            {d.origins.length > 0 && (
              <div className="scroll">
                <table className="tbl small" data-testid="wk-table">
                  <thead>
                    <tr><th>{t("wk.col.origin")}</th><th>{t("wk.col.state")}</th>{models.map((m) => <th key={m}>{m}</th>)}<th>{t("wk.col.source")}</th><th>{t("wk.col.prev")}</th></tr>
                  </thead>
                  <tbody>
                    {d.origins.map((o) => (
                      <tr key={o.origin} data-testid="wk-row" data-origin={o.origin}>
                        <td className="nowrap">{fmtDate(o.origin)}</td>
                        <td data-testid="wk-state"><Pill status={PILL[o.state]} label={t(`wk.state.${o.state}`)} /></td>
                        {o.models.map((m) => <ModelCell key={m.model} m={m} />)}
                        <td data-testid="wk-source">{o.sources.length ? o.sources.map((s) => tr("wk.source", s)).join(" · ") : "—"}</td>
                        <td data-testid="wk-prev">
                          {o.days_using_prev_week.length ? o.days_using_prev_week.map(fmtDate).join(", ") : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="small muted" data-testid="wk-prev-help">{t("wk.prev_help")}</p>
          </>
        )}
      </div>
    </Card>
  );
}
