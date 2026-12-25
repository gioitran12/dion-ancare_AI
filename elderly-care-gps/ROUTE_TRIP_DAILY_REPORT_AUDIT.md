# BÁO CÁO KIỂM TRA & NGHIỆM THU TOÀN DIỆN
## GPS TRIP MANAGEMENT, ROUTE HISTORY & DAILY ACTIVITY REPORT

- **Dự án**: Elderly Care – GPS Tracking Module (`elderly-care-gps`)
- **Ngày kiểm tra**: 16/12/2026
- **Phạm vi**: Kiểm tra, đánh giá, chạy thực nghiệm dữ liệu thật & mô phỏng, kiểm thử tự động & trực quan (Read-only Audit — không chỉnh sửa mã nguồn hay dữ liệu GPS thật).
- **Bảo toàn dữ liệu thật**: 176 bản ghi GPS iPhone thật (`is_simulated = 0`) — SHA-256 trước và sau kiểm tra khớp 100%: `244309a7240069b729fe4468db1335c9a3f313aca870d1ccb6f85fbd9962ed51`.

---

## A. TỔNG QUAN HIỆN TRẠNG HỆ THỐNG

### 1. Các chức năng ĐÃ CÓ
1. **Lịch sử lộ trình (Route History – `/history`, `LocationService`, `AnalysisService`)**:
   - Xem lại lịch sử di chuyển theo thiết bị & theo ngày, sắp xếp đúng theo `recorded_at`, xuất CSV.
   - Tách đoạn hành trình theo khoảng mất tín hiệu (`build_segments`, `build_gaps`), không nối đường thẳng qua các khoảng mất dữ liệu dài.
   - Phân biệt tuyến GPS gốc và tuyến sau lọc/Map Matching (HMM + Local OSM A* / OSRM), trả về `NO_ROUTE` khi không định tuyến được thay vì tự nối thẳng.
2. **Nhận diện hoạt động & Điểm dừng (Activity Recognition & Stay Point – `/map`, `ActivitySessionService`, `StayPointService`)**:
   - Tự động phân loại `STATIONARY`, `WALKING`, `FAST_MOVING`, `UNKNOWN`, `SIGNAL_LOST`.
   - Gom cụm điểm dừng (`stay_points`), tách thời gian quan sát thực (`observed_duration_sec`) khỏi thời gian mất GPS (`signal_gap_sec`), gắn tên địa điểm theo `Geofence` / `SavedPlace`.
3. **Báo cáo hoạt động hằng ngày & theo tuần (Daily / Weekly Report – `/map`, `DailyActivityService`)**:
   - Tổng hợp quãng đường trong ngày, phân bổ chuyển động (Đi bộ / Di chuyển nhanh / Đứng yên / Không rõ / Mất tín hiệu), phân bổ vị trí (Ở nhà / Ngoài nhà / Không rõ), số lần ra khỏi nhà, số điểm dừng, điểm dừng lâu nhất, tỷ lệ tín hiệu tin cậy và dòng thời gian (Timeline).
   - Có API & biểu đồ tổng hợp **7 ngày gần nhất (Weekly Summary)**.
4. **Học thói quen & Giám sát bất thường (Smart Routine – `/routine`, Phase 7 & 8)**:
   - Tự học địa điểm quen thuộc (`familiar_places`), tuyến đường quen thuộc (`familiar_routes`, bám tim đường OSM), giờ rời nhà / về nhà trung bình (`typical_home_exit_min`, `typical_home_return_min`).
   - Phát hiện bất thường theo **Phương án B** (dừng lâu nơi mới, lệch tuyến kéo dài, về nhà muộn bất thường) và tích hợp vào Central Alert System (`/alerts`, WebSocket).
5. **Vùng an toàn & Vắng nhà quá lâu (Geofencing & Absence – `/geofences`, `GeofenceService`, `SafetyMonitoringService`)**:
   - Quản lý vùng `HOME` và các vùng an toàn khác, ghi nhận phiên vắng nhà (`absence_sessions`) từ lúc rời nhà tới lúc trở về.

