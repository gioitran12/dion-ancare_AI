# BÁO CÁO TRIỂN KHAI & NGHIỆM THU – QUY TRÌNH KIỂM THỬ & TẠO DỮ LIỆU NHÓM 4 (SMART ROUTINE & LOCATION INTELLIGENCE)

- **Dự án**: Elderly Care – GPS Tracking Module (`elderly-care-gps/`)
- **Ngày hoàn thành**: 16/12/2026
- **Tài liệu thiết kế gốc**: [GROUP_4_TESTING_AND_DATA_DESIGN.md](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/GROUP_4_TESTING_AND_DATA_DESIGN.md)
- **Phạm vi hoàn thành**: Đầy đủ cả **4 giai đoạn** (Chuẩn hóa bộ sinh dữ liệu 7/14/30/60 ngày OSM → Tích hợp 4 Service Production thật vào `RoutineLabEvaluator` → Tái thiết kế giao diện `/routine-testing-lab` → Kiểm thử hồi quy, đánh giá thực nghiệm & nghiệm thu).
- **Bảo toàn dữ liệu thật**: Toàn bộ **176 bản ghi GPS iPhone thật** (`is_simulated = 0`) giữ nguyên 100% — SHA-256 trước và sau khớp tuyệt đối (`f8d0c9412136c9b2a74108ede9fc8d35653ff61c0cf039d9bd9340ed3738fe76`).

---

## 1. Các chức năng đã triển khai theo 4 Giai đoạn

### Giai đoạn 1 – Chuẩn hóa Bộ sinh dữ liệu GPS mô phỏng 7 / 14 / 30 / 60 ngày
- **Tệp đã sửa**: [routine_lab.py (schemas)](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/schemas/routine_lab.py), [routine_lab_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_service.py), [routine_lab.py (API)](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/api/v1/routine_lab.py).
- **Chia tập thích ứng theo quy mô (`compute_recommended_split`)**:
  - `7 ngày` → `4 TRAIN / 1 VAL / 2 TEST`
  - `14 ngày` → `9 TRAIN / 2 VAL / 3 TEST`
  - `30 ngày` → `20 TRAIN / 4 VAL / 6 TEST`
  - `60 ngày` → `40 TRAIN / 8 VAL / 12 TEST`
  - Tùy chỉnh → ~67% TRAIN / ~13% VAL / ~20% TEST (không áp dụng cứng 20/4/6 cho mọi quy mô).
- **Hồ sơ mẫu chuẩn đủ loại địa điểm OSM**: Bổ sung `PHARMACY` (cách Chợ `123.7 m` để test tách cụm 2 điểm gần nhau) và `HOSPITAL` (Phòng khám khu vực), cùng `HOME`, `PARK`, `MARKET`, `RELATIVE_HOME` và tọa độ địa điểm mới/lệch tuyến đều đã xác minh bám đường đi bộ OSM thực tế.
- **Định tuyến OSM nghiêm ngặt & Nội suy LocalENU**:
  - `_route_between` dùng `LocalOSMAStarRoutingProvider` + tuyến thay thế OSM thật (`request_alternatives=True`). **Đã xóa hoàn toàn fallback nối đường thẳng** — trả lỗi `ValueError("NO_ROUTE: ...")` nếu không tìm được tuyến hợp lệ.
  - Tái sử dụng `_interpolate_along_polyline` (`LocalENUProjector`) từ `scenario_service.py`.
- **Chèn bất thường nghiêm ngặt ở tập `TEST` & Hỗ trợ nhiều sự kiện/ngày**:
  - Không bao giờ chèn bất thường vào `TRAIN` (có guard chặn ở cả lúc sinh lịch trình lẫn lúc chạy mô phỏng).
  - Kịch bản `J_MULTIPLE_ANOMALIES` sinh **2 sự kiện độc lập trên cùng 1 ngày** (`D_ROUTE_DEVIATION` + `C_UNUSUAL_LONG_STAY`) bám đường OSM thật.
