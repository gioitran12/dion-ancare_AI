# BÁO CÁO NÂNG CẤP BẢN ĐỒ GPS 2D & 3D (MAPLIBRE GL JS + OPENFREEMAP)

**Dự án**: Elderly Care – GPS Tracking Module  
**Ngày hoàn thành**: 14/12/2026  
**Mục tiêu**: Nâng cấp giao diện bản đồ GPS lên chuẩn sản phẩm hiện đại với 2 chế độ **2D Vector sáng sạch** (đúng phong cách ảnh mẫu tham chiếu) và **3D WebGL (nghiêng pitch + khối nhà 3D `fill-extrusion` + Hybrid vệ tinh 3D)**, giữ nguyên 100% các chức năng GPS và Backend hiện có.

---

## 1. Phân tích nguyên nhân giao diện bản đồ cũ chưa đạt kỳ vọng

1. **Giới hạn của bản đồ Raster (Leaflet + Esri/OSM ảnh tĩnh)**:
   - Bản đồ Esri World Street Map trước đây có tông nền hơi ngả vàng/be, cảm giác giống bản đồ GIS kỹ thuật hơn là ứng dụng tiêu dùng hiện đại (nền xám trắng sáng mát, đường trắng rõ nét, công viên xanh dịu, sông hồ xanh nhạt, icon POI trực quan như ảnh mẫu tham chiếu).
   - Ảnh raster cố định độ phân giải nên khi phóng to hoặc nghiêng không thể giữ nét chữ và không hỗ trợ xoay 360° hay nghiêng camera (`pitch`).
   - Leaflet không có khả năng dựng **khối nhà 3D (`fill-extrusion`)** thực thụ bằng WebGL.

---

## 2. Giải pháp được chọn & Vì sao chọn giải pháp đó

### Kiến trúc Hybrid (MapLibre GL JS cho Dashboard/History + giữ nguyên toàn bộ Backend & Analysis Lab)
- **Động cơ bản đồ mới cho `GpsMap.tsx`**: **MapLibre GL JS** (`maplibre-gl`, mã nguồn mở BSD-3-Clause, 100% miễn phí) chạy WebGL Vector 60 FPS, đóng gói trong component độc lập `MapLibreGpsCanvas.tsx`.
- **Giữ nguyên hợp đồng giao diện (`GpsMapProps`)**: `DashboardPage` và `HistoryPage` không phải viết lại luồng dữ liệu WebSocket, API hay trạng thái thiết bị; `AnalysisLabPage` giữ nguyên đầy đủ 9 thuật toán, Import GPX/CSV/JSON và biểu đồ.
- **Lý do lựa chọn**:
  - **2D đẹp đúng ảnh mẫu**: Sử dụng **OpenFreeMap Bright** (Vector Tiles miễn phí, không cần API Key, không watermark) cho nền trắng sáng mát, đường trắng viền xám nhẹ, công viên xanh nhạt, hồ sông xanh mát, chữ tiếng Việt sắc nét ở mọi mức zoom và đầy đủ icon POI trực quan.
  - **3D thực thụ mượt mà**: Nghiêng camera (`pitch: 58°`, `bearing: -18°`), xoay la bàn 360°, dựng **khối nhà 3D (`fill-extrusion`)** trực tiếp từ nguồn `openmaptiles` `building` ngay trên nền Bright/Liberty mà **không cần tải lại style khi bấm chuyển 2D ↔ 3D**!
  - **Chi phí 0đ & hợp lệ giấy phép**: MapLibre GL JS (BSD-3-Clause), OpenFreeMap (MIT/ODbL, attribution OpenFreeMap & OpenStreetMap), Esri World Imagery Hybrid (miễn phí kèm attribution Esri).

---

## 3. Công nghệ, Tile Provider & Style Provider đang sử dụng

