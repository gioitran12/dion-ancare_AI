# Báo cáo Kiểm chứng & Tối ưu Thuật toán — Phase 2.1 (Algorithm Validation & Optimization)

> **Ngày thực hiện**: 2026-12-09  
> **Nguyên tắc thực nghiệm**: Bảo toàn 100% dữ liệu gốc trong SQLite, không tự bịa số liệu, tách biệt hoàn toàn **kết quả dữ liệu GPS thật (102 bản ghi, chưa có Ground Truth)** và **kết quả dữ liệu tổng hợp có Ground Truth (9 kịch bản)**, chưa bật bộ lọc mới làm mặc định cho luồng realtime.

---

## 1. Giải thích chính xác chênh lệch `1,809.00 m` vs `1,405.26 m` trên cùng 102 bản ghi

Kiểm tra từng cặp điểm liên tiếp trong `102 bản ghi` của thiết bị `Đường về trọ` cho thấy sự chênh lệch xuất phát duy nhất từ **ngưỡng phân đoạn khoảng trống thời gian (`gap_reset_sec`)**:

- Giữa bản ghi số **92** (`2026-12-08 18:18:37.999` giờ VN) và bản ghi số **93** (`2026-12-08 18:20:49.999` giờ VN), tồn tại **1 khoảng trống dài `dt = 132.00 giây`** với khoảng cách đường chim bay là **`403.73 m`** (tốc độ suy ra `3.06 m/s`).
- **Trong Phase 1 (`GPS_SEGMENT_GAP_SECONDS = 300 s`)**: vì `132 s ≤ 300 s`, hệ thống cộng thẳng đoạn mù `403.73 m` vào tổng quãng đường → `1,405.26 + 403.73 = 1,809.00 m`.
- **Trong Phase 2 (`gap_reset_sec = 120 s`)**: vì `132 s > 120 s`, hệ thống tách thành **2 đoạn quan sát liên tục** và không cộng đoạn mù `403.73 m` vào quãng đường quan sát → **`1,405.26 m`** (quan sát được) + **`403.73 m`** (khoảng cách qua đoạn mất dữ liệu).

**Thống nhất phương pháp đánh giá từ Phase 2.1 trở đi**:
- API `POST /api/v1/gps/analysis/compare` và giao diện `/analysis` tách rõ 2 trường:
  - `total_distance_m` (**Quãng đường quan sát được** trong các đoạn liên tục `dt ≤ gap_reset_sec`).
  - `unobserved_gap_distance_m` (**Khoảng cách chim bay qua các đoạn mất dữ liệu** `dt > gap_reset_sec`, hiển thị rõ `+gap ẩn: 403.7 m`).

---

## 2. Ablation Study 7 Phương pháp trên Dữ liệu GPS Thật (`n = 102`)

Cùng tập dữ liệu (`Đường về trọ`), cùng quy tắc phân đoạn (`gap_reset_sec = 120 s`), cùng 5 cửa sổ đứng yên phát hiện từ Raw GPS (`31 điểm / 377.5 s`):

| Phương pháp | Quãng đường quan sát | Gap ẩn (>120s) | Drift đứng yên (m / Max R) | Dịch chuyển vs Raw (TB / P95 / Max) | Góc rẽ TB | Điểm sửa | Thời gian |
|---|---:|---:|---:|---:|---:|---:|---:|
| **1. Raw GPS** | 1,405.26 m | 403.73 m | 42.97 m / 9.11 m | 0.00 / 0.00 / 0.00 m | 68.17° | 0 | 0.81 ms |
| **2. Raw GPS + DriftGuard** | 1,357.87 m | 403.73 m | 27.61 m / 8.28 m | 1.41 / 5.31 / 5.98 m | 48.43° | 41 | 0.83 ms |
| **3. Phase 1 Rules** | 1,405.26 m | 403.73 m | 42.97 m / 9.11 m | 0.00 / 0.00 / 0.00 m | 68.17° | 0 | 0.83 ms |
| **4. Standard Kalman** | 1,382.61 m | 403.29 m | 42.41 m / 9.11 m | 1.05 / 3.29 / 7.96 m | 53.47° | 99 | 16.57 ms |
| **5. Standard Kalman + DriftGuard** | 1,338.59 m | 403.29 m | 32.82 m / 8.28 m | 2.03 / 5.69 / 7.96 m | 44.62° | 100 | 21.45 ms |
| **6. Adaptive-R Kalman** | **1,361.85 m** | 403.69 m | **41.43 m** / 9.12 m | **0.86 / 3.31 / 6.32 m** | **53.62°** | 100 | 17.13 ms |
| **7. Adaptive-R Kalman + DriftGuard** | **1,292.51 m** | 403.69 m | **27.45 m** / 8.28 m | **2.10 / 5.69 / 11.39 m** | **39.06°** | 100 | 20.93 ms |

