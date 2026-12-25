# Lộ trình Mở rộng — Phase 2 & Tương lai

Kiến trúc Phase 1 đã chuẩn bị sẵn các điểm mở rộng (service boundary, `external_device_id`, `source` mở rộng, SQLAlchemy/Alembic) để triển khai Phase 2 mà không phải viết lại nền tảng:

## 1. Nguồn định vị & Thiết bị mới
- **Mobile App Native (Android / iOS / Flutter)**: Sử dụng Foreground Service / Background Location để duy trì định vị ổn định khi khóa màn hình, gửi dữ liệu về cùng REST API với `source = android_native | ios_native`.
- **Thiết bị phần cứng**: Bổ sung adapter cho Smartwatch và GPS Tracker IoT (MQTT/TCP gateway chuyển tiếp sang Location Ingestion API).

## 2. Nâng cấp Xử lý GPS & GIS
- **Kalman Filter / Smoothing Service**: Triển khai lớp kế thừa `LocationFilterInterface` tại `backend/app/adapters/base.py`.
- **PostgreSQL + PostGIS**: Kích hoạt lưu trữ hình học `GEOMETRY(POINT, 4326)` và GIST spatial index.
- **Geofencing (Vùng an toàn)**: Định nghĩa vùng nhà ở, công viên quen thuộc và phát cảnh báo khi ra/vào vùng.
- **SOS Service**: Kênh sự kiện khẩn cấp ưu tiên cao kết hợp vị trí chính xác gần nhất.

## 3. Hạ tầng & Tích hợp Hệ thống Tổng thể
- **Redis Pub/Sub**: Thay thế `ConnectionManager` trong bộ nhớ để scale ngang nhiều Backend instance.
- **Message Queue (RabbitMQ / Kafka / Redis Streams)**: Tách luồng tiếp nhận GPS lưu lượng lớn khỏi luồng phân tích hành vi.
- **Tích hợp AI & Camera Module**: Chia sẻ dữ liệu hành trình đã lọc cho Mobility Analytics Service (DBSCAN điểm dừng thường xuyên, Isolation Forest phát hiện bất thường hành vi dài hạn) và đồng bộ xác thực chung qua `external_device_id` (`elderly_id`).
