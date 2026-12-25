# Tài liệu Tích hợp API — Elderly Care GPS Tracking Module (API-First)

Tài liệu hợp đồng tích hợp dành cho nhóm phát triển **Hệ thống Elderly Care chính** (Java Spring Boot, Python, Node.js/Web, Flutter Mobile, Android/iOS Native).

**Nguyên tắc kiến trúc bắt buộc:**
1. **Độc lập hoàn toàn (Modular & API-first):** GPS Module có REST API và WebSocket riêng, không phụ thuộc giao diện React mẫu. Hệ thống chính có thể thay đổi Frontend hoặc Backend mà không phải viết lại bất kỳ thuật toán GPS nào (Kalman, RTS Smoother, DriftGuard, HMM Map Matching, Geofencing).
2. **Không truy cập trực tiếp SQLite:** Mọi thao tác đọc/ghi dữ liệu vị trí, thiết bị, phân tích và vùng an toàn phải đi qua REST API / WebSocket có xác thực.
3. **Chuẩn hóa định danh:** Thống nhất theo 3 khóa liên kết giữa hệ thống chính và GPS Module:
   - `elderly_id` *(lưu tại `external_device_id` khi đăng ký thiết bị, tự động trả về trong Geofence & WebSocket envelope)*
   - `device_id` *(UUID duy nhất của thiết bị định vị trong GPS Module)*
   - `user_id` *(ID tài khoản người thân / quản trị có quyền truy cập thiết bị)*
4. **Hợp đồng OpenAPI/Swagger chuẩn:** [openapi.json](openapi.json) · Swagger UI trực tiếp tại `GET /docs` · ReDoc tại `GET /redoc`.

---

## 1. Base URL & Giao thức

| Môi trường | REST API Base URL | WebSocket URL |
|---|---|---|
| Local Dev (HTTP) | `http://127.0.0.1:8000/api/v1` | `ws://127.0.0.1:8000/ws/v1/gps/{device_id}?ticket=<ws_ticket>` |
| Production / LAN HTTPS | `https://<gps-host>/api/v1` | `wss://<gps-host>/ws/v1/gps/{device_id}?ticket=<ws_ticket>` |

---

## 2. Xác thực & Phân quyền (Authentication & Authorization)

Hỗ trợ 2 loại Bearer Token (`Authorization: Bearer <token>`):

1. **User JWT** (`POST /api/v1/auth/login`): Dùng cho Backend hệ thống chính hoặc ứng dụng Người thân (`caregiver` / `admin`) để tạo/sửa thiết bị, quản lý vùng an toàn, xem lịch sử, phân tích thuật toán và xin `ws-ticket`.
2. **Scoped Device Sender Token** (`POST /api/v1/gps/devices/{device_id}/pair` với `mode="claim"`): Chỉ được phép gửi GPS, heartbeat và start/stop tracking cho đúng 1 `device_id`. Không đọc được lịch sử hay sửa vùng an toàn; thu hồi tức thì qua `/revoke`.

> **Bảo mật WebSocket:** Không truyền JWT dài hạn trên URL. Gọi `POST /api/v1/auth/ws-ticket` (Bearer User JWT) để lấy `ticket` dùng 1 lần (hết hạn sau 30 giây), sau đó mở kết nối WebSocket với `?ticket=<ticket>`.

---

## 3. Danh mục đầy đủ REST API Contract

### 3.1. System & Auth
| Method | Endpoint | Quyền | Mô tả |
|---|---|---|---|
| `GET` | `/api/v1/gps/health` | Public | Kiểm tra trạng thái dịch vụ & DB |
| `POST` | `/api/v1/auth/login` | Public | Đăng nhập nhận User JWT |
| `POST` | `/api/v1/auth/logout` | User JWT | Thu hồi token hiện tại |
| `GET` | `/api/v1/auth/me` | User JWT | Thông tin `user_id`, `role` |
| `POST` | `/api/v1/auth/ws-ticket` | `view` | Cấp ticket ngắn hạn 1 lần cho WebSocket |

