# BÁO CÁO TRIỂN KHAI PHASE 5 – GPS SCENARIO BUILDER
## Interactive Route Designer & Synthetic GPS Data Generator

**Dự án:** Elderly Care – GPS Tracking Module  
**Giai đoạn:** Phase 5 – GPS Scenario Builder (Admin/Developer Tool)  
**Ngày hoàn thành:** 14/12/2026  
**Trạng thái:** Hoàn thành, đã kiểm thử Backend (`35/35`), Frontend (`16/16`), Production Build (`tsc -b && vite build`), và Live Chrome E2E (`Desktop 1440×900` + `iPhone 390×844`, `0` console/page errors).

---

## 1. Tổng quan & Kiến trúc tích hợp

**GPS Scenario Builder** (`/scenario-builder`) được xây dựng trực tiếp trong kiến trúc API-first của dự án **Elderly Care GPS Tracking Module**, tái sử dụng hoàn toàn:
- **Local OSM Road Graph** (`backend/app/data/road_networks/hanoi_west_roads.geojson` + `hanoi_badinh_tayho_roads.geojson`, 3.898 tuyến đường Hà Nội) từ Phase 2.3.
- **LocationFilterInterface & AnalysisService** (9 thuật toán lọc GPS: `raw`, `phase1_rules`, `moving_average`, `median`, `kalman_standard`, `kalman_adaptive`, `kalman_adaptive_drift`, `kalman_rts_smoother`, `map_matching`) từ Phase 2 / 2.1 / 2.3.
- **Geofencing Accuracy-Aware + Movement Hysteresis** từ Phase 4.1 và **Prolonged Absence / Signal Loss** logic từ Phase 4.2A (chạy ở chế độ **SANDBOX thuần bộ nhớ**).
- **Leaflet + OpenStreetMap** phía Frontend, bảo toàn 100% các trang Caregiver/Elderly hiện có.

---

## 2. Phân quyền RBAC & Cô lập tuyệt đối dữ liệu thật

- **Admin-only Gate:**
  - Backend: Mọi endpoint dưới `/api/v1/scenarios/*` sử dụng `require_admin_user` — trả `403 Forbidden` cho `caregiver` và `elderly`.
  - Frontend: Route `/scenario-builder` chỉ hiển thị trong nhóm **"Nâng cao & Lab"** dành cho Admin; nếu không phải Admin sẽ hiển thị màn hình khóa quyền rõ ràng.
- **Cô lập cơ sở dữ liệu:**
  - Tạo 2 bảng riêng biệt qua Alembic migration `0003_phase5_scenario_builder.py`: `scenarios` và `scenario_runs`.
  - Mọi bản ghi gắn cờ `is_simulated = True`, `sandbox_only = True`.
  - **Không bao giờ** ghi vào bảng `location_records`, `alerts`, `absence_sessions`, hay gửi Web Push VAPID thật.
- **Xác minh thực tế trên `elderly_care_gps.db`:**
  - Số bản ghi GPS thật (`is_simulated = 0`): **176 / 176** (bảo toàn 100%, không bị thay đổi hay xóa).
  - Số cảnh báo thật phát sinh từ Sandbox: **0**.
- **Dọn dẹp dữ liệu mô phỏng:**
  - Hỗ trợ xóa từng lần chạy (`DELETE /api/v1/scenarios/{scenario_id}/runs/{run_id}`), xóa từng kịch bản (`DELETE /api/v1/scenarios/{scenario_id}`), và dọn sạch toàn bộ mô phỏng (`DELETE /api/v1/scenarios/simulation/purge`).

---

## 3. Công cụ vẽ hành trình (Click-to-Draw & Freehand)

| Chế độ | Tính năng đã triển khai |
|---|---|
| **Click-to-Draw** | Click lên bản đồ tạo Waypoint A → B → C..., kéo thả (drag) từng waypoint để tính lại tuyến, sửa tên/thời gian dừng, xóa từng điểm, **Undo/Redo**, **Xóa đường**. |
| **Freehand Drawing** | Giữ chuột hoặc chạm cảm ứng (Mouse & Touch) kéo vẽ tự do trên bản đồ, tự động rút gọn điểm bằng thuật toán **Ramer–Douglas–Peucker (RDP)** giữ nguyên hình dạng, sau đó tự động đưa về mạng lưới đường giao thông. |

