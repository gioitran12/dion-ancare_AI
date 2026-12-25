# BÁO CÁO NGHIỆM THU PHASE 8 – FIX GPS LOGIC, DAILY/WEEKLY REPORT & RESPONSIVE UI

- **Dự án**: Elderly Care – GPS Tracking Module (`elderly-care-gps/`)
- **Ngày hoàn thành**: 16/12/2026
- **Cơ sở thực hiện**: Dựa trên các lỗi đã phát hiện trong [ROUTE_TRIP_DAILY_REPORT_AUDIT.md](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/ROUTE_TRIP_DAILY_REPORT_AUDIT.md)
- **Phạm vi**: Sửa lỗi Priority 1 (Backend Logic & đồng bộ số liệu GPS) và Priority 2 (Responsive UI iPhone & chuẩn hóa nhãn trạng thái GPS/HOME). **Không** triển khai Trip Management hay Return Time Prediction trong đợt này.
- **Bảo toàn dữ liệu thật**: Đã sao lưu SQLite trước khi sửa tại [elderly_care_gps_pre_phase8_fix.db](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/backups/elderly_care_gps_pre_phase8_fix.db). Toàn bộ **176 bản ghi GPS iPhone thật** (`is_simulated = 0`) giữ nguyên 100% — SHA-256 trước và sau khớp tuyệt đối.

---

## A. Tóm tắt các lỗi đã sửa & Nguyên nhân gốc

| # | Vấn đề (Audit trước sửa) | Nguyên nhân gốc | Cách khắc phục đã triển khai | Trạng thái |
|---|---|---|---|---|
| **1** | `home_exits_count = 0` khi nạp dữ liệu lịch sử / offline batch | `DailyActivityService` chỉ đếm `GeofenceEvent(GEOFENCE_EXIT)` phát sinh realtime; không suy luận chuyển trạng thái từ `location_records` lịch sử, và không fallback sang `SavedPlace(location_type="HOME")` khi chưa tạo `Geofence` HOME chính | Bổ sung suy luận chuyển trạng thái có hysteresis (2 điểm liên tiếp đủ tin cậy, bỏ qua điểm `accuracy_m > max(65, radius*0.75)` và bỏ qua khoảng mất tín hiệu `> 120s`) trên chuỗi tọa độ đã sắp xếp theo `recorded_at`; hỗ trợ fallback `SavedPlace(location_type="HOME")`; kết hợp `max(event_exits, inferred_exits)` và không phát cảnh báo thật | **Đã sửa & kiểm chứng** |
| **2** | Quãng đường giữa `/history` và Daily Report (`/map`) lệch nhau (`887.18 m` vs `1160.0 m`) | `LocationService.compute_summary` dùng `LocationRecord` lọc outlier + gap, còn `DailyActivityService` cộng dồn `ActivitySession.distance_m` (khác ngưỡng gap/stationary drift) | Hợp nhất về hàm chuẩn dùng chung `@staticmethod LocationService.compute_observed_distance_m(records)` (sắp xếp theo `recorded_at`, bỏ outlier & `VERY_POOR`, không nối đường thẳng qua khoảng mất tín hiệu `_is_segment_gap`, triệt tiêu micro-drift khi đứng yên) cho cả `/history` và Daily Report | **Đã sửa & kiểm chứng** |
| **3** | Weekly Report chia cứng `avg_daily_distance_m` cho `7.0` kể cả khi chỉ có 1–2 ngày dữ liệu | `get_weekly_summary` luôn chia `total_dist / 7.0`, không phân biệt ngày không có dữ liệu (`has_data=False`) với ngày có dữ liệu nhưng đứng yên `0 m` | Tính `active_days_count = sum(1 for d in days if d.has_data)`, chia `total_dist / active_days_count` khi `active_days_count > 0`; bổ sung `has_data`, `active_days_count`, `total_active_min`, `total_stay_points`, `total_home_exits` trên API & UI (`/map` hiển thị `X/7 ngày có dữ liệu` và `—` cho ngày không có dữ liệu) | **Đã sửa & kiểm chứng** |
| **4** | `/dashboard` tràn ngang trên iPhone (`390×844`: `scrollWidth = 423px`) | Thẻ `<select>` chọn thiết bị trong `DashboardPage.tsx` không giới hạn chiều rộng (`w-full max-w-full min-w-0 truncate`), tên thiết bị dài đẩy layout vượt `390px` | Sửa tận gốc phần tử `<select>` và container bọc (`w-full sm:w-auto max-w-full min-w-0 truncate`), không dùng hack `overflow-x: hidden` | **Đã sửa & kiểm chứng (`scrollW = 390px`)** |
| **5** | Nhãn `HOME` gây nhầm lẫn giữa lớp bản đồ và trạng thái người cao tuổi | Badge cạnh bản đồ ghi chung chung dễ hiểu nhầm là người cao tuổi đang ở nhà ngay cả khi mất GPS | Tách rõ nhãn lớp bản đồ (`Đang hiển thị vùng nhà riêng` / `Chưa thiết lập vùng nhà riêng`) khỏi nhãn vị trí người cao tuổi (`Đang ở nhà` / `Đang ở ngoài nhà` / `Chưa xác định vị trí (Mất cập nhật GPS)`) | **Đã sửa & kiểm chứng** |
| **6** | Badge hiển thị `Trực tuyến` dù GPS đã ngừng cập nhật nhiều ngày (`2955.6 phút`) | Giao diện hiển thị trạng thái kết nối WebSocket (`Trực tuyến`) như trạng thái GPS | Chuẩn hóa 4 trạng thái GPS rõ ràng trên cả `/dashboard` và `/map`: `GPS đang cập nhật`, `GPS ngừng cập nhật`, `Chưa có dữ liệu GPS`, `Mất kết nối máy chủ`; định dạng thời gian mất tín hiệu dễ đọc (`2 ngày 1 giờ` thay vì `2955.6 phút`) | **Đã sửa & kiểm chứng** |

