# Kiến trúc hệ thống — Elderly Care GPS Tracking Module (Phase 1)

## 1. Tổng quan kiến trúc

Module GPS được xây dựng theo mô hình **Modular Monolith** (Backend) kết hợp **SPA Frontend** (React + TypeScript) theo nguyên tắc **API-first** và **Device-agnostic**.

- **Backend hoàn toàn độc lập với Frontend**: Không phụ thuộc vào React, Browser Geolocation hay OpenStreetMap. Mọi nghiệp vụ GPS (xác thực, phân quyền, kiểm tra hợp lệ, phân loại sai số, phát hiện điểm nhảy, tính Haversine, phân đoạn lịch sử, quản lý trạng thái, WebSocket broadcast) nằm 100% ở Backend.
- **Namespace API tách biệt**: Toàn bộ endpoint GPS nằm dưới `/api/v1/gps/*` và `/ws/v1/gps/*`, không xung đột với Camera Module của dự án tổng thể.

## 2. Sơ đồ luồng dữ liệu

```mermaid
flowchart LR
    A["Browser Geolocation / Simulation Provider"] --> B["Location Collector & Device Adapter"]
    B --> C{"Mạng khả dụng?"}
    C -- "Không" --> D["Offline Queue (IndexedDB)"]
    D -- "Có mạng lại (Batch)" --> E["POST /api/v1/gps/locations/batch"]
    C -- "Có" --> F["POST /api/v1/gps/locations"]
    E --> G["Auth & Device Permission Check"]
    F --> G
    G --> H["Validation Service"]
    H --> I["GPS Processing (Accuracy + Outlier + Filter Boundary)"]
    I --> J["SQLite Database (SQLAlchemy ORM)"]
    J --> K["WebSocket Manager (In-Memory)"]
    J --> L["History / Summary / Export Services"]
    K --> M["Caregiver Dashboard (Leaflet + OSM)"]
    L --> M
```

## 3. Phân rã thành phần

### Frontend (`frontend/src/`)
1. **BrowserLocationProvider**: Bọc HTML5 Geolocation API (`getCurrentPosition`, `watchPosition`, `clearWatch`), chống trùng watcher, throttle tần suất gửi, kiểm tra secure context.
2. **SimulationLocationProvider**: Sinh hành trình Hà Nội tái lập bằng PRNG có seed, hỗ trợ đứng yên / đi bộ / phương tiện, nhiễu Gaussian, tiêm điểm nhảy, trùng lặp, trễ thứ tự.
3. **OfflineQueue (`IndexedDB`)**: Hàng đợi lưu tạm tối đa 500 bản ghi / 24h / 10 lần retry, đồng bộ theo batch và chỉ xóa khi Backend xác nhận `accepted` hoặc `duplicate`.
4. **GpsWebSocketClient**: Kết nối WS bằng ticket ngắn hạn dùng 1 lần (`POST /api/v1/auth/ws-ticket`), tự reconnect với exponential backoff và đồng bộ lại vị trí mới nhất qua REST.
5. **GpsMap (React Leaflet + OSM)**: Bản đồ không khởi tạo lại khi nhận tọa độ mới, tách cấu hình Map Provider.

### Backend (`backend/app/`)
1. **api/v1/**: Các router tách biệt (`auth.py`, `devices.py`, `tracking.py`, `locations.py`, `health.py`, `ws.py`).
2. **services/auth_service.py**: Xác thực JWT người dùng, scoped device sender token, kiểm tra phân quyền theo từng thiết bị (`owner`, `manager`, `viewer`, `sender`).
3. **services/validation_service.py**: Kiểm tra miền tọa độ WGS84, NaN/Infinity, sai số/tốc độ âm, hướng `[0, 360]`, lệch thời gian tương lai.
4. **services/gps_processing_service.py**: Phân loại chất lượng sai số theo ngưỡng cấu hình và phát hiện điểm nhảy theo tốc độ suy ra (Haversine + bù sai số + giữ nguyên tốc độ phương tiện + xử lý khoảng mất dữ liệu).
5. **adapters/base.py**: `LocationFilterInterface` và `NoOpLocationFilter` — ranh giới sẵn sàng để cắm Kalman Filter ở Phase 2 mà không sửa API.
6. **services/device_status_service.py**: Tách bạch 3 nhóm trạng thái: `connection_status`, `tracking_status`, `location_status`.
7. **repositories/location_repository.py**: Truy vấn tối ưu theo index `(device_id, recorded_at)` và `event_id`.
8. **websocket/manager.py**: Quản lý kết nối WebSocket theo `device_id` trong bộ nhớ (Phase 1 single-process; Phase 2 thay bằng Redis Pub/Sub).