---

## 4. Routing Provider Interface & Xử lý lỗi minh bạch

Xây dựng interface độc lập `RoutingProviderInterface` trong `backend/app/services/routing_provider.py`:

| Provider | Cơ chế hoạt động | Ưu điểm / Giới hạn |
|---|---|---|
| **`LocalOSMAStarRoutingProvider`** (Mặc định) | Thuật toán tìm đường **A\*** trên đồ thị OSM cục bộ (3.898 ways tại Hà Nội). Hỗ trợ sinh **tuyến thay thế** bằng cơ chế phạt trọng số cạnh (edge-penalty re-routing). | 100% miễn phí, không API key, chạy offline, độ trễ < 50 ms, không gửi tọa độ ra ngoài. Giới hạn trong vùng bản đồ cục bộ đã nạp. |
| **`OSRMRoutingProvider`** (Tùy chọn / Fallback) | Gọi OSRM HTTP Route API (`foot`, `cycling`, `driving`). | Bao phủ toàn cầu; tuy nhiên public demo server có giới hạn rate-limit và có thể lỗi kết nối/TLS. |

**Nguyên tắc an toàn bắt buộc:**
- Hệ thống **KHÔNG BAO GIỜ** âm thầm nối đường thẳng khi không tìm thấy tuyến đường.
- Trả về trạng thái tường minh: `ROUTED`, `NO_ROUTE`, hoặc `PROVIDER_UNAVAILABLE` kèm thông báo lý do và nút **"Thử lại bám đường"** / đổi provider.

---

## 5. Thiết lập thời gian & Cảnh báo vận tốc bất hợp lý

- Hỗ trợ 2 chế độ:
  1. **Tổng thời gian hành trình** (`total_duration_sec`): tự phân bổ tỷ lệ theo chiều dài thực tế từng đoạn.
  2. **Thời gian từng đoạn** (`segment_durations_sec`) + thời gian dừng tại mỗi waypoint (`dwell_sec`).
- **Movement Profile** (`slow_walking`, `normal_walking`, `bicycle`, `motorbike`, `car`): tự động kiểm tra vận tốc từng đoạn và phát cảnh báo trực quan (`speed_warnings`) nếu vượt ngưỡng vật lý hợp lý (ví dụ đi bộ nhưng thiết lập tốc độ 40 km/h).

---

## 6. Bộ sinh dữ liệu GPS mô phỏng có tái lập (Seeded Generator)

Module `backend/app/services/scenario_service.py` tách biệt rõ ràng:
1. **`ground_truth`**: Đường đi thực tế bám đường giao thông, lấy mẫu đều không nhiễu, làm chuẩn đối chiếu chính xác.
2. **`simulated_raw`**: Dữ liệu GPS mô phỏng giống cảm biến thật, tái lập **100% giống hệt nhau** khi cùng `random_seed` (`random.Random(seed)`):
   - Chu kỳ lấy mẫu (`sampling_interval_sec`): `1s`, `3s`, `5s`, `10s`, `15s`, `30s`.
   - Mức nhiễu Gaussian theo hệ tọa độ phẳng ENU: `none`, `low (~3m)`, `medium (~8m)`, `high (~20m)`, `extreme (~40m)`.
   - **GPS Drift** khi đứng yên / dừng tại waypoint.
   - **Mất tín hiệu GPS (Signal Loss)** một khoảng thời gian cấu hình giữa hành trình.
   - **Điểm nhảy bất thường (Outlier Jump)** (ví dụ nhảy ±120 m).
   - **Bản ghi trùng `event_id` (Duplicate)** và **sai thứ tự thời gian (Out-of-order)** để kiểm thử khả năng chịu lỗi của pipeline.

---

## 7. Timeline phát lại (Playback)

