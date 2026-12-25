# BÁO CÁO BÀN GIAO PHASE 4.1 – GEOFENCING & SAFE ZONE MANAGEMENT

**Dự án:** Elderly Care – GPS Tracking Module  
**Giai đoạn:** Phase 4.1 – Quản lý Vùng An Toàn và Cảnh báo Vị trí Người cao tuổi  
**Ngày hoàn thành:** 14/12/2026  

---

## 1. Kiến trúc Geofencing

Hệ thống Geofencing được xây dựng theo kiến trúc **API-first Modular Monolith**, tái sử dụng trọn vẹn luồng dữ liệu hiện có mà không ảnh hưởng tới Phase 1, 2 và 3:

```
Smartphone / Tracker (/tracker)
  → POST /api/v1/gps/locations (hoặc /locations/batch)
  → LocationService (lưu nguyên bản LocationRecord — không ghi đè dữ liệu gốc)
  → GeofenceService.evaluate_location(device, record)
      ├─ Bỏ qua điểm trùng / điểm cũ hơn / điểm outlier (is_outlier = True)
      ├─ Tính khoảng cách Haversine đến tâm các vùng đang hoạt động
      ├─ Phân loại có xét accuracy_m & vùng đệm Entry/Exit (INSIDE | OUTSIDE | UNCERTAIN)
      ├─ Áp dụng Movement Hysteresis (số mẫu liên tiếp + thời gian xác nhận)
      └─ Khi chuyển trạng thái được xác nhận -> Ghi GeofenceEvent (idempotent event_id)
  → WebSocketManager.broadcast_event(GEOFENCE_ENTER | GEOFENCE_EXIT)
  → Caregiver Dashboard (/dashboard) & Quản lý Vùng An Toàn (/geofences)
```

---

## 2. Công nghệ sử dụng (100% miễn phí & mã nguồn mở)

- **Backend:** Python 3.11, FastAPI, Pydantic v2, SQLAlchemy ORM, SQLite (WAL mode).
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, Leaflet + OpenStreetMap (`/geofences` editor), MapLibre GL JS + OpenFreeMap (`/dashboard` 2D/3D safe-zone overlay).
- **Realtime:** WebSocket hiện có (`/ws/v1/gps/{device_id}` với ticket xác thực một lần).
- **Kiểm thử:** Pytest + FastAPI TestClient, Vitest + React Testing Library, Playwright (Chrome Desktop & iPhone).
- **Không sử dụng** Google Maps trả phí, Mapbox trả phí, hay dịch vụ SMS/Cloud trả phí.

---

## 3. Các chức năng đã triển khai

1. **Trang Quản lý Vùng An Toàn (`/geofences`)**:
   - Tạo / sửa / tạm dừng / bật lại / xóa (có hộp thoại xác nhận) nhiều vùng an toàn cho từng thiết bị.
   - Hỗ trợ 5 loại địa điểm: `HOME` (Nhà riêng), `HOSPITAL` (Bệnh viện), `PARK` (Công viên), `FAMILY` (Nhà người thân), `CUSTOM` (Tùy chỉnh).
   - Chọn tâm vùng linh hoạt: click trực tiếp trên bản đồ OpenStreetMap, lấy GPS mới nhất của thiết bị, lấy vị trí hiện tại của trình duyệt, hoặc nhập vĩ độ/kinh độ thủ công.
   - Bán kính cấu hình trực tiếp (`50 m`, `100 m`, `200 m`, `300 m`, `500 m`, `1.000 m`, thanh trượt hoặc nhập tùy chỉnh), cập nhật vòng tròn và diện tích (`m²`/`ha`) theo thời gian thực.
   - Cấu hình nâng cao cho từng vùng: số mẫu xác nhận vào/ra, thời gian xác nhận, ngưỡng `accuracy_m` tối đa, Entry/Exit Buffer, ngưỡng mất tín hiệu `stale_timeout_sec`.
2. **Trang Lịch sử Cảnh báo & Timeline (tab trong `/geofences`)**:
   - Lọc theo thiết bị, vùng an toàn, loại sự kiện (`GEOFENCE_ENTER` / `GEOFENCE_EXIT`), từ ngày / đến ngày.
   - Hiển thị dạng **Timeline** trực quan kèm tọa độ, sai số GPS, khoảng cách tới tâm, trạng thái xác nhận (`CONFIRMED` / `POST_SIGNAL_LOSS_CONFIRMED`), nút **"Đánh dấu đã xem"** và **Xuất CSV (UTF-8 BOM)**.
3. **Tích hợp GPS Dashboard (`/dashboard`)**:
   - Hiển thị tất cả vùng an toàn của thiết bị đang chọn trực tiếp trên bản đồ 2D/3D (phân biệt màu theo trạng thái `INSIDE` / `OUTSIDE` / `UNCERTAIN` / `UNKNOWN` và vùng tạm dừng), giữ nguyên toàn bộ lớp Raw GPS, Filtered GPS, Map Matching, Accuracy Circle và History.
   - Thẻ thống kê trạng thái vùng an toàn (tổng số vùng, đang bật, số vùng đang trong/ngoài/chưa chắc/mất tín hiệu, số cảnh báo chưa xử lý, thời gian GPS cuối) kèm checkbox bật/tắt từng vùng trên bản đồ.
   - Nhận cảnh báo `GEOFENCE_ENTER` / `GEOFENCE_EXIT` thời gian thực qua WebSocket, hiển thị thông báo nổi và chống trùng lặp khi reconnect.
