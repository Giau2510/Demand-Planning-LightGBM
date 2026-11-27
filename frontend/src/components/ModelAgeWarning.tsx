import { get } from "../api";
import { useI18n } from "../i18n";
import { fmtDate, useAsync } from "./ui";

// 1.4.16 (lot J): read-only line inside the card "Mô hình học theo tuần" (GET /api/model-age-status). A warning when a LightGBM
// model has no usable training (this week's and every older one allowed by sel2_pipeline.model_max_age_days missing: SEL2_NO_MODEL),
// an info line when only this week's is missing (older models used, MODEL_PREV_WEEK). Nothing while loading, when everything is
// fine, not applicable (SEL2 off, no BigQuery scope) or the request fails: the card itself shows its own errors.

interface ModelAge { model: string; this_week: boolean; used_origin: string | null; age_days: number | null; flag: string | null }
interface ModelAgeResponse {
  applicable: boolean; status: "OK" | "PREV_WEEK" | "NO_MODEL" | "NOT_APPLICABLE"; origin?: string; max_age_days?: number;
  oldest_allowed?: string; oldest_used_origin?: string | null; models: ModelAge[]; missing_models?: string[];
}

export default function ModelAgeWarning({ reloadKey = 0 }: { reloadKey?: number }) {
  const { t } = useI18n();
  const data = useAsync(() => get<ModelAgeResponse>("/api/model-age-status"), [reloadKey]);
  const d = data.data;
  if (data.error || !d || !d.applicable || d.status === "OK" || d.status === "NOT_APPLICABLE") return null;
  if (d.status !== "NO_MODEL" && d.status !== "PREV_WEEK") return null;   // an unexpected payload shows nothing
  const limit = t("modage.limit").replace("{n}", String(d.max_age_days ?? ""));
  if (d.status === "NO_MODEL") {
    return (
      <div className="alert warn" data-testid="modage-warning">
        <b>{t("modage.no_model").replace("{m}", (d.missing_models ?? []).join(", ")).replace("{o}", fmtDate(d.origin)).replace("{a}", fmtDate(d.oldest_allowed))}</b>
        <div className="small">{limit}</div>
      </div>
    );
  }
  const older = (d.models ?? []).filter((m) => !m.this_week).map((m) => m.model);
  return (
    <div className="alert info small" data-testid="modage-info">
      {t("modage.prev_week").replace("{m}", older.join(", ")).replace("{o}", fmtDate(d.origin)).replace("{u}", fmtDate(d.oldest_used_origin ?? null))}
      <div>{limit}</div>
    </div>
  );
}
