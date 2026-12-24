# Scheduler (chạy trong backend trên máy Windows)

Scheduler là một luồng bên trong tiến trình backend, kiểm tra lịch mỗi 30 giây (`DF_TICK_SECONDS`). Không có scheduler
hay worker trên cloud. **Máy tắt hoặc ứng dụng không chạy thì không job nào chạy** — nên bật tự khởi động khi đăng nhập:
`scripts\register-autostart.ps1` (gỡ: `scripts\unregister-autostart.ps1`).

Mọi giờ là giờ Việt Nam (`Asia/Ho_Chi_Minh`, UTC+7). Từ 1.1.8 cấu hình tại trang **Lịch chạy dữ liệu** (menu Quản trị,
`/schedules`): mỗi luồng một thẻ riêng, **công tắc riêng**, giờ chạy, trạng thái sẵn sàng, lần chạy gần nhất/tiếp theo và
nhật ký riêng. Không còn công tắc chung cho mọi job.

| Job (luồng, công tắc) | Mặc định | Áp dụng cho |
|---|---|---|
| `D0_SYNC` — D-0, ngày hiện tại (`schedule.d0_enabled`, mặc định **TẮT**) | 08:00, 10:00, 12:00, 14:00, 16:00, 18:00 | DEMO (mô phỏng, gắn nhãn DEMO), BIGQUERY. MANUAL_IMPORT: *bị bỏ qua* (dữ liệu tĩnh) |
| `D1_SYNC` — D-1, ngày đã đóng (`schedule.d1_enabled`, mặc định **TẮT**) | chờ tín hiệu từ 01:00, kiểm tra mỗi 30 phút; giờ dự phòng 06:00 | chỉ BIGQUERY |
| `TRAIN_PUBLISH` — huấn luyện hằng ngày (`schedule.train_enabled`, giữ trạng thái công tắc chung cũ) | 07:00 | mọi nguồn; với BIGQUERY chỉ chạy sau khi D-1 hôm nay thành công (theo lịch hoặc chạy tay, 1.2.1) |
| `EOD_FORECAST_SNAPSHOT` — 1.2.6, snapshot forecast cuối ngày, 7 ngày kế tiếp (`schedule.eod_enabled`, mặc định **TẮT**) | 23:55 (cho phép 20:00–23:59) | mọi nguồn có bộ dữ liệu; chỉ sao chép dữ liệu cục bộ, chờ job huấn luyện / forecast đang chạy |
| `ACTUAL_CLOSE` — 1.2.6, chốt thực tế của ngày + đối soát dữ liệu đến muộn (`schedule.close_enabled`, mặc định **TẮT**) | 23:59 (cho phép 20:00–23:59) | DEMO, BIGQUERY; MANUAL_IMPORT *bị bỏ qua*; chờ lần đọc D-0 đang chạy |

1.2.6: hai job cuối ngày mang **ngày nghiệp vụ của mốc** (`params.business_date`, ngày Việt Nam), nên chạy sau nửa đêm
(grace, retry, chạy bù) vẫn cho đúng ngày đó. Mốc của hôm qua bị lỡ được chạy bù một lần; ngày cũ hơn ghi
`MISSED_SLOT_NO_BACKFILL`. Mốc trước lần đầu scheduler của phiên bản này thấy flow (`sync_state` `flows_first_seen`)
không bao giờ chạy. Quy tắc dữ liệu: [LICH-SU-FORECAST.md](../02_kien_truc_du_lieu/LICH-SU-FORECAST.md) mục 10–14.

Hai luồng cuối ngày mặc định **TẮT** (chủ sở hữu quyết định 18/10/2026: bật trên trang Lịch chạy dữ liệu chỉ sau khi
kiểm tra sau deploy đạt). Thiết lập đã lưu mà thiếu khóa `eod_enabled` / `close_enabled` (nâng cấp từ 1.2.5) cũng đọc
là TẮT; migration không ghi thiết lập. Khi TẮT, scheduler không lên lịch job cuối ngày nào. Lỗi kiểm tra bản sao
snapshot (`EOD_SNAPSHOT_VERIFY_FAILED`) kết thúc job ở **FAILED** kèm alert ERROR, **không tự thử lại** (chỉ lỗi
BigQuery và lỗi không phải `AppError` được thử lại). Dọn snapshot quá 90 ngày là thao tác tay, không có lịch
(`scripts\eod-retention.ps1`, dry run trước).

Cấu hình hai luồng cuối ngày (card riêng trên trang Lịch chạy dữ liệu): công tắc, giờ, múi giờ (chỉ
`Asia/Ho_Chi_Minh`), mặc định, lần cập nhật cấu hình, trạng thái runtime và nút **Chạy thử (không ghi)**. Hai luồng không
được cùng một phút. Bật chỉ được giữ khi scheduler đang chạy xác nhận đã nạp (`SCHEDULE_NOT_REGISTERED` nếu không).
Chi tiết: [LICH-SU-FORECAST.md](../02_kien_truc_du_lieu/LICH-SU-FORECAST.md) mục 13.

## Công tắc từng luồng (1.1.8)

- **Một công tắc cho mỗi luồng**: bật D-1 không bật D-0 và ngược lại; huấn luyện có công tắc riêng. Công tắc chỉ đổi
  qua `PUT /api/schedules/{d1|d0|train}` (trang Lịch chạy dữ liệu); trình sửa cấu hình chung và nút *Khôi phục mặc
  định* không đổi được công tắc. Công tắc lịch D0 cũ ở trang SQL nguồn nay chỉ hiển thị trạng thái và dẫn tới trang mới.
- **Chỉ bật được khi sẵn sàng** (409 `FLOW_NOT_READY` kèm lý do), tắt thì luôn được:
  - D-1: nguồn đang dùng là BIGQUERY, chế độ production đã bật, kiểm tra dữ liệu toàn kỳ đạt cho ánh xạ hiện tại, SQL
    lịch sử (nếu dùng SQL) đã được BigQuery xác nhận. Với DEMO/Excel: *Chưa sẵn sàng* — dữ liệu ngày đã đóng đến từ lô.
  - D-0: DEMO (snapshot tổng hợp, có nhãn) sẵn sàng khi có lô DEMO; MANUAL_IMPORT không áp dụng; BIGQUERY cần
    production và — ở chế độ SQL (mặc định) — một phiên bản SQL D-0 đã được BigQuery xác nhận (SQL v2 đề xuất không bao giờ tự được dùng).
    1.2.1: ánh xạ D-0 riêng đủ trường thiết yếu (`D0_MAPPING_INCOMPLETE`) và lần xác nhận được làm cho đúng ánh xạ/khóa
    D-0 hiện tại (`D0_REVALIDATE_REQUIRED`); chi tiết lý do ghi rõ trạng thái từng phiên bản (xem BIGQUERY.md mục 15).
  - Huấn luyện: có bộ dữ liệu; với BIGQUERY cần production + kiểm tra đạt, và **D-1 hôm nay thành công** (1.2.1): lần D-1
    theo lịch hoặc **chạy tay** (không phải bổ sung khoảng), kết thúc thành công trong ngày và nạp đến hôm qua. Chưa có lần
    nào như vậy và luồng D-1 tắt → `TRAIN_WAITS_FOR_D1`; luồng D-1 bật nhưng D-1 hôm nay chưa thành công → ghi chú
    `TRAIN_WAITING_FOR_TODAY_D1` (kèm trạng thái job D-1 hôm nay); đã thành công → ghi chú `D1_TODAY_SUCCEEDED` (job, giờ,
    dữ liệu đến ngày nào). Trước 1.2.1 chỉ lần D-1 *theo lịch* được tính: D-1 chạy tay thành công (ví dụ 17/10/2026 08:30)
    vẫn để huấn luyện báo "chờ D-1 hôm nay thành công".
