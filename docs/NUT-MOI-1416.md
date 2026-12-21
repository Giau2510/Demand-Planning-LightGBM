# Các nút và thẻ mới của bản 1.4.16: chạy bù, điều chỉnh, theo dõi

Tài liệu cho người dùng ứng dụng Demand Forecasting. Bản 1.4.16 đang chuẩn bị, CHƯA cài. Tại thời điểm viết (25/11/2026 tối):
mã đã viết xong, test đã viết NHƯNG CHƯA CHẠY; kết quả thật sẽ ghi ở Phần 3 (không có số test nào trong tài liệu này).
Nội dung dưới đây lấy từ chính mã đã viết (tệp route, giao diện, bảng thông báo lỗi), không phải từ thử nghiệm trên máy thật.
Chỗ nào chưa đọc thấy trong mã thì ghi "chưa kiểm". Chưa có ảnh chụp màn hình: mọi chỗ ghi "ảnh: bổ sung ở Phần 3".

## Kết luận trước

* Bản này thêm 2 thẻ chỉ xem ("Việc nặng", "Mô hình học theo tuần") và 2 nút MỚI chạy việc nặng: **học bù / học tuần mô hình**
  và **đánh dấu đơn đột biến (SPIKE_LINES)**, cả hai ở trang **Job & Scheduler** (`/jobs`). Thêm hộp xác nhận cho nút "Lưu"
  ở trang **Kết nối BigQuery** (`/bigquery`), nhãn tiếng Việt cho các loại việc, và 15 cài đặt mới (mục 7).
* Học xong KHÔNG đổi số đã phát hành. Muốn số mua hàng dùng mô hình mới, bạn phải bấm "Làm mới" ở trang Dự báo hằng ngày.
* Không có nút hủy giữa chừng và không có nút hoàn tác cho hai nút mới.
* Ứng dụng KHÔNG có đăng nhập: ai có đường dẫn đều bấm được. Chữ xác nhận chỉ chống bấm nhầm.

## Ba cảnh báo cần đọc trước khi bấm (nổi bật)

1. **SPIKE_LINES bị dừng giữa chừng hoặc lỗi KHÔNG làm đổi bộ cờ đột biến hiện hành (sửa ở lô S, 27/11/2026).**
   Cờ được tính xong trong bộ nhớ rồi thay MỘT lần, trọn vẹn, trong một giao dịch ghi (cờ của các ngày chạy, ngày mua
   kế tiếp, mốc `spike_flags_full`). Quá giới hạn thời gian hay lỗi: việc ghi FAILED và một cảnh báo `SPIKE_LINES_FAILED`,
   bộ cờ đang lưu giữ nguyên như của lần chạy thành công trước; nếu bị dừng ngay sau bước thay cờ thì chỉ bảng lượng vượt
   (`demand_excess_daily`, bảng dẫn xuất, SEL2 không đọc) chậm một lần chạy. Lần làm mới sau dùng cờ đang lưu (cờ của lần
   chạy trước tối đa 7 ngày vẫn dùng, cũ hơn thì không làm sạch). Cờ ghi dở do bản 1.4.15 trở về trước để lại được phát
   hiện (cảnh báo `SPIKE_FLAGS_PARTIAL`, một lần mỗi ngày); lần chạy thành công kế tiếp đưa bộ cờ về nhất quán (chạy lại
   đúng ngày đó thì tính lại mọi ngày đã bị ghi; chạy cho ngày sau thì vài ngày cũ nhất đã bị ghi giữ cờ đầy đủ tính cho
   ngày của lần bị dừng, chỉ được làm mới ngày mua kế tiếp). Bước thay cờ giữ khóa ghi của CSDL trong một khoảng chưa đo
   (ghi trong kết quả: `swap_seconds`; quá 20 giây có cảnh báo trong nhật ký); việc ghi khác chờ tối đa 30 giây.
   Nguồn: data-reviewer 25/11/2026; quy tắc "bộ cờ hiện hành" của chủ dự án 27/11/2026; `spike_lines.py`.
2. **Hai nút mới đổi mô hình / cờ, nên ảnh hưởng số mua hàng ở lần "Làm mới" sau.** Bản thân nút không đổi số đã công bố hay
   file Excel đã xuất. Nhưng mô hình học bù thay thế mô hình tuần trước cho các ngày của mốc đó (và 7 ngày kế tiếp khi tuần
   sau thiếu mô hình), cờ đột biến mới đổi số được làm sạch nếu `spike_cleaning` đang bật. Lần "Làm mới" kế tiếp (bạn tự bấm,
   hoặc lịch tự chạy ở ngày hôm sau) sẽ dùng chúng.