- Hỗ trợ đầy đủ: **Play / Pause / Stop / Replay**, tốc độ **0.5x – 1x – 2x – 5x – 10x**, thanh kéo **Scrubber** tua đến bất kỳ thời điểm nào.
- Hiển thị telemetry trực tiếp theo từng điểm: thứ tự điểm, thời gian, vận tốc (m/s & km/h), sai số `accuracy_m`, và tự động dọn timer sạch sẽ khi rời trang.

---

## 8. Benchmark 9 thuật toán với Ground Truth thật

Thử nghiệm trực tiếp trên kịch bản thực tế vẽ bằng Click-to-Draw trên bản đồ Hà Nội (`1.527 m`, `121 điểm`, `sampling = 5s`, `noise = medium (~8m)`, `seed = 42`):

| Thuật toán | RMSE vs Ground Truth (m) | MAE (m) | P95 Error (m) | Ghi chú |
|---|---:|---:|---:|---|
| `raw` (Simulated Raw GPS) | 11.68 m | 10.37 m | 20.14 m | Đường cơ sở chưa lọc |
| `phase1_rules` | 11.68 m | 10.37 m | 20.14 m | Không có outlier cực lớn nên giữ nguyên |
| `moving_average` | 13.74 m | 12.63 m | 21.68 m | Bị trễ pha (lag) khi di chuyển |
| `median` | 14.74 m | 13.51 m | 24.06 m | Bị trễ pha lớn hơn ở đoạn rẽ |
| `kalman_standard` | 9.92 m | 8.73 m | 17.88 m | Giảm 15.1% RMSE |
| `kalman_adaptive` | **5.85 m** | **5.11 m** | **10.72 m** | **Giảm 49.9% RMSE** (Realtime tối ưu) |
| `kalman_adaptive_drift` | **5.85 m** | **5.11 m** | **10.72 m** | Ổn định khi có đoạn dừng |
| `kalman_rts_smoother` | **4.29 m** | **3.88 m** | **7.01 m** | **Giảm 63.3% RMSE** (Offline/History tối ưu) |
| `map_matching` | 11.79 m | 10.46 m | 20.14 m | Bám đường trực tiếp từ điểm thô |

> **Nhận xét khoa học:** Nhờ có `Ground Truth` tách biệt, đây là lần đầu tiên hệ thống đo được **RMSE / MAE / P95 thật** trên hành trình thực tế theo mạng đường Hà Nội, khẳng định rõ ưu thế của `Adaptive-R Kalman` (realtime) và `RTS Smoother` (lịch sử).

---

## 9. Kiểm thử SANDBOX Geofencing & Smart Safety

- Endpoint `POST /api/v1/scenarios/{scenario_id}/runs/{run_id}/sandbox-safety` mô phỏng thuần bộ nhớ:
  - Vùng `HOME` tùy chỉnh bán kính (`m`) & ngưỡng vắng nhà tối đa (`phút`).
  - Phát hiện chính xác `GEOFENCE_EXIT`, `GEOFENCE_ENTER`, `PROLONGED_ABSENCE`, `GPS_SIGNAL_LOST` theo đúng luật Accuracy-Aware & Movement Hysteresis.
  - Luôn gắn cờ `sandbox_mode = true`, `real_alerts_created = 0`, `real_push_sent = 0`.

---

## 10. Xuất dữ liệu mô phỏng (CSV / JSON / GPX)

- Endpoint `GET /api/v1/scenarios/{scenario_id}/runs/{run_id}/export?format=csv|json|gpx&track=simulated|ground_truth|both`.
- Mọi file xuất ra đều gắn nhãn rõ **`[SIMULATED]`** / `is_simulated=true` trong metadata/header để tránh tuyệt đối nhầm lẫn với dữ liệu GPS thật.

---

## 11. Danh sách file đã tạo & cập nhật