4. **Interface mở rộng đề xuất vùng an toàn thông minh**:
   - Khai báo `SafeZoneSuggestionInterface` và `StayPointSafeZoneSuggester` trong `backend/app/services/geofence_suggestion.py` để tích hợp Stay Point Detection ở phase sau mà không tự suy đoán từ điểm GPS đơn lẻ.

---

## 4. Thuật toán kiểm tra vùng (`geofence_service.py`)

Với mỗi điểm GPS hợp lệ `(lat, lon, accuracy_m, recorded_at)` và vùng `(center_lat, center_lon, R)`:

1. Tính khoảng cách Haversine `d = haversine_distance_m(lat, lon, center_lat, center_lon)`.
2. Tính vùng đệm thích nghi theo bán kính (nếu người dùng không ghi đè thủ công):
   - `entry_buf = min(15 m, max(3 m, 0.10 × R))` (giới hạn `≤ 0.45 × R`).
   - `exit_buf = min(25 m, max(5 m, 0.15 × R))`.
3. Kiểm tra tính hợp lệ của sai số:
   - Nếu `accuracy_m > max_accuracy_m` **hoặc** `accuracy_m ≥ R` → trả về **`UNCERTAIN`** (không phát cảnh báo).
4. Phân loại có xét vòng sai số `±accuracy_m`:
   - Nếu `d + accuracy_m ≤ R_in` → **`INSIDE`** (`R_in = R - entry_buf` khi đang ở ngoài, hoặc `R` khi đã ở trong).
   - Nếu `d - accuracy_m ≥ R_out` → **`OUTSIDE`** (`R_out = R + exit_buf` khi đang ở trong, hoặc `R` khi đã ở ngoài).
   - Ngược lại (vòng sai số giao với ranh giới vùng) → **`UNCERTAIN`**.

---

## 5. Cơ chế chống cảnh báo giả

1. **Accuracy-aware Uncertainty (`UNCERTAIN`)**: Khi vòng sai số giao ranh giới (ví dụ `R = 100 m`, `d = 95 m`, `accuracy = 30 m`), hệ thống **không tạo cảnh báo**.
2. **Movement Hysteresis**: Yêu cầu đồng thời **≥ N mẫu liên tiếp** (`enter_confirm_samples` / `exit_confirm_samples`, mặc định `2`) **VÀ** duy trì đủ **thời gian xác nhận** (`confirm_duration_sec`, mặc định `10 s`) mới chuyển trạng thái và phát sự kiện.
3. **Chặn điểm nhảy đơn lẻ (Outlier Guard)**: Các điểm bị gắn cờ `is_outlier = True` từ `gps_processing_service` bị bỏ qua hoàn toàn trong đánh giá vùng.
4. **An toàn khi mất tín hiệu (Signal-Loss Safety)**: Khi quá `stale_timeout_sec` không có GPS mới, trạng thái hiển thị chuyển sang **`UNKNOWN` (`is_stale = True`)** và **tuyệt đối không tạo cảnh báo `GEOFENCE_EXIT` giả**. Khi tín hiệu phục hồi, sự kiện xác nhận được gắn nhãn rõ ràng `POST_SIGNAL_LOSS_CONFIRMED`.
5. **Chống trùng lặp tuyệt đối (Idempotency)**: Mỗi sự kiện dùng khóa xác định `event_id = gf:{geofence_id}:{location_event_id}:{event_type}` ở mức Database `UNIQUE` + khử trùng ở WebSocket client khi reconnect hoặc đồng bộ Offline batch.

---

## 6. Database và REST API

### Bảng mới trong SQLite (không sửa bảng GPS gốc)
- `geofences`: thông tin vùng, tọa độ tâm, bán kính, cờ cảnh báo, tham số Hysteresis/Accuracy, audit `created_by_user_id` / `updated_by_user_id`.
- `geofence_states`: trạng thái hiện tại, trạng thái ứng viên (`candidate_state`, `candidate_since`, `confirmation_count`), khoảng cách/sai số cuối, `last_location_at`, `last_evaluated_event_id`.
- `geofence_events`: lịch sử sự kiện `GEOFENCE_ENTER` / `GEOFENCE_EXIT`, tọa độ, sai số, khoảng cách tâm, `confidence_status`, `confirmation_details`, trạng thái `acknowledged`.

