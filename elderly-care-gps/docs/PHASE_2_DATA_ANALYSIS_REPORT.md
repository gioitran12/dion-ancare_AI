# Báo cáo Kiểm tra, Phân tích Dữ liệu GPS Thật & Kế hoạch Phase 2 (GPS Accuracy Optimization)

> **Ngày thực hiện**: 2026-12-09  
> **Nguồn dữ liệu**: Dữ liệu GPS thật thu thập từ smartphone vật lý (iOS Safari qua HTTPS/WSS LAN) ngày 2026-12-08, đọc ở chế độ **read-only**, không bổ sung dữ liệu giả.  
> **Giới hạn đánh giá quan trọng**: Chưa có dữ liệu tọa độ chuẩn (**Ground Truth**) đo bằng thiết bị tham chiếu (RTK-GPS / khảo sát trắc địa). Mọi giá trị `accuracy_m` trong báo cáo là **sai số ước lượng do hệ điều hành/trình duyệt báo cáo**, **không phải** sai số vị trí thực tế đã được xác minh.

---

## 1. Kiểm tra trạng thái Phase 1 & Sao lưu Database

- **Kiểm thử tự động Phase 1**:
  - Backend `pytest`: **11/11 PASS** (dùng SQLite tạm tách biệt).
  - Frontend `vitest`: **8/8 PASS**.
- **Sao lưu & bảo toàn dữ liệu gốc**:
  - Đã sao lưu an toàn bằng SQLite Online Backup API tới `backups/elderly_care_gps_backup_20261209.db`.
  - Kết quả kiểm tra toàn vẹn: `PRAGMA integrity_check = ok` (`111` bản ghi tổng: `102` thật + `9` mô phỏng).
  - Toàn bộ bản ghi gốc trong `backend/elderly_care_gps.db` được giữ nguyên 100%, không chỉnh sửa hay xóa.

---

## 2. Phân tách Thiết bị & Dữ liệu Thật vs Mô phỏng

| Phân loại | Số thiết bị | Số bản ghi GPS | Ghi chú |
|---|---:|---:|---|
| **Thiết bị Thật (`is_simulated = 0`)** | 2 | **102** | `Đường về trọ` (102 bản ghi), `Điện thoại 01` (0 bản ghi) |
| **Thiết bị Mô phỏng (`is_simulated = 1`)** | 3 | 9 | Tách biệt hoàn toàn, **không** đưa vào phân tích dưới đây |

- **Tập dữ liệu nghiên cứu xuất CSV**: `research/real_gps_dataset_20261208.csv` (UTF-8 BOM, 102 dòng thật, 21 cột gồm cả `dt_sec`, `step_distance_m`, `derived_speed_mps`, `latency_sec`).
- **Script tái lập phân tích**: [analyze_real_gps.py](../scripts/analyze_real_gps.py).

---

## 3. Thống kê Thời gian Thu thập & Chu kỳ Cập nhật (`dt`)

- **Thiết bị chính**: `Đường về trọ` (`source = browser_real`, `912e3818-28ae-4e0b-bcd3-8f4eee9fa056`).
- **Khung thời gian (Asia/Ho_Chi_Minh)**: `18:06:07` → `18:27:01` ngày 08/12/2026 (**20.90 phút** / `1254.1 giây`).
- **Khoảng thời gian giữa 2 lần cập nhật liên tiếp (`dt`, `n = 101`)**:

| Chỉ số | Mean | Median | Min | Max | StdDev | P95 |
|---|---:|---:|---:|---:|---:|---:|
| **`dt` (giây)** | **12.42 s** | **5.00 s** | **1.00 s** | **132.00 s** | **21.48 s** | **62.99 s** |

- Số khoảng trống `dt > 30s`: **9 lần** (lớn nhất `132.0 s`).
- Số khoảng ngắt đoạn `dt > 300s`: **0 lần** → toàn bộ hành trình là 1 đoạn liên tục theo ngưỡng Phase 1.
- **Nhận xét kỹ thuật**: Chu kỳ lấy mẫu **không đều (non-uniform)** do đặc tính `watchPosition` của trình duyệt (trung vị 5s theo throttle phía client, nhưng P95 tới 63s và cực đại 132s). Thuật toán lọc ở Phase 2 **bắt buộc xử lý bước thời gian biến thiên $\Delta t_k$**.

---

## 4. Phân tích Sai số ước tính (`accuracy_m`)

> *Nhắc lại*: Đây là giá trị `coords.accuracy` do thiết bị báo cáo, không phải sai số thực tế so với ground truth.

| Chỉ số | Mean | Median | Min | Max | StdDev | P95 |
|---|---:|---:|---:|---:|---:|---:|
| **`accuracy_m` (mét)** | **17.71 m** | **4.81 m** | **4.08 m** | **47.75 m** | **14.91 m** | **35.00 m** |