### Backend
- `backend/app/models/models.py`, `backend/app/models/__init__.py`: Thêm bảng `Scenario`, `ScenarioRun`.
- `backend/migrations/versions/0003_phase5_scenario_builder.py`: Alembic migration Phase 5.
- `backend/app/schemas/scenario.py`: Pydantic contracts cho Routing, Scenarios, Runs, Ground-Truth Benchmark, Sandbox Safety.
- `backend/app/services/routing_provider.py`: `RoutingProviderInterface`, `LocalOSMAStarRoutingProvider`, `OSRMRoutingProvider`.
- `backend/app/services/scenario_service.py`: Seeded GPS generator, duration/speed validator, Ground-Truth RMSE/MAE/P95 evaluator, pure in-memory SANDBOX safety evaluator, CSV/JSON/GPX exporter.
- `backend/app/api/v1/scenarios.py`, `backend/app/main.py`: 13 REST endpoints Admin-only dưới `/api/v1/scenarios/*`.
- `backend/tests/test_phase5_scenario_builder.py`: Bộ kiểm thử tự động toàn diện Phase 5.

### Frontend & Docs
- `frontend/src/types/scenario.ts`, `frontend/src/services/scenarioApi.ts`: TypeScript types & API client.
- `frontend/src/pages/ScenarioBuilderPage.tsx`: Giao diện GPS Scenario Builder (~70% bản đồ, Click-to-Draw, Freehand RDP, Routing status & alternatives, Generator, Timeline Playback, Benchmark table, Sandbox Safety, Export, Purge).
- `frontend/src/App.tsx`, `frontend/src/components/layout/AppLayout.tsx`: Đăng ký route `/scenario-builder` và menu Admin **"Nâng cao & Lab"**.
- `docs/openapi.json` (59 paths), `docs/API_INTEGRATION.md` (Section 3.6).

---

## 12. Kết quả kiểm thử tổng hợp

| Hạng mục | Lệnh chạy | Kết quả |
|---|---|---|
| Backend Unit & Integration Tests | `pytest -v` | **35 / 35 PASS** (`43.93s`) |
| Frontend Unit Tests | `npm test -- --run` | **16 / 16 PASS** |
| Frontend Production Build | `tsc -b && vite build` | **PASS (0 lỗi TypeScript / Build)** |
| Live Chrome E2E (`Desktop 1440×900` + `iPhone 390×844`) | Playwright Chrome | **PASS (0 Console errors, 0 Page errors)** |
| Database Real GPS Isolation | SQLite query | **176 / 176 bản ghi thật nguyên vẹn, 0 cảnh báo thật từ Sandbox** |

---

## 13. Ảnh chụp giao diện thực tế

### Desktop (`1440×900`) — Thiết kế tuyến bám đường OSM cục bộ & Sinh 121 điểm GPS mô phỏng
![GPS Scenario Builder Desktop](screenshots/phase5_scenario_builder_desktop.png)

### Desktop (`1440×900`) — Benchmark 9 thuật toán với Ground Truth (RMSE / MAE / P95) & Sandbox
![GPS Scenario Builder Benchmark Desktop](screenshots/phase5_scenario_builder_benchmark_desktop.png)

### Mobile iPhone (`390×844`) — Giao diện Responsive
![GPS Scenario Builder iPhone](screenshots/phase5_scenario_builder_iphone.png)

---

## 14. Hạn chế còn tồn tại & Hướng phát triển

1. **Phạm vi bản đồ định tuyến cục bộ (`LocalOSMAStarRoutingProvider`):** Hiện bao phủ khu vực Hà Nội đã nạp sẵn (`3.898` đường). Khi vẽ hành trình ngoài vùng này, người dùng có thể chọn provider `OSRM Public` hoặc nạp thêm file GeoJSON OSM của tỉnh/thành phố mong muốn vào `backend/app/data/road_networks/`.
2. **Public OSRM Demo Server:** Không phù hợp cho tải lớn/production do giới hạn rate-limit; trong tương lai có thể tự host OSRM/Valhalla bằng Docker miễn phí nếu cần định tuyến toàn quốc.
3. **Biểu đồ chuyên sâu trong Scenario Builder:** Hiện bảng RMSE/MAE/P95 đã hiển thị trực tiếp và vẽ đối chiếu trên bản đồ; có thể bổ sung thêm biểu đồ sai số theo thời gian (Error vs Time) trong các đợt nâng cấp tiếp theo.
