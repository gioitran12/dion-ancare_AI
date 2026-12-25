# Báo cáo Thực nghiệm & Bàn giao Phase 2 — GPS Accuracy Optimization

> **Lưu ý khoa học bắt buộc**: Tập dữ liệu thực nghiệm gồm **102 bản ghi GPS thật** (`Đường về trọ`, ngày 08/12/2026) **chưa có tọa độ tham chiếu (Ground Truth)**. Mọi con số dịch chuyển giữa Raw GPS và Filtered GPS dưới đây phản ánh **mức độ hiệu chỉnh của bộ lọc**, **không phải sai số vị trí thực tế hay RMSE**. Thuật toán mới **chưa được kích hoạt làm bộ lọc mặc định cho luồng realtime** và dữ liệu gốc trong SQLite được bảo toàn 100%.

---

## 1. Công thức & Tham số từng Thuật toán

Toàn bộ các bộ lọc hình học được cài đặt thông qua `LocationFilterInterface` ([adapters/base.py](../backend/app/adapters/base.py)) và tính toán trên **hệ tọa độ phẳng cục bộ theo mét ENU** ([utils/enu.py](../backend/app/utils/enu.py)) quanh điểm neo $(\phi_0, \lambda_0)$:

$$x = (\lambda - \lambda_0)\cdot \frac{\pi}{180} R \cos(\phi_0), \qquad y = (\phi - \phi_0)\cdot \frac{\pi}{180} R, \qquad R = 6{,}371{,}000\text{ m}$$

### 1.1. Raw GPS (`raw`)
- Giữ nguyên tọa độ WGS84 gốc, tách đoạn hiển thị theo `gap_reset_sec` (mặc định `120 s`), không nội suy điểm giả.

### 1.2. Phase 1 Accuracy + Speed Filtering (`phase1_rules`)
- Loại bỏ các điểm đã gắn cờ `is_outlier = true` (vận tốc suy ra > `45 m/s` ở Phase 1) hoặc `quality_status == "VERY_POOR"` (`accuracy_m > 100 m`). Không thay đổi tọa độ các điểm hợp lệ.

### 1.3. Causal Moving Average Filter (`moving_average`)
- **Bộ lọc nhân quả (causal)**: tại bước $k$ chỉ sử dụng tối đa $W$ điểm quá khứ và hiện tại $\{k-W+1, \dots, k\}$ (`ma_window`, mặc định `3`). Tự động xóa cửa sổ khi $\Delta t_k > \text{gap\_reset\_sec}$.
- Hỗ trợ trọng số nghịch đảo phương sai (`ma_weighted = true`): $w_i = 1 / \max(\sigma_{\min}, \text{accuracy}_i)^2$.

### 1.4. Causal Median Filter (`median`)
- **Bộ lọc nhân quả (causal)**: lấy trung vị độc lập theo trục $x$ và $y$ trên cửa sổ trượt $W$ mẫu (`median_window`, mặc định `3`) trong hệ ENU; tự reset cửa sổ khi gặp khoảng trống dữ liệu dài.

### 1.5. Standard 2D Kalman Filter (`kalman_standard`)
- **Vector trạng thái**: $\mathbf{x}_k = [x_k, y_k, v_{x,k}, v_{y,k}]^T$ (vị trí và vận tốc theo hệ ENU mét).
- **Ma trận chuyển trạng thái & nhiễu quá trình theo bước thời gian thực $\Delta t_k$**:

$$F(\Delta t_k) = \begin{bmatrix} 1 & 0 & \Delta t_k & 0 \\ 0 & 1 & 0 & \Delta t_k \\ 0 & 0 & 1 & 0 \\ 0 & 0 & 0 & 1 \end{bmatrix}, \qquad Q(\Delta t_k) = \sigma_a^2 \begin{bmatrix} \frac{\Delta t_k^4}{4} & 0 & \frac{\Delta t_k^3}{2} & 0 \\ 0 & \frac{\Delta t_k^4}{4} & 0 & \frac{\Delta t_k^3}{2} \\ \frac{\Delta t_k^3}{2} & 0 & \Delta t_k^2 & 0 \\ 0 & \frac{\Delta t_k^3}{2} & 0 & \Delta t_k^2 \end{bmatrix}$$

  với `process_noise_a` ($\sigma_a$, mặc định `0.6 m/s²`).