### 3.2. Devices & Tracking
| Method | Endpoint | Quyền | Mô tả |
|---|---|---|---|
| `POST` | `/api/v1/gps/devices` | User JWT | Đăng ký thiết bị, ánh xạ `external_device_id` = `elderly_id` |
| `GET` | `/api/v1/gps/devices` | User JWT | Danh sách thiết bị được phân quyền (`?is_simulated=false`) |
| `GET` | `/api/v1/gps/devices/{device_id}` | `view` | Chi tiết thiết bị + trạng thái live |
| `PATCH` | `/api/v1/gps/devices/{device_id}` | `manage` | Cập nhật tên / `external_device_id` |
| `DELETE` | `/api/v1/gps/devices/{device_id}` | `manage` | Xóa thiết bị |
| `POST` | `/api/v1/gps/devices/{device_id}/pair` | `manage` / Public claim | Tạo mã ghép nối / Claim Device Token / Cấp quyền `user_id` |
| `POST` | `/api/v1/gps/devices/{device_id}/heartbeat` | `send` | Cập nhật trạng thái ONLINE |
| `POST` | `/api/v1/gps/devices/{device_id}/revoke` | `manage` | Thu hồi quyền & vô hiệu hóa Device Token |
| `POST` | `/api/v1/gps/tracking/start` | `send` | Bắt đầu phiên chia sẻ vị trí |
| `POST` | `/api/v1/gps/tracking/stop` | `send` | Dừng phiên chia sẻ vị trí |
| `GET` | `/api/v1/gps/tracking/status/{device_id}` | `view` | Trạng thái kết nối / chia sẻ / độ tươi vị trí |

### 3.3. Locations & GPS Analysis Lab (Phase 1 & Phase 2)
| Method | Endpoint | Quyền | Mô tả |
|---|---|---|---|
| `POST` | `/api/v1/gps/locations` | `send` | Gửi 1 bản ghi GPS (tự động đánh giá Geofence + phát WS) |
| `POST` | `/api/v1/gps/locations/batch` | `send` | Đồng bộ lô bản ghi Offline (tối đa 200, idempotent theo `event_id`) |
| `GET` | `/api/v1/gps/devices/{device_id}/locations/latest` | `view` | Vị trí mới nhất |
| `GET` | `/api/v1/gps/devices/{device_id}/locations/history` | `view` | Lịch sử phân trang (`from`, `to`, `mode=raw\|filtered`) |
| `GET` | `/api/v1/gps/devices/{device_id}/locations/summary` | `view` | Thống kê quãng đường, sai số, outlier |
| `GET` | `/api/v1/gps/devices/{device_id}/locations/export` | `view` | Xuất CSV UTF-8 |
| `POST` | `/api/v1/gps/analysis/compare` | `view` | Chạy so sánh các thuật toán (`kalman_adaptive`, `kalman_rts_smoother`, `map_matching`, ...) |
| `POST` | `/api/v1/gps/analysis/export` | `view` | Xuất kết quả phân tích CSV / JSON |

### 3.4. Geofencing & Safe Zone Management (Phase 4.1)
| Method | Endpoint | Quyền | Mô tả |
|---|---|---|---|
| `POST` | `/api/v1/gps/geofences` | `manage` | Tạo vùng an toàn mới (`HOME`, `HOSPITAL`, `PARK`, `FAMILY`, `CUSTOM`) |
| `GET` | `/api/v1/gps/geofences` | `view` | Danh sách vùng an toàn (`?device_id=...&is_active=true`) |
| `GET` | `/api/v1/gps/geofences/summary/{device_id}` | `view` | Tổng hợp trạng thái vùng (`INSIDE/OUTSIDE/UNCERTAIN/UNKNOWN`) + số cảnh báo chưa xem |
| `GET` | `/api/v1/gps/geofences/{geofence_id}` | `view` | Chi tiết vùng an toàn |
| `PATCH` | `/api/v1/gps/geofences/{geofence_id}` | `manage` | Cập nhật tọa độ, bán kính, tham số Hysteresis |
| `PATCH` | `/api/v1/gps/geofences/{geofence_id}/toggle` | `manage` | Tạm dừng / bật lại giám sát vùng |
| `DELETE` | `/api/v1/gps/geofences/{geofence_id}` | `manage` | Xóa vùng an toàn |
| `GET` | `/api/v1/gps/geofences/events` | `view` | Lịch sử sự kiện `GEOFENCE_ENTER` / `GEOFENCE_EXIT` có lọc |
| `GET` | `/api/v1/gps/geofences/events/export` | `view` | Xuất lịch sử sự kiện Geofencing dạng CSV UTF-8 BOM |
| `PATCH` | `/api/v1/gps/geofences/events/{event_row_id}/acknowledge` | `view` | Đánh dấu cảnh báo đã xem |

