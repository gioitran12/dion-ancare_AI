# BÁO CÁO KIỂM TRA VÀ ĐÁNH GIÁ TOÀN DIỆN DỰ ÁN — ELDERLY CARE GPS TRACKING MODULE

> **Ngày kiểm tra**: 2026-12-09  
> **Phạm vi kiểm tra**: Kiểm tra trực tiếp mã nguồn, cơ sở dữ liệu SQLite (read-only), API trực tiếp, giao diện HTTPS trên Chrome và toàn bộ bộ kiểm thử tự động tại thư mục `elderly-care-gps/`.  
> **Nguyên tắc**: Không sửa mã nguồn, không tạo chức năng mới, không xóa/sửa dữ liệu GPS gốc, không công khai tọa độ cá nhân/token/mật khẩu/khóa bí mật.

---

## 1. Tổng quan dự án hiện tại

- **Mục tiêu dự án**: Xây dựng module định vị GPS độc lập, theo kiến trúc **API-first** và **Device-agnostic**, phục vụ hệ thống chăm sóc người cao tuổi thông minh (giai đoạn đầu lấy tọa độ từ trình duyệt smartphone, sẵn sàng mở rộng cho Mobile App native, Smartwatch, GPS Tracker IoT và tích hợp vào ứng dụng tổng thể cùng Camera Module).
- **Phạm vi hiện tại**: Hoàn thành **Phase 1 (Web GPS Tracking MVP)**, **Phase 2 (GPS Accuracy Optimization & Analysis Lab)** và **Phase 2.1 (Algorithm Validation & Optimization)**. Chưa triển khai Mobile App native, MapLibre, Geofencing, SOS hay AI phân tích hành vi dài hạn.
- **Kiến trúc tổng thể**: **Modular Monolith** cho Backend (FastAPI + SQLAlchemy + WebSocket Manager trong bộ nhớ) và **SPA** cho Frontend (React + TypeScript + Vite + Leaflet/OSM). Toàn bộ nghiệp vụ GPS nằm ở Backend; Frontend chỉ thu thập, hiển thị và tương tác.
- **Luồng dữ liệu thực tế**:
  ```text
  Smartphone Browser (HTML5 Geolocation) / Simulation Provider
    → BrowserLocationProvider / SimulationLocationProvider
    → Offline Queue (IndexedDB khi mất mạng)
    → HTTPS Vite Proxy (/api, /ws -> wss)
    → FastAPI REST API (/api/v1/gps/locations | /batch)
    → Auth (JWT / Scoped Device Token) & Device Permission Check
    → Validation → Accuracy Assessment → Speed-based Outlier Detection
    → SQLite Database (WAL + Foreign Keys, SQLAlchemy ORM + Alembic)
    → WebSocket Manager (/ws/v1/gps/{device_id}) & History/Summary/Analysis Services
    → Caregiver Dashboard (/dashboard), History (/history), Analysis Lab (/analysis)
  ```
- **Cấu trúc thư mục chính**:
  - `backend/app/`: `api/v1/` (7 router), `core/` (config, security, rate_limit), `database/`, `models/`, `schemas/`, `repositories/`, `services/` (auth, validation, gps_processing, location, device_status, analysis, `filters/`), `adapters/`, `utils/` (`geo.py`, `enu.py`, `time_utils.py`), `websocket/`.
  - `backend/migrations/`: Alembic (`0001_initial_schema.py`).
  - `backend/tests/`: 4 file test (`test_unit_gps.py`, `test_integration_api.py`, `test_security.py`, `test_phase2_filters.py`).
  - `frontend/src/`: `pages/` (8 trang), `components/` (`GpsMap`, `ConfirmModal`, `ToastContainer`), `layouts/`, `providers/` (`AuthContext`, `BrowserLocationProvider`, `SimulationLocationProvider`), `services/` (`api.ts`, `offlineQueue.ts`, `wsClient.ts`), `types/`, `utils/`, `tests/`.
  - `scripts/`: `setup.ps1`, `start-dev.ps1`, `setup-https.ps1`, `start-https.ps1`, `analyze_real_gps.py`, `benchmark_phase2_real_data.py`, `validate_phase2_1.py`.
  - `docs/`: 11 tài liệu kỹ thuật + `openapi.json`.
  - `backups/` & `research/`: bản sao lưu SQLite, CSV dữ liệu thật, JSON thực nghiệm và 5 biểu đồ SVG.
- **Khả năng hoạt động độc lập & tích hợp**: Backend hoàn toàn độc lập với React, Browser Geolocation và OpenStreetMap. Ứng dụng chính có thể tích hợp qua **25 REST API operations + 1 WebSocket endpoint** (chuẩn hóa tại `docs/openapi.json` và `docs/API_INTEGRATION.md`) và ánh xạ người cao tuổi qua `devices.external_device_id`.

---

## 2. Thống kê toàn bộ công nghệ đang sử dụng thực tế