### 2. Các chức năng CHƯA CÓ hoặc CHƯA ĐẦY ĐỦ
1. **Quản lý chuyến đi độc lập (Trip Management – `trips` table / `TripService`)**: **CHƯA CÓ thực thể Trip độc lập**. Hiện hệ thống mới có các mảnh ghép rời rạc (`tracking_sessions`, `activity_sessions`, `stay_points`, `absence_sessions`, `familiar_routes`) chứ chưa tự động gom thành từng đối tượng **Chuyến đi** (`Trip #1: 06:30–07:45 · Nhà riêng → Công viên Mễ Trì → Nhà riêng · 1.2 km · 1 điểm dừng`) để bấm xem chi tiết từng chuyến trên bản đồ.
2. **Dự đoán thời gian về nhà theo thời gian thực (Return Time Prediction / ETA)**: **CHƯA TRIỂN KHAI**. Hệ thống hiện chỉ **học giờ về nhà thông thường trong lịch sử** (`typical_home_return_min`) và so sánh để báo về muộn (`UNUSUAL_RETURN_TIME`), chưa có mô hình dự đoán ETA dựa trên vị trí hiện tại, khoảng cách về nhà, tốc độ di chuyển hoặc tiến độ chuyến đi đang diễn ra.
3. **Trang Báo cáo hoạt động chuyên biệt / In & Xuất báo cáo ngày–tuần**: Hiện báo cáo ngày & tuần được gộp trong trang `/map` (`ActivityPage`), chưa có chức năng xuất báo cáo tổng hợp Ngày/Tuần (CSV/PDF) riêng và chưa hiển thị trực tiếp "Thời gian rời nhà / về nhà từng chuyến" hay "Các bất thường so với thói quen" ngay trong cùng báo cáo ngày.

---

## B. BẢNG NGHIỆM THU CHI TIẾT