- **Ma trận nhiễu đo cố định**: $R = \text{diag}(\sigma_r^2, \sigma_r^2)$ với `standard_r_m` = `10.0 m`.
- **Ổn định số học**: Cập nhật hiệp phương sai dạng **Joseph form** $P = (I - KH)P(I - KH)^T + KRK^T$, ép đối xứng $P = \frac{1}{2}(P + P^T)$ và chặn dưới đường chéo $\ge 10^{-4}$. Xử lý an toàn dữ liệu sai thứ tự (sắp xếp theo `recorded_at`), trùng timestamp ($\Delta t = 0$), thiếu `accuracy_m`/`speed_mps`, và reset trạng thái khi $\Delta t_k > \text{gap\_reset\_sec}$ (không tạo tọa độ giả).

### 1.6. Adaptive-R 2D Kalman Filter (`kalman_adaptive`)
- Giữ nguyên $F(\Delta t_k)$, $Q(\Delta t_k)$ và Joseph form như Standard Kalman, nhưng ma trận nhiễu đo thay đổi theo từng điểm:

$$R_k = \text{diag}(\sigma_{r,k}^2, \sigma_{r,k}^2), \qquad \sigma_{r,k} = \text{clamp}(\alpha \cdot \text{accuracy\_m}_k,\; \sigma_{\min},\; \sigma_{\max})$$

- **Giải thích rõ giả định chuyển đổi `accuracy_m` → phương sai đo**:
  - `accuracy_m` do iOS/Android/trình duyệt báo cáo là ước lượng bán kính độ tin cậy ngang (thường xấp xỉ mức 68% trong mặt phẳng 2D), **không phải** độ lệch chuẩn 1D thực tế đã đo kiểm bằng Ground Truth.
  - Tham số `adaptive_r_scale` mặc định $\alpha = 1/\sqrt{2} \approx 0.7071$ là giả định heuristic chiếu đẳng hướng từ bán kính 2D sang mỗi trục ENU 1D, kèm kẹp biên `[min_r_m = 3.0 m, max_r_m = 100.0 m]` và giá trị dự phòng `default_r_m = 20.0 m` khi thiếu `accuracy_m`.

### 1.7. Stationary Drift Suppression (tùy chọn độc lập)
- Bước hậu xử lý nhân quả độc lập có thể bật/tắt trên bất kỳ bộ lọc nào: khi điểm mới nằm trong bán kính `drift_radius_m` (mặc định `6.0 m`) so với điểm neo đứng yên và tốc độ $\le$ `drift_speed_threshold_mps` (`0.4 m/s`), khóa tọa độ đầu ra tại điểm neo để chống phồng quãng đường ảo khi đứng yên (không sửa `raw_latitude`/`raw_longitude`).

---

## 2. Kết quả Thực nghiệm trên 102 Bản ghi GPS Thật (`Đường về trọ`)

Tham số thử nghiệm mặc định: `ma_window = 3` (weighted), `median_window = 3`, $\sigma_a = 0.6\text{ m/s}^2$, `standard_r_m = 10 m`, `adaptive_r_scale = 0.7071`, `gap_reset_sec = 120 s` (tách khoảng trống `132 s` thành 2 đoạn quan sát nên tổng quãng đường quan sát của Raw là `1,405.26 m` thay vì nối thẳng 404 m qua khoảng mù 132 s).

### Bảng A — Chưa bật Stationary Drift Suppression

