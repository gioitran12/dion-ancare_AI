# BÁO CÁO KIỂM TRA TOÀN DIỆN & SỬA LỖI HỆ THỐNG (FULL SYSTEM AUDIT & BUG FIX)
## Nghiệm thu toàn bộ các chức năng Elderly Care GPS Tracking Module (Phase 1 → Phase 5.1)

**Dự án:** Intelligent Elderly Care – GPS Tracking Module  
**Ngày kiểm tra & nghiệm thu:** 15/12/2026  
**Bản sao lưu Database trước kiểm tra:** `backend/backups/elderly_care_gps_audit_backup_*.db`  
**Trạng thái dữ liệu GPS thật:** `176 / 176` bản ghi (`is_simulated = 0`), `PRAGMA integrity_check = ok`, SHA-256 trước và sau kiểm thử khớp tuyệt đối:  
`dca664a62fb5df6f49ad04f540144c38371db4369717761707a725c47c649da3`

---

## 1. Tổng quan hiện trạng dự án

Hệ thống **Elderly Care GPS Tracking Module** hoạt động theo kiến trúc **Modular, API-First** hoàn toàn miễn phí & mã nguồn mở:
- **Backend:** Python 3.11 + FastAPI + SQLAlchemy + SQLite (WAL + `busy_timeout=5000`) + Alembic (`0003_phase5_scenario_builder (head)`), 59 OpenAPI endpoints + WebSocket `/ws/v1/gps/{device_id}` + Web Push VAPID (`pywebpush`).
- **Frontend:** React 18 + TypeScript + Vite + Tailwind CSS + MapLibre GL JS (2D/3D) + Leaflet/OSM + IndexedDB Offline Queue + Service Worker (`sw-push.js`).
- **Phạm vi hoàn thành:** Phase 1 (Web GPS MVP), Phase 2 / 2.1 (Kalman 2D, Adaptive-R Kalman + Innovation Gating + Velocity Update, RTS Smoother, DriftGuard, Analysis Lab), Phase 2.3/2.4 (Local HMM Map Matching & External GPX/CSV/JSON Validation), Phase 3 (Adaptive GPS & Energy Lab), Phase 4.1 (Geofencing & Safe Zone Management), Phase 4.2A (Smart Safety Monitoring, Prolonged Absence, Central Alert Center, Web Push), UX/UI Redesign (Caregiver 7 mục + Elderly Tracker tối giản), Phase 5 / 5.1 (GPS Scenario Builder + OSM Pedestrian Routing Engine + Simulation Road-Snapping).

---

## 2. Danh sách toàn bộ chức năng đã kiểm tra & phân loại