| Phân loại | Công nghệ & Phiên bản | Chức năng | Vị trí trong mã nguồn | Ưu điểm / Hạn chế | Chi phí | Tình trạng |
|---|---|---|---|---|---|---|
| **Thu thập GPS** | HTML5 Geolocation API (`getCurrentPosition`, `watchPosition`, `clearWatch`) | Lấy tọa độ WGS84 từ trình duyệt smartphone/laptop | `frontend/src/providers/BrowserLocationProvider.ts` | Miễn phí, không cần cài app / Bị dừng khi khóa màn hình, chu kỳ không đều, cần HTTPS | Miễn phí (chuẩn Web) | **Đã triển khai thực tế** |
| **Bản đồ & Trực quan** | Leaflet `1.9.4`, React Leaflet `4.2.1`, OpenStreetMap Standard Tiles | Bản đồ tương tác, marker, vòng sai số, polyline đa đoạn | `frontend/src/components/GpsMap.tsx`, `AnalysisLabPage.tsx`, `utils/mapConfig.ts` | Miễn phí, mã nguồn mở / OSM public tile chỉ phù hợp demo nhỏ, không bulk download | Miễn phí / OSM policy | **Đã triển khai thực tế** |
| **Biểu đồ** | Recharts `2.15.0` & SVG thuần Python | Biểu đồ sai số, `dt`, tốc độ, dịch chuyển và biểu đồ nghiên cứu | `HistoryPage.tsx`, `AnalysisLabPage.tsx`, `scripts/analyze_real_gps.py` | Tích hợp React nhanh / Bundle JS lớn (~887 kB chưa code-split) | Miễn phí / OSS | **Đã triển khai thực tế** |
| **Frontend** | React `18.3.1`, TypeScript `5.6.3`, Vite `6.0.3`, Tailwind CSS `3.4.16`, React Router `6.28.0`, Lucide React `0.468.0` | SPA 8 routes, UI responsive Healthcare Technology, HTTPS proxy | `frontend/package.json`, `frontend/vite.config.ts`, `frontend/src/` | Nhanh, an toàn kiểu, proxy cùng origin / Chưa code-split chunk | Miễn phí / OSS | **Đã triển khai thực tế** |
| **Backend** | Python `3.11.9`, FastAPI `0.115.6`, Uvicorn `0.34.0`, Pydantic `2.10.4`, pydantic-settings `2.7.1` | REST API, OpenAPI/Swagger, validation, WebSocket | `backend/requirements.txt`, `backend/app/main.py`, `api/v1/` | Hiệu năng tốt, auto Swagger, dễ tách module / Đang chạy 1 process | Miễn phí / OSS | **Đã triển khai thực tế** |
| **Database** | SQLite (WAL + Foreign Keys), SQLAlchemy `2.0.36`, Alembic `1.14.0` | Lưu trữ 6 bảng, migration chuẩn bị chuyển PostgreSQL | `backend/app/database/session.py`, `models/models.py`, `migrations/` | Không cần cài DB server, chạy ngay trên laptop / Không phù hợp ghi đồng thời quy mô lớn | Miễn phí / OSS | **Đã triển khai thực tế** |
| **REST & WebSocket** | HTTP/1.1 REST JSON, WebSocket `websockets 14.1` + `ConnectionManager` in-memory | Ingestion, lịch sử, phân tích, đẩy vị trí thời gian thực | `backend/app/websocket/manager.py`, `api/v1/ws.py`, `frontend/src/services/wsClient.ts` | Độ trễ thấp (10–45 ms), auto-reconnect / In-memory chỉ chạy 1 instance Backend | Miễn phí / OSS | **Đã triển khai thực tế** |
| **Xử lý GPS & Lọc nhiễu** | Haversine (`geo.py`), ENU Tangent-Plane (`enu.py`), Accuracy Classifier, Speed Outlier, Causal MA & Median (có `max_window_sec`), Standard & Adaptive-R 2D Kalman (Joseph-form), DriftGuard | Tính quãng đường, phát hiện điểm nhảy, so sánh lọc nhiễu trên hệ ENU mét | `backend/app/utils/`, `backend/app/services/filters/` | Thuần Python không phụ thuộc nặng, ổn định số học / Chưa bật mặc định cho realtime, chưa có Ground Truth thực địa | Miễn phí / Tự viết | **Đã triển khai thực tế** |
| **Tối ưu năng lượng** | Throttle `minIntervalMs = 4000ms` ở client, Heartbeat 30s, Batch Sync | Giảm tần suất gửi HTTP request mạng | `BrowserLocationProvider.ts`, `TrackerPage.tsx` | Giảm request mạng / **Chưa tối ưu mức tiêu thụ chip GNSS** (vẫn bật `enableHighAccuracy: true`) | Miễn phí | **Triển khai một phần** |
| **Bảo mật & Phân quyền** | PyJWT `2.10.1`, bcrypt `4.2.1`, Scoped Device Token, Single-use WS Ticket (30s), Pairing Code 6 ký tự (SHA-256), CORS, Rate Limiter in-memory, `mkcert v1.4.4` HTTPS/WSS | Xác thực, phân quyền theo thiết bị, mã hóa LAN HTTPS/WSS | `backend/app/core/security.py`, `rate_limit.py`, `services/auth_service.py`, `scripts/setup-https.ps1` | Không đưa JWT lên URL WS, thu hồi token tức thì / Token blacklist & rate limiter in-memory; chứng chỉ tự ký cục bộ | Miễn phí / OSS | **Đã triển khai thực tế (mức Demo)** |
| **Offline & Đồng bộ** | IndexedDB (`elderly_care_gps_offline_db`) + Batch API + Idempotency `event_id` | Lưu đệm tối đa 500 điểm / 24h khi mất mạng, đồng bộ batch chống trùng | `frontend/src/services/offlineQueue.ts`, `api/v1/locations.py` | Đã chứng minh thực tế đồng bộ 83 điểm offline / Phụ thuộc origin URL, không chạy nền khi đóng trình duyệt | Miễn phí (chuẩn Web) | **Đã triển khai thực tế** |
| **Kiểm thử** | Pytest `8.3.4`, httpx `0.28.1`, Vitest `2.1.8`, React Testing Library `16.1.0`, Playwright `1.49.1` (Chrome) | Unit, Integration, Security, Synthetic Ground Truth, Live E2E | `backend/tests/`, `frontend/src/tests/`, `frontend/e2e/` | DB test tách biệt, chạy nhanh (~10–20s) | Miễn phí / OSS | **Đã triển khai thực tế** |
| **Triển khai** | PowerShell scripts (`setup.ps1`, `start-dev.ps1`, `setup-https.ps1`, `start-https.ps1`), Localhost/LAN | Thiết lập & khởi động nhanh trên Windows | `scripts/` | 1 lệnh khởi động / Chưa có Docker/production deployment | Miễn phí | **Đã triển khai thực tế (Local)** |
| **Tích hợp thiết bị khác** | Schema `source_type` hỗ trợ `android_native`, `ios_native`, `smartwatch`, `gps_tracker`, `external_device_id` | Chuẩn bị hợp đồng dữ liệu & ánh xạ thiết bị | `schemas/device.py`, `schemas/location.py`, `models/models.py` | Sẵn sàng về API contract / **Chưa có adapter/app native thực tế** | Miễn phí | **Mới là nền tảng / định hướng** |