| Chức năng | Trạng thái | Kết quả thực tế | Vấn đề còn tồn tại |
|---|---|---|---|
| **Trip Management** | **PARTIAL** | Có `absence_sessions` (rời/về nhà), `activity_sessions` (chặng đi bộ/đứng yên), `stay_points` (điểm dừng), `familiar_routes` (tuyến lặp lại). | Chưa có bảng `trips` & `TripService` tự động đóng gói từng chuyến đi (`Trip #1, #2...`) kèm điểm đi/đến, danh sách điểm dừng và xem chi tiết từng chuyến trên UI. |
| **Route History** | **PASS** | Xem lại hành trình theo thiết bị/ngày, đúng thứ tự `recorded_at`, tách đoạn khi mất GPS (`9 segments / 8 gaps` trên 102 điểm iPhone thật), xuất CSV, phân biệt GPS gốc & Map Matching. | Chênh lệch quãng đường ước tính giữa `/history` (`974.5 m`) và `/map` (`1,400.4 m`) trên cùng 102 điểm iPhone thật do dùng ngưỡng tách khoảng trống khác nhau (`30s` vs `300s`). |
| **Stay Point** | **PASS** | Phát hiện đúng 2 điểm dừng trên tập 102 điểm thật (`2026-12-08`), 1 điểm dừng 15 phút trên tập 74 điểm thật (`2026-12-14`), 6 điểm dừng trên kịch bản mô phỏng S1–S7; không tính thời gian mất GPS vào thời gian dừng. | Khi thiết bị chỉ có `SavedPlace(HOME)` mà chưa tạo `Geofence(is_primary_home=True)`, StayPoint nhận ra `"Ở nhà (nhà)"` nhưng `LocationDistribution` vẫn báo `at_home_sec = 0`. |
| **Daily Report** | **PARTIAL** | Tổng hợp đủ quãng đường, đi bộ, di chuyển nhanh, đứng yên, mất GPS, số điểm dừng, tỷ lệ tin cậy và Timeline theo ngày VN (UTC+7); xử lý tốt hành trình qua mốc `00:00` và dữ liệu GPS kém (`accuracy=125m` → `0m`, không bịa số). | 1) `home_exits_count = 0` khi dữ liệu được nạp lịch sử/offline (chỉ đếm từ `geofence_events` realtime). 2) Thiếu trường hiển thị tường minh *Tổng số chuyến đi*, *Giờ rời nhà / Giờ về nhà trong ngày* và *Bất thường trong ngày* ngay trong báo cáo ngày. |
| **Weekly Report** | **PARTIAL** | Có API `GET /api/v1/gps/activity/devices/{id}/weekly` và biểu đồ 7 ngày cuối trang `/map` (`ActivityPage.tsx`). | `avg_daily_distance_m` luôn chia cứng cho `7.0` (`daily_activity_service.py:615`) kể cả khi chỉ có 1 ngày dữ liệu (`1,400.4 m / 7 = 200.1 m`), dễ gây hiểu nhầm nếu không tách "TB trên ngày có dữ liệu". |
| **Return Time Prediction** | **NOT IMPLEMENTED** *(chỉ có Historical Baseline)* | Phase 7 đã học `typical_home_return_min` (trung bình tuần hoàn) và phát hiện về muộn (`UNUSUAL_RETURN_TIME`). | **Chưa có thuật toán dự đoán thời gian về nhà (ETA)** dựa trên chuyến đi hiện tại, khoảng cách còn lại và tốc độ thực tế. |
| **Map Matching** | **PASS** | `routing_provider.py` và `analysis_service.py` bám đường OSM tốt; trả về `NO_ROUTE`/`PROVIDER_UNAVAILABLE` khi không tìm thấy đường, **không tự nối đường thẳng giả**; các tuyến `FamiliarRoute` bám khít tim đường OSM. | Một số đoạn GPS thô có độ tin cậy thấp hiển thị tỷ lệ bám đường thấp (VD `41%` trên mẫu mô phỏng ngắn), cần giải thích rõ hơn cho người thân. |
| **Dashboard Integration** | **PARTIAL** | Luồng `GPS → Geofence → Routine Anomaly → Central Alert → WebSocket` hoạt động xuyên suốt (0 console error, 0 network error). | 1) Tràn ngang nhẹ (`overflow=true`) trên màn hình iPhone `390x844` tại `/dashboard`. 2) Nhãn `"Đang hiện vùng HOME"` hiện cả khi chưa có vùng HOME chính. 3) Nhãn `"Trực tuyến"` (WebSocket) đặt cạnh `"Mất cập nhật GPS (2955.6 phút)"` dễ gây hiểu nhầm. |

---

## C. CÁC LỖI & VẤN ĐỀ PHÁT HIỆN

### Critical (Nghiêm trọng)
- **Không phát hiện lỗi Critical** gây sập hệ thống, rò rỉ dữ liệu giữa mô phỏng và thật, hay làm hỏng dữ liệu gốc. Toàn bộ 48 Backend Pytest, 17 Frontend Vitest và Production Build đều PASS; 0 Console Error & 0 Network Error trên toàn bộ các trang kiểm thử.

### High (Ảnh hưởng chức năng chính)
1. **H1 – Thiếu thực thể Trip Management độc lập (`Trip` entity & `TripService`)**:
   - **Vị trí**: Database (`34 bảng`, không có bảng `trips`), `backend/app/services/`.
   - **Nguyên nhân**: Hệ thống mới quản lý hành trình ở mức `ActivitySession` (đi bộ / đứng yên) và `AbsenceSession` (ra/vào nhà), chưa gom tự động thành từng **Chuyến đi** hoàn chỉnh (`Trip #1`, `Trip #2`...) kèm điểm đi, điểm đến, các điểm dừng trung gian và polyline riêng từng chuyến.
   - **Hướng sửa**: Xây dựng module `TripService` + bảng `trips` (tái sử dụng `AbsenceSession`, `ActivitySession`, `StayPoint`, `FamiliarPlace`) để tự động mở/đóng chuyến đi và hiển thị danh sách chuyến đi trên `/map` & `/history`.
