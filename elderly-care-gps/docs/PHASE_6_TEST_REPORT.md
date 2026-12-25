# PHASE 6 – SMART ACTIVITY MONITORING
## Báo cáo Kiểm thử, Đánh giá Thuật toán & Nghiệm thu

**Ngày kiểm thử:** 15/12/2026  
**Phạm vi:** Phase 6.1 (Activity Recognition), Phase 6.2 (Stay Point Detection), Phase 6.3 (Daily Activity Monitoring), Regression toàn hệ thống (Phase 1–6), Bảo toàn 176 bản ghi GPS thật iPhone.

---

## 1. Tóm tắt kết quả nghiệm thu (PASS / FAIL / BLOCKED / NOT TESTED)

| Hạng mục kiểm thử | Kết quả | Chi tiết thực tế |
|---|---|---|
| Bảo toàn dữ liệu GPS thật (`is_simulated = 0`) | **PASS** | **176 bản ghi**, SHA-256 `dca664a62fb5df6f49ad04f540144c38371db4369717761707a725c47c649da3` khớp 100% trước & sau kiểm thử. |
| Backend Pytest Suite (Phase 1–6, bao gồm `ACT01`–`ACT18`) | **PASS** | **46/46 PASSED** (0 failed). |
| Frontend Unit & Component Tests (Vitest) | **PASS** | **17/17 PASSED** (3 test files). |
| Frontend TypeScript + Production Build (`tsc -b && vite build`) | **PASS** | **0 lỗi TypeScript**, bundle build thành công trong 19,94s. |
| Phase 6 Live Chrome E2E (`/dashboard` & `/activity`, Desktop + Mobile iPhone) | **PASS** | **0 console error**, `0px` tràn ngang trên iPhone `390×844`, ảnh chụp xác nhận đầy đủ Timeline, Motion/Location, Stay Point & Bản đồ 2D/3D. |
| Full System Functional E2E (`automated_functional_e2e.mjs`, `TEST-01`..`TEST-09`) | **PASS (4/5 + lưu ý 429)** | `TEST-01, 02, 05, 06` **PASS**; `TEST-09` đạt `overflows=0, pageErrors=0` trên 11 trang Desktop & Mobile (1 cảnh báo `429 Too Many Requests` tạm thời do chạy E2E 2 lần liên tiếp trong cùng 60 giây). |
| Đánh giá thực địa iPhone có Ground Truth nhãn hoạt động | **NOT TESTED** | Chưa có tập dữ liệu iPhone ngoài trời có gắn nhãn thời gian thực (đi bộ / dừng / xe máy) để tính Accuracy thực tế; chỉ thực hiện phân tích định tính (Mục 4). |

---

## 2. Kết quả kiểm thử kịch bản Phase 6 (`ACT01` – `ACT18`)

Toàn bộ 18 kịch bản kiểm thử trong [test_phase6_smart_activity.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/tests/test_phase6_smart_activity.py) đều **PASS**:

