# Elderly Care — GPS Tracking Module (Phase 1 MVP)

Module định vị GPS theo kiến trúc **API-first, Modular Monolith, Device-agnostic** phục vụ dự án **Hệ thống hỗ trợ chăm sóc người cao tuổi thông minh**.

> **Lưu ý phạm vi Phase 1**: Chỉ triển khai GPS Tracking Module độc lập (không gồm Camera Module, Mobile App native, Kalman Filter, Geofencing, SOS hay Deep Learning). Toàn bộ công nghệ sử dụng đều miễn phí và mã nguồn mở, chạy trực tiếp trên máy tính cá nhân.

## 1. Kiến trúc hệ thống

Luồng dữ liệu xuyên suốt:

```text
Smartphone Browser / Simulation Provider
  → Location Collector (Frontend)
  → Offline Queue (IndexedDB khi mất mạng)
  → Location Ingestion REST API (/api/v1/gps/locations)
  → Authentication & Device Authorization
  → Validation → Accuracy Assessment → Speed-based Outlier Detection
  → SQLite Database (SQLAlchemy ORM + Alembic)
  → WebSocket Manager (/ws/v1/gps/{device_id}) & History/Summary Services
  → Caregiver Dashboard (React + Leaflet + OpenStreetMap)
```

Chi tiết xem tại [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 2. Technology Stack

- **Backend**: Python 3.11+, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.0, Alembic, SQLite (WAL + Foreign Keys), PyJWT, bcrypt, WebSocket, Pytest.
- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, React Router, Leaflet, React Leaflet, OpenStreetMap, Lucide React, Recharts, IndexedDB, Vitest, React Testing Library, Playwright.

## 3. Yêu cầu môi trường (Windows)

- **Python 3.11+**: Tải tại https://www.python.org/downloads/ (tick "Add python.exe to PATH").
- **Node.js 20 LTS**: Tải tại https://nodejs.org/
- **Git & PowerShell**.

## 4. Cài đặt nhanh bằng Script (Khuyên dùng)

Mở PowerShell tại thư mục `elderly-care-gps`:

```powershell
.\scripts\setup.ps1
```

Script tự động:
1. Tạo file `.env` từ `.env.example`.
2. Tạo Python virtual environment (`backend\.venv`) và cài `requirements.txt`.
3. Chạy migration khởi tạo SQLite (`alembic upgrade head`).
4. Cài đặt npm dependencies cho `frontend/`.

## 5. Cài đặt thủ công từng bước

```powershell
# 1. Cấu hình biến môi trường
Copy-Item .env.example .env

# 2. Backend
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head

# 3. Frontend
cd ..\frontend
npm install
```

## 6. Khởi động hệ thống

### Khởi động nhanh bằng Script:
```powershell
.\scripts\start-dev.ps1
```

### Hoặc chạy riêng từng thành phần:
```powershell
# Terminal 1 — Backend
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 2 — Frontend
cd frontend
npm run dev
```

### Địa chỉ truy cập:
- **Ứng dụng Web**: http://localhost:5173
- **Swagger UI (OpenAPI)**: http://127.0.0.1:8000/docs
- **OpenAPI JSON**: http://127.0.0.1:8000/openapi.json
- **Health Check**: http://127.0.0.1:8000/api/v1/gps/health

## 7. Tài khoản Demo cục bộ

Khi `SEED_DEMO_USERS=true` trong `.env` (chỉ dùng cho môi trường dev/demo, mật khẩu cấu hình qua biến môi trường):
- `caregiver` / `Caregiver123!` (Người thân quản lý & theo dõi)
- `elderly` / `Elderly123!` (Tài khoản người cao tuổi)
- `admin` / `Admin123!` (Quản trị)

## 8. Hướng dẫn sử dụng các chế độ

1. **Đăng nhập & Quản lý thiết bị (`/devices`)**:
   - Tạo thiết bị thật (tab *Thiết bị Thật*) hoặc thiết bị mô phỏng (tab *Thiết bị Mô phỏng*).
   - Nhấn **Mã ghép nối** để nhận `UUID thiết bị` + `Mã ghép nối 6 ký tự` (dùng 1 lần, hiệu lực 15 phút).
2. **Tracker Mode (`/tracker`)**:
   - Chọn thiết bị của tài khoản hoặc nhập `UUID` + `Mã ghép nối` để ghép nối trực tiếp trên smartphone.
   - Tích chọn **Tôi đồng ý chủ động chia sẻ vị trí** → nhấn **Bắt đầu chia sẻ vị trí**.
   - Khi mất mạng, dữ liệu được lưu đệm trong **IndexedDB** và tự động gửi batch khi có mạng lại.
   - Nhấn **Dừng chia sẻ vị trí** để gọi `clearWatch` và dừng thu thập ngay lập tức.
3. **Caregiver Dashboard (`/dashboard`)**:
   - Chọn thiết bị để theo dõi trực tiếp qua WebSocket (`/ws/v1/gps/{device_id}` với ticket ngắn hạn).
   - Quan sát marker, vòng sai số, đường lịch sử, chất lượng GPS và trạng thái kết nối.
4. **Simulation Mode (`/simulation`)**:
   - Tạo thiết bị mô phỏng riêng → chọn chế độ (Đứng yên / Đi bộ / Phương tiện), seed, độ nhiễu → nhấn **Bắt đầu**.
   - Có các nút kiểm thử: tiêm điểm GPS nhảy bất thường, gửi trùng `event_id`, gửi sai thứ tự thời gian, giả lập mất mạng & khôi phục đồng bộ.
5. **Lịch sử di chuyển (`/history`)**:
   - Lọc theo thiết bị, ngày giờ, chuyển đổi **Đã lọc cơ bản / Dữ liệu gốc (Raw)**, xem biểu đồ sai số và **Xuất CSV**.

## 9. Chạy bộ kiểm thử

```powershell
# Backend Unit, Integration & Security Tests (dùng DB tạm tách biệt)
cd backend
.\.venv\Scripts\pytest.exe -v

# Frontend Unit & Component Tests
cd ..\frontend
npm test

# Frontend Production Build (TypeScript + Vite)
npm run build

# End-to-End Test (cần Backend + Frontend đang chạy)
npx playwright test
```

## 10. Kiểm thử GPS thật trên Smartphone (HTTPS Local)

HTML5 Geolocation yêu cầu **Secure Context** (HTTPS hoặc `localhost`). Truy cập từ smartphone qua `http://192.168.x.x:5173` sẽ bị trình duyệt chặn lấy GPS.

**Cách thiết lập HTTPS local miễn phí bằng Script (không tắt bảo mật trình duyệt):**
1. Cài `mkcert` (miễn phí, mã nguồn mở): `winget install FiloSottile.mkcert`
2. Mở lại PowerShell tại thư mục `elderly-care-gps` và chạy:
   ```powershell
   .\scripts\setup-https.ps1
   ```
   Script tự động phát hiện IP LAN, tạo chứng chỉ vào `certs/dev-cert.pem`, `certs/dev-key.pem` và sao chép `certs/rootCA.pem`.
3. Cài file `certs/rootCA.pem` lên smartphone để thiết bị tin cậy chứng chỉ dev.
4. Khởi động ở chế độ HTTPS (Vite proxy tự động chuyển `/api` và `/ws` sang `wss://` cùng origin):
   ```powershell
   .\scripts\start-https.ps1
   ```

> **Giới hạn kỹ thuật Web GPS**: Trình duyệt web không bảo đảm duy trì định vị liên tục khi khóa màn hình hoặc đóng trình duyệt. Giai đoạn sau sẽ bổ sung Mobile App native để chạy nền ổn định.

## 11. Xử lý lỗi thường gặp

- **Lỗi `ModuleNotFoundError: No module named 'app'`**: Chạy `pytest` trong thư mục `backend/` (đã cấu hình `pytest.ini`).
- **Lỗi `PERMISSION_DENIED` trên Tracker**: Cấp lại quyền vị trí trong cài đặt trình duyệt và đảm bảo đang dùng `localhost` hoặc `https://`.
- **Bản đồ OpenStreetMap không tải được ảnh nền**: Kiểm tra kết nối Internet; dữ liệu tọa độ GPS vẫn được lưu bình thường.

## 12. Tài liệu kỹ thuật đi kèm

- [Kiến trúc hệ thống](docs/ARCHITECTURE.md)
- [Thiết kế Database](docs/DATABASE_DESIGN.md)
- [Hợp đồng dữ liệu GPS](docs/GPS_DATA_CONTRACT.md)
- [Tài liệu tích hợp API (JS, Python, Java, Flutter)](docs/API_INTEGRATION.md)
- [OpenAPI JSON](docs/openapi.json)
- [Báo cáo kiểm thử thực tế](docs/TEST_REPORT.md)
- [Giới hạn kỹ thuật & Bảo mật](docs/LIMITATIONS.md)
- [Lộ trình Phase 2](docs/PHASE_2_ROADMAP.md)