---

## 3. Danh mục đầy đủ các chức năng hiện có

| Nhóm | Chức năng | Mô tả | Trang / API liên quan | Trạng thái | Bằng chứng kiểm thử | Hạn chế |
|---|---|---|---|---|---|---|
| **Thu thập GPS** | Thu thập GPS thật (Browser) | `watchPosition` + `getCurrentPosition`, bật `enableHighAccuracy`, hiển thị Lat/Lon/Acc/Speed/Heading/Altitude, đồng ý chủ động | `/tracker`, `POST /api/v1/gps/locations` | **Hoàn thành và đã kiểm thử thành công** | 102 điểm thật trên iPhone (08/12/2026) + Vitest | Dừng khi khóa màn hình; thiếu `speed` (40%) & `heading` (45%) |
| **Thu thập GPS** | Xử lý lỗi định vị & quyền | Xử lý `PERMISSION_DENIED`, `TIMEOUT`, `POSITION_UNAVAILABLE`, `INSECURE_CONTEXT`, `UNSUPPORTED`, thu hồi quyền | `/tracker`, `BrowserLocationProvider.ts` | **Hoàn thành và đã kiểm thử thành công** | Vitest (`PERMISSION_DENIED`, `TIMEOUT`, `clearWatch`) | Chưa kiểm thử hết mọi dòng máy Android cũ |
| **Theo dõi Realtime** | Bản đồ OSM, Marker, Vòng sai số, Polyline | Leaflet + OSM, popup thông tin, bật/tắt vòng sai số & lịch sử, auto-follow, recenter, không tạo marker giả khi rỗng | `/dashboard`, `GpsMap.tsx` | **Hoàn thành và đã kiểm thử thành công** | Vitest + Playwright E2E + thực tế 102 điểm | Phụ thuộc OSM public tile (có banner báo lỗi khi mất tile) |
| **Theo dõi Realtime** | WebSocket WSS & Tự động reconnect | Ticket ngắn hạn 30s, exponential backoff (1s–30s), REST resync khi reconnect, cập nhật trạng thái thiết bị | `/dashboard`, `WS /ws/v1/gps/{device_id}`, `POST /api/v1/auth/ws-ticket` | **Hoàn thành và đã kiểm thử thành công** | Pytest WS test + Live WSS handshake + E2E | In-memory chỉ hỗ trợ 1 process Backend |
| **Lịch sử & Thống kê** | Lịch sử phân trang, lọc thời gian, biểu đồ, xuất CSV | Lọc theo thiết bị/ngày/giờ, chuyển `raw`/`filtered`, biểu đồ Recharts, thống kê quãng đường & sai số, xuất CSV UTF-8 | `/history`, `GET .../locations/history`, `summary`, `export` | **Hoàn thành và đã kiểm thử thành công** | Pytest + Playwright E2E + Live audit | Không tự động vẽ quá 200 điểm trên 1 trang |
| **Xử lý GPS** | Validation, Accuracy, Speed Outlier, Haversine, Gap Segmentation | Kiểm tra NaN/Inf/biên tọa độ/timestamp, phân 6 mức accuracy, outlier > 45 m/s có bù sai số, tách đoạn theo gap | `validation_service.py`, `gps_processing_service.py`, `geo.py` | **Hoàn thành và đã kiểm thử thành công** | 11/11 Pytest Phase 1 | Chưa có Ground Truth đo sai số tuyệt đối |
| **Xử lý GPS** | ENU, Causal MA/Median (giới hạn thời gian), Std & Adaptive-R 2D Kalman, DriftGuard | 6 bộ lọc + 1 tùy chọn chống drift đứng yên qua `LocationFilterInterface`, Joseph-form PSD | `utils/enu.py`, `services/filters/` | **Hoàn thành và đã kiểm thử thành công** | 7/7 Pytest Phase 2/2.1 + 9 kịch bản GT tổng hợp | Chưa bật mặc định cho realtime; cần tinh chỉnh thêm khi có GT thật |
| **GPS Analysis Lab** | So sánh đa thuật toán, chỉnh tham số, biểu đồ & xuất CSV/JSON | Bản đồ Leaflet chồng lớp, bật/tắt từng đường, hiển thị gap >30s & outlier, bảng định lượng (tách gap ẩn), 4 biểu đồ | `/analysis`, `POST /api/v1/gps/analysis/compare`, `export` | **Hoàn thành và đã kiểm thử thành công** | Pytest + Live Chrome E2E trên 102 điểm thật | Chưa có chế độ nạp file Ground Truth bên ngoài để tính RMSE trực tiếp trên UI |
| **Thiết bị & Bảo mật** | Quản lý thiết bị, Ghép nối mã 6 ký tự, Phân quyền, Thu hồi | Tách thiết bị thật/mô phỏng, tạo/sửa/xóa, ánh xạ `external_device_id`, cấp quyền user, device token, thu hồi tức thì | `/devices`, `/api/v1/gps/devices/*` | **Hoàn thành và đã kiểm thử thành công** | Pytest Security (401/403/revoke) + Live Chrome | Chưa tích hợp OAuth2/SSO của ứng dụng chính |
| **Offline & Đồng bộ** | Hàng đợi IndexedDB, Batch Sync, Chống trùng, Xử lý sai thứ tự | Lưu đệm tối đa 500 điểm/24h, đồng bộ batch theo thứ tự thời gian, idempotency `event_id`, không ghi đè vị trí mới hơn | `/tracker`, `offlineQueue.ts`, `POST /api/v1/gps/locations/batch` | **Hoàn thành và đã kiểm thử thành công** | Pytest + E2E + Thực tế đồng bộ 83 điểm offline | IndexedDB gắn chặt với origin IP; không đồng bộ nền khi đóng trình duyệt |
| **Mô phỏng & Kiểm thử** | Simulation Mode (Hà Nội có seed) & Synthetic Ground Truth | Đứng yên/đi bộ/xe, nhiễu Gaussian, tiêm outlier, gửi trùng, trễ thứ tự, giả lập mất mạng; bộ 9 kịch bản GT tổng hợp | `/simulation`, `SimulationLocationProvider.ts`, `validate_phase2_1.py` | **Hoàn thành và đã kiểm thử thành công** | Vitest + Playwright E2E + Pytest | Chỉ dùng cho kiểm thử, tách biệt hoàn toàn dữ liệu thật |
| **Cấu hình** | Cài đặt Map Provider & Health/Swagger | Tùy chỉnh URL/Attribution OSM, kiểm tra Health, liên kết Swagger/OpenAPI | `/settings`, `GET /api/v1/gps/health` | **Hoàn thành và đã kiểm thử thành công** | Live audit 8 routes | Lưu cấu hình Map trên `localStorage` cục bộ |