| Thuật toán | Quãng đường quan sát | Drift đứng yên (m / Max R) | Dịch chuyển vs Raw (TB / P95 / Max) | Góc rẽ TB | Điểm giữ / sửa / loại | Thời gian xử lý | Độ trễ lọc |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Raw GPS** | 1,405.26 m | 42.97 m / 9.11 m | 0.00 / 0.00 / 0.00 m | 68.17° | 102 / 0 / 0 | 0.28 ms | 0 mẫu |
| **Phase 1 Rules** | 1,405.26 m | 42.97 m / 9.11 m | 0.00 / 0.00 / 0.00 m | 68.17° | 102 / 0 / 0 | 0.29 ms | 0 mẫu |
| **Moving Average (w=3)** | 923.96 m | 46.04 m / 6.29 m | 11.89 / 43.59 / **219.79 m** | 33.14° | 102 / 95 / 0 | 0.59 ms | ~1.0 mẫu |
| **Median Filter (w=3)** | 969.83 m | 37.84 m / 7.18 m | 11.76 / 35.07 / **251.30 m** | 36.57° | 102 / 85 / 0 | 0.49 ms | ~1.0 mẫu |
| **Standard 2D Kalman** | 1,382.61 m | 42.41 m / 9.11 m | 1.05 / 3.29 / 7.96 m | 53.47° | 102 / 99 / 0 | 7.08 ms | 0 mẫu |
| **Adaptive-R 2D Kalman** | **1,361.85 m** | **41.43 m** / 9.12 m | **0.86 / 3.31 / 6.32 m** | **53.62°** | 102 / 100 / 0 | **5.98 ms** | **0 mẫu** |

### Bảng B — Khi bật thêm Stationary Drift Suppression (`drift_radius = 6 m`)

| Thuật toán (+DriftGuard) | Quãng đường quan sát | Drift đứng yên (m / Max R) | Dịch chuyển vs Raw (TB / P95 / Max) | Góc rẽ TB | Điểm sửa | Thời gian xử lý |
|---|---:|---:|---:|---:|---:|---:|
| **Phase 1 + DriftGuard** | 1,357.87 m | 27.61 m / 8.28 m | 1.41 / 5.31 / 5.98 m | 48.43° | 41 | 0.40 ms |
| **Moving Avg + DriftGuard** | 870.18 m | 29.14 m / 6.60 m | 12.87 / 43.59 / 219.79 m | 20.86° | 99 | 0.69 ms |
| **Median + DriftGuard** | 920.97 m | 28.94 m / 8.28 m | 12.58 / 35.14 / 251.30 m | 25.49° | 95 | 0.66 ms |
| **Std Kalman + DriftGuard** | 1,338.59 m | 32.82 m / 8.28 m | 2.03 / 5.69 / 7.96 m | 44.62° | 100 | 6.05 ms |
| **Adaptive Kalman + DriftGuard** | **1,292.51 m** | **27.45 m** / 8.28 m | **2.10 / 5.69 / 11.39 m** | **39.06°** | 100 | **6.47 ms** |

- **File kết quả xuất sẵn**: [phase2_comparison_real_102.csv](../research/phase2_comparison_real_102.csv), [phase2_comparison_real_102.json](../research/phase2_comparison_real_102.json) và biểu đồ so sánh ENU [05_phase2_filter_comparison_enu.svg](../research/charts/05_phase2_filter_comparison_enu.svg).

### Nhận xét thực nghiệm nổi bật
- **Cảnh báo với Moving Average & Median khi `dt` không đều**: Do dữ liệu thật có các bước `dt` dài (30–90 s), cửa sổ theo số mẫu kéo vị trí lùi lại tới **219–251 m** và làm sụt quãng đường ảo từ `1,405 m` xuống `924–970 m` (cắt góc nghiêm trọng). Đây là minh chứng rõ ràng vì sao **không được chọn bộ lọc chỉ vì đường đi trông mượt hơn hay ngắn hơn**.
- **Ưu thế của 2D Kalman Filter (đặc biệt Adaptive-R)**: Cập nhật $F(\Delta t_k)$ và $Q(\Delta t_k)$ theo $\Delta t_k$ thực tế nên giữ nguyên hình dạng lộ trình và các đoạn rẽ (dịch chuyển TB chỉ `0.86 m`, max `6.32 m`, thời gian chạy `~6 ms` cho 102 điểm), đồng thời giảm nhiễu góc rẽ từ `68.17°` xuống `53.62°`. Khi kết hợp tùy chọn `Stationary Drift Suppression`, drift đứng yên giảm thêm ~36% (`42.97 m → 27.45 m`).

