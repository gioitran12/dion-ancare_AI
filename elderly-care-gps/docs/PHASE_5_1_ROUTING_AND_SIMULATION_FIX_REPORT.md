# BÁO CÁO SỬA LỖI PHASE 5.1 – ROUTING ENGINE & GPS SIMULATION FIX
## Khắc phục tận gốc lỗi bám đường giao thông OSM, Ground Truth, Simulated Raw GPS & Phân lớp bản đồ

**Dự án:** Elderly Care – GPS Tracking Module  
**Giai đoạn:** Phase 5.1 – GPS Scenario Builder Routing & Simulation Fix  
**Ngày hoàn thành:** 14/12/2026  
**Trạng thái:** Hoàn thành, đã kiểm chứng bằng dữ liệu định lượng 7 kịch bản, ảnh thực tế Hồ Hoàn Kiếm (Trước & Sau), Backend `36/36 PASS`, Frontend `17/17 PASS`, Production Build `0` lỗi, Live Chrome E2E `0` console/page errors.

---

## 1. Nguyên nhân gốc của lỗi

Qua kiểm tra toàn bộ pipeline (`Frontend Draw → RoutingProvider → ScenarioService → Map Overlay`), chúng tôi xác định **5 nguyên nhân gốc**:

1. **Thiếu định tuyến đi bộ OSM thực tế ngoài vùng GeoJSON cục bộ & lỗi SSL với demo OSRM mặc định:**
   - Hai file GeoJSON cục bộ (`hanoi_west_roads.geojson`, `hanoi_badinh_tayho_roads.geojson`) chỉ phủ kinh độ `105.7739–105.8384`, chưa phủ khu vực Hồ Hoàn Kiếm (`105.852–105.856`).
   - `OSRMRoutingProvider` cũ trỏ tới `https://router.project-osrm.org` (vốn chỉ chạy profile ô tô ngay cả khi ghi `/foot/`, đồng thời gặp lỗi `SSL: CERTIFICATE_VERIFY_FAILED` do lệch đồng hồ hệ thống).
2. **`ScenarioService.generate_run()` âm thầm nối đường thẳng khi thiếu `route_geometry`:**
   - Dòng `geom = sc_resp.route_geometry if len >= 2 else [(w.lat, w.lon) for w in wps]` khiến khi chưa bám đường thành công, bộ sinh GPS tự nối thẳng qua mặt hồ và tòa nhà, sau đó cộng nhiễu Gaussian tạo ra đường răng cưa chéo qua hồ Hoàn Kiếm như ảnh phản ánh.
3. **`LocalOSMAStarRoutingProvider` chỉ Snap vào đỉnh đồ thị (vertex) và không phân biệt loại đường:**
   - `_nearest_node()` bắt waypoint nhảy về đỉnh gần nhất thay vì chiếu vuông góc lên cạnh đường thực tế, gây lệch điểm đầu/cuối.
   - Không lọc bỏ `motorway`/`trunk` cho người đi bộ (`walking`) và không ưu tiên `footway`/`pedestrian`/`path`/`residential`/`steps`.
4. **Nội suy tọa độ & rút gọn nét vẽ bằng độ `(lat, lon)` thay vì mét ENU:**
   - `_interpolate_along_polyline()` nội suy tuyến tính trực tiếp trên độ kinh/vĩ độ và dùng chung 1 vận tốc trung bình toàn tuyến (`segment_index = 0`), bỏ qua vận tốc riêng từng đoạn.
   - `simplifyLatLon()` phía Frontend dùng `Math.hypot(dLat, dLon)` theo độ thay vì khoảng cách mét Haversine.
5. **Thiếu phân tách trực quan 4 lớp bản đồ & không ngắt đoạn Simulated Raw qua khoảng mất tín hiệu:**
   - Bản đồ chưa có thanh bật/tắt độc lập và chú thích riêng cho 4 lớp: **Ground Truth (OSM)**, **Simulated Raw GPS**, **Filtered GPS (Kalman)** và **Map Matching (OSM)**, chưa có nhãn `A/B` rõ ràng và tooltip tọa độ chi tiết.

---

## 2. Những file đã sửa