> *Lưu ý*: Do chưa có Ground Truth, độ dịch chuyển so với Raw **không phải sai số vị trí thực tế**.

---

## 3. Cơ sở của hệ số `0.7071` trong Adaptive-R Kalman & Độ nhạy tham số

- **Cơ sở toán học**: Hệ điều hành (iOS CoreLocation / Android Fused Location) định nghĩa `accuracy_m` là ước lượng bán kính vòng tròn tin cậy ~68% trong mặt phẳng 2D ($r_{68\%}$). Nếu giả định nhiễu 2 chiều đẳng hướng độc lập $\sigma_x = \sigma_y = \sigma_{1D}$:
  - Theo chuẩn bình phương tổng $\sigma_x^2 + \sigma_y^2 = r^2 \implies \sigma_{1D} = r / \sqrt{2} \approx 0.7071\,r$.
  - Theo phân bố Rayleigh 2D chính xác cho mức tin cậy 68%: $r_{68\%} = \sigma_{1D}\sqrt{-2\ln(1 - 0.68)} \approx 1.51\,\sigma_{1D} \implies \sigma_{1D} \approx 0.66\,r_{68\%}$.
- **Giới hạn quan trọng**: Trong thực tế, `accuracy_m` **không phải độ lệch chuẩn thực tế đã đo kiểm** (thường bị làm tròn sàn 35m trong nhà hoặc sai lệch do phản xạ đa đường). Do đó hệ thống **cho phép cấu hình `adaptive_r_scale` ($\alpha$)** trong API và UI (`/analysis`).
- **Kết quả khảo sát độ nhạy $\alpha \in \{0.5, 0.7071, 1.0, 1.5\}$ trên 102 bản ghi thật**:

| `adaptive_r_scale` ($\alpha$) | Quãng đường quan sát | Drift đứng yên | Dịch chuyển TB vs Raw | Dịch chuyển Max vs Raw | Góc rẽ TB |
|---:|---:|---:|---:|---:|---:|
| `0.50` | 1,371.64 m | 41.46 m | 0.71 m | 4.68 m | 57.67° |
| **`0.7071` (mặc định)** | **1,361.85 m** | **41.43 m** | **0.86 m** | **6.32 m** | **53.62°** |
| `1.00` | 1,350.88 m | 41.48 m | 1.12 m | 7.74 m | 50.86° |
| `1.50` | 1,337.88 m | 42.22 m | 1.46 m | 9.75 m | 47.37° |

$\alpha$ tăng → bộ lọc tin vào mô hình quán tính hơn đo lường (mượt hơn nhưng dịch chuyển khỏi Raw lớn hơn). Mức `0.7071` cân bằng tốt và có thể hiệu chỉnh lại sau khi có dữ liệu Ground Truth.

---

## 4. Kiểm tra DriftGuard với Chuyển động Chậm của Người cao tuổi & Độ trễ Khởi hành

Kịch bản tổng hợp: đứng yên 60 giây (`dt = 5s`), sau đó bắt đầu đi bộ rất chậm ở tốc độ `0.4 m/s` (1.44 km/h), `0.6 m/s` (2.16 km/h) và `0.8 m/s` (2.88 km/h) trong 60 giây:

| Tốc độ đi bộ | `drift_radius_m` | Quãng đường thật | Quãng đường DriftGuard | Quãng đường bị mất | Độ trễ phát hiện khởi hành |
|---:|---:|---:|---:|---:|---:|
| `0.4 m/s` (rất chậm) | 6.0 m | 24.0 m | 24.0 m | 0.0 m | **10.0 s** (2 mẫu) |
| `0.4 m/s` (rất chậm) | 4.0 m | 24.0 m | 24.0 m | 0.0 m | **10.0 s** (2 mẫu) |
| `0.4 m/s` (rất chậm) | 3.0 m | 24.0 m | 24.0 m | 0.0 m | **5.0 s** (1 mẫu) |
| `0.6 m/s` (chậm) | 3.0–6.0 m | 36.0 m | 36.0 m | 0.0 m | **0.0 s** |
| `0.8 m/s` (bình thường) | 3.0–6.0 m | 48.0 m | 48.0 m | 0.0 m | **0.0 s** |

