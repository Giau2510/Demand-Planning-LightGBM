# Kiến trúc & luồng dữ liệu

```
Trình duyệt ──HTTP 127.0.0.1:8765──► FastAPI (1 tiến trình Python trên Windows)
                                     ├─ /api/*            REST + JSON (schema Pydantic)
                                     ├─ /                 UI React đã build (web/ hoặc frontend/dist)
                                     ├─ Scheduler thread  (jobs/scheduler.py) ─► runner (lock, retry, timeout)
                                     └─ SQLite WAL        %LOCALAPPDATA%\DemandForecast\db\app.db
                                                    ▲
             BigQuery (chỉ đọc, dry-run + giới hạn bytes) ┘
```

## Stack

| Lớp | Công nghệ | Lý do |
|---|---|---|
| Backend | Python 3.14, FastAPI 0.143, Uvicorn | Một tiến trình, dễ đóng gói trên Windows |
| ML | LightGBM 4.7 (wheel chính thức), NumPy, pandas | scikit-learn không được dùng (backtest/metrics tự viết, giảm dung lượng gói) |
| DB | SQLite (WAL) + migration SQL có phiên bản | Không cần cài DB server |
| Excel | openpyxl (read-only, data_only, không macro) | |
| BigQuery | google-cloud-bigquery + OAuth trong ứng dụng (1.1.6) hoặc ADC | Chỉ đọc |
| Frontend | React 18 + TypeScript + Vite, biểu đồ SVG tự viết | Ít dependency |
| Đóng gói | Python embeddable (python.org) + wheels + UI build | Máy đích không cần Python/Node |

## Module backend (`backend/app`)

| Module | Trách nhiệm |
|---|---|
| `paths.py` | Nguồn duy nhất cho mọi đường dẫn (env > `storage.json` > mặc định), kiểm tra quyền ghi, chặn tạo DB trống — xem [LUU-TRU.md](LUU-TRU.md) |
| `storage_migrate.py` | Di chuyển thư mục lưu trữ có backup xác minh + rollback |
| `diagnostics.py` | Báo cáo chẩn đoán không chứa secret |
| `db.py`, `migrations/` | Kết nối, transaction, migration có backup trước, audit, alert |
| `settings_service.py` | Cấu hình tập trung có validation (Pydantic) + lịch sử; không chứa secret |
| `messages.py` | Danh mục mã lỗi/trạng thái song ngữ (`/api/messages`) |
| `data/schema.py` | Schema tạm thời, gợi ý ánh xạ (chỉ khớp chính xác/bí danh) |
| `data/validation.py` | Chuẩn hóa + kiểm định dòng dùng chung cho mọi nguồn |
| `data/excel_io.py` | Đọc .xlsx an toàn, file mẫu, báo cáo lỗi |
| `data/importer.py` | Vòng đời lô: upload → validate (PENDING_REVIEW) → confirm/cancel, thay thế, xóa |
| `data/demo.py` | Sinh dữ liệu DEMO + file mẫu |
| `data/demand.py` | Scope (1 bộ dữ liệu), tổng hợp `demand_daily`, fingerprint |
| `data/quality.py` | Báo cáo chất lượng dữ liệu cấp bộ dữ liệu |
| `ml/features.py` | Panel + `features_at` (không rò rỉ) |
| `ml/model.py` | Huấn luyện, phân loại dự phòng, dự báo đệ quy, backtest walk-forward |
| `ml/metrics.py` | WAPE, MAE, bias, MAPE |
| `ml/pipeline.py` | Huấn luyện → backtest → quality gate → publish bất biến |
| `sync.py` | Đồng bộ D-1 (BigQuery) và snapshot D0 |
| `bq/connector.py` | Kết nối, schema, ánh xạ, preview, profile, truy vấn tổng hợp (có fake client cho test) |
| `jobs/runner.py`, `jobs/scheduler.py` | Thực thi job và lập lịch, catch-up |
| `security.py` | Host allow-list, chống CSRF, token tắt ứng dụng |
| `backup.py`, `cli.py` | Sao lưu/khôi phục, lệnh `serve/migrate/backup/restore/check-env/data-check` |
| `data_checks.py` | Kiểm tra bất biến dữ liệu chỉ đọc (`app.cli data-check`) — xem [DATA-MODEL.md](DATA-MODEL.md) |
| `bq/oauth.py`, `bq/secret_store.py`, `bq/sql_guard.py`, `bq/sql_sources.py` | Đăng nhập Google (OAuth, Credential Manager), kiểm tra SQL, phiên bản SQL lịch sử/D0 (1.1.6) |
| `api/*` | Các router REST |

## Hiệu ứng ngày lễ (`backend/app/holiday`, chưa phát hành, dự kiến 1.4.17)

