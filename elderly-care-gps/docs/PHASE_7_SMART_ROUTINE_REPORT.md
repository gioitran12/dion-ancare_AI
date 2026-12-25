# PHASE 7 – SMART ROUTINE & LOCATION INTELLIGENCE
## Báo cáo Kiến trúc, Thuật toán và Triển khai (Phương án B)

**Dự án:** Elderly Care – GPS Tracking Module  
**Giai đoạn:** Phase 7 (7.1 Familiar Places · 7.2 Routine Learning · 7.3 Familiar Routes · 7.4 Deviation Detection · 7.5 Smart Alert Option B · 7.6 Routine Dashboard)  
**Nguyên tắc đã chốt (Phương án B):**
- Đến địa điểm mới: **chỉ ghi nhận (`NEW_LOCATION_RECORDED`), không gửi cảnh báo ngay**.
- Đang di chuyển hoặc dừng ngắn tại địa điểm mới: **tiếp tục theo dõi, không cảnh báo**.
- Chỉ gửi cảnh báo khi **hồ sơ đã đủ dữ liệu (`ACTIVE`)**, tín hiệu GPS tin cậy (`accuracy_m <= 50m`, không outlier, không mất tín hiệu, không phải bản ghi offline cũ) và **nhiều tín hiệu bất thường kết hợp** (dừng quá lâu vượt ngưỡng 60 phút, lệch tuyến kéo dài xác nhận đa mẫu, hoặc chưa về nhà quá giờ thường lệ).

---

## 1. Kiểm tra & Tái sử dụng hệ thống hiện có (Audit Phase 1–6)

| Thành phần | Trạng thái | Tái sử dụng / Nâng cấp trong Phase 7 |
|---|---|---|
| GPS Tracking, History & Filtering | Đã có & hoạt động tốt | Tái sử dụng `LocationRecord` (lọc `is_outlier=False` và `accuracy_m <= max_accuracy_m`). |
| Stay Point Detection & `saved_places` | Đã có (Phase 6.2) | Tái sử dụng trực tiếp `StayPointService` và bảng `stay_points`, `saved_places` để gom cụm `FamiliarPlace` (không viết trùng thuật toán Stay Point). |
| Activity Recognition & `activity_sessions` | Đã có (Phase 6.1) | Tái sử dụng phiên `WALKING` để học khung giờ thường đi bộ. |
| Geofencing & Primary HOME | Đã có (Phase 4.1/4.2A) | Tái sử dụng `Geofence` (`is_primary_home`) làm mốc học giờ rời nhà / về nhà và làm địa điểm `CONFIRMED_PLACE` mặc định. |
| Central Alert System & Web Push | Đã có (Phase 4.2A) | Tái sử dụng `AlertService.create_alert()` + nâng cấp chặn tuyệt đối gửi Web Push thật khi `device.is_simulated == True`. |
| Unified 2D/3D Map (`GpsMap`) | Đã có (MapLibre) | Tái sử dụng trực tiếp trong trang `/routine` với các lớp bản đồ bật/tắt riêng lẻ. |

---

## 2. Kiến trúc & Thuật toán 6 giai đoạn (7.1 – 7.6)

### 2.1. Giai đoạn 7.1 – Familiar Places (`familiar_place_service.py`)
- **Phân cụm không gian theo độ chính xác (DBSCAN-style merge):** Gom các `StayPoint` (≥ 3 phút, đã trừ khoảng mất tín hiệu) trong bán kính thích ứng `max(60m, min(110m, radius * 1.15))` nên nhiễu GPS 5–15 m không tách một địa điểm thành nhiều điểm rác.
- **Vòng đời địa điểm tường minh:**
  - `NEW_PLACE` (1 lần) → `CANDIDATE_PLACE` (2 lần cùng ngày) → `LEARNING_PLACE` (≥ 2 ngày) → `FAMILIAR_PLACE` (mặc định ≥ 3 lần trên ≥ 2 ngày khác nhau và chất lượng GPS ≥ 0,45 — cấu hình được) → `CONFIRMED_PLACE` (người thân xác nhận, đồng bộ sang `saved_places`) hoặc `IGNORED_PLACE` (người thân loại trừ).
- **Cách ly tuyệt đối:** Khóa hồ sơ `profile_key = "real:<elderly_id|device_id>"` và `"sim:<elderly_id|device_id>"`. Dữ liệu mô phỏng không bao giờ tác động hồ sơ thật; hai `elderly_id` khác nhau không bao giờ trộn lẫn.

### 2.2. Giai đoạn 7.2 – Routine Learning Engine (`routine_learning_service.py`)
- **Cold Start State Machine:**
  - `COLLECTING`: `< 7` ngày có dữ liệu.
  - `LEARNING`: `7–13` ngày có dữ liệu.
  - `ACTIVE`: `≥ 14` ngày có dữ liệu + `≥ 5` lượt ghé thăm hợp lệ + độ đầy đủ GPS `≥ 40%`.
  - `INSUFFICIENT_DATA`: dữ liệu quá thưa hoặc thiếu ổn định.
  - **Không bao giờ phát cảnh báo thói quen khi hồ sơ chưa đạt `ACTIVE`.**
