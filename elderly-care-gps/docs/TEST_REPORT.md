# Báo cáo Kiểm thử Thực tế — GPS Tracking Module (Phase 1)

> Báo cáo này chỉ ghi nhận các bài kiểm thử **đã thực sự chạy** trong môi trường phát triển, không bịa số liệu và nêu rõ những hạng mục chưa kiểm chứng trên thiết bị vật lý.

## 1. Tóm tắt kết quả kiểm thử tự động

| Bộ kiểm thử | Công cụ | Số test | Pass | Fail | Trạng thái |
|---|---|---:|---:|---:|---|
| Backend Unit Tests | `pytest` (`tests/test_unit_gps.py`) | 5 | 5 | 0 | **PASS** |
| Backend Integration Tests | `pytest` (`tests/test_integration_api.py`) | 4 | 4 | 0 | **PASS** |
| Backend Security Tests | `pytest` (`tests/test_security.py`) | 2 | 2 | 0 | **PASS** |
| Frontend Unit & Component Tests | `vitest` (`src/tests/frontend.test.tsx`) | 8 | 8 | 0 | **PASS** |
| Frontend Production Build | `tsc -b && vite build` | 1 | 1 | 0 | **PASS** |
| End-to-End Live Test | `playwright` + Chrome (`e2e/gps-flow.spec.ts`) | 1 | 1 | 0 | **PASS** |

**Tổng cộng**: 20/20 test case tự động PASS + Production Build PASS (0 lỗi TypeScript).

## 2. Chi tiết các kịch bản đã chạy thực tế

### 2.1. Backend Unit Tests (dùng hàm thuần)
- `test_haversine_known_distance`: Kiểm chứng khoảng cách Hồ Hoàn Kiếm → Nhà Hát Lớn Hà Nội (~567m) và cùng tọa độ = 0m.
- `test_validation_coordinates_and_bounds`: Kiểm tra biên vĩ độ/kinh độ, NaN, Infinity, sai số âm, tốc độ âm, hướng ngoài `[0, 360]`.
- `test_validation_timestamp_future_and_past`: Từ chối timestamp lệch tương lai quá ngưỡng hoặc trước năm 2020.
- `test_accuracy_classification`: Đủ 6 mức `EXCELLENT`, `GOOD`, `MEDIUM`, `POOR`, `VERY_POOR`, `UNKNOWN`.
- `test_outlier_detection_walking_vehicle_and_teleport`: Cho phép đi bộ và di chuyển bằng xe (~72 km/h), gắn cờ điểm nhảy 5 km trong 5 giây là `is_outlier=True`, và không gắn cờ sai sau khoảng mất dữ liệu dài (10 phút).

### 2.2. Backend Integration & Security Tests (dùng SQLite tạm tách biệt)
- `test_health_and_swagger`: Kiểm tra `/api/v1/gps/health` và `/openapi.json`.
- `test_full_device_tracking_location_history_summary_and_export`: Tạo thiết bị thật & mô phỏng, ghép nối mã 1 lần lấy `device_token`, bắt đầu phiên, gửi điểm hợp lệ, kiểm tra chống trùng `event_id`, phát hiện điểm nhảy, gửi dữ liệu trễ không ghi đè vị trí mới nhất, gửi batch, truy vấn lịch sử `raw` vs `filtered`, tính summary, xuất CSV UTF-8, dừng phiên.
- `test_websocket_auth_and_broadcast`: Xin `ws-ticket` ngắn hạn, kết nối `/ws/v1/gps/{device_id}`, gửi tọa độ và xác nhận nhận event `LOCATION_UPDATED`.
- `test_unauthorized_device_access_csv_delete_and_ws`: Tài khoản không có quyền bị chặn `403` khi đọc thiết bị, đọc lịch sử, xuất CSV, xóa dữ liệu, xin WS ticket; token giả bị `401`; WS không có ticket hợp lệ bị đóng kết nối.
- `test_revoke_device_token_blocks_subsequent_sends`: `device_token` bị chặn khi đọc lịch sử/xóa dữ liệu, và sau khi gọi `/revoke` bị từ chối `403` ngay khi gửi vị trí tiếp theo.

### 2.3. Frontend & Live E2E Tests
- **Vitest**: Kiểm thử `GpsMap` (empty state không hiển thị marker giả, marker + vòng sai số, nhãn Thật vs Mô phỏng), `SimulationLocationProvider` (tái lập theo seed, tiêm outlier), `TrackerPage` (`watchPosition` → `clearWatch` khi dừng, xử lý `PERMISSION_DENIED`), và helper định dạng tiếng Việt.
- **Playwright E2E (chạy thực với Uvicorn + SQLite + Vite + Chrome)**: Đăng nhập `caregiver` → tạo thiết bị mô phỏng → chạy mô phỏng Hà Nội → tiêm điểm nhảy → gửi trùng `event_id` → giả lập mất mạng (lưu đệm IndexedDB) → khôi phục kết nối & đồng bộ batch → dừng mô phỏng → mở `/dashboard` kiểm tra WebSocket kết nối thời gian thực & bản đồ → mở `/history` kiểm tra danh sách & nút Xuất CSV.

## 3. Loại dữ liệu sử dụng & Hạng mục CHƯA kiểm chứng

- **Dữ liệu đã dùng trong kiểm thử**: Dữ liệu mô phỏng (Hà Nội route) và mock Geolocation API trong Vitest.
- **Kiểm thử trên smartphone vật lý ngoài trời**: **CHƯA THỰC HIỆN** trong môi trường máy chủ phát triển hiện tại vì không có smartphone thật kết nối LAN/HTTPS và di chuyển ngoài trời.

## 4. Kịch bản Manual Test trên Smartphone thật (dành cho người dùng nghiệm thu)

1. Thiết lập HTTPS local bằng `mkcert` theo hướng dẫn trong `README.md`.
2. Trên laptop, đăng nhập `caregiver` → tạo thiết bị thật tại `/devices` → tạo **Mã ghép nối**.
3. Trên smartphone, mở `https://<IP_LAN>:5173/tracker` → nhập UUID & Mã ghép nối.
4. Tích đồng ý chia sẻ → nhấn **Bắt đầu chia sẻ vị trí** → cấp quyền GPS khi trình duyệt hỏi.
5. Trên laptop, mở `/dashboard` → chọn thiết bị → xác nhận WebSocket ở trạng thái **Thời gian thực**.
6. Di chuyển ngoài trời 100–300m → quan sát marker cập nhật, vòng tròn sai số và quãng đường ước tính.
7. Tắt Wi-Fi/4G trên smartphone 1 phút trong khi vẫn di chuyển → xác nhận số bản ghi **Đang chờ đồng bộ** tăng lên.
8. Bật lại mạng → xác nhận dữ liệu tự động đồng bộ batch và không bị trùng lặp.
9. Nhấn **Dừng chia sẻ vị trí** → kiểm tra tại `/history` và xuất CSV.