- **Lưu không chạy job**: lưu giờ chạy hoặc bật một luồng không chạy gì. Thời điểm bật được lưu (`*_enabled_at`); các mốc
  TRƯỚC thời điểm bật không được chạy và không bị tính là "bị lỡ" (không có chạy bù do bật).
- **Scheduler đọc cấu hình đã lưu ở mỗi lượt** (30 s): không có gì phải "đăng ký" trong bộ nhớ, khởi động lại là khôi
  phục ngay. Sau khi lưu, API gọi `Scheduler.reload()` để xác nhận scheduler đang chạy đã nạp trạng thái mới; trang hiển
  thị *Đang bật — scheduler đã nạp*, hoặc rõ ràng *Đã lưu bật nhưng scheduler KHÔNG chạy* (`SCHEDULER_NOT_RUNNING`).
- Lần chạy theo lịch, chạy bù hay thử lại của một luồng đang TẮT không bao giờ thực thi: được ghi *bỏ qua* với
  `D1_SCHEDULE_DISABLED` / `D0_SCHEDULE_DISABLED` / `TRAIN_SCHEDULE_DISABLED`. *Chạy ngay 1 lần* (thủ công) vẫn có thể
  khi luồng sẵn sàng.
- 1.2.3: *Chạy ngay 1 lần* xét `manual_readiness` = điều kiện của nguồn, **không** xét điều kiện chỉ dành cho lịch
  (`TRAIN_WAITS_FOR_D1` phụ thuộc công tắc D-1). Huấn luyện thủ công (Tổng quan, Chất lượng mô hình, Job & Scheduler)
  trên nguồn BigQuery chưa sẵn sàng bị từ chối ngay (409 + lý do, không tạo job bị bỏ qua). Trang *Job & Scheduler* và
  `/api/scheduler/status` (`flow_states`) hiển thị trạng thái hiệu lực: luồng bật nhưng nguồn chưa sẵn sàng là *Đã bật
  nhưng hiện chưa sẵn sàng* kèm lý do — không bao giờ *Đang bật — scheduler đã nạp* chỉ vì công tắc đang bật.
- 1.2.4: trang *Job & Scheduler* có công tắc riêng cho D-1 và D-0 (cùng API `PUT /api/schedules/{d1|d0}`, cùng kiểm
  tra readiness). Ô công tắc luôn hiển thị trạng thái ĐÃ LƯU: sau mỗi lần backend trả lời (đồng ý hay từ chối) trang đọc
  lại `/api/scheduler/status`; lỗi được hiển thị và công tắc giữ trạng thái đã lưu. Trên link xem từ xa (proxy chỉ đọc)
  công tắc bị vô hiệu. Một luồng đã tắt không bao giờ tự bật lại. Bật D-1 / D-0 trên production: 17/10/2026 sau deploy
  1.2.4 (yêu cầu của chủ hệ thống), giờ chạy giữ nguyên (D-1 03:00, fallback 06:00; D-0 08–18 giờ, 2 giờ/lần).
- Nâng cấp từ 1.1.7 trở về trước: D-1 và D-0 **TẮT**; huấn luyện giữ trạng thái của công tắc chung cũ. Không luồng nào
  từ TẮT chuyển sang BẬT. (Với nguồn DEMO, snapshot D0 tổng hợp trước đây chạy theo công tắc chung sẽ dừng cho tới khi
  bật D-0.)
- Cửa sổ ngày: D-1 chỉ đọc đến **hôm qua** (giờ VN, từ đầu cửa sổ dữ liệu 01/01/2026); D-0 chỉ đọc **hôm nay** và chỉ ghi
  bảng snapshot, không bao giờ ghi lịch sử ngày đã đóng.

## D-1: tín hiệu và giờ dự phòng

1. Từ giờ bắt đầu, job kiểm tra *tín hiệu hoàn tất* (bảng trạng thái cấu hình ở trang BigQuery). Chưa có tín hiệu →
   trạng thái *Chờ thử lại* (`WAITING_FOR_SIGNAL`), không tính vào số lần thử.
2. Sau **giờ dự phòng** (người dùng cấu hình, không hard-code) mà vẫn chưa có tín hiệu (hoặc không cấu hình tín hiệu),
   hệ thống **vẫn kiểm tra** nguồn: số dòng của D-1 phải ≥ tỷ lệ cấu hình × trung bình 7 ngày trước. Không đạt →
   `SOURCE_INCOMPLETE`, retry với backoff. Không bao giờ coi dữ liệu là đủ chỉ vì đã đến giờ.

**Lịch đã chốt ngày 17/10/2026: D-1 bắt đầu 03:00, dự phòng 06:00, huấn luyện 09:00.** Khi so với giờ làm mới của nguồn
(16/10/2026: bảng D-1 làm mới lúc 14:08 nhưng ngày mới nhất vẫn là 15/10, tức ngày D có vào khoảng 12:00–14:10 ngày D+1),
diễn biến hằng ngày như sau:
- Từ 03:00 đến 06:00, job chờ tín hiệu (chưa cấu hình bảng tín hiệu hoàn tất).
- Lúc 06:00, kiểm tra thấy ngày hôm qua có 0 dòng, nên trả `SOURCE_INCOMPLETE`.
- Job thử lại sau 60, 120 rồi 240 giây và *Thất bại* (`RETRIES_EXHAUSTED`) vào khoảng 06:08.
- Lượt huấn luyện 09:00 trên BIGQUERY chờ D-1 của ngày đó thành công, nên **sẽ không chạy**.
- 1.2.1: nếu sau đó người vận hành **chạy tay D-1** khi nguồn đã đủ và lần đó thành công, lượt huấn luyện của ngày được
  chạy theo chính sách chạy bù đang chọn (`RUN_ONCE`: chạy một lần ngay ở lượt scheduler kế tiếp; `SKIP`: bỏ qua). Quality
  gate vẫn áp dụng: model không đạt thì không publish, forecast đã publish giữ nguyên.

Muốn luồng hằng ngày chạy được cần **một quyết định của chủ dự án**, chọn một trong ba hướng: dời giờ dự phòng hoặc giờ D-1
sau giờ làm mới của nguồn, cấu hình bảng tín hiệu hoàn tất, hoặc tăng số lần thử / khoảng chờ. Ứng dụng không tự đổi giờ.