**Phân bố mức chất lượng theo ngưỡng thử nghiệm Phase 1**:
- `EXCELLENT` (≤ 10m): **53 điểm (52.0%)** — giai đoạn ngoài trời bắt vệ tinh GPS rõ.
- `GOOD` (10–30m): **9 điểm (8.8%)** — giai đoạn chuyển tiếp.
- `MEDIUM` (30–50m): **40 điểm (39.2%)** — giai đoạn trong nhà / che khuất (iOS thường trả sàn `35.0 m` khi dùng định vị Wi-Fi/tổng hợp).
- `POOR` (50–100m) và `VERY_POOR` (> 100m): **0 điểm (0%)**.

**Nhận xét**: Phân bố sai số có dạng **hai đỉnh rõ rệt (bimodal)**: ~`4.8 m` ngoài trời và ~`35 m` trong nhà/che khuất. Điều này cho thấy **Kalman Filter có ma trận nhiễu đo thích nghi theo `accuracy_m`** ($R_k \propto \sigma_{\text{acc}}^2$) sẽ phù hợp hơn nhiều so với lọc trung bình đồng trọng số.

---

## 5. Độ trễ truyền dữ liệu, Trùng lặp, Dữ liệu thiếu & Điểm nhảy

### 5.1. Độ trễ truyền dữ liệu (`received_at - recorded_at`)

| Nhóm truyền dữ liệu | Số bản ghi | Mean | Median | Min | Max | P95 |
|---|---:|---:|---:|---:|---:|---:|
| **Truyền trực tuyến (`< 30s`)** | 19 | 4.28 s | 1.92 s | 1.81 s | 29.19 s | 10.09 s |
| **Lưu đệm Offline IndexedDB & đồng bộ Batch (`≥ 30s`)** | 83 | 748.25 s | 778.05 s | 42.19 s | 1009.97 s | 983.23 s |

- Chứng minh thực tế: Cơ chế **IndexedDB Offline Queue + Batch Sync** đã bảo toàn 83 bản ghi trong lúc mất kết nối laptop (~16.8 phút) và đồng bộ về **không mất bản ghi, không trùng lặp**.

### 5.2. Trùng lặp, Dữ liệu thiếu & Bất thường tốc độ
- **Trùng `event_id`**: `0` bản ghi.
- **Thứ tự nhận đảo ngược**: `0` lỗi sau khi batch được sắp xếp theo `recorded_at`.
- **Bước có tọa độ trùng hệt nhau (`step_distance = 0m`)**: `7` cặp (tọa độ cache khi đứng yên).
- **Trường cảm biến bị `null`**:
  - `accuracy_m`: `0/102` (0%)
  - `altitude_m`: `0/102` (0%)
  - `speed_mps`: **`41/102` (40.2%)** — chủ yếu lúc đứng yên/trong nhà trình duyệt trả `null`.
  - `heading_deg`: **`46/102` (45.1%)**.
  - `session_id`: `1/102` (bản ghi gửi trước khi khởi tạo phiên hoặc sau khi phiên đóng).
- **Điểm nhảy bất thường (Phase 1 ngưỡng 45 m/s)**: `0` điểm.
- **Tốc độ suy ra (`Haversine / dt`)**: Mean `1.39 m/s`, Median `0.94 m/s`, P95 `4.52 m/s`, Max **`9.72 m/s` (~35.0 km/h)** — khớp sát với tốc độ cực đại do thiết bị báo cáo (`9.53 m/s` ~ 34.3 km/h), không có gai tốc độ > 15 m/s.

---

## 6. Phân tích GPS Drift khi Thiết bị Đứng yên

Bằng tiêu chí nhận diện cửa sổ đứng yên (≥ 3 điểm liên tiếp có `speed_mps ≤ 0.3 m/s` hoặc dịch chuyển bước `< 5 m`), phát hiện **5 khoảng đứng yên (tổng 31 điểm)**:

| Cửa sổ đứng yên | Số điểm | Thời lượng | Bán kính drift TB | Bán kính drift Max | Quãng đường ảo cộng thêm | Accuracy TB báo cáo |
|---|---:|---:|---:|---:|---:|---:|
| Đầu hành trình (trong nhà, `idx 11–18`) | 8 | 78.5 s | 1.36 m | 2.44 m | 7.77 m | 35.00 m |
| Dừng giữa đường 1 (`idx 55–65`) | 11 | 45.0 s | 1.92 m | 4.84 m | 10.68 m | 4.75 m |
| Dừng giữa đường 2 (`idx 73–75`) | 3 | 9.0 s | 0.88 m | 1.13 m | 3.49 m | 4.75 m |
| Dừng giữa đường 3 (`idx 78–81`) | 4 | 14.0 s | 1.86 m | 3.62 m | 6.86 m | 4.75 m |
| Về tới trọ (`idx 97–101`) | 5 | 231.0 s | 5.67 m | **9.11 m** | **14.17 m** | 14.91 m |
| **Tổng cộng** | **31** | **377.5 s** | — | **9.11 m** | **42.97 m** | — |