- **Kết luận**: Với tốc độ đi bộ ≥ `0.6 m/s`, DriftGuard **không làm mất chuyển động và không gây trễ khởi hành**. Chỉ khi người cao tuổi bước rất chậm (`≤ 0.4 m/s`) mới có độ trễ **5–10 giây** để phá vỡ bán kính neo (nhưng sau khi phá neo tổng quãng đường vẫn giữ nguyên, không bị mất). Khuyến nghị giữ DriftGuard dạng **tùy chọn độc lập** và cân nhắc `drift_radius_m = 3–4 m` cho người cao tuổi đi rất chậm.

---

## 5. Phân tích nguyên nhân Moving Average & Median lệch `219–251 m` + Thử nghiệm Giới hạn Cửa sổ theo Thời gian

- **Nguyên nhân**: Trong 102 bản ghi thật có 9 khoảng `dt > 30 s` (nhưng `< 120 s` nên chưa reset). Cửa sổ chỉ giới hạn theo số mẫu (`w = 3`) đã lấy trung bình/trung vị điểm hiện tại với 2 điểm cách đó 1–2 phút, kéo giật tọa độ lùi lại tới `219.79 m` (MA) và `251.30 m` (Median).
- **Giải pháp đã cài đặt (`max_window_sec`)**: Tự động loại các mẫu cũ hơn `max_window_sec` khỏi cửa sổ trượt nhân quả. Kết quả trên cùng 102 bản ghi thật:

| Phương pháp | Giới hạn thời gian (`max_window_sec`) | Quãng đường quan sát | Dịch chuyển TB vs Raw | Dịch chuyển Max vs Raw | Góc rẽ TB |
|---|---:|---:|---:|---:|---:|
| Moving Average (w=3) | Không giới hạn | 923.96 m | 11.89 m | **219.79 m** | 33.14° |
| Moving Average (w=3) | `30 s` | 1,076.98 m | 6.96 m | 150.90 m | 36.72° |
| Moving Average (w=3) | **`20 s`** | 1,187.49 m | 5.46 m | **70.12 m** | 35.23° |
| Moving Average (w=3) | **`15 s`** | 1,264.76 m | 4.65 m | **44.26 m** | 37.06° |
| Median Filter (w=3) | Không giới hạn | 969.83 m | 11.76 m | **251.30 m** | 36.57° |
| Median Filter (w=3) | `30 s` | 1,079.41 m | 7.73 m | 203.84 m | 42.78° |
| Median Filter (w=3) | **`20 s`** | 1,212.39 m | 5.72 m | **70.24 m** | 43.13° |
| Median Filter (w=3) | **`15 s`** | 1,282.76 m | 4.96 m | **48.59 m** | 40.79° |

Giới hạn thời gian `15–20 s` giảm độ giật lùi hơn **3–5 lần**, tuy nhiên vẫn kém Adaptive-R Kalman (`max = 6.32 m`) khi phương tiện di chuyển nhanh.

---

## 6. Kiểm thử Tổng hợp 9 Kịch bản có Ground Truth *(Tách biệt hoàn toàn với Dữ liệu Thật)*

> **Cảnh báo tách biệt**: Bảng dưới đây là **dữ liệu tổng hợp có Ground Truth** dùng để kiểm chứng tính đúng đắn toán học của thuật toán, **không phải** kết quả đo ngoài thực tế.

