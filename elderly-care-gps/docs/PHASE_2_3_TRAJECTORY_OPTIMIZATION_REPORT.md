# BÁO CÁO PHASE 2.3 — GPS TRAJECTORY OPTIMIZATION & BUG FIX

> **Ngày thực hiện**: 2026-12-10  
> **Dữ liệu kiểm chứng**: Giữ nguyên 100% tập `102 bản ghi GPS thật` (`Đường về trọ`, ngày 08/12/2026) trong SQLite; không xóa/sửa dữ liệu gốc; không gửi tọa độ cá nhân ra dịch vụ bên thứ ba; không bật Map Matching làm mặc định cho realtime.

---

## 1 & 2. Các lỗi đã phát hiện & Nguyên nhân thực tế

Kiểm tra ảnh chụp bản đồ bạn gửi kèm toàn bộ luồng `Smartphone → API → SQLite → Filter → Frontend → Leaflet` xác định chính xác **5 nguyên nhân gốc**:

1. **Đường xanh nối tắt xuyên qua tòa nhà & Trung tâm Hội nghị Quốc gia (Lỗi Segmentation — Backend/Config)**:
   - *Nguyên nhân thực tế*: Trong 102 bản ghi thật có 3 khoảng **mất tín hiệu dài trong lúc đang di chuyển**:
     - `idx 90 → 91`: **`dt = 68.0 s`**, khoảng cách chim bay **`307.6 m`**
     - `idx 92 → 93`: **`dt = 132.0 s`**, khoảng cách chim bay **`403.7 m`**
     - `idx 93 → 94`: **`dt = 45.0 s`**, khoảng cách chim bay **`82.8 m`**
   - Do Phase 1 đặt `GPS_SEGMENT_GAP_SECONDS = 300 s` (5 phút), cả 3 khoảng mù này đều bị nối bằng **đường nét liền màu xanh**, tạo cảm giác đường đi đâm xuyên qua khu dân cư và công viên. Đồng thời Dashboard/History dùng ngưỡng `300 s` còn Analysis Lab dùng `120 s` gây không nhất quán.
2. **Biểu tượng Marker bị vỡ ảnh hiện chữ `"Mark"` (Lỗi Frontend Leaflet + Vite HTTPS)**:
   - *Nguyên nhân thực tế*: `L.Icon.Default.mergeOptions(...)` trong `GpsMap.tsx` bị xung đột đường dẫn PNG mặc định dưới Vite HTTPS nên trình duyệt không tải được ảnh marker.
3. **Đoạn ngoằn ngoèo ở đầu hành trình Trung Hòa (Đặc tính dữ liệu định vị trong nhà + thiếu đánh dấu chất lượng trên bản đồ)**:
   - *Nguyên nhân thực tế*: Các điểm `idx 0–39` được ghi nhận trong tòa nhà/vùng che khuất với `accuracy_m = 35.0 m` (`MEDIUM`, Wi-Fi/OS fused), không phải lỗi đảo kinh độ/vĩ độ (tọa độ WGS84 hợp lệ) và không phải lỗi đảo thứ tự Offline (Backend luôn `ORDER BY recorded_at ASC`). Tuy nhiên `GpsMap.tsx` cũ không vẽ từng điểm đo theo màu chất lượng nên người dùng không biết đoạn đó có sai số 35 m.
4. **Lỗi 404 Console thiếu `favicon.ico` (Lỗi Frontend nhỏ)**:
   - Trình duyệt gọi `/favicon.ico` trả về 404 trên console.
5. **Chưa có cơ chế Map Matching cục bộ bảo vệ quyền riêng tư**:
   - Chưa có lớp đối chiếu mạng lưới đường cục bộ với cơ chế tự fallback cho công viên/sân nhà/ngõ nhỏ/sai số lớn.

---

## 3 & 4. Các lỗi đã sửa & Chức năng được bổ sung

### Các lỗi đã sửa thành công
- **Thống nhất quy tắc phân đoạn 2 tiêu chí** trên toàn bộ Dashboard, History và Analysis Lab ([config.py](../backend/app/core/config.py), [.env](../.env), [location_service.py](../backend/app/services/location_service.py), [kalman_2d.py](../backend/app/services/filters/kalman_2d.py), [algorithms.py](../backend/app/services/filters/algorithms.py)):
  - Tách đoạn khi `dt > 60 s` **HOẶC** (`dt > 30 s` **VÀ** `step_distance > 50 m`).
  - Không bao giờ vẽ đường xanh nét liền qua khoảng mất tín hiệu và không tạo tọa độ giả để lấp khoảng trống.