---

## 4. Tổng hợp các cải thiện và sửa chữa qua từng giai đoạn

> *Lưu ý lịch sử thay đổi*: Thư mục `elderly-care-gps/` chưa được commit thành lịch sử Git riêng; các thay đổi dưới đây được tổng hợp dựa trên bằng chứng trực tiếp trong mã nguồn hiện hành, kết quả kiểm thử và các báo cáo đã xác minh trong phiên phát triển.

| Giai đoạn | Vấn đề ban đầu | Nguyên nhân | Cách khắc phục & File thay đổi | Kết quả & Bằng chứng | Hạn chế còn lại |
|---|---|---|---|---|---|
| **Phase 1** | `pytest` lỗi `ModuleNotFoundError: app`; `tsc -b` lỗi `import.meta.env` & import ảnh PNG Leaflet | Thiếu `pytest.ini` (`pythonpath=.`) và `src/vite-env.d.ts` | Thêm `backend/pytest.ini`, `frontend/src/vite-env.d.ts` | Pytest & `npm run build` PASS 0 lỗi | — |
| **Phase 1** | Polyline & thống kê trên `/dashboard` không tự kéo dài khi nhận WS hoặc sau batch sync | `LOCATION_UPDATED` chỉ nối `history`, không cập nhật `segments` và không tải lại lịch sử khi batch sync | Sửa `frontend/src/pages/DashboardPage.tsx` (tự nối `segments` & tải lại tối đa 500 điểm lịch sử + summary) | Đã xác minh hiển thị đủ cung đường `1.81 km` thật | Tải lại `history` khi nhận WS có thể tốn thêm 1 request nhẹ (~15 ms) |
| **Phase 1** | Giờ hiển thị trên UI lệch 7 tiếng (`11:27` thay vì `18:27`) | SQLite lưu `DateTime` trả chuỗi UTC không có hậu tố `Z`, JS hiểu nhầm giờ địa phương | Sửa `frontend/src/utils/format.ts` (chuẩn hóa hậu tố `Z` cho chuỗi ISO không có múi giờ) | Giờ hiển thị đúng `Asia/Ho_Chi_Minh` | Nên chuẩn hóa thêm serializer UTC có `Z` ở Backend Pydantic |
| **Phase 1** | Giao diện `/devices` chỉ hiện toast chung chung `"Không thể tạo thiết bị."` khi tab cũ `http://` gọi vào server HTTPS | `api.ts` không bọc lỗi mạng `fetch()` và bỏ qua lỗi mảng `422`; `DevicesPage.tsx` nuốt lỗi không phải `ApiError` | Sửa `frontend/src/services/api.ts`, `DevicesPage.tsx` (thêm khung lỗi cố định dưới form), `vite.config.ts` (`secure: false`) | Đã xác minh trên Chrome HTTPS tạo thiết bị `201 Created`, ghép nối & nhận WSS thành công | Không tự chuyển hướng từ tab `http://` cũ sang `https://` trên cùng cổng 5173 |
| **Phase 1** | Smartphone không gọi được Geolocation qua HTTP LAN | Trình duyệt chặn Geolocation ngoài Secure Context | Cài `mkcert v1.4.4`, viết `scripts/setup-https.ps1`, `start-https.ps1`, cấu hình HTTPS trong `vite.config.ts` | Kiểm chứng HTTPS + WSS + thu 102 điểm GPS thật trên iPhone | Chứng chỉ tự ký cục bộ cần cài `rootCA.crt` trên điện thoại |
| **Phase 2** | Phase 1 không giảm được GPS Drift đứng yên (`42.97 m`) và nhiễu nhỏ | Phase 1 chỉ lọc theo ngưỡng cứng `45 m/s` và `100 m` | Triển khai `utils/enu.py`, `filters/kalman_2d.py`, `filters/algorithms.py`, `api/v1/analysis.py`, `AnalysisLabPage.tsx` | 17/17 Pytest + Live E2E `/analysis` PASS | Chưa bật mặc định cho realtime; chưa có Ground Truth thực địa |
| **Phase 2.1** | Chênh lệch quãng đường `1,809.00 m` vs `1,405.26 m`; MA & Median giật lùi `219–251 m` khi `dt` không đều | Ngưỡng `300s` vs `120s` cho khoảng trống `132s` (`403.73 m`); cửa sổ MA/Median chỉ giới hạn theo số mẫu | Bổ sung `unobserved_gap_distance_m` (`analysis.py`, `analysis_service.py`, `AnalysisLabPage.tsx`) và `max_window_sec` (`base.py`, `algorithms.py`); chạy Ablation 7 phương pháp & 9 kịch bản GT | 18/18 Pytest PASS; MA/Median giảm độ giật từ `219–251 m` xuống `44–70 m` | MA/Median vẫn trễ `57 m` khi xe chạy `12 m/s` |

---

## 5. Đánh giá toàn bộ dữ liệu GPS thực tế trong Database