| Kịch bản Ground Truth | Phương pháp | RMSE (m) | Median Err (m) | P95 Err (m) | Sai số quãng đường | Tracking Lag (m) |
|---|---|---:|---:|---:|---:|---:|
| **1. Đứng yên** (`0 m`) | Raw | 11.71 | 10.29 | 18.40 | +415.6 m | 0.00 |
| | MA (`20s`) | **7.25** | **5.55** | 12.85 | +151.1 m | 0.00 |
| | AdaptiveKalman+DG | 10.05 | 7.43 | 16.63 | +282.1 m | 0.00 |
| **2. Đi bộ chậm (`0.7 m/s`, `101.5 m`)** | Raw | 8.13 | 7.79 | 12.24 | +217.3% | 2.24 |
| | MA (`20s`) | **6.87** | **6.22** | 10.32 | **+10.7%** | 5.29 |
| | StdKalman / AdaptiveKalman | 6.93 / 7.43 | 6.65 / 6.77 | 10.28 / 11.16 | +129.5% / +161.1% | **2.28** |
| **3. Đổi hướng đột ngột 90°/180° (`245 m`)** | Raw | 8.29 | 6.70 | 14.39 | +69.4% | -0.33 |
| | MA (`20s`) | 7.91 | 7.30 | 11.54 | -1.2% | 6.13 |
| | StdKalman / AdaptiveKalman | **7.20** / 7.63 | **6.02** / 6.46 | **11.45** / 12.06 | +37.7% / +47.1% | **-0.30** |
| **4. Dừng → Tiếp tục (`138 m`)** | Raw | 7.82 | 7.17 | 11.93 | +151.8% | -0.26 |
| | MA (`20s`) | **6.32** | **5.54** | **10.48** | +30.3% | 4.35 |
| | AdaptiveKalman+DG | 7.22 | 6.24 | 11.65 | +91.5% | **-0.24** |
| **5. Phương tiện (`12 m/s`, `1740 m`)** | Raw | 11.66 | 10.66 | 18.97 | +0.8% | -1.31 |
| | MA (`20s`) / Median (`20s`) | 57.45 / 57.81 | 58.91 / 56.72 | 68.64 / 72.13 | -3.5% / -2.7% | **57.62** (trễ nặng!) |
| | **AdaptiveKalman** | **10.81** | **9.84** | **17.29** | **+0.5%** | **-0.87** |
| **6. GPS Drift tương quan (`0 m`)** | Raw | 6.07 | 5.87 | 9.88 | +68.4 m | 0.00 |
| | MA (`20s`) | **5.85** | **5.48** | **8.75** | +41.8 m | 0.00 |
| | AdaptiveKalman+DG | 6.53 | 7.22 | 8.97 | **+36.7 m** | 0.00 |
| **7. GPS Outlier (`+500m`, `203 m`)** | Raw | 106.77 | 7.04 | 17.12 | +644.3% | -17.04 |
| | StdKalman / AdaptiveKalman | **6.91** / 7.49 | **5.88** / 6.19 | **11.28** / 12.05 | +41.8% / +53.8% | **0.11** |
| **8. `dt` không đều + acc 5m/35m (`895.5 m`)** | Raw | 22.95 | 5.59 | 50.52 | +57.0% | -3.06 |
| | StdKalman | 20.76 | 7.08 | 47.18 | +39.2% | -4.12 |
| | **AdaptiveKalman** | **16.15** | **5.49** | **44.69** | +27.5% | **-2.38** |
| **9. Mất dữ liệu dài (`dt=200s`, `210 m`)** | Raw | 8.87 | 7.65 | 14.53 | +66.8% | 1.25 |
| | MA (`20s`) | 10.11 | 10.21 | 14.51 | -0.3% | 7.78 |
| | **StdKalman / AdaptiveKalman** | **7.96** / 8.32 | **6.40** / 6.58 | **14.03** / 14.09 | +38.3% / +48.5% | **1.34** |

- Toàn bộ dữ liệu JSON chi tiết lưu tại [phase2_1_validation_results.json](../research/phase2_1_validation_results.json).

---

## 7. Hướng dẫn Thu thập Dữ liệu GPS Thật có Tham chiếu (Ground Truth Protocol)

| Loại bài đo | Cách thực hiện ngoài thực địa | Thông số chuẩn cần ghi tay | Mục tiêu kiểm chứng |
|---|---|---|---|
| **1. Mốc tĩnh cố định** | Đứng yên 10 phút tại 2 mốc ngoài trời thoáng & 1 mốc trong nhà gần cửa sổ (đánh dấu chính xác tọa độ mốc trên bản đồ vệ tinh) | Tọa độ mốc $(\phi^*, \lambda^*)$, thời điểm bắt đầu/kết thúc | Đo RMSE tĩnh thật, phân bố `accuracy_m` vs sai số thật, hiệu chuẩn $\alpha$ và `drift_radius_m` |
| **2. Đường thẳng chuẩn** | Đi bộ chậm (`~0.8–1.2 m/s`) dọc vỉa hè thẳng hoặc đường chạy sân vận động dài đúng `200 m` / `400 m` (2 lượt đi–về) | Chiều dài chuẩn (m), tổng thời gian bấm giờ | Kiểm chứng sai số quãng đường (%) và độ lệch ngang (cross-track error) |
| **3. Chữ L / U (rẽ gắt)** | Đi bộ theo 2 cạnh vuông góc công viên/sân (mỗi cạnh `100 m`), dừng 30 giây ở góc rẽ | Thời điểm rẽ, chiều dài 2 cạnh | Đánh giá cắt góc (corner cutting) và độ trễ khởi hành của DriftGuard |
| **4. Phương tiện + Đô thị** | Đi xe máy/ô tô trên tuyến phố quen thuộc dài `2–3 km` có dừng đèn đỏ | Quãng đường đồng hồ xe (odometer), điểm dừng đèn đỏ | Kiểm chứng Tracking Lag khi tốc độ 8–12 m/s và tách tập Tuning vs Evaluation |

---