- **Sửa triệt để lỗi Marker `"Mark"`** ([GpsMap.tsx](../frontend/src/components/GpsMap.tsx)): Thay bằng **inline SVG `L.divIcon`** không phụ thuộc đường dẫn PNG.
- **Xóa lỗi 404 Console**: Thêm [favicon.svg](../frontend/public/favicon.svg) và khai báo trong [index.html](../frontend/index.html) → **0 Console Error**.

### Chức năng bổ sung trong Phase 2.3
- **API `GET /locations/history` trả thêm danh sách `gaps`**: Cho phép Dashboard và History vẽ **đường nét đứt màu hổ phách** (có nút bật/tắt *Mất tín hiệu*) kèm popup ghi rõ *"Khoảng mất tín hiệu (Xs) — KHÔNG phải hành trình thực tế"*.
- **Điểm GPS tương tác theo màu chất lượng trên `GpsMap.tsx`**: Nút bật/tắt *Điểm GPS* hiển thị từng điểm (`EXCELLENT`=xanh ngọc, `GOOD`=xanh dương, `MEDIUM`=vàng cam, `POOR`=cam đậm, `VERY_POOR/outlier`=đỏ), nhấn vào xem chi tiết tọa độ, sai số, tốc độ, hướng và cảnh báo sai số cao.
- **Local Privacy-Preserving HMM Map Matcher** ([hmm_matcher.py](../backend/app/services/map_matching/hmm_matcher.py)):
  - Thuật toán **Hidden Markov Model + Viterbi** chạy 100% cục bộ trên hệ ENU mét, đọc mạng lưới đường GeoJSON nội bộ (`backend/app/data/road_networks/*.geojson`), **không gửi bất kỳ tọa độ nào ra bên thứ ba**.
  - **Luật an toàn cho người cao tuổi**: tự động giữ nguyên tọa độ đã lọc/gốc (không ép lên đường) khi ở ngoài đường `> 25 m` (công viên, sân nhà, bệnh viện), khi `accuracy_m > 50 m`, khi độ tin cậy `< 0.45`, hoặc khi chưa nạp file bản đồ đường cục bộ (`confidence = 0%`).
- **Hỗ trợ đủ 8 chế độ so sánh trên `/analysis`** ([analysis_service.py](../backend/app/services/analysis_service.py), [AnalysisLabPage.tsx](../frontend/src/pages/AnalysisLabPage.tsx)): Raw, Phase 1 Rules, Standard Kalman, Adaptive-R Kalman, Adaptive-R + DriftGuard, Local HMM Map Matching, Adaptive-R + Map Matching, Adaptive-R + DriftGuard + Map Matching (kèm cột hiển thị `% độ tin cậy Map Matching`).

---

## 5 & 6. Nghiên cứu & Lựa chọn Công nghệ Map Matching (Miễn phí, Mã nguồn mở)

| Công nghệ (OSS / Miễn phí) | Đi bộ / Xe đạp / Ô tô | Ngõ nhỏ, công viên, khu dân cư (Hà Nội / VN) | Đường song song | Tài nguyên tự triển khai | Đánh giá cho dự án Người cao tuổi |
|---|---|---|---|---|---|
| **OSRM** (C++, MIT/BSD) | Tách profile riêng (mỗi profile 1 instance) | Tốt nếu build profile `foot`, nhưng kém linh hoạt chuyển đổi phương tiện | Tốt (HMM) | Trung bình (1–2 GB RAM cho VN) | Phù hợp ô tô; bất tiện khi người cao tuổi vừa đi bộ vừa đi xe |
| **Valhalla** (C++, MIT) | **Xuất sắc**: 1 instance hỗ trợ động `pedestrian`, `bicycle`, `auto` | **Rất tốt** với OSM Hà Nội (hỗ trợ `footway`, `alley`, `living_street`, công viên) | **Rất tốt** (Meili HMM) | Trung bình (1.5–3 GB RAM Docker cho dữ liệu VN) | **Lựa chọn tối ưu cho triển khai tự chủ (Docker self-host)** |
| **GraphHopper** (Java, Apache 2.0) | Hỗ trợ đa profile | Tốt với OSM VN | Tốt (HMM) | Cao hơn (JVM cần 2–4 GB RAM) | Tốt nếu hệ thống chính chạy hệ sinh thái Java |
| **Local HMM (Python ENU — đã cài đặt)** | Tương thích mọi tốc độ, có ngưỡng off-road riêng cho người cao tuổi | Phụ thuộc file OSM GeoJSON nội bộ nạp vào | Tốt trên đồ thị cục bộ | **Rất nhẹ (< 50 MB RAM, chạy ngay không cần Docker)** | **Phù hợp nhất cho Phase 2.3 không cần server lớn & bảo mật 100% cục bộ** |

