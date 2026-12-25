# PHÂN TÍCH KIẾN TRÚC & THIẾT KẾ QUY TRÌNH KIỂM THỬ NHÓM 4 – SMART ROUTINE & LOCATION INTELLIGENCE

- **Dự án**: Elderly Care – GPS Tracking Module (`elderly-care-gps/`)
- **Ngày lập tài liệu**: 16/12/2026
- **Loại nhiệm vụ**: Phân tích hiện trạng (Read-only Audit) & Thiết kế kiến trúc dữ liệu, kịch bản kiểm thử, UX quy trình kiểm thử (**chưa triển khai code**).
- **Bảo toàn hệ thống**: Không chỉnh sửa mã nguồn, không tạo bảng DB mới, không thay đổi 176 bản ghi GPS iPhone thật (`is_simulated = 0`).

---

## 1. Nhóm 4 hiện đang hoạt động như thế nào? (Kiểm tra thực tế mã nguồn)

### 1.1. Hiện trạng Backend, Frontend, Database & Test

#### A. Bảng đánh giá thực trạng từng module

| Module / Tệp nguồn | Trạng thái thực tế | Phụ thuộc dữ liệu thật? | Có thể test bằng mô phỏng? | Ghi chú kỹ thuật phát hiện từ mã nguồn |
|---|---|---|---|---|
| [familiar_place_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/familiar_place_service.py) | **Hoạt động thực sự** | Không (tách namespace `real:*` và `sim:*`) | **Có** | Tái sử dụng `StayPointService` (Phase 6.2), gom cụm có xét `accuracy_m`, hỗ trợ đủ 6 trạng thái vòng đời (`NEW_PLACE` → `CONFIRMED_PLACE` / `IGNORED_PLACE`). |
| [routine_learning_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_learning_service.py) | **Hoạt động nhưng chỉ chạy thủ công** | Không (`sim:*` cách ly) | **Có** | Học giờ rời/về nhà (circular mean/std), khung giờ đi bộ, `RoutinePattern` theo từng thứ (`0..6`) và tổng hợp (`-1`). **Chưa có lịch chạy tự động** — chỉ chạy khi mở `/routine` lần đầu hoặc bấm `POST /recompute`. |
| [familiar_route_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/familiar_route_service.py) | **Hoạt động thực sự** | Không | **Có** | Học tuyến có hướng (`origin → dest`) bằng arc-length resampling (`N=24`) và `symmetric_trajectory_distance_m <= 90m`, nhận diện `is_alternative=True`, bám đường OSM qua `resolve_route`. |
| [routine_anomaly_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_anomaly_service.py) | **Hoạt động & đã đấu nối vào Ingestion** | Không | **Có** (nhưng có Guard `> 600s` chặn dữ liệu lịch sử!) | Đã được gọi trực tiếp trong [locations.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/api/v1/locations.py#L83-L88) khi nhận GPS mới. Áp dụng chặt Phương án B (`NEW_LOCATION_RECORDED` không cảnh báo; `UNUSUAL_LONG_STAY`, `FAMILIAR_ROUTE_DEVIATION`, `UNUSUAL_RETURN_TIME` chỉ cảnh báo khi `profile.status == "ACTIVE"`). |
| [safety_monitoring_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/safety_monitoring_service.py) | **Độc lập (Phase 4.2A)** | Không | **Có** | Chuyên xử lý Geofence Exit/Enter và Prolonged Absence (`HOME`), không gọi `RoutineAnomalyService` (hai nhánh cùng đẩy cảnh báo về `AlertService`). |
| [routine_lab_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_service.py) | **Hoạt động nhưng còn 3 lỗ hổng kỹ thuật** | Không (chỉ dùng bảng `simulation_*`) | **Có** | (1) `_route_between` tự nối đường thẳng 2–3 điểm nếu ngoài vùng OSM Hà Nội; (2) Tọa độ bất thường sinh bằng phép trừ số học `home_lat - 0.008`, không snap vào đường OSM; (3) Chia split mặc định 50/20/30 thay vì 20/4/6 ngày. |
| [routine_lab_evaluator.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_evaluator.py) | **CHƯA gọi service production — đang dùng bản clone rút gọn** | Không | **Có (nhưng chưa đại diện 100% cho production)** | Xem phân tích chi tiết ở Mục 1.2 bên dưới. |
| [RoutinePage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/RoutinePage.tsx) | **Hoạt động tốt** | Đọc qua API `/api/v1/gps/routine/*` | **Có** | Hiển thị hồ sơ, 4 tab (Địa điểm, Tuyến & Lịch trình, Bất thường, Cài đặt), bản đồ MapLibre 2D/3D, phản hồi `AnomalyFeedback`. |
| [RoutineTestingLabPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/RoutineTestingLabPage.tsx) | **Phức tạp, phân mảnh 2 chế độ + 2 ngăn kéo ẩn** | Không | **Có** | Xem phân tích UX ở Mục 7 & 8. |
| [ScenarioBuilderPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/ScenarioBuilderPage.tsx) | **Hoạt động tốt cho đơn tuyến** | Không | **Có** | Tối ưu cho kiểm thử 1 chuyến đi (tối đa 5.000 điểm, RMSE/MAE bộ lọc, Geofence sandbox). |

#### B. Hiện trạng Database (SQLite thực tế ngày 16/12/2026)

Toàn bộ các bảng Nhóm 4 và Routine Lab đều đã tồn tại trong `elderly_care_gps.db` (khởi tạo qua SQLAlchemy `Base.metadata.create_all` — lưu ý thư mục `backend/alembic/versions` hiện **không tồn tại** trong dự án):

| Bảng Database | Số bản ghi hiện có | Ghi chú hiện trạng |
|---|---|---|
| `routine_profiles` | `4` | Gồm hồ sơ thiết bị thật (đều đang ở trạng thái `COLLECTING` vì mới có 1 ngày dữ liệu) và `LAB_ROUTINE_DEMO`. |
| `routine_patterns` | **`0`** | Trống hoàn toàn vì thiết bị thật chưa đủ ngày và `sync_run_to_demo_device` chưa đồng bộ `routine_patterns`. |
| `familiar_places` | `5` | Chủ yếu đến từ `LAB_ROUTINE_DEMO`. |
| `place_visits` | `1` | Rất ít vì thiếu dữ liệu nhiều ngày trong `location_records`. |
| `familiar_routes` | `6` | Đồng bộ từ `LAB_ROUTINE_DEMO`. |
| `routine_anomalies` | `5` | Đồng bộ từ `LAB_ROUTINE_DEMO`. |
| `routine_alert_settings` | `4` | Tự động tạo theo từng `routine_profiles`. |
| `anomaly_feedback` | **`0`** | Chưa có dữ liệu phản hồi người thân nào được ghi nhận. |
| `simulation_profiles` / `schedules` / `days` / `runs` | `2` / `8` / `240` / `10` | Đã có hạ tầng lưu trữ cách ly hoàn toàn. |
| `simulation_ground_truth` / `simulation_gps_records` | `40.854` / `40.290` | Đã sinh dữ liệu mẫu trước đó, chưa có nút xóa từng run. |
| `simulation_evaluation_results` | `8` | Kết quả đánh giá từ bản clone `RoutineLabEvaluator`. |

#### C. Hiện trạng Test tự động
- [test_phase7_smart_routine.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/tests/test_phase7_smart_routine.py): 1 hàm `test_phase7_all_20_mandatory_scenarios` (đã PASS) — kiểm thử trực tiếp 4 service production trên SQLite in-memory.
- [test_phase8_routine_testing_lab.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/tests/test_phase8_routine_testing_lab.py): 1 hàm `test_phase8_routine_testing_lab_end_to_end_and_data_isolation` (đã PASS) — kiểm thử luồng `RoutineLabService` + `RoutineLabEvaluator` + tính cách ly dữ liệu.

---

### 1.2. Trả lời thẳng câu hỏi trọng tâm: Routine Testing Lab hiện tại đã gọi đúng các service production chưa?

**CHƯA.** Qua đọc trực tiếp [routine_lab_evaluator.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_evaluator.py), `RoutineLabEvaluator` chỉ tái sử dụng **5 hàm tiện ích toán học** (`detect_stay_clusters`, `circular_mean_and_std_minutes`, `resample_polyline`, `symmetric_trajectory_distance_m`, `point_to_polyline_min_dist_m`), sau đó **tự viết lại một bản sao rút gọn** của quá trình học và phát hiện bất thường. Hệ quả cụ thể:

1. **Không gọi `FamiliarPlaceService` / `RoutineLearningService` / `FamiliarRouteService` / `RoutineAnomalyService`**: Nếu sửa ngưỡng hay logic ở production, kết quả trong Lab sẽ **không phản ánh** sự thay đổi đó (lệch hành vi giữa Lab và Production).
2. **Bỏ qua hoàn toàn tập `VALIDATION`**: Dòng 275–276 của `routine_lab_evaluator.py` chỉ lọc `TRAIN` và `TEST`; tập `VAL` không được dùng để hiệu chỉnh ngưỡng.
3. **Hardcode `Detection Latency`**: Dòng 361 (`60.0s`), dòng 394 (`consec * 15`), dòng 420 (`30.0s`) là hằng số cố định, **không** đo thời gian thực từ lúc bất thường bắt đầu trong Ground Truth đến lúc hệ thống phát hiện.
4. **Chỉ chấm điểm tối đa 1 cảnh báo/ngày (`day_alerts[0]`)**: Không đánh giá được chính xác kịch bản có nhiều bất thường trong cùng một ngày (`J_MULTIPLE_ANOMALIES`) hoặc phân biệt sự kiện `NEW_LOCATION_RECORDED` (ghi nhận im lặng) với cảnh báo thật.
5. **Thiếu học lịch trình theo thứ trong tuần (`RoutinePattern`)**: Không kiểm thử được sự khác biệt giữa ngày thường (Thứ 2–6) và cuối tuần (Thứ 7–CN).
6. **Hardcode chỉ số khi đồng bộ demo**: `sync_run_to_demo_device` ([routine_lab.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/api/v1/routine_lab.py#L462-L468)) đang gán cứng `avg_daily_distance_m = 2150.0`, `gps_completeness_ratio = 0.96`, `typical_walking_hours_json = [6, 7, 9, 17]`, `avg_duration_sec = 1500.0` thay vì tính từ dữ liệu mô phỏng thật.

---

### 1.3. Có thể tái sử dụng GPS Scenario Builder để sinh dữ liệu cho Nhóm 4 không?

**Nên tái sử dụng ở tầng thuật toán (Primitives), KHÔNG gộp màn hình.**
- **Lý do không dùng nguyên trang `/scenario-builder`**: `ScenarioService` ([scenario_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/scenario_service.py)) được thiết kế cho **1 chuyến đi ngắn** (`MAX_GENERATED_POINTS = 5000`), không có khái niệm lịch trình 30 ngày, phân tập Train/Val/Test hay biến thiên thói quen theo thứ trong tuần.
- **Các thành phần NÊN tái sử dụng trực tiếp từ Scenario Builder**:
  1. `routing_provider.resolve_route` + `LocalOSMAStarRoutingProvider` (chính sách nghiêm ngặt `NO_ROUTE`, tuyệt đối không nối đường thẳng xuyên nhà/hồ).
  2. `_interpolate_along_polyline` (nội suy theo hệ tọa độ phẳng cục bộ `LocalENUProjector`, chính xác hơn phép nội suy tuyến tính lat/lon hiện tại trong `routine_lab_service.py`).
  3. Cấu hình nhiễu `NoiseConfigSchema` (Gaussian noise, drift đứng yên, outlier jump, signal loss gap, duplicate, out-of-order timestamp).

---

## 2. Dữ liệu đầu vào của từng chức năng Nhóm 4

| Chức năng | Service Production | Đầu vào bắt buộc | Điều kiện kích hoạt / Ngưỡng mặc định |
|---|---|---|---|
| **1. Familiar Places** | `FamiliarPlaceService` | `StayPoint` (từ `StayPointService`, dừng `>= 3 phút`, bán kính gom cụm có xét `accuracy_m`), `Geofence`, `SavedPlace` | `NEW_PLACE` (1 lần) → `CANDIDATE_PLACE` (`>=2` lần cùng ngày) → `LEARNING_PLACE` (`>=2` ngày) → `FAMILIAR_PLACE` (`>=3` lần & `>=2` ngày & quality `>=0.45`) → `CONFIRMED_PLACE` / `IGNORED_PLACE` (do người thân xác nhận hoặc gắn Geofence/SavedPlace). |
| **2. Routine Learning** | `RoutineLearningService` | `LocationRecord` (`is_outlier=False`, `accuracy_m <= max_accuracy_m`), `PlaceVisit`, `ActivitySession(WALKING)`, `Geofence(is_primary_home=True)` | Cold Start: `< 7 ngày` = `COLLECTING`; `7–13 ngày` = `LEARNING`; `>= 14 ngày` + đủ chất lượng GPS = `ACTIVE`. |
| **3. Familiar Route Learning** | `FamiliarRouteService` | Chuỗi `PlaceVisit` liên tiếp + `LocationRecord` đáng tin cậy giữa `v1.departure_time` và `v2.arrival_time` (`30s <= dur <= 7200s`, `>= 3 điểm`, `dist >= 80m`) | Gom cụm theo cặp có hướng `(origin_id, dest_id)` với `symmetric_trajectory_distance_m <= 90m`. Trở thành `is_familiar=True` khi `>= 2` chuyến trên `>= 2` ngày (hoặc `>= 3` chuyến). Cụm thứ 2 trở đi cùng cặp điểm được gắn `is_alternative=True`. |
| **4. New Location Detection** | `RoutineAnomalyService` (Rule A1) | Điểm GPS realtime hợp lệ + `StayPoint(is_ongoing=True)` với `observed_duration_sec >= 180s` (3 phút), không ở `HOME`, không trùng `FAMILIAR`/`CONFIRMED`/`IGNORED` | Luôn ghi nhận im lặng `NEW_LOCATION_RECORDED` (`should_alert=False`, `severity=INFO`). **Không bao giờ cảnh báo ngay.** |
| **5. Route Deviation Detection** | `RoutineAnomalyService` (Rule B) | `profile.status == "ACTIVE"`, đang di chuyển (`active_stay_obs_min < 3p`), danh sách `FamiliarRoute` (gồm cả tuyến thay thế), cửa sổ `N` điểm GPS tin cậy liên tiếp trong 15 phút gần nhất | Tất cả `route_deviation_min_samples` (mặc định `4`) điểm liên tiếp cách mọi tuyến quen thuộc `> route_deviation_distance_m` (mặc định `180m`). |
| **6. Unusual Long Stay** | `RoutineAnomalyService` (Rule A2) | `profile.status == "ACTIVE"`, địa điểm mới, `StayPoint.observed_duration_sec` (đã loại trừ khoảng mất tín hiệu GPS) | `active_stay_obs_min >= new_place_long_stay_minutes` (mặc định `60 phút`) + tổng điểm đa tín hiệu `>= min_anomaly_score_to_alert` (mặc định `65`) + ngoài thời gian `cooldown_minutes`. |
| **7. Unusual Return Time** | `RoutineAnomalyService` (Rule C) | `profile.status == "ACTIVE"`, `home_gf` (vùng HOME chính), `profile.typical_home_return_min`, điểm GPS tin cậy xác nhận đang ở ngoài HOME | `cur_min > typical_home_return_min + late_return_grace_minutes` (mặc định `+45 phút`), nằm trong cửa sổ `< 360 phút` sau ngưỡng. |
| **8. Smart Anomaly Alert (Phương án B)** | `RoutineAnomalyService` + `AlertService` | Kết quả từ Rule A2, B, C + `RoutineAlertSetting` + lịch sử cooldown + `dedup_key` | Chỉ gọi `AlertService.create_alert` khi đủ điểm tin cậy, bật cờ cảnh báo tương ứng, không nằm trong cooldown và chưa trùng `dedup_key`. Dữ liệu offline (`> 600s`), outlier, `accuracy_m > max_accuracy_m`, mất tín hiệu đều bị chặn. |

---

## 3. Hiện tại đang thiếu loại dữ liệu nào?

1. **Dữ liệu dài ngày liên tục (14–30 ngày)**: Dữ liệu GPS iPhone thật hiện chỉ có **2 phiên rời rạc trên 2 thiết bị khác nhau** (`Đường về trọ`: 1 ngày 08/12 với 102 điểm; `test`: 1 ngày 14/12 với 74 điểm đứng yên). Vì vậy mọi hồ sơ thật đều dừng ở `COLLECTING`, chưa đủ 14 ngày để kích hoạt `ACTIVE`.
2. **Dữ liệu đa dạng ngữ cảnh địa điểm**: Hồ sơ mẫu hiện tại (`DEFAULT_STARTER_PROFILES`) chỉ có 3 điểm (Công viên, Chợ, Nhà người thân) — **thiếu Bệnh viện**, **thiếu cặp 2 địa điểm gần nhau (~100–130m)** để kiểm thử khả năng tách cụm, và **thiếu danh sách địa điểm mới chuẩn bám đường OSM**.
3. **Dữ liệu có sự khác biệt ngày thường vs cuối tuần & ngày nghỉ ở nhà có kiểm soát**: Hiện tại lịch trình tự động chỉ cộng cố định `+30 phút` cuối tuần, chưa có kịch bản rõ ràng như *Thứ 2–6 đi Công viên + Chợ, Thứ 7 đi Bệnh viện/Nhà người thân, Chủ nhật nghỉ ở nhà*.
4. **Dữ liệu kiểm thử nhiễu có kiểm soát theo từng kịch bản**: Hiện `RoutineTestingLabPage.tsx` khóa cứng `noiseCfg` ở mức `low` và tắt `outlier_jump_enabled`, `signal_loss_enabled`, `duplicate_enabled`, `out_of_order_enabled` — không thể kiểm thử chống báo giả khi GPS nhảy, sai số lớn hay mất tín hiệu.
5. **Ground Truth gắn nhãn cấp sự kiện (Event-level Ground Truth)**: `SimulationDay.anomalies_json` hiện chỉ lưu 1 kịch bản cho cả ngày với `trigger_min` ước lượng, chưa lưu khoảng `[start_ts, end_ts]` chính xác của từng sự kiện bất thường để tính **Detection Latency** thực tế.

---

## 4. Thiết kế Dataset GPS mô phỏng (30 ngày mặc định; hỗ trợ 7 / 14 / 30 / 60 ngày)

### 4.1. Hồ sơ người cao tuổi giả lập chuẩn (`PROFILE_ELDER_STD_30D`)

Toàn bộ tọa độ mẫu đặt trong vùng lưới đường OSM Hà Nội đã tích hợp sẵn trong `LocalOSMAStarRoutingProvider` (khu vực Nam Từ Liêm – Mễ Trì – Trung Hòa) và **mọi điểm đều được snap lên cạnh đường đi bộ OSM hợp lệ** (không nằm trong hồ/tòa nhà):

| Loại địa điểm | Tên mẫu | Vai trò kiểm thử | Tần suất dự kiến (TRAIN 20 ngày) | Thời gian dừng |
|---|---|---|---|---|
| `HOME` | Nhà riêng (Phố Đỗ Đức Dục) | Tâm vùng an toàn chính (`radius = 80m`), mốc rời/về nhà | Hằng ngày | Đêm + nghỉ trưa |
| `PARK` | Công viên Mễ Trì | Địa điểm quen thuộc cao (buổi sáng) | ~85% ngày thường (06:15–07:10) | 25–35 phút |
| `MARKET` | Chợ Mễ Trì Hạ | Địa điểm quen thuộc (buổi sáng, có tuyến thay thế hợp lệ) | ~65% ngày thường (08:30–09:15) | 20–30 phút |
| `PHARMACY` | Hiệu thuốc gần Chợ (~120m cách Chợ) | Kiểm thử phân biệt **2 địa điểm gần nhau** | ~30% (ghé độc lập, không bị gộp vào Chợ) | 10–15 phút |
| `HOSPITAL` | Phòng khám / Bệnh viện khu vực | Lịch định kỳ theo thứ (ví dụ Thứ 4 sáng) | 1 lần/tuần (3 lần / 20 ngày → `FAMILIAR_PLACE`) | 45–60 phút |
| `RELATIVE_HOME` | Nhà người thân (Trung Hòa) | Lịch cuối tuần (Thứ 7 chiều, về muộn hơn ngày thường) | 3 lần / 20 ngày (cuối tuần) | 60–90 phút |
| `NEW_PLACE_1..3` | 3 địa điểm mới (snap trên đường OSM, cách nhà 450–900m) | Chỉ xuất hiện ở `VAL` / `TEST` để test New Location, Long Stay, Route Deviation | 0 lần ở `TRAIN` | 10p (ngắn) / 75p (lâu) |

### 4.2. Nguyên tắc sinh tọa độ & kiểm soát nhiễu

1. **Bắt buộc bám đường OSM thực tế**: Dùng `resolve_route(..., movement_profile="walking", provider="auto")`. Nếu một cặp điểm trả về `NO_ROUTE`, **báo lỗi cấu hình ngay** thay vì tự nối đường thẳng xuyên nhà/hồ.
2. **Nội suy theo khoảng cách thực (Local ENU)**: Tái sử dụng `_interpolate_along_polyline` từ `scenario_service.py` để nội suy điểm Ground Truth theo chu kỳ cấu hình (`15s` khi di chuyển, `30s` khi đứng yên, hoặc tùy chỉnh `5s/10s/15s/30s`).
3. **Phân tách tuyệt đối 2 luồng dữ liệu**:
   - **Ground Truth (`simulation_ground_truth`)**: Tọa độ sạch trên đường OSM, không nhiễu, kèm `activity_state`, `place_id`, `route_id`, `anomaly_event_id`, `anomaly_label`. **Tuyệt đối không truyền vào thuật toán học hoặc phát hiện.**
   - **Simulated Raw GPS (`simulation_gps_records`)**: Sinh từ Ground Truth + mô hình lỗi có kiểm soát theo `seed` cố định (tái lập 100%):
     - `noise_level`: `none (0m)` / `low (3.5m)` / `medium (9m)` / `high (20m)`.
     - `gps_drift_enabled`: dao động ngẫu nhiên có tương quan (random walk bán kính 5–12m) khi đứng yên.
     - `outlier_jump_enabled`: tiêm cú nhảy GPS đơn lẻ `150–400m` rồi quay lại vị trí cũ (chỉ trong kịch bản test nhiễu).
     - `signal_loss_windows`: cắt bỏ hoàn toàn bản ghi trong khoảng `[t1, t2]` (không tạo tọa độ giả).
     - `out_of_order` / `duplicate`: tùy chọn kiểm thử độ bền pipeline.

### 4.3. Cấu trúc Dataset đề xuất & Ví dụ dữ liệu GPS

#### Cấu trúc JSON của 1 gói Dataset (có thể export/import để kiểm thử lặp lại)
```json
{
  "dataset_version": "1.0",
  "scenario_id": "GRP4_STD_30D_SEED42",
  "device_id": "sim_elder_std_01",
  "source": "SIMULATED",
  "seed": 42,
  "total_days": 30,
  "split_config": { "train_days": [1, 20], "val_days": [21, 24], "test_days": [25, 30] },
  "profile": { "home": { "lat": 21.0086, "lon": 105.7848, "radius_m": 80 }, "places": ["..."] },
  "injected_events_ground_truth": [
    {
      "event_id": "ev_d26_long_stay_01",
      "day_index": 25,
      "split": "TEST",
      "group": "F_UNUSUAL_LONG_STAY",
      "scenario_code": "F2_NEW_PLACE_LONG_STAY",
      "start_ts": "2026-11-26T09:15:00+07:00",
      "end_ts": "2026-11-26T10:35:00+07:00",
      "expected_record_only": false,
      "expected_anomaly_type": "UNUSUAL_LONG_STAY",
      "expected_alert": true
    }
  ],
  "records": ["..."]
}
```

#### Ví dụ 2 bản ghi GPS (Ground Truth vs Simulated Raw GPS)
```json
// Ground Truth (chỉ dùng để chấm điểm đối chiếu)
{
  "device_id": "sim_elder_std_01",
  "scenario_id": "GRP4_STD_30D_SEED42",
  "source": "SIMULATED",
  "recorded_at": "2026-11-26T06:22:15+07:00",
  "latitude": 21.010142,
  "longitude": 105.785914,
  "speed_mps": 1.08,
  "heading_deg": 32.4,
  "activity_state": "WALKING",
  "behavior_label": "NORMAL",
  "anomaly_event_id": null
}

// Simulated Raw GPS (đầu vào duy nhất cho hệ thống Nhóm 4)
{
  "device_id": "sim_elder_std_01",
  "scenario_id": "GRP4_STD_30D_SEED42",
  "source": "SIMULATED",
  "recorded_at": "2026-11-26T06:22:15+07:00",
  "latitude": 21.010168,
  "longitude": 105.785891,
  "accuracy_m": 8.4,
  "speed_mps": 1.12,
  "heading_deg": 34.1,
  "is_simulated": true
}
```

---

## 5. Phân chia Train / Validation / Test & Kiểm soát Data Leakage

### 5.1. Tỷ lệ phân chia đề xuất

| Số ngày tổng | TRAIN (Học thói quen) | VALIDATION (Chỉnh ngưỡng) | TEST (Đánh giá độc lập) |
|---|---|---|---|
| **30 ngày (Mặc định)** | **Ngày 1–20** (20 ngày — vượt chuẩn 14 ngày `ACTIVE`) | **Ngày 21–24** (4 ngày) | **Ngày 25–30** (6 ngày) |
| **14 ngày** | Ngày 1–9 (9 ngày — `LEARNING` / test ngưỡng thấp) | Ngày 10–11 (2 ngày) | Ngày 12–14 (3 ngày) |
| **7 ngày** | Ngày 1–4 (4 ngày — test Cold Start `COLLECTING`) | Ngày 5 (1 ngày) | Ngày 6–7 (2 ngày) |
| **60 ngày** | Ngày 1–40 (40 ngày — test ổn định dài hạn & thay đổi thói quen) | Ngày 41–48 (8 ngày) | Ngày 49–60 (12 ngày) |

### 5.2. Sơ đồ luồng dữ liệu & rào chắn chống Data Leakage

```mermaid
flowchart TD
    P["1. Hồ sơ giả lập & Lịch trình 30 ngày"] --> R["2. OSM Routing Provider (walking, NO_ROUTE guard)"]
    R --> GT["3A. Ground Truth Stream (chỉ lưu để đối chiếu)"]
    R --> NOISE["3B. Controlled Noise & Fault Generator"]
    NOISE --> RAW["Simulated Raw GPS (theo Virtual Time)"]

    RAW -->|"Ngày 1-20 (TRAIN ONLY)"| LEARN["4. Production Routine Learning Pipeline\n(StayPoint -> FamiliarPlace -> RoutineProfile -> FamiliarRoute)"]
    LEARN --> FROZEN["Hồ sơ thói quen đóng băng (Frozen Profile Snapshot)"]

    RAW -->|"Ngày 21-24 (VALIDATION)"| VAL["5. Threshold Tuning\n(Chỉnh ngưỡng stay_min, dev_m, grace_min)"]
    FROZEN --> VAL
    VAL --> CFG["Cấu hình tối ưu (Frozen Config)"]

    RAW -->|"Ngày 25-30 (TEST - Chưa từng thấy)"| DETECT["6. Production RoutineAnomalyService\n(evaluate_realtime_location trên Virtual Clock)"]
    FROZEN --> DETECT
    CFG --> DETECT

    DETECT --> SINK["7. Simulation Alert Sink\n(KHÔNG ghi alerts thật, KHÔNG Web Push)"]
    GT -->|"Đối chiếu độc lập"| EVAL["8. Benchmark Evaluator\n(Precision, Recall, F1, FPR, Latency, Unknown Rate)"]
    SINK --> EVAL
```

### 5.3. 5 Nguy cơ Data Leakage cần kiểm soát bắt buộc

1. **Rò rỉ tương lai khi học (`Look-ahead Leakage`)**: `recompute_profile` chỉ được query `recorded_at <= train_end_ts`. Tuyệt đối không chạy lại `recompute_profile` trên toàn bộ 30 ngày rồi mới chấm điểm Ngày 25–30.
2. **Rò rỉ địa điểm bất thường vào tập quen thuộc**: Các địa điểm mới xuất hiện ở `VAL`/`TEST` không được tự động gộp vào `familiar_places` trước khi kết thúc pha đánh giá `TEST`.
3. **Rò rỉ nhãn Ground Truth vào thuật toán**: `anomaly_label`, `expected_alert`, `place_label` trong `simulation_ground_truth` chỉ được nạp ở bước `Benchmark Evaluator`, tuyệt đối không truyền vào `RoutineLearningService` hay `RoutineAnomalyService`.
4. **Rò rỉ chỉnh ngưỡng trên TEST (`Overfitting to Test`)**: Mọi thử nghiệm thay đổi tham số (`Nhạy / Chuẩn / Chặt`) phải thực hiện trên `VALIDATION` (Ngày 21–24); sau khi chốt 1 cấu hình mới chạy chấm điểm cuối cùng trên `TEST` (Ngày 25–30).
5. **Rò rỉ thời gian thực (`Wall-clock vs Virtual Time`)**: Hiện tại `RoutineAnomalyService.evaluate_realtime_location` có dòng guard `(now - rec_ts).total_seconds() > 600.0` (dòng 178). Khi chạy kiểm thử tăng tốc, bắt buộc truyền `now_utc = record.recorded_at` (Virtual Clock) để kiểm thử đúng logic realtime của production mà không bị coi là dữ liệu offline.

---

## 6. Bảng kịch bản kiểm thử toàn diện cho 8 nhóm chức năng (A–H)

| Nhóm | Mã | Kịch bản kiểm thử | Tập chạy | Kết quả mong đợi (Phương án B) | Cảnh báo? |
|---|---|---|---|---|---|
| **A. Familiar Places** | A1 | Đến Công viên 10 lần trên 10 ngày khác nhau | TRAIN | Phân loại `FAMILIAR_PLACE`, `confidence >= 0.8` | Không |
| | A2 | Đến Chợ 8 lần trên 8 ngày khác nhau | TRAIN | Phân loại `FAMILIAR_PLACE` | Không |
| | A3 | Ghé địa điểm mới 1 lần (15 phút) | VAL/TEST | Phân loại `NEW_PLACE`, ghi nhận `NEW_LOCATION_RECORDED` | **Không** |
| | A4 | Ghé địa điểm mới 2 lần cùng ngày (A4a) vs 2 ngày khác nhau (A4b) vs 3 lần/3 ngày (A4c) | TRAIN/VAL | Lần lượt lên `CANDIDATE_PLACE` → `LEARNING_PLACE` → `FAMILIAR_PLACE` | Không |
| | A5 | Hai địa điểm gần nhau: Chợ & Hiệu thuốc cách nhau 120m | TRAIN | Tách thành **2 `FamiliarPlace` riêng**, không bị gộp nhầm | Không |
| | A6 | GPS sai số lớn (`accuracy_m = 75–120m`) quanh Công viên | VAL/TEST | Không tạo địa điểm mới giả, không làm lệch tâm cụm quen thuộc | Không |
| | A7 | Người thân xác nhận `CONFIRMED_PLACE` và loại trừ `IGNORED_PLACE` | VAL | Giữ nguyên trạng thái dù chạy `recompute` lại; `IGNORED_PLACE` không báo bất thường | Không |
| **B. Routine Learning** | B1 | Lặp lại lịch trình sáng (06:15–07:10 Công viên, 08:30–09:00 Chợ) | TRAIN | Học đúng `typical_home_exit_min` (±15p) và `RoutinePattern` buổi sáng | Không |
| | B2 | Lặp lại lịch trình chiều (16:30–17:30 đi dạo) | TRAIN | Học thêm `RoutinePattern` buổi chiều & `typical_walking_hours` | Không |
| | B3 | Có 2–3 ngày nghỉ ở nhà hoàn toàn | TRAIN | Không làm sai lệch giờ rời nhà trung bình; giữ `status = ACTIVE` | Không |
| | B4 | Biến thiên nhẹ giờ rời nhà (±20 phút) | TRAIN | `exit_std` hợp lý, `schedule_stability_score >= 0.7` | Không |
| | B5 | Biến thiên nhẹ giờ về nhà (±25 phút) | TRAIN | `typical_home_return_min` hội tụ chính xác (circular mean) | Không |
| | B6 | Ngày thường đi Công viên/Chợ; Thứ 7 đi Nhà người thân về muộn; CN ở nhà | TRAIN | Tạo `RoutinePattern` phân biệt theo `weekday = 0..4` vs `5` vs `6` | Không |
| **C. Familiar Route** | C1 | Đi tuyến Nhà → Công viên 8 lần | TRAIN | Học 1 `FamiliarRoute` chính (`is_familiar=True`, `is_alternative=False`) | Không |
| | C2 | Đi cùng tuyến nhưng tốc độ khác nhau (2.5 km/h vs 5.0 km/h) | TRAIN | Arc-length resampling (`N=24`) gộp chung **1 tuyến**, không tách đôi | Không |
| | C3 | Đi tuyến đường thay thế hợp lệ sang Chợ (3 lần) | TRAIN | Học thêm tuyến thứ 2 cùng `(origin, dest)` với `is_alternative=True` | Không |
| | C4 | Phân biệt chiều đi (`Nhà → Công viên`) và chiều về (`Công viên → Nhà`) | TRAIN | Tạo **2 tuyến có hướng riêng biệt** | Không |
| | C5 | GPS mất tín hiệu 4 phút giữa tuyến quen thuộc | VAL/TEST | Không nối đường thẳng giả, không phá vỡ tuyến quen thuộc | Không |
| | C6 | Hai con đường song song cách nhau ~110m | TRAIN/VAL | `symmetric_trajectory_distance_m > 90m` phân biệt được 2 tuyến khác nhau | Không |
| **D. New Location** | D1 | Đến địa điểm mới, dừng 15 phút | TEST | Ghi nhận `NEW_LOCATION_RECORDED` (`INFO`) | **Không** |
| | D2 | Đi ngang qua địa điểm mới (không dừng, `< 3 phút`) | TEST | Chỉ theo dõi, không tạo `StayPoint`, không cảnh báo | **Không** |
| | D3 | Đến địa điểm mới dừng 25 phút rồi quay về nhà bình thường | TEST | Ghi nhận `NEW_LOCATION_RECORDED`, kết thúc bình thường | **Không** |
| **E. Route Deviation** | E1 | Đi đúng tuyến quen thuộc (có nhiễu GPS nhẹ `3.5–9m`) | TEST | Nằm trong hành lang `180m` → Bình thường | **Không** |
| | E2 | Đi tuyến thay thế hợp lệ đã học ở TRAIN | TEST | Khớp tuyến `is_alternative=True` → Bình thường | **Không** |
| | E3 | Lệch tuyến ngắn (chỉ 1–2 mẫu GPS hoặc quay lại tuyến sau 1 phút) | TEST | Chưa đủ `route_deviation_min_samples = 4` → Không cảnh báo | **Không** |
| | E4 | Lệch tuyến kéo dài (`>= 5` mẫu liên tiếp cách tuyến `> 220m`) | TEST | Phát hiện `FAMILIAR_ROUTE_DEVIATION` | **Có** |
| | E5 | GPS outlier nhảy 300m đơn lẻ rồi về lại đường cũ | TEST | Bị lọc outlier / không đủ mẫu liên tiếp → Không cảnh báo giả | **Không** |
| **F. Unusual Long Stay** | F1 | Dừng ngắn 20 phút tại địa điểm mới (`< 60 phút`) | TEST | Chỉ ghi `NEW_LOCATION_RECORDED` | **Không** |
| | F2 | Dừng lâu 75 phút tại địa điểm mới (`>= 60 phút`, GPS ổn định) | TEST | Phát hiện `UNUSUAL_LONG_STAY` + tạo cảnh báo | **Có** |
| | F3 | Dừng lâu 90 phút tại địa điểm quen thuộc (Công viên / Nhà người thân) | TEST | Địa điểm đã `FAMILIAR_PLACE` → Không cảnh báo | **Không** |
| | F4 | Đến địa điểm mới 10 phút rồi mất tín hiệu GPS 60 phút | TEST | `observed_duration_sec` chỉ tính 10 phút (loại trừ gap) → Không báo giả `UNUSUAL_LONG_STAY` | **Không** |
| | F5 | Dừng tại địa điểm mới nhưng `accuracy_m = 95m` (`> max_accuracy_m`) | TEST | Đánh dấu `UNKNOWN` → Không báo giả | **Không** |
| **G. Unusual Return** | G1 | Về nhà đúng giờ thường lệ (±15 phút) | TEST | Bình thường | **Không** |
| | G2 | Về nhà muộn nhẹ +25 phút (`< grace 45 phút`) | TEST | Bình thường | **Không** |
| | G3 | Về nhà muộn bất thường +90 phút (vẫn xác nhận đang ở ngoài nhà) | TEST | Phát hiện `UNUSUAL_RETURN_TIME` + tạo cảnh báo | **Có** |
| | G4 | Thứ 7 về muộn nhưng đúng với lịch trình Thứ 7 đã học | TEST | Nếu so theo lịch thứ trong tuần (hoặc đang ở Nhà người thân quen) → Giảm báo giả | **Không** (cần kiểm tra giới hạn hiện tại: Rule C đang dùng 1 giá trị `typical_home_return_min` chung!) |
| | G5 | Mất tín hiệu GPS từ chiều đến tối (không có tọa độ mới) | TEST | Không có bản ghi mới hợp lệ → Không kết luận về muộn giả | **Không** |
| **H. Smart Anomaly Alert** | H1 | Chuỗi sự kiện: Địa điểm mới (15p) → Dừng lâu (75p) → Tiếp tục ở đó thêm 15p | TEST | Phút 15: chỉ ghi nhận; Phút 60+: tạo 1 cảnh báo duy nhất (chống trùng bằng `dedup_key` & `cooldown_minutes`) | **1 cảnh báo** |
| | H2 | Hồ sơ đang `COLLECTING` (`< 14 ngày`) dù dừng lâu tại điểm mới | TEST | Chỉ ghi nhận `NEW_LOCATION_RECORDED`, **không** phát cảnh báo bất thường | **Không** |
| | H3 | Dữ liệu offline đồng bộ muộn (`> 10 phút` so với hiện tại) | TEST | Guard offline chặn cảnh báo realtime giả | **Không** |
| | H4 | Người thân bấm `FALSE_ALARM` / `CONFIRM_NORMAL` vs `MARK_FAMILIAR` | TEST | `FALSE_ALARM` **không** tự biến điểm mới thành quen; chỉ `MARK_FAMILIAR` mới nâng lên `CONFIRMED_PLACE` | Không |

> **Phát hiện quan trọng ở kịch bản G4**: Trong mã nguồn hiện tại của `RoutineAnomalyService` ([routine_anomaly_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_anomaly_service.py#L408-L415)), Rule C đang so sánh với **1 giá trị `profile.typical_home_return_min` chung cho mọi ngày**, chưa phân biệt giờ về nhà riêng của ngày cuối tuần. Đây là điểm cần ghi nhận khi kiểm thử thực tế.

---

## 7. Cách sử dụng Routine Testing Lab hiện tại & Các điểm phức tạp chưa hợp lý

### 7.1. Cách hoạt động hiện tại của `/routine-testing-lab`
Hiện tại trang [RoutineTestingLabPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/RoutineTestingLabPage.tsx) đang có **2 chế độ song song** và **2 ngăn kéo (Drawer) ẩn**:
1. **Chế độ 1 – Mô phỏng trực tiếp (`live` – `LiveRoutineSandbox`)**: Vẽ 1 tuyến trên bản đồ rồi bấm nút tiêm vi phạm trực tiếp để demo 2 tab sang `/map` và `/alerts`. (Hữu ích cho demo trực quan, nhưng **không** kiểm thử được quá trình học thói quen 30 ngày).
2. **Chế độ 2 – Mô phỏng 30 ngày (`batch30`)**:
   - Thanh trên: chọn Profile, chọn số ngày (`7/14/30/60`), nút "Chạy nhanh 30 ngày", nút "Đồng bộ sang trang Thói quen".
   - Ngăn kéo 1 (`schedule`): chỉnh từng ngày, gắn kịch bản bất thường thủ công.
   - Ngăn kéo 2 (`benchmark`): chọn preset Nhạy/Chuẩn/Chặt và xem bảng Precision/Recall/F1.

### 7.2. Những điểm đang phức tạp / chưa hợp lý trên giao diện hiện tại
1. **Không rõ thứ tự thao tác**: Người dùng mở trang bị đặt mặc định vào chế độ `live` (vẽ tay), phải tự chuyển sang `batch30`, rồi lại phải mở 2 ngăn kéo ẩn (`schedule` và `benchmark`) mới thấy kịch bản và kết quả chấm điểm.
2. **Không chỉnh được cấu hình nhiễu GPS**: Biến `noiseCfg` đang bị khóa cứng read-only trong state frontend; người dùng không thể bật/tắt GPS Drift, Outlier, Signal Loss hay đổi chu kỳ lấy mẫu.
3. **Không chỉnh được tỷ lệ Train / Validation / Test**: Giao diện không cho xem hoặc chỉnh phân tách `TRAIN (1–20) / VAL (21–24) / TEST (25–30)` và không có bước tinh chỉnh ngưỡng trên `VALIDATION`.
4. **Thiếu màn hình Timeline chi tiết từng ngày** (giờ rời nhà, điểm ghé, thời gian dừng, giờ về nhà, thời điểm bất thường).
5. **Không có nút xóa từng phiên chạy mô phỏng (`SimulationRun`)**: Hiện tại chạy thử nhiều lần sẽ tích tụ hàng chục nghìn dòng trong `simulation_gps_records` (đã có `40.290` dòng) mà không có cách dọn sạch từng phiên.
6. **Đồng bộ sang `/routine` dùng số liệu gán cứng**: Làm người kiểm thử hiểu nhầm rằng số liệu trên `/routine` là kết quả tính toán thật từ 30 ngày mô phỏng.

---

## 8. Thiết kế Quy trình kiểm thử 8 bước đơn giản & Màn hình kết quả

### 8.1. Quy trình 1 luồng thẳng (Guided Wizard / Stepper 8 bước gọn nhẹ trên 1 trang)

Giữ nguyên `LiveRoutineSandbox` ở 1 tab phụ **"Demo trực tiếp (2 Tab)"**, còn tab chính **"Kiểm thử Nhóm 4 (Quy trình 8 bước)"** gom toàn bộ thao tác thành 1 luồng trực quan:

| Bước | Tên bước trên UI | Thao tác người dùng | API gọi ngầm |
|---|---|---|---|
| **Bước 1** | Chọn hồ sơ giả lập | Chọn `PROFILE_001` (Chuẩn 30 ngày đủ 6 loại địa điểm) hoặc tạo/nhân bản hồ sơ | `GET /api/v1/routine-lab/profiles` |
| **Bước 2** | Chọn số ngày & Split | Chọn `30 ngày` (mặc định: `TRAIN 1–20`, `VAL 21–24`, `TEST 25–30`) hoặc `7/14/60` ngày | State cấu hình |
| **Bước 3** | Tạo lịch trình | Chọn **Tự động sinh** (theo Seed) hoặc **Chỉnh tay từng ngày** (gồm đánh dấu ngày nghỉ, lịch cuối tuần) | `POST /schedules/auto-generate` · `PATCH /days/{day_id}` |
| **Bước 4** | Chọn kịch bản bất thường & Nhiễu GPS | Tick chọn các kịch bản A–H cần chèn vào tập `VAL`/`TEST` + bật/tắt Noise/Drift/Outlier/Signal Loss | `PATCH /days/{day_id}` |
| **Bước 5** | Sinh dữ liệu GPS | Bấm **"Sinh dữ liệu GPS"** (chạy tăng tốc theo Virtual Time, hiển thị tiến độ + tổng số điểm GT & Raw) | `POST /schedules/{id}/run` |
| **Bước 6** | Chạy Routine Learning (TRAIN) | Bấm **"Học thói quen (Chỉ tập TRAIN)"** → chạy **service production** trên tập TRAIN, đóng băng hồ sơ | `POST /runs/{id}/train` *(đề xuất)* |
| **Bước 7** | Chạy Anomaly Detection (VAL → TEST) | Chọn ngưỡng trên `VAL`, sau đó bấm **"Chạy kiểm thử độc lập trên TEST"** qua `RoutineAnomalyService` production + Virtual Clock | `POST /runs/{id}/evaluate` *(nâng cấp gọi production)* |
| **Bước 8** | Xem kết quả & Dọn dẹp | Xem 4 tab kết quả ngay bên dưới + Xuất CSV/JSON + Nút **"Xóa phiên mô phỏng này"** | `GET /runs/{id}/evaluations` · `DELETE /runs/{id}` *(đề xuất)* |

> Ngoài ra giữ 1 nút **"Chạy tự động Bước 5 → 8"** cho người muốn kiểm thử nhanh chỉ bằng 1 cú click sau khi chọn hồ sơ & kịch bản.

### 8.2. Thiết kế Màn hình Kết quả Kiểm thử (4 khu vực rõ ràng)

1. **Tab 1 – Tổng quan (Overview Cards)**:
   - Số ngày mô phỏng (`TRAIN / VAL / TEST`) · Tổng số bản ghi GPS (`Ground Truth` / `Simulated Raw`).
   - Số địa điểm được học (`FAMILIAR` / `LEARNING` / `NEW`) · Số tuyến đường được học (Chính / Thay thế).
   - Số sự kiện bất thường đã chèn (Ground Truth) · Số bất thường phát hiện đúng (`TP`) · Số cảnh báo giả (`FP`) · Số bị bỏ sót (`FN`).
2. **Tab 2 – Bản đồ đối chiếu (MapLibre 2D/3D)**:
   - Tái sử dụng `GpsMap` hiện có với bộ lọc chọn ngày (`Ngày 1..30`) và 5 lớp bật/tắt độc lập:
     - Tuyến đường đã di chuyển (Raw GPS vs Ground Truth).
     - Địa điểm quen thuộc đã học (từ TRAIN).
     - Địa điểm mới phát hiện (ghi nhận im lặng).
     - Điểm dừng (`StayPoint`).
     - Vị trí phát hiện bất thường (đánh dấu đúng `TP` xanh lá / báo giả `FP` đỏ / bỏ sót `FN` cam).
3. **Tab 3 – Timeline từng ngày**:
   - Hiển thị trục thời gian trực quan của ngày đang chọn: **Giờ rời nhà** → **Chuyến đi** → **Địa điểm ghé & Thời gian dừng** → **Sự kiện bất thường (GT vs Hệ thống phát hiện + độ trễ giây)** → **Giờ về nhà**.
4. **Tab 4 – Đánh giá thuật toán (Benchmark Table)**:
   - Bảng so sánh nhiều cấu hình ngưỡng (`Nhạy / Chuẩn / Chặt` hoặc tùy chỉnh), tính hoàn toàn từ Ground Truth sự kiện và kết quả thật của production service:
     - `Precision`, `Recall`, `F1-score`.
     - `False Positive Rate (FPR)`, `False Alarm per Day`, `False Negative (FN)`.
     - `Detection Latency` (giây thực tế = `detected_at - gt_event.start_ts`, trung bình & P90).
     - `Unknown Rate` (tỷ lệ điểm GPS bị từ chối do `accuracy_m` kém / outlier).
     - Bảng phân rã theo từng nhóm kịch bản **A–H** (Pass/Fail từng nhóm).

---

## 9. Danh sách Module tái sử dụng, API & Quy định Cách ly dữ liệu

### 9.1. Module tái sử dụng (KHÔNG viết lại)
- **Production Group 4**: `FamiliarPlaceService`, `RoutineLearningService`, `FamiliarRouteService`, `RoutineAnomalyService`, `StayPointService`.
- **Routing & GPS Primitives**: `routing_provider.resolve_route`, `LocalOSMAStarRoutingProvider`, `scenario_service._interpolate_along_polyline`, `LocalENUProjector`, `NoiseConfigSchema`.
- **Frontend**: `GpsMap` (`MapLibreGpsCanvas`), `RoutinePage.tsx`, `routineLabApi.ts`.

### 9.2. Danh sách API sử dụng (Hiện có & Đề xuất mở rộng nhẹ)

| API Endpoint | Trạng thái | Mục đích |
|---|---|---|
| `GET/POST/DELETE /api/v1/routine-lab/profiles` | Đã có | Quản lý hồ sơ người cao tuổi giả lập |
| `POST /api/v1/routine-lab/schedules/auto-generate` | Đã có (cần đổi mặc định split 20/4/6 & snap OSM) | Sinh lịch trình 7/14/30/60 ngày có phân tập TRAIN/VAL/TEST |
| `PATCH /api/v1/routine-lab/days/{day_id}` | Đã có | Chỉnh lịch trình thủ công & gắn kịch bản A–H |
| `POST /api/v1/routine-lab/schedules/{id}/run` | Đã có | Sinh Ground Truth + Simulated Raw GPS tăng tốc |
| `GET /api/v1/routine-lab/runs/{id}/days/{day_idx}/stream` | Đã có | Lấy tọa độ GT/Raw + Timeline để vẽ bản đồ từng ngày |
| `POST /api/v1/routine-lab/runs/{id}/evaluate` | Đã có (cần nâng cấp gọi production services + hỗ trợ `split=VAL\|TEST`) | Chạy Routine Learning trên TRAIN + Anomaly Detection trên VAL/TEST |
| `GET /api/v1/routine-lab/runs/{id}/export?fmt=csv\|json` | Đã có | Xuất báo cáo đánh giá thuật toán |
| `DELETE /api/v1/routine-lab/runs/{id}` | **Đề xuất thêm mới** | Xóa sạch toàn bộ 1 phiên mô phỏng (`SimulationRun` + cascade GT, Raw, Evaluation) |
| `DELETE /api/v1/routine-lab/schedules/{id}` | **Đề xuất thêm mới** | Xóa 1 lịch trình mô phỏng và các run liên quan |

### 9.3. Cam kết Cách ly Dữ liệu Bắt buộc
- Mọi phiên kiểm thử Nhóm 4 chạy trong **in-memory SQLite / session cách ly tạm** (khi gọi trực tiếp 4 service production) hoặc chỉ ghi vào bảng `simulation_*` — **tuyệt đối không ghi** vào `location_records`, `alerts`, `geofence_events`, `routine_profiles` của thiết bị thật.
- **176 bản ghi GPS iPhone thật** (`is_simulated = 0`) giữ nguyên vẹn 100% (xác minh bằng SHA-256 trước và sau mỗi đợt kiểm thử).
- Không gửi Web Push thật, không phát WebSocket sang tài khoản người thân trong chế độ Batch Testing.
- Mọi báo cáo kết quả đều gắn nhãn rõ **`Dữ liệu mô phỏng (SIMULATED)`** và không dùng để khẳng định độ chính xác ngoài thực tế.

---

## 10. Đề xuất Phương án Triển khai (Chờ duyệt trước khi lập trình)

Để triển khai gọn gàng, không phá vỡ các tính năng hiện có (53 Backend tests & 17 Frontend tests đang PASS), đề xuất chia làm **4 giai đoạn nhỏ**:

1. **Giai đoạn 1 – Chuẩn hóa Bộ sinh dữ liệu 30 ngày & Chống lệch đường OSM**:
   - Nâng cấp `routine_lab_service.py`: đặt mặc định split `20/4/6` (67%/13%/20%), bổ sung hồ sơ mẫu đủ 6 loại địa điểm (thêm Bệnh viện, Hiệu thuốc gần Chợ 120m, 3 điểm mới snap OSM), bỏ fallback nối đường thẳng, dùng `LocalENUProjector` nội suy, lưu `event_id` + `[start_ts, end_ts]` vào Ground Truth.
   - Bổ sung API `DELETE /api/v1/routine-lab/runs/{run_id}` và `DELETE /api/v1/routine-lab/schedules/{schedule_id}`.
2. **Giai đoạn 2 – Nối `RoutineLabEvaluator` vào 4 Service Production (Chạy trên In-Memory Sandbox cách ly)**:
   - Thay bản clone rút gọn trong `routine_lab_evaluator.py` bằng luồng chạy **đúng 4 service production** (`FamiliarPlaceService`, `RoutineLearningService`, `FamiliarRouteService`, `RoutineAnomalyService`) trên 1 DB SQLite in-memory cách ly tạm cho mỗi lần đánh giá → vừa đảm bảo **0 byte ghi vào DB thật**, vừa kiểm thử **100% logic production thật** (kể cả `RoutinePattern`, `NEW_LOCATION_RECORDED`, `CANDIDATE_PLACE`, `cooldown`, `dedup_key`).
   - Hỗ trợ chấm riêng tập `VAL` (tinh chỉnh ngưỡng) và tập `TEST` (chấm cuối độc lập), tính `Detection Latency` thật từ `detected_at - gt_event.start_ts`, chấm điểm cấp từng sự kiện (Event-level) theo 8 nhóm A–H.
   - Sửa `sync_run_to_demo_device` tính số liệu thật từ run (bỏ số hardcode `2150.0` / `0.96`) và đồng bộ luôn `RoutinePattern`.
3. **Giai đoạn 3 – Nâng cấp Giao diện `/routine-testing-lab` theo Quy trình 8 bước & 4 Tab Kết quả**:
   - Gộp giao diện Batch Testing thành luồng 8 bước tuyến tính dễ hiểu (kèm nút "Chạy nhanh 1 click"), mở khóa bảng cấu hình Nhiễu GPS & tỷ lệ Train/Val/Test, thêm Tab Timeline ngày, bảng Pass/Fail theo 8 nhóm A–H và nút Xóa phiên mô phỏng.
4. **Giai đoạn 4 – Kiểm thử hồi quy & Nghiệm thu**:
   - Bổ sung bộ test tự động cho đủ 8 nhóm kịch bản A–H và kiểm tra Data Leakage, xác minh SHA-256 176 bản ghi iPhone thật, kiểm tra Desktop + iPhone bằng Playwright.
