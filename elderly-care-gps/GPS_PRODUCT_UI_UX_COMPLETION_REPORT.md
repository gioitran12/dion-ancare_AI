# BÁO CÁO HOÀN THIỆN GIAO DIỆN SẢN PHẨM & TRỰC QUAN HÓA CHỨC NĂNG GPS

- **Dự án**: Elderly Care – GPS Tracking Module (`elderly-care-gps/`)
- **Ngày hoàn thành**: 16/12/2026
- **Mục tiêu**: Biến các chức năng GPS đã xây dựng ở Backend (Nhận diện hoạt động, Điểm dừng chân, Thống kê ngày/tuần, Học địa điểm & tuyến đường quen thuộc, Lịch trình sinh hoạt, Phát hiện hành trình bất thường) thành giao diện sản phẩm trực quan, rõ nét, dễ hiểu cho người thân và cấp trên trong 5–10 giây.
- **Bảo vệ hệ thống & Dữ liệu thật**:
  - **176 / 176 bản ghi GPS iPhone thật** (`is_simulated = 0`) giữ nguyên 100% — SHA-256 trước và sau khớp tuyệt đối (`f8d0c9412136c9b2a74108ede9fc8d35653ff61c0cf039d9bd9340ed3738fe76`).
  - Không thay đổi thuật toán, không hardcode kết quả, không gửi cảnh báo thật / Web Push thật.

---

## 1. Bảng đối chiếu hiện trạng Trước khi sửa & Hướng hoàn thiện (Giai đoạn 1)

| Chức năng GPS | Backend đã có | API đã có | Frontend trước sửa | Nội dung chưa thể hiện tốt | Đã hoàn thiện |
|---|---|---|---|---|---|
| **1. Nhận diện hoạt động** (`WALKING` / `FAST_MOVING` / `STATIONARY`) | `ActivityRecognitionService` | `/api/v1/gps/activity/*` | `ActivityPage.tsx` (4 KPI) | Chưa đủ 6 KPI chuẩn, chưa có chú giải màu trạng thái trên bản đồ, hồ sơ demo chưa có dữ liệu trên `/map` | Nâng cấp 6 KPI chuẩn (không hiện `0` cho dữ liệu trống), bổ sung thanh chú giải màu trên bản đồ, đồng bộ 7 ngày mô phỏng sang `/map` |
| **2. Điểm dừng chân & Thời gian lưu lại** | `StayPointService` | `/api/v1/gps/activity/.../stay-points` | Đã có panel | Hồ sơ demo chưa có `SavedPlace` nên điểm dừng hay ghi "Địa điểm chưa xác định" | Đồng bộ `SavedPlace` cho hồ sơ demo → hiển thị rõ tên thân thiện (`Nhà riêng`, `Công viên Mễ Trì`, `Chợ Mễ Trì Hạ`, `Nhà người thân`) |
| **3. Thống kê ngày & 7 ngày** | `DailyActivityService` | `/daily`, `/weekly` | Biểu đồ 7 ngày | Hồ sơ demo chưa có bản ghi hoạt động 7 ngày trên `/map` | Đồng bộ 7 ngày TRAIN gần nhất (`is_simulated=True`) → hiển thị trọn vẹn biểu đồ 7/7 ngày (`14.80 km`, `236 phút`, `31 điểm dừng`) |
| **4. Địa điểm & Tuyến đường quen thuộc** | `FamiliarPlaceService`, `FamiliarRouteService` | `/api/v1/gps/routine/*` | `RoutinePage.tsx` | Thiếu chú giải phân biệt lớp bản đồ | Bổ sung thanh chú giải màu trên bản đồ `/routine` + giữ tương tác chọn tuyến nổi bật bám đường OSM |
| **5. Lịch trình sinh hoạt đã học** | `RoutineLearningService` | `/overview` (`patterns`) | Cột `Lịch trình sinh hoạt` | **Lỗi liên kết dữ liệu**: `RoutinePattern.label_vi` hiển thị `"Ghé Địa điểm mới (21.0114, 105.7866)"` thay vì tên địa điểm đã học | Sửa tận gốc liên kết `familiar_place_id` trong `routine_lab_evaluator.py` và `routine_lab.py` → hiển thị 100% tên địa điểm thân thiện (`Ghé Công viên Mễ Trì`, `Ghé Chợ Mễ Trì Hạ`, `Ở nhà (Nhà riêng)`) |
| **6. Phát hiện hành trình bất thường** | `RoutineAnomalyService` | `/overview`, `/anomalies`, `/feedback` | Tab `Thay đổi đáng chú ý` | Tiêu đề hiện mã kỹ thuật (`UNUSUAL_LONG_STAY`, `FAMILIAR_ROUTE_DEVIATION`), thiếu KPI tổng hợp, thiếu thanh tiến trình dừng lâu, thiếu đoạn đường lệch tuyến trên bản đồ | Bổ sung 5 KPI tổng quan bất thường, Việt hóa 100% tiêu đề & trạng thái, thêm thanh tiến trình dừng lâu (`60 / 60 phút`), lưu `deviation_polyline` để vẽ đoạn lệch tuyến trên bản đồ, ghi rõ đối chiếu giờ về theo thói quen (không gọi là ETA) |