Việc học hệ số lễ nằm riêng với dự báo: từ 1.4.17 `ml/sel2/export.py` (qua `holiday/adjust.py`) đọc bản học mới nhất và nhân hệ số vào `lightgbm_forecast` của số chính thức (ngày 1-7 và ngày >= 8, theo ngày đích) TRƯỚC khi làm tròn; quy tắc `forecast_used` không đổi. Công tắc `holiday_effect.enabled` (mặc định BẬT theo quyết định của chủ dự án 19/12/2026), `reduction_strength`, `max_increase`, `disabled_types` ở Cài đặt nâng cao; tắt công tắc thì đầu ra trùng từng ô với 1.4.16; xem `docs/06_ban_giao/09_file_xuat.md`. Bảng: xem [DATA-MODEL.md](DATA-MODEL.md) mục 15 (migration 0014).

| Module | Trách nhiệm |
|---|---|
| `holiday/calendar.py` | Lịch lễ (bảng `holiday_calendar`): thêm / sửa / xóa kỳ lễ, mỗi thay đổi cần `confirm=true` và ghi một dòng `holiday_calendar_history` trong cùng giao dịch; chuẩn hóa loại lễ; hai kỳ cùng loại không được trùng ngày (`HOLIDAY_OVERLAP`); từ 1.4.18 (migration 0015) "ngày neo" `anchor_date` tùy chọn (để trống = đếm k từ `date_from` như cũ; có giá trị = học và áp hệ số với k = ngày - ngày neo, phải nằm trong kỳ, lỗi `HOLIDAY_ANCHOR_INVALID`) |
| `holiday/history.py` | Bộ nhớ đệm `<data>\le-tet\history.sqlite` (ngày x FC x SKU, lấy từ BigQuery qua `bq/connector.fetch_daily_agg`): nạp theo khoảng ngày, kiểm ổ đĩa và mức tăng tệp, từ chối câu trả lời trông hỏng (`HOLIDAY_HISTORY_EMPTY`); không bao giờ là `app.db` — xem [LUU-TRU.md](LUU-TRU.md) |
| `holiday/learn.py` | Lõi học thuần (numpy / pandas, không DB, không mạng): nền theo thứ trong tuần, hệ số theo nhóm (ALL / FC / ABC / FC x ABC), hệ số riêng SKU x FC theo pha (trước / trong / sau) co về nhóm khi ít dữ liệu, cửa sổ lễ, `apply_factors` (nhân vào số gốc, chưa làm tròn), đo ngoài mẫu so với nền đơn giản |
| `holiday/store.py` | Ghi / đọc kết quả học: `holiday_learn_runs`, `holiday_factors`, `holiday_sku_multipliers` (một giao dịch); xuất / nạp thư mục CSV cho các script ngoài ứng dụng |
| `holiday/job.py` | Job `HOLIDAY_LEARN`: lập kế hoạch từ các kỳ lễ đã qua (kỳ kết thúc từ 15 ngày trước), đọc phần ngày còn thiếu của bộ nhớ đệm (tối đa MỘT truy vấn BigQuery mỗi lần, có dry run trước), học theo từng mùa, ghi kết quả |
| `holiday/parallel_export.py` | Dựng file Excel song song "bản có hệ số lễ" từ một file Excel chính thức (đọc streaming, chỉ đọc); gọi bởi `scripts/le/parallel_export.py` |

* API: `api/holiday_routes.py` (`GET/POST/PUT/DELETE /api/holiday-calendar`, `GET /api/holiday-calendar/history`) và `api/holiday_effect_routes.py` (`POST /api/holiday-effect/learn`, `GET /api/holiday-effect/status`, `GET /api/holiday-effect/factors`). Giao diện: thẻ "Lịch ngày lễ" trong trang "Cấu hình dự báo" (`HolidayCalendarCard.tsx`).
* `HOLIDAY_LEARN` chỉ chạy khi bấm tay (không lịch, không tự chạy lại), là việc nặng: qua `api/heavy_guard.py` (khóa vận hành, khung 23:45–00:15 và 00:45–03:45, RAM / commit trống) và bộ chạy job chạy mỗi lúc một việc nặng; giới hạn thời gian riêng 4 giờ. Chỉ nguồn BigQuery (`HOLIDAY_SOURCE_NOT_SUPPORTED` với nguồn khác).
* Excel song song là đường RIÊNG (`scripts/le/parallel_export.py`): không nằm trong lượt đêm, không đụng `export.py`, `forecast_used` hay số chính thức; ghi file MỚI ra ngoài thư mục xuất chính thức (từ chối nếu `--out` nằm trong đó). Chỉ dòng của mô hình (LIGHTGBM, có `raw_value`, lý do dự phòng trống hoặc `DUNG_SO_LAN_CHAY_TRUOC`) trong khung lễ đổi số; mã ngoài phạm vi vẫn 0.
* Ngoại lệ đã duyệt (chủ dự án 19/12/2026, chỉ cho học hệ số lễ): (1) hệ số lễ theo nhóm / kho, hệ số riêng từng SKU co về mức nhóm khi SKU ít dữ liệu (ngoại lệ của quy tắc "mọi thứ theo từng SKU x kho", mục 13); (2) đọc BigQuery cả những ngày TRƯỚC `window_start_date` (năm 2025; mục 4): `connector.fetch_daily_agg(..., ignore_read_floor=True)` chỉ được `holiday/history.py` truyền. Cửa sổ dữ liệu vẫn từ 01/01/2026; dữ liệu 2025 không vào huấn luyện SEL2 và không vào học hằng tuần; hệ số lễ học từ dữ liệu đó có ảnh hưởng số chính thức qua `holiday/adjust.py` khi công tắc `holiday_effect.enabled` BẬT.
* Giới hạn đã biết: hệ số học trên số CHƯA làm sạch đơn đột biến; kiểm ngoài mẫu so với nền đơn giản (trung vị cùng thứ trước lễ), không phải so với LightGBM; mỗi loại lễ chỉ có ít quan sát (vài năm).

