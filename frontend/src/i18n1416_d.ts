// 1.4.16 texts of lot D (vi, en); merged into DICT by i18n.tsx.
export const DICT_1416_D: Record<string, [string, string]> = {
  // lot F: label of the weekly-training job type (the other job types already have `job.<TYPE>` in i18n.tsx)
  "job.CANDIDATE_TRAIN": ["Học mô hình theo tuần (học tuần / học bù)", "Weekly model training (weekly / catch-up)"],
  // lot E: typed confirmation of the Save on the BigQuery connection page
  "bqc.title": ["Xác nhận lưu cài đặt kết nối BigQuery", "Confirm saving the BigQuery connection settings"],
  "bqc.intro": ["Nút Lưu ghi cả phần cài đặt kết nối BigQuery của máy này. Kiểm tra các trường thay đổi dưới đây trước khi lưu.",
    "Save writes the whole BigQuery connection settings of this PC. Check the changed fields below before saving."],
  "bqc.no_change": ["Không có thay đổi: không có gì để lưu, chưa gửi gì lên máy chủ.", "No changes: nothing to save, nothing was sent to the server."],
  "bqc.col_field": ["Trường", "Field"],
  "bqc.col_current": ["Giá trị hiện tại", "Current value"],
  "bqc.col_new": ["Giá trị sẽ lưu", "Value to be saved"],
  "bqc.prod_off_title": ["Thao tác này TẮT chế độ sản xuất BigQuery", "This action TURNS OFF BigQuery production mode"],
  "bqc.prod_off_why": ["Bản lưu đổi ít nhất một trường kết nối nên máy chủ tự tắt chế độ sản xuất: cấu hình mới phải được kiểm tra lại.",
    "This save changes at least one connection field, so the server switches production mode off: the new configuration must be verified again."],
  "bqc.prod_off_effect": ["Khi chế độ sản xuất BigQuery tắt, các luồng dùng BigQuery báo SOURCE_NOT_READY và không chạy thật: đồng bộ D-1 (kể cả nạp lại và xem trước nạp lại lịch sử), đồng bộ D-0, làm mới dự báo hằng ngày và học mô hình (khi nguồn dữ liệu đang dùng là BigQuery). Nguồn dữ liệu đang dùng được giữ nguyên.",
    "While BigQuery production mode is off, the flows that use BigQuery report SOURCE_NOT_READY and do no real work: D-1 sync (including the history backfill and its preview), D-0 sync, the daily forecast refresh and model training (when the active data source is BigQuery). The active data source is kept."],
  "bqc.prod_off_fix": ["Muốn bật lại: chạy \"Kiểm tra dữ liệu toàn kỳ\" cho cấu hình mới rồi bấm \"Kích hoạt chế độ sản xuất\".",
    "To turn it on again: run \"Validate full period\" for the new configuration, then press \"Enable production mode\"."],
  "bqc.no_login": ["Ứng dụng không có đăng nhập: ai có đường dẫn (link) vào được trang này đều bấm được nút này. Chỉ xác nhận khi chính bạn muốn lưu.",
    "The app has no sign-in: anyone who has the link can press this button. Confirm only if you really want to save."],
  "bqc.type_label": ["Gõ đúng cụm sau để xác nhận", "Type this text to confirm"],
  "bqc.confirm": ["Xác nhận lưu", "Confirm save"],
};
