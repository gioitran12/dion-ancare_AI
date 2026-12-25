# BÁO CÁO NÂNG CẤP GIAO DIỆN BẢN ĐỒ GPS CHUYÊN NGHIỆP

**Dự án**: Elderly Care – GPS Tracking Module  
**Ngày hoàn thành**: 14/12/2026  
**Phạm vi**: Nâng cấp toàn diện giao diện bản đồ GPS (Professional Tracking Map UI) trên Dashboard (`/dashboard`), Lịch sử (`/history`) và Phòng thí nghiệm GPS (`/analysis`) mà **giữ nguyên 100% kiến trúc Leaflet + FastAPI + WebSocket + thuật toán lọc/Map Matching và dữ liệu GPS gốc**.

---

## 1. Những Thay đổi Giao diện Đã Thực hiện

1. **Thiết kế lại hoàn toàn thanh công cụ bản đồ (`GpsMap.tsx`)**:
   - **Trước khi nâng cấp**: 7 nút bấm nằm trải ngang thành hàng dài ở góc trên bên phải, che mất nhãn địa danh và gây cảm giác dày, rối mắt.
   - **Sau khi nâng cấp**:
     - Loại bỏ khung Zoom mặc định cũ của Leaflet (`zoomControl={false}`).
     - Tổ chức thành **Thanh điều khiển nổi dọc (Primary Control Dock)** gọn gàng bên phải: `Phóng to (+)`, `Thu nhỏ (−)`, `Về vị trí thiết bị`, `Tự động bám theo` (sáng xanh khi bật) và `La bàn / Hướng di chuyển` (tự động xoay theo `heading_deg` thực tế khi có).
     - Gom toàn bộ lựa chọn lớp vào nút **Lớp bản đồ** (kèm huy hiệu đếm số lớp đang bật) mở ra **Popover nổi kính mờ (`backdrop-blur`)**:
       - **Chế độ nền**: `Standard (Đường phố)` | `Detailed (Ngõ ngách)` | `Satellite (Vệ tinh)`.
       - **Lớp hành trình GPS** bật/tắt độc lập: `Map Matching (OSM)`, `GPS sau lọc (Kalman)`, `GPS gốc (Raw)`, `Điểm GPS`, `Mất tín hiệu`, `Vòng tròn sai số`.
     - **Trên 90% diện tích bản đồ được giải phóng hoàn toàn**.
2. **Nâng cấp hiển thị hành trình & marker**:
   - **Phân biệt trực quan 3 lớp dữ liệu**:
     - `Map Matched GPS`: Xanh dương đậm `#2563eb` bo tròn với **viền trắng mỏng (Route Casing)** giúp nổi bật sắc nét trên cả bản đồ đường phố lẫn ảnh vệ tinh.
     - `Filtered GPS (Adaptive-R Kalman + DriftGuard)`: Xanh ngọc `#10b981` có viền trắng.
     - `Raw GPS`: Xanh da trời `#0284c7` (chuyển nét đứt khi bật đồng thời với Map Matching).
   - **Marker chuyên biệt**:
     - Điểm bắt đầu **`A`** (tròn xanh lá viền trắng) và Điểm kết thúc **`B`** (tròn chàm viền trắng).
     - Marker vị trí hiện tại có **hiệu ứng pulse nhẹ bằng CSS GPU** (tôn trọng `prefers-reduced-motion: reduce`), tích hợp **mũi tên chỉ hướng di chuyển** xoay theo `heading_deg` khi thiết bị có cung cấp.
     - Điểm GPS bất thường (Outlier) đánh dấu màu đỏ cảnh báo `#dc2626`; khoảng mất tín hiệu vẽ nét đứt hổ phách `#d97706`; vòng tròn sai số độ mờ dịu mắt (`fillOpacity: 0.14`).
3. **Bổ sung Bảng thông tin nổi (Floating Telemetry Info Card)**:
   - Đặt gọn ở góc dưới bên trái, có nút thu gọn/mở rộng (mặc định thu gọn 1 dòng trên iPhone/Android để không che bản đồ).
   - Hiển thị 100% dữ liệu thật từ Backend (hiển thị `N/A` nếu không có dữ liệu, không tự tạo giá trị): **Nguồn (Real/Simulated)**, **Trạng thái kết nối**, **Vĩ độ / Kinh độ (WGS84)**, **Sai số GPS**, **Tốc độ hiện tại**, **Hướng di chuyển**, **Quãng đường ước tính** và **Thời gian cập nhật gần nhất**.

---

## 2. Công nghệ Bản đồ Được Lựa chọn & Lý do

