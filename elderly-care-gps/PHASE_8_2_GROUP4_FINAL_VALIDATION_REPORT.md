# BÁO CÁO KIỂM CHỨNG CUỐI CÙNG NHÓM 4 – PHASE 8.2 (FINAL VALIDATION)

- **Dự án**: Elderly Care – GPS Tracking Module (`elderly-care-gps/`)
- **Ngày kiểm chứng**: 16/12/2026
- **Cơ sở tham chiếu**: [PHASE_8_1_ANOMALY_OPTIMIZATION_REPORT.md](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/PHASE_8_1_ANOMALY_OPTIMIZATION_REPORT.md)
- **Phạm vi**: Điều tra 1 FP còn lại ở Seed 101, phân rã 3 tầng Detection Latency, xác minh tách biệt `GPS_SIGNAL_LOST` (`SafetyMonitoringService` vs `RoutineAnomalyService`), mở rộng benchmark 6 lượt chạy (2 hồ sơ người cao tuổi × 6 Seed độc lập × điều kiện nhiễu/outlier/mất tín hiệu/nhiều sự kiện). **Không** triển khai thêm tính năng mới, **không** chỉnh sửa Ground Truth để làm đẹp số liệu.
- **Bảo vệ dữ liệu thật**: **176 / 176 bản ghi GPS iPhone thật** (`is_simulated = 0`) khớp SHA-256 100% (`f8d0c9412136c9b2a74108ede9fc8d35653ff61c0cf039d9bd9340ed3738fe76`). Không tạo cảnh báo thật, không gửi Web Push thật.

---

## 1. Điều tra chính xác 1 False Positive còn lại (Seed 101 – Ngày 28)

| Thông tin truy xuất | Giá trị thực tế |
|---|---|
| **Seed & Hồ sơ** | `Seed 101` · `PROFILE_001` (Người cao tuổi đi bộ sáng & đi chợ) |
| **Ngày xảy ra** | **Ngày 28** (`2026-11-28`, Thứ 7 `weekday = 5`, tập `TEST`) |
| **Hồ sơ đã học từ TRAIN (Ngày 1–20)** | `exit = 06:40`, `return = 08:08`, `effective_return_min = 09:07` (từ `RoutinePattern`), `grace = 45 phút` → ngưỡng muộn = `09:52` |
| **Lịch trình thực tế Ngày 28** | `07:02–07:17` Ở nhà → `07:17–07:58` Công viên → `08:18–08:48` Chợ → `09:08–10:12` Nhà người thân → **`10:12–10:27` Về nhà riêng (STATIONARY)** → *(khoảng trống không có điểm GPS `10:27–10:52`)* → **`10:52–12:07` GT `C_UNUSUAL_LONG_STAY` tại `(21.00439, 105.78814)`** (581 m từ nhà) |
| **Rule & Cảnh báo kích hoạt** | **Rule C (`UNUSUAL_RETURN_TIME`)** kích hoạt lúc **`10:53`** (chỉ 1 phút sau khi điểm dừng mới bắt đầu), trong khi **Rule A (`UNUSUAL_LONG_STAY`)** kích hoạt đúng lúc **`11:52`** (`TP`, `E2E = 3600s`, `Proc = 0s`). |
| **Nguyên nhân gốc** | Kết hợp **2 nguyên nhân**:<br>1. **Tác động từ bộ sinh dữ liệu (Data-Generation Gap)**: Giữa `10:27` (kết thúc ở nhà) và `10:52` (bắt đầu `C_UNUSUAL_LONG_STAY`), bộ sinh không phát các điểm `STATIONARY tại Nhà riêng`, tạo khoảng trống 25 phút → vượt ngưỡng guard `recent_at_home < 20 phút` của Rule C.<br>2. **Giới hạn thiết kế của Rule C**: Rule C chỉ kiểm tra *thời điểm hiện tại > giờ về thường lệ + grace* và *không có điểm ở nhà trong 20 phút gần nhất*, chưa kiểm tra xem chuyến đi hiện tại có phải là **một chuyến đi mới rời nhà sau giờ về thường lệ** hay là **chuyến đi buổi sáng kéo dài chưa về**. |
| **Kết luận phân loại** | **Không phải lỗi Ground Truth.** Đây là **tương tác thật giữa Rule C và bộ sinh dữ liệu có khoảng trống ở nhà** — khi người cao tuổi ở ngoài nhà lúc `10:53` (muộn hơn thói quen `09:07` tới 106 phút), Rule C báo trước `UNUSUAL_RETURN_TIME` (có giá trị an toàn nhất định ngoài thực tế), nhưng vì bài test chấm chặt theo nhãn GT đơn lẻ `C_UNUSUAL_LONG_STAY` nên tính là `1 FP`. |

