# Ancare AI Camera (Module 01)

Dịch vụ thị giác máy tính và điều khiển camera cho nền tảng chăm sóc người cao tuổi **Ancare**. Hệ thống chạy độc lập bằng Docker Compose (Python 3.11, ONNX Runtime CPU, PostgreSQL 16, FastAPI), cung cấp:
- Giao diện giám sát trực tiếp & điều khiển camera cục bộ (`http://127.0.0.1:8080`).
- Bộ REST API & Webhook ký HMAC (`http://127.0.0.1:8000`, hợp đồng OpenAPI v1.8 tại [docs/openapi.json](docs/openapi.json)) để Backend của ứng dụng gia đình và Module 02 (GPS) tích hợp.

---

## Tính năng đã hoàn thiện

### 1. Hạ tầng đa camera & hiển thị mượt 24–25 FPS
- Tách lớp thiết bị ([ancare/devices/](ancare/devices)): hỗ trợ nguồn `RTSP/RTSPS`, `HTTP/HTTPS`, `Webcam`, `File` và `Edge AI push`.
- Luồng xem trực tiếp WebSocket đạt ~24–25 FPS trên 2 camera Hikvision (`DS-2CD1347G3H-LIU/SRB`), tự nối lại khi rớt mạng và giữ khung hình mượt khi H.264 lỗi gói.
- **Zoom & lia kỹ thuật số 2K (ePTZ):** cuộn chuột zoom `1×–6×`, kéo lia khung hình, tự động nâng luồng xem từ `960px` lên `1920px` khi zoom cận cảnh.