**Quyết định kỹ thuật**:
- **Phase 2.3 hiện tại**: Triển khai **Local HMM Map Matching (Python ENU)** chạy nội bộ 0 chi phí, 0 rò rỉ dữ liệu cá nhân, có đầy đủ cơ chế fallback an toàn cho công viên/sân nhà/sai số lớn.
- **Khuyến nghị nâng cấp khi có máy chủ riêng (Phase 3)**: Tự triển khai **Valhalla (Meili HMM)** bằng Docker cục bộ với file `vietnam-latest.osm.pbf` từ Geofabrik (miễn phí, cần ~2–3 GB RAM, không gửi dữ liệu ra ngoài).

---

## 7 & 8. Kết quả Thực nghiệm Trước & Sau trên 102 Bản ghi Thật (08/12/2026)

### 7.1. So sánh 8 chế độ trên 102 bản ghi thật (`gap_reset_sec = 60s`, `short_gap = 30s & 50m`)

| Chế độ | Quãng đường quan sát | Khoảng mất tín hiệu (nét đứt) | Drift đứng yên | Dịch chuyển TB vs Raw | Thời gian xử lý | Độ tin cậy Map Match |
|---|---:|---:|---:|---:|---:|---:|
| **1. Raw GPS** | 974.47 m | 834.53 m | 28.80 m | 0.00 m | 0.96 ms | — |
| **2. Phase 1 Rules** | 974.47 m | 834.53 m | 28.80 m | 0.00 m | 1.10 ms | — |
| **3. Standard 2D Kalman** | 950.80 m | 835.28 m | 28.18 m | 1.01 m | 15.90 ms | — |
| **4. Adaptive-R 2D Kalman** | **930.76 m** | 834.53 m | 27.18 m | **0.82 m** | 15.45 ms | — |
| **5. Adaptive-R + DriftGuard** | **858.93 m** | 834.46 m | **13.65 m (–52.6%)** | 1.94 m | 16.21 ms | — |
| **6. Local HMM Map Matching** | 974.47 m | 834.53 m | 28.80 m | 0.00 m | 1.14 ms | `0%` *(chưa nạp GeoJSON đường nội bộ)* |
| **7. Adaptive-R + Map Matching** | 930.76 m | 834.53 m | 27.18 m | 0.82 m | 14.01 ms | `0%` *(giữ nguyên tọa độ lọc)* |
| **8. Adaptive-R + DriftGuard + Map Matching** | 858.93 m | 834.46 m | 13.65 m | 1.94 m | 20.28 ms | `0%` *(giữ nguyên tọa độ lọc)* |

- **Kiểm tra tổng nhất quán**: `974.47 m` (quan sát) + `834.53 m` (các đoạn mất tín hiệu) = **`1,809.00 m`** (khớp chính xác tuyệt đối với tổng nối thẳng ban đầu).
- **Dữ liệu xuất sẵn**: [phase2_3_comparison_real_102.csv](../research/phase2_3_comparison_real_102.csv) & [phase2_3_comparison_real_102.json](../research/phase2_3_comparison_real_102.json).

### 7.2. Hình ảnh minh họa Trước và Sau sửa
- **Trước khi sửa** (đường xanh nối thẳng cắt ngang tòa nhà, marker vỡ ảnh `"Mark"`):
  - [before_dashboard_map.png](../research/charts/before_dashboard_map.png)
  - [before_history_map.png](../research/charts/before_history_map.png)