## Retry, timeout, khóa, idempotency

- **Idempotency key** cho mỗi lần chạy theo lịch (vd. `D0_SYNC:2026-10-14T10:00`, `TRAIN_PUBLISH:2026-10-14`):
  job đã thành công/bị bỏ qua không bao giờ chạy lại.
- **Khóa** theo loại job (có thời hạn) — hai job cùng loại không chạy chồng.
- **Database bận (1.2.0):** một transaction ghi dài (ví dụ nạp lại toàn kỳ D-1 khoảng 1,35 triệu dòng) có thể giữ khóa
  SQLite lâu hơn `busy_timeout` (30 s).
  - Trước 1.2.0, lượt tick đó ghi lỗi ERROR `database is locked`.
  - Từ 1.2.0, lượt tick đó được **hoãn** với cảnh báo WARNING `SCHEDULER_TICK_DEFERRED`. Lượt sau (60 s) lập lịch lại đúng
    các slot đó; idempotency key ngăn chạy trùng. Các lỗi khác vẫn là ERROR.
- **Retry** exponential backoff: chờ `retry_base_seconds × 2^(lần−1)`, tối đa `retry_max_seconds`, tối đa `max_attempts`
  lần (mặc định 60 s, 1800 s, 4 lần). Hết lượt → *Thất bại* + cảnh báo `RETRIES_EXHAUSTED`. Chỉ được thử lại: lỗi tạm
  thời (`Retryable`), `TIMEOUT`, lỗi không phải `AppError` (`JOB_ERROR`) và `BQ_ERROR` / `BQ_AUTH_MISSING`
  (`jobs/runner.py`). Một `AppError` khác, ví dụ `EOD_SNAPSHOT_VERIFY_FAILED`, kết thúc *Thất bại* ngay ở lần đầu, kèm
  cảnh báo ERROR mang chính mã lỗi đó.
- **Timeout** mỗi job (mặc định 3600 s): quá hạn → job bị đánh dấu `TIMEOUT`, huấn luyện bị hủy trước bước publish.
  D-1 / D-0 không có cơ chế hủy: lần đọc đang chạy có thể chạy nốt sau khi job đã bị đánh dấu `TIMEOUT` (dữ liệu vẫn
  nhất quán vì mỗi lần ghi là một transaction có đối soát).
  - Từ 1.2.13, luồng job còn chạy sau timeout **giữ khóa** của loại job đó đến khi thật sự kết thúc (khóa gia hạn mỗi
    60 s). Lần thử lại chờ, không chạy chồng.
  - Trước 1.2.13 khóa được nhả ngay. Lần thử lại có thể chạy song song với luồng cũ, ví dụ hai lần huấn luyện cùng lúc,
    gấp đôi bộ nhớ.
- **Kết quả huấn luyện ≠ trạng thái job:** model *không đạt chất lượng* (`REJECTED`) hoặc *lỗi huấn luyện* (`FAILED`)
  là kết quả của model; job vẫn ghi *Thành công*, cảnh báo nằm ở trang *Tổng quan*, không thử lại trong cùng ngày
  (khóa `TRAIN_PUBLISH:<ngày>`). Trang *Job & Scheduler* và (từ mã nguồn sau 1.1.8) trang *Lịch chạy dữ liệu* hiển
  thị thêm nhãn kết quả.
- Lịch sử job: trang **Job & Scheduler** (trạng thái, lý do, số lần thử, thời điểm thử lại, lỗi, kết quả).

## Tài nguyên của job (1.2.13)

**Số liệu mỗi lần thử.** Mọi job ghi `resources` trong kết quả (`result_json`, xem qua `GET /api/jobs/{id}`) và một dòng
log `job resources` (`backend/app/jobs/resources.py`, không cần gói thêm):
- PID, thời gian chạy, CPU (user / kernel, % trên số luồng logic);
- bộ nhớ riêng (private bytes) và working set: lúc bắt đầu, đỉnh, trung bình, lúc kết thúc (lấy mẫu mỗi 2 s);
- số page fault, MB đọc / ghi;
- RAM trống và dung lượng commit còn lại của máy (mức thấp nhất trong lúc chạy);
- `other_jobs`: job khác chạy cùng lúc. Server chạy mọi job trong một tiến trình, nên số liệu là của cả tiến trình.

Mẫu lấy mỗi 2 s: đỉnh của job rất ngắn (vài giây) có thể thấp hơn thực tế. Dọn chung sau mỗi job (`gc.collect` + nén
heap) đã được đo trên bản sao (trả lại 0 MB sau huấn luyện, 6 MB sau D-1) nên không giữ; bộ nhớ được trả bằng cách
không giữ dữ liệu lớn quá lúc cần (xem CHANGELOG 1.2.13).

**Job nặng** gồm `TRAIN_PUBLISH`, `FORECAST_EXTEND` và backfill D-1.
- Không bao giờ có hai job nặng chạy cùng lúc trong một tiến trình, kể cả job theo lịch. Trước 1.2.13 chỉ nút chạy tay
  kiểm tra điều này.
- Job đến sau chờ (`RETRY_WAIT`, lý do `LOCKED`) và chạy khi job kia xong.

**Kiểm tra bộ nhớ trước job nặng.** Nhu cầu = mức tăng bộ nhớ riêng lớn nhất đo được ở 10 lần chạy gần nhất của cùng
loại job. Không có ngưỡng cố định: số liệu là của chính máy này.

| Điều kiện | Kết quả |
|---|---|
| Chưa có lần đo nào | `NO_BASELINE`: job chạy |
| Commit còn lại (RAM + page file) < 1,25 × nhu cầu | `INSUFFICIENT_MEMORY`: job **chưa chạy**, tính là một lần thử (backoff như retry; hết lượt → *Thất bại* + `RETRIES_EXHAUSTED`). Job sẽ hết bộ nhớ nếu chạy |
| RAM vật lý trống < nhu cầu | `PAGING_EXPECTED`: job **vẫn chạy**. Windows đẩy bộ nhớ của chương trình khác ra page file: chậm hơn, không lỗi |
| Còn lại | `OK` |

Trên máy hiện tại RAM trống thường chỉ khoảng 1 GB. Nếu hoãn theo RAM vật lý, huấn luyện sẽ bị chặn mãi.

**Cache giải thích.**
- Panel của một lần chạy (khoảng 190 MB trên dữ liệu production 22/10) và vết SHAP được trả lại sau 30 phút không có
  yêu cầu giải thích.
- Khi đổi lần chạy hoặc phiên bản dữ liệu, panel cũ được bỏ ngay.

## Công đoạn job (tiến trình thật, không có phần trăm)

Mỗi job lưu `stage`, `stage_updated_at` và lịch sử công đoạn (`stage_history_json`, migration 0003). Công đoạn chỉ
được ghi khi code thực sự bước sang bước đó (`backend/app/jobs/progress.py`):