Kiểm tra trực tiếp file `backend/elderly_care_gps.db` ở chế độ **read-only** (`PRAGMA integrity_check = ok`, `journal_mode = wal`):
- **Tổng số bảng & bản ghi**: `users: 3`, `devices: 5` (`2` thiết bị thật: `Đường về trọ`, `Điện thoại 01`; `3` thiết bị mô phỏng), `tracking_sessions: 9`, `location_records: 111` (**`102` thật**, `9` mô phỏng).
- **Chuyến đi GPS thật duy nhất có dữ liệu (`Đường về trọ`, ngày 08/12/2026)**:
  - **Thời gian thu thập**: `18:06:07` → `18:27:01` (`Asia/Ho_Chi_Minh`, **20.90 phút** / `1,254.1 s`).
  - **Accuracy thiết bị báo cáo (`accuracy_m` — KHÔNG phải sai số vị trí thực tế)**: Mean **`17.71 m`**, Median **`4.81 m`**, P95 **`35.00 m`**, Min **`4.08 m`**, Max **`47.75 m`**, StdDev `14.91 m` (`53 EXCELLENT`, `9 GOOD`, `40 MEDIUM`, `0 POOR/VERY_POOR`).
  - **Sampling interval (`dt`)**: Mean `12.42 s`, Median `5.00 s`, Min `1.00 s`, Max **`132.00 s`**, P95 `62.99 s` (9 khoảng `> 30 s`, 1 khoảng `> 120 s`).
  - **Độ trễ truyền (`received - recorded`) & Tỷ lệ Online/Offline**:
    - Trực tuyến (`< 30 s`): **`19/102` (18.6%)**, Median **`1.92 s`**, Mean `4.28 s`.
    - Đồng bộ Offline IndexedDB (`≥ 30 s`): **`83/102` (81.4%)**, Median **`778.05 s`**, Max `1,009.97 s` (do gấp laptop trong balo khi di chuyển về trọ).
  - **GPS Drift đứng yên**: 5 cửa sổ đứng yên (31 điểm / `377.5 s`), bán kính drift max **`9.11 m`**, cộng dồn **`42.97 m`** quãng đường ảo.
  - **Bất thường, thiếu & trùng lặp**: `0` điểm nhảy `is_outlier`, `0` trùng `event_id`, `7` cặp bước tọa độ giống hệt nhau (`0 m`); thiếu `speed_mps`: `41/102` (40.2%), thiếu `heading_deg`: `46/102` (45.1%), thiếu `session_id`: `1/102`. *Không kết luận "không mất dữ liệu tuyệt đối"* vì phía thiết bị chưa ghi bộ đếm số callback `watchPosition` để đối chiếu.
  - **Xác minh chênh lệch `1,809.00 m` vs `1,405.26 m`**: Giữa bản ghi `#92` (`18:18:37`) và `#93` (`18:20:49`) có 1 khoảng trống `dt = 132.0 s` dài `403.73 m`. Phase 1 (`gap = 300 s`) cộng thẳng (`1,405.26 + 403.73 = 1,809.00 m`); Phase 2 (`gap = 120 s`) tách riêng thành `1,405.26 m` **quan sát được** + `403.73 m` **khoảng cách qua đoạn mất dữ liệu**.
  - **Tình trạng dữ liệu gốc**: Nguyên vẹn 100% và đã có bản sao lưu `backups/elderly_care_gps_backup_20261209.db` (`integrity = ok`).

---

## 6. Đánh giá kết quả cải thiện thuật toán

Tổng hợp trên cùng **102 bản ghi thật** (`gap_reset_sec = 120 s`, `max_window_sec = 20 s` cho MA/Median; lưu ý **chưa có Ground Truth** nên không báo cáo tăng độ chính xác thực tế hay RMSE trên dữ liệu thật):

| Thuật toán | Quãng đường quan sát (+gap ẩn) | GPS Drift đứng yên (m / Max R) | Dịch chuyển vs Raw (TB / Max) | Thời gian xử lý (102 điểm) | Độ trễ bám vị trí | Ưu điểm | Hạn chế |
|---|---:|---:|---:|---:|---|---|---|
| **Raw GPS** | 1,405.26 m (+403.73 m) | 42.97 m / 9.11 m | 0.00 / 0.00 m | 0.81 ms | 0 mẫu | Nguyên bản, không trễ | Còn nguyên jitter & drift |
| **Phase 1 Rules** | 1,405.26 m (+403.73 m) | 42.97 m / 9.11 m | 0.00 / 0.00 m | 0.83 ms | 0 mẫu | Chặn cú nhảy >45 m/s, đơn giản | Không lọc jitter/drift nhỏ |
| **Moving Average (w=3, 20s)** | 1,187.49 m (+403.73 m) | 40.72 m / 6.29 m | 5.46 / 70.12 m | ~0.6 ms | ~1 mẫu (trễ `57.6 m` ở 12 m/s GT) | Rất mượt khi đứng yên/đi chậm | Trễ nặng khi đi nhanh, cắt góc |
| **Median Filter (w=3, 20s)** | 1,212.39 m (+403.73 m) | 38.18 m / 7.18 m | 5.72 / 70.24 m | ~0.5 ms | ~1 mẫu (trễ `57.5 m` ở 12 m/s GT) | Bền với gai đơn lẻ | Trễ nặng khi đi nhanh/dt dài |
| **Standard 2D Kalman** | 1,382.61 m (+403.29 m) | 42.41 m / 9.11 m | 1.05 / 7.96 m | 16.57 ms | ~0 mẫu (dự đoán) | Xử lý tốt `dt` không đều & xe chạy | Không phân biệt điểm 5m vs 35m |
| **Adaptive-R 2D Kalman** | **1,361.85 m** (+403.69 m) | 41.43 m / 9.12 m | **0.86 / 6.32 m** | 17.13 ms | ~0 mẫu (dự đoán) | Tốt nhất khi `accuracy` & `dt` biến thiên; giữ hình dạng đường | Còn dao động khi đứng yên nếu chưa có ZUPT/DriftGuard |
| **Raw + DriftGuard** | 1,357.87 m (+403.73 m) | 27.61 m / 8.28 m | 1.41 / 5.98 m | 0.83 ms | 0s (≥0.6 m/s); 5–10s (0.4 m/s) | Giảm mạnh drift đứng yên (–36%) | Không làm mượt khi đang di chuyển |
| **Std Kalman + DriftGuard** | 1,338.59 m (+403.29 m) | 32.82 m / 8.28 m | 2.03 / 7.96 m | 21.45 ms | 0s (≥0.6 m/s); 5–10s (0.4 m/s) | Kết hợp lọc động + giảm drift | $R$ cố định kém thích nghi trong nhà |
| **Adaptive-R Kalman + DriftGuard** | **1,292.51 m** (+403.69 m) | **27.45 m** / 8.28 m | 2.10 / 11.39 m | 20.93 ms | 0s (≥0.6 m/s); 5–10s (0.4 m/s) | Cân bằng tốt nhất giữa bám quỹ đạo & giảm drift đứng yên | Cần chỉnh `drift_radius = 3–4 m` cho người đi rất chậm |