| Nhà cung cấp / Công nghệ | Đánh giá thực nghiệm & Điều khoản | Quyết định |
|---|---|---|
| **Esri World Street Map** (`Standard`) | Miễn phí sử dụng tile công cộng cho demo/nghiên cứu kèm attribution Esri; phân cấp đường lớn/nhỏ rõ nét, công viên xanh tự nhiên, sông hồ rõ, không watermark, hỗ trợ Retina | **Chọn làm chế độ `Standard` (Mặc định)** |
| **OpenStreetMap Standard** (`Detailed`) | Miễn phí, ODbL, hiển thị chi tiết nhất các ngõ ngách nhỏ & đường song song tại Việt Nam (`Ngách 32/150`, `Phố Đỗ Đức Dục`...) | **Chọn làm chế độ `Detailed`** |
| **Esri World Imagery + World Transportation Reference** (`Satellite`) | Miễn phí kèm attribution Esri, ảnh vệ tinh chân thật độ phân giải cao kết hợp lớp tên đường giao thông tiếng Việt, không watermark | **Chọn làm chế độ `Satellite`** |
| **CARTO Voyager / CARTO Positron** | **Đã kiểm thử thực tế**: máy chủ `basemaps.cartocdn.com` hiện trả về watermark `"API KEY REQUIRED"` khi không có khóa trả phí | **Loại bỏ** (tránh vi phạm chính sách & watermark) |
| **OpenFreeMap + MapLibre GL JS** (Vector) | **Đánh giá kiến trúc**: Cho bản đồ vector 3D/xoay mượt, nhưng đòi hỏi thay thế toàn bộ `react-leaflet` sang `maplibre-gl` (độ phức tạp cao, ảnh hưởng test & toàn bộ component bản đồ). Chưa cần thiết ở Phase 2 | **Giữ nguyên Leaflet**; đề xuất xem xét ở Phase 3 nếu cần bản đồ vector/3D |

---

## 3. Cải thiện Hiệu năng & Bảo toàn Chức năng

- **Bật Canvas Renderer (`preferCanvas={true}`)** trên `MapContainer` ở cả `GpsMap.tsx` và `AnalysisLabPage.tsx`: giúp vẽ mượt hàng nghìn điểm GPS (như bộ `Hanoi_Cycling.gpx` gồm 2.689 điểm) thay vì tạo hàng nghìn DOM SVG node.
- **Tối ưu cập nhật WebSocket realtime**: `MapContainer` không bao giờ bị khởi tạo lại khi nhận tọa độ mới; `MapControllerBridge` chỉ gọi `map.panTo()` khi bật `autoFollow`; danh sách `rawPolylineSegments`, `outlierRecords` và `liveIcon` đều được `useMemo` hóa.
- **Hiệu ứng Pulse nhẹ GPU**: chỉ dùng `transform` và `opacity` trên 1 phần tử duy nhất, không làm tăng tần suất lấy GPS và tự động tắt khi bật `prefers-reduced-motion`.
- **Tải đồng thời Filtered & Map Matched trong 1 request**: `DashboardPage` và `HistoryPage` gọi 1 lần `POST /api/v1/gps/analysis/compare` với `['kalman_adaptive_drift', 'kalman_adaptive_drift_map_matching']`, không phát sinh thêm request thừa.
- **Bảo toàn 100%**: FastAPI Backend, REST API, WebSocket, Adaptive-R Kalman, DriftGuard, HMM Map Matching, Parallel-Alley U-Turn Pruning, History, Analysis Lab, Devices và 102 bản ghi GPS gốc không thay đổi.

---

## 4. Kết quả Kiểm thử Toàn diện

| Hạng mục kiểm thử | Kết quả | Chi tiết |
|---|---|---|
| **Backend `pytest -v`** | **23 / 23 PASS** | Toàn bộ Unit, Integration, Security, WebSocket, Phase 2/2.3/2.4 |
| **Frontend `vitest`** | **9 / 9 PASS** | Toàn bộ component `GpsMap`, `TrackerPage`, `SimulationPage`, `DashboardPage` |
| **TypeScript & Production Build** | **PASS (0 lỗi)** | `tsc -b && vite build` thành công |
| **Chrome Desktop (`1366×820`, 2x)** | **0 Console Error, 0 Page Error** | Đã kiểm tra `/dashboard` (`Standard` + `Satellite` + Popover), `/history`, `/analysis` |
| **Chrome iPhone (`390×844`, 2x)** | **0 Console Error, 0 Page Error** | Thanh công cụ dọc gọn gàng, bảng thông tin tự thu gọn không che bản đồ |

---

## 5. Ảnh Chụp Đối chiếu Trước và Sau

- **Trước khi nâng cấp** (thanh công cụ ngang dày): `docs/map_hd_street.png` (và ảnh người dùng gửi).
- **Sau khi nâng cấp — Desktop `Standard` (Control Dock + Telemetry Card + Marker A/Pulse)**: `docs/map_ui_after_desktop_standard.png`.
- **Sau khi nâng cấp — Desktop `Satellite` + Popover Lớp bản đồ**: `docs/map_ui_after_desktop_popover_satellite.png`.
- **Sau khi nâng cấp — Giao diện iPhone (`390×844`)**: `docs/map_ui_after_iphone.png`.

---

## 6. Những Hạn chế Còn lại

1. **Giới hạn của bản đồ Raster (Leaflet)**: Khi phóng to cực đại ở một số góc xoay hoặc xoay la bàn bản đồ, Leaflet không hỗ trợ xoay nền bản đồ 360° mượt như bản đồ Vector (MapLibre GL JS). Hiện tại icon la bàn phản ánh hướng di chuyển `heading_deg` của thiết bị.
2. **Kích thước bundle JS (~907 kB)**: Do chưa chia chunk bằng `React.lazy()` / `manualChunks` cho Recharts và Leaflet — không ảnh hưởng hiển thị demo nhưng nên tối ưu ở giai đoạn triển khai thực tế.
3. **Phụ thuộc chính sách tile công cộng**: Tile Esri và OpenStreetMap chỉ phù hợp quy mô demo/nghiên cứu tuân thủ attribution; khi triển khai thương mại số lượng người dùng lớn cần tự host tile server (OpenFreeMap/Protomaps) hoặc dùng gói tile thương mại hợp lệ.
