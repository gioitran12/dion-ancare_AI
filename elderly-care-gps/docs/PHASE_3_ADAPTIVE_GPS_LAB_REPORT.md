# BÁO CÁO PHASE 3 – ADAPTIVE GPS & ENERGY OPTIMIZATION LAB

**Dự án**: Elderly Care – GPS Tracking Module  
**Ngày hoàn thành**: 14/12/2026  
**Mục tiêu**: Xây dựng phòng thí nghiệm độc lập **`/adaptive-lab`** chạy trực tiếp trên trình duyệt (tối ưu cho **iPhone Safari HTTPS**) để nghiên cứu và so sánh 3 cơ chế lấy mẫu GPS (**Continuous GPS**, **Fixed Sampling**, **Adaptive Sampling**) theo trạng thái di chuyển, đánh giá mức tiêu thụ pin thực tế (nhập thủ công) và chất lượng định vị mà không làm ảnh hưởng hệ thống GPS production.

---

## 1. Tổng quan Chức năng

- **Phòng thí nghiệm độc lập `/adaptive-lab`**: Không thay thế Dashboard (`/dashboard`), Lịch sử (`/history`) hay Phòng thí nghiệm lọc nhiễu (`/analysis`), và **không đưa dữ liệu thử nghiệm vào luồng giám sát người cao tuổi**.
- **3 phương pháp thu thập GPS loại trừ lẫn nhau** (chỉ chạy 1 phương pháp tại một thời điểm để tránh nhiễu kết quả đo pin):
  1. **Phương pháp A — Continuous GPS**: `navigator.geolocation.watchPosition({ enableHighAccuracy: true, maximumAge: 0 })` làm đối chứng.
  2. **Phương pháp B — Fixed Sampling**: `navigator.geolocation.getCurrentPosition()` theo chu kỳ cố định tùy chọn (`3s`, `5s`, `10s`, `15s`, `30s`), bảo đảm không chồng lấn request.
  3. **Phương pháp C — Adaptive Sampling**: Kết hợp `ActivityDetector` + `AdaptiveSamplingEngine` tự động điều chỉnh chu kỳ theo trạng thái di chuyển (`STATIONARY: 30s`, `WALKING: 10s`, `MOVING_FAST: 5s`, `UNKNOWN: 10s`), có thể tùy chỉnh toàn bộ ngưỡng và chu kỳ.

---

## 2. Kiến trúc Triển khai & Cách ly Dữ liệu

```text
iPhone Safari / Desktop Browser (/adaptive-lab)
  ├── ActivityDetector (activityDetector.ts)
  │     └── Multi-sample window + Hysteresis (3 mẫu liên tiếp) + Accuracy Guard
  ├── AdaptiveSamplingEngine (samplingEngine.ts)
  │     └── Single active method (Continuous / Fixed / Adaptive), no overlapping requests
  ├── Isolated IndexedDB Storage (labStorage.ts -> DB: elderly_care_adaptive_lab_v1)
  │     └── Completely isolated from Backend SQLite location_records & production OfflineQueue
  └── AdaptiveLabPage.tsx
        ├── Control Panel + Manual Battery/Environment Form
        ├── Live GPS Monitoring + 10 KPI Cards
        ├── Reused 2D/3D MapLibre GpsMap
        ├── 6 Recharts Charts (Accuracy, Interval, Speed, Activity, Battery, Samples)
        └── Multi-Session Comparison Table + CSV/JSON Export
```

- **Lý do chọn IndexedDB riêng cho Phase 3**: Cho phép iPhone Safari chạy thử nghiệm ngoài trời trên 4G hoặc hoàn toàn offline (ngoài mạng LAN laptop) mà không mất một điểm dữ liệu nào, đồng thời **đảm bảo 100% không ghi nhầm dữ liệu thử nghiệm vào bảng `location_records` của hệ thống giám sát người cao tuổi**.

---

## 3. Công nghệ Sử dụng

- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, Recharts (6 biểu đồ), MapLibre GL JS + OpenFreeMap (tái sử dụng `GpsMap.tsx`), HTML5 Geolocation API, IndexedDB API.
- **Kiểm thử**: Vitest + Testing Library (`frontend/src/tests/adaptiveLab.test.ts`), Pytest (`backend/tests/`), Playwright Chrome Desktop & iPhone viewport.
- **Chi phí**: **100% miễn phí & mã nguồn mở**, không yêu cầu mua thêm thiết bị phần cứng.

---

## 4. Các Thuật toán Đã Xây dựng

### 4.1. Activity Detection (`frontend/src/services/adaptive/activityDetector.ts`)
- **Đầu vào**: `latitude`, `longitude`, `accuracy_m`, `speed_mps`, `heading_deg`, `timestamp`, khoảng cách Haversine và khoảng thời gian `dt`.
- **Quy tắc an toàn & độ tin cậy**:
  - Không bao giờ phân loại từ 1 điểm đơn lẻ (yêu cầu tối thiểu 2 mẫu liên tiếp trong cửa sổ trượt tối đa 5 mẫu).
  - Nếu `accuracy_m > minConfidenceAccuracyM` (mặc định `50 m`) → chuyển về `UNKNOWN`.
  - **Không coi `speed_mps === null` là đứng yên**: tự tính tốc độ suy ra (`derived_speed_mps = Haversine / dt`) và gắn nhãn rõ `speed_source = 'derived'`.
  - **Hysteresis**: yêu cầu `confirmationSamples` (mặc định `3`) mẫu liên tiếp cùng một trạng thái ứng viên mới xác nhận chuyển trạng thái, loại bỏ hiện tượng nhảy trạng thái liên tục do nhiễu GPS.
  - Không suy luận loại phương tiện cụ thể (chỉ phân loại `STATIONARY`, `WALKING`, `MOVING_FAST`, `UNKNOWN`).

### 4.2. Adaptive Sampling Engine (`frontend/src/services/adaptive/samplingEngine.ts`)
- Quản lý vòng đời đầy đủ: `start()`, `pause()`, `resume()`, `stop()`, `reset()`, `dispose()`.
- **Cam kết kỹ thuật**:
  - Luôn gọi `clearWatch` và `clearTimeout` trước khi khởi động phương pháp mới hoặc khi rời trang (`useEffect` cleanup).
  - Cờ `inFlight` ngăn tuyệt đối việc gửi nhiều `getCurrentPosition()` chồng lấn khi GPS phản hồi chậm.
  - Tự dừng sạch khi người dùng từ chối quyền vị trí (`code === 1`), và ghi nhận `timeout_count` rồi tự thử lại ở chu kỳ kế tiếp khi gặp Timeout (`code === 3`).
  - Ghi log chi tiết mọi lần chuyển trạng thái (`ActivityTransitionEvent`) và đổi chu kỳ (`SamplingPeriodChangeEvent`) kèm lý do bằng tiếng Việt.

### 4.3. Battery Monitoring thủ công (`labStorage.ts` & `AdaptiveLabPage.tsx`)
- Công thức:
  - `Battery Consumption (%) = Battery Start - Battery End`
  - `Battery Consumption Per Hour (%/h) = Battery Consumption / Duration (hours)` *(chỉ tính khi thời lượng ≥ 30 giây)*
- Ghi nhận đầy đủ biến kiểm soát: `iphoneModel`, `iosVersion`, `networkType` (`wifi/4g/5g/offline`), `brightnessPct`, `lowPowerMode`, `environment` (`indoor/outdoor/mixed`).
- **Không giả lập mức pin**; hiển thị `N/A` khi chưa nhập đủ pin đầu/cuối.

---

## 5. Trang Giao diện Mới & 6. API Mới