2. **H2 – `home_exits_count` luôn bằng `0` với dữ liệu lịch sử hoặc đồng bộ Offline**:
   - **Vị trí**: `backend/app/services/daily_activity_service.py` (tính `home_exits` chỉ dựa vào bảng `geofence_events`).
   - **Nguyên nhân**: Trong kịch bản kiểm thử S1–S7 (thiết bị rời `Nhà riêng` 3 lần trong ngày, `at_home_sec=1560s`, `outside_home_sec=4020s`), `DailyActivityService` vẫn trả `home_exits_count = 0` vì dữ liệu không đi qua sự kiện `geofence_events` realtime.
   - **Hướng sửa**: Bổ sung fallback đếm số lần chuyển trạng thái `AT_HOME → OUTSIDE_HOME` từ chính chuỗi tọa độ đáng tin cậy khi `geofence_events` trống.
3. **H3 – Chênh lệch quãng đường giữa `/history` và `/map` trên cùng dữ liệu iPhone thật**:
   - **Vị trí**: `backend/app/services/location_service.py` vs `backend/app/services/daily_activity_service.py`.
   - **Kết quả thực tế**:
     - Thiết bị thật `Đường về trọ` (`2026-12-08`, 102 điểm): `/history` báo **`974.47 m`** (tách gap `> 30s`), còn `/map` (`DailyActivity`) báo **`1,400.4 m`** (tách gap `> 300s`).
     - Thiết bị thật `test` (`2026-12-14`, 74 điểm đứng yên): `/history` báo **`104.69 m`** (raw GPS drift), còn `/map` báo **`3.0 m`** (đã lọc DriftGuard).
   - **Hướng sửa**: Thống nhất quy tắc tính quãng đường đã lọc (hoặc ghi nhãn rõ *"Quãng đường thô ước tính"* vs *"Quãng đường đã lọc nhiễu"*) để người thân không thấy 2 con số khác nhau trên 2 trang.
4. **H4 – Chưa có chức năng Dự đoán thời gian về nhà (Return Time Prediction / ETA)**:
   - **Vị trí**: `backend/app/services/routine_learning_service.py`, `routine_anomaly_service.py`.
   - **Thực trạng**: Mới chỉ học giờ về trung bình lịch sử (`typical_home_return_min`) và cảnh báo về muộn (`UNUSUAL_RETURN_TIME`). Cần ghi nhận rõ là **chưa triển khai dự đoán ETA** và bổ sung ở giai đoạn tiếp theo nếu cần.

### Medium (Lỗi logic / hiển thị)
1. **M1 – `LocationDistribution` không nhận diện `SavedPlace(category="HOME")`**:
   - **Vị trí**: `backend/app/services/daily_activity_service.py`.
   - **Thực tế**: Trên thiết bị thật `test` (`2026-12-14`), StayPoint hiển thị `"Ở nhà (nhà) · 15 phút"`, nhưng `location_distribution` lại trả `at_home_sec = 0, outside_home_sec = 0` vì chỉ kiểm tra `Geofence(is_primary_home=True)`.
   - **Hướng sửa**: Nếu chưa có Geofence HOME chính, dùng `SavedPlace(category="HOME")` làm fallback cho `LocationDistribution`.
2. **M2 – `WeeklyActivitySummary.avg_daily_distance_m` luôn chia cho `7.0`**:
   - **Vị trí**: `backend/app/services/daily_activity_service.py:615`.
   - **Thực tế**: Thiết bị `Đường về trọ` chỉ có 1 ngày dữ liệu (`1,400.4 m`), báo cáo tuần tính `1400.4 / 7 = 200.1 m/ngày` mà không nêu số ngày có dữ liệu.
   - **Hướng sửa**: Trả thêm `active_days_count` và tính trung bình trên số ngày có dữ liệu (hoặc ghi rõ *"TB 7 ngày lịch"*).