| Job | Công đoạn |
|---|---|
| `TRAIN_PUBLISH` | QUEUED → STARTED → VALIDATING_DATA → PREPARING_DATA → BACKTESTING → TRAINING → QUALITY_GATE → FORECASTING → PUBLISHING → DONE |
| `FORECAST_EXTEND` | QUEUED → STARTED → VERIFYING_MODEL → PREPARING_DATA → FORECASTING → PUBLISHING → DONE |
| `D0_SYNC`, `D1_SYNC` | QUEUED → STARTED → SYNCING → DONE |
| `EOD_FORECAST_SNAPSHOT` (1.2.6) | QUEUED → STARTED → SNAPSHOTTING → DONE |
| `ACTUAL_CLOSE` (1.2.6) | QUEUED → STARTED → CLOSING → DONE |

Kết thúc: DONE / FAILED / SKIPPED / WAITING_RETRY / INTERRUPTED. Với huấn luyện, **kết quả huấn luyện** (chấp nhận /
không đạt / lỗi, `failed_stage`) và **kết quả publish** được hiển thị tách riêng; lỗi trong bước PUBLISHING có mã
`PUBLISH_FAILED` và forecast cũ được giữ nguyên.

- Bấm chạy khi đã có job cùng nhóm (huấn luyện và bổ sung khoảng dùng chung một nhóm) đang chờ/chạy → trả về job đang
  có (`already_active`), không tạo job trùng.
- Giao diện (Tổng quan, Kết quả dự báo, Job & Scheduler) gắn lại vào job đang chạy sau khi tải lại trang
  (`GET /api/jobs/active?job_type=`), hỏi trạng thái mỗi 2 giây (`GET /api/jobs/{id}`). Lỗi khi hỏi = *mất kết nối*,
  không bao giờ hiển thị là job thất bại.
- Job RUNNING không cập nhật công đoạn quá `timeout_seconds + 60` giây → cờ `stale` ("không rõ, không còn cập nhật").

## Khi máy khởi động lại

1. Job đang chạy dở của phiên trước → *Chờ thử lại* (`INTERRUPTED`) hoặc *Thất bại* nếu hết lượt (job bấm tay chỉ có
   1 lượt nên thành *Thất bại*); công đoạn ghi `INTERRUPTED` kèm công đoạn đang dở; khóa cũ được giải phóng. Không
   job nào bị hiển thị "đang chạy" mãi.
2. Các mốc bị lỡ (kể cả nhiều ngày, tối đa 14 ngày gần nhất) được ghi là **Bị bỏ qua — `MISSED_SLOT_NO_BACKFILL`**.
   Với D-1, dữ liệu của các ngày bị lỡ vẫn được đọc ở lần D-1 thành công kế tiếp (lần đọc bắt đầu từ watermark −
   `late_data_lookback_days`).
   **Không tạo snapshot giả** cho mốc đã qua.
3. D0 (chính sách `LATEST_ONCE`): tối đa **một** lần chạy bù trong ngày, gắn nhãn *Chạy bù*, ghi **thời điểm đọc thực
   tế** (không lùi về giờ của mốc). Chính sách `SKIP`: không chạy bù.
4. Huấn luyện (`RUN_ONCE`): nếu hôm nay chưa chạy, chạy bù một lần. Mỗi lượt kiểm tra lịch chỉ chạy tối đa
   `max_catchup_jobs_per_tick` job chạy bù để không dồn tải.

## Publish

Chỉ publish khi: dữ liệu đạt kiểm tra, không cũ (với nguồn bị kiểm tra), backtest đủ tin cậy và đạt ngưỡng. Nếu không,
forecast hợp lệ trước đó vẫn là bản hiện hành và lý do được ghi vào lần huấn luyện, job và cảnh báo. Dữ liệu
không đổi → `NO_NEW_DATA` (bỏ qua, không huấn luyện thừa). Mở dashboard **không** kích hoạt huấn luyện.

## Làm mới dự báo và báo cáo độ chính xác (1.3.1)

Hai luồng mới, mặc định TẮT. Chỉ chạy khi `daily_forecast.enabled` bật. Các luồng D-1, D-0, huấn luyện, sao lưu cuối
ngày và chốt thực bán không đổi.

| Luồng | Job | Khi nào | Cấu hình |
|---|---|---|---|
| `refresh` | `FORECAST_REFRESH` (nặng, hủy được) | ngay sau khi D-1 của hôm nay thành công; thử lại mỗi `refresh_retry_minutes` (10) tới `refresh_deadline` (12:00); lập trước TRAIN_PUBLISH trong cùng tick | `schedule.refresh_enabled`, `refresh_deadline`, `refresh_retry_minutes` |
| `report` | `ACCURACY_REPORT` (nhẹ) | thứ `report_weekday` (1 = thứ 2) lúc `report_time` (09:30); lỡ giờ thì chạy bù một lần trong ngày | `schedule.report_enabled`, `report_weekday`, `report_time` |

- Kết quả làm mới: PUBLISHED → SUCCEEDED; NOT_READY / SKIPPED → SKIPPED (lịch thử lại); FAILED → FAILED.
- Quá hạn chót mà chưa có lần làm mới PUBLISHED của hôm nay: MỘT bản ghi `STALE_FORECAST` + cảnh báo ERROR cho ngày đó.
  Số cũ được giữ. Một lần thử còn chờ sau hạn chót bị đóng `REFRESH_DEADLINE_PASSED`.
- Nút chạy tay: `POST /api/daily-forecast/refresh` và `POST /api/accuracy-reports/run` (trigger MANUAL).

## SEL2 (1.4.0)

Khi `sel2_pipeline.enabled` = True (mặc định). `False` = công tắc khẩn cấp: mọi lịch chạy đúng như 1.3.1.