- **Trang mới**: `/adaptive-lab` (`AdaptiveLabPage.tsx`) — đã thêm mục **`Adaptive GPS Lab`** vào thanh điều hướng bên trái (`AppLayout.tsx`) và route trong `App.tsx`.
- **API Backend mới**: Không cần bổ sung API ghi vào SQLite vì toàn bộ phiên thử nghiệm Phase 3 được thiết kế lưu trữ cô lập 100% tại IndexedDB phía trình duyệt, bảo toàn tuyệt đối bảng `location_records` production và cho phép chạy ngoài trời không cần kết nối LAN về laptop.

---

## 7. Cấu trúc Dữ liệu Lưu trữ (`AdaptiveLabSession`)

Mỗi phiên trong IndexedDB (`elderly_care_adaptive_lab_v1` / `lab_sessions`) lưu đầy đủ các trường:
`session_id`, `name`, `method`, `start_time`, `end_time`, `device_info`, `battery_start`, `battery_end`, `network_type`, `sampling_config`, `location_records`, `activity_states`, `sampling_intervals`, `errors`, `summary`.
Hỗ trợ đầy đủ: **Xuất CSV**, **Xuất JSON**, **Xem lại phiên trên bản đồ & biểu đồ**, **So sánh đa phiên**, **Xóa phiên có hộp thoại xác nhận**.

---

## 8. Các File Đã Tạo mới và Chỉnh sửa

- **Tạo mới**:
  - `frontend/src/types/adaptiveLab.ts`
  - `frontend/src/services/adaptive/activityDetector.ts`
  - `frontend/src/services/adaptive/samplingEngine.ts`
  - `frontend/src/services/adaptive/labStorage.ts`
  - `frontend/src/pages/AdaptiveLabPage.tsx`
  - `frontend/src/tests/adaptiveLab.test.ts`
  - `docs/PHASE_3_ADAPTIVE_GPS_LAB_REPORT.md`
  - `docs/phase3_adaptive_lab_desktop.png`, `docs/phase3_adaptive_lab_iphone.png`
- **Chỉnh sửa**:
  - `frontend/src/App.tsx` (thêm route `/adaptive-lab`)
  - `frontend/src/layouts/AppLayout.tsx` (thêm mục điều hướng `Adaptive GPS Lab`)

---

## 9. Kết quả Kiểm thử

| Hạng mục kiểm thử | Kết quả | Chi tiết |
|---|---|---|
| **Backend `pytest -v`** | **23 / 23 PASS** | Toàn bộ hệ thống Phase 1, 2, 2.3, 2.4 hoạt động nguyên vẹn |
| **Frontend `vitest` (tổng cộng)** | **16 / 16 PASS** | 9 test cũ + **7 test mới Phase 3** (`adaptiveLab.test.ts`: hysteresis, UNKNOWN khi accuracy > 50m, `speed=null` dùng derived speed, không tạo watcher trùng, không request chồng lấn, xử lý timeout & từ chối quyền, cô lập 0 request tới Backend, tính pin đúng & `null` khi thiếu) |
| **TypeScript & Production Build** | **PASS (0 lỗi)** | `tsc -b && vite build` thành công |
| **Chrome HTTPS Desktop & iPhone** | **0 Console Error, 0 Page Error** | Đã kiểm tra trực tiếp `/adaptive-lab` trên Desktop (`1366×860`) và iPhone (`390×844`) |
| **Thực nghiệm đo pin thật trên iPhone ngoài trời** | **Chưa đo thực tế** | Chờ người dùng chạy 3 kịch bản trên iPhone thật theo Mục 11 dưới đây (không tự tạo số liệu giả) |

---

## 10. Những Hạn chế của Web Geolocation trên iOS Safari

