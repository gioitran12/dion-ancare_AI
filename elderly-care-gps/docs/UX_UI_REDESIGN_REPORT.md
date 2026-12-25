# BÁO CÁO TÁI THIẾT KẾ GIAO DIỆN & TRẢI NGHIỆM NGƯỜI DÙNG (UX/UI REDESIGN)

**Dự án:** Elderly Care – GPS Tracking Module  
**Ngày hoàn thành:** 14/12/2026  
**Phạm vi:** Tái thiết kế toàn diện Frontend cho 2 nhóm người dùng (**Người thân – Caregiver** và **Người cao tuổi – Elderly**), bảo toàn 100% Backend, REST API, WebSocket, Database, dữ liệu GPS thật và toàn bộ thuật toán đã phát triển.

---

## 1. Bảng Audit toàn bộ Route Frontend (Trước & Sau tái thiết kế)

| Route | Chức năng | Đối tượng sử dụng | Mức độ cần thiết | Quyết định tái thiết kế |
|---|---|---|---|---|
| `/dashboard` | Tổng quan an toàn người cao tuổi | Người thân (Caregiver) | Thiết yếu | **Giữ lại & Tái thiết kế toàn diện** (gọn, bỏ KPI kỹ thuật ở đầu trang) |
| `/map` | Bản đồ toàn màn hình 2D/3D | Người thân (Caregiver) | Thiết yếu | **Bổ sung mới** — bản đồ làm trung tâm, ẩn lớp phân tích vào Nâng cao |
| `/alerts` | Trung tâm cảnh báo & Web Push | Người thân (Caregiver) | Thiết yếu | **Giữ lại** trên Navigation chính kèm badge chưa đọc realtime |
| `/geofences` | Quản lý vùng an toàn & HOME chính | Người thân (Caregiver) | Thiết yếu | **Giữ lại**, giữ nguyên tham số Hysteresis/Buffer trong Cài đặt nâng cao |
| `/history` | Lịch sử di chuyển theo ngày | Người thân (Caregiver) | Thiết yếu | **Đơn giản hóa** — ẩn Raw/Filtered vào nút "Chế độ nâng cao" |
| `/devices` | Quản lý & ghép nối thiết bị | Người thân (Caregiver) | Thiết yếu | **Đơn giản hóa** — ẩn UUID/source kỹ thuật khỏi thẻ thiết bị thường ngày |
| `/settings` | Cấu hình hệ thống | Người thân / Admin | Cần thiết | **Giữ lại** trên Navigation chính |
| `/tracker` | Giao diện chia sẻ vị trí | Người cao tuổi (Elderly) | Thiết yếu | **Tái thiết kế tối giản tuyệt đối** — tách khỏi Sidebar Caregiver, chữ lớn, 1 nút chính |
| `/analysis` | GPS Analysis Lab (Kalman/RTS/HMM) | Developer / Nghiên cứu | Nâng cao | **Chuyển vào mục thu gọn "Nâng cao & Lab"** (giữ nguyên toàn bộ chức năng) |
| `/adaptive-lab` | Adaptive GPS & Đo pin | Developer / Nghiên cứu | Nâng cao | **Chuyển vào mục thu gọn "Nâng cao & Lab"** |
| `/simulation` | Mô phỏng GPS Hà Nội | Developer / Kiểm thử | Thử nghiệm | **Chuyển vào mục thu gọn "Nâng cao & Lab"** |

---

## 2. Những gì đã thay đổi

1. **Cấu trúc Navigation mới (`AppLayout.tsx`):**
   - Menu chính của Người thân tinh gọn đúng **7 mục**: `Tổng quan`, `Bản đồ`, `Cảnh báo`, `Vùng an toàn`, `Lịch sử`, `Thiết bị`, `Cài đặt`.
   - Bổ sung **Bottom Navigation Bar** cố định trên Smartphone (`< 1024px`) với 5 tab dễ nhấn bằng ngón cái (`Tổng quan`, `Bản đồ`, `Cảnh báo`, `Vùng an toàn`, `Lịch sử`).
   - Khi mở `/tracker` (chế độ Người cao tuổi), hệ thống tự chuyển sang **Minimal Elderly Shell** — ẩn toàn bộ Sidebar và thanh điều hướng phức tạp của Người thân.

2. **Trang Tổng quan Caregiver (`/dashboard` — `DashboardPage.tsx`):**
   - **Hero Safety Card**: Trả lời ngay lập tức 6 câu hỏi quan trọng nhất (Đang ở nhà / Đang ở ngoài nhà / Không xác định / Mất cập nhật GPS; đã vắng nhà bao lâu; còn bao lâu đến hạn cảnh báo; cập nhật GPS gần nhất lúc nào; trạng thái kết nối).
   - **Loại bỏ sự quá tải thông tin**: Gỡ bỏ 5 thẻ KPI kỹ thuật (số bản ghi, điểm nhảy, tốc độ, sai số, nguồn) và lưới 5 ô trùng lặp ở đầu trang; chuyển tọa độ/accuracy/speed vào mục thu gọn **"Chi tiết kỹ thuật vị trí"** (mặc định đóng).
   - **Bố cục 2 cột rõ thứ bậc**: Cột trái (8/12) là bản đồ 2D/3D lớn kèm nút bật/tắt vùng HOME và link mở `/map`; cột phải (4/12) là **Cảnh báo gần đây** với nút **"Tiếp nhận"** 1 chạm và thẻ nhanh **Vùng Nhà riêng (HOME)**.

3. **Trang Bản đồ chuyên biệt (`/map` — `MapPage.tsx`):**
   - Bản đồ chiếm phần lớn chiều cao màn hình (`calc(100vh - 12.5rem)`), mặc định chỉ hiện lộ trình tốt nhất, vùng an toàn và các thao tác thiết yếu (2D/3D, phóng to/thu nhỏ, định vị, theo dõi tự động).