| File | Thay đổi chính |
|---|---|
| `backend/app/services/routing_provider.py` | Nâng cấp `LocalOSMAStarRoutingProvider` (chiếu vuông góc ENU lên cạnh đường + tách cạnh động, trọng số ưu tiên đường đi bộ, loại trừ `motorway`/`trunk` cho walking, loại trừ `footway`/`steps` cho car) & nâng cấp `OSRMRoutingProvider` dùng **FOSSGIS OpenStreetMap** tách riêng profile (`routed-foot`, `routed-bike`, `routed-car`), trích xuất hình học từng chặng (`steps=true`), kiểm tra khoảng cách Snap tối đa (`150m`), trả `NO_ROUTE` minh bạch. |
| `backend/app/schemas/scenario.py` | Bổ sung `waypoint_snap_distances_m` và `snapped_waypoints` vào `RouteSnapResponse`. |
| `backend/app/services/scenario_service.py` | Cấm tuyệt đối fallback đường thẳng trong `generate_run()`; nội suy Ground Truth theo **Local ENU mét**; tách `route_geometry` theo từng đoạn waypoint (`_split_geometry_at_waypoints`) để giữ đúng `segment_index`, vận tốc từng đoạn & điểm dừng; giới hạn nhiễu Gaussian chuẩn ở `±2.5σ` (chỉ tạo spike lớn khi bật `OUTLIER_JUMP`); gắn `accuracy_m` biến thiên theo sai số tức thời; bổ sung thống kê `raw_vs_gt_rmse_m`, `raw_vs_gt_p95_m`, `timestamps_monotonic`. |
| `frontend/src/types/scenario.ts` | Đồng bộ kiểu TypeScript `waypoint_snap_distances_m` và `snapped_waypoints`. |
| `frontend/src/pages/ScenarioBuilderPage.tsx` | Thay `simplifyLatLon` bằng `simplifyByMeters` (Haversine mét); xây dựng thanh bật/tắt độc lập & chú thích 4 lớp bản đồ (**Ground Truth xanh lá**, **Simulated Raw cam/đỏ ngắt đoạn qua signal-loss gap**, **Filtered Kalman xanh ngọc**, **Map Matching xanh dương**); marker đầu **A** (xanh lá) / cuối **B** (đỏ) kèm `<Tooltip>` tọa độ; tự động tính lớp Kalman & Map Matching ngay sau khi sinh GPS. |
| `backend/tests/test_phase5_scenario_builder.py` | Bổ sung test hồi quy Phase 5.1 (`test_phase5_1_edge_snap_pedestrian_rules_no_straight_line_fallback_and_per_segment_gt`). |
| `frontend/src/tests/scenarioBuilderLayers.test.tsx` | Bổ sung unit test Vitest kiểm tra hiển thị và bật/tắt độc lập 4 lớp bản đồ. |

---

## 3. Những thuật toán & cơ chế đã cải thiện

1. **ENU Edge-Projection Waypoint Snapping & Dynamic Edge Splitting:** Chiếu điểm người dùng click lên cạnh đường gần nhất trong hệ tọa độ phẳng cục bộ ENU `(x, y)` theo mét (`t ∈ [0, 1]`), tạo nút ảo ngay trên cạnh đường để chạy A\*, loại bỏ hoàn toàn hiện tượng đường nhảy vọt ra ngoài lề đường.
2. **Profile-Specific OSM Pedestrian Routing:**
   - Offline cục bộ: ưu tiên `footway` (`0.90`), `pedestrian` (`0.90`), `path` (`0.95`), `living_street` (`0.95`), `residential` (`1.00`), `steps` (`1.05`), `service` (`1.15`); **loại trừ** `motorway`, `trunk`.
   - Toàn cầu (miễn phí, mã nguồn mở, không cần API key): tích hợp **FOSSGIS OpenStreetMap OSRM** (`/routed-foot/route/v1/foot`, `/routed-bike/route/v1/bike`, `/routed-car/route/v1/driving`), đảm bảo bám sát lối đi bộ, cầu đi bộ (như Cầu Thê Húc), vỉa hè, đường công viên ở bất kỳ khu vực nào trên bản đồ OSM.
3. **Strict No-Straight-Line Contract:** Nếu Routing trả `NO_ROUTE` hoặc `PROVIDER_UNAVAILABLE`, cả Backend (`400 Bad Request`) lẫn Frontend đều chặn sinh dữ liệu, tuyệt đối không nối đường thẳng xuyên hồ/tòa nhà.
4. **Coordinate System Discipline:** Xác minh nhất quán: Backend `(lat, lon)` ↔ GeoJSON/OSRM `[lon, lat]` ↔ Leaflet `[lat, lon]` ↔ ENU `(x, y)` mét.

---

## 4. Kết quả kiểm thử định lượng 7 kịch bản bắt buộc

Chạy trực tiếp qua pipeline Routing + Ground Truth + Simulated Raw GPS (`seed=42`, `sampling=5s`, `noise=medium ~8m`):