| STT | Chức năng / Module | Phân loại trạng thái | Ghi chú kiểm chứng |
|---|---|---|---|
| 1 | Backend FastAPI, REST API & OpenAPI | **Hoạt động tốt** | 59 endpoints, `/api/v1/gps/health` OK, `pytest` 38/38 PASS |
| 2 | SQLite & Alembic Migration | **Hoạt động tốt** *(đã sửa lỗi P1)* | Đã sửa chuỗi revision `0001_initial → 0002 → 0003 (head)`, bật `WAL` + `busy_timeout=5000`, `integrity_check=ok` |
| 3 | Xác thực JWT, RBAC & Phân quyền thiết bị | **Hoạt động tốt** *(đã sửa P0 & P1)* | Chặn gửi `source=simulated` vào thiết bị thật (`422`), chặn `elderly` tạo thiết bị/định tuyến mô phỏng (`403`), chặn `caregiver/elderly` vào Scenario Builder (`403`) |
| 4 | GPS Tracking thật & IndexedDB Offline Queue | **Hoạt động tốt** | Đã kiểm chứng trên iPhone Safari thật (176 bản ghi thật nguyên vẹn) + Vitest lifecycle |
| 5 | Bản đồ 2D/3D (MapLibre + OpenFreeMap) | **Hoạt động tốt** | Kiểm thử trực tiếp Desktop `1440×900` & Mobile `390×844` — 0 lỗi console/render |
| 6 | Geofencing & Safe Zone Management (`/geofences`) | **Hoạt động tốt** | Accuracy-aware (`UNCERTAIN` khi vòng sai số giao ranh giới), Entry/Exit buffer tỷ lệ bán kính, Hysteresis, chống out-of-order, hiển thị đúng trên 2D/3D |
| 7 | Smart Safety Monitoring & Prolonged Absence | **Hoạt động tốt** | Kiểm thử đủ 20 kịch bản production + 9 kịch bản Sandbox; xử lý `PENDING_VERIFICATION` khi mất GPS, khôi phục sau khi Backend restart, nhất quán UTC/VN |
| 8 | Central Alert Center (`/alerts`) & WebSocket | **Hoạt động tốt** | Đủ 5 loại cảnh báo, đếm chưa đọc theo từng user, nút Tiếp nhận / Hoàn tất, xuất CSV UTF-8 BOM |
| 9 | Web Push Notification (VAPID) | **Hoạt động nhưng chưa nghiệm thu trên iPhone thật** | Backend gửi VAPID & thu hồi subscription hết hạn (`410/404`) đã test tự động; **chưa kiểm chứng nhận thông báo thực tế khi khóa màn hình trên iPhone Safari PWA (Add to Home Screen)** |
| 10 | GPS Scenario Builder (`/scenario-builder`) | **Hoạt động tốt** *(đã sửa P1)* | Bám đường OSM đi bộ thực tế (FOSSGIS `routed-foot` + Local OSM A\* chiếu cạnh ENU), 4 lớp bản đồ tách biệt, đồng bộ logic Sandbox với production |
| 11 | Chế độ Mô phỏng (`/simulation`) | **Hoạt động tốt** *(đã sửa)* | Bám đường OSM thực tế, cho phép chọn nhiều địa điểm bắt đầu hoặc nhập tọa độ A→B tùy chỉnh, mặc định `±0m` khớp đường map |
| 12 | GPS Analysis Lab (`/analysis`) & Adaptive Lab (`/adaptive-lab`) | **Hoạt động tốt** | 9 thuật toán lọc GPS, import GPX/CSV/JSON cô lập DB; riêng **tiết kiệm pin thực tế trên iPhone** chưa đo dài hạn ngoài trời |
| 13 | Giao diện 11 trang Desktop & Mobile | **Hoạt động tốt** | Playwright kiểm tra 11/11 trang × 2 viewport: **0 console errors, 0 page errors, 0 API errors, 0 tràn ngang (`overflowX: false`)** |

---

## 3. Các lỗi phát hiện được trong đợt Audit & Cách khắc phục

### Lỗi #1 — `[P0 – Data Integrity]` Gửi `source="simulated"` vào thiết bị thật bị âm thầm đổi nhãn thành dữ liệu thật
- **Chức năng bị ảnh hưởng:** Location Ingestion (`POST /api/v1/gps/locations`).
- **Cách tái hiện:** Gửi payload có `source: "simulated"` tới một `device_id` thật (`is_simulated = False`).
- **Nguyên nhân gốc:** Trong `backend/app/services/location_service.py` (dòng 63–65), server tự viết lại `authoritative_source = device.source_type` thay vì từ chối bản ghi giả mạo.
- **File liên quan:** `backend/app/services/location_service.py`.
- **Giải pháp khắc phục:** Từ chối ngay lập tức (`accepted = False` → HTTP `422 Unprocessable Entity`) kèm thông báo `"Không được phép gửi dữ liệu mô phỏng (source=simulated) vào thiết bị thật."`.
- **Kết quả kiểm thử:** `test_audit_p0_reject_simulated_source_on_real_device_and_p1_rbac` **PASS** (`422`).

### Lỗi #2 — `[P1 – Database Migration]` Đứt gãy chuỗi Alembic Migration (`KeyError: '0001_initial_schema'`)
- **Chức năng bị ảnh hưởng:** Quản lý phiên bản schema Database (`alembic upgrade head`, `alembic current`).
- **Cách tái hiện:** Chạy `alembic upgrade head` hoặc `alembic current` trong thư mục `backend/`.
- **Nguyên nhân gốc:** File `backend/migrations/versions/0002_phase4_2a_smart_safety.py` khai báo nhầm `down_revision = "0001_initial_schema"` trong khi file `0001_initial.py` có `revision = "0001_initial"`, làm `alembic_version` trong DB bị kẹt ở `0001_initial`.
- **File liên quan:** `backend/migrations/versions/0002_phase4_2a_smart_safety.py`.
- **Giải pháp khắc phục:** Sửa `down_revision = "0001_initial"` và chạy `alembic upgrade head` thành công lên `0003_phase5_scenario_builder (head)`.
- **Kết quả kiểm thử:** `alembic current` và `alembic heads` khớp 100% (`0003_phase5_scenario_builder (head)`), không ảnh hưởng dữ liệu thật.