| Job | Khi nào | Ghi chú |
|---|---|---|
| `TRAIN_PUBLISH` | không chạy | khe giờ ghi SKIPPED `SEL2_PIPELINE_ACTIVE` |
| `FORECAST_REFRESH` (nặng) | sau D-1 của hôm nay, thử lại tới `refresh_deadline` | nguồn BIGQUERY: đọc giờ mở bán tới D-1 (1.4.2, như 1.3.1: tăng dần từ lần đọc xong gần nhất, bỏ qua khi bảng không đổi; lỗi = cờ `OPEN_HOURS_READ_FAILED` + một cảnh báo WARNING mỗi ngày, không chặn), đọc AVG_DEMAND, rồi `sel2-day` trong tiến trình con; xuất Excel sau khi công bố |
| `CANDIDATE_TRAIN` (nặng, hủy được) | thứ `retrain_weekday` (1 = thứ 2) sau khi D-1 thành công | 3 mô hình tuần tự trong tiến trình con, giới hạn `train_timeout_seconds` (10 800 s); cần bộ nhớ commit trống >= 3 GB trước mỗi mô hình (`SEL2_LOW_MEMORY`) |
| `CANDIDATE_TRAIN:<origin>:CATCHUP` | ngày khác trong tuần, một lần, khi mô hình của mốc tuần này chưa có | sau khi file Excel hôm nay đã có hoặc từ `export_deadline`; cùng mốc, cùng dữ liệu trước mốc |
| `CANDIDATE_TRAIN:<origin>:CATCHUP2`, `:CATCHUP3` (1.4.16) | chỉ khi lần học bù trước FAILED với `OPEN_HOURS_INVALID` (lỗi khác: không thử lại), mô hình của mốc vẫn thiếu; tối đa 2 lần thêm, mỗi ngày tối đa 1 lần của chuỗi (ngày sau lần trước) | như học bù lần đầu, thêm: ngoài khung 23:45-00:15 / 00:45-03:45, không có tệp khóa OPS_LOCK / HEAVY_LOCK, RAM / commit trống đủ ngưỡng việc nặng, và phép kiểm chỉ đọc giờ mở bán nay đã đạt luật của lượt học (`sel2_jobs.open_hours_ready`, kiểm tối đa 30 phút một lần; lỗi khi kiểm = không thử lại); params ghi `retry_of`, `retry_n`, `reason_was` |
| `FORECAST_REFRESH:<ngày>:RERUN` | một lần, khi huấn luyện tuần (hoặc bù) SUCCEEDED mà lần chạy hôm nay có cờ `MODEL_PREV_WEEK` | tới `refresh_deadline`; lần chạy mới + phiên bản Excel mới |
| `FORECAST_EXPORT:<ngày>:STALE` | `export_deadline` (06:30), khi chưa có lần chạy SEL2 nào của hôm nay và chưa có file | file `is_stale = 1` |
| `FORECAST_EXPORT:<ngày>:AVG` | từ `avg_reexport_time` (mặc định None = TẮT, chờ duyệt) | xuất lại khi bảng AVG_DEMAND đổi sau lần đọc của file mới nhất |
| `FORECAST_EXPORT` mode `MANUAL` | nút xuất / `POST /api/sel2/export` (`confirm=true`) | job nền trigger `MANUAL`; export đang chờ / đang chạy thì trả lại job đó (`already_active`), không tạo job thứ hai |
| `SPIKE_LINES` (1.4.8, một lần mỗi ngày, không thử lại) | công tắc `spike_cleaning` TẮT: sau khi `FORECAST_REFRESH` hôm nay xong (đã công bố, hoặc quá `refresh_deadline`) và không có làm mới / `CANDIDATE_TRAIN` đang chờ hay chạy; BẬT: ngay sau D-1 thành công | tiến trình con `spike-lines --date D --yes` (giới hạn 45 phút, cần bộ nhớ commit trống >= 3072 MB): đọc dòng đơn SO từ BigQuery (chỉ đọc, ~3,1 GB mỗi đêm, < 5 GB) vào `so_lines_cache`, đánh dấu đột biến, `demand_excess_daily`; lỗi = job FAILED + một cảnh báo WARNING `SPIKE_LINES_FAILED`, D-1 / làm mới / Excel vẫn chạy |

- Ngày huấn luyện: lần làm mới chờ `CANDIDATE_TRAIN` tới `prev_week_deadline` (06:20), sau đó chạy với mô hình tuần
  trước (cờ `MODEL_PREV_WEEK`). Sau `prev_week_deadline`, `FORECAST_REFRESH` chỉ chạy song song với `CANDIDATE_TRAIN`
  đang chạy khi bộ nhớ commit trống >= 3072 MB (không đo được = cho phép; kiểm tra bộ nhớ của runner vẫn áp dụng).
- `FORECAST_REFRESH`: `sel2-day` chỉ bắt đầu khi bộ nhớ commit trống >= 1500 MB, nếu không `SEL2_LOW_MEMORY` (thử lại).
- `CANDIDATE_TRAIN`: runner dừng job (TIMEOUT) sau `train_timeout_seconds` + 120 s (tiến trình con tự dừng trước, cùng
  giới hạn). Mỗi phạm vi chỉ một lần huấn luyện cùng lúc giữa các tiến trình (khóa hệ điều hành
  `<models>/sel2/<scope hash>/train.lock`, nếu đang bị giữ: `SEL2_TRAIN_BUSY`, thử lại). Bản ghi RUNNING lưu pid; khi
  bắt đầu huấn luyện, bản ghi RUNNING của phạm vi mà tiến trình đã mất (`PROCESS_GONE`) hoặc cũ hơn
  `train_timeout_seconds` + 10 phút (`AGE`) chuyển FAILED (`INTERRUPTED`).
- Tiến trình con (Windows) nằm trong một Job Object KILL_ON_JOB_CLOSE: tắt server thì tiến trình con cũng dừng (không
  còn huấn luyện mồ côi).
- Công tắc luồng: `CANDIDATE_TRAIN` theo `schedule.train_enabled`, `FORECAST_EXPORT` và `SPIKE_LINES` theo `schedule.refresh_enabled`;
  chỉ nguồn BIGQUERY.
- CLI (không có `--yes` chỉ in đường dẫn DB và kế hoạch): `sel2-train --origin D`, `sel2-day [--date D] [--force]`,
  `sel2-export --date D`, `sel2-avg-read --date D | --hist-from D1 --hist-to D2`, `sel2-openhours-backfill`,
  `sel2-bootstrap [--days 35]`, `sel2-replay --from D --to D --out DIR [--copy-ok]` (chỉ trên BẢN SAO DB, không công
  bố: với `--yes` cần `copy_info.json` cạnh `app.db` hoặc `--copy-ok`, nếu không `SEL2_REPLAY_NOT_A_COPY`).
  `sel2-avg-read --date` chỉ nhận hôm nay (`AVG_CURRENT_ONLY_TODAY`); ngày đã qua dùng `--hist-from` / `--hist-to`.
- 1.4.8 `SPIKE_LINES` chạy trong luồng riêng của scheduler (D-0 / xuất Excel không phải xếp hàng sau nó), là job nặng
  (mỗi lúc một job nặng); mọi lỗi (kể cả TIMEOUT, thiếu bộ nhớ) = FAILED + một cảnh báo WARNING, không thử lại.
- 1.4.8 `SPIKE_LINES` khi `sel2_pipeline.spike_cleaning` BẬT: `FORECAST_REFRESH` và `CANDIDATE_TRAIN` (tuần và bù) chờ
  job này khi nó đã lên lịch / đang xếp hàng / PENDING / RUNNING, tối đa 45 phút tính từ lúc lên lịch (hoặc tạo dòng
  job), rồi chạy tiếp (lỗi của nó
  không bao giờ chặn). Khi TẮT (mặc định): mọi quyết định lịch khác giữ nguyên như 1.4.7 (kiểm thử so từng tick với
  bộ lập lịch 1.4.7). CLI: `spike-lines --date D [--initial] [--dry-run] [--yes]` (`--dry-run`: chỉ ước tính byte
  BigQuery; không `--yes`: chỉ in kế hoạch).