| Kịch bản kiểm thử | Trạng thái | Provider | Số đỉnh OSM | Quãng đường | Snap tối đa | Khoảng cách TB tới OSM | Tỷ lệ trên đường (≤15m) | Đoạn xuyên ngoài đường | Thời gian | Timestamp liên tục | Raw vs GT RMSE / P95 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| **1. Hồ Hoàn Kiếm (Đền Ngọc Sơn → Vườn hoa Lý Thái Tổ)** | `ROUTED` | `osrm_fossgis_osm` | 66 | 412.7 m | 29.29 m | 0.0 m | 100.0% | **0** | 330 s | `True` | **11.73 m / 20.50 m** |
| **2. Đường phố nhiều ngã rẽ (Phố Cổ Hoàn Kiếm)** | `ROUTED` | `osrm_fossgis_osm` | 89 | 1,941.0 m | 16.84 m | 0.0 m | 100.0% | **0** | 1,560 s | `True` | **11.29 m / 19.80 m** |
| **3. Ngõ nhỏ (Mễ Trì / Đỗ Đức Dục — OSM cục bộ)** | `ROUTED` | `local_osm_astar` | 94 | 1,282.1 m | 56.88 m | 0.0 m | 100.0% | **0** | 1,035 s | `True` | **11.07 m / 19.68 m** |
| **4. Quay đầu (U-turn trên cùng phố)** | `ROUTED` | `osrm_fossgis_osm` | 99 | 664.2 m | 4.16 m | 0.0 m | 100.0% | **0** | 535 s | `True` | **11.19 m / 17.86 m** |
| **5. Nhiều đường song song (Phạm Hùng & đường gom)** | `ROUTED` | `local_osm_astar` | 33 | 483.0 m | 65.97 m | 0.0 m | 100.0% | **0** | 390 s | `True` | **11.64 m / 19.43 m** |
| **6. Lối đi bộ công viên (Công viên Thống Nhất)** | `ROUTED` | `osrm_fossgis_osm` | 53 | 440.5 m | 6.45 m | 0.0 m | 100.0% | **0** | 355 s | `True` | **11.74 m / 18.70 m** |
| **7. Không có đường kết nối (Ngoài biển)** | **`NO_ROUTE`** | `local_osm -> osrm` | **0** | **0.0 m** | N/A | N/A | N/A | **0** | N/A | N/A | Từ chối đúng (không nối thẳng) |

---

## 5. Ảnh chụp bản đồ Trước và Sau khi sửa (Khu vực Hồ Hoàn Kiếm)

### TRƯỚC KHI SỬA — Đường mô phỏng răng cưa, cắt thẳng qua mặt nước Hồ Hoàn Kiếm và tòa nhà
![Before Fix Hoan Kiem](screenshots/phase5_1_before_hoankiem.jpg)

### SAU KHI SỬA (Desktop `1440×900`) — Bám sát Cầu Thê Húc → đường dạo ven Hồ Hoàn Kiếm → Đinh Tiên Hoàng → Vườn hoa Lý Thái Tổ, phân biệt rõ 4 lớp bản đồ & nhãn A/B
![After Fix Hoan Kiem Desktop](screenshots/phase5_1_after_hoankiem_desktop.png)

### SAU KHI SỬA (iPhone `390×844`) — Hiển thị Responsive gọn gàng trên di động
![After Fix Hoan Kiem iPhone](screenshots/phase5_1_after_hoankiem_iphone.png)

---

## 6. Kết quả kiểm thử hồi quy & Bảo toàn dữ liệu thật

| Hạng mục | Lệnh chạy | Kết quả |
|---|---|---|
| Backend Unit & Integration Tests | `pytest -v` | **36 / 36 PASS** (`46.18s`) |
| Frontend Unit Tests | `npm test -- --run` | **17 / 17 PASS** (`24.52s`) |
| Frontend Production Build | `tsc -b && vite build` | **PASS (0 lỗi TypeScript / Build)** |
| Live Chrome E2E (`Desktop 1440×900` + `iPhone 390×844`) | Playwright Chrome | **PASS (0 Console errors, 0 Page errors)** |
| Database Real GPS Isolation (`elderly_care_gps.db`) | SQLite query | **176 / 176 bản ghi thật (`is_simulated = 0`) nguyên vẹn; 0 cảnh báo thật; 0 Web Push thật** |

---

## 7. Những hạn chế chưa khắc phục được

1. **Lớp `Map Matching (OSM)` cục bộ ngoài vùng GeoJSON đã nạp:** Do `HMM Map Matching` chạy 100% cục bộ để bảo vệ quyền riêng tư GPS thật (không gửi tọa độ lên server ngoài), các khu vực chưa nạp file GeoJSON cục bộ vào `backend/app/data/road_networks/` (ví dụ Hoàn Kiếm, TP.HCM) sẽ giữ nguyên tọa độ đầu vào cho lớp `Map Matching` (trong khi **Routing Ground Truth** qua FOSSGIS OSM hoạt động toàn cầu). Có thể nạp thêm bất kỳ file GeoJSON OSM vùng nào vào thư mục `road_networks/` mà không cần sửa code.
2. **Phụ thuộc kết nối mạng với FOSSGIS OSRM khi vẽ ngoài vùng GeoJSON cục bộ:** Nếu mất Internet hoàn toàn và vẽ ngoài khu vực đã nạp GeoJSON cục bộ, hệ thống sẽ trả `PROVIDER_UNAVAILABLE` (đúng nguyên tắc minh bạch, không nối đường thẳng giả).
3. **Chiều đường một chiều (oneway) trên đồ thị cục bộ:** Đồ thị `LocalRoadGraph` cục bộ ưu tiên người đi bộ (hai chiều trên vỉa hè/phố đi bộ); đối với ô tô/xe máy ngoài vùng cục bộ, `FOSSGIS routed-car` tuân thủ đầy đủ chiều đường một chiều theo thẻ `oneway` của OpenStreetMap.
