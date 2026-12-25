# Ma trận Nghiệm thu Kỹ thuật & Thực địa – Ancare AI Camera

Tài liệu này định nghĩa bộ kịch bản kiểm thử bắt buộc **trước khi đóng dấu nghiệm thu sản phẩm** (chủ động bao phủ đủ 8 nhóm rủi ro thực tế trong gia đình có người cao tuổi, không chạy theo kiểu gặp lỗi mới vá).

---

## 1. Điều kiện lắp đặt camera tối thiểu
- **Góc lắp đặt:** tường hoặc góc trần nghiêng xuống **20°–55°** (như 2 camera Hikvision công ty). **Không** lắp chiếu thẳng đứng 90° từ đỉnh đầu xuống (bird's-eye view) vì làm mất trục chiều cao cơ thể.
- **Độ phân giải & kết nối:** tối thiểu 720p, ≥ 15 FPS, RTSP qua TCP (hoặc HTTP/MJPEG/HLS hoặc Edge AI đẩy sự kiện qua `/v1/devices/{camera_id}/events`).
- **Cấu hình vùng không gian (`zones` trong `PUT /v1/cameras/{camera_id}`):**
  - Khoanh `ignore` che màn hình TV, gương soi lớn, cửa kính nhìn ra hành lang/đường phố.
  - Khoanh `rest` lên giường ngủ, ghế sofa/ghế nằm nghỉ để chống báo nhầm khi nằm xuống nghỉ và kích hoạt bắt ca **lăn từ giường rơi xuống sàn**.
  - Cài `immobility_seconds` phù hợp không gian (mặc định `30s`; hành lang/nhà tắm có thể đặt `15–20s`).

---

## 2. Ma trận 8 kịch bản thực địa bắt buộc (QA Matrix)

| # | Kịch bản thực tế | Cơ chế xử lý trong kiến trúc | Kết quả kỳ vọng | Trạng thái kiểm chứng hiện tại |
|---|---|---|---|---|
| **1** | Ngã nhanh (ngang, ngửa, co người, trực diện) | `FallDetector` 17 khớp + `upright_history` (`1.5s`) + xoay 90°/180° cục bộ | Phát `fall.suspected` sau ~0.8s + lưu snapshot khung đỏ | **Đã đạt** (Dev 9/10 TP, Holdout 5/10 TP + 3 `pending@EOF`, unit test pass) |
| **2** | Ngã chậm / trượt dần xuống sàn (> 1.5s) | Lưới an toàn tầng 2 `ImmobilityDetector` ngoài `rest_zones` | Phát `immobility.detected` sau `immobility_seconds` + snapshot | **Đã code & unit test**; cần quay clip diễn tập dài >30s để đo thực địa |
| **3** | Lăn từ giường / sofa rơi xuống sàn | `rest_anchor` khi rời khỏi polygon `rest` và chạm sàn nằm ngang/sụp | Phát `fall.suspected` + snapshot; bước xuống giường đứng dậy **không báo** | **Đã code & unit test**; cần test thực địa tại phòng ngủ có khoanh `rest` |
| **4** | Chủ động nằm nhanh lên giường / sofa nghỉ | `CameraZones.in_rest_zone()` triệt báo té ngã & bất động trong `rest` | **0 báo nhầm** khi nằm nghỉ trên giường/sofa | **Đã code & unit test**; cần test thực địa 24h có giờ ngủ |
| **5** | TV chiếu cảnh ngã / phản chiếu trong gương / người ngoài cửa | `CameraZones.is_ignored()` lọc trước khi đưa vào `PersonTracker` | **0 báo nhầm** với mọi vật thể trong vùng `ignore` | **Đã code & unit test**; cần test thực địa phòng có TV bật |
| **6** | Ngồi làm việc, ngả ghế duỗi chân, cúi nhặt đồ (kể cả phòng tối) | Siết góc ngang + kiểm tra đầu–hông; **không** đoán té ngã khi đang mất dấu (`occlusion`) | **0 báo nhầm** (`Precision 100%`) | **Đã đạt** (`0/20` FP trên 20 clip ADL kể cả phòng tối `adl-17` + unit test `#221`) |
| **7** | Ban đêm hồng ngoại trắng đen (IR) & ánh sáng yếu | Chạy `YOLOX-Tiny + RTMPose-s` trên khung IR | Recall ≥ 85% trên clip diễn tập IR ban đêm | **Chưa có dữ liệu IR** — cần quay 10 clip ban đêm IR để nghiệm thu |
| **8** | Rớt mạng RTSP, nhiều người, tích hợp Backend Nam | `ancare/devices/` backoff `2s→30s`, `SIGTERM` thoát êm `0`, Webhook HMAC + retry + dedup `event_id` | Tự nối lại không spam; backend nhận đủ sự kiện & gửi feedback | **Đã test tự động 25/25**; còn chờ nối endpoint `WEBHOOK_URL` thật của Nam |

---

## 3. Tiêu chí đóng dấu Nghiệm thu Sản phẩm (Go-Live Gate)
Chỉ đóng dấu **Nghiệm thu sản phẩm** khi đạt đủ cả 5 mốc sau:
1. **Tập clip thực địa đúng góc lắp đặt (tối thiểu 30 clip: 15 ngã + 15 sinh hoạt, gồm cả ban đêm IR):** Recall ≥ 90%, Precision ≥ 95%.
2. **Chạy liên tục (Soak test) ≥ 24 giờ trên ≥ 2 camera thật có cấu hình `zones`:** ≤ 1 báo nhầm / 24 giờ-camera, 100% sự kiện có ảnh snapshot để đối chiếu.
3. **Tích hợp End-to-End với Backend & App của Nam:** gửi thành công cả `fall.suspected` và `immobility.detected` qua HTTPS Webhook có xác minh `X-Ancare-Signature`, khử trùng `event_id`, đồng bộ bù `GET /v1/events`, và ghi nhận `PUT /v1/events/{id}/feedback`.
4. **Đo tải & định cỡ hạ tầng:** xác định rõ số camera tối đa / máy chủ CPU (hoặc Edge AI box) để khớp kịch bản mở rộng 1.000 người dùng.
5. **CI & Git sạch:** 100% test xanh, `docs/openapi.json` khớp schema API, không chứa `.env` / ảnh / video trong repo.