### Endpoints mới (`/api/v1/gps/geofences`, bảo vệ bằng JWT + phân quyền thiết bị)
- `POST /api/v1/gps/geofences` — Tạo vùng an toàn (`manage`).
- `GET /api/v1/gps/geofences` — Danh sách vùng được phép xem (`view`).
- `GET /api/v1/gps/geofences/summary/{device_id}` — Tổng hợp trạng thái vùng cho Dashboard (`view`).
- `GET /api/v1/gps/geofences/{geofence_id}` — Chi tiết vùng (`view`).
- `PATCH /api/v1/gps/geofences/{geofence_id}` — Cập nhật vùng (`manage`).
- `PATCH /api/v1/gps/geofences/{geofence_id}/toggle` — Tạm dừng / bật lại giám sát (`manage`).
- `DELETE /api/v1/gps/geofences/{geofence_id}` — Xóa vùng (`manage`).
- `GET /api/v1/gps/geofences/events` — Lịch sử sự kiện có lọc (`view`).
- `GET /api/v1/gps/geofences/events/export` — Xuất lịch sử sự kiện CSV (`view`).
- `PATCH /api/v1/gps/geofences/events/{event_row_id}/acknowledge` — Đánh dấu cảnh báo đã xem (`view`).

---

## 7. Các file đã tạo / chỉnh sửa

### Tạo mới
- `backend/app/schemas/geofence.py`
- `backend/app/services/geofence_service.py`
- `backend/app/services/geofence_suggestion.py`
- `backend/app/api/v1/geofences.py`
- `backend/tests/test_phase4_1_geofencing.py`
- `frontend/src/pages/GeofencesPage.tsx`
- `docs/PHASE_4_1_GEOFENCING_REPORT.md`

### Chỉnh sửa
- `backend/app/models/models.py` & `backend/app/models/__init__.py`
- `backend/app/api/v1/locations.py`
- `backend/app/main.py`
- `frontend/src/types/gps.ts`
- `frontend/src/services/api.ts`
- `frontend/src/App.tsx`
- `frontend/src/layouts/AppLayout.tsx`
- `frontend/src/components/MapLibreGpsCanvas.tsx`
- `frontend/src/components/GpsMap.tsx`
- `frontend/src/pages/DashboardPage.tsx`

---

## 8. Kết quả kiểm thử

- **Backend `pytest`:** **30/30 PASS** (bao gồm toàn bộ 15 tình huống kiểm thử bắt buộc của Phase 4.1: trong vùng, ra vùng, vào lại, dao động ranh giới, sai số kém, điểm nhảy đơn lẻ, xác nhận nhiều mẫu + thời gian, mất tín hiệu, đồng bộ offline chống trùng, WebSocket realtime, 2 vùng gần nhau, nhiều thiết bị cô lập, thiết bị chưa có GPS, vùng tạm dừng, từ chối truy cập trái phép 403).
- **Frontend `vitest`:** **16/16 PASS**.
- **TypeScript & Production Build (`tsc -b && vite build`):** **PASS** (0 lỗi).
- **Kiểm thử trực tiếp trên Chrome (Desktop 1440×900 & iPhone 390×844):** Giao diện `/geofences` và `/dashboard` hiển thị sạch, 0 lỗi trang.

---

## 9. Ảnh giao diện Desktop & iPhone

- Desktop `/geofences`: `docs/screenshots/phase4_1_geofences_desktop.png`
- iPhone `/geofences`: `docs/screenshots/phase4_1_geofences_iphone.png`
- Desktop `/dashboard` tích hợp Safe Zone: `docs/screenshots/phase4_1_dashboard_geofence_desktop.png`

---

## 10. Những hạn chế cần lưu ý

1. **Giới hạn Web Safari trên iPhone:** Geofencing giai đoạn 4.1 đánh giá theo bản ghi GPS gửi về Backend; khi người cao tuổi khóa màn hình iPhone khiến Safari bị iOS tạm dừng thu thập vị trí, hệ thống **không thể cảnh báo tức thì** mà chỉ báo trạng thái *Mất cập nhật (`UNKNOWN`)* sau `stale_timeout_sec`.
2. **Phụ thuộc độ chính xác GPS trong nhà:** Ở môi trường trong nhà (`accuracy ≈ 35 m`), vùng an toàn có bán kính quá nhỏ (`≤ 35 m`) sẽ luôn ở trạng thái `UNCERTAIN` để đảm bảo không phát cảnh báo giả — khuyến nghị đặt bán kính `≥ 80–100 m` cho nhà riêng.
3. **Thông báo trong ứng dụng:** Chưa tích hợp SMS, Push Notification hay cuộc gọi tự động trả phí.

---

## 11. Hướng mở rộng Native GPS (Giai đoạn tiếp theo)

- **iOS Core Location (`CLCircularRegion` / `CLLocationManager.startMonitoring(for:)`) & Android GeofencingClient:** Nhận sự kiện vào/ra vùng ngay ở tầng hệ điều hành kể cả khi ứng dụng chạy nền hoặc khóa màn hình, gọi lại cùng bộ REST API `/api/v1/gps/locations` và `/api/v1/gps/geofences`.
- **Stay Point Detection (DBSCAN theo không-thời gian):** Triển khai lớp kế thừa `SafeZoneSuggestionInterface` để đề xuất tự động Nhà riêng / Bệnh viện / Công viên quen thuộc chờ người thân phê duyệt.
- **SOS & Escalation Alerts:** Kết hợp Web Push / Telegram / Zalo OA / SMS khi người cao tuổi rời vùng an toàn kéo dài.