## Tự học hệ số lễ (1.4.18)

- Công tắc riêng `holiday_effect.auto_learn_enabled` (mặc định BẬT; Cài đặt nâng cao), chỉ với nguồn BIGQUERY. Không có
  tác vụ Windows mới: scheduler trong app tự kiểm.
- Từ 04:00 (giờ Việt Nam, sau khung cấm 00:45-03:45) scheduler kiểm một lần mỗi ngày quy tắc "đến hạn" của
  `backend/app/holiday/auto.py`; sửa / thêm / xóa kỳ lễ (API lịch lễ) ghi một dấu yêu cầu (`sync_state`
  `holiday_auto_learn_request`) để tick kế tiếp kiểm lại ngay. Kỳ lễ "sắp tới" = loại không nằm trong `disabled_types`,
  chưa kết thúc và bắt đầu trong `auto_learn_days_before` ngày (mặc định 31). Đến hạn khi loại đó có kỳ đã qua và: chưa
  học (CHUA_HOC), các kỳ đã qua đổi so với lần học tham chiếu (KY_QUA_KHU_DOI), ngày neo đổi (NEO_DOI), hoặc tệp lịch sử
  có lần nạp OK phủ mùa lễ xong sau lần học tham chiếu (NGUON_DOI). Lần học tham chiếu = lần mới nhất có trạng thái DONE,
  HELD hoặc UNDONE: không học lại khi lịch / nguồn không đổi, và không học đè lên một lần đã hoàn tác.
- Đến hạn: MỘT job `HOLIDAY_LEARN:AUTO:<ngày>:<chữ ký>` (trigger SCHEDULE, params trigger AUTO), chỉ khi qua các chốt của
  nút việc nặng (ngoài khung cấm, không có OPS_LOCK / HEAVY_LOCK, RAM / commit trống đủ ngưỡng); bị chốt chặn hoặc đang có
  lần học khác thì kiểm lại sau 30 phút. Không bao giờ thử lại (runner coi khóa `:AUTO:` như job tay); lỗi thì hôm sau kiểm
  lại. Runner vẫn giữ một việc nặng mỗi lúc.
- Kết quả của lần tự học được lưu trạng thái CHECKING (không áp), rồi qua bước kiểm an toàn: đạt -> DONE (áp vào các file
  Excel kế tiếp), không đạt -> HELD (lần DONE trước vẫn áp, một cảnh báo WARNING `HOLIDAY_LEARN_HELD`). Lịch sử học:
  `GET /api/holiday-effect/runs`; quay về lần trước: `POST /api/holiday-effect/undo`.
- Điều kiện bắt đầu (bản sửa B-2, K4): file Excel hằng ngày của hôm nay đã có; không có D-1 / SEL2 / xuất Excel / việc
  nặng khác đang chờ hay chạy (kiểm lại sau 30 phút); còn ít nhất 4 giờ tới "khung đêm" = sớm nhất của giờ bắt đầu
  D-1 (`schedule.d1_signal_poll_start`) và giờ bắt đầu các khung cấm (`schedule.ops_blocked_windows`), đọc từ cài đặt;
  thiếu 4 giờ thì chưa chạy, 30 phút sau kiểm lại (bản sửa B-3: không bao giờ bỏ cả ngày, vd D-1 đặt 05:00 thì vài giờ
  sau vẫn chạy được).
- Lần học đang dùng chưa có trần tự tính (học bởi 1.4.17) và chế độ trần = auto: kỳ lễ trong N ngày được coi là đến hạn
  MỘT lần (lý do `TRAN_CHUA_TINH`) để Tết 2027 nhận trần tự động. Lần học này qua cổng như mọi lần tự học: so với trần
  1,5 cũ, tổng ngày lễ có thể đổi quá 5 % nên CÓ THỂ bị HELD (giữ hệ số lần trước, cảnh báo; duyệt tay là tùy chọn). Có
  trần rồi thì không lặp lại.

### Cổng an toàn của lần tự học (Auto-learn safety gate, 1.4.18 bản sửa B-2)

Lần tự học chỉ thành DONE (được áp) khi đạt MỌI mục; không đạt thì HELD (lần đang dùng giữ nguyên, cảnh báo
`HOLIDAY_LEARN_HELD`, cờ `held_warning` trong trạng thái). Chi tiết ở `backend/app/holiday/auto.py`.

**Quyết định chủ dự án 22/12/2026 (A2): KHÔNG CÒN cổng chờ duyệt.** Lần tự học đầu tiên và lần đổi trần không còn bị giữ
chờ duyệt: đạt mọi mục kiểm thì tự áp (`gate.auto_applied`, trạng thái `auto.auto_applied_run`); chạm ngưỡng thì giữ hệ số
lần trước, cảnh báo trên giao diện và thông báo, duyệt tay chỉ là tùy chọn. Cổng chờ duyệt chỉ còn cho lần tự học đầu
tiên SAU KHI chủ dự án bấm Hoàn tác (`cho_duyet`). Rủi ro "áp luôn không chờ duyệt" chủ dự án đã chấp nhận bằng văn bản.
Trần cứng (`max_increase_hard`, mặc định 2,0) vẫn chặn trên. Các dòng K5 và `cho_duyet_tran` dưới đây đã được đổi theo
quyết định này.

