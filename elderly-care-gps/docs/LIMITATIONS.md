# Giới hạn Kỹ thuật & Bảo mật — Phase 1

## 1. Giới hạn của Web GPS Tracking (HTML5 Geolocation)

1. **Không bảo đảm chạy nền**: Khi người dùng khóa màn hình smartphone, chuyển sang ứng dụng khác hoặc đóng trình duyệt, iOS Safari và Android Chrome sẽ tạm dừng hoặc chấm dứt `watchPosition`.
2. **Không bảo đảm chu kỳ cố định**: Tần suất phát tọa độ phụ thuộc vào hệ điều hành, chip GPS, chế độ tiết kiệm pin và trình duyệt.
3. **Nguồn định vị hỗn hợp**: Browser Geolocation có thể trả về tọa độ từ Wi-Fi, trạm phát sóng di động hoặc IP thay vì vệ tinh GPS trực tiếp (đặc biệt trên laptop).
4. **Sai số ước tính**: Giá trị `accuracy_m` do hệ điều hành ước lượng, không phải sai số thực tế đã đo đối chiếu bằng tọa độ chuẩn.
5. **Yêu cầu Secure Context**: Smartphone truy cập qua IP LAN bắt buộc dùng HTTPS để trình duyệt cho phép gọi Geolocation API.

## 2. Giới hạn Hạ tầng Phase 1 (Demo Scale)

1. **WebSocket Manager trong bộ nhớ**: Chỉ hoạt động khi chạy 1 process Uvicorn. Khi mở rộng nhiều worker/instance cần thay bằng Redis Pub/Sub.
2. **SQLite**: Phù hợp cho demo và kiểm thử cục bộ; khi triển khai thực tế nhiều thiết bị đồng thời cần chuyển sang PostgreSQL/PostGIS.
3. **OpenStreetMap Public Tile Server**: Chỉ phù hợp lưu lượng demo nhỏ theo chính sách OSM; không được dùng làm hạ tầng thương mại không giới hạn.
4. **Rate Limiter & Revoked Token Store trong bộ nhớ**: Sẽ reset khi khởi động lại tiến trình Backend.

## 3. Hạn chế Bảo mật cần hoàn thiện trước khi triển khai thực tế

1. Không mở Backend chứa dữ liệu vị trí thật ra Internet khi chưa có HTTPS (TLS), reverse proxy (Nginx/Caddy) và firewall phù hợp.
2. Tắt `SEED_DEMO_USERS=false` và dùng `SECRET_KEY` sinh ngẫu nhiên an toàn (hoặc tích hợp Identity Provider chung của ứng dụng tổng thể).
3. Chuyển lưu trữ token thu hồi và WS ticket sang Redis có TTL.
4. Bổ sung audit log truy cập dữ liệu cá nhân và chính sách tự động xóa/lưu trữ dữ liệu GPS theo thời hạn (data retention policy).
5. Không suy luận an toàn/nguy hiểm của người cao tuổi chỉ dựa trên trạng thái `ONLINE`/`OFFLINE` của thiết bị.