3. **M3 – Trùng lặp/mâu thuẫn nhãn trạng thái trên Dashboard (`/dashboard`)**:
   - **Vị trí**: `frontend/src/pages/DashboardPage.tsx`.
   - **Thực tế** (xem [audit_desktop_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_desktop_dashboard.png)):
     - Hiện nhãn xanh **`Đang hiện vùng HOME`** ngay trên bản đồ trong khi khung bên phải báo **`Chưa có vùng HOME chính`**.
     - Hiện **`Trực tuyến`** (trạng thái WebSocket) ngay cạnh **`Mất cập nhật GPS (2955.6 phút)`** → nên đổi thành *"Đã kết nối máy chủ"* và định dạng `2955.6 phút` thành `~2 ngày trước`.
4. **M4 – Dữ liệu `device_status` có 9 dòng trong khi `devices` chỉ có 8 dòng**:
   - **Vị trí**: SQLite `elderly_care_gps.db` (`device_status: 9`, `devices: 8`). Có 1 bản ghi `device_status` mồ côi từ thiết bị mô phỏng cũ đã xóa khi chưa bật `PRAGMA foreign_keys=ON`.

### Low (Lỗi giao diện nhỏ & tối ưu)
1. **L1 – Tràn chiều ngang nhẹ trên iPhone `390x844` tại `/dashboard`**:
   - **Vị trí**: `frontend/src/pages/DashboardPage.tsx` (xem [audit_iphone_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_iphone_dashboard.png), `overflow=true` ở thanh chọn thiết bị đầu trang).
2. **L2 – Hiển thị chữ tiếng Anh `N/A` trên thẻ thông tin bản đồ**:
   - **Vị trí**: `frontend/src/components/GpsMap.tsx` (`Tốc độ: N/A`, `Hướng: N/A` khi GPS không có cảm biến tốc độ/hướng) → nên đổi sang `"Chưa có"` để nhất quán tiếng Việt.
3. **L3 – Cảnh báo kích thước bundle Vite (`index.js = 2,359 kB`, gzip `651 kB`)**:
   - Có thể tối ưu bằng `React.lazy` code-splitting cho các trang Lab (Analysis, Scenario Builder, Routine Lab).

---

## D. KẾT QUẢ KIỂM THỬ THỰC TẾ (DỮ LIỆU THẬT, 9 KỊCH BẢN & KỸ THUẬT)

### 1. Kiểm thử kỹ thuật tự động
| Hạng mục | Kết quả | Chi tiết |
|---|---|---|
| **Backend Pytest** | **PASS (48/48)** | `48 passed, 1 warning in 66.18s` |
| **Frontend Vitest** | **PASS (17/17)** | `3 test files, 17 passed in 40.74s` |
| **Frontend Production Build** | **PASS** | `tsc -b && vite build` thành công trong `17.94s` |
| **Playwright Console Errors** | **0 lỗi** | 4 trang Desktop + 4 trang iPhone |
| **Playwright Network Errors** | **0 lỗi** | 0 phản hồi HTTP `>= 400` |
| **Bảo toàn 176 bản ghi iPhone thật** | **100% nguyên vẹn** | SHA-256 trước = sau = `244309a7...` |