### 3.5. Smart Safety Monitoring, Central Alert Center & Web Push (Phase 4.2A)
| Method | Endpoint | Quyền | Mô tả |
|---|---|---|---|
| `GET` | `/api/v1/gps/absence/{device_id}/status` | `view` | Trạng thái ở nhà / vắng nhà, thời gian đã vắng, thời gian còn lại, trạng thái GPS |
| `PATCH` | `/api/v1/gps/absence/{device_id}/config` | `manage` | Cập nhật HOME chính, thời gian vắng nhà tối đa (`max_absence_minutes`), bật/tắt cảnh báo |
| `GET` | `/api/v1/gps/absence/{device_id}/sessions` | `view` | Lịch sử các phiên vắng nhà |
| `GET` | `/api/v1/gps/absence/{device_id}/sessions/export` | `view` | Xuất lịch sử phiên vắng nhà (CSV UTF-8 BOM) |
| `GET` | `/api/v1/gps/alerts` | `view` | Danh sách cảnh báo tập trung (`device_id`, `elderly_id`, `alert_type`, `severity`, `status`, `q`, `from`, `to`) |
| `GET` | `/api/v1/gps/alerts/stats` | `view` | Số liệu tổng hợp (tổng, mới, chưa tiếp nhận, đang xử lý, đã giải quyết, chưa đọc) |
| `GET` | `/api/v1/gps/alerts/{alert_id}` | `view` | Chi tiết cảnh báo kèm danh sách người nhận & trạng thái gửi Push |
| `PATCH` | `/api/v1/gps/alerts/{alert_id}/read` | `view` | Đánh dấu đã đọc theo từng tài khoản |
| `PATCH` | `/api/v1/gps/alerts/{alert_id}/acknowledge` | `view` | Tiếp nhận cảnh báo (`NEW → ACKNOWLEDGED`) |
| `PATCH` | `/api/v1/gps/alerts/{alert_id}/resolve` | `manage` | Đánh dấu đã xử lý (`RESOLVED`) kèm `resolution_note` |
| `GET` | `/api/v1/gps/alerts/export` | `view` | Xuất danh sách cảnh báo (CSV UTF-8 BOM) |
| `GET` | `/api/v1/gps/push/config` | User JWT | Lấy VAPID Public Key, trạng thái server và danh sách subscription |
| `POST` | `/api/v1/gps/push/subscribe` | User JWT | Đăng ký Web Push Subscription (`endpoint`, `p256dh`, `auth`) |
| `POST` | `/api/v1/gps/push/unsubscribe` | User JWT | Hủy đăng ký Push Subscription |
| `PATCH` | `/api/v1/gps/push/toggle` | User JWT | Bật / tạm tắt thông báo Push cho tài khoản |

### 3.6. GPS Scenario Builder & Sandbox Evaluation — Admin/Dev (Phase 5)
> **Cô lập dữ liệu bắt buộc:** Mọi endpoint dưới `/api/v1/scenarios/*` chỉ dành cho quyền `admin` (`403 Forbidden` đối với `caregiver`/`elderly`), lưu trong bảng tách biệt (`scenarios`, `scenario_runs`) với `is_simulated=true`, `sandbox_only=true` và **không bao giờ** ghi vào bảng `location_records`, `alerts`, hay gửi Web Push thật.

| Method | Endpoint | Quyền | Mô tả |
|---|---|---|---|
| `POST` | `/api/v1/scenarios/route` | `admin` | Tính tuyến bám đường thực tế qua `RoutingProviderInterface` (`local_osm_astar`, `osrm`, `auto`); trả rõ `ROUTED / NO_ROUTE / PROVIDER_UNAVAILABLE`, không tự nối đường thẳng ngầm |
| `POST` | `/api/v1/scenarios` | `admin` | Tạo & lưu kịch bản hành trình (waypoint, cấu hình thời gian, tham số nhiễu, seed, tuyến bám đường) |
| `GET` | `/api/v1/scenarios` | `admin` | Liệt kê kịch bản đã lưu |
| `GET` | `/api/v1/scenarios/{scenario_id}` | `admin` | Chi tiết kịch bản kèm danh sách các lần sinh dữ liệu (`runs`) |
| `PATCH` | `/api/v1/scenarios/{scenario_id}` | `admin` | Cập nhật kịch bản |
| `DELETE` | `/api/v1/scenarios/{scenario_id}` | `admin` | Xóa kịch bản và toàn bộ `scenario_runs` liên quan |
| `POST` | `/api/v1/scenarios/{scenario_id}/generate` | `admin` | Sinh tập `Ground Truth` + `Simulated Raw GPS` (tái lập 100% theo `random_seed`) |
| `GET` | `/api/v1/scenarios/{scenario_id}/runs/{run_id}` | `admin` | Chi tiết một lần chạy (Ground Truth, Simulated Raw, thống kê, cảnh báo vận tốc) |
| `DELETE` | `/api/v1/scenarios/{scenario_id}/runs/{run_id}` | `admin` | Xóa một lần chạy cụ thể |
| `POST` | `/api/v1/scenarios/{scenario_id}/runs/{run_id}/compare` | `admin` | Benchmark 9 thuật toán lọc GPS với **Ground Truth** thật của kịch bản (RMSE, MAE, P95, Distance Error) |
| `POST` | `/api/v1/scenarios/{scenario_id}/runs/{run_id}/sandbox-safety` | `admin` | Chạy đánh giá Geofencing + Prolonged Absence + Signal Loss thuần bộ nhớ (**SANDBOX MODE**, 0 cảnh báo thật, 0 Web Push) |
| `GET` | `/api/v1/scenarios/{scenario_id}/runs/{run_id}/export` | `admin` | Xuất dữ liệu mô phỏng (`?format=csv|json|gpx&track=simulated|ground_truth|both`) kèm nhãn `[SIMULATED]` |
| `DELETE` | `/api/v1/scenarios/simulation/purge` | `admin` | Dọn sạch toàn bộ dữ liệu mô phỏng (giữ nguyên 100% dữ liệu GPS thật) |