---

## 3. Điều tra các vấn đề Phase 1

1. **Nguyên nhân 81,4% bản ghi (83/102) được đồng bộ Offline**:
   - Do thử nghiệm di chuyển từ công ty về trọ bằng cách **gấp laptop vào balo** (server chạy cục bộ trên laptop ở mạng Hotspot LAN `172.20.10.7`), nên trong suốt ~16,8 phút đi trên đường không có kết nối tới Backend; toàn bộ 83 điểm được IndexedDB lưu đệm và đồng bộ batch thành công khi mở lại laptop tại trọ. Đây là hành vi đúng thiết kế cho kịch bản LAN demo, không phải lỗi rớt mạng của API.
2. **Giới hạn kết nối Backend trong mạng LAN**:
   - Backend chỉ bind nội bộ `127.0.0.1:8000` qua Vite HTTPS proxy ở mạng LAN (không mở cổng ra Internet). Việc kiểm thử online liên tục ngoài đường cần triển khai HTTPS công cộng có chứng thực hoặc VPN riêng (chưa mở trong Phase 1/2 để bảo vệ dữ liệu vị trí cá nhân).
3. **Nguyên nhân các khoảng trống lấy mẫu lên đến 132 giây**:
   - Có 9 khoảng `dt > 30 s` (lớn nhất `132 s`). Nguyên nhân từ phía trình duyệt di động (`watchPosition` trên iOS Safari giảm tần suất khi di chuyển qua vùng che khuất tín hiệu/tòa nhà, tiết kiệm pin hoặc trình duyệt tạm giảm ưu tiên nền).
4. **Phân biệt *mất dữ liệu truyền* vs *không có bản ghi được tạo***:
   - Hiện tại Backend chỉ quan sát được các bản ghi đã đến được server (`0` lỗi trùng `event_id`, `0` lỗi 4xx/5xx trong batch sync). **Không kết luận "không mất dữ liệu tuyệt đối"** vì phía thiết bị chưa ghi bộ đếm tuần tự (`sequence_number`) hoặc log tổng số callback `watchPosition` đã phát sinh để đối chiếu số bị drop trước khi vào IndexedDB.
5. **Nguyên tắc Segmentation khi gặp khoảng trống dài**:
   - Phase 1 dùng ngưỡng `300 s`, khiến khoảng trống `132 s` (~404 m) vẫn bị nối thẳng. Ở Phase 2, GPS Analysis Lab mặc định `gap_reset_sec = 120 s` (có thể tùy chỉnh 15–600 s) để tách đoạn và reset bộ lọc, đồng thời hiển thị rõ các khoảng `dt > 30 s` bằng đường nét đứt màu hổ phách trên bản đồ.

---

## 4. Đánh giá hạn chế của từng thuật toán

- **Raw GPS / Phase 1 Rules**: Không xử lý nhiễu jitter tần số cao và không giảm drift khi đứng yên.
- **Moving Average (Causal)**: Nhạy cảm mạnh với `dt` không đều (lệch tới 219 m sau gap), gây độ trễ nhóm `(W-1)/2` mẫu và cắt góc khi rẽ.
- **Median Filter (Causal)**: Bền với gai đơn lẻ nhưng vẫn bị độ trễ và kéo lùi mạnh (tới 251 m) khi `dt` không đều.
- **Standard 2D Kalman**: Dùng $R$ cố định nên không phân biệt được điểm ngoài trời (`4.8 m`) và điểm trong nhà (`35 m`).
- **Adaptive-R 2D Kalman**: Phụ thuộc vào giả định ánh xạ `accuracy_m → R_k` (nếu thiết bị báo `accuracy_m` quá lạc quan hoặc quá bi quan sẽ ảnh hưởng Kalman gain); cần tinh chỉnh $\sigma_a$ theo chế độ đi bộ vs phương tiện trên tập dữ liệu có Ground Truth.
- **Stationary Drift Suppression**: Nếu đặt `drift_radius_m` quá lớn có thể gây độ trễ khởi hành 1–2 mẫu khi người cao tuổi bắt đầu bước đi chậm.

