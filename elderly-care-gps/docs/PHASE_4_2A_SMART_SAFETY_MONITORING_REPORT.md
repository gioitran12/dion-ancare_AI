# BÁO CÁO BÀN GIAO PHASE 4.2A – SMART SAFETY MONITORING

**Dự án:** Elderly Care – GPS Tracking Module  
**Giai đoạn:** Phase 4.2A – Giám sát An toàn Chủ động, Cảnh báo Vắng nhà Quá lâu, Trung tâm Cảnh báo & Web Push  
**Ngày hoàn thành:** 14/12/2026  

---

## 1. Tổng quan chức năng

Phase 4.2A mở rộng GPS Module từ theo dõi thụ động sang **giám sát an toàn chủ động**, cho phép người thân:
- Thiết lập vùng **NHÀ RIÊNG chính (Primary HOME)** và bật/tắt độc lập cảnh báo rời vùng, trở về, vắng nhà quá lâu và mất tín hiệu GPS.
- Tự động phát hiện và cảnh báo khi người cao tuổi **vắng nhà quá thời gian cấu hình** (30 phút / 1 / 2 / 3 / 4 tiếng hoặc tùy chỉnh, mặc định 3 tiếng = 180 phút).
- Quản lý tập trung toàn bộ cảnh báo tại **Alert Center (`/alerts`)** theo vòng đời `NEW → ACKNOWLEDGED → RESOLVED | CANCELLED` kèm ghi chú xử lý và dấu vết người thực hiện.
- Nhận thông báo theo thời gian thực qua **WebSocket In-App** và **Web Push VAPID miễn phí** (`pywebpush` + Service Worker).

---

## 2. Kiến trúc hệ thống

Toàn bộ chức năng mới tuân thủ nghiêm ngặt kiến trúc **Modular & API-first** (chuẩn hóa theo `elderly_id`, `device_id`, `user_id`, có OpenAPI 3.1.0 đầy đủ, không để hệ thống chính truy cập trực tiếp SQLite):

```
POST /api/v1/gps/locations (hoặc /locations/batch)
  → LocationService (lưu nguyên bản GPS gốc)
  → GeofenceService.evaluate_location (Phase 4.1 — giữ nguyên không viết lại)
  → SafetyMonitoringService
      ├─ handle_geofence_events(): tạo Alert INFO + mở/đóng AbsenceSession trên HOME chính
      ├─ on_valid_location_received(): cập nhật last_valid_location_at, GPS_SIGNAL_RECOVERED
      └─ check_due_absences(): chạy khi nhận GPS, khi đọc API, định kỳ 60s và khi Backend khởi động lại
  → AlertService (idempotent theo event_id, phân phối tới người thân được cấp quyền)
      ├─ PushService (VAPID Web Push miễn phí, tự vô hiệu hóa subscription 404/410)
      └─ WebSocketManager.broadcast_event("ALERT_CREATED", elderly_id, device_id, ...)
```

---

## 3. Logic Geofence Exit / Enter

- Tái sử dụng hoàn toàn `GeofenceService` của Phase 4.1 (Haversine + `accuracy_m` + Entry/Exit Buffer thích nghi + Movement Hysteresis nhiều mẫu & thời gian xác nhận).
- Mọi sự kiện `GEOFENCE_EXIT` và `GEOFENCE_ENTER` đã xác nhận đều được chuyển vào **Central Alert System** với mức độ ưu tiên **`INFO`** (không coi mọi lần ra khỏi nhà là tình huống khẩn cấp `CRITICAL`).
- Người thân có thể bật/tắt riêng `alert_on_exit` và `alert_on_enter` cho từng vùng.

---

## 4. Logic Prolonged Absence (Vắng nhà quá lâu)

1. Chỉ vùng được đánh dấu **`is_primary_home = True`** mới được dùng để tính Prolonged Absence; hệ thống tự động đảm bảo mỗi thiết bị chỉ có tối đa 1 HOME chính.
2. Khi nhận sự kiện `GEOFENCE_EXIT` đã xác nhận từ HOME chính và `prolonged_absence_enabled = True`:
   - Tạo `AbsenceSession` lưu trong SQLite: `started_at`, `due_at = started_at + max_absence_minutes`, `status = ACTIVE`, `last_valid_location_at`.
3. Khi nhận `GEOFENCE_ENTER` trở về HOME chính:
   - Kết thúc phiên (`status = RETURNED`), tính `actual_absence_minutes`. Nếu về trước `due_at`, **không tạo cảnh báo `PROLONGED_ABSENCE`**.