---

## 4. Ví dụ Request / Response Contract

### 4.1. Gửi vị trí GPS (`POST /api/v1/gps/locations`)
**Request:**
```json
{
  "schema_version": 1,
  "event_id": "a6f7f818-5f8d-4189-a2f2-65a6be5c4102",
  "device_id": "912e3818-28ae-4e0b-bcd3-8f4eee9fa056",
  "session_id": null,
  "source": "flutter_ios",
  "latitude": 21.028512,
  "longitude": 105.854218,
  "accuracy_m": 8.5,
  "altitude_m": 14.0,
  "speed_mps": 1.15,
  "heading_deg": 92.0,
  "recorded_at": "2026-12-14T08:30:00Z"
}
```
**Response (`201 Created`):**
```json
{
  "accepted": true,
  "duplicate": false,
  "is_latest": true,
  "record": {
    "id": "rec-uuid",
    "event_id": "a6f7f818-5f8d-4189-a2f2-65a6be5c4102",
    "device_id": "912e3818-28ae-4e0b-bcd3-8f4eee9fa056",
    "quality_status": "EXCELLENT",
    "is_outlier": false,
    "is_simulated": false,
    "recorded_at": "2026-12-14T08:30:00+00:00",
    "received_at": "2026-12-14T08:30:01+00:00"
  },
  "message": "Đã tiếp nhận bản ghi vị trí."
}
```

### 4.2. Tạo vùng an toàn (`POST /api/v1/gps/geofences`)
**Request:**
```json
{
  "device_id": "912e3818-28ae-4e0b-bcd3-8f4eee9fa056",
  "name": "Nhà riêng Ông Nội",
  "category": "HOME",
  "center_latitude": 21.028500,
  "center_longitude": 105.854200,
  "radius_m": 120.0,
  "alert_on_enter": true,
  "alert_on_exit": true,
  "enter_confirm_samples": 2,
  "exit_confirm_samples": 2,
  "confirm_duration_sec": 10.0,
  "max_accuracy_m": 50.0,
  "stale_timeout_sec": 300.0
}
```
**Response (`201 Created`):**
```json
{
  "id": "gf-uuid",
  "device_id": "912e3818-28ae-4e0b-bcd3-8f4eee9fa056",
  "elderly_id": "ELDER_001",
  "device_name": "iPhone Ông Nội",
  "name": "Nhà riêng Ông Nội",
  "category": "HOME",
  "radius_m": 120.0,
  "area_m2": 45238.9,
  "effective_entry_buffer_m": 12.0,
  "effective_exit_buffer_m": 18.0,
  "is_active": true,
  "created_by_user_id": "user-uuid",
  "state": {
    "current_state": "UNKNOWN",
    "effective_state": "UNKNOWN",
    "is_stale": true
  }
}
```

---

## 5. Unified Event Schema (WebSocket)

Mọi sự kiện phát ra từ `/ws/v1/gps/{device_id}?ticket=<ticket>` đều tuân thủ **1 cấu trúc Envelope thống nhất** để hệ thống chính dễ dàng định tuyến theo `elderly_id`, `device_id`, `user_id`:

```json
{
  "event_id": "gf:gf-uuid:loc-evt-uuid:GEOFENCE_EXIT",
  "event_type": "GEOFENCE_EXIT",
  "schema_version": 1,
  "device_id": "912e3818-28ae-4e0b-bcd3-8f4eee9fa056",
  "elderly_id": "ELDER_001",
  "user_id": "user-uuid-or-null",
  "timestamp": "2026-12-14T08:35:12.104000+00:00",
  "payload": {
    "geofence_event": {
      "id": "row-uuid",
      "event_id": "gf:gf-uuid:loc-evt-uuid:GEOFENCE_EXIT",
      "geofence_id": "gf-uuid",
      "geofence_name": "Nhà riêng Ông Nội",
      "geofence_category": "HOME",
      "device_id": "912e3818-28ae-4e0b-bcd3-8f4eee9fa056",
      "elderly_id": "ELDER_001",
      "event_type": "GEOFENCE_EXIT",
      "latitude": 21.030500,
      "longitude": 105.854200,
      "accuracy_m": 8.2,
      "distance_to_center_m": 222.4,
      "confidence_status": "CONFIRMED",
      "confirmation_details": "Xác nhận 2 mẫu liên tiếp trong 12.0s (INSIDE → OUTSIDE)...",
      "recorded_at": "2026-12-14T08:35:11+00:00",
      "acknowledged": false
    }
  }
}
```

**Danh sách `event_type` chuẩn:**
- `LOCATION_UPDATED`: Cập nhật tọa độ mới nhất + trạng thái thiết bị.
- `GEOFENCE_EXIT`: Người cao tuổi đã rời khỏi vùng an toàn (đã qua xác nhận Hysteresis).
- `GEOFENCE_ENTER`: Người cao tuổi đã trở về / đi vào vùng an toàn.
- `ALERT_CREATED`: Cảnh báo mới từ Central Alert System (`PROLONGED_ABSENCE`, `GPS_SIGNAL_LOST`, `GPS_SIGNAL_RECOVERED`, `GEOFENCE_EXIT`, `GEOFENCE_ENTER`, sẵn sàng cho `EMERGENCY_SOS`).
- `TRACKING_STARTED`, `TRACKING_STOPPED`: Bắt đầu / dừng chia sẻ vị trí.
- `CONNECTION_STATUS_CHANGED`, `DEVICE_STATUS_CHANGED`: Thay đổi trạng thái kết nối / quyền.

> **Idempotency:** Hệ thống chính nên khử trùng sự kiện theo trường `event_id` khi WebSocket tự kết nối lại.

---

## 6. Mã lỗi HTTP chuẩn

| Status | Ý nghĩa |
|---|---|
| `400` | Tham số nghiệp vụ không hợp lệ (vượt batch size, mã ghép nối hết hạn) |
| `401` | Thiếu / sai / hết hạn Bearer Token |
| `403` | Không có quyền trên `device_id` hoặc token đã bị thu hồi |
| `404` | Không tìm thấy `device_id` / `geofence_id` / `event_id` |
| `409` | Trùng `external_device_id` (`elderly_id`) |
| `422` | Sai định dạng Pydantic (tọa độ ngoài WGS84, bán kính < 20 m, timestamp lỗi) |
| `429` | Vượt giới hạn rate limit |

---

## 7. Hướng dẫn tích hợp đa nền tảng

### 7.1. Java (Java 17+ `HttpClient` / Spring Boot Backend)

```java
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Instant;
import java.util.UUID;

public class GpsModuleClient {
    private static final String BASE_URL = "http://127.0.0.1:8000/api/v1";
    private final HttpClient http = HttpClient.newHttpClient();

    public String createSafeZone(String jwt, String deviceId, String name, double lat, double lon, double radiusM) throws Exception {
        String body = """
            {
              "device_id": "%s",
              "name": "%s",
              "category": "HOME",
              "center_latitude": %f,
              "center_longitude": %f,
              "radius_m": %f,
              "enter_confirm_samples": 2,
              "exit_confirm_samples": 2,
              "confirm_duration_sec": 10.0
            }
            """.formatted(deviceId, name, lat, lon, radiusM);

        HttpRequest req = HttpRequest.newBuilder()
            .uri(URI.create(BASE_URL + "/gps/geofences"))
            .header("Authorization", "Bearer " + jwt)
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(body))
            .build();

        HttpResponse<String> res = http.send(req, HttpResponse.BodyHandlers.ofString());
        if (res.statusCode() != 201) {
            throw new RuntimeException("Create geofence failed: " + res.statusCode() + " " + res.body());
        }
        return res.body();
    }

    public String sendLocation(String deviceToken, String deviceId, double lat, double lon, double accM) throws Exception {
        String body = """
            {
              "schema_version": 1,
              "event_id": "%s",
              "device_id": "%s",
              "source": "java_backend_bridge",
              "latitude": %f,
              "longitude": %f,
              "accuracy_m": %f,
              "recorded_at": "%s"
            }
            """.formatted(UUID.randomUUID(), deviceId, lat, lon, accM, Instant.now().toString());

        HttpRequest req = HttpRequest.newBuilder()
            .uri(URI.create(BASE_URL + "/gps/locations"))
            .header("Authorization", "Bearer " + deviceToken)
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(body))
            .build();
        return http.send(req, HttpResponse.BodyHandlers.ofString()).body();
    }
}
```