| Thành phần | Công nghệ / Nguồn | License & Chi phí | Vai trò |
|---|---|---|---|
| **Rendering Engine** | `maplibre-gl` (WebGL Vector) | BSD-3-Clause — **Miễn phí** | Hiển thị 2D/3D, nghiêng pitch, khối nhà 3D, GeoJSON realtime |
| **Phong cách `Modern` (Mặc định)** | `https://tiles.openfreemap.org/styles/bright` | OpenFreeMap / ODbL — **Miễn phí, không API Key** | Bản đồ 2D/3D nền sáng hiện đại giống ảnh mẫu + chèn lớp `gps-building-3d` |
| **Phong cách `Detailed`** | `https://tiles.openfreemap.org/styles/liberty` | OpenFreeMap / ODbL — **Miễn phí, không API Key** | Bản đồ chi tiết ngõ ngách VN, có sẵn lớp `building-3d` |
| **Phong cách `Satellite`** | Esri World Imagery + World Transportation Reference | Esri Public Basemap (kèm attribution) — **Miễn phí** | Ảnh vệ tinh độ phân giải cao + nhãn tên đường tiếng Việt, hỗ trợ nghiêng 3D |

---

## 4. Cách triển khai Chế độ 2D Mode

- Camera ở góc phẳng tiêu chuẩn (`pitch: 0°`, `bearing: 0°`), ẩn lớp khối nhà 3D để tối ưu khả năng quan sát toàn cảnh và phân biệt đường song song / ngõ nhỏ.
- Dùng **OpenFreeMap Bright** làm phong cách mặc định: nền xám trắng sạch sẽ (không ngả vàng), công viên xanh dịu, mặt nước xanh nhạt, nhãn tiếng Việt và icon POI (bệnh viện, công viên, điểm công cộng) rõ nét.
- Đường GPS hiển thị nổi bật với **viền trắng bo tròn (`gps-matched-casing`)** + **lõi xanh dương đậm (`#2563eb`)** + ánh sáng mềm (`gps-matched-glow`), phân biệt rõ với **GPS sau lọc (xanh ngọc `#10b981`)**, **GPS gốc (nét đứt `#0284c7`)**, **Mất tín hiệu (nét đứt hổ phách)** và **Điểm bất thường (đỏ cảnh báo)**.

---

## 5. Cách triển khai Chế độ 3D Mode

- Nút chuyển đổi **`2D` | `3D`** đặt nổi bật ở góc trên bên phải bản đồ.
- Khi chuyển sang **3D**:
  - Camera nghiêng mượt trong `650 ms` (`easeTo({ pitch: 58, bearing: -18 })`), cho phép người dùng xoay tự do bằng chuột phải / 2 ngón tay và bấm icon **La bàn** để đưa về hướng Bắc bất cứ lúc nào.
  - Bật lớp **khối nhà 3D (`gps-building-3d` / `building-3d`, `type: 'fill-extrusion'`)** với độ cao thực tế từ dữ liệu OSM (`render_height`) và đổ màu chiều sâu theo chiều cao (`#e2e8f0 → #cbd5e1 → #94a3b8`, `opacity: 0.82`).
  - **Đảm bảo đường GPS không bao giờ bị chìm trong 3D**: Toàn bộ lớp lộ trình GPS, điểm GPS và marker được nạp ở tầng trên cùng (kèm `gps-matched-glow` tăng cường độ sáng `0.35` ở chế độ 3D) nên tuyến đường luôn nổi bật rõ rệt phía trên nền 3D.
  - Hỗ trợ cả **3D Hybrid Satellite** (ảnh vệ tinh Esri + nhãn đường tiếng Việt ở góc nghiêng 3D).
- **Hiệu năng WebSocket realtime**: Khi nhận vị trí mới, hệ thống chỉ cập nhật `GeoJSONSource.setData(...)` và di chuyển `Marker`, **không bao giờ khởi tạo lại bản đồ hay tải lại tile**.

---

## 6. Danh sách File đã Tạo mới / Chỉnh sửa

- **Cài đặt thư viện**: `frontend/package.json` (`maplibre-gl`)
- **Tạo mới**:
  - `frontend/src/components/MapLibreGpsCanvas.tsx` — Động cơ bản đồ Vector 2D/3D (MapLibre GL JS + OpenFreeMap + Esri Hybrid + fallback an toàn cho môi trường test `jsdom`)
  - `docs/MAP_2D_3D_UPGRADE_REPORT.md` — Báo cáo nâng cấp 2D/3D