- **API quản lý & dọn dẹp dành riêng cho Admin**:
  - `DELETE /api/v1/routine-lab/runs/{run_id}` (xóa 1 phiên chạy mô phỏng + cascade GT, Raw, Evaluation).
  - `DELETE /api/v1/routine-lab/schedules/{schedule_id}` (xóa 1 lịch trình mô phỏng).
  - `DELETE /api/v1/routine-lab/all-simulation-data` (dọn sạch toàn bộ bảng `simulation_*`, tuyệt đối không chạm dữ liệu thật).
  - Nâng cấp `GET /runs/{run_id}/days/{day_index}/stream` trả thêm `split_role` và `timeline` từng ngày.

### Giai đoạn 2 – Tích hợp `RoutineLabEvaluator` với 4 Service Production thật
- **Tệp đã sửa**: [routine_lab_evaluator.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_evaluator.py), [routine_lab.py (API)](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/api/v1/routine_lab.py).
- **Xóa bỏ hoàn toàn thuật toán clone rút gọn**: Mỗi lượt đánh giá tạo 1 **SQLite In-Memory Sandbox hoàn toàn cách ly**, chạy trực tiếp 5 thành phần production thật:
  1. `StayPointService` (Phase 6.2)
  2. `FamiliarPlaceService` (Phase 7.1)
  3. `RoutineLearningService` (Phase 7.2)
  4. `FamiliarRouteService` (Phase 7.3)
  5. `RoutineAnomalyService.evaluate_realtime_location(..., now_utc=ts)` (Phase 7.4/7.5 – Virtual Clock, Phương án B).
- **Đánh giá độc lập `VAL` vs `TEST`, nhiều sự kiện/ngày & Detection Latency thực tế**:
  - Học **chỉ trên tập `TRAIN`** (`virtual_ts <= train_end_ts`), sau đó đánh giá riêng `VAL` (chỉnh ngưỡng) hoặc `TEST` (đánh giá cuối).
  - Tính **Detection Latency thực tế** = `(alert.detected_at - gt_event.start_ts).total_seconds()` (bỏ hoàn toàn hằng số hardcode `60s`/`30s`).
  - Ghi nhận minh bạch `data_leakage_check` (`temporal_split_valid`, `train_anomalies_injected == 0`, `ground_truth_used_in_learning == False`, `isolated_sandbox_used == True`, danh sách 5 service production đã gọi).
  - Sửa `sync_run_to_demo_device` sử dụng đúng số liệu thật từ run (bỏ hardcode `2150.0` / `0.96` / `1500.0`) và đồng bộ luôn `RoutinePattern`.

### Giai đoạn 3 – Tái thiết kế Giao diện `/routine-testing-lab`
- **Tệp đã sửa**: [routineLabApi.ts](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/services/routineLabApi.ts), [RoutineTestingLabPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/RoutineTestingLabPage.tsx).
- **Quy trình trực quan 1 màn hình (8 bước gom gọn + nút Chạy nhanh 1 click)**:
  - Bước 1: Chọn/tạo hồ sơ giả lập.
  - Bước 2: Chọn số ngày (`7 / 14 / 30 / 60 ngày`) hiển thị rõ phân tập TRAIN/VAL/TEST.
  - Bước 3: Chọn Tự động sinh (OSM) hoặc Tự chỉnh từng ngày + Seed + mở khóa bảng cấu hình Nhiễu GPS (Noise, Drift, Outlier, Signal Loss, Out-of-order, Sampling interval).
  - Bước 4: Chọn kịch bản bất thường chèn vào TEST (A–H).
  - Bước 5–7: Nút **"Chạy kiểm thử X ngày (Sinh GPS → Học TRAIN → Chấm TEST)"**, cộng các nút riêng **"Chỉnh ngưỡng trên VAL"**, **"Chấm độc lập trên TEST"**, **"Đồng bộ sang /routine"**, **"Xóa phiên này"**, **"Dọn sạch Lab"**.
  - Bước 8: **4 Tab Kết quả** trực quan: `1. Tổng quan` (kèm thẻ xác minh chống Data Leakage) · `2. Bản đồ` (MapLibre 2D/3D + phát lại từng ngày) · `3. Timeline ngày` · `4. Đánh giá thuật toán (A–H)` (Precision, Recall, F1, FPR, FP/ngày, Trễ TB/P90, Unknown Rate, phân rã từng kịch bản, log địa điểm mới ghi nhận im lặng & sự kiện bỏ sót, xuất CSV/JSON).