---

## 2. Phân rã 3 tầng Detection Latency (End-to-End · Rule Confirmation · Processing)

Tổng hợp trên **22 True Positives** đo thực tế từ 6 lượt chạy (36 ngày TEST):

| Loại cảnh báo | `n` | End-to-End Latency (TB / P90) | Rule Confirmation Delay (Bắt buộc theo nghiệp vụ) | Processing Latency thực tế (Sau khi đủ điều kiện) | Giải thích chi tiết |
|---|---:|---:|---:|---:|---|
| **`UNUSUAL_LONG_STAY`** | `8` | `3607.5 s` / `3660.0 s` | `3600.0 s` (60 phút – Phương án B) | **`7.5 s` / `60.0 s`** | Hệ thống chỉ mất `0–60s` (1 bước mẫu đứng yên) sau khi vượt ngưỡng 60 phút. |
| **`FAMILIAR_ROUTE_DEVIATION`** | `9` | **`45.0 s` / `45.0 s`** | `45.0 s` (4 mẫu liên tiếp × 15s) | **`0.0 s` / `0.0 s`** | Phát cảnh báo tức thì ngay tại mẫu GPS lệch tuyến thứ 4. |
| **`UNUSUAL_RETURN_TIME`** | `5` | `774.0 s` / `795.0 s` | **`~750–780 s`** (12.5–13 phút) | **`0.0 s` / `0.0 s`** | **Làm rõ mốc ~750 giây của Rule C**: Trong kịch bản `G_UNUSUAL_RETURN`, người cao tuổi bắt đầu đi từ `Nhà riêng` lúc `t = 0`, rời khỏi vùng HOME (80m) ở `t ~ 90–120s`. Rule C có guard `recent_at_home` truy vấn cửa sổ tối đa `40` điểm gần nhất (`40 × 15s = 600s = 10 phút` + thời gian đi qua vùng 80m ≈ `12.5–13 phút ≈ 750–780s`). Khi điểm cuối cùng ở trong vùng HOME trượt ra khỏi cửa sổ bảo vệ này, Rule C kích hoạt ngay lập tức (`Processing Latency = 0.0 s`). |

---

## 3. Xác minh tách biệt `GPS_SIGNAL_LOST` (`SafetyMonitoringService` vs `RoutineAnomalyService`)

Kiểm thử trực tiếp trong SQLite In-Memory Sandbox cách ly (`t0 = 09:00 VN`, rời vùng HOME có `max_absence_minutes = 15p`, `stale_timeout_sec = 300s`):

| Thời điểm | Hành động / Sự kiện | Kết quả `SafetyMonitoringService` | Kết quả `RoutineAnomalyService` | Đánh giá |
|---|---|---|---|---|
| `t0 + 20 phút` (`09:20 VN`) | Mất tín hiệu GPS hoàn toàn suốt 20 phút | Chuyển phiên vắng nhà sang `PENDING_VERIFICATION` và phát cảnh báo **`GPS_SIGNAL_LOST`** (không báo giả `PROLONGED_ABSENCE`) | Không có điểm GPS mới → **0 cảnh báo bất thường thói quen** | **ĐẠT** |
| `t0 + 22 phút` (`09:22 VN`) | GPS phục hồi tại vị trí ngoài nhà | Phát **`GPS_SIGNAL_RECOVERED`** (tự đóng `GPS_SIGNAL_LOST`) và xác nhận **`PROLONGED_ABSENCE`** | **`0` cảnh báo giả** (`[]`) nhờ guard `has_immediate_gap > 120s` | **ĐẠT** |

→ **Kết luận**: Đảm bảo 100% tách biệt trách nhiệm — Nhóm 4 không nhầm mất tín hiệu với hành vi bất thường, trong khi Safety Monitoring vẫn bảo vệ người cao tuổi bằng cảnh báo `GPS_SIGNAL_LOST` / `GPS_SIGNAL_RECOVERED` đầy đủ.

---