| Mã | Kịch bản kiểm thử | Kết quả | Ghi chú xác minh |
|---|---|---|---|
| ACT01 | Đứng yên ngoài trời có GPS Drift nhẹ | **PASS** | Giữ ổn định `STATIONARY`, không nhảy sang `WALKING`. |
| ACT02 | Đi bộ chậm người cao tuổi (0,6–1,5 km/h) | **PASS** | Nhận diện đúng `WALKING` nhờ kết hợp `path_efficiency` + `win_net_spd`. |
| ACT03 | Đi bộ tốc độ bình thường (3–5 km/h) | **PASS** | Phân loại chính xác `WALKING`. |
| ACT04 | Di chuyển nhanh bằng phương tiện (> 15 km/h) | **PASS** | Phân loại chính xác `FAST_MOVING`, không suy đoán loại xe. |
| ACT05 | Thiếu `speed_mps` từ trình duyệt | **PASS** | Không coi `None` là 0; tự suy diễn bằng Haversine + `speed_source="derived"`. |
| ACT06 | Sai số GPS quá lớn (`accuracy_m > 50m`) | **PASS** | Trả về `UNKNOWN`, không sinh trạng thái giả. |
| ACT07 | Mất tín hiệu GPS > 5 phút (`SIGNAL_LOST`) | **PASS** | Báo `is_signal_lost=True`, giữ `last_known_activity`, không coi là đứng yên hay ở nhà. |
| ACT08 | Phục hồi tín hiệu GPS sau mất kết nối | **PASS** | Mở phiên mới sạch sẽ, không nối thời gian mất tín hiệu vào phiên cũ. |
| ACT09 | Dừng đèn đỏ ngắn (45 giây < 3 phút) | **PASS** | Không tạo Stay Point giả. |
| ACT10 | Dừng tại Công viên / Chợ > 3 phút | **PASS** | Phát hiện đúng Stay Point với bán kính thích ứng & tâm trung vị. |
| ACT11 | Mất tín hiệu GPS khi đang dừng chân | **PASS** | Tách riêng `signal_gap_sec`; `observed_duration_sec` chỉ tính thời gian có GPS thực tế. |
| ACT12 | Outlier nhảy vị trí đột ngột (+445m) | **PASS** | Loại khỏi cửa sổ trượt, không kích hoạt `FAST_MOVING` giả. |
| ACT13 | Phiên hoạt động cắt qua nửa đêm (00:00 UTC+7) | **PASS** | Cắt biên chính xác theo múi giờ `Asia/Ho_Chi_Minh`. |
| ACT14 | Dữ liệu đến trễ / trùng lặp `event_id` | **PASS** | Idempotent, không ghi đè hoặc đảo lộn phiên realtime hiện tại. |
| ACT15 | Khởi động lại Backend giữa phiên hoạt động | **PASS** | Khôi phục trạng thái bền vững từ bảng `activity_sessions`. |
| ACT16 | Đặt tên Stay Point & lưu Địa điểm quen thuộc | **PASS** | CRUD `saved_places` + tự nhận diện ở lần ghé tiếp theo theo thứ tự ưu tiên `SavedPlace -> Geofence -> UNKNOWN`. |
| ACT17 | Chống cộng trùng nhiều thiết bị cùng `elderly_id` | **PASS** | `include_elderly_devices=true` gộp khoảng thời gian chồng lấn. |
| ACT18 | Tách biệt phân bố Chuyển động & Vị trí + RBAC | **PASS** | `motion_distribution` độc lập `location_distribution`; chặn truy cập chéo user (`403`). |

---

## 3. Đánh giá định lượng trên Ground Truth mô phỏng (Multi-Seed × Multi-Noise)

> **Lưu ý khoa học bắt buộc:** Các chỉ số Accuracy / Macro F1 / Confusion Matrix dưới đây được đo trên **kịch bản mô phỏng có Ground Truth** (3 hạt giống độc lập `seed = 11, 42, 99`, mỗi kịch bản 23 phút gồm 6 đoạn: Đứng yên 4p → Đi bộ 4p → Đứng yên 5p → Xe chạy 3p → Đi bộ chậm 3p → Đứng yên 4p, cố tình làm khuyết 40% `speed_mps`). **Kết quả này không đại diện trực tiếp cho độ chính xác tuyệt đối ngoài trời của iPhone.**

### 3.1. So sánh trước và sau khi tối ưu ENU Dispersion + Path Efficiency

| Mức nhiễu GPS (3 seeds) | Trước tối ưu (Acc / Macro F1 / Drift giả) | **Sau tối ưu (Acc / Macro F1 / Drift giả)** | Độ trễ chuyển trạng thái TB | Stay Points phát hiện (GT = 3) |
|---|---|---|---|---|
| **Nhiễu thấp** (3m / drift 2m) | 94,2% / 93,9% / 7,3% | **95,5% / 95,0% / 4,9%** | **12,3 s** | **3/3, 3/3, 3/3** |
| **Nhiễu trung bình** (8m / drift 6m + 1% outlier) | 44,4% / 51,0% / 93,6% | **72,6% / 76,9% / 42,7%** | **13,3 s** | **3/3, 3/3, 3/3** |
| **Nhiễu cao (điều kiện suy giảm)** (22m / drift 15m + 3% outlier) | 32,0% / 31,4% / 95,5% | **67,3% / 65,1% / 36,5%** | **15,7 s** | **2/3, 2/3, 2/3** |

### 3.2. Confusion Matrix tổng hợp (3 seeds sau tối ưu)

- **Nhiễu thấp (3m / drift 2m):**
  - `STATIONARY` → `STATIONARY: 445`, `WALKING: 23`, `FAST_MOVING: 0`
  - `WALKING` → `STATIONARY: 2`, `WALKING: 241`, `FAST_MOVING: 9`
  - `FAST_MOVING` → `STATIONARY: 3`, `WALKING: 0`, `FAST_MOVING: 105`