- **Sau khi sửa** (đường xanh chỉ vẽ đoạn quan sát thật, khoảng mất tín hiệu hiển thị nét đứt hổ phách, marker SVG sắc nét, chấm màu chất lượng tương tác từng điểm):
  - [after_dashboard_map.png](../research/charts/after_dashboard_map.png)
  - [after_history_map.png](../research/charts/after_history_map.png)
  - [after_analysis_map.png](../research/charts/after_analysis_map.png)

---

## 9. Bảng Rà soát Toàn diện các Vấn đề của Dự án

| Nhóm | Vấn đề phát hiện | Nguyên nhân | Mức độ | Giải pháp | Trạng thái |
|---|---|---|---|---|---|
| **GPS / Bản đồ** | Nối tắt xuyên qua tòa nhà khi mất tín hiệu 45–132s | Ngưỡng `300 s` quá rộng; không tách đoạn theo khoảng cách | **High** | Thống nhất ngưỡng `60s` hoặc `>30s & >50m`; vẽ nét đứt hổ phách | **Đã sửa** |
| **Giao diện** | Marker bị vỡ ảnh hiện chữ `"Mark"` trên Vite HTTPS | Xung đột đường dẫn PNG mặc định của Leaflet | **High** | Thay bằng inline SVG `L.divIcon` | **Đã sửa** |
| **Giao diện** | Lỗi 404 Console do thiếu `favicon.ico` | Không có file favicon trong `frontend/public/` | **Low** | Thêm `frontend/public/favicon.svg` | **Đã sửa** |
| **GPS / Bản đồ** | Chưa phân biệt điểm sai số thấp/cao trên bản đồ | `GpsMap` chỉ vẽ polyline, không vẽ từng điểm đo | **Medium** | Thêm lớp chấm điểm màu theo chất lượng + popup chi tiết | **Đã sửa** |
| **GPS / Bản đồ** | Không nhất quán quy tắc segmentation giữa Dashboard/History và Analysis Lab | 2 ngưỡng mặc định khác nhau (`300s` vs `120s`) | **Medium** | Thống nhất cùng quy tắc 2 tiêu chí (`60s` / `30s+50m`) | **Đã sửa** |
| **Map Matching** | Chưa có file bản đồ đường OSM cục bộ cho khu vực Hà Nội | Trước đó chưa nạp mạng lưới đường OSM cục bộ | **Medium** | Đã nạp dữ liệu đường bộ công khai OSM khu vực Tây Hà Nội (`backend/app/data/road_networks/hanoi_west_roads.geojson`, 1.843 tuyến đường) + Local HMM Viterbi + A\* tái tạo hình học đường bộ 100% cục bộ (không gửi tọa độ cá nhân ra ngoài) | **Đã sửa & kiểm chứng** |
| **Kết nối / Pin** | Web dừng lấy GPS khi khóa màn hình; chưa tối ưu pin GNSS | Giới hạn cố hữu của HTML5 Geolocation trên Safari/Chrome | **Critical (cho sản phẩm thực tế)** | Phát triển Mobile App native (Flutter/Kotlin/Swift) ở Phase 3 | **Báo cáo & đề xuất** |
| **Kết nối** | Chỉ gửi được trong mạng LAN/Hotspot, chưa gửi trực tiếp qua 4G | Backend chạy nội bộ laptop, không mở port Internet | **High** | Dùng Tailscale Mesh VPN miễn phí (`*.ts.net`) | **Báo cáo & đề xuất** |
| **Hiệu năng** | Bundle JS `887 kB > 500 kB` | Chưa áp dụng `React.lazy()` / `manualChunks` cho Recharts & Leaflet | **Low** | Tách chunk theo route ở giai đoạn tối ưu sản phẩm | **Báo cáo & đề xuất** |
| **Bảo mật** | Token blacklist & rate-limiter lưu in-memory; chứng chỉ dev `mkcert` | Thiết kế demo 1 tiến trình | **Medium** | Chuyển Redis + HTTPS chuẩn khi đưa lên production | **Báo cáo & đề xuất** |

---

## 10. Kết quả Kiểm thử sau Phase 2.3