## 4. Kết quả Benchmark Mở rộng (2 Hồ sơ × 6 Seed độc lập = 36 ngày TEST)

Tất cả 6 lượt chạy đều khóa cứng cấu hình đã chốt trên `VAL` (`stay = 60p`, `dev = 180m / 4 mẫu`, `grace = 45p`), tuyệt đối không tinh chỉnh trên `TEST`:

### 4.1. Kết quả từng Seed & Hồ sơ

| Lượt chạy (Hồ sơ · Seed · Điều kiện nhiễu) | TP / FP / TN / FN | Precision | Recall | F1-score | FPR | Unknown Rate | Place Acc | Trạng thái sau TRAIN |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `P1_Seed42_LowNoise` (chuẩn, nhiễu thấp) | `5 / 0 / 2 / 0` | **100.0%** | **100.0%** | **100.0%** | **0.0%** | `0.0%` | `100.0%` | `ACTIVE` |
| `P1_Seed101_LowNoise` (cuối tuần, 2 điểm gần, tuyến thay thế) | `3 / 1 / 3 / 0` | `75.0%` | **100.0%** | `85.7%` | `25.0%` | `0.0%` | `100.0%` | `ACTIVE` |
| `P1_Seed2026_MedNoiseOutlier` (**nhiễu TB 9m + outlier + mất tín hiệu + duplicate + sai thứ tự**) | `3 / 0 / 3 / 0` | **100.0%** | **100.0%** | **100.0%** | **0.0%** | `1.6%` | `100.0%` | `ACTIVE` |
| `P1_Seed777_MultiEvent` (nhiều sự kiện/ngày + outlier) | `4 / 0 / 3 / 0` | **100.0%** | **100.0%** | **100.0%** | **0.0%** | `1.5%` | `100.0%` | `ACTIVE` |
| `P1_Seed31415_HighStress` (**nhiễu TB + outlier + mất tín hiệu + nhiều sự kiện**) | `4 / 0 / 3 / 0` | **100.0%** | **100.0%** | **100.0%** | **0.0%** | `1.4%` | `100.0%` | `ACTIVE` |
| `P2_Seed9001_Homebody` (**Hồ sơ #2 – chủ yếu ở nhà, về rất sớm `07:38`**) | `3 / 3 / 2 / 0` | `50.0%` | **100.0%** | `66.7%` | `60.0%` | `0.0%` | `100.0%` | `ACTIVE` |
| **TỔNG 6 LƯỢT (36 ngày TEST, 42 sự kiện GT)** | **`22 / 4 / 16 / 0`** | **`84.6%`** | **`100.0%`** | **`91.7%`** | **`20.0%`** | `0.75%` | **`100.0%`** | **`FP/ngày = 0.111`** |
| *Riêng 5 lượt `PROFILE_001` (30 ngày TEST)* | *`19 / 1 / 14 / 0`* | *`95.0%`* | *`100.0%`* | *`97.4%`* | *`6.7%`* | *`0.9%`* | *`100.0%`* | *`FP/ngày = 0.033`* |

### 4.2. Kết quả tổng hợp từng nhóm kịch bản A–H (6 lượt chạy)

| Nhóm / Kịch bản | TP | FP | TN | FN | Precision | Recall | F1-score | Ghi chú |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| **A/B** · `A_NORMAL_ROUTINE` (Ngày bình thường, đổi giờ đi/về) | 0 | 0 | 4 | 0 | — | — | — | **0 FP / 4 TN** |
| **A/H** · `I_GPS_DRIFT` (Drift khi đứng yên) | 0 | 0 | 3 | 0 | — | — | — | **0 FP / 3 TN** |
| **C/E** · `E_ALTERNATIVE_ROUTE` (Tuyến thay thế hợp lệ) | 0 | 0 | 3 | 0 | — | — | — | **0 FP / 3 TN** |
| **D** · `B_NEW_LOCATION` (Địa điểm mới dừng ngắn) | 0 | 1 | 3 | 0 | — | — | — | 3/3 TN trên `P1`; 1 FP Rule C trên `P2` |
| **E** · `D_ROUTE_DEVIATION` (Lệch tuyến kéo dài) | 9 | 1 | 0 | 0 | `90.0%` | **100.0%** | `94.7%` | 9/9 TP; 1 FP Rule C trên `P2` |
| **F** · `C_UNUSUAL_LONG_STAY` (Dừng lâu tại điểm mới) | 8 | 2 | 0 | 0 | `80.0%` | **100.0%** | `88.9%` | 8/8 TP; 1 FP ở `P1_101` + 1 FP ở `P2_9001` |
| **F/H** · `H_GPS_SIGNAL_LOSS` (Mất tín hiệu GPS & phục hồi) | 0 | 0 | 3 | 0 | — | — | — | **0 FP / 3 TN** |
| **G** · `G_UNUSUAL_RETURN` (Về nhà muộn bất thường) | 5 | 0 | 0 | 0 | **100.0%** | **100.0%** | **100.0%** | **5/5 TP, 0 FN** |

### 4.3. Danh sách toàn bộ FP (4) và FN (0) phát hiện được

- **False Negatives (FN)**: **`0`** (không bỏ sót bất kỳ sự kiện bất thường nào trong cả 6 lượt chạy, kể cả khi bật nhiễu trung bình, outlier jump, mất tín hiệu ngẫu nhiên và sai thứ tự timestamp).
- **False Positives (FP = `4`)** — **100% đều là `UNUSUAL_RETURN_TIME` (Rule C)** do cùng 1 nguyên nhân khoảng trống dữ liệu ở nhà trước kịch bản chèn buổi sáng muộn:
  1. `P1_Seed101_LowNoise` · Ngày 28 · `UNUSUAL_RETURN_TIME` lúc `10:53` (GT: `C_UNUSUAL_LONG_STAY`).
  2. `P2_Seed9001_Homebody` · Ngày 26 · `UNUSUAL_RETURN_TIME` lúc `09:01` (GT: `B_NEW_LOCATION`, sau khoảng trống ở nhà 70 phút từ `07:50`).
  3. `P2_Seed9001_Homebody` · Ngày 27 · `UNUSUAL_RETURN_TIME` lúc `09:01` (GT: `C_UNUSUAL_LONG_STAY`).
  4. `P2_Seed9001_Homebody` · Ngày 28 · `UNUSUAL_RETURN_TIME` lúc `09:00` (GT: `D_ROUTE_DEVIATION`).

---

## 5. Kết luận & Hạn chế còn tồn tại

1. **Điểm mạnh đã được chứng minh**:
   - **Recall = `100.0%` (22/22 TP, 0 FN)** và **Place Recognition Accuracy = `100.0%`** trên cả 2 hồ sơ người cao tuổi và 6 Seed độc lập, kể cả dưới điều kiện nhiễu GPS trung bình, cú nhảy outlier, mất tín hiệu và sai thứ tự timestamp.
   - **0 báo giả** trên toàn bộ các kịch bản đối chứng `A_NORMAL_ROUTINE`, `E_ALTERNATIVE_ROUTE`, `H_GPS_SIGNAL_LOSS`, `I_GPS_DRIFT`.
   - Tách biệt sạch sẽ giữa **Safety Monitoring (`GPS_SIGNAL_LOST`)** và **Routine Anomaly (`0` báo giả khi mất/phục hồi tín hiệu)**.
2. **Hạn chế cần lưu ý cho giai đoạn tối ưu tiếp theo (chưa triển khai trong Phase 8.2)**:
   - **Hồ sơ người cao tuổi ít ra ngoài (`PROFILE_002` về rất sớm `07:38`)**: Khi người cao tuổi về nhà đúng giờ rồi sau đó **rời nhà cho một chuyến đi mới hoàn toàn** lúc `09:00`, Rule C hiện tại chưa phân biệt *chuyến đi sáng chưa về* với *chuyến đi mới vừa khởi hành sau 1 khoảng ở nhà dài* (gây 3/4 FP). Hướng xử lý sạch trong tương lai: liên kết Rule C với `AbsenceSession` hiện hành (chỉ cảnh báo về muộn nếu `AbsenceSession` đã bắt đầu trước `effective_return_min` hoặc kéo dài quá thời lượng đi ra ngoài trung bình của hồ sơ), đồng thời cho bộ sinh dữ liệu phát thêm mẫu `STATIONARY tại HOME` đều đặn trong thời gian ở nhà.
   - **Chưa có tập dữ liệu thật nhiều tuần**: Kết quả trên đo trong Sandbox mô phỏng OSM và không thay thế cho kiểm chứng thực tế nhiều tuần trên smartphone của người cao tuổi.