### Lỗi #3 — `[P1 – Safety Logic / Sandbox Parity]` Sandbox bắn cảnh báo `PROLONGED_ABSENCE` giả khi GPS phục hồi ngay tại nhà
- **Chức năng bị ảnh hưởng:** GPS Scenario Builder Sandbox Safety (`POST /api/v1/scenarios/{id}/runs/{run_id}/sandbox-safety`).
- **Cách tái hiện:** Thiết bị rời `HOME`, mất tín hiệu GPS quá ngưỡng `3 tiếng`, sau đó GPS phục hồi ngay **bên trong `HOME`**.
- **Nguyên nhân gốc:**
  1. `run_sandbox_safety()` trong `scenario_service.py` không có cơ chế `PENDING_VERIFICATION` và không chặn cảnh báo quá hạn khi `candidate_state == "INSIDE"` (khác với production `safety_monitoring_service.py:304`), nên ở mẫu phục hồi đầu tiên (chưa đủ `enter_confirm_samples = 2`) đã bắn nhầm `PROLONGED_ABSENCE`.
  2. Sandbox dùng công thức buffer viết tay và lọc outlier bằng cách đọc `pt.anomaly_tag` thay vì dùng hàm production `compute_effective_buffers_for_radius()` và `assess_gps_point()`.
- **File liên quan:** `backend/app/services/geofence_service.py`, `backend/app/services/scenario_service.py`.
- **Giải pháp khắc phục:** Tách hàm dùng chung `compute_effective_buffers_for_radius()` trong `geofence_service.py`; đồng nhất `run_sandbox_safety()` dùng chung `assess_gps_point()`, `classify_point_for_geofence()`, trạng thái `PENDING_VERIFICATION` khi mất tín hiệu và chặn bắn cảnh báo quá hạn khi `cand == "INSIDE"`.
- **Kết quả kiểm thử:** `test_audit_9_integrated_sandbox_safety_scenarios_and_signal_loss_parity` **PASS** toàn bộ 9 kịch bản (Kịch bản 7: `0` cảnh báo `PROLONGED_ABSENCE` giả, `0` cảnh báo thật ghi vào DB).

### Lỗi #4 — `[P1 – Security / RBAC]` Tài khoản `elderly` có thể gọi API tạo thiết bị mô phỏng & định tuyến mô phỏng
- **Chức năng bị ảnh hưởng:** `POST /api/v1/gps/devices` (`is_simulated=True`) và `POST /api/v1/gps/simulation/route`.
- **Cách tái hiện:** Đăng nhập bằng tài khoản `elderly` và gọi 2 endpoint trên.
- **Nguyên nhân gốc:** Hai endpoint chưa kiểm tra chặn `user.role == "elderly"`.
- **File liên quan:** `backend/app/api/v1/devices.py`, `backend/app/api/v1/locations.py`.
- **Giải pháp khắc phục:** Bổ sung kiểm tra RBAC trả `403 Forbidden` khi `elderly` tạo thiết bị mô phỏng hoặc gọi API định tuyến mô phỏng (riêng `/api/v1/scenarios/*` vẫn giữ chặt chỉ `admin`).
- **Kết quả kiểm thử:** `test_audit_p0_reject_simulated_source_on_real_device_and_p1_rbac` **PASS** (`403 Forbidden`).

### Lỗi #5 — `[P2 – Database Concurrency]` SQLite thiếu `PRAGMA busy_timeout` khi nhiều luồng ghi đồng thời
- **Chức năng bị ảnh hưởng:** Ghi đồng thời từ background safety loop, WebSocket và batch sync.
- **Nguyên nhân gốc:** `backend/app/database/session.py` đã bật `WAL` nhưng chưa thiết lập `PRAGMA busy_timeout=5000;`.
- **Giải pháp khắc phục:** Bổ sung `PRAGMA busy_timeout=5000;` trong `_configure_sqlite()`.