3. **Đã quyết (chủ dự án, 25/11/2026, bằng văn bản): hai nút này hiển thị và dùng được NGAY, KHÔNG có công tắc.** Chủ dự án MIỄN
   quy tắc §16 "công tắc mặc định TẮT" cho `POST /api/training/week/run` và `POST /api/spike-lines/run` (như đã miễn 23/11 cho hai nút
   khác). Mọi chốt khác giữ nguyên (mục 1): xem trước, chữ xác nhận, lý do, kiểm job đang chạy, RAM vật lý + commit, khung giờ cấm, banner không có đăng nhập.

## 1. Chốt chung của hai nút chạy việc nặng

Cùng khung với các nút ghi của bản 1.4.15 (xem [CAI-DAT-NANG-CAO.md](CAI-DAT-NANG-CAO.md) mục 1), cộng thêm:

1. **Xem trước không ghi gì** (không tạo dòng việc, không ghi nhật ký). Chỉ khi mọi điều kiện chặn đạt mới hiện phần xác nhận.
2. **Gõ chữ xác nhận của hôm nay** (ngày Việt Nam): học bù = `HOC-BU-<ngày>`, đánh dấu đột biến = `CHAY-SPIKE-<ngày>`; cộng
   **lý do từ 10 ký tự** (nhật ký giữ tối đa 500 ký tự). Sai chữ / lý do ngắn: `CONFIRM_REQUIRED_1416`, kèm chữ đúng, chưa làm gì.
3. **Máy chủ kiểm lại mọi điều kiện lúc bấm** (không tin màn hình), trong một khóa "mỗi lần một nút": hai lần bấm cùng lúc
   không bao giờ cùng qua. Không lấy được khóa trong 5 giây: `HEAVY_JOB_RUNNING`.
4. **Khóa vận hành** (`OPS_LOCK` / `HEAVY_LOCK`): có tệp khóa thì từ chối (`OPS_LOCK_PRESENT`). Trên máy KHÔNG đặt biến môi
   trường `DF_OPS_LOCK` / `DF_HEAVY_LOCK` / `DF_RUN_DIR` và không có thư mục `run` suy ra từ thư mục dữ liệu, khóa KHÔNG được kiểm:
   màn hình hiện dòng "Khóa vận hành không được kiểm trên máy này — bạn tự kiểm" (ví dụ chạy `scripts\ops\trang_thai.py`).
   Nếu không có biến nhưng có thư mục `run` suy ra được thì vẫn kiểm (nguồn "derived").
5. **Banner "Ứng dụng không có đăng nhập"** hiện ở mọi thẻ có nút ghi.
6. **Mỗi lúc một việc nặng** (`HEAVY_JOB_RUNNING`): đang có việc nặng (học, làm mới dự báo, huấn luyện cũ, bổ sung khoảng dự
   báo, SPIKE_LINES) chạy hoặc chờ chạy lại thì từ chối. Một dòng việc cũ còn ghi "đang chạy" mà không tiến trình nào chạy nó
   (dòng ma, sau khi ứng dụng dừng) không chặn ở bước kiểm, nhưng nếu hệ thống trả về chính dòng đó thì từ chối
   `HEAVY_JOB_GHOST_ROW` (khởi động lại ứng dụng để dọn dòng, rồi thử lại).
7. **Chặn khung giờ vận hành 23:45–00:15 và 00:45–03:45** (giờ Việt Nam, giờ cuối không tính): `FORBIDDEN_WINDOW`.
8. **Kiểm bộ nhớ**: RAM vật lý trống phải đạt `schedule.ops_min_free_ram_mb` (mặc định **3072** MB) và commit trống phải đạt
   `schedule.ops_min_free_commit_mb` (mặc định **5120** MB): `LOW_FREE_RAM`, `LOW_FREE_COMMIT`. Riêng nút SPIKE_LINES, ngưỡng
   commit là số lớn hơn giữa `ops_min_free_commit_mb` và `sel2_pipeline.min_commit_mb` (mặc định 3072). Số đo không đọc được
   thì KHÔNG chặn, hiện "Không đo được (không chặn)": bạn tự xem bộ nhớ trước khi bấm. Gốc của hai mức mặc định: quy tắc chủ dự án
   30/10/2026 (commit trống ≥ 5 GB, RAM trống ≥ 3 GB trước khi chạy việc nặng).
9. **Bộ chạy còn kiểm riêng** sau khi bạn bấm (đo bộ nhớ theo các lần chạy trước của chính loại việc đó, nhân 1,25) và khóa
   loại việc: việc không bắt đầu được thì kết thúc FAILED / SKIPPED, KHÔNG chờ chạy lại (sửa lỗi của bản này; lịch tự động
   cũng không chạy lại việc tay). Bạn bấm lại sau. Đọc từ `runner.py`; chạy thật: chưa kiểm.