- **Đang dùng mặc định cho realtime**: **Phase 1 Rules (`Validation + Accuracy + Speed Outlier`)** — giữ nguyên tọa độ gốc.
- **Đang dùng cho nghiên cứu tại `/analysis`**: Toàn bộ 6 thuật toán + tùy chọn DriftGuard.

---

## 7. Đánh giá khả năng tối ưu pin và hiệu năng

- **Cơ chế đã triển khai (chỉ giảm request mạng, CHƯA giảm năng lượng GNSS)**:
  - Giới hạn tần suất gửi client (`minIntervalMs = 4000 ms`), Heartbeat `30 s`, Batch Synchronization khi có mạng lại.
  - **Phân biệt quan trọng**: Do vẫn bật `watchPosition({ enableHighAccuracy: true })` liên tục và yêu cầu giữ màn hình sáng khi đi ngoài đường, **chip GNSS và màn hình vẫn tiêu thụ năng lượng cao**.
  - **Chưa triển khai**: Adaptive Tracking theo tốc độ/chuyển động, cảm biến gia tốc (accelerometer/activity recognition), định vị nền tiết kiệm pin.
  - **Đo pin thực tế**: **Chưa có kết quả thực nghiệm đo mức tiêu thụ pin (%)**.
- **Hiệu năng đo thực tế (09/12/2026 qua HTTPS Vite Proxy → FastAPI → SQLite)**:
  - `GET /api/v1/gps/health`: **`10.2 ms`**
  - `GET /api/v1/gps/devices`: **`17.1 ms`**
  - `GET .../locations/history` (102 điểm): **`15.1 ms`**
  - `GET .../locations/summary`: **`13.7 ms`**
  - `POST /api/v1/gps/analysis/compare` (6 thuật toán trên 102 điểm): **`45.3 ms`**
  - Frontend Production Bundle: `887.11 kB` (gzip `255.11 kB`) — Vite cảnh báo chunk > 500 kB (nên áp dụng lazy-loading / code-splitting ở giai đoạn sau).
  - CPU/RAM server & stress-test nhiều thiết bị đồng thời: **Chưa đo benchmark tải lớn**; SQLite WAL + WebSocket in-memory chỉ phù hợp quy mô demo (vài chục thiết bị đồng thời trên 1 process).

---

## 8. Đánh giá khả năng tích hợp thiết bị và ứng dụng chính

- **Mức độ hỗ trợ thiết bị hiện tại**:
  - **iPhone (Safari HTTPS)**: **Đã kiểm chứng thực tế** (thu 102 điểm thật, ghép nối, offline sync). Hạn chế: dừng khi khóa màn hình.
  - **Smartphone Android (Chrome HTTPS)**: **Hỗ trợ về kiến trúc & mã nguồn**, nhưng **chưa kiểm chứng trên thiết bị vật lý Android**.
  - **Apple Watch, Wear OS, Vòng đeo thông minh, GPS Tracker chuyên dụng, Thiết bị IoT, Traccar, BLE, MQTT**: **Chưa triển khai adapter/gateway** (mới dừng ở khai báo enum `source_type` và `device_type` trong schema).
- **Khả năng tích hợp với ứng dụng chính**: **Rất tốt**. Cung cấp **25 REST API operations + 1 WebSocket endpoint** (`docs/openapi.json`) với ví dụ tích hợp JS, Python, Java, Flutter (`docs/API_INTEGRATION.md`):
  - **System (1)**: `GET /api/v1/gps/health` (Public, PASS).
  - **Auth (4)**: `POST /login`, `POST /logout`, `GET /me`, `POST /ws-ticket` (JWT, PASS).
  - **Devices (8)**: `POST/GET /devices`, `GET/PATCH/DELETE /devices/{id}`, `POST /pair`, `POST /heartbeat`, `POST /revoke` (RBAC theo thiết bị, PASS).
  - **Tracking (3)**: `POST /tracking/start`, `POST /tracking/stop`, `GET /tracking/status/{id}` (Device/User RBAC, PASS).
  - **Locations (7)**: `POST /locations`, `POST /locations/batch`, `GET .../latest`, `history`, `summary`, `export`, `DELETE .../locations` (RBAC + idempotency, PASS).
  - **Analysis Phase 2 (2)**: `POST /analysis/compare`, `POST /analysis/export` (`view` RBAC, PASS).
  - **WebSocket (1)**: `WS /ws/v1/gps/{device_id}?ticket=...` (Single-use 30s ticket + `view` RBAC, PASS).

---

## 9. Kết quả kiểm tra và chạy thử toàn bộ dự án (09/12/2026)