---

## B. Bảng so sánh Trước & Sau khi sửa trên Dữ liệu GPS iPhone thật

| Thiết bị thật (`is_simulated = 0`) | Chỉ số | Trước khi sửa (Audit) | Sau khi sửa (Phase 8) | Chênh lệch / Đánh giá |
|---|---|---|---|---|
| **Đường về trọ** (`2026-12-08`, 102 điểm) | Route History `estimated_distance_m` | `887.18 m` | **`887.18 m`** | Khớp chuẩn quan sát |
| **Đường về trọ** (`2026-12-08`, 102 điểm) | Daily Report `total_distance_m` | `1160.0 m` | **`887.2 m`** | Khớp 100% (`/history` vs Daily lệch `0.02 m` do làm tròn 1 chữ số) |
| **Đường về trọ** (`2026-12-08`, 102 điểm) | Weekly `active_days_count` | Không có (chia cứng `7.0`) | **`1/7 ngày có dữ liệu`** | Phân biệt rõ 1 ngày có dữ liệu / 6 ngày trống |
| **Đường về trọ** (`2026-12-08`, 102 điểm) | Weekly `avg_daily_distance_m` | `165.7 m` (`1160 / 7`) | **`887.2 m`** (`887.2 / 1`) | Chính xác theo số ngày có dữ liệu |
| **test** (`2026-12-14`, 74 điểm đứng yên) | Route History vs Daily `total_distance_m` | `0.0 m` vs `0.0 m` | **`0.0 m` vs `0.0 m`** | Lệch `0.00 m`, triệt tiêu micro-drift |
| **test** (`2026-12-14`, 74 điểm đứng yên) | Weekly `active_days_count` / `has_data` | Chia cứng `7.0` | **`1/7`** (`has_data=True`, `0.0 m`) | Phân biệt ngày đứng yên `0 m` với ngày trống `—` |
| **Dashboard iPhone** (`390×844`) | Horizontal Overflow (`scrollWidth`) | `423 px` (`overflow=true`) | **`390 px` (`overflow=false`)** | Hết tràn ngang trên cả 4 trang |
| **Dashboard / Map** (thiết bị `test` ngừng GPS 2 ngày) | Nhãn trạng thái GPS | `Trực tuyến` + `2955.6 phút` | **`GPS ngừng cập nhật`** + `2 ngày 1 giờ` | Không gây hiểu nhầm cho người thân |