---

## 2. Danh sách tệp đã chỉnh sửa & API tích hợp

### Backend
1. [routine_lab_evaluator.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_evaluator.py): Giải quyết tận gốc tên thân thiện cho `RoutinePattern.label_vi` dựa trên `familiar_place_id`.
2. [routine_lab.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/api/v1/routine_lab.py): Nâng cấp `POST /api/v1/routine-lab/runs/{run_id}/sync-demo-device`:
   - Đồng bộ `FamiliarPlace` trước để ánh xạ chính xác tên thân thiện sang `RoutinePattern`.
   - Việt hóa `title_map` theo đúng mã production (`UNUSUAL_LONG_STAY`, `FAMILIAR_ROUTE_DEVIATION`, `UNUSUAL_RETURN_TIME`) và đính kèm `deviation_polyline` từ Ground Truth OSM.
   - Đồng bộ vùng `HOME` demo (tắt cảnh báo thật), `SavedPlace` và 7 ngày TRAIN (`is_simulated=True`) sang `LAB_ROUTINE_DEMO` để trình diễn liền mạch trên cả `/map` và `/routine`.

### Frontend
3. [ActivityPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/ActivityPage.tsx): Thiết kế lại thanh 6 KPI chuẩn (`Trạng thái gần nhất`, `Tổng quãng đường`, `Thời gian di chuyển`, `Thời gian đứng yên`, `Điểm dừng chân`, `Cập nhật GPS cuối`) và bổ sung thanh chú giải màu trạng thái hoạt động ngay trên bản đồ.
4. [RoutinePage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/RoutinePage.tsx): Bổ sung thanh chú giải màu bản đồ, hiển thị đoạn lệch tuyến (`anomalyDeviationPolylines`), thêm thanh 5 KPI tổng quan bất thường, thanh tiến trình dừng lâu tại nơi lạ, ghi chú trung thực đối chiếu giờ về theo thói quen (không phải ETA) và Việt hóa toàn bộ trạng thái phản hồi.

---

## 3. Kết quả kiểm thử & Nghiệm thu

| Hạng mục kiểm thử | Kết quả | Chi tiết |
|---|---|---|
| **Backend Pytest (Toàn bộ suite)** | **56 / 56 PASSED** | 0 failed, 0 test bị vô hiệu hóa |
| **Frontend TypeScript + Production Build** | **PASSED** (`0 lỗi`, `25.95s`) | `tsc -b && vite build` sạch |
| **Frontend Vitest** | **17 / 17 PASSED** | 3/3 test files |
| **Playwright Desktop (`1920×1080`)** | **PASSED** | `consoleErr = 0`, `netErr = 0`, không lỗi bố cục |
| **Playwright iPhone (`390×844`)** | **PASSED** | `/map` & `/routine`: `overflow = false` (`scrollW = 390`) |
| **Bảo toàn 176 bản ghi GPS iPhone thật** | **100% NGUYÊN VẸN** | SHA-256 trước = sau = `f8d0c9412136c9b2a74108ede9fc8d35653ff61c0cf039d9bd9340ed3738fe76` |

---