- **Kết luận về GPS Drift**: Riêng trong ~6.3 phút đứng yên, nhiễu GPS đã tạo ra **`42.97 m` quãng đường ảo** (chiếm **2.38%** tổng quãng đường chuyến đi). Nếu người cao tuổi ở trong nhà nhiều giờ liền, hiện tượng drift này sẽ làm phồng quãng đường ước tính lên hàng trăm mét đến hàng km nếu không có bộ lọc làm mượt & phát hiện đứng yên.

---

## 7. So sánh Raw GPS vs Phase 1 Filtered & Tính hợp lý Quãng đường

| Chỉ số | Giá trị | Đánh giá |
|---|---:|---|
| **Quãng đường Raw GPS (Haversine)** | **1,809.00 m** | Tổng tất cả 101 bước liên tiếp |
| **Quãng đường Phase 1 Filtered** | **1,809.00 m** | Chênh lệch `0.00 m` (vì không có điểm `is_outlier` và không có điểm `VERY_POOR > 100m`) |
| **Khoảng cách chim bay (Đầu → Cuối)** | 899.44 m | Hệ số uốn khúc (tortuosity) = `2.01` — hợp lý với đường phố đô thị |
| **Tốc độ trung bình toàn chuyến** | **5.19 km/h** | Hợp lý cho hành trình 20.9 phút gồm cả 6.3 phút đứng yên/dừng đèn đỏ |

**Nhận định quan trọng**: Bộ lọc luật cơ bản của Phase 1 chỉ chặn được các cú nhảy cực đoan (`> 45 m/s` hoặc `accuracy > 100 m`), **chưa làm mượt được dao động nhỏ (jitter) và chưa triệt tiêu được GPS Drift khi đứng yên (`42.97 m`)**.

---

## 8. Biểu đồ Phân tích Chất lượng Dữ liệu

Các biểu đồ vector SVG (mã nguồn mở, sinh trực tiếp từ dữ liệu thật) được lưu tại `research/charts/`:
1. Sai số ước tính `accuracy_m` theo thời gian: [01_accuracy_over_time.svg](../research/charts/01_accuracy_over_time.svg)
2. Độ trễ truyền dữ liệu (Latency) & chu kỳ lấy mẫu (`dt`): [02_sampling_interval_and_latency.svg](../research/charts/02_sampling_interval_and_latency.svg)
3. Tốc độ suy ra vs Tốc độ thiết bị báo cáo: [03_speed_profile.svg](../research/charts/03_speed_profile.svg)
4. Quỹ đạo 2D theo mét tương đối ENU (đã ẩn danh tọa độ tuyệt đối): [04_trajectory_2d_meters.svg](../research/charts/04_trajectory_2d_meters.svg)

---

## 9. Đánh giá các vấn đề còn tồn tại của Phase 1 (từ dữ liệu thực tế)

1. **Chưa lọc được jitter & stationary drift**: Raw và Filtered hiện trùng khớp 100% (`1809 m`), vẫn cộng dồn `42.97 m` quãng đường ảo khi đứng yên.
2. **Chu kỳ lấy mẫu không đều (`dt` từ 1s đến 132s)**: Nếu chỉ dùng ngưỡng tách đoạn 300s, các khoảng trống 60–132s vẫn vẽ đường thẳng cắt qua tòa nhà; cần đánh dấu mức độ tin cậy của từng đoạn theo `dt`.
3. **Thiếu trường `speed_mps` (40.2%) và `heading_deg` (45.1%)**: Không thể phụ thuộc hoàn toàn vào tốc độ/hướng từ trình duyệt; thuật toán Phase 2 phải ước lượng vận tốc từ chuỗi tọa độ + `dt`.
4. **Hạn chế Ground Truth**: Chưa có đường chuẩn thực tế nên chưa thể đo sai số tuyệt đối (RMSE theo mét so với vị trí thật); trong Phase 2 cần đánh giá bằng các tiêu chí khách quan không cần ground truth (độ giảm drift khi đứng yên, độ mượt quỹ đạo / giảm độ cong đột ngột, độ ổn định quãng đường, độ trễ đáp ứng khi rẽ góc) và tiến hành đo kiểm có điểm mốc tham chiếu cố định nếu cần.
5. **Giới hạn nền của Web Browser**: Khi khóa màn hình trình duyệt dừng `watchPosition` (đã xác nhận thực tế ở lần chạy thử đầu tiên lúc 16:46→18:04).

---

## 10. Kế hoạch Triển khai Phase 2 — GPS Accuracy Optimization