---

### 7.2. Python (`requests` + `websockets` — AI / Backend Service)

```python
import asyncio
import json
import uuid
from datetime import datetime, timezone
import requests
import websockets

BASE_URL = "http://127.0.0.1:8000/api/v1"
WS_BASE = "ws://127.0.0.1:8000/ws/v1"

# 1. Đăng nhập lấy User JWT
login = requests.post(
    f"{BASE_URL}/auth/login",
    json={"username": "caregiver", "password": "Caregiver123!"},
    timeout=10,
).json()
headers = {"Authorization": f"Bearer {login['access_token']}"}

# 2. Lấy trạng thái vùng an toàn của thiết bị
device_id = "912e3818-28ae-4e0b-bcd3-8f4eee9fa056"
summary = requests.get(f"{BASE_URL}/gps/geofences/summary/{device_id}", headers=headers, timeout=10).json()
print("Elderly ID:", summary["elderly_id"], "| Inside:", summary["inside_count"], "| Alerts:", summary["unacknowledged_alerts"])

# 3. Lắng nghe sự kiện WebSocket realtime (LOCATION_UPDATED, GEOFENCE_EXIT, GEOFENCE_ENTER)
async def listen_events():
    ticket = requests.post(
        f"{BASE_URL}/auth/ws-ticket",
        json={"device_id": device_id},
        headers=headers,
        timeout=10,
    ).json()["ticket"]

    async with websockets.connect(f"{WS_BASE}/gps/{device_id}?ticket={ticket}") as ws:
        async for raw in ws:
            ev = json.loads(raw)
            if ev["event_type"] in ("GEOFENCE_EXIT", "GEOFENCE_ENTER"):
                print(f"[{ev['event_type']}] elderly={ev['elderly_id']} payload={ev['payload']}")

# asyncio.run(listen_events())
```

---

### 7.3. JavaScript / TypeScript (Web App / Node.js)

```ts
const API_BASE = 'https://localhost:5173/api/v1';

export async function subscribeDeviceEvents(jwt: string, deviceId: string, onEvent: (ev: any) => void) {
  const ticketRes = await fetch(`${API_BASE}/auth/ws-ticket`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${jwt}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ device_id: deviceId }),
  });
  const { ticket } = await ticketRes.json();

  const wsUrl = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/v1/gps/${deviceId}?ticket=${encodeURIComponent(ticket)}`;
  const ws = new WebSocket(wsUrl);
  const seen = new Set<string>();

  ws.onmessage = (msg) => {
    const ev = JSON.parse(msg.data);
    if (seen.has(ev.event_id)) return; // Chống trùng khi reconnect
    seen.add(ev.event_id);
    onEvent(ev);
  };
  return ws;
}

