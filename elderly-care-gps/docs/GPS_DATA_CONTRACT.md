# Hợp đồng Dữ liệu GPS (GPS Data Contract — Schema v1)

## 1. Cấu trúc bản ghi đầu vào (`LocationIngestRequest`)

```json
{
  "schema_version": 1,
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "device_id": "device-uuid",
  "session_id": "tracking-session-uuid",
  "source": "browser_real",
  "latitude": 21.0285,
  "longitude": 105.8542,
  "accuracy_m": 8.5,
  "altitude_m": null,
  "speed_mps": 1.2,
  "heading_deg": null,
  "recorded_at": "2026-12-08T07:00:00Z"
}
```

## 2. Quy tắc bắt buộc

- **Hệ tọa độ**: WGS84 (`EPSG:4326`). `latitude ∈ [-90, 90]`, `longitude ∈ [-180, 180]`. Không chấp nhận `NaN` hay `Infinity`.
- **Nullability**: Các trường cảm biến không có (`altitude_m`, `speed_mps`, `heading_deg`, `accuracy_m`) **phải gửi là `null`**, tuyệt đối không thay thế bằng `0`.
- **Idempotency**: Mỗi lần lấy tọa độ phải gắn một `event_id` duy nhất (UUID v4). Khi retry hoặc đồng bộ offline, giữ nguyên `event_id` và `recorded_at`.
- **Nguồn dữ liệu (`source`)**: Hỗ trợ mở rộng `browser_real`, `simulated`, `android_native`, `ios_native`, `smartwatch`, `gps_tracker`. Backend tự đối chiếu với cấu hình `device.is_simulated` trong DB — client không thể giả mạo dữ liệu mô phỏng thành dữ liệu thật hoặc ngược lại.
- **Thời gian (`recorded_at`)**: ISO 8601 có múi giờ (khuyến nghị UTC hậu tố `Z`). Reject nếu vượt quá tương lai > 5 phút hoặc trước năm 2020.

## 3. Chuẩn sự kiện WebSocket (`WsEventEnvelope`)

```json
{
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "event_type": "LOCATION_UPDATED",
  "schema_version": 1,
  "device_id": "device-uuid",
  "timestamp": "2026-12-08T07:00:01.120000+00:00",
  "payload": {
    "location": { "...": "LocationRecordResponse" },
    "status": {
      "connection_status": "ONLINE",
      "tracking_status": "ACTIVE",
      "location_status": "FRESH"
    }
  }
}
```

Các giá trị `event_type`:
- `LOCATION_UPDATED`
- `DEVICE_STATUS_CHANGED`
- `TRACKING_STARTED`
- `TRACKING_STOPPED`
- `CONNECTION_STATUS_CHANGED`