### 2. AI phát hiện té ngã, bất động kéo dài & hành vi (6/6 bài toán)
- **Mô hình suy luận CPU:** `YOLOX-Tiny` + `RTMPose-s` (17 điểm khớp COCO, ONNX Runtime), theo dõi đa người (`PersonTracker`) và tự tiết kiệm CPU khi phòng trống.
- **Té ngã (#1) & Bất động kéo dài (#2):** phát hiện ngã đứng, ngã từ ghế, ngã chéo/đối diện, nằm bất động ngoài vùng nghỉ; đã lọc báo giả ghế trống, viền màn hình, cúi lưng và người ngủ trưa. Lưu ảnh bằng chứng 3 pha (`TRƯỚC / TRONG / LÚC NGÃ`) và hỗ trợ **khoanh vùng nghỉ (`rest`) / vùng bỏ qua (`ignore`)** ngay trên web. Benchmark 40 clip UR-Fall đạt **0/20 báo nhầm (FP)**.
- **Phân tích hành động (#3):** phân loại 6 trạng thái (`Đứng / Đi / Ngồi / Cúi / Nằm nghỉ / Nằm sàn`), ghi nhận chuyển tư thế (VD: ngồi → đứng) và tổng hợp theo ngày.
- **Nhận diện người cần theo dõi + Ngữ cảnh GPS:** quét khuôn mặt (`YuNet` + `SFace`) qua Webcam / tải ảnh / chọn trực tiếp trên camera để gắn tên + màu khung nổi bật; kết hợp trạng thái GPS (`at_home / just_arrived / away / unknown`) từ Module 02.
- **Hồ sơ thói quen 24h (#4), Phát hiện lệch hành vi (#5) & Đề xuất chăm sóc (#6):** tổng hợp biểu đồ vận động 24h, tính nền cá nhân (Median/IQR), phát hiện 6 dấu hiệu lệch hành vi và sinh gợi ý chăm sóc tiếng Việt (kèm nút **Tạo Demo 10 ngày** ngay trên web).

### 3. Điều khiển phần cứng camera (ISAPI / ONVIF) & An toàn tại chỗ
- **Đàm thoại 2 chiều (Full-Duplex):** cầu nối WebSocket `/audio/{camera}` chuẩn ITU-T G.711 µ-law / A-law 8 kHz (nghe mic camera + nói ra loa camera + chỉnh âm lượng).
- **Đèn & Còi cảnh báo:** điều khiển đèn rọi trắng (`on / auto / ir / off`), đèn chớp Xanh-Đỏ (`high / medium / low / normallyOn`), 12 âm còi tích hợp (tự ưu tiên Hikvision ISAPI, hỗ trợ ONVIF Relay dự phòng).
- **Khóa cứng chức năng (PostgreSQL `hardware_locks`):** khóa độc lập `Loa/Mic`, `Đèn rọi`, `Chớp Xanh-Đỏ`, `Còi hú` cho từng camera hoặc toàn hệ thống — chặn cứng ở giao diện (`disabled`), chặn trên API (`HTTP 423 Locked`) và chặn tự động kích hoạt khi té ngã.
- **Tự động báo động sau té ngã ([ancare/devices/fall_alarm.py](ancare/devices/fall_alarm.py)):** khi bật `Tự bật khi ngã`, chỉ kích hoạt chức năng không bị khóa cứng; nếu người vừa ngã **đứng/đi vững 5 giây** sẽ tự tắt đèn & còi (vẫn giữ nguyên sự kiện + snapshot + webhook); nếu **nằm im bất động** sẽ tự duy trì báo động theo chu kỳ (tối đa 5 phút an toàn hoặc tắt ngay khi người dùng bấm tắt/khóa cứng).

---

## Khởi động nhanh

Yêu cầu: **Docker Compose v2**, **Git**, **Python 3**.

```sh
# 1. Tạo file .env cục bộ (chỉ chạy lần đầu; KHÔNG commit .env lên Git)
python3 scripts/init_env.py

# 2. Khai báo 2 luồng RTSP trong .env (CAM_SOURCE_OFFICE1, CAM_SOURCE_OFFICE2)
# 3. Khởi chạy toàn bộ hệ thống (API + DB + 2 Worker AI + Web Monitor)
docker compose -f compose.yaml -f compose.cameras.yaml up -d --build postgres migrate api office1 office2 monitor

# Tạm dừng hệ thống (giữ nguyên dữ liệu PostgreSQL và trọng số AI)
docker compose -f compose.yaml -f compose.cameras.yaml stop
```

- **Giao diện giám sát & điều khiển:** http://127.0.0.1:8080
- **Swagger UI (API Backend):** http://127.0.0.1:8000/docs (bấm **Authorize**, nhập `API_TOKEN` trong `.env`)
- **Hợp đồng OpenAPI v1.8:** [docs/openapi.json](docs/openapi.json)

---

## API chính cho Backend & Module GPS

Tất cả endpoint `/v1/...` xác thực bằng `Authorization: Bearer <API_TOKEN>`.

| Nhóm | Endpoint chính |
|---|---|
| Sức khỏe dịch vụ | `GET /health` |
| Camera, vùng & khóa cứng | `GET /v1/cameras` · `PUT /v1/cameras/{id}` · `GET/PUT /v1/cameras/{id}/locks` |
| Điều khiển phần cứng (ISAPI/ONVIF) | `GET /v1/cameras/{id}/capabilities` · `POST /v1/cameras/{id}/deterrence/{strobe,siren,light,panic}` · `PUT /v1/cameras/{id}/audio/settings` |
| Sự kiện té ngã / bất động & phản hồi | `GET /v1/events?cursor=0&limit=50` · `GET /v1/events/{event_id}` · `PUT /v1/events/{event_id}/feedback` |
| Edge AI Camera đẩy trực tiếp | `POST /v1/devices/{id}/events` · `POST /v1/devices/{id}/heartbeat` |
| Hành động & tổng hợp ngày | `GET /v1/cameras/{id}/activities` · `GET /v1/cameras/{id}/daily-summary?day=YYYY-MM-DD` |
| Người theo dõi & Quét mặt | `GET/POST /v1/subjects` · `PATCH/DELETE /v1/subjects/{id}` · `POST /v1/subjects/{id}/samples` |
| Tích hợp GPS (Module 02 → AI) | `PUT /v1/subjects/{id}/presence` (`at_home \| just_arrived \| away \| unknown`) |
| Thói quen 24h, Drift & Gợi ý | `GET /v1/subjects/{id}/routine` · `POST /v1/subjects/{id}/drift/evaluate` · `GET /v1/subjects/{id}/drifts` · `GET /v1/subjects/{id}/care-report` |
| Webhook thời gian thực | `POST` tới `WEBHOOK_URL`, ký `X-Ancare-Signature` (HMAC-SHA256 trên `X-Ancare-Timestamp + "." + raw_body`), tự retry khi lỗi |

---

## Cấu trúc mã nguồn

| Thư mục / File | Vai trò |
|---|---|
| `ancare/api/main.py` & `docs/openapi.json` | FastAPI thuần Python (không import OpenCV), hợp đồng OpenAPI v1.8 |
| `ancare/devices/` | Adapter RTSP/HTTP/Webcam/File, Hikvision ISAPI, ONVIF SOAP, codec G.711, khóa cứng (`locks.py`), điều phối báo động sau ngã (`fall_alarm.py`) |
| `ancare/inference/` | `rtmpose.py` (YOLOX-Tiny + RTMPose-s), `face_id.py` (YuNet + SFace), `tracking.py`, `fall.py`, `activity.py`, `zones.py` |
| `ancare/analytics/` | Hồ sơ thói quen 24h (`routine.py`), phát hiện lệch hành vi (`drift.py`), đề xuất chăm sóc (`care.py`), bộ sinh demo 10 ngày |
| `ancare/workers/` | Vòng đời AI worker (`camera.py`), giải mã RTSP & tăng nét 2K (`live.py`) |
| `ancare/monitor/` | Web UI (`index.html`) + WebSocket video/overlay/audio 2 chiều (`server.py`) |
| `ancare/delivery/` | Dispatcher gửi webhook ký HMAC có hàng đợi outbox & retry |
| `migrations/versions/` | 8 bản migration PostgreSQL (`0001` → `0008`) |
| `tests/` | 62 bài kiểm thử tự động (AI, hành vi, face-id, analytics, thiết bị ISAPI/ONVIF, khóa cứng, báo động sau ngã, hợp đồng API/DB) |

---

## Chạy kiểm thử tự động

```sh
# 1. Toàn bộ unit test AI + thiết bị + khóa cứng + báo động sau ngã (55 test)
docker compose -f compose.yaml -f compose.cameras.yaml run --rm --no-deps office1 \
  python -m unittest discover -s tests -p "test_[!c]*.py" -v

# 2. Test hợp đồng API + PostgreSQL trên DB test tách biệt
docker compose exec -T postgres psql -U ancare -d postgres -c "DROP DATABASE IF EXISTS ancare_test;" -c "CREATE DATABASE ancare_test;"
docker compose exec -T -e DATABASE_URL="postgresql+psycopg://ancare:<POSTGRES_PASSWORD>@postgres/ancare_test" api \
  sh -c "alembic upgrade head && python -m unittest tests/test_contract.py tests/test_device_control.py tests/test_fall_alarm.py -v"
```

Khi thay đổi schema API, xuất lại OpenAPI bằng:
```sh
docker compose exec -T api python -m scripts.export_openapi
```