export async function getGeofenceEvents(jwt: string, deviceId: string) {
  const res = await fetch(`${API_BASE}/gps/geofences/events?device_id=${deviceId}`, {
    headers: { Authorization: `Bearer ${jwt}` },
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}
```

---

### 7.4. Flutter / Dart (Mobile App — Android & iOS)

```dart
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

class GpsModuleApi {
  final String baseUrl; // vd: 'https://gps.yourdomain.local/api/v1'
  GpsModuleApi(this.baseUrl);

  /// 1. Gửi tọa độ từ thiết bị người cao tuổi (dùng Scoped Device Token)
  Future<void> sendGpsFix({
    required String deviceToken,
    required String deviceId,
    required double lat,
    required double lon,
    required double accuracyM,
    double? speedMps,
    double? headingDeg,
  }) async {
    final res = await http.post(
      Uri.parse('$baseUrl/gps/locations'),
      headers: {
        'Authorization': 'Bearer $deviceToken',
        'Content-Type': 'application/json',
      },
      body: jsonEncode({
        'schema_version': 1,
        'event_id': const Uuid().v4(),
        'device_id': deviceId,
        'source': 'flutter_native',
        'latitude': lat,
        'longitude': lon,
        'accuracy_m': accuracyM,
        'speed_mps': speedMps,
        'heading_deg': headingDeg,
        'recorded_at': DateTime.now().toUtc().toIso8601String(),
      }),
    );
    if (res.statusCode != 201) {
      throw Exception('GPS ingest failed: ${res.statusCode} ${res.body}');
    }
  }

  /// 2. Kết nối WebSocket nhận cảnh báo Geofencing trên App Người thân
  Future<WebSocketChannel> connectGeofenceStream({
    required String userJwt,
    required String deviceId,
    required String wsHost, // vd: 'wss://gps.yourdomain.local/ws/v1'
  }) async {
    final ticketRes = await http.post(
      Uri.parse('$baseUrl/auth/ws-ticket'),
      headers: {
        'Authorization': 'Bearer $userJwt',
        'Content-Type': 'application/json',
      },
      body: jsonEncode({'device_id': deviceId}),
    );
    final ticket = jsonDecode(ticketRes.body)['ticket'] as String;
    return WebSocketChannel.connect(
      Uri.parse('$wsHost/gps/$deviceId?ticket=$ticket'),
    );
  }
}
```


---

## 8. Smart Activity Monitoring API & Event Contract (Phase 6)

Module **Smart Activity Monitoring** cung cấp REST API và sự kiện WebSocket chuẩn hóa theo `elderly_id` và `device_id` để ứng dụng chính (Java / Python / JavaScript / Flutter) tích hợp trực tiếp mà không truy cập SQLite nội bộ.

### 8.1. REST Endpoints (Phase 6)

| Method | Endpoint | Mô tả |
|---|---|---|
| `GET` | `/api/v1/gps/activity/devices/{device_id}/current` | Trạng thái hoạt động hiện tại (`STATIONARY`, `WALKING`, `FAST_MOVING`, `UNKNOWN`, `SIGNAL_LOST`), tốc độ, thời lượng, tên địa điểm, trạng thái mất tín hiệu. |
| `GET` | `/api/v1/gps/activity/devices/{device_id}/sessions` | Danh sách phiên hoạt động theo khoảng thời gian (`from`, `to`). |
| `GET` | `/api/v1/gps/activity/devices/{device_id}/daily` | Thống kê hoạt động ngày theo múi giờ Việt Nam (`?date=YYYY-MM-DD&deduplicate_elderly=true/false`), tách biệt **Motion Distribution** và **Location Distribution**, kèm Timeline và Stay Points. |
| `GET` | `/api/v1/gps/activity/devices/{device_id}/weekly` | Tóm tắt 7 ngày kết thúc tại `?end_date=YYYY-MM-DD`. |
| `GET` | `/api/v1/gps/activity/devices/{device_id}/stay-points` | Danh sách điểm dừng chân (≥ 3 phút, loại trừ khoảng mất tín hiệu). |
| `PATCH` | `/api/v1/gps/activity/stay-points/{stay_point_id}` | Đổi tên/loại điểm dừng chân và tùy chọn lưu thành Địa điểm quen thuộc (`save_as_familiar_place: true`). |
| `GET` | `/api/v1/gps/activity/devices/{device_id}/places` | Danh sách địa điểm quen thuộc (`SavedPlace`). |
| `POST` | `/api/v1/gps/activity/places` | Tạo địa điểm quen thuộc mới (`HOME`, `PARK`, `MARKET`, `HOSPITAL`, `PHARMACY`, `RELATIVE_HOME`, `CUSTOM`). |
| `PATCH` | `/api/v1/gps/activity/places/{place_id}` | Cập nhật địa điểm quen thuộc. |
| `DELETE` | `/api/v1/gps/activity/places/{place_id}` | Xóa địa điểm quen thuộc. |
| `POST` | `/api/v1/scenarios/runs/{run_id}/evaluate-activity` | (Admin) Đánh giá Activity Recognition & Stay Points trên Ground Truth mô phỏng. |

### 8.2. WebSocket Event: `ACTIVITY_UPDATED`

Mỗi khi hệ thống cập nhật hoặc chuyển đổi phiên hoạt động từ dữ liệu GPS mới, WebSocket `/ws/v1/gps/{device_id}` phát sự kiện:

```json
{
  "schema_version": 1,
  "event_id": "evt_act_9f8b2c...",
  "event_type": "ACTIVITY_UPDATED",
  "device_id": "dev-uuid-1234",
  "timestamp": "2026-12-15T07:15:00+00:00",
  "payload": {
    "elderly_id": "ELDER_001",
    "activity_type": "WALKING",
    "activity_label_vi": "Đang đi bộ",
    "speed_kmh": 3.4,
    "duration_sec": 310.0,
    "distance_m": 295.4,
    "data_quality_score": 0.91,
    "session_id": "sess-uuid-5678",
    "transitioned": true
  }
}
```

### 8.3. Ví dụ tích hợp nhanh (Python / JavaScript / Flutter)

```python
import requests

headers = {"Authorization": f"Bearer {caregiver_jwt}"}
daily = requests.get(
    f"{BASE_URL}/api/v1/gps/activity/devices/{device_id}/daily",
    params={"date": "2026-12-15", "deduplicate_elderly": "true"},
    headers=headers,
    timeout=10,
).json()

print("Tổng quãng đường (m):", daily["total_distance_m"])
print("Đi bộ (giây):", daily["motion_distribution"]["walking_sec"])
print("Ở nhà (giây):", daily["location_distribution"]["at_home_sec"])
print("Điểm dừng chân:", len(daily["stay_points"]))
```


---

## 9. Smart Routine & Location Intelligence API (Phase 7 – Phương án B)

Module **Phase 7** cung cấp 9 REST endpoint dưới `/api/v1/gps/routine/*` để ứng dụng chính (Flutter / Java / Python / Web) đọc hồ sơ thói quen, địa điểm quen thuộc, tuyến đường thường đi, sự kiện bất thường và cài đặt cảnh báo theo **Phương án B** (tuyệt đối không cảnh báo chỉ vì đến địa điểm mới).

| Method | Endpoint | Mô tả |
|---|---|---|
| `GET` | `/api/v1/gps/routine/devices/{device_id}/overview` | Tổng quan hồ sơ thói quen (Cold Start status, lịch trình, địa điểm quen/mới, tuyến quen, sự kiện bất thường, cài đặt). |
| `POST` | `/api/v1/gps/routine/devices/{device_id}/recompute` | Học lại hồ sơ thói quen, phân cụm địa điểm và tuyến đường từ lịch sử GPS (`?lookback_days=30`). |
| `GET` | `/api/v1/gps/routine/devices/{device_id}/places` | Danh sách địa điểm phát hiện (`NEW_PLACE`, `CANDIDATE_PLACE`, `LEARNING_PLACE`, `FAMILIAR_PLACE`, `CONFIRMED_PLACE`, `IGNORED_PLACE`). |
| `PATCH` | `/api/v1/gps/routine/places/{place_id}` | Đổi tên, phân loại, xác nhận quen thuộc (`CONFIRMED_PLACE`) hoặc loại trừ (`IGNORED_PLACE`). |
| `GET` | `/api/v1/gps/routine/devices/{device_id}/visits` | Lịch sử các lần ghé thăm địa điểm. |
| `GET` | `/api/v1/gps/routine/devices/{device_id}/routes` | Danh sách tuyến đường quen thuộc và tuyến thay thế (`is_alternative=true`). |
| `GET` | `/api/v1/gps/routine/devices/{device_id}/anomalies` | Danh sách thay đổi đáng chú ý & cảnh báo thói quen (`?alerts_only=true`). |
| `POST` | `/api/v1/gps/routine/anomalies/{anomaly_id}/feedback` | Phản hồi của người thân (`CONFIRM_NORMAL`, `MARK_FAMILIAR`, `FALSE_ALARM`, `KEEP_MONITORING`). |
| `GET`/`PATCH` | `/api/v1/gps/routine/devices/{device_id}/settings` | Đọc / cập nhật ngưỡng Phương án B (ngưỡng dừng lâu 30/60/90/120 phút, lệch tuyến, về muộn, bật/tắt từng loại cảnh báo). |


---

## 10. Routine Testing Lab Admin API (Phase 8 – Isolated Sandbox)

Toàn bộ 14 endpoint dưới `/api/v1/routine-lab/*` chỉ cho phép vai trò `admin` (`403` với `caregiver`/`elderly`) và hoàn toàn cách ly khỏi dữ liệu GPS thật:

- `GET/POST /api/v1/routine-lab/profiles`, `POST /profiles/{id}/duplicate`, `DELETE /profiles/{id}`
- `GET /api/v1/routine-lab/schedules`, `POST /schedules/auto-generate`, `GET /schedules/{id}`, `PATCH /days/{id}`, `POST /schedules/{id}/copy-day`
- `POST /api/v1/routine-lab/schedules/{id}/run`, `GET /runs`, `GET /runs/{id}/days/{day_index}/stream`
- `POST /api/v1/routine-lab/runs/{id}/evaluate`, `GET /runs/{id}/evaluations`, `GET /runs/{id}/export?fmt=csv|json`