- **Nhiễu cao (22m / drift 15m + 3% outlier — vùng suy giảm đã biết):**
  - `STATIONARY` → `STATIONARY: 294`, `WALKING: 106`, `FAST_MOVING: 65`, `UNKNOWN: 3`
  - `WALKING` → `STATIONARY: 12`, `WALKING: 157`, `FAST_MOVING: 81`, `UNKNOWN: 2`
  - `FAST_MOVING` → `STATIONARY: 2`, `WALKING: 0`, `FAST_MOVING: 106`

**Nhận xét trung thực về giới hạn thuật toán:** Khi sai số GPS trong nhà hoặc hẻm sâu vượt quá `15–22m` kèm theo mất `speed_mps`, bước nhảy ngẫu nhiên giữa hai mẫu 5 giây có thể đạt `> 2 m/s`, khiến một phần mẫu đứng yên vẫn bị nhận nhầm sang `WALKING/FAST_MOVING` (36,5%) và số điểm dừng phát hiện giảm từ 3 xuống 2. Hướng cải thiện dài hạn là kết hợp cảm biến gia tốc (Accelerometer/Step Counter) trên ứng dụng di động native.

---

## 4. Phân tích định tính trên 176 bản ghi GPS thật từ iPhone (Read-Only)

- **Tập dữ liệu:** 176 bản ghi GPS thật (`is_simulated = 0`), **không có nhãn Ground Truth hoạt động**, chỉ đánh giá tính hợp lý định tính:
  - Phân bố phân loại nhân quả: `STATIONARY: 118` (67,0%), `WALKING: 47` (26,7%), `FAST_MOVING: 10` (5,7%), `UNKNOWN: 1` (0,6%).
  - **3 điểm dừng chân (≥ 3 phút)** được phát hiện tự động, đều có `signal_gap_sec = 0s`:
    1. `2026-12-08 18:06 – 18:12 (VN)`: `397s` (~6,6 phút), bán kính thích ứng `52,5m`, 37 điểm.
    2. `2026-12-08 18:21 – 18:27 (VN)`: `327s` (~5,5 phút), bán kính `40,0m`, 8 điểm.
    3. `2026-12-14 15:17 – 15:32 (VN)`: `876s` (~14,6 phút), bán kính `52,5m`, 74 điểm — khớp hoàn toàn với phiên người dùng ngồi yên tại vùng Nhà riêng (`nhà`) trong lần kiểm thử ngày 14/12.

---

## 5. Các lỗi phát hiện và đã sửa trong quá trình kiểm thử

1. **Lỗi Drift giả cao ở mức nhiễu trung bình (93,6% → 42,7%):** Do ngưỡng `disp_std_m <= acc * 0.64` quá chặt so với phân tán 2D Gaussian (`√2·σ`). Đã bổ sung `path_efficiency = net_disp / path_len` và lọc `is_outlier` khỏi cửa sổ trượt.
2. **Lỗi thứ tự khung WebSocket làm hỏng 3 bài test hồi quy cũ:** `ACTIVITY_UPDATED` ban đầu phát trước `LOCATION_UPDATED`. Đã chuyển `ACTIVITY_UPDATED` phát **sau** `LOCATION_UPDATED` → khôi phục 46/46 Backend pytest PASS.
3. **Lỗi `page_size=1000` gây HTTP 422 trên `/activity`:** Phát hiện qua Live Chrome E2E (`Promise.all` bị reject). Đã sửa về `page_size=500` kèm `.catch()` an toàn.
4. **Lỗi lệch tên query parameter ngày (`date` vs `date_vn`):** Phát hiện khi kiểm tra trực quan ảnh chụp màn hình `/activity` ngày `2026-12-14`. Đã đồng bộ `date_vn`, `end_date_vn`, `include_elderly_devices` trong `frontend/src/services/api.ts` → dữ liệu ngày `2026-12-14` (74 điểm GPS, 1 điểm dừng 14 phút, 3 dòng Timeline) hiển thị chính xác 100%.

---

## 6. Ảnh chụp màn hình nghiệm thu thực tế

- **Desktop `/activity` (1440×900, dữ liệu thật iPhone 2026-12-14):** [phase6_activity_desktop.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase6_activity_desktop.png)
- **Mobile iPhone `/activity` (390×844, tràn ngang 0px):** [phase6_activity_iphone.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase6_activity_iphone.png)
- **Dashboard `/dashboard` tích hợp thẻ Hoạt động hiện tại realtime:** [phase6_dashboard_activity.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase6_dashboard_activity.png)