4. Khi đến hạn (`now ≥ due_at`):
   - Nếu GPS còn tươi và xác nhận vẫn `OUTSIDE` (và chưa có `candidate_state == INSIDE`): phát **đúng 1 cảnh báo `PROLONGED_ABSENCE`** (`severity = WARNING`, `event_id` xác định chống trùng), chuyển phiên sang `OVERDUE_ALERTED`.
   - Nếu GPS bị mất tín hiệu (`age > stale_timeout_sec`): chuyển phiên sang **`PENDING_VERIFICATION`**, phát `GPS_SIGNAL_LOST` (nếu bật), **tuyệt đối không tạo `PROLONGED_ABSENCE` giả**. Khi GPS phục hồi: nếu vẫn ngoài nhà mới phát `PROLONGED_ABSENCE`; nếu đã về nhà thì đóng `RETURNED` mà không cảnh báo vắng nhà giả.
5. **Bền vững qua khởi động lại Backend:** Không dùng `setTimeout` trong RAM; `lifespan()` gọi `SafetyMonitoringService.check_due_absences()` ngay khi khởi động và theo vòng lặp nền 60 giây.
6. **Đổi vùng HOME chính khi đang có phiên vắng nhà:** Tự động đóng phiên của HOME cũ sang `CANCELLED` để không bao giờ trùng lặp phiên.

---

## 5. Cách tính thời gian vắng nhà

- **Thời gian đã vắng (`elapsed_minutes`):** `(returned_at hoặc now_utc) - started_at` tính theo phút.
- **Thời gian còn lại (`remaining_minutes`):** `due_at - now_utc` khi phiên đang `ACTIVE` hoặc `PENDING_VERIFICATION`.
- **Phân biệt với mất tín hiệu GPS:** Dashboard tách bạch rõ `presence_status` (`AT_HOME` / `AWAY_FROM_HOME` / `UNKNOWN`) và `gps_signal_status` (`UPDATING` / `STALE` / `NO_DATA`) cùng `signal_age_minutes`.

---

## 6. Cơ chế chống cảnh báo giả

- Không tạo `GEOFENCE_EXIT` giả khi mất tín hiệu GPS hoặc sai số lớn (`accuracy_m > max_accuracy_m` hoặc `≥ radius_m`).
- Không tạo `PROLONGED_ABSENCE` giả khi GPS đang mất cập nhật (`PENDING_VERIFICATION`) hoặc khi người cao tuổi vừa có mẫu đầu tiên về nhà đang chờ xác nhận Hysteresis (`candidate_state == INSIDE`).
- Khóa duy nhất `event_id` ở mức SQLite `UNIQUE` ngăn cảnh báo trùng lặp khi kiểm tra định kỳ, đồng bộ Offline batch hoặc WebSocket reconnect.

---

## 7. Central Alert System (`/alerts`)

- Lưu trữ tập trung các sự kiện `GEOFENCE_EXIT`, `GEOFENCE_ENTER`, `PROLONGED_ABSENCE`, `GPS_SIGNAL_LOST`, `GPS_SIGNAL_RECOVERED` (và sẵn sàng cho `EMERGENCY_SOS`, `UNUSUAL_ACTIVITY`, `ROUTE_DEVIATION`).
- Phân loại mức độ `INFO` / `WARNING` / `CRITICAL` và vòng đời `NEW` → `ACKNOWLEDGED` → `RESOLVED` | `CANCELLED`.
- Giao diện `/alerts`: KPI tổng hợp, lọc theo thiết bị/loại/trạng thái/ngày, tìm kiếm, Timeline, chi tiết kèm bản đồ vị trí + vòng sai số, ghi chú xử lý, dấu vết người tiếp nhận/xử lý và xuất CSV.

---

## 8. Web Push và giới hạn nền tảng

- Triển khai chuẩn **VAPID Web Push miễn phí** bằng `pywebpush==2.0.3` + Service Worker (`frontend/public/sw-push.js`) + lưu bảng `push_subscriptions`.
- Tự động vô hiệu hóa subscription hết hạn khi Push Service trả HTTP `404`/`410` (`is_active = False`, `last_status = EXPIRED_410`) và chuyển trạng thái người nhận sang `PUSH_EXPIRED`, vẫn lưu cảnh báo đầy đủ trong Alert Center.
- **Giới hạn iPhone Safari:** Trên iOS 16.4+, Web Push chỉ hoạt động khi người dùng thêm Web App vào Màn hình chính (*Chia sẻ → Thêm vào MH chính*) và cấp quyền Thông báo; ngoài ra Safari Web không đảm bảo lấy GPS nền khi khóa màn hình. Không dùng SMS hay dịch vụ trả phí.

---

## 9. Database và API

- **Alembic migration:** `backend/migrations/versions/0002_phase4_2a_smart_safety.py`.
- **Bảng mới:** `absence_sessions`, `alerts`, `alert_recipients`, `push_subscriptions` + 4 cột bổ sung trên `geofences` (`is_primary_home`, `prolonged_absence_enabled`, `max_absence_minutes`, `signal_lost_alert_enabled`). Không sửa hoặc xóa dữ liệu GPS gốc.
- **OpenAPI 3.1.0:** Cập nhật đầy đủ **48 endpoints** tại `docs/openapi.json` và tài liệu `docs/API_INTEGRATION.md`.