> **Nguyên tắc bắt buộc**: Giữ nguyên kiến trúc Modular Monolith, **tuyệt đối không ghi đè dữ liệu Raw** trong `location_records`, cắm toàn bộ bộ lọc qua ranh giới `LocationFilterInterface` đã chuẩn bị sẵn tại [adapters/base.py](../backend/app/adapters/base.py), chưa chuyển MapLibre và chưa làm Mobile App.

### Giai đoạn 2.1 — Chuẩn hóa Pipeline Lọc & Lưu trữ Kết quả So sánh
- Bổ sung bảng/cấu trúc lưu hoặc tính toán theo chế độ lọc (`filter_mode = raw | moving_average | median | kalman`) mà **không sửa bảng gốc `location_records`**.
- Thiết kế module `backend/app/services/filters/` kế thừa `LocationFilterInterface`:
  1. **Moving Average Filter (`moving_average.py`)**:
     - Cửa sổ trượt kích thước cấu hình ($N = 3$ hoặc $5$), có biến thể **Inverse-Variance Weighted Moving Average** (trọng số $w_i = 1 / \sigma_{\text{acc}, i}^2$) để điểm ngoài trời `4.8m` có trọng số cao hơn điểm trong nhà `35m`.
     - Tự động reset cửa sổ khi gặp khoảng trống thời gian $\Delta t > 60\text{s}$ để tránh kéo lệch tọa độ qua khoảng mất tín hiệu.
  2. **Median Filter (`median_filter.py`)**:
     - Lọc trung vị độc lập theo vĩ độ/kinh độ (hoặc hệ ENU cục bộ) trên cửa sổ $N = 3, 5$ điểm; rất hiệu quả để triệt tiêu các gai nhảy cục bộ (1–2 điểm) mà không làm nhòe góc rẽ như Moving Average.
  3. **2D Constant-Velocity Kalman Filter thích nghi (`kalman_filter.py`)**:
     - Chuyển tọa độ sang hệ phẳng cục bộ ENU (mét) quanh điểm neo để tính toán chính xác theo mét rồi chuyển ngược về WGS84.
     - Vector trạng thái 4 chiều: $\mathbf{x}_k = [e_k, n_k, v_{e,k}, v_{n,k}]^T$ với ma trận chuyển trạng thái dùng **bước thời gian thực biến thiên $\Delta t_k$**.
     - Ma trận nhiễu đo **thích nghi theo sai số báo cáo**: $R_k = \text{diag}(\sigma_{\text{acc},k}^2, \sigma_{\text{acc},k}^2)$ (chặn dưới $3\text{m}$ để tránh tin tuyệt đối vào 1 điểm nhiễu).
     - Nhiễu quá trình $Q(\Delta t_k)$ cấu hình theo chuyển động người cao tuổi / đô thị; tự động khởi tạo lại (re-initialize) nếu $\Delta t_k > 120\text{s}$ hoặc khoảng cách Mahalanobis vượt ngưỡng.
     - Kết hợp **Stationary Drift Guard** (không cộng quãng đường khi bước lọc nhỏ hơn ngưỡng nhiễu và bán kính cụm đứng yên nhỏ).

### Giai đoạn 2.2 — Đánh giá & So sánh Thực nghiệm trên Bộ dữ liệu Thật (`102 bản ghi`)
- Chạy offline benchmark 4 cấu hình (`raw`, `moving_average`, `median`, `kalman`) trên chính file `research/real_gps_dataset_20261208.csv` và trên các kịch bản Simulation (có ground truth biết trước của tuyến Hà Nội!).
- So sánh định lượng:
  - Trên **Simulation (có Ground Truth)**: RMSE (m), MAE (m), P95 error (m), sai số quãng đường (%).
  - Trên **Dữ liệu thật (chưa có Ground Truth)**: Mức giảm quãng đường drift ảo (mục tiêu giảm từ `42.97 m` xuống `< 10 m`), độ mượt góc rẽ, độ giữ hình dạng lộ trình thực tế (không bị cắt góc quá mức), thời gian xử lý/điểm (ms).

### Giai đoạn 2.3 — API & Giao diện So sánh trên Dashboard / History
- Mở rộng query param `filter=raw|moving_average|median|kalman` trên `GET /api/v1/gps/devices/{device_id}/locations/history` và `summary` (tương thích ngược 100% với `mode=raw|filtered` của Phase 1).
- Trên `/history`, cho phép người dùng chọn bộ lọc và bật chế độ **So sánh trực quan Raw vs Filtered** (2 đường polyline màu khác nhau trên cùng bản đồ OpenStreetMap + bảng so sánh quãng đường & độ giảm drift).
- Bổ sung bộ Unit Test & Integration Test cho cả 3 bộ lọc trước khi nghiệm thu Phase 2.