---

## 5. Kết quả Kiểm thử & Danh sách File tạo/sửa

### Kết quả kiểm thử sau triển khai Phase 2
- **Backend `pytest -v`**: **17/17 PASS** (11 test Phase 1 + 6 test Phase 2 gồm ENU roundtrip, synthetic Ground-Truth RMSE reduction, tính nhân quả causal, edge cases duplicate/out-of-order/missing/gap-reset, drift suppression, và Analysis API + 403 authorization).
- **Frontend `npm test` (Vitest)**: **9/9 PASS**.
- **Frontend Production Build (`tsc -b && vite build`)**: **PASS** (0 lỗi).
- **Live Chrome HTTPS E2E trên `/analysis`**: **PASS** (tải đủ 102 bản ghi thật `Đường về trọ`, hiển thị bản đồ Leaflet, bảng so sánh, 4 biểu đồ, bật `+DriftGuard`, nút xuất CSV & JSON hoạt động, 0 lỗi console).

### Danh sách file tạo mới / chỉnh sửa trong Phase 2
- **Tạo mới**:
  - `backend/app/utils/enu.py`
  - `backend/app/services/filters/kalman_2d.py`
  - `backend/app/services/filters/algorithms.py`
  - `backend/app/schemas/analysis.py`
  - `backend/app/services/analysis_service.py`
  - `backend/app/api/v1/analysis.py`
  - `backend/tests/test_phase2_filters.py`
  - `frontend/src/pages/AnalysisLabPage.tsx`
  - `scripts/analyze_real_gps.py`
  - `scripts/benchmark_phase2_real_data.py`
  - `docs/PHASE_2_DATA_ANALYSIS_REPORT.md`
  - `docs/PHASE_2_EXPERIMENT_REPORT.md`
- **Chỉnh sửa**:
  - `backend/app/adapters/base.py`
  - `backend/app/main.py`
  - `frontend/src/types/gps.ts`
  - `frontend/src/services/api.ts`
  - `frontend/src/layouts/AppLayout.tsx`
  - `frontend/src/App.tsx`
  - `frontend/src/tests/frontend.test.tsx`
  - `.gitignore` (thêm `backups/` và `research/*.csv` để không commit dữ liệu vị trí cá nhân)

---

## 6. Kế hoạch thu thập thêm dữ liệu Ground Truth & Tách tập Tuning/Evaluation

1. **Thu thập mốc chuẩn tĩnh (Stationary Ground Truth)**:
   - Chọn 2–3 điểm mốc cố định dễ xác định chính xác trên ảnh vệ tinh/bản đồ chuẩn (góc sân, tâm bồn hoa công viên, ngã tư vạch kẻ đường). Đứng yên 5–10 phút tại mỗi điểm để đo **sai số vị trí thực tế (RMSE, P95)** và phân bố GPS Drift thật.
2. **Thu thập lộ trình chuẩn động (Dynamic Ground Truth)**:
   - Đi bộ theo các tuyến đường thẳng có vạch vỉa hè/sân vận động/vòng hồ đã biết chính xác chiều dài chuẩn (ví dụ 1 vòng sân hoặc 500 m đo bằng đồng hồ/bản đồ) và đi lại nhiều lượt (đi bộ chậm 1.0–1.4 m/s mô phỏng người cao tuổi + đi xe máy 8–12 m/s).
3. **Tách riêng tập Tuning và tập Evaluation**:
   - **Tập Tuning (hiệu chỉnh tham số $\sigma_a$, $\alpha$, `drift_radius_m`)**: Dùng 50% số chuyến đi đầu (gồm chuyến `Đường về trọ` hiện tại + 2 chuyến đi bộ có mốc).
   - **Tập Evaluation (đánh giá khách quan, khóa tham số)**: Dùng 50% chuyến đi mới hoàn toàn độc lập để báo cáo RMSE, P95 error, sai số quãng đường (%) trước khi quyết định có bật Adaptive-R Kalman làm mặc định cho luồng realtime hay không.