1. **Không điều khiển trực tiếp phần cứng GNSS**: Adaptive Sampling trên Web chỉ giãn khoảng thời gian gọi `getCurrentPosition()`; iOS có thể vẫn giữ chip GNSS hoạt động thêm vài giây (warm-up/tail power) sau mỗi lần gọi.
2. **Không bảo đảm chạy nền khi khóa màn hình hoặc chuyển ứng dụng**: Safari iOS tạm dừng timer JS và ngừng phát sự kiện GPS khi tắt màn hình.
3. **Không có Battery Status API trên iOS Safari**: Phải ghi nhận phần trăm pin thủ công trước và sau thử nghiệm; con số thu được phản ánh mức tiêu thụ của **toàn thiết bị** (màn hình + 4G/Wi-Fi + trình duyệt + GNSS).
4. **Chu kỳ `watchPosition()` do iOS quyết định**: Không bảo đảm chu kỳ cố định 1 giây.

---

## 11. Hướng dẫn Thử nghiệm GPS thật trên iPhone Safari

1. Mở **`https://<IP-LAN-Laptop>:5173/adaptive-lab`** trên Safari iPhone (cùng Wi-Fi và đã tin cậy chứng chỉ `mkcert`; sau khi tải trang xong có thể ra ngoài trời dùng 4G hoặc offline vì Adaptive Lab lưu cục bộ vào IndexedDB!).
2. Nhập thông tin thiết bị (Model iPhone, iOS, Wi-Fi/4G, độ sáng 50%, tắt Low Power Mode) và **Pin trước (%)**.
3. Chạy lần lượt **riêng từng phương pháp** (không chạy đồng thời), giữ màn hình sáng trong suốt thời gian đo:
   - **Kịch bản 1 — Đứng yên (5–10 phút)**: Đặt iPhone cố định → chạy A (Continuous), lưu phiên → chạy B (Fixed 5s), lưu phiên → chạy C (Adaptive), lưu phiên.
   - **Kịch bản 2 — Đi bộ (10–15 phút)**: Đi bộ cùng 1 tuyến đường cho cả 3 phương pháp → kiểm tra nhận diện `WALKING (10s)` và hình dạng hành trình.
   - **Kịch bản 3 — Di chuyển phương tiện (10–15 phút)**: Di chuyển cùng 1 tuyến đường cho cả 3 phương pháp → kiểm tra nhận diện `MOVING_FAST (5s)`.
4. Sau mỗi phiên, nhập **Pin sau (%)**, bấm **`Kết thúc & Lưu phiên`** (hoặc **`Lưu lại pin`**), rồi tích chọn 3 phiên trong bảng **So sánh thực nghiệm** và xuất file **CSV/JSON**.

---

## 12. Kết quả Thực nghiệm Hiện tại

- **Chưa có số liệu đo pin thực tế trên iPhone** (tuyệt đối không tự tạo số liệu pin giả hay tuyên bố % tiết kiệm pin trước khi đo thực tế). Toàn bộ công cụ đo, tính toán, so sánh đa phiên và biểu đồ đã sẵn sàng để bạn tiến hành đo đạc thực tế trên iPhone.

---

## 13. Đề xuất Phát triển Native GPS trong Giai đoạn Tiếp theo

Sau khi thu thập đủ số liệu thực nghiệm từ `/adaptive-lab` trên iPhone, giai đoạn Native App (Swift `CoreLocation` cho iOS / Kotlin `FusedLocationProviderClient` cho Android) sẽ giải quyết triệt để các giới hạn của Web:
- **Background Location Updates** ổn định ngay cả khi khóa màn hình (`allowsBackgroundLocationUpdates = true`, `pausesLocationUpdatesAutomatically`).
- **Cảm biến phần cứng tiêu thụ siêu thấp (`CMMotionActivityManager` / Android Activity Recognition API)** kết hợp gia tốc kế để phát hiện `STATIONARY / WALKING / AUTOMOTIVE` **mà không cần bật chip GNSS liên tục**.
- **Significant-Change Location Service** và **Geofencing phần cứng** khi người cao tuổi ở yên trong nhà, giúp tối ưu pin thực sự ở tầng hệ điều hành.
