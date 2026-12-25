# Thiết kế Cơ sở Dữ liệu — GPS Tracking Module (Phase 1)

## 1. Công nghệ & Quy ước

- **Phase 1**: SQLite kết nối qua SQLAlchemy 2.0 ORM, bật `PRAGMA foreign_keys=ON` và `PRAGMA journal_mode=WAL`.
- **Migration**: Quản lý bằng Alembic (`backend/migrations/versions/0001_initial_schema.py`).
- **Hệ tọa độ**: WGS84 (`EPSG:4326`), lưu `latitude` và `longitude` dạng `Float` nguyên bản, không thay `null` bằng `0`.
- **Thời gian**: Lưu thống nhất theo chuẩn **UTC** (`DateTime(timezone=True)`), hiển thị tại Frontend theo múi giờ `Asia/Ho_Chi_Minh`.

## 2. Sơ đồ quan hệ thực thể (ERD)

```mermaid
erDiagram
    users ||--o{ device_access : "has"
    devices ||--o{ device_access : "grants"
    devices ||--o{ tracking_sessions : "runs"
    devices ||--o{ location_records : "records"
    tracking_sessions ||--o{ location_records : "groups"
    devices ||--|| device_status : "maintains"
```

## 3. Chi tiết các bảng

### 3.1. `users`
- `id` (PK, UUID String 36)
- `username` (Unique, Indexed)
- `password_hash` (bcrypt)
- `role` (`admin` | `caregiver` | `elderly`)
- `created_at` (UTC)
- `is_active` (Boolean)

### 3.2. `devices`
- `id` (PK, UUID)
- `external_device_id` (Unique, Nullable — dùng để ánh xạ với `elderly_id` hoặc mã thiết bị của ứng dụng chính)
- `device_name` (String 128)
- `device_type` (`smartphone_web`, `simulated_tracker`, `android_app`, `ios_app`, `smartwatch`, `gps_tracker`)
- `source_type` (`browser_real`, `simulated`, `android_native`, `ios_native`, `smartwatch`, `gps_tracker`)
- `pairing_code_hash`, `pairing_code_expires_at` (mã ghép nối băm SHA-256, dùng 1 lần)
- `sender_token_version` (Integer — tăng lên khi thu hồi quyền để vô hiệu hóa ngay mọi device sender token cũ)
- `created_at`, `updated_at`, `last_seen_at` (UTC)
- `is_active`, `is_simulated` (Boolean — tách biệt tuyệt đối dữ liệu thật và mô phỏng)

### 3.3. `device_access`
- `id` (PK, UUID)
- `user_id` (FK → `users.id` ON DELETE CASCADE)
- `device_id` (FK → `devices.id` ON DELETE CASCADE)
- `access_role` (`owner` | `manager` | `viewer` | `sender`)
- `granted_at`, `revoked_at` (UTC)
- Index: `ix_device_access_user_device (user_id, device_id)`

### 3.4. `tracking_sessions`
- `id` (PK, UUID)
- `device_id` (FK → `devices.id` ON DELETE CASCADE, Indexed)
- `started_at`, `stopped_at` (UTC)
- `status` (`ACTIVE` | `PAUSED` | `STOPPED`)

### 3.5. `location_records`
- `id` (PK, UUID)
- `event_id` (Unique, Indexed — chống lưu trùng idempotency)
- `device_id` (FK → `devices.id` ON DELETE CASCADE)
- `session_id` (FK → `tracking_sessions.id` ON DELETE SET NULL, Nullable)
- `schema_version` (Integer, default 1)
- `source` (String 32)
- `latitude`, `longitude` (Float, WGS84)
- `accuracy_m`, `altitude_m`, `speed_mps`, `heading_deg` (Float, Nullable)
- `recorded_at`, `received_at` (UTC)
- `quality_status` (`EXCELLENT` | `GOOD` | `MEDIUM` | `POOR` | `VERY_POOR` | `UNKNOWN`)
- `is_outlier` (Boolean), `rejection_reason` (String 255, Nullable)
- `is_simulated` (Boolean)
- Composite Index: `ix_location_records_device_recorded (device_id, recorded_at)`

### 3.6. `device_status`
- `device_id` (PK & FK → `devices.id` ON DELETE CASCADE)
- `connection_status` (`ONLINE` | `OFFLINE` | `UNKNOWN`)
- `tracking_status` (`ACTIVE` | `PAUSED` | `STOPPED` | `UNKNOWN`)
- `last_location_at`, `last_heartbeat_at`, `updated_at` (UTC)

## 4. Phương án chuyển sang PostgreSQL / PostGIS (Phase 2)

1. Thay `DATABASE_URL` sang `postgresql+psycopg://user:pass@host:5432/elderly_gps`.
2. Chạy `alembic upgrade head` để tạo lại toàn bộ bảng.
3. Tạo migration bổ sung cột `geom GEOMETRY(POINT, 4326)` với GIST index trong PostGIS để phục vụ truy vấn Geofencing và phân tích không gian.