---

## C. Danh sách tệp mã nguồn đã chỉnh sửa

### Backend
1. [location_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/location_service.py): Chuyển `_is_segment_gap` thành `@staticmethod`, thêm hàm dùng chung `compute_observed_distance_m(records)` và đấu nối vào `compute_summary`.
2. [activity.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/schemas/activity.py): Bổ sung `home_returns_count`, `has_data` cho `DailyActivitySummaryResponse`; bổ sung `has_data`, `home_exits_count` cho `WeeklyDayMetric`; bổ sung `active_days_count`, `total_active_min`, `total_stay_points`, `total_home_exits` cho `WeeklyActivitySummaryResponse`.
3. [daily_activity_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/daily_activity_service.py):
   - Đồng bộ `total_distance_m` theo `LocationService.compute_observed_distance_m(day_locs)`.
   - Bổ sung suy luận `home_exits_count` / `home_returns_count` có hysteresis, lọc `accuracy_m` kém và lọc khoảng mất tín hiệu trên lịch sử sắp xếp theo `recorded_at`, hỗ trợ `SavedPlace(location_type="HOME")`.
   - Sửa `get_weekly_summary` chia trung bình theo `active_days_count` thay vì `7.0`.
4. [test_phase8_logic_and_reports.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/tests/test_phase8_logic_and_reports.py): Bộ 5 hàm kiểm thử hồi quy bao phủ 10 kịch bản (rời nhà & quay về lịch sử, GPS nhiễu gần biên không đếm lặp, mất tín hiệu không tính rời nhà, đồng bộ quãng đường có gap, tuần 2/7 ngày có dữ liệu, ngày đứng yên 0m vs ngày trống, `SavedPlace(HOME)` fallback, dữ liệu đến sai thứ tự `recorded_at`, nhiều lần rời nhà trong ngày, không sinh cảnh báo thật khi tính lại báo cáo).

### Frontend
5. [activity.ts](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/types/activity.ts): Cập nhật interface TypeScript khớp schema API Daily/Weekly mới.
6. [DashboardPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/DashboardPage.tsx): Sửa overflow `<select>` trên iPhone `390×844`; tách nhãn lớp bản đồ HOME và trạng thái ở nhà/ngoài nhà; chuẩn hóa 4 trạng thái GPS và định dạng thời gian mất tín hiệu.
7. [ActivityPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/ActivityPage.tsx): Hiển thị `active_days_count/7 ngày có dữ liệu`, phân biệt `—` (không có dữ liệu) vs `0 m` trên biểu đồ tuần; đồng bộ badge trạng thái GPS chuẩn (`GPS đang cập nhật` / `GPS ngừng cập nhật` / `Chưa có dữ liệu GPS` / `Mất kết nối máy chủ`).

---

## D. Kết quả kiểm thử tự động & Build