## 8. Nghiên cứu Phương án Miễn phí & Bảo mật gửi GPS qua 4G / Ngoài mạng LAN

> *Chưa tự mở cổng hoặc công khai Backend ra Internet trong bước này.*

| Phương án (Miễn phí) | Cơ chế hoạt động | Ưu điểm bảo mật & kỹ thuật | Hạn chế |
|---|---|---|---|
| **1. Tailscale (Khuyên dùng cho Demo / Gia đình)** | VPN lưới riêng tư (WireGuard) giữa laptop & smartphone; không mở cổng Internet công khai | Miễn phí tới 100 thiết bị cá nhân; mã hóa đầu cuối WireGuard; có `tailscale cert` cấp HTTPS hợp lệ (Let's Encrypt) cho tên miền nội bộ `*.ts.net` → **không cần cài `rootCA.crt` thủ công** | Cần cài ứng dụng Tailscale trên smartphone và bật VPN khi kiểm thử |
| **2. Cloudflare Tunnel (`cloudflared`) + Cloudflare Access** | Kết nối outbound từ laptop lên Cloudflare Edge; không mở port router; bảo vệ bằng chính sách Zero Trust Access | Miễn phí cho nhu cầu nhỏ; tự có HTTPS/WSS chuẩn công cộng; không lộ IP thật | Cần có 1 tên miền riêng (hoặc Quick Tunnel đổi URL mỗi lần chạy); lưu lượng đi qua hạ tầng bên thứ ba |
| **3. WireGuard tự dựng trên VPS** | VPN tự quản hoàn toàn | Tự chủ 100% | Cần VPS có IP tĩnh (có thể phát sinh chi phí thuê server, không phù hợp ràng buộc 0 chi phí hiện tại) |

**Đề xuất**: Dùng **Tailscale + Tailscale HTTPS (`*.ts.net`)** cho giai đoạn kiểm thử 4G thực tế tiếp theo — hoàn toàn miễn phí, không công khai Backend ra Internet, không mở port router và tương thích 100% với HTTPS/WSS hiện tại.

---

## 9. Kết luận, Hạn chế & Phương pháp Đề xuất

- **Phương pháp đề xuất cho Phase 2 (ứng viên chính sau khi có Ground Truth)**: **Adaptive-R 2D Kalman Filter** (`adaptive_r_scale` cấu hình mặc định `0.7071`, `gap_reset_sec = 120 s`) kết hợp **Stationary Drift Suppression** dạng tùy chọn độc lập (`drift_radius_m = 4–6 m` tùy tốc độ đi bộ người cao tuổi).
- **Lý do lựa chọn**:
  1. Xử lý đúng toán học trên hệ ENU mét với $\Delta t_k$ biến thiên thực tế, không bị giật lùi `219–251 m` như MA/Median khi `dt` không đều và không bị trễ `57 m` khi đi phương tiện.
  2. Vượt trội rõ rệt Standard Kalman khi `accuracy_m` biến thiên hai đỉnh 5m/35m (`RMSE 16.15 m` vs `20.76 m` ở kịch bản `8_irregular_dt`).
  3. Ổn định số học (Joseph form), xử lý an toàn mọi edge case, tốc độ xử lý `< 0.2 ms/điểm`.
- **Hạn chế cần hoàn thiện trước khi bật mặc định cho realtime**:
  1. Khi đứng yên với nhiễu trắng lớn, Constant-Velocity Kalman (`sigma_a = 0.6 m/s²`) vẫn dao động mạnh hơn Moving Average → cần thu thập thêm dữ liệu Ground Truth để tinh chỉnh $\sigma_a$ (hoặc bổ sung Zero-Velocity Update khi đứng yên).
  2. Chưa có Ground Truth ngoài thực địa để chốt bộ tham số cuối cùng (tách tập Tuning / Evaluation).

---

## 10. Kết quả Kiểm thử Toàn bộ Phase 1 + Phase 2 + Phase 2.1

- **Backend `pytest -v`**: **18/18 PASS** (gồm toàn bộ Unit, Integration, Security Phase 1 + Synthetic Ground-Truth, Time-Bounded Window, và Analysis API Phase 2/2.1).
- **Frontend `npm test` (Vitest)**: **9/9 PASS**.
- **Frontend Production Build (`tsc -b && vite build`)**: **PASS** (0 lỗi TypeScript).
- **Live Chrome HTTPS E2E (`/analysis`)**: **PASS** (xác nhận hiển thị rõ `quãng đường quan sát` + `+gap ẩn: 403.7 m`, tham số `max_window_sec`, bảng so sánh và xuất CSV/JSON).
