# PHASE 6 – SMART ACTIVITY MONITORING
## Báo cáo Kiến trúc, Thuật toán và Triển khai

**Dự án:** Elderly Care – GPS Tracking Module  
**Giai đoạn:** Phase 6 (6.1 Activity Recognition · 6.2 Stay Point Detection · 6.3 Daily Activity Monitoring)  
**Nguyên tắc:** Miễn phí / Mã nguồn mở 100%, API-first, bảo toàn tuyệt đối dữ liệu GPS gốc (`is_simulated = 0`), không suy đoán tư thế (ngồi/nằm/ngủ) từ GPS, không đếm thời gian mất tín hiệu vào đứng yên hay ở nhà.

---

## 1. Kiến trúc tổng thể & Tái sử dụng hệ thống hiện có

Phase 6 được xây dựng như một phân hệ độc lập nhưng tích hợp chặt chẽ vào luồng xử lý GPS hiện tại (Phase 1–5), không viết lại hay làm hỏng bất kỳ tính năng nào:

```
Smartphone / Tracker / Simulation
   │  POST /api/v1/gps/locations (hoặc /batch)
   ▼
Backend FastAPI (locations.py)
   ├─► GPS Quality & Outlier Filter (Phase 1/2)
   ├─► Geofencing & Home Absence Engine (Phase 4.1 / 4.2A)
   └─► ActivitySessionService.process_location()  [MỚI - Phase 6.1]
          ├─► Causal Sliding-Window Classifier (kế thừa & nâng cấp từ Adaptive Lab Phase 3)
          ├─► Lưu phiên vào bảng `activity_sessions`
          └─► Phát WebSocket `ACTIVITY_UPDATED` -> Dashboard realtime
   │
   ▼
REST API `/api/v1/gps/activity/*`  [MỚI - Phase 6]
   ├─► StayPointService (Phase 6.2) -> bảng `stay_points` & `saved_places`
   ├─► DailyActivityService (Phase 6.3) -> tính động theo múi giờ Việt Nam (UTC+7)
   └─► Scenario Builder Ground-Truth Activity Evaluator -> `/api/v1/scenarios/runs/{run_id}/evaluate-activity`
```

### Các thành phần được tái sử dụng
- **Adaptive GPS Lab (`activityDetector.ts` Phase 3):** Kế thừa nguyên lý cửa sổ trượt + hysteresis + xác nhận đa mẫu và chuẩn hóa thành Backend service dùng chung (`activity_recognition_service.py`) để mọi ứng dụng khách (Web, Android, iOS, Flutter) nhận kết quả nhất quán.
- **Local ENU Projector (`app/utils/enu.py` Phase 2):** Dùng để tính độ phân tán tọa độ (m) và chiều dài đường đi cục bộ thay vì tính trực tiếp trên kinh/vĩ độ.
- **Geofencing (`Geofence`, `GeofenceState` Phase 4.1/4.2A):** Dùng để đối chiếu vị trí Ở nhà / Ngoài nhà và gán nhãn địa điểm cho Stay Points.
- **Unified 2D/3D Map (`GpsMap` + MapLibre):** Dùng lại hoàn toàn trong trang `/activity` để hiển thị hành trình ngày và các điểm dừng chân.
- **GPS Scenario Builder (Phase 5):** Mở rộng thêm API đánh giá Ground Truth cho nhận diện hoạt động & điểm dừng chân.

---

## 2. Thuật toán cốt lõi

### 2.1. Phase 6.1 – Activity Recognition (`activity_recognition_service.py`)

Hệ thống phân loại 5 trạng thái tường minh:
- `STATIONARY`: Đang dừng tại một vị trí (không kết luận ngồi/nằm/ngủ).
- `WALKING`: Có dấu hiệu đang đi bộ.
- `FAST_MOVING`: Đang di chuyển nhanh (không khẳng định loại phương tiện).
- `UNKNOWN`: Chưa đủ dữ liệu hoặc sai số GPS quá lớn (`accuracy_m > 50m`).
- `SIGNAL_LOST`: Không nhận được cập nhật GPS quá ngưỡng `signal_lost_timeout_sec` (mặc định 300s = 5 phút).

**Cơ chế xử lý nhân quả (Causal Sliding Window):**
1. **Chỉ dùng quá khứ & hiện tại:** Cửa sổ `window_size = 5` kết thúc tại mẫu hiện tại, loại bỏ các điểm trước khoảng mất tín hiệu và các điểm `is_outlier = True`.
2. **Suy diễn tốc độ khi thiết bị không gửi `speed_mps`:** Không bao giờ coi `speed_mps = None` là `0`. Nếu thiếu tốc độ thiết bị, tính tốc độ Haversine giữa hai mẫu tin cậy liên tiếp và kết hợp với tốc độ dịch chuyển ròng của cửa sổ (`win_net_spd`).
3. **Bảo vệ chống GPS Drift khi đứng yên (ENU Dispersion + Path Efficiency):**
   - Tính bán kính phân tán ENU (`disp_std_m`), độ dịch chuyển ròng (`net_disp_m`) và hệ số thẳng hướng (`path_efficiency = net_disp_m / path_len_m`).
   - Với dao động nhiễu 2D khi đứng yên, các điểm chạy zic-zac quanh tâm (`path_efficiency < 0.55` và nằm trong vùng sai số `max(8m, min(32m, median_acc * 1.45))`) → giữ trạng thái `STATIONARY`.
   - Người cao tuổi đi bộ chậm (0,6–1,5 km/h) có chuyển động định hướng liên tục (`path_efficiency > 0.65`) → vẫn nhận diện chính xác `WALKING`.
4. **Hysteresis & Multi-Sample Confirmation:**
   - Ngưỡng khởi tạo có thể cấu hình qua `ActivityConfigSchema`: `stationary_max_kmh = 0.5`, `walking_max_kmh = 7.0`, `hysteresis_margin_kmh = 0.25`, `confirm_samples = 2`.
   - Chống nhấp nháy trạng thái ở vùng biên tốc độ.
5. **Chỉ số `data_quality_score` (0..1):**
   - Được tính giải thích được từ 3 yếu tố: độ chính xác GPS (55%), nguồn tốc độ (25%), số mẫu trong cửa sổ (20%).
   - Tài liệu và API ghi rõ đây là **chỉ số chất lượng tín hiệu**, không phải xác suất hiệu chuẩn (calibrated probability).
6. **Xử lý khởi động lại & dữ liệu trễ/trùng:**
   - Phiên hoạt động lưu bền vững trong bảng `activity_sessions`. Khi Backend khởi động lại, trạng thái hiện tại được khôi phục trực tiếp từ SQLite.
   - Bản ghi đến muộn hơn mốc `last_recorded_at` hoặc bị trùng `event_id` không làm đảo lộn phiên realtime hiện tại.

### 2.2. Phase 6.2 – Stay Point Detection (`stay_point_service.py`)

1. **Bán kính thích ứng (Adaptive Radius):**
   $$\text{radius\_m} = \max\left(40,\ \min\left(80,\ 1.5 \times \text{median\_accuracy}\right)\right)$$
2. **Tâm cụm bền vững (Robust Median Centroid):** Dùng trung vị vĩ độ/kinh độ thay vì trung bình để kháng nhiễu nhảy trong nhà.
3. **Loại bỏ dừng ngắn & khoảng mất tín hiệu:**
   - Chỉ công nhận điểm dừng khi thời lượng quan sát thực tế `observed_duration_sec >= 180s` (3 phút) — tự động loại bỏ các lần dừng đèn đỏ 30–60 giây.
   - Mọi khoảng trống GPS lớn hơn `signal_lost_timeout_sec` được tách riêng vào `signal_gap_sec`, **tuyệt đối không cộng vào thời gian dừng chân**.
4. **Thứ tự ưu tiên gán tên địa điểm:**
   1. `SavedPlace` (Địa điểm quen thuộc do người thân đặt tên).
   2. `Geofence` đang kích hoạt (Nhà riêng, Công viên, Bệnh viện, Nhà người thân...).
   3. `UNKNOWN` (`"Địa điểm chưa đặt tên"`) — không tự suy đoán tên cửa hàng/bệnh viện chỉ từ độ gần.

### 2.3. Phase 6.3 – Daily Activity Monitoring (`daily_activity_service.py`)

1. **Cắt mốc nửa đêm chính xác theo giờ Việt Nam (`Asia/Ho_Chi_Minh`, `UTC+7`):** Mọi phiên hoạt động kéo dài qua `00:00` giờ VN được cắt đúng biên ngày, không gộp nhầm sang ngày hôm trước hoặc hôm sau.
2. **Không tạo bảng tổng hợp dư thừa:** Tính động từ `activity_sessions`, `stay_points`, `location_records`, `geofences` để tránh lệch dữ liệu khi đồng bộ offline hoặc sửa tên địa điểm. Hỗ trợ tái tạo phiên tạm thời trong bộ nhớ cho các bản ghi lịch sử iPhone trước Phase 6 mà không ghi đè dữ liệu gốc.
3. **Tách bạch hoàn toàn 2 chiều thống kê:**
   - **Phân bố chuyển động (`motion_distribution`):** `walking_sec`, `fast_moving_sec`, `stationary_sec`, `unknown_sec`, `signal_lost_sec`.
   - **Phân bố vị trí (`location_distribution`):** `at_home_sec`, `outside_home_sec`, `unknown_sec`.
4. **Chống cộng trùng đa thiết bị (`deduplicate_elderly=true`):** Khi một người cao tuổi có nhiều thiết bị cùng `elderly_id`, hợp nhất các khoảng thời gian chồng lấn để không nhân đôi thời gian/quãng đường.

---

## 3. Cơ sở dữ liệu & Migration

Migration `backend/migrations/versions/0004_phase6_smart_activity.py` (đã chạy `alembic upgrade head`) bổ sung 3 bảng:
- `activity_sessions`: Lưu phiên hoạt động (`elderly_id`, `device_id`, `activity_type`, `started_at`, `ended_at`, `is_ongoing`, `duration_sec`, `distance_m`, `average_speed_kmh`, `data_quality_score`, `sample_count`, `data_source`).
- `saved_places`: Lưu địa điểm quen thuộc (`elderly_id`, `device_id`, `name`, `location_type`, `latitude`, `longitude`, `radius_m`, `notes`).
- `stay_points`: Lưu điểm dừng chân (`elderly_id`, `device_id`, `latitude`, `longitude`, `radius_m`, `arrival_time`, `departure_time`, `observed_duration_sec`, `signal_gap_sec`, `location_name`, `location_type`, `geofence_id`, `saved_place_id`).

---

## 4. API & Tích hợp hệ thống chính

- Toàn bộ 10 endpoint Phase 6 đã được xuất vào [docs/openapi.json](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/openapi.json) và tài liệu hóa kèm ví dụ tích hợp tại mục 8 của [docs/API_INTEGRATION.md](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/API_INTEGRATION.md).
- Tất cả endpoint đều bảo vệ bằng JWT + `check_device_permission` (RBAC).
- WebSocket `/ws/v1/gps/{device_id}` phát sự kiện `ACTIVITY_UPDATED` theo thời gian thực.

---

## 5. Giao diện người dùng (Frontend)

- **Trang mới `/activity` ([ActivityPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/ActivityPage.tsx)):** Thiết kế tối giản, thân thiện với người thân (không dùng thuật ngữ kỹ thuật như RMSE/Kalman), gồm:
  1. Thẻ **Trạng thái hoạt động hiện tại** (hiển thị rõ cảnh báo nếu `SIGNAL_LOST`).
  2. Thống kê ngày với 2 thanh phân bố tách biệt (**Phân bố chuyển động** vs **Phân bố vị trí**).
  3. **Bản đồ 2D/3D thống nhất** (`<GpsMap />`) hiển thị hành trình và vùng điểm dừng chân; bấm vào dòng thời gian để phóng tới đúng vị trí.
  4. **Dòng thời gian hoạt động (Activity Timeline)** tiếng Việt theo thứ tự thời gian.
  5. **Điểm dừng chân & Địa điểm quen thuộc** cho phép đặt tên trực tiếp và lưu cho các lần ghé sau.
  6. **Tóm tắt 7 ngày gần nhất** cho phép bấm trực tiếp từng ngày để xem chi tiết.
- **Dashboard ([DashboardPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/DashboardPage.tsx)):** Bổ sung thẻ **Hoạt động hiện tại** cập nhật realtime qua WebSocket `ACTIVITY_UPDATED`.
- **GPS Scenario Builder ([ScenarioBuilderPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/ScenarioBuilderPage.tsx)):** Bổ sung nút **Chạy đánh giá Activity Recognition (GT)** trong tab *3. Đánh giá* cho Admin/Developer.