*(Ngoài ra, các lỗi đường mô phỏng cắt qua Hồ Hoàn Kiếm ở cả `/scenario-builder` và `/simulation` đã được sửa triệt để trong Phase 5.1 và xác minh lại trong đợt audit này.)*

---

## 4. Kết quả kiểm thử tổng hợp sau khi sửa

| Hạng mục kiểm thử | Lệnh / Công cụ | Kết quả |
|---|---|---|
| Backend Full Test Suite (Unit + API + WS + Geofencing + Absence + Scenario Builder + Audit P0/P1 + 9-Scenario Sandbox) | `pytest -v` | **38 / 38 PASS** |
| Frontend Unit Tests | `npm test -- --run` | **17 / 17 PASS** |
| TypeScript & Vite Production Build | `tsc -b && vite build` | **PASS (0 lỗi)** |
| Alembic Migration Chain | `alembic upgrade head && alembic current` | **PASS (`0003_phase5_scenario_builder (head)`)** |
| Playwright Live UI Audit (11 trang × Desktop `1440×900` + Mobile `390×844`) | Chrome Playwright (môi trường giả lập trình duyệt) | **22 / 22 PASS (0 console, 0 page, 0 API errors, 0 overflowX)** |
| Bảo toàn dữ liệu GPS thật (`elderly_care_gps.db`) | SQLite `integrity_check` + SHA-256 | **176 / 176 bản ghi thật nguyên vẹn, SHA-256 khớp 100%** |

---

## 5. Những chức năng CHƯA được nghiệm thu trên thiết bị thật (Báo cáo trung thực)

1. **Web Push Notification khi khóa màn hình / đóng ứng dụng trên iPhone Safari thật (iOS PWA):**
   - Đã kiểm chứng Backend tạo VAPID payload, gửi qua `pywebpush` và xử lý thu hồi `410/404`.
   - **Chưa nghiệm thu** trên iPhone thật (yêu cầu cài PWA *Add to Home Screen* trên iOS 16.4+ với chứng chỉ HTTPS tin cậy công khai thay vì chứng chỉ LAN tự ký `mkcert`).
2. **Kiểm thử Mobile thật cho toàn bộ 11 trang:** Đợt kiểm thử Mobile `390×844` lần này thực hiện bằng **Playwright Chrome giả lập viewport iPhone**, không thay thế kiểm thử cảm ứng/pin/GPS thực tế ngoài trời trên iPhone/Android thật.
3. **Đo thực tế mức tiết kiệm pin của Adaptive GPS Lab (`/adaptive-lab`):** Cần các chuyến đi dài 30–60 phút ngoài trời trên iPhone thật để định lượng % pin thực tế.
4. **Kết nối 4G ngoài mạng LAN:** Hiện hệ thống chỉ chạy nội bộ mạng Wi-Fi LAN (`https://192.168.x.x:5173`), chưa triển khai Cloudflare Tunnel / Reverse Proxy HTTPS công khai.

---

## 6. Những vấn đề cần bạn quyết định trước khi tiếp tục

1. **Giữ hay gom 2 trang mô phỏng `/simulation` và `/scenario-builder`?**
   - Hiện tại cả `/simulation` (phát trực tiếp vào thiết bị mô phỏng của Dashboard/Map) và `/scenario-builder` (Sandbox thiết kế hành trình + Ground Truth benchmark) đều đang hoạt động tốt ở nhóm **"Nâng cao & Lab"**. Bạn muốn giữ cả hai phục vụ 2 mục đích khác nhau hay chỉ giữ `/scenario-builder`?
2. **Triển khai HTTPS công khai miễn phí (Cloudflare Tunnel) cho đợt test 4G + Web Push iPhone thật?**
   - Cần sự đồng ý của bạn trước khi cấu hình đường hầm ra Internet.
3. **Lộ trình tích hợp sang hệ thống Elderly Care chính:** Bạn muốn ưu tiên tích hợp API với Backend chính (Java/Python/Node/Flutter) hay triển khai tính năng tiếp theo (ví dụ **Emergency SOS** hoặc **Phát hiện bất thường hành vi di chuyển**)?