- **Chỉnh sửa**:
  - `frontend/src/utils/mapConfig.ts` — Bổ sung cấu hình `MapViewMode ('2d' | '3d')`, OpenFreeMap `bright` / `liberty` vector style URLs & Esri Satellite Hybrid
  - `frontend/src/components/GpsMap.tsx` — Tích hợp `MapLibreGpsCanvas`, nút chuyển **`2D` | `3D`**, La bàn tương tác xoay về hướng Bắc, Popover chọn phong cách nền + 6 lớp GPS và Bảng thông tin nổi

---

## 7. Kết quả Kiểm thử Toàn diện

| Hạng mục | Kết quả | Chi tiết |
|---|---|---|
| **Backend `pytest -v`** | **23 / 23 PASS** | Bảo toàn 100% API, WebSocket, Kalman, DriftGuard, HMM, External Import |
| **Frontend `vitest`** | **9 / 9 PASS** | Toàn bộ unit test `GpsMap`, `TrackerPage`, `SimulationPage`, `DashboardPage` |
| **TypeScript & Production Build** | **PASS (0 lỗi)** | `tsc -b && vite build` thành công |
| **Chrome WebGL Desktop (`1366×840`, 2x)** | **0 Console Error, 0 Page Error** | Kiểm tra thực tế 2D Bright, 3D Buildings, 3D Satellite Hybrid, `/history`, `/analysis` |
| **Chrome iPhone (`390×844`, 2x)** | **0 Console Error, 0 Page Error** | Nút 2D/3D & thanh điều khiển gọn gàng, dễ thao tác trên màn hình điện thoại |

---

## 8. Ảnh chụp Giao diện Trước và Sau

- **Trước khi nâng cấp** (Esri Raster hơi ngả vàng): `docs/map_ui_after_desktop_standard.png`
- **Sau khi nâng cấp — Chế độ 2D (`OpenFreeMap Bright` nền sáng sạch hiện đại)**: `docs/map_2d_bright_desktop.png`
- **Sau khi nâng cấp — Chế độ 3D (`Pitch 58°` + Khối nhà 3D + Lộ trình phát sáng)**: `docs/map_3d_buildings_desktop.png`
- **Sau khi nâng cấp — Chế độ 3D Hybrid Vệ tinh (`Satellite` + Nhãn đường)**: `docs/map_3d_satellite_hybrid.png`
- **Sau khi nâng cấp — Màn hình iPhone (`390×844`)**: `docs/map_2d_3d_iphone.png`

---

## 9. Những Hạn chế Còn lại

1. **Kích thước bundle JS tăng lên ~2,03 MB (~569 kB gzip)** do bao gồm thư viện WebGL `maplibre-gl` (và vẫn giữ `leaflet` cho `AnalysisLabPage`). Ở giai đoạn tối ưu sản phẩm nên áp dụng `React.lazy()` / `manualChunks` để tách riêng chunk `maplibre-gl`, `leaflet` và `recharts`.
2. **Mật độ dữ liệu chiều cao tòa nhà 3D (`render_height`) tại Hà Nội phụ thuộc dữ liệu cộng đồng OpenStreetMap**: Khu vực trung tâm và các tòa nhà lớn (như Trung tâm Hội nghị Quốc gia, các chung cư lớn dọc Phạm Hùng – Mễ Trì) hiển thị khối 3D rõ đẹp; các nhà dân thấp tầng trong ngõ nhỏ chưa khai báo chiều cao trên OSM sẽ dùng chiều cao mặc định 12 m.
3. **Yêu cầu WebGL**: Trên các thiết bị cực cũ không hỗ trợ WebGL, bản đồ sẽ hiển thị trạng thái fallback; mọi trình duyệt hiện đại (Chrome, Edge, Safari iOS, Android Chrome) đều hỗ trợ WebGL mượt mà.