---

## 10. Các file đã tạo và sửa

### Tạo mới
- `backend/migrations/versions/0002_phase4_2a_smart_safety.py`
- `backend/app/schemas/safety.py`
- `backend/app/services/push_service.py`
- `backend/app/services/alert_service.py`
- `backend/app/services/safety_monitoring_service.py`
- `backend/app/api/v1/safety.py`
- `backend/tests/test_phase4_2a_smart_safety.py`
- `frontend/public/sw-push.js`
- `frontend/src/utils/webPush.ts`
- `frontend/src/pages/AlertsPage.tsx`
- `research/phase4_2a_validation/synthetic_absence_sessions.csv`
- `research/phase4_2a_validation/synthetic_safety_alerts.csv`
- `docs/PHASE_4_2A_SMART_SAFETY_MONITORING_REPORT.md`

### Chỉnh sửa
- `backend/requirements.txt`, `backend/app/models/models.py`, `backend/app/models/__init__.py`
- `backend/app/schemas/geofence.py`, `backend/app/services/geofence_service.py`
- `backend/app/api/v1/locations.py`, `backend/app/main.py`, `backend/tests/test_phase4_1_geofencing.py`
- `frontend/src/types/gps.ts`, `frontend/src/services/api.ts`, `frontend/src/App.tsx`, `frontend/src/layouts/AppLayout.tsx`
- `frontend/src/pages/GeofencesPage.tsx`, `frontend/src/pages/DashboardPage.tsx`
- `docs/API_INTEGRATION.md`, `docs/openapi.json`

---

## 11. Kết quả kiểm thử

- **Backend `pytest`:** **34/34 PASS** (bao gồm toàn bộ **20 kịch bản bắt buộc** của Phase 4.2A dùng dữ liệu Synthetic tách biệt hoàn toàn với dữ liệu GPS thật).
- **Frontend `vitest`:** **16/16 PASS**.
- **TypeScript & Vite Production Build (`tsc -b && vite build`):** **PASS** (0 lỗi).
- **Kiểm thử thực tế trên Chrome (Desktop 1440×900 & iPhone 390×844):** **0 lỗi Console / PageError**.
- **Dữ liệu CSV kiểm thử (Synthetic):**
  - `research/phase4_2a_validation/synthetic_absence_sessions.csv`
  - `research/phase4_2a_validation/synthetic_safety_alerts.csv`

---

## 12. Ảnh giao diện Desktop & iPhone

- Desktop `/alerts` (1440×900): `docs/screenshots/phase4_2a_alerts_desktop.png`
- iPhone `/alerts` (390×844): `docs/screenshots/phase4_2a_alerts_iphone.png`
- Desktop `/dashboard` tích hợp HOME Absence (1440×900): `docs/screenshots/phase4_2a_dashboard_desktop.png`

---

## 13. Những chức năng còn hạn chế

1. Chưa kiểm thử thực tế nhận Web Push trực tiếp từ máy chủ Apple APNs trên iPhone vật lý (đã kiểm thử đầy đủ đăng ký subscription, VAPID key generation và xử lý HTTP 410 hết hạn ở Backend).
2. Khi chạy trên trình duyệt Safari iPhone và khóa màn hình, hệ điều hành có thể tạm dừng GPS dẫn tới trạng thái `STALE` / `PENDING_VERIFICATION` cho tới khi màn hình được mở lại.
3. Chưa có nút SOS khẩn cấp vật lý/trên app (dành cho Phase 4.2B).

---

## 14. Hướng tích hợp SOS ở Phase 4.2B

Central Alert System đã thiết kế sẵn enum `EMERGENCY_SOS`, mức độ `CRITICAL`, bảng `alerts` + `alert_recipients` và kênh phát `ALERT_CREATED` + Web Push `requireInteraction: true`:
- Chỉ cần bổ sung endpoint `POST /api/v1/gps/sos` (nhận tọa độ + độ chính xác + cờ khẩn cấp từ người cao tuổi) gọi trực tiếp `AlertService.create_alert(..., source_type="SOS", alert_type="EMERGENCY_SOS", severity="CRITICAL")` là toàn bộ Alert Center, Dashboard, WebSocket và Web Push tự động hoạt động đồng bộ.

---

## 15. Khả năng tích hợp với hệ thống Elderly Care chính

- Hệ thống chính (Java Spring Boot, Python, Node.js, Flutter) chỉ cần gọi các REST API `/api/v1/gps/absence/*`, `/api/v1/gps/alerts/*`, `/api/v1/gps/push/*` và lắng nghe sự kiện `ALERT_CREATED` qua WebSocket (có đầy đủ `elderly_id`, `device_id`, `user_id`, `event_id`).
- Có thể thay thế hoàn toàn giao diện React mẫu bằng ứng dụng chính mà giữ nguyên 100% logic giám sát an toàn ở Backend GPS Module.