| Mục | Quy tắc |
|---|---|
| K1 `tong_ngay_le` | tổng forecast_used của các ngày trong file nằm trong khung lễ (lần mới hoặc lần đang dùng) +- 2 ngày, tính lại từ raw_value với hệ số thật sự dùng; đổi tối đa `auto_learn_max_total_change_pct` % (mặc định 5). Không có ngày nào để so: KHÔNG KIỂM ĐƯỢC -> HELD, hôm sau học lại |
| K2 `file_excel`, `lam_tron_file`, `he_so_file_bang_lan_dang_dung` | file Excel mới nhất không cũ hơn 3 ngày, có sheet DU_BAO và có dòng; dòng mô hình có hệ số trong file: forecast_used = làm tròn(raw_value x he_so_le) (bắt buộc); dòng không hệ số chỉ để tham khảo; hệ số trong file bằng lần đang dùng (bắt buộc khi file ghim lần đó) |
| K3 `du_lieu_day_du` | (từ 1.4.20) CHỈ nghĩa "thiếu ngày / thiếu dòng", vẫn CỨNG (chủ dự án không duyệt tay được): không có ngày THIẾU trong mùa lễ = ngày nằm ngoài các lần nạp OK của tệp lịch sử (ngày đã nạp mà 0 đơn, ví dụ cả kho nghỉ Tết, KHÔNG tính là thiếu); thiếu số đếm thì không đạt; dữ liệu chỉ tới ngày D-1 đã đồng bộ thành công (hôm qua nếu D-1 hôm nay SUCCEEDED, nếu không thì hôm kia). Bản ghi trước 1.4.20 có mục này trượt vì cảnh báo nền vẫn bị từ chối duyệt như cũ |
| K3 `nen_on_dinh` (MỚI 1.4.20, tách từ `du_lieu_day_du`) | không có cảnh báo nền (`base_check_warning`: ngưỡng 0,10 do Claude Code đặt 19/12/2026, chưa đo từ dữ liệu; phép đo 24/12/2026 cho thấy ở cửa sổ không có ngày lễ chốt này cũng kêu, trung vị 0,42 theo ln, khoảng 34–52 %). Trượt thì HELD chờ chủ dự án đọc số rồi DUYỆT TAY (thuộc `APPROVABLE`); không học lại một mình. Mục mang `nen` = mỗi loại lễ x năm đã học: `base_check`, `max_abs_ln`, `max_day`, `level_f` (mức nền), `drift_pct` (xu hướng 27 ngày), `detrended_max` (độ lệch còn lại sau khi bỏ mức nền và xu hướng), `thr`; giao diện hiện thành câu thường. Hệ quả: chốt nền gần như luôn kêu nên lần học ĐẦU TIÊN (kể cả trên máy mới / tool của tech) bị HELD, không tự áp. Sau khi cài 1.4.20, bản ghi HELD cũ (1.4.19) vướng `du_lieu_day_du` cùng cảnh báo nền không còn là lần học tham chiếu, nên lần kiểm tra kế tiếp của bộ lập lịch có thể mở MỘT lần tự học mới (qua cổng RAM; qua cổng 1.4.20, chỉ tự áp khi mọi mục đạt, không thì HELD chờ chủ dự án); không lặp vì mọi bản ghi mới đều mang `gate_version`. Khóa `recheck_items` (mới, 1.4.20) của bản ghi cổng liệt kê các mục trượt mà thời gian sẽ sửa (vd. `tong_ngay_le` chưa so sánh được); còn mục nào thì `approve` từ chối kể cả khi `recheck` = false, và `awaiting_approval` = false; bản HELD đó chỉ thôi là lần học tham chiếu (học lại sau) khi MỌI mục trượt cứng của nó đều thuộc `recheck_items` (không có mục cứng nào, hoặc chỉ thiếu ngày), còn trượt thêm mục cứng khác thì vẫn là tham chiếu như 1.4.19. Điều này KHÔNG mới của 1.4.20: từ 1.4.18 cảnh báo nền đã làm trượt `du_lieu_day_du` (CHANGELOG 1.4.19: "no run passes") nên quyết định A2 "lần đầu tự áp" đã không còn đúng trên thực tế, và lần giữ đó KHÔNG duyệt tay được; 1.4.20 đổi thành: giữ dưới mục `nen_on_dinh` và chủ dự án DUYỆT TAY được sau khi đọc số. Thiếu ngày + cảnh báo nền: cả hai trượt, học lại khi ngày thiếu được nạp |
| K4 | điều kiện bắt đầu ở trên; trạng thái chỉ đổi CHECKING -> DONE / HELD, HELD -> DONE (duyệt); lần học đang chạy không bị đóng FAILED |
| K5 `cho_duyet` | (từ 22/12/2026) chỉ còn cho lần tự học đầu tiên SAU KHI chủ dự án hoàn tác (HELD chờ duyệt, `POST /api/holiday-effect/approve`); lần đầu tiên của tool tự áp nếu đạt; RAM trống < 2560 MB giữa các mùa -> dừng FAILED `HOLIDAY_RAM_LOW`, hôm sau thử lại; hoàn tác lần DONE duy nhất -> không lần nào được dùng, hệ số 1,0 |
| B-5 `doi_lon_nhat_ngay` | so THEO TỪNG LOẠI LỄ VÀ TỪNG NGÀY (khung lễ của lần mới hoặc lần đang dùng +- 2 ngày, từ ngày dự báo của file tới max(`auto_learn_days_before`, 31) + 2 ngày và quanh mọi kỳ lễ sắp tới): tổng dự báo của ngày với hệ số mới / hệ số đang dùng; đổi tối đa `auto_learn_max_day_change_pct` % (mặc định 15) ở MỌI ngày. Ngày có trong file: tính từ các dòng của file; ngày ngoài file: ƯỚC TÍNH = làm tròn(raw_value trung bình của từng SKU x kho trong file x hệ số ngày đó) + tổng trung bình mỗi ngày của các dòng khác; không ước tính được (file không có dòng mô hình) -> KHÔNG KIỂM ĐƯỢC, HELD, học lại sau; tổng đang dùng = 0 mà tổng mới > 0 -> đổi vô hạn, tính là VƯỢT ngưỡng. Chủ dự án CHỈ duyệt được khi mục này trượt vì vượt ngưỡng, và chỉ khi lần đang dùng vẫn là lần cổng đã so (khác: `HOLIDAY_APPROVE_STALE`, cần học lại). Loại lễ đã tắt (`disabled_types`) không bị so, không làm HELD; các ngày không có % ghi ở `unchecked_days` kèm lý do |
| 1.4.19 `he_so_ve_0` | so với lần đang dùng ở CẤP HỆ SỐ (hệ số nhóm đang áp, hệ số riêng SKU; khóa không có ở lần đang dùng = x1,0) và CẤP TỔNG NGÀY (từng loại lễ x ngày của `doi_lon_nhat_ngay`): đang > 0 mà mới đúng 0 -> HELD, giữ hệ số lần trước, cảnh báo; > 0 -> > 0 và 0 -> 0 đạt. Từ 1419-4b (chủ dự án 23/12/2026; 0,01 và 2 là số chủ dự án chọn, CHƯA đo / backtest): hệ số NHÓM <= 0,01 tính là về 0 (> 0,01 -> <= 0,01 -> HELD; <= 0,01 -> <= 0,01 đạt); CẤP DÒNG: một dòng SKU x kho x ngày của file Excel hằng ngày trong khung lễ có số đang dùng (làm tròn(raw_value x hệ số đang dùng), quy tắc forecast_used) >= 2 mà lần học mới cho đúng 0 -> HELD (`zero_items` cấp `dong`); dòng 1 -> 0 và 0 -> tăng chỉ đếm (`zero_rows`, theo loại lễ, chỉ để biết). Ngày ngoài file không có dòng: không kiểm được cấp dòng (chỉ ước tính tổng ngày); học tay không có Excel nên không có cấp dòng. Lần học đầu (chưa có lần đang dùng): so với x1,0, về 0 chỉ đạt khi thực tế của loại lễ ở ngày đó <= 0,01 mức nền (`learn.LOG_FLOOR`; mốc mới chờ chủ dự án xác nhận) ở MỌI năm đã học (`summary_json["actual_by_year"]`, chỉ lần tự học ghi); thiếu loại / năm / ngày -> HELD. Chủ dự án duyệt tay được; cổng ghi `zero_items` (tổng ngày trước, tối đa 50) và `zero_items_total`. Học tay không qua cổng: chỉ ghi `zero_warning` + một cảnh báo `HOLIDAY_LEARN_ZERO_FACTOR`, vẫn DONE |
| B-5 `cho_duyet_tran` (BỎ 22/12/2026: đổi trần tự áp nếu đạt; cổng ghi `ceiling_change`, `ceiling_changed_types`; mô tả cũ) | lần tự học làm ĐỔI trần đang dùng của một loại lễ nó áp (kể cả lần đầu có trần tự tính khi lần đang dùng chưa lưu trần) -> HELD chờ duyệt MỘT lần; cổng ghi trần cũ -> mới từng loại (`ceiling_change`). Chỉ các loại được cổng so theo ngày mới áp trần mới (`ceiling.applies_to`); loại khác giữ trần đang dùng (`carried`), nên lần học cho Tết Dương không đổi trần Tết Âm và lý do TRAN_CHUA_TINH tính riêng từng loại. Chế độ cố định: không loại nào áp trần mới, mọi loại giữ trần đã lưu của lần đang dùng (chuyển sang Tự động sau đó không rơi về `max_increase`) |
| (a) | đổi ngày neo làm loại lễ đó tạm về x1,0: trạng thái có `relearn_types`, lần kiểm hằng ngày coi là đến hạn (NEO_DOI) |