10. **Nhật ký**: mỗi lần bấm ghi một dòng (`TRAIN_WEEK_RUN` hoặc `SPIKE_RUN`) vào nhật ký kiểm toán của ứng dụng. Nếu việc đã
    chạy mà dòng nhật ký không ghi được, câu trả lời nói rõ "không ghi được dòng nhật ký" (việc vẫn chạy, không bấm lại).

## 2. Hai thẻ chỉ xem (trang Job & Scheduler, `/jobs`)

Thứ tự các thẻ trên trang: Việc nặng, Học bù / học tuần mô hình, Mô hình học theo tuần, Ước lượng SPIKE_LINES (có từ 1.4.15),
Đánh dấu đơn đột biến. Ảnh: bổ sung ở Phần 3.

### 2.1 Thẻ "Việc nặng"

* **Để làm gì**: một chỗ xem "máy đang bận gì, việc hôm nay đang chờ gì, bộ nhớ có đủ không". Chỉ đọc, không tự tải lại: bấm
  "Tải lại". (Dữ liệu: `GET /api/heavy-work`.)
* **Gồm**: việc nặng đang chạy / chờ (loại, trạng thái, đã chạy bao lâu, bước, lý do, lần thử lại); các dòng việc cũ bị bỏ qua
  vì không tiến trình nào chạy chúng; việc hôm nay đang chờ gì (học tuần / học bù và làm mới dự báo, theo đúng điều kiện của
  lịch: chờ D-1, chờ SPIKE_LINES tới mốc chờ, chờ lượt học tuần, chờ Excel, quãng nghỉ giữa hai lần thử làm mới; hoặc "lịch
  sẽ KHÔNG chạy lại hôm nay"); RAM vật lý trống và commit trống so với ngưỡng; khung giờ vận hành; trạng thái tệp khóa.
* **Không làm gì**: không bắt đầu, không dừng, không lên lịch việc nào.

### 2.2 Thẻ "Mô hình học theo tuần"

* **Để làm gì**: trả lời "mốc học tuần này đã học đủ 3 mô hình LightGBM (MOC, V33_L112, V36_two_stage) chưa, và học bằng cách
  nào". Mặc định 8 mốc gần nhất (`GET /api/training/weekly-models?weeks=8`, cho phép 1–26).
* **Gồm**: mỗi mốc (thứ học tuần trong cài đặt `retrain_weekday`, mặc định thứ Hai): Đủ / Thiếu / Lỗi / Đang học; từng mô hình
  với trạng thái, giờ xong, thời lượng, RAM đỉnh, số lần thử, dấu "có thể đã dừng giữa chừng" (dòng "đang học" quá lâu); nguồn:
  Lịch tuần / Lịch học bù / Tay trên giao diện / Dòng lệnh / Không rõ; cột cuối: những ngày trong tuần của mốc mà bản dự báo đã
  công bố mang cờ `MODEL_PREV_WEEK`, tức hôm đó mô hình của mốc CHƯA có nên dùng mô hình tuần trước (ngày đã chạy lại sau
  khi học xong thì không tính).
* **Chú ý**: một mô hình đã có lần học THÀNH CÔNG thì hiện "Xong" dù lần thử sau lỗi. Chưa có nguồn dữ liệu đang dùng /
  SEL2 tắt: thẻ nói rõ (không có mốc để hiện).
* **Dòng tuổi mô hình (lô J, chỉ xem, `GET /api/model-age-status`)**: ngay dưới lời giới thiệu của thẻ. CẢNH BÁO khi một mô
  hình thiếu cả bản của tuần này lẫn các tuần cũ hơn được phép dùng (lượt dự báo hôm nay đã / sẽ lỗi `SEL2_NO_MODEL`); dòng
  THÔNG TIN khi chỉ thiếu bản tuần này (dự báo dùng mô hình cũ hơn, cờ `MODEL_PREV_WEEK`). Không hiện gì khi đủ, khi SEL2 tắt
  hoặc nguồn không phải BigQuery. Tuổi tối đa là cài đặt `sel2_pipeline.model_max_age_days` (mục 7).

## 3. Nút "Học bù / học tuần mô hình" (trang Job & Scheduler, `/jobs`)

* **Để làm gì**: học 3 mô hình LightGBM của một mốc tuần mà lịch bỏ lỡ (ví dụ thứ Hai máy ngủ hoặc việc lỗi). Chạy như một
  việc nặng ở nền qua bộ chạy việc của ứng dụng: một dòng việc loại `CANDIDATE_TRAIN`, mã `CANDIDATE_TRAIN:MANUAL:<mã>`.
* **Các bước bấm**:
  1. Chọn mốc trong danh sách 8 mốc gần nhất (mặc định: mốc mới nhất chưa đủ). Bấm **Xem trước**.
  2. Đọc bảng điều kiện (Đạt / Chặn / Không đo được / Thông tin), danh sách mô hình của mốc (đã xong sẽ bỏ qua, thiếu, lần
     cuối lỗi), ước tính (trung vị thời gian học và RAM đỉnh của tối đa 6 lần học thành công gần nhất của từng mô hình thiếu, trên
     máy này; chưa đo được thì ghi "chưa có số đo", không đoán; CHƯA gồm thời gian nạp dữ liệu), giới hạn thời gian của việc.
  3. Đọc phần "Điều gì xảy ra / không xảy ra". Nếu "Đủ điều kiện", gõ `HOC-BU-<ngày>` và lý do, bấm **Chạy học**.
  4. Theo dõi ở thẻ "Việc nặng" và bảng "Mô hình học theo tuần" (bấm Tải lại của chúng). Học xong: bấm "Làm mới" ở Dự báo hằng
     ngày nếu muốn dùng mô hình mới (có đường dẫn sẵn trên thẻ).
* **Điều kiện bị chặn và mã lỗi bạn sẽ thấy** (kèm câu tiếng Việt):

| Mã | Khi nào |
|---|---|
| `TRAIN_WEEK_ORIGIN_INVALID` / `_WRONG_WEEKDAY` / `_IN_FUTURE` / `_TOO_OLD` | Ngày mốc sai dạng, không đúng thứ học tuần, ở tương lai, hoặc cũ hơn 8 mốc gần nhất |
| `TRAIN_WEEK_SEL2_OFF`, `TRAIN_WEEK_SOURCE_NOT_BIGQUERY`, `TRAIN_WEEK_NO_ACTIVE_SCOPE` | SEL2 tắt; nguồn đang dùng không phải BIGQUERY; chưa có phạm vi dữ liệu đang dùng |
| `TRAIN_WEEK_NOTHING_TO_DO` | Mốc đã học đủ cả 3 mô hình: không có gì để bù |
| `TRAIN_WEEK_WAITS_FOR_D1` | Mốc là HÔM NAY và D-1 hôm nay chưa thành công |
| `TRAIN_WEEK_TODAY_LEFT_TO_SCHEDULE` | Mốc là HÔM NAY: lịch tự học. Nút chỉ mở khi đồng thời lượt học tuần của lịch hôm nay đã LỖI, SPIKE_LINES hôm nay đã kết thúc và Excel hôm nay đã có |
| `TRAIN_WEEK_WAITS_FOR_EXCEL` | Mốc trước hôm nay: chưa có Excel hôm nay và chưa tới `export_deadline` (lượt làm mới buổi sáng đi trước) |
| `TRAIN_WEEK_WAITS_FOR_SPIKE` | Mốc trước hôm nay: hôm nay chưa có dự báo công bố và SPIKE_LINES hôm nay đang chạy / chờ chưa quá mốc chờ (`spike_wait_max_minutes`) |
| `OPS_LOCK_PRESENT`, `HEAVY_JOB_RUNNING`, `FORBIDDEN_WINDOW`, `LOW_FREE_RAM`, `LOW_FREE_COMMIT`, `HEAVY_JOB_GHOST_ROW` | Chốt chung ở mục 1 |
| `CONFIRM_REQUIRED_1416` | Sai chữ xác nhận hoặc lý do dưới 10 ký tự |
| `TRAIN_WEEK_ALREADY_ACTIVE` | (không phải lỗi) đang có một lần học chờ / chạy: không tạo lần thứ hai, hiện mã việc và mốc của nó |

* **Điều xảy ra**: một việc nền học các mô hình còn thiếu của mốc (mô hình ghi vào `models\sel2\<mã phạm vi>\<ngày mốc>`).
  Mô hình đã học xong của mốc được BỎ QUA nên bấm lại là an toàn. Giới hạn thời gian của việc = `sel2_pipeline.train_timeout_seconds`
  (kiểm kê ghi mặc định 10.800 giây) + `sel2_pipeline.job_margin_seconds` (120 giây); thẻ hiện số thật trên máy bạn.
  Mô hình của mốc dùng cho 7 ngày từ ngày mốc, và thay cho 7 ngày sau đó khi tuần kế tiếp còn thiếu mô hình; xem trước cho biết
  những ngày đó đã qua hết (học bù không đổi dự báo các ngày tới) hay còn tới.
* **Điều KHÔNG xảy ra**:
  * Không đổi số dự báo đã công bố và file Excel đã xuất.
  * Học tay KHÔNG tự kích hoạt lần chạy lại hôm nay của lịch (lịch chỉ nhận ra lần học theo mã của chính nó): phải bấm "Làm mới".
  * Không có nút hủy giữa chừng (ứng dụng chưa có lệnh hủy việc): việc dừng khi xong, khi lỗi, hoặc khi hết giới hạn thời gian.
  * Không có nút xóa mô hình / hoàn tác. Mô hình học thêm không đổi số đã công bố; mô hình thừa chỉ được dùng khi bạn "Làm mới".
  * Luồng học của lịch (`schedule.train_enabled`) đang tắt không ngăn nút này chạy (như mọi việc chạy tay); thẻ ghi
    "Thông tin" ở dòng đó.
* **Với mốc của tuần hiện tại**: lịch tự học / học bù mốc này; bấm tay chỉ cần khi lịch không làm (thẻ hiện trạng thái lịch).

## 4. Nút "Đánh dấu đơn đột biến (SPIKE_LINES)" (trang Job & Scheduler, `/jobs`)

* **Để làm gì**: chạy bước đọc dòng đơn SO và đánh dấu đơn đột biến (theo từng khách, từng dòng đơn) cho **HÔM NAY**, để bù
  lượt đêm bị lỡ hoặc bị dừng. Chạy như một việc nền loại `SPIKE_LINES`, mã `SPIKE_LINES:MANUAL:<mã>` (lịch tự động không thấy
  mã này; nếu hôm nay lịch chưa có dòng SPIKE_LINES của nó, lịch vẫn tự chạy lần của nó sau D-1).
* **Các bước bấm**:
  1. Để trống ngày (= hôm nay, giờ Việt Nam). Có thể tích "Kèm ước lượng BigQuery" (một lần chạy thử, không đọc dòng nào,
     không tính tiền). Bấm **Xem trước**.
  2. Đọc bảng điều kiện, các lần chạy đã có của ngày, ước tính thời lượng (trung vị các lần thành công gần nhất, chưa có thì
     "chưa có số đo"), giới hạn thời gian, ước lượng BigQuery nếu có (vượt trần byte thì lần chạy thật sẽ bị BigQuery từ chối).
  3. Đọc "Điều gì xảy ra / không xảy ra". Nếu không còn dòng chặn, gõ `CHAY-SPIKE-<ngày>` và lý do, bấm **Chạy đánh dấu**.
  4. Theo dõi ở thẻ "Việc nặng". Xong: bấm "Làm mới" ở Dự báo hằng ngày nếu muốn số dự báo dùng cờ mới.
* **Điều kiện bị chặn và mã lỗi**:

| Mã | Khi nào |
|---|---|
| `SPIKE_RUN_INVALID_DATE`, `SPIKE_RUN_DATE_IN_FUTURE`, `SPIKE_RUN_DATE_TOO_OLD` | Chỉ chạy cho HÔM NAY: ngày khác bị từ chối (chạy cho ngày cũ sẽ ghi đè cờ và bảng lượng vượt bằng số liệu cũ hơn) |
| `SPIKE_RUN_SEL2_OFF`, `SPIKE_RUN_SOURCE_NOT_BIGQUERY`, `SPIKE_LINES_NO_CUSTOMER` | SEL2 tắt; nguồn không phải BIGQUERY; chưa cấu hình cột mã khách hàng |
| `SPIKE_RUN_D1_NOT_DONE` | D-1 của ngày này chưa thành công |
| `SPIKE_RUN_NO_FULL_RUN` | Phạm vi chưa có lần đánh dấu đủ toàn lịch sử; chế độ `--initial` KHÔNG có trên giao diện (làm bằng dòng lệnh / bộ chạy) |
| `SPIKE_RUN_NEWER_FLAGS`, `SPIKE_RUN_FLAGS_UNREADABLE` | Cờ đã được tính cho một ngày SAU ngày chọn, hoặc không đọc được mốc ngày của cờ đã lưu (chặn cho chắc) |
| `SPIKE_RUN_BUSY_TODAY` | Hôm nay đang có việc SPIKE_LINES, làm mới dự báo hoặc học mô hình chờ / đang chạy: chạy chen sẽ đảo thứ tự của lịch |
| `OPS_LOCK_PRESENT`, `HEAVY_JOB_RUNNING`, `FORBIDDEN_WINDOW`, `LOW_FREE_RAM`, `LOW_FREE_COMMIT`, `HEAVY_JOB_GHOST_ROW` | Chốt chung ở mục 1 |
| `CONFIRM_REQUIRED_1416` | Sai chữ xác nhận hoặc lý do dưới 10 ký tự |
| `SPIKE_RUN_ALREADY_ACTIVE` | (không phải lỗi) đã có một việc SPIKE_LINES chạy / chờ: không tạo việc thứ hai |

* **Điều xảy ra** (theo bảng "Điều gì xảy ra" của chính nút): đọc lại dòng đơn SO từ BigQuery (chỉ đọc, chạy thử trước, có trần
  byte) từ ngày cuối trong bộ đệm trừ số ngày dữ liệu trễ tới hôm qua và thay các ngày đó trong bộ đệm; tính lại cờ đột biến
  của 30 ngày gần nhất (thay thế, không cộng dồn); thay toàn bộ bảng lượng vượt theo ngày chọn. Chạy lại cùng ngày: ghi lại,
  không cộng dồn; cùng dữ liệu nguồn thì cùng kết quả (chưa kiểm bằng phép đo). Chạy đủ cho hôm nay đưa cờ ghi dở do
  bản 1.4.15 trở về trước để lại về nhất quán (vài ngày cũ nhất có thể giữ cờ tính cho ngày của lần bị dừng: xem cảnh báo
  số 1); từ 1.4.16 lần bị dừng giữa chừng không đổi bộ cờ hiện hành. Giới hạn thời gian: `sel2_pipeline.spike_timeout_seconds` (mặc định 2700 giây) cộng
  `job_margin_seconds` (120 giây); thẻ hiện số thật.
* **Điều KHÔNG xảy ra**:
  * Không đổi số dự báo và file Excel đã công bố (bước này không ghi bảng dự báo). Nếu `spike_cleaning` đang TẮT thì cờ chỉ được
    lưu, số dự báo không dùng chúng.
  * Không có nút hủy giữa chừng, không có nút hoàn tác. Nếu lần này bị dừng giữa chừng: xem cảnh báo số 1 ở đầu tài liệu.
  * Không có chế độ chạy đủ toàn lịch sử (`--initial`).
  * Mỗi lúc một việc nặng: trong lúc chạy, việc nặng khác (học, làm mới dự báo) phải chờ.

### 4b. Thẻ "Độ phủ cờ đơn đột biến" (chỉ xem, ngay trên nút ở mục 4)

* **Để làm gì**: cho biết cờ đột biến đã lưu có phủ đủ cửa sổ dữ liệu của mô hình không, để phát hiện trường hợp bước SPIKE_LINES
  chạy rất ngắn (ví dụ 2 phút 42 giây trên máy chủ của kỹ thuật) vì thiếu cờ lịch sử. Không ghi gì, không gọi BigQuery, không có nút ghi.
* **Số liệu** (chỉ ngày và số đếm): cửa sổ dữ liệu; dòng đơn lưu tạm (ngày đầu / cuối, số ngày, số SKU x kho); cờ đã lưu (ngày đầu / cuối,
  số ngày có cờ, số SKU x kho, số dòng); dấu "đã đánh dấu đủ lịch sử"; tuổi của cờ mới nhất; các tỷ lệ phủ. Ngày không có dòng cờ là
  BÌNH THƯỜNG (chỉ dòng đơn bất thường mới có cờ), nên tỷ lệ tính theo KHOẢNG NGÀY của dấu, không theo số ngày có dòng cờ. "Phủ cửa sổ dữ
  liệu" thấp hơn 100 % là do thiết kế (bộ nhớ đệm chỉ giữ 210 ngày), không phải lỗi.
* **Cảnh báo** (ngưỡng là điểm xuất phát, chưa chỉnh theo dữ liệu): thiếu dấu (`NO_MARKER`); chưa có cờ nào (`NO_FLAGS`); cờ bị ghi dở
  (`PARTIAL`); cờ mới nhất cũ quá 2 ngày (`STALE`); lịch sử ngắn hơn thiết kế (`SHORT_HISTORY`: cờ bắt đầu muộn hơn 7 ngày so với thiết kế,
  hoặc bộ nhớ đệm ngắn dưới 80 % thiết kế); quá ít SKU x kho có cờ (`LOW_SKU_COVERAGE`: dưới 5 %, chỉ xét khi có từ 100 SKU x kho). Mỗi
  cảnh báo ghi việc cần làm. Thiếu dấu hoặc thiếu lịch sử thì nút ở mục 4 KHÔNG bù được: báo kỹ thuật.
* Số liệu cờ chỉ đếm bộ cờ mà mô hình đọc (cùng logic và số ngày lịch sử). Số SKU x kho của dòng đơn lưu tạm chỉ đếm tối đa 1000 kho:
  vượt thì câu trả lời ghi `truncated` (số chưa đủ), không tính tỷ lệ SKU x kho và không xét `LOW_SKU_COVERAGE`.
* Nguồn dữ liệu không phải BigQuery: thẻ ghi "Không áp dụng".
* API: `GET /api/spike-coverage` (agent được phép gọi vì chỉ đọc).

## 5. Hộp xác nhận nút "Lưu" trang "Kết nối BigQuery" (`/bigquery`)

* **Để làm gì**: nút "Lưu" ghi cả phần cài đặt kết nối BigQuery của máy này, nên giờ phải xác nhận.
* **Các bước**: sửa trường, bấm **Lưu** → hộp xác nhận liệt kê CHỈ các trường đã đổi (giá trị hiện tại → giá trị sẽ lưu) → gõ
  `LUU-KET-NOI-<ngày>` → **Xác nhận lưu**. Không gõ đúng thì nút xác nhận bị khóa.
* **Cảnh báo "tắt chế độ sản xuất"**: nếu chế độ sản xuất BigQuery đang BẬT và bạn đổi một trường kết nối (dự án, dataset, vị
  trí, bảng nguồn, ánh xạ cột, cách đăng nhập, tệp service account, múi giờ cột tạo, cột phân vùng, ngày bắt đầu lịch sử,
  chính sách dòng trùng, ...), hộp hiện khung đỏ: máy chủ tự TẮT chế độ sản xuất (quy tắc có từ trước, `PUT /api/settings/bigquery`).
  Khi đó các luồng dùng BigQuery (D-1, D-0, làm mới dự báo, học mô hình khi nguồn đang dùng là BigQuery) báo `SOURCE_NOT_READY`
  và không chạy thật cho tới khi bạn chạy "Kiểm tra dữ liệu toàn kỳ" rồi "Kích hoạt chế độ sản xuất". Nguồn dữ liệu đang
  dùng được giữ nguyên.
* **Bấm "Lưu" khi không đổi gì**: KHÔNG gửi gì lên máy chủ; màn hình ghi "Không có thay đổi".
* **Chú ý**: chữ xác nhận chỉ được kiểm ở màn hình (đọc từ `BigQuery.tsx`); yêu cầu gửi lên vẫn như cũ. Ứng dụng không có đăng
  nhập nên hộp này chỉ chống bấm nhầm. Ảnh: bổ sung ở Phần 3.

## 6. Nhãn loại việc ở danh sách việc

Danh sách việc (trang Job & Scheduler) có nhãn tiếng Việt cho `CANDIDATE_TRAIN` ("Học mô hình theo tuần (học tuần / học bù)");
bộ lọc loại việc có thêm `CANDIDATE_TRAIN`, `SPIKE_LINES`, `FORECAST_REFRESH`, `FORECAST_EXPORT`, `ACCURACY_REPORT`.
Sửa lỗi bộ chạy / lịch: việc tay `CANDIDATE_TRAIN` / `SPIKE_LINES` không bao giờ chờ chạy lại và lịch không chạy lại chúng; các việc
tay khác không đổi.

## 7. Cài đặt mới (chỉnh ở Cài đặt nâng cao)

15 cài đặt trước đây là hằng số trong mã. Mặc định bằng đúng hằng số cũ: không đổi gì cho tới khi bạn lưu giá trị khác.
Cả 15 ở mức HIGH: lưu cần chữ `DOI-CAI-DAT-AN-<ngày>` + lý do (xem CAI-DAT-NANG-CAO.md mục 2). Khóa dưới `schedule` / `sel2_pipeline`.

| Khóa | Mặc định | Khoảng | Dùng để |
|---|---|---|---|
| `schedule.ops_min_free_ram_mb` | 3072 | 512–262144 | RAM trống tối thiểu để nút việc nặng bắt đầu (MB) |
| `schedule.ops_min_free_commit_mb` | 5120 | 512–262144 | Commit trống tối thiểu để nút việc nặng bắt đầu (MB) |
| `schedule.ops_held_max_lines` | 450 | 1–50000 | Số dòng tối đa mỗi lần "Nhả dòng bị giữ" |
| `schedule.ops_held_max_units` | 6000 | 1–5.000.000 | Số đơn vị tối đa mỗi lần nhả |
| `schedule.ops_held_daily_max_releases` | 3 | 1–50 | Số lần nhả tối đa mỗi ngày (giờ Việt Nam) |
| `schedule.ops_held_daily_max_lines` | 1350 | 1–500000 | Số dòng nhả tối đa mỗi ngày |
| `schedule.ops_open_hours_max_days` | 60 | 1–365 | Số ngày tối đa mỗi lần "Đọc lại giờ mở bán" |
| `schedule.ops_rollback_max_entries` | 20000 | 100–200000 | Số mục nhật ký tối đa của một lần đồng bộ để "Quay lại lần đồng bộ" |
| `schedule.ops_blocked_windows` | `23:45-00:15,00:45-03:45` | tối đa 6 khung | 1.4.18: các khung giờ (giờ Việt Nam) trong đó các nút việc nặng bị chặn; viết `HH:MM-HH:MM`, nhiều khung cách nhau dấu phẩy; khung qua nửa đêm hợp lệ (giờ bắt đầu khác giờ kết thúc, không lặp khung). **Để trống = không nút nào bị chặn theo giờ** |
| `sel2_pipeline.spike_timeout_seconds` | 2700 | 300–14400 | Giới hạn thời gian bước SPIKE_LINES hằng đêm / nút tay (giây) |
| `sel2_pipeline.spike_first_run_timeout_seconds` | 7200 | 600–43200 | Giới hạn lần SPIKE_LINES đầu tiên của một phạm vi (giây); không được nhỏ hơn `spike_timeout_seconds` khi lưu |
| `sel2_pipeline.spike_wait_max_minutes` | 45 | 5–720 | Làm mới dự báo / học chờ SPIKE_LINES tối đa bao lâu (phút) |
| `sel2_pipeline.min_commit_mb` | 3072 | 512–65536 | Commit trống tối thiểu: một giá trị cho ba chốt (trước mỗi lần học, trước SPIKE_LINES, chạy dự báo trong ngày song song lúc đang học) |
| `sel2_pipeline.day_min_commit_mb` | 1500 | 256–65536 | Commit trống tối thiểu để lượt dự báo SEL2 hằng ngày bắt đầu |
| `sel2_pipeline.job_margin_seconds` | 120 | 30–1800 | Số giây bộ chạy cộng vào giới hạn của việc học và SPIKE_LINES trước khi tự ghi TIMEOUT |
| `sel2_pipeline.model_max_age_days` (lô J) | 7 | 7, 14, 21, 28 | Tuổi tối đa (ngày, tính từ ngày học lại của tuần) của mô hình LightGBM được dùng khi mô hình tuần này chưa có. 7 = chỉ mô hình tuần trước (như trước giờ). Tăng = ít lỗi `SEL2_NO_MODEL` hơn nhưng số dự báo có thể lấy từ dữ liệu cũ tới 4 tuần (vẫn gắn `MODEL_PREV_WEEK`); trên 28 không cho vì mô hình quá cũ |

Đặt cao hay thấp có hậu quả riêng (mô tả đầy đủ tiếng Việt / tiếng Anh nằm ngay trên trang Cài đặt nâng cao). Đáng chú ý:
đặt `spike_timeout_seconds` THẤP làm đêm chậm bị dừng GIỮA CHỪNG: bộ cờ đang lưu giữ nguyên nhưng cũ dần (xem cảnh báo số 1); đặt ngưỡng bộ nhớ CAO làm việc không bao giờ bắt đầu;
đặt THẤP làm máy dễ hết bộ nhớ và việc hỏng giữa chừng.

## 8. Việc HOÃN (không có trong bản 1.4.16)

| Mục | Làm tạm bằng cách |
|---|---|
| H1 `sel2-bootstrap` (học nhiều ngày) từ giao diện | Dòng lệnh `app.cli sel2-bootstrap --days N` qua bộ chạy / tech |
| H2 Các lệnh CLI ghi dữ liệu: `attest-training-data`, `history-reconcile`, `eod-retention`, `actual-finalize`, `sel2-replay`, `sel2-published-backfill`, `product-names-refresh`, `sel2-avg-read` | Dòng lệnh như hiện nay |
| H3 `history-check` | Dòng lệnh |
| H4 SPIKE_LINES `--initial` (chạy đủ toàn lịch sử) | Dòng lệnh / bộ chạy |
| H5 Mở ô `window_start_date` | Ô vẫn KHÓA (xem CAI-DAT-NANG-CAO.md mục 3) |
| H6 `runner_alarm` gia hạn D-0 | Giữ hạn 8 giờ (đổi hạn D-0 cần chủ dự án duyệt riêng) |
| H7 Hệ số bộ nhớ nội bộ (`MEMORY_MARGIN` 1,25, `MEMORY_HISTORY_RUNS` 10) | Giữ hằng cứng |
| H8 Khóa vận hành trên máy không đặt biến môi trường | Dòng "Khóa vận hành không được kiểm trên máy này"; bạn tự kiểm bằng `trang_thai.py` |
| H9 Bước xuất Excel trong chuỗi cài (`cai_1416`) | ExcelGuard đã đăng ký |

Nguồn: `reports\bao-cao\KIEM_KE_UI_1416_20261125.md` mục 0 (có thể giảm khi làm; chốt cuối ở báo cáo Phần 3).

## 9. Lưu ý bảo mật

* Ứng dụng KHÔNG có đăng nhập: ai mở được ứng dụng là bấm được hai nút mới. Không chia sẻ đường dẫn có quyền ghi.
* Agent (Claude Code và các agent khác) KHÔNG gọi hai API ghi mới trên ứng dụng hoặc CSDL thật: `POST /api/training/week/run`,
  `POST /api/spike-lines/run`. Đề xuất sửa quy tắc nằm ở `docs\DE_XUAT_SUA_QUY_TAC_1416.md` (chưa áp dụng; chờ chủ dự án duyệt).
  Hai API xem trước (`/api/training/week/preview`, `/api/spike-lines/run/preview`) và hai API GET không ghi gì; xem trước SPIKE_LINES
  gọi BigQuery chỉ khi tích "Kèm ước lượng" (chạy thử, có trần byte).