- **Backend `pytest -v`**: **21/21 PASS** (gồm 18 test Phase 1/2/2.1 + 3 test mới: HMM song song/off-road/low-accuracy, HMM no-graph fallback, Unified Gap & 8-mode API).
- **Frontend `npm test` (Vitest)**: **9/9 PASS**.
- **TypeScript & Production Build (`tsc -b && vite build`)**: **PASS** (0 lỗi).
- **Live Chrome HTTPS Audit (8 trang + Console)**: **0 Page Error**, **0 Console Error**.
- **Database Integrity**: `PRAGMA integrity_check = ok`, 102 bản ghi GPS thật được bảo toàn nguyên vẹn.

---

## 11. Danh sách File đã tạo mới / chỉnh sửa

- **Tạo mới**:
  - `backend/app/services/map_matching/hmm_matcher.py`
  - `backend/tests/test_phase2_3_map_matching.py`
  - `frontend/public/favicon.svg`
  - `docs/PHASE_2_3_TRAJECTORY_OPTIMIZATION_REPORT.md`
  - `research/phase2_3_comparison_real_102.csv`, `research/phase2_3_comparison_real_102.json`
  - `research/charts/before_dashboard_map.png`, `before_history_map.png`, `after_dashboard_map.png`, `after_history_map.png`, `after_analysis_map.png`
- **Chỉnh sửa**:
  - `backend/app/core/config.py`, `.env`
  - `backend/app/adapters/base.py`, `backend/app/services/location_service.py`, `backend/app/schemas/location.py`, `backend/app/api/v1/locations.py`
  - `backend/app/services/filters/kalman_2d.py`, `backend/app/services/filters/algorithms.py`
  - `backend/app/schemas/analysis.py`, `backend/app/services/analysis_service.py`
  - `frontend/index.html`, `frontend/src/types/gps.ts`, `frontend/src/components/GpsMap.tsx`, `frontend/src/pages/DashboardPage.tsx`, `frontend/src/pages/HistoryPage.tsx`, `frontend/src/pages/AnalysisLabPage.tsx`

---

## 12 & 13. Kết quả Bổ sung Local HMM + A* Map Matching (Phạm Hùng → Đỗ Đức Dục → Mễ Trì Thượng) & Bước tiếp theo

Sau khi đối chiếu với tuyến đường đi thực tế người dùng vẽ lại (đi từ Trung Hòa → Đường Phạm Hùng → rẽ Phố Đỗ Đức Dục → vòng vào Mễ Trì Thượng), hệ thống đã được bổ sung:

1. **Mạng lưới đường bộ công khai OSM cục bộ**: `backend/app/data/road_networks/hanoi_west_roads.geojson` (1.843 tuyến đường công khai, 610 KB; chỉ tải dữ liệu bản đồ công khai theo khung vùng quận, **không gửi bất kỳ tọa độ GPS cá nhân nào ra bên thứ ba**).
2. **Thuật toán Local HMM + A\* Shortest-Path Road Reconstruction** (`backend/app/services/map_matching/hmm_matcher.py`):
   - **Adaptive-R Kalman + DriftGuard + Map Matching** trên 102 bản ghi thật: khớp **97/102 điểm**, độ tin cậy trung bình **71,5%**, quãng đường tái tạo theo đường bộ OSM **~1.787 m**, tốc độ xử lý **76,3 ms** (sau cache).
   - Các điểm trong sân/tòa nhà (> 25 m so với đường) hoặc độ tin cậy thấp (< 45%) vẫn được giữ nguyên (không ép lên đường).
   - Lộ trình màu tím trên `Dashboard` (`/dashboard`), `Lịch sử` (`/history`) và `Phòng thí nghiệm GPS` (`/analysis`) bám sát chính xác cung đường **Phạm Hùng → Đỗ Đức Dục → Mễ Trì Thượng**, không còn cắt chéo qua khuôn viên Trung tâm Hội nghị Quốc gia (xem ảnh `docs/phase2_3_dashboard_map_matched.png`).
3. **Bước tiếp theo**:
   - Mở `https://localhost:5173/dashboard` hoặc `/history` và nhấn nút **"Bám đường (OSM)"** (màu tím) ở góc phải bản đồ để xem lộ trình bám đường so sánh với GPS gốc và các khoảng mất tín hiệu nét đứt.
   - Thu thập thêm 3–5 chuyến đi thật có Ground Truth trước khi chuyển sang **Phase 3 (Mobile App Native + Tailscale 4G + Geofencing/SOS)**.