4. **Giao diện Người cao tuổi (`/tracker` — `TrackerPage.tsx`):**
   - Thẻ trạng thái lớn độ tương phản cao (**ĐANG CHIA SẺ VỊ TRÍ** màu xanh ngọc vs. **CHƯA CHIA SẺ VỊ TRÍ**).
   - Nút hành động chính siêu lớn (`text-xl py-5`), chữ to, dễ đọc trên iPhone 390px và Android 360px.
   - Thanh trạng thái 3 mục đơn giản: **GPS**, **Internet**, **Cập nhật**.
   - Bổ sung hộp **Hướng dẫn bật lại quyền vị trí từng bước trên iPhone Safari và Android Chrome** bằng tiếng Việt dễ hiểu khi quyền bị từ chối.
   - Toàn bộ phần ghép nối UUID/mã, lọc khởi động lạnh GNSS, hàng đợi offline và tọa độ thô được thu gọn trong mục **"Cài đặt thiết bị & Ghép nối (dành cho người thân)"**.

5. **Đơn giản hóa `/history` và `/devices`:**
   - `/history`: Thay 5 thẻ thống kê kỹ thuật bằng 4 chỉ số dễ hiểu (**Thời gian bắt đầu**, **Thời gian kết thúc**, **Quãng đường ước tính**, **Số chặng di chuyển**); đưa bộ chuyển Raw/Filtered vào nút **"Chế độ nâng cao"**.
   - `/devices`: Ẩn chuỗi UUID và `source_type` khỏi danh sách thiết bị thường ngày (chỉ hiển thị UUID bên trong hộp thoại khi người thân chủ động nhấn Ghép nối).

---

## 3. Những chức năng được ẩn / chuyển vào Nâng cao (nhưng KHÔNG bị xóa)

- **Chuyển vào mục thu gọn "Nâng cao & Lab" trên Sidebar:** `GPS Analysis Lab (/analysis)`, `Adaptive GPS Lab (/adaptive-lab)`, `Mô phỏng GPS (/simulation)`.
- **Thu gọn mặc định trong trang:** `Chi tiết kỹ thuật vị trí` (trong `/dashboard`), `Chế độ dữ liệu Raw/Filtered` (trong `/history`), `Cấu hình Accuracy & Hysteresis` (trong `/geofences`), `Cài đặt thiết bị & Ghép nối` (trong `/tracker`).
- **Bảo toàn 100% Backend & thuật toán:** Không xóa bất kỳ API, bảng SQLite, migration, dữ liệu GPS thật (176 bản ghi) hay thuật toán nào (Kalman, RTS Smoother, DriftGuard, HMM Map Matching, Geofencing, Prolonged Absence, Alert Center, Web Push).

---

## 4. Các Component / File đã tạo và chỉnh sửa

- **Tạo mới:** `frontend/src/pages/MapPage.tsx`, `docs/UX_UI_REDESIGN_REPORT.md`.
- **Chỉnh sửa:** `frontend/src/App.tsx`, `frontend/src/layouts/AppLayout.tsx`, `frontend/src/pages/DashboardPage.tsx`, `frontend/src/pages/TrackerPage.tsx`, `frontend/src/pages/HistoryPage.tsx`, `frontend/src/pages/DevicesPage.tsx`.

---

## 5. Kết quả kiểm thử

- **Backend `pytest`:** **34/34 PASS** (không ảnh hưởng bất kỳ API/logic nào).
- **Frontend `vitest`:** **16/16 PASS** (giữ nguyên toàn bộ test lifecycle của `TrackerPage`, `GpsMap`, `AnalysisLabPage`, `AdaptiveLab`).
- **TypeScript Check & Vite Production Build (`tsc -b && vite build`):** **PASS** (0 lỗi).
- **Kiểm thử giao diện thực tế bằng Chrome Playwright (4 kích thước màn hình):**
  - Desktop `1440×900`, Laptop `1366×768`, iPhone `390×844`, Android `360×800`: **0 lỗi Console / PageError**, không tràn ngang.

---

## 6. Ảnh so sánh Trước và Sau tái thiết kế

- **Trước tái thiết kế:**
  - `docs/screenshots/redesign/before_dashboard_desktop.png`
  - `docs/screenshots/redesign/before_tracker_iphone.png`
- **Sau tái thiết kế:**
  - `docs/screenshots/redesign/after_dashboard_desktop_1440.png`
  - `docs/screenshots/redesign/after_dashboard_laptop_1366.png`
  - `docs/screenshots/redesign/after_map_desktop_1440.png`
  - `docs/screenshots/redesign/after_dashboard_iphone_390.png`
  - `docs/screenshots/redesign/after_tracker_iphone_390.png`
  - `docs/screenshots/redesign/after_tracker_android_360.png`

---

## 7. Những vấn đề chưa giải quyết (dành cho giai đoạn tiếp theo)

1. Chưa triển khai nút **SOS khẩn cấp** do người cao tuổi chủ động nhấn (theo đúng phạm vi, để dành cho Phase 4.2B).
2. `GpsMap` vẫn dùng chung 1 thanh công cụ lớp cho cả `/dashboard`, `/map` và `/history`; ở bản tối ưu sau có thể thêm prop `simplified` để thu gọn thêm popover lớp kỹ thuật trên `/dashboard`.
3. Chunk JavaScript bundle chính (~2,15 MB do đóng gói cả MapLibre + Leaflet + Recharts) nên được tách bằng `React.lazy()` theo từng route (`AnalysisLabPage`, `AdaptiveLabPage`, `SimulationPage`) để tăng tốc tải trang đầu trên mạng 4G.