### 2. Kiểm thử 9 kịch bản (S1–S9) trên In-Memory DB cách ly & GPS thật
| Kịch bản | Nguồn dữ liệu | Kết quả thực tế | Đánh giá |
|---|---|---|---|
| **S1. Rời nhà → địa điểm quen** | In-memory + Routine Lab | Nhận diện chuyển `AT_HOME → OUTSIDE_HOME`, đi bộ `WALKING`, lưu `FamiliarPlace` | **PASS** *(nhưng thiếu đối tượng Trip)* |
| **S2. Đi qua nhiều địa điểm/ngày** | In-memory (2 chuyến: Công viên + Chợ) | `visited_places_count = 4`, `stays = 6`, `dist = 1,365.7 m` | **PASS** |
| **S3. Dừng lâu tại 1 địa điểm** | Real iPhone (`test` 15p) + In-memory (20p) | Real: `Ở nhà (nhà) · 15 phút`; In-memory: phát hiện StayPoint 20 phút | **PASS** |
| **S4. Quay trở về nhà** | In-memory + Routine Lab | Nhận diện `at_home_sec = 1,560s`; `AbsenceSession` đóng phiên khi có Geofence realtime | **PARTIAL** *(H2: `home_exits_count=0` nếu không đi qua realtime event)* |
| **S5. Mất tín hiệu GPS giữa hành trình** | Real iPhone (`Đường về trọ`, 8 gaps) + In-memory (gap 20p) | Tách đúng `9 segments / 8 gaps`; In-memory ghi `signal_lost_sec = 55,560s`, không cộng vào quãng đường hay đứng yên | **PASS** |
| **S6. GPS nhiễu / nhảy tọa độ (+4.5 km)** | In-memory (`+4.5 km`, `acc=150m`, `is_outlier=True`) | Loại bỏ hoàn toàn khỏi quãng đường (`1,365.7 m`, không nhảy lên ~10 km) | **PASS** |
| **S7. Nhiều chuyến đi trong 1 ngày** | In-memory (2 chuyến sáng + 1 chuyến đêm) | Tạo nhiều `ActivitySession` & `StayPoint`, nhưng **không tạo danh sách Trip #1, #2, #3 riêng** | **PARTIAL** *(H1)* |
| **S8. Hành trình kéo dài qua `00:00`** | In-memory (`23:50 → 00:15` VN) | Cắt gọn sang ngày hôm sau (`2026-12-11`: `dist = 253.5 m`, `walk = 900s`, `timeline = 5`), không trùng lặp | **PASS** |
| **S9. Dữ liệu GPS kém (`acc=125m`, 5 điểm)** | In-memory (`2026-12-12`) | `dist = 0.0 m`, `stays = 0`, `reliable = 0.0`, `unknown = 480s` — **không suy diễn giả** | **PASS** |

### 3. Đánh giá dữ liệu GPS thật hiện có
- **Tổng số bản ghi thật**: **176 bản ghi** từ 2 thiết bị thật trên **2 ngày riêng biệt**:
  - `Đường về trọ` (`2026-12-08`): **102 điểm**, 20.9 phút, di chuyển thực tế ~1.0–1.4 km (có 8 khoảng gián đoạn > 30s, median accuracy `4.81 m`).
  - `test` (`2026-12-14`): **74 điểm**, 14.6 phút, chủ yếu đứng yên tại 1 vị trí (median accuracy `35.0 m`).
- **Đủ để kiểm thử**: Route History, Gap Segmentation, Outlier/Drift filtering, Stay Point detection, Daily Activity cơ bản, Map Matching cục bộ.
- **CHƯA ĐỦ để đánh giá thực tế**:
  - Multi-trip trong cùng 1 ngày bằng GPS thật (mỗi ngày hiện mới có 1 phiên ngắn 15–21 phút).
  - Học thói quen dài hạn (cần tối thiểu 7–14 ngày liên tục trên cùng 1 thiết bị thật).
  - Độ chính xác vị trí tuyệt đối (chưa có Ground Truth đo ngoài thực địa).
  - Dự đoán thời gian về nhà trên dữ liệu thật.