- Giữ nguyên `LiveRoutineSandbox` ở tab phụ **"Demo trực tiếp (2 Tab)"**.

---

## 2. Hướng dẫn sử dụng nhanh (Dành cho Admin)

1. Đăng nhập vai trò **Quản trị viên (Admin)** và mở **Nâng cao & Lab → Routine Testing Lab** (`/routine-testing-lab`).
2. Chọn **Hồ sơ mẫu #1** (Bước 1) và **30 ngày** (Bước 2: `20 TRAIN · 4 VAL · 6 TEST`).
3. Giữ **Tự động sinh (OSM)** (hoặc chuyển sang **Tự chỉnh từng ngày** nếu muốn tự gắn kịch bản/ngày nghỉ), chọn các kịch bản cần kiểm thử ở Bước 4 (có thể bấm **Nhiễu GPS** để bật thêm Drift/Outlier/Signal Loss).
4. Bấm **"Chạy kiểm thử 30 ngày (Sinh GPS → Học TRAIN → Chấm TEST)"**.
5. Xem kết quả ngay tại 4 tab bên dưới (**Tổng quan**, **Bản đồ**, **Timeline ngày**, **Đánh giá thuật toán A–H**), thử các ngưỡng `Nhạy / Chuẩn / Chặt` trên tập `VAL` trước khi chốt trên `TEST`, hoặc bấm **"Đồng bộ sang /routine"** để trình diễn trên giao diện Người thân.
6. Khi xong có thể bấm **"Xóa phiên này"** hoặc **"Dọn sạch Lab"** để giải phóng dữ liệu mô phỏng mà không ảnh hưởng dữ liệu thật.

---

## 3. Kết quả kiểm thử thực nghiệm & Hồi quy (Số liệu thực tế, không làm đẹp)

### 3.1. Kết quả đo thực tế trên bộ dữ liệu 30 ngày (`Seed 42`, `6.657` điểm GT / `6.610` điểm Raw) qua 4 Service Production

| Tập đánh giá | TP / FP / TN / FN | Precision | Recall | F1-score | FPR | FP / Ngày | Trễ phát hiện TB / P90 | Place / Route Acc | Unknown Rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **VAL** (4 ngày bình thường: Ngày 21–24) | `0 / 0 / 4 / 0` | — | — | — | **0.0%** | **0.00** | `0.0 s` | 100% / 100% | `0.0%` |
| **TEST** (6 ngày độc lập: Ngày 25–30, 7 sự kiện GT) | `5 / 5 / 0 / 0` | **50.0%** | **100.0%** | **66.7%** | 100.0% | `0.833` | **`1458.0 s` / `3600.0 s`** | **100.0% / 100.0%** | `0.0%` |

- **Xác minh chống Data Leakage**: `temporal_split_valid = True`, `train_anomalies_injected = 0`, `ground_truth_used_in_learning = False`, `isolated_sandbox_used = True`, `production_services_invoked = [StayPointService, FamiliarPlaceService, RoutineLearningService, FamiliarRouteService, RoutineAnomalyService]`.
- **Xác minh Phương án B**: Ghi nhận **18 sự kiện `NEW_LOCATION_RECORDED`** im lặng (`alert_triggered = False`), phát hiện **5 / 5** sự kiện bất thường cần cảnh báo (`FN = 0`, `Recall = 100%`).
- **Độ trễ phát hiện thực tế (`1458s` TB, `3600s` P90)**: Phản ánh đúng bản chất thuật toán Phương án B — `UNUSUAL_LONG_STAY` phải chờ quan sát đủ ngưỡng `60 phút = 3600s` tại địa điểm mới rồi mới cảnh báo, trong khi `FAMILIAR_ROUTE_DEVIATION` phát hiện sau 4 mẫu liên tiếp (~45–60s).