- **Thông tin tự học:** Trung bình vòng tròn (circular mean & std) giờ rời nhà, giờ về nhà (múi giờ Việt Nam `UTC+7`), quãng đường TB/ngày, khung giờ đi bộ thường xuyên, và bảng `routine_patterns` theo từng thứ trong tuần (`0..6`) và hằng ngày (`-1`).

### 2.3. Giai đoạn 7.3 – Familiar Route Learning (`familiar_route_service.py`)
- Trích xuất các chuyến đi có hướng (`origin_place_id → destination_place_id`) giữa hai `PlaceVisit` liên tiếp.
- **Tái lấy mẫu đều theo độ dài cung (N = 24 điểm):** So sánh tuyến đường bất biến theo tốc độ di chuyển (đi chậm hay đi nhanh vẫn nhận ra cùng 1 tuyến).
- **Khoảng cách hành lang đối xứng (Symmetric Point-to-Polyline Distance):** Gom cụm các chuyến đi cùng hành lang (`≤ 90 m`), tự phân biệt chiều đi vs chiều về, và tự nhận diện **tuyến thay thế hợp lệ (`is_alternative = True`)** để không cảnh báo sai khi người cao tuổi đi đường vòng quen thuộc.

### 2.4. Giai đoạn 7.4 & 7.5 – Routine Deviation & Smart Alert Option B (`routine_anomaly_service.py`)
- **Điểm bất thường nội bộ `0–100`** (ghi rõ không phải xác suất nguy hiểm) kết hợp đa tín hiệu có giải thích tiếng Việt rõ ràng:
  1. `NEW_LOCATION_RECORDED` (`alert_triggered = False` — luôn chỉ ghi nhận nội bộ).
  2. `UNUSUAL_LONG_STAY`: Địa điểm mới (+35) + dừng quan sát vượt ngưỡng cấu hình mặc định 60 phút (+35) + khung giờ bất thường (+15) + xa nhà ≥ 500 m (+10) + độ ổn định hồ sơ (+5).
  3. `FAMILIAR_ROUTE_DEVIATION`: Xác nhận liên tiếp ≥ 4 điểm GPS tin cậy nằm ngoài tất cả tuyến quen & tuyến thay thế (> 180 m).
  4. `UNUSUAL_RETURN_TIME`: Đang ở ngoài nhà quá `typical_home_return_min + grace` (mặc định 60 phút).
- **Cơ chế chống làm phiền & an toàn:**
  - Chặn cảnh báo khi `accuracy_m > 50m`, `is_outlier=True`, mất tín hiệu (`gap > 5 phút`), hoặc đồng bộ batch offline trễ (`> 10 phút`).
  - Deduplication theo `dedup_key` + Cooldown cấu hình (mặc định 60 phút) + Bật/tắt riêng từng loại cảnh báo trong `routine_alert_settings`.
  - **Phản hồi người thân (`anomaly_feedback`):** Bỏ qua / đánh dấu *Cảnh báo không phù hợp* hoặc *Bình thường* **tuyệt đối không tự động biến địa điểm thành quen thuộc**; chỉ khi người thân bấm rõ **Đánh dấu địa điểm quen thuộc (`MARK_FAMILIAR`)** mới nâng cấp lên `CONFIRMED_PLACE`.

### 2.5. Giai đoạn 7.6 – Giao diện Thói quen & Lịch trình (`/routine`)
- Trang mới [RoutinePage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/RoutinePage.tsx) gắn trên menu chính (**Thói quen & Lịch trình**):
  - Tổng quan trạng thái Cold Start & 4 chỉ số dễ hiểu (Giờ rời/về nhà, Địa điểm quen/mới, Quãng đường TB, Thay đổi đáng chú ý).
  - Bản đồ 2D/3D với **5 lớp bật/tắt độc lập** (mặc định chỉ bật *Địa điểm quen* để tránh rối mắt).
  - 4 tab gọn gàng: *Địa điểm quen & mới*, *Tuyến đường & Lịch trình*, *Thay đổi đáng chú ý* (kèm 4 nút phản hồi), và *Cài đặt cảnh báo (Phương án B)*.

---

## 3. Database Migration & API

- Migration: [0005_phase7_smart_routine.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/migrations/versions/0005_phase7_smart_routine.py) (đã chạy `alembic upgrade head` → `0005_phase7_smart_routine (head)`), bổ sung 8 bảng: `routine_profiles`, `routine_patterns`, `familiar_places`, `place_visits`, `familiar_routes`, `routine_anomalies`, `routine_alert_settings`, `anomaly_feedback`.
- 9 REST API mới đã xuất vào [openapi.json](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/openapi.json) và tài liệu hóa tại mục 9 của [API_INTEGRATION.md](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/API_INTEGRATION.md).