## Cô lập nguồn dữ liệu (scope)

`scope_key` xác định đúng **một** bộ dữ liệu: lô DEMO đang hoạt động, **một** lô MANUAL_IMPORT được chọn, hoặc
`BIGQUERY:<project>.<dataset>.<table>`. Mọi truy vấn, tổng hợp, huấn luyện, forecast, snapshot đều lọc theo scope —
không có đường nào trộn nguồn. Forecast run lưu scope, nguồn, model version.

## Bảng chính (migration `0001_initial.sql`, `0002_one_active_demo.sql`: tối đa 1 lô DEMO ACTIVE, `0003_job_stages_explainability.sql`)

Mô hình dữ liệu đầy đủ (ER, vòng đời, khóa, múi giờ, quy tắc ngầm định): [DATA-MODEL.md](DATA-MODEL.md);
từ điển dữ liệu: [DATA-DICTIONARY.md](DATA-DICTIONARY.md).

`app_settings`, `settings_history`, `import_batches`, `order_lines`, `import_row_errors`, `demand_daily`,
`validation_reports`, `training_runs`, `backtest_runs`, `forecast_runs` + `forecast_values` (trigger chặn UPDATE/DELETE),
`d0_snapshots` + `d0_snapshot_values` (chỉ ghi khi đồng bộ thành công; trigger chặn sửa giá trị), `job_runs`
(idempotency_key UNIQUE), `job_locks`, `sync_state`, `alerts`, `audit_log`, `schema_migrations`.

## Luồng chính

1. **Import**: upload (uploads/<id>.xlsx) → validate → lô `PENDING_REVIEW` + dòng đã chuẩn hóa + lỗi dòng → confirm
   (1 transaction: [thay thế lô cũ] → ACTIVE → tổng hợp `demand_daily`) hoặc cancel (xóa dữ liệu tạm).
2. **Huấn luyện**: báo cáo chất lượng → (dữ liệu không đổi? bỏ qua) → panel → backtest → train → gate →
   [lưu model file] → forecast đệ quy → 1 transaction ghi `training_runs` ACCEPTED + `forecast_runs` + `forecast_values`.
3. **D0**: đọc nguồn → chỉ khi thành công mới ghi snapshot + values (1 transaction).
4. **D-1**: tín hiệu/giờ dự phòng + kiểm tra đủ dữ liệu → truy vấn tổng hợp tăng dần → thay thế cửa sổ ngày trong
   `demand_daily` (1 transaction) → cập nhật watermark.

## Mở rộng về sau

- Đăng nhập: thêm middleware xác thực trong `security.py`; các router đã tách theo nhóm chức năng.
- Truy cập từ máy khác: hiện bị chặn (`DF_ALLOW_REMOTE`, `DF_ALLOWED_HOSTS`) — cần đánh giá bảo mật + đăng nhập trước.
- Migration mới: thêm `000N_<tên>.sql`; backup tự động trước khi áp dụng.

## Bản đồ chi tiết pipeline (khảo sát 26/10/2026)

Khảo sát chỉ đọc `docs\project_map.md` (26/10/2026, bản 1.2.14, HEAD `af835b8`) mô tả chi tiết: cây thư mục và entry point, hệ thống cấu hình, luồng dữ liệu (nguồn, panel `demand_daily`, `total_open_hours`, `sku_system_status`), 36 biến đầu vào và mở rộng theo horizon DIRECT, luật FALLBACK, nhãn và cửa sổ huấn luyện, huấn luyện, backtest trong app và backtest lịch sử 21 lô, xuất kết quả (`business_qty`), luồng chạy hằng ngày (lịch, promote, model dùng cho forecast) và cấu trúc bảng D-1 `demand_planing_lightgbm`. Số dòng code trích dẫn là của bản 1.2.14; lịch chạy và cấu hình mô hình đã đổi từ 1.3.1 (xem [SCHEDULER.md](../03_van_hanh/SCHEDULER.md), [MO-HINH-VA-CHI-SO.md](../04_mo_hinh_ket_qua/MO-HINH-VA-CHI-SO.md), [cau_hinh_dang_dung.md](../04_mo_hinh_ket_qua/cau_hinh_dang_dung.md)). Bản gốc giữ nguyên văn: [_luu_tru/project_map.md](../_luu_tru/project_map.md) (SHA-256 `0C8B10A2F683E08B7770B5DAE38A2CEACDAF2A1F7B7E1A37C1235E71619F3159`).