### 3.2. Kết quả Kiểm thử Tự động, Build & Giao diện

| Hạng mục | Lệnh / Phạm vi | Kết quả |
|---|---|---|
| **Backend Pytest (Toàn bộ suite)** | `.\.venv\Scripts\pytest.exe -q` | **56 / 56 PASSED** (0 failed, gồm 3 test mới trong [test_group4_testing_lab_comprehensive.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/tests/test_group4_testing_lab_comprehensive.py)) |
| **Frontend Production Build** | `npm run build` (`tsc -b && vite build`) | **PASSED** (0 lỗi TypeScript, `9.69s`) |
| **Frontend Vitest** | `npm test -- --run` | **17 / 17 PASSED** (3 test files) |
| **Playwright Desktop (`1440×900`)** | `/routine-testing-lab` (Admin) | **PASSED** (`overflow=false`, `scrollW=1440`, **0 Console Errors**, **0 Network Errors**) |
| **Playwright iPhone (`390×844`)** | `/routine-testing-lab` (Admin) | **PASSED** (`overflow=false`, `scrollW=390`, **0 Console Errors**, **0 Network Errors**) |
| **Bảo toàn 176 bản ghi GPS iPhone thật** | Đối chiếu SHA-256 với bản sao lưu | **100% NGUYÊN VẸN** (`MATCH = True`, `176 / 176`) |

- **Ảnh chụp nghiệm thu**: [group4_lab_desktop.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/group4_lab_desktop.png) · [group4_lab_iphone.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/group4_lab_iphone.png).

---

## 4. Những hạn chế còn tồn tại (Ghi nhận trung thực từ thực nghiệm)

1. **Tương tác chéo của Rule C (`UNUSUAL_RETURN_TIME`) gây 5 cảnh báo phụ (FP) trên tập TEST**:
   - Trong `RoutineAnomalyService` hiện tại, Rule C so sánh mọi điểm ngoài nhà với 1 giá trị `typical_home_return_min` chung của buổi sáng (~08:39) + `grace 45 phút` (~09:24). Do đó, khi các kịch bản chèn buổi trưa/chiều (`B_NEW_LOCATION`, `H_GPS_SIGNAL_LOSS`, `D_ROUTE_DEVIATION`, `C_UNUSUAL_LONG_STAY`) diễn ra sau 09:24, Rule C cũng kích hoạt thêm `UNUSUAL_RETURN_TIME` (làm `Precision` giảm xuống `50.0%` trên TEST trong khi `VAL` đạt `0 FP`).
   - *Hướng cải thiện cho đợt tối ưu thuật toán tiếp theo*: Phân biệt giờ về nhà theo từng khung giờ / từng thứ trong tuần (`RoutinePattern`) hoặc theo phiên rời nhà (`absence_session`) thay vì 1 mốc giờ cố định trong ngày.
2. **Thời gian đánh giá 30 ngày qua 4 Service Production**:
   - Vì chạy đầy đủ `StayPointService` + `RoutineAnomalyService` cho từng điểm GPS của 6 ngày TEST trong SQLite in-memory, 1 lượt đánh giá 30 ngày mất khoảng `25–30 giây` (tập VAL 4 ngày mất `~11 giây`). Chấp nhận được cho công cụ Admin Lab, nhưng nếu mở rộng lên 60 ngày với bước mẫu `5s` nên bổ sung chế độ chạy nền (async job + polling tiến độ).
3. **Phạm vi dữ liệu đường OSM cục bộ**:
   - `LocalOSMAStarRoutingProvider` sử dụng đồ thị OSM cục bộ khu vực Hà Nội; nếu người dùng tạo hồ sơ giả lập ở tỉnh/thành khác ngoài đồ thị cục bộ, `_route_between` sẽ trả `NO_ROUTE` đúng quy tắc (không nối đường thẳng) trừ khi cấu hình thêm OSRM server tự host.