Cổng gặp lỗi (ổ trống dưới 37 GB, không đọc được file...) -> HELD có `recheck`, học lại hôm sau. Ngân sách 4 GiB chỉ
tính phần đọc lại bắt buộc (force_reload); lần nạp ngày thiếu thông thường vẫn là một truy vấn có dry run và trần
`maximum_bytes_billed` riêng.

`GET /api/holiday-effect/runs` (mục `gate`) và `held_run` của trạng thái trả thêm: `change_pct` (tổng), `max_day_change`
(loại lễ, ngày, %, cách tính), `day_changes_top` (5 ngày đổi nhiều nhất), `ceiling_change` (trần cũ -> mới từng loại),
`forecast_date` (ngày của file Excel dùng để so); mỗi lần học có `ceiling_applies_to`; khi duyệt, `approve.ceiling_types`
ghi các loại được áp trần mới.

Lần học bấm tay không qua cổng (DONE ngay như 1.4.17).

## Tạm dừng D-0 để bảo trì (1.4.13)

D-0 là job giám sát phụ, không được làm chậm bản cài. Công tắc cấu hình CHỈ tạm dừng các mốc D-0 (job `D0_SYNC`); D-1,
huấn luyện tuần, job cuối ngày (`EOD_FORECAST_SNAPSHOT`, `ACTUAL_CLOSE`) và `FORECAST_REFRESH` không bị ảnh hưởng. Mặc
định KHÔNG tạm dừng: D-0 chạy đúng như trước.

- Cấu hình nhóm `schedule`: `d0_paused_until` (UTC ISO-8601, rỗng = không dừng) và `d0_paused_by` (ghi ai đặt). Lưu qua
  `settings_service` nên lịch sử cấu hình được giữ. Tối đa 6 giờ kể từ lúc đặt (dài hơn bị từ chối); HẾT HẠN LÀ TỰ CHẠY

  Tạm dừng D-0 tối đa 6 giờ, KHÔNG gia hạn tự động trong chuỗi cài (từ lúc sao lưu tới kiểm sau cài); phép so DB trước khi cài KHÔNG nới (chủ dự án 14/11/2026).
  LẠI, không cần ghi gì. Trình sửa cấu hình chung không đổi các trường này.
- Trong lúc dừng, mốc D-0 đến hạn được ghi SKIPPED `PAUSED_FOR_MAINTENANCE` và KHÔNG chạy bù sau đó (kể cả chính sách
  `d0_catchup_policy` = LATEST_ONCE); sau khi hết hạn các mốc kế tiếp chạy bình thường. "Chạy ngay" D-0 thủ công khi đang
  dừng bị từ chối với mã `D0_PAUSED` (409).
- Cửa sổ dừng `[từ, đến)` được lưu trong cấu hình (`d0_pause_windows`, giữ khoảng 15 ngày; `d0-resume` kết thúc cửa sổ
  đang mở tại thời điểm bấm). Mốc D-0 của ngày trước mà giờ mốc nằm trong một cửa sổ dừng cũng được ghi
  `PAUSED_FOR_MAINTENANCE` (không phải `MISSED_SLOT_NO_BACKFILL`) khi scheduler xét muộn (mở lại app sau nửa đêm hoặc sau
  khi hết hạn), nên chốt cài "tối đa 1 mốc lỡ" không đếm các mốc này. Job D-0 đang CHẠY lúc đặt lệnh dừng KHÔNG bị hủy
  (chốt cài vẫn chờ job đang chạy); job D-0 đang chờ thử lại (RETRY_WAIT, kể cả chạy tay) bị ghi SKIPPED
  `PAUSED_FOR_MAINTENANCE` nếu đến lượt trong lúc dừng.
- Chỉ mốc có giờ nằm TRONG cửa sổ dừng mới ghi `PAUSED_FOR_MAINTENANCE`; mốc lỡ thật TRƯỚC lúc dừng (app tắt) vẫn là
  `MISSED_SLOT_NO_BACKFILL` để chốt cài thấy. Trong lúc đang dừng scheduler không xếp lượt chạy bù (LATEST_ONCE). Các
  cửa sổ chồng lấn / liền kề được gộp, tối đa 50; đặt dừng khi đang dừng thì kéo dài (hoặc rút ngắn) cửa sổ đang mở,
  không thêm cửa sổ mới.
- Quay về 1.4.12 (rollback): bản đó KHÔNG biết tạm dừng nên D-0 chạy ngay theo lịch, và lần lưu cấu hình lịch kế tiếp
  của 1.4.12 bỏ 3 khóa mới (`d0_paused_until`, `d0_paused_by`, `d0_pause_windows`). Không có thay đổi schema nên không
  cần gỡ gì khác; trước khi rollback hãy `d0-resume` nếu muốn mốc D-0 chạy lại ngay.
- CLI: `python -m app.cli d0-pause --hours H [--by TEXT]` (H = 1..6, mặc định 6), `d0-resume [--by TEXT]`, `d0-status`
  (đang dừng?, đến lúc nào theo giờ Việt Nam, ai đặt, số phút còn lại; chỉ đọc). Mã thoát 0 = xong, 2 = từ chối.
  `d0-resume --expect-by TEXT` (API: `expect_by`) chỉ bật lại khi lệnh dừng đang có do chính `TEXT` đặt, nếu không từ chối
  `D0_PAUSE_NOT_OWNER` (409), không đổi gì; không có `--expect-by` là chủ dự án bật lại bằng tay như cũ.
- API (app đang chạy): `GET /api/d0/pause`, `POST /api/d0/pause {hours, by}`, `POST /api/d0/resume {by}`.
- Gói cài: `Tam-dung-D0.bat` (dừng 6 giờ, in giờ hết hạn) và `Bat-lai-D0.bat` (chạy lại ngay), gọi `scripts\d0-pause.ps1`
  và `scripts\d0-resume.ps1`.
