// 1.4.16 texts of lot J (warning about the age of the LightGBM models, GET /api/model-age-status, inside the card "Mô hình
// học theo tuần"); merged into DICT by i18n.tsx.
export const DICT_1416_G: Record<string, [string, string]> = {
  "modage.no_model": [
    "Cảnh báo: thiếu mô hình LightGBM ({m}) của tuần này (mốc {o}) và của cả các tuần cũ hơn được phép dùng (tới mốc {a}). Lượt dự báo SEL2 hôm nay đã hoặc sẽ lỗi SEL2_NO_MODEL; file Excel theo quy tắc khi lần chạy lỗi (số của lần chạy thành công gần nhất trong 3 ngày, không có thì Avg). Cần chạy học tuần (thẻ \"Học bù / học tuần mô hình\") hoặc báo kỹ thuật.",
    "Warning: the LightGBM models ({m}) of this week (origin {o}) and of every older week allowed (back to origin {a}) are missing. Today's SEL2 forecast run failed or will fail with SEL2_NO_MODEL; the Excel follows the failed-run rule (numbers of the latest successful run within 3 days, else Avg). Run the weekly training (card \"Catch-up / weekly model training\") or ask the technician.",
  ],
  "modage.prev_week": [
    "Mô hình tuần này (mốc {o}) chưa học xong cho {m}: dự báo hôm nay dùng mô hình học cũ hơn (mốc {u}) và có gắn MODEL_PREV_WEEK. Nếu học tuần xong trước hạn chót làm mới dự báo, lịch chạy lại dự báo một lần với mô hình mới.",
    "This week's models (origin {o}) are not trained yet for {m}: today's forecast uses older models (origin {u}) and is flagged MODEL_PREV_WEEK. If the weekly training finishes before the forecast refresh deadline, the schedule runs the forecast once more with the new models.",
  ],
  "modage.limit": [
    "Tuổi tối đa của mô hình được dùng: {n} ngày (cài đặt sel2_pipeline.model_max_age_days).",
    "Maximum age of a usable model: {n} days (setting sel2_pipeline.model_max_age_days).",
  ],
};