| Hạng mục kiểm thử | Lệnh / Công cụ | Kết quả | Chi tiết / Lỗi phát hiện |
|---|---|---|---|
| **Backend Tests** | `pytest -v` | **18/18 PASS** (7.51 s) | Đủ Unit, Integration, Security, Phase 2 Synthetic GT & API |
| **Frontend Tests** | `npm test` (Vitest) | **9/9 PASS** (3.15 s) | Đủ GpsMap, TrackerPage, Simulation, AnalysisLabPage |
| **TypeScript & Build** | `tsc -b && vite build` | **PASS** (10.40 s, 0 lỗi TS) | Cảnh báo bundle `887 kB > 500 kB` (chưa code-split) |
| **Database Integrity** | `PRAGMA integrity_check` | **PASS (`ok`)** | 111 bản ghi (102 thật + 9 mô phỏng), WAL mode |
| **Live 8 Pages + Console** | Chrome HTTPS trên 8 routes | **PASS (0 Page Error)** | Có 1 Console Error `404` nhỏ do thiếu file `favicon.ico` *(đề xuất thêm `frontend/public/favicon.svg` sau)* |
| **Live API & Regression** | Đo trực tiếp 5 API chính | **PASS (tất cả 200 OK)** | Độ trễ `10.2–45.3 ms`; không có chức năng Phase 1 nào bị hỏng sau Phase 2 |

---

## 10. Đánh giá các chức năng chưa triển khai

| Nhóm chức năng dự kiến | Đã có nền tảng sẵn | Phải xây dựng mới hoàn toàn |
|---|---|---|
| **Mobile & Định vị nền** | Hợp đồng API (`android_native`, `ios_native`, Device Token) | Mobile App (Flutter/Kotlin/Swift), Core Location, Fused Location Provider, Background Location Tracking, Adaptive Tracking, tối ưu pin GNSS |
| **Kết nối ngoài LAN** | Kiến trúc HTTPS/WSS cùng origin + báo cáo đề xuất Tailscale | Thiết lập Tailscale/VPN hoặc hạ tầng server HTTPS công cộng |
| **Bản đồ nâng cao** | Tách cấu hình `mapConfig.ts` | MapLibre GL, OpenFreeMap, Bản đồ 3D, Heatmap |
| **An toàn & Cảnh báo** | Cấu trúc WebSocket event envelope + bảng `device_status` | Geofencing (vùng an toàn), SOS khẩn cấp, cảnh báo pin yếu |
| **Phần cứng & Giao thức IoT** | Enum `smartwatch`, `gps_tracker` trong `devices` | Tích hợp Apple Watch, Wear OS, vòng đeo, Traccar, BLE, MQTT gateway |
| **Mở rộng Hạ tầng & AI** | SQLAlchemy ORM + Alembic (`DATABASE_URL`), `LocationFilterInterface`, bộ CSV thật | PostgreSQL/PostGIS, Redis Pub/Sub, Stay Point Detection, DBSCAN, Isolation Forest, phân tích thói quen & đề xuất chăm sóc |

---

## 11. Đánh giá tổng thể dự án (Thang điểm 10)

| Tiêu chí | Điểm | Lý do & Bằng chứng |
|---|---:|---|
| **Kiến trúc hệ thống** | **8.5 / 10** | API-first, Modular Monolith, tách biệt hoàn toàn Frontend/Backend, có `LocationFilterInterface`, `external_device_id`, không xung đột Camera Module. |
| **Chất lượng mã nguồn** | **8.5 / 10** | TypeScript strict 0 lỗi, Pydantic v2, SQLAlchemy 2.0, phân lớp rõ ràng, 27/27 test tự động PASS. |
| **Mức độ hoàn thiện chức năng** | **8.5 / 10** | Hoàn thiện 100% phạm vi Phase 1, 2 và 2.1 (8 trang, 26 API/WS, 6 bộ lọc + DriftGuard, offline sync). |
| **Độ tin cậy của GPS** | **6.5 / 10** | Đã kiểm chứng 102 điểm thật, nhưng bị giới hạn cố hữu của Web Browser (dừng khi khóa màn hình, gap tới 132s) và chưa có Ground Truth thực địa. |
| **Thuật toán xử lý dữ liệu** | **8.0 / 10** | ENU mét chuẩn xác, Joseph-form 2D Kalman với $\Delta t_k$ biến thiên, thời gian giới hạn cho MA/Median; cần tinh chỉnh thêm với ZUPT/Ground Truth. |
| **Phương pháp thực nghiệm** | **8.5 / 10** | Trung thực khoa học, tách biệt dữ liệu thật vs tổng hợp GT, có Ablation 7 phương pháp và 9 kịch bản GT; thiếu mẫu thực địa nhiều chuyến & Ground Truth. |
| **Hiệu năng** | **7.5 / 10** | API phản hồi 10–45 ms, thuật toán < 21 ms cho 102 điểm; chưa có load-test nhiều thiết bị và bundle JS 887 kB chưa code-split. |
| **Tối ưu năng lượng** | **Chưa đánh giá đầy đủ (4.0 / 10 sơ bộ)** | Chỉ tối ưu request mạng (throttle 4s, batch), chưa tối ưu GNSS và **chưa đo pin thực tế**. |
| **Giao diện (UI/UX)** | **8.0 / 10** | Healthcare Technology sạch sẽ, chữ lớn cho Tracker, đầy đủ loading/empty/error/tooltip; thiếu `favicon.ico` (1 lỗi 404 console). |
| **Bảo mật** | **7.5 / 10** | bcrypt, JWT, Scoped Device Token, WS single-use ticket, RBAC, revocation, HTTPS/WSS; nhưng blacklist & rate-limit in-memory và chứng chỉ dev tự ký. |
| **Khả năng mở rộng** | **7.0 / 10** | Dễ lên PostgreSQL/PostGIS qua SQLAlchemy/Alembic; cần thay WS Manager & token store in-memory bằng Redis để chạy đa instance. |
| **Khả năng tích hợp thiết bị** | **5.0 / 10** | Mới chạy thật trên Web iPhone; chưa có Mobile App native, Android test vật lý, Smartwatch hay MQTT/Traccar. |
| **Khả năng tích hợp ứng dụng chính** | **9.0 / 10** | OpenAPI JSON đầy đủ 25 REST ops + 1 WS, tài liệu tích hợp 4 ngôn ngữ (JS, Python, Java, Flutter), không cần truy cập trực tiếp DB. |
| **Khả năng triển khai thực tế** | **5.5 / 10** | Sẵn sàng demo LAN nội bộ; chưa sẵn sàng production 4G (cần Mobile App chạy nền, PostgreSQL, Redis, HTTPS công cộng/VPN). |

