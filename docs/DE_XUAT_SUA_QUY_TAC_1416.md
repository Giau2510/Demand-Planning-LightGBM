# Đề xuất sửa quy tắc cho bản 1.4.16 (CHƯA áp dụng; chờ chủ dự án duyệt)

Tệp này chỉ chứa ĐỀ XUẤT dưới dạng diff. Không có tệp quy tắc nào (`CLAUDE.md`, `AGENTS.md`) đã bị sửa. Tác giả: coder, 25/11/2026
tối, theo task 1416-DOC. Chủ dự án duyệt thì orchestrator mới áp dụng; không duyệt thì bỏ tệp này.

## Lý do

Bản 1.4.16 thêm hai API GHI việc nặng trên ứng dụng: `POST /api/training/week/run` (bắt đầu một việc học `CANDIDATE_TRAIN`) và
`POST /api/spike-lines/run` (bắt đầu một việc `SPIKE_LINES`). Cùng loại với các API ghi đã có trong quy tắc "Agent KHÔNG gọi API
ghi cài đặt / dữ liệu trên ứng dụng hoặc CSDL thật", nên nên thêm vào danh sách đó. Hai API xem trước tương ứng
(`/api/training/week/preview`, `/api/spike-lines/run/preview`) không ghi gì (xem trước SPIKE_LINES chỉ gọi BigQuery chạy thử khi
được yêu cầu), không cần cấm.

## (i) CLAUDE.md lõi, mục "Claude Code và quy trình [§3, §4]" (dòng 41 của `D:\Buymed\Lightgbm AI\CLAUDE.md`)

Ngữ cảnh diff là đúng câu chữ hiện có của dòng đó.

```diff
@@ -40,2 +40,2 @@
 * `.claude/settings.json` chặn sửa dữ liệu thật / bản sao lưu / cấu hình lưu trữ và đọc credential Google bằng công cụ tệp; không chặn lệnh shell: `AGENTS.md` mục 4 vẫn áp dụng.
-* Agent KHÔNG gọi API ghi cài đặt / dữ liệu trên ứng dụng hoặc CSDL thật: `POST /api/settings-advanced/{apply,undo}`, `POST /api/settings-import/{apply,undo}` (và CLI `settings-import --apply`), `POST /api/held-lines/release`, `POST /api/open-hours-reread`, `POST /api/sync-rollback`, `POST /api/presets/{name}/apply`. Chạy thử trên CSDL giả, tách biệt hồ sơ và cổng thì được.
+* Agent KHÔNG gọi API ghi cài đặt / dữ liệu trên ứng dụng hoặc CSDL thật: `POST /api/settings-advanced/{apply,undo}`, `POST /api/settings-import/{apply,undo}` (và CLI `settings-import --apply`), `POST /api/held-lines/release`, `POST /api/open-hours-reread`, `POST /api/sync-rollback`, `POST /api/presets/{name}/apply`, `POST /api/training/week/run`, `POST /api/spike-lines/run`. Chạy thử trên CSDL giả, tách biệt hồ sơ và cổng thì được.
```

Ghi chú: cùng danh sách còn xuất hiện ở `docs/CAI-DAT-NANG-CAO.md` mục 12 (trong cây công việc 1.4.16). Nếu duyệt, nên thêm hai API
đó vào cả chỗ ấy cho khớp (không nằm trong phạm vi task này; chưa sửa).

## (ii) AGENTS.md mục 1, bảng tài liệu: thêm hàng `docs/NUT-MOI-1416.md`

Diff dưới đây dựa trên `AGENTS.md` trong cây công việc `worktrees\ban-1414-keeplist` (tệp sẽ được đóng gói; ở đó bảng đã có hàng
`docs/CAI-DAT-NANG-CAO.md`). Bản `AGENTS.md` ở thư mục gốc `D:\Buymed\Lightgbm AI` có bố cục tài liệu khác (không có hàng
CAI-DAT-NANG-CAO): chưa kiểm cách đồng bộ hai bản; nếu cần thêm ở bản gốc thì dùng cùng hàng mới, đặt sau hàng
"Forecast & actual history".

```diff
@@ -35,4 +35,5 @@
 | Web UI design system (tokens, icons, components) | [docs/02_kien_truc_du_lieu/UI-DESIGN-SYSTEM.md](docs/02_kien_truc_du_lieu/UI-DESIGN-SYSTEM.md) |
 | Forecast & actual history (D+1 storage, session choice, actual status, KPI) | [docs/02_kien_truc_du_lieu/LICH-SU-FORECAST.md](docs/02_kien_truc_du_lieu/LICH-SU-FORECAST.md) |
 | Advanced settings and guarded write buttons (1.4.15, user guide) | [docs/CAI-DAT-NANG-CAO.md](docs/CAI-DAT-NANG-CAO.md) |
+| New buttons and cards of 1.4.16: catch-up training, SPIKE_LINES run, heavy-work card, BigQuery Save confirmation (user guide) | [docs/NUT-MOI-1416.md](docs/NUT-MOI-1416.md) |
 | Version history | [CHANGELOG.md](CHANGELOG.md) |
```

Trạng thái: CHƯA áp dụng; chờ chủ dự án duyệt.