---

## 7. Đánh giá khả năng tích hợp vào hệ thống Elderly Care chính

- **Sẵn sàng tích hợp ngay ở mức API-First:**
  - Mọi thực thể đã chuẩn hóa theo `elderly_id` (`external_device_id`), `device_id`, và `user_id`.
  - Hệ thống chính chỉ cần gọi REST API (`/api/v1/gps/*`) và lắng nghe WebSocket (`/ws/v1/gps/{device_id}` với Unified Event Envelope có `event_id` chống trùng) — **không bao giờ** phải truy cập trực tiếp file SQLite của GPS Module.
  - Tài liệu đầy đủ tại `docs/openapi.json` (59 paths) và `docs/API_INTEGRATION.md` (có code mẫu Java, Python, JavaScript, Flutter).

---

## 8. Đề xuất công việc tiếp theo theo thứ tự ưu tiên

1. **Ưu tiên 1:** Nghiệm thu thực tế **Web Push + GPS ngoài trời trên 4G** (dùng Cloudflare Tunnel miễn phí nếu bạn đồng ý) trên iPhone/Android thật.
2. **Ưu tiên 2:** Tích hợp thử nghiệm end-to-end với Backend/App chính của nhóm qua REST API + WebSocket Envelope.
3. **Ưu tiên 3:** Triển khai **Emergency SOS** (khi bạn yêu cầu — hiện trạng đã chuẩn bị sẵn `source_type`/`alert_type` trong Central Alert System).

---

## 9. Bảng tổng hợp kiểm tra & sửa lỗi toàn hệ thống

| Chức năng | Lỗi phát hiện | Đã sửa | Kết quả kiểm thử | Vấn đề còn lại |
|---|---|---|---|---|
| **Location Ingestion & Cách ly dữ liệu** | `[P0]` Gửi `source=simulated` vào thiết bị thật bị âm thầm đổi nhãn thành dữ liệu thật | Có (`location_service.py`) | **PASS** (trả `422`, 176 bản ghi thật SHA-256 nguyên vẹn) | Không |
| **Database & Alembic Migration** | `[P1]` Sai `down_revision` ở `0002` làm đứt chuỗi Alembic; `[P2]` thiếu `busy_timeout` | Có (`0002_*.py`, `session.py`) | **PASS** (`0003 (head)`, `integrity_check=ok`) | Không |
| **RBAC & Bảo mật** | `[P1]` Vai trò `elderly` có thể gọi API tạo thiết bị/định tuyến mô phỏng | Có (`devices.py`, `locations.py`) | **PASS** (`403 Forbidden` cho `elderly`, Scenario Builder chỉ `admin`) | Không |
| **Geofencing & Safe Zone** | Không phát hiện lỗi logic mới; đã chia sẻ hàm buffer chung với Sandbox | Có (`geofence_service.py`) | **PASS** (15/15 test + 2D/3D) | Không |
| **Smart Safety & Prolonged Absence** | `[P1]` Sandbox bắn `PROLONGED_ABSENCE` giả khi GPS phục hồi ngay tại nhà | Có (`scenario_service.py`) | **PASS** (20 kịch bản production + 9 kịch bản Sandbox) | Cần test thời gian thực dài hạn trên thiết bị thật |
| **Central Alert Center & Web Push** | Không phát hiện lỗi Backend/UI | N/A | **PASS** (API + WS + UI `/alerts`) | Chưa nghiệm thu nhận Push khi khóa màn hình trên iPhone thật |
| **GPS Scenario Builder & Simulation** | Đã sửa triệt để lỗi đường cắt hồ / nối thẳng ở Phase 5.1 & `/simulation` | Có (`routing_provider.py`, `SimulationLocationProvider.ts`) | **PASS** (7 kịch bản định lượng + 4 lớp bản đồ + ảnh thực tế) | Phụ thuộc mạng khi dùng FOSSGIS OSRM ngoài vùng GeoJSON cục bộ |
| **Giao diện 11 trang (Desktop & Mobile)** | Không phát hiện lỗi console, page error, API error hay tràn màn hình | N/A | **PASS** (22/22 viewport Playwright Chrome) | Kiểm thử Mobile mới chạy trên trình duyệt giả lập, cần test tay trên iPhone thật |