### 4. Ảnh chụp màn hình nghiệm thu (Desktop & iPhone)
- Desktop Dashboard: [audit_desktop_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_desktop_dashboard.png)
- Desktop Map & Activity: [audit_desktop_map.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_desktop_map.png)
- Desktop Route History: [audit_desktop_history.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_desktop_history.png)
- Desktop Smart Routine: [audit_desktop_routine.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_desktop_routine.png)
- iPhone Dashboard (`390x844`, phát hiện lỗi tràn ngang L1): [audit_iphone_dashboard.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_iphone_dashboard.png)
- iPhone Map / History / Routine: [audit_iphone_map.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_iphone_map.png), [audit_iphone_history.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_iphone_history.png), [audit_iphone_routine.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/audit_iphone_routine.png)

---

## E. ĐỀ XUẤT THỨ TỰ ƯU TIÊN XỬ LÝ

1. **Ưu tiên 1 (Sửa lỗi logic hiện có — nhanh, tác động cao)**:
   - Sửa **H2** (`home_exits_count` có fallback từ tọa độ khi không có `geofence_events`) và **M1** (`LocationDistribution` nhận cả `SavedPlace(HOME)`).
   - Thống nhất hiển thị quãng đường giữa `/history` và `/map` (**H3**) và bổ sung `active_days_count` cho báo cáo tuần (**M2**).
   - Sửa nhãn mâu thuẫn & lỗi tràn ngang iPhone trên `/dashboard` (**M3, L1, L2**).
2. **Ưu tiên 2 (Hoàn thiện Trip Management — H1)**:
   - Xây dựng thực thể **`Trip`** (`trips` table + `TripService`) gom tự động từng chuyến đi (*Rời nhà → các chặng di chuyển → các điểm dừng → Địa điểm đến → Về nhà*), cho phép xem danh sách chuyến đi trong ngày và bấm xem chi tiết từng chuyến trên bản đồ.
3. **Ưu tiên 3 (Nâng cấp Daily Report & Return Time Prediction — H4)**:
   - Bổ sung vào Báo cáo ngày: *Giờ rời nhà / về nhà từng chuyến, Tổng số chuyến đi, Tóm tắt bất thường trong ngày* và nút xuất báo cáo.
   - Nếu có yêu cầu nghiệp vụ, triển khai mô hình **Dự đoán thời gian về nhà (Return Time ETA)** dựa trên vị trí hiện tại, tuyến quen thuộc đang đi và thời lượng dừng trung bình tại điểm đến (chỉ kích hoạt khi hồ sơ `ACTIVE` và đủ độ tin cậy).

---

## F. KẾT LUẬN

Hệ thống **Elderly Care GPS Tracking Module** hiện đã xây dựng **rất vững phần nền tảng kỹ thuật** (thu GPS thật + Offline Queue, lọc nhiễu & bám đường OSM, Stay Point, Activity Recognition, Geofencing, Smart Routine Phương án B, Routine Testing Lab và giao diện bản đồ Google Maps 2D/3D; 48/48 Backend tests & 17/17 Frontend tests PASS; 0 lỗi console/network).

Tuy nhiên, đối chiếu trực tiếp với mục tiêu **"theo dõi trọn vẹn từng chuyến đi từ lúc rời nhà đến khi trở về, lưu lịch sử đường đi và tạo báo cáo hoạt động hằng ngày"**:
- **Đã đáp ứng tốt (~80%)**: Lịch sử đường đi (Route History), Điểm dừng (Stay Point), Map Matching, và khung Báo cáo hoạt động ngày/tuần (Daily/Weekly Activity).
- **Cần hoàn thiện thêm (~20%)** trước khi nghiệm thu trọn vẹn:
  1. Đóng gói thực thể **Chuyến đi (Trip Management)** thực thụ thay vì tách rời thành các `ActivitySession`.
  2. Khắc phục 3 lỗi logic thống kê (**H2** `home_exits_count`, **H3** lệch quãng đường giữa `/history` & `/map`, **M1/M2** `at_home_sec` & trung bình tuần).
  3. Xác định rõ **Dự đoán thời gian về nhà (ETA)** là hạng mục **chưa triển khai** (hiện mới có học giờ về trung bình lịch sử & cảnh báo về muộn).