### Nhận xét tổng hợp
- **Điểm mạnh nhất**: Kiến trúc API-first sạch sẽ, hệ thống hoạt động thực tế xuyên suốt (đã kiểm chứng GPS thật + Offline IndexedDB + WSS), GPS Analysis Lab trực quan và quy trình đánh giá thuật toán trung thực, có cơ sở toán học vững.
- **Điểm yếu nhất**: Giới hạn chạy nền & tối ưu pin của Web Browser (HTML5 Geolocation) và mới chỉ có 1 chuyến đi thật chưa có Ground Truth.
- **Lỗi/Vấn đề cần ưu tiên**: (1) Bổ sung `favicon.svg` xóa cảnh báo 404 console; (2) Chuẩn hóa hậu tố `Z` cho datetime UTC ngay từ Backend serializer; (3) Thu thập thêm 3–5 chuyến đi thật có Ground Truth (tĩnh + động) để chốt tham số Kalman.
- **Đánh giá công nghệ**: Hoàn toàn hợp lý, miễn phí và mã nguồn mở cho giai đoạn nghiên cứu/MVP; **giữ nguyên** FastAPI, SQLAlchemy, React/TS, Leaflet (đến hết Phase 2), và ở các phase sau **bổ sung** Mobile App native (Flutter/Kotlin/Swift), Tailscale/HTTPS công cộng, PostgreSQL/PostGIS và Redis Pub/Sub.
- **Mức độ hoàn thành**: Phase 1 (**100% đạt mức MVP + đã kiểm chứng iPhone thật**), Phase 2 (**100%**), Phase 2.1 (**100%**).

---

## 12. Tóm tắt ngắn gọn hiện trạng dự án

1. **Tổng số chức năng đã triển khai**: **12 nhóm chức năng chính** (thu thập GPS thật, xử lý lỗi định vị, bản đồ OSM realtime, WebSocket WSS + reconnect, lịch sử & xuất CSV, xử lý chất lượng/outlier/Haversine, 6 thuật toán lọc ENU + DriftGuard, GPS Analysis Lab, quản lý/ghép nối/bảo mật thiết bị, offline IndexedDB + batch sync, simulation mode Hà Nội, cấu hình & Swagger).
2. **Tổng số chức năng đã nghiệm thu**: **11/12 nhóm** đã kiểm thử tự động & thực tế thành công; **1 nhóm** (*tích hợp đa thiết bị ngoài Web & tối ưu pin GNSS*) mới ở mức nền tảng/một phần.
3. **Tổng số API hiện có**: **26 endpoints** (`25` REST API operations trên 22 paths + `1` WebSocket endpoint `/ws/v1/gps/{device_id}`).
4. **Tổng số thuật toán đã triển khai**: **6 phương pháp lọc** (`Raw`, `Phase 1 Rules`, `Causal Moving Average`, `Causal Median`, `Standard 2D Kalman`, `Adaptive-R 2D Kalman`) + **1 bộ hậu xử lý độc lập** (`Stationary Drift Suppression`).
5. **Tổng số trang giao diện**: **8 trang** (`/`, `/dashboard`, `/tracker`, `/history`, `/analysis`, `/devices`, `/simulation`, `/settings`).
6. **Kết quả kiểm thử**: Backend `18/18 PASS`, Frontend `9/9 PASS`, Production Build `PASS`, DB Integrity `ok`, Live 8 trang HTTPS `0 Page Error` (1 lỗi nhỏ `404 favicon.ico`).
7. **Những cải tiến quan trọng nhất**: Hệ tọa độ ENU mét, 2D Kalman Filter (Joseph-form, $\Delta t_k$ thực tế, Adaptive-R), giới hạn cửa sổ theo thời gian (`max_window_sec`) cho MA/Median, tách rõ `quãng đường quan sát` vs `gap ẩn`, HTTPS/WSS LAN bằng `mkcert`, và GPS Analysis Lab (`/analysis`).
8. **Những lỗi đã sửa**: Lỗi `pytest` path & `vite-env.d.ts`, lỗi polyline & summary không cập nhật sau batch sync, lỗi lệch múi giờ +7h từ SQLite, lỗi ẩn nguyên nhân khi tạo thiết bị, lỗi MA/Median giật lùi `219–251 m` khi `dt` không đều.
9. **Những hạn chế còn tồn tại**: Web Geolocation dừng khi khóa màn hình, chưa đo pin thực tế, chưa có Ground Truth thực địa, mới chỉ có 1 chuyến đi thật (102 điểm), chỉ chạy trong mạng LAN, WS/rate-limit in-memory và bundle Frontend 887 kB chưa code-split.
10. **Giai đoạn dự án hiện tại**: Hoàn thành **Phase 1 + Phase 2 + Phase 2.1**, sẵn sàng thu thập Ground Truth thực địa và bước sang **Phase 3**.
11. **Công việc cần triển khai tiếp theo (theo thứ tự ưu tiên)**:
    1. Thu thập 3–5 chuyến đi GPS thật có Ground Truth (tĩnh + động) bằng Tailscale HTTPS để kiểm chứng & chốt tham số Adaptive-R Kalman (tách tập Tuning/Evaluation).
    2. Triển khai Mobile App native (Flutter/Android/iOS) để định vị nền ổn định & tối ưu pin GNSS.
    3. Nâng cấp hạ tầng sang PostgreSQL/PostGIS + Redis Pub/Sub và triển khai Geofencing + SOS + Stay Point Detection (Phase 3).