## 4. Ảnh chụp giao diện Trước & Sau + 3 Ảnh báo cáo sản phẩm (`1920×1080`)

### 3 Ảnh báo cáo chính thức (`docs/screenshots/product_demo/`)
1. **Ảnh 1 – Nhận diện hoạt động, điểm dừng chân & thống kê ngày/tuần**:
   - [GPS_ACTIVITY_MONITORING.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/product_demo/GPS_ACTIVITY_MONITORING.png)
   - *Nguồn dữ liệu*: Hồ sơ mô phỏng 30 ngày (`Thiết bị Demo Thói quen (Lab) [Mô phỏng]` – gắn nhãn rõ `Dữ liệu Mô phỏng (Simulated)`). Hiển thị 6 KPI, phân bố chuyển động & ở nhà/ngoài nhà, bản đồ có chú giải màu, dòng thời gian 9 mục có tên địa điểm, 5 điểm dừng chân trong ngày và biểu đồ 7/7 ngày (`14.80 km`, `236 phút`).
2. **Ảnh 2 – Học địa điểm, tuyến đường quen thuộc & lịch trình sinh hoạt**:
   - [GPS_SMART_ROUTINE.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/product_demo/GPS_SMART_ROUTINE.png)
   - *Nguồn dữ liệu*: Hồ sơ mô phỏng (`SIMULATED`, đã học 20 ngày TRAIN). Hiển thị giờ thường rời nhà `06:39`, về nhà `08:23`, `4` địa điểm quen thuộc có số lần ghé thăm trên bản đồ, `7` tuyến đường quen thuộc bám đường OSM, và cột **Lịch trình sinh hoạt đã học** hiển thị 100% tên địa điểm thân thiện (`Ghé Công viên Mễ Trì`, `Ghé Chợ Mễ Trì Hạ`, `Ở nhà (Nhà riêng)`, `Ghé Nhà người thân (Trung Hòa)`).
3. **Ảnh 3 – Phát hiện hành trình bất thường (Lệch tuyến, Dừng lâu nơi lạ, Về nhà muộn)**:
   - [GPS_ANOMALY_DETECTION.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/product_demo/GPS_ANOMALY_DETECTION.png)
   - *Nguồn dữ liệu*: Hồ sơ mô phỏng (`SIMULATED`). Hiển thị 5 KPI tổng quan bất thường (`Tổng 5 · Lệch tuyến 2 · Dừng lâu 2 · Về muộn 1 · Cần xem xét 5`), bản đồ vị trí bất thường + tuyến quen thuộc, thanh tiến trình dừng lâu `60 / 60 phút`, lý do chi tiết bằng tiếng Việt và các nút phản hồi cho người thân.

### Ảnh đối chiếu Trước khi sửa
- Trước sửa (cột Lịch trình còn hiện tọa độ thô & tiêu đề bất thường hiện mã `UNUSUAL_LONG_STAY`): [02_GPS_Routine_Learning.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/daily_report_16_12/02_GPS_Routine_Learning.png) · [03_GPS_Anomaly_Detection.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/daily_report_16_12/03_GPS_Anomaly_Detection.png).

---

## 5. Hạn chế còn tồn tại (Ghi nhận trung thực)

1. **Tô màu từng đoạn hành trình theo trạng thái trực tiếp trên 1 polyline**: Hiện tại trên `/map`, bản đồ đã có thanh chú giải màu và hiển thị rõ các đoạn đường đã đi cùng điểm dừng chân, nhưng lớp MapLibre vẽ 1 màu chính cho đường bám OSM; việc tách polyline thành nhiều đoạn màu độc lập (`Xanh lá` / `Xanh dương` / `Xám`) theo từng `ActivitySession` cần mở rộng thêm `MapLibreGpsCanvas` ở đợt tiếp theo.
2. **Dữ liệu trình diễn đa ngày đang dùng hồ sơ `SIMULATED`**: 2 thiết bị iPhone thật hiện mới có 1 ngày dữ liệu/thiết bị nên chưa đủ 14 ngày để lên trạng thái `ACTIVE`; hồ sơ `LAB_ROUTINE_DEMO` được gắn nhãn rõ `Dữ liệu Mô phỏng (Simulated)` và cách ly hoàn toàn với dữ liệu thật.