| Hạng mục kiểm thử | Lệnh thực thi | Kết quả | Ghi chú |
|---|---|---|---|
| **Backend Pytest (Toàn bộ suite)** | `.\.venv\Scripts\pytest.exe -q` | **53 / 53 PASSED** (0 failed) | Bao gồm toàn bộ test cũ + 5 test hàm mới (10 kịch bản Phase 8) |
| **Frontend TypeScript + Production Build** | `npm run build` (`tsc -b && vite build`) | **PASSED** (0 lỗi, `20.18s`) | Output bundle sạch, 0 lỗi type |
| **Frontend Vitest** | `npm test -- --run` | **17 / 17 PASSED** (3 test files) | Không có hồi quy giao diện/logic |
| **Playwright Desktop (`1440×900`)** | `/dashboard`, `/map`, `/history`, `/routine` | **4 / 4 PASSED** | `overflow=false` (`scrollW=1440`), **0 Console Errors**, **0 Network Errors** |
| **Playwright iPhone (`390×844`)** | `/dashboard`, `/map`, `/history`, `/routine` | **4 / 4 PASSED** | `overflow=false` (`scrollW=390`), **0 Console Errors**, **0 Network Errors** |

---

## E. Xác minh bảo toàn dữ liệu GPS iPhone thật

- **Bản sao lưu trước sửa**: [elderly_care_gps_pre_phase8_fix.db](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/backups/elderly_care_gps_pre_phase8_fix.db)
- **Số lượng bản ghi GPS thật (`is_simulated = 0`)**: `176` (khớp bản sao lưu `176`).
- **SHA-256 toàn bộ 176 bản ghi thật (`id, device_id, latitude, longitude, accuracy_m, recorded_at`)**:
  - Trước khi sửa (backup): `f8d0c9412136c9b2a74108ede9fc8d35653ff61c0cf039d9bd9340ed3738fe76`
  - Sau khi sửa (live DB): `f8d0c9412136c9b2a74108ede9fc8d35653ff61c0cf039d9bd9340ed3738fe76` (`MATCH = True`)
- **Không** chạy migration DB không cần thiết, **không** gửi Web Push thật, **không** sinh cảnh báo thật trong quá trình tính toán lại báo cáo lịch sử.

---

## F. Ảnh chụp đối chiếu Trước & Sau (Desktop & iPhone)

### Desktop (`1440×900`)
- **Trước khi sửa** (`/dashboard` — hiển thị `Trực tuyến` dù mất GPS, `2955.6 phút`): [audit_desktop_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_desktop_dashboard.png)
- **Sau khi sửa** (`/dashboard` — hiển thị rõ `GPS ngừng cập nhật`, `2 ngày 1 giờ`, `Chưa thiết lập vùng nhà riêng`): [phase8_fix_desktop_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_desktop_dashboard.png)
- **Sau khi sửa** (`/map` — badge `GPS ngừng cập nhật` đồng nhất, cảnh báo rõ không suy đoán khi mất GPS): [phase8_fix_desktop_map.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_desktop_map.png)
- **Sau khi sửa** (`/history`, `/routine`): [phase8_fix_desktop_history.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_desktop_history.png) · [phase8_fix_desktop_routine.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_desktop_routine.png)

### iPhone (`390×844`)
- **Trước khi sửa** (`/dashboard` — tràn ngang `423px`): [audit_iphone_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_iphone_dashboard.png)
- **Sau khi sửa** (`/dashboard` — gọn đẹp `390px`, 0 overflow): [phase8_fix_iphone_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_iphone_dashboard.png)
- **Sau khi sửa** (`/map`, `/history`, `/routine` — tất cả `390px`, 0 overflow): [phase8_fix_iphone_map.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_iphone_map.png) · [phase8_fix_iphone_history.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_iphone_history.png) · [phase8_fix_iphone_routine.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_fix_iphone_routine.png)

---

## G. Hạng mục để dành cho giai đoạn tiếp theo (Ngoài phạm vi đợt này)

Theo đúng yêu cầu phạm vi, 2 tính năng lớn sau **chưa triển khai** trong đợt sửa lỗi này và sẵn sàng triển khai ở Phase kế tiếp trên nền dữ liệu đã đồng bộ:
1. **Trip Management (Quản lý từng chuyến đi rời nhà → di chuyển → điểm dừng → trở về nhà)**.
2. **Return Time Prediction (Dự đoán thời gian trở về nhà dựa trên thói quen & tiến độ chuyến đi hiện tại)**.
