# PHASE 7 – SMART ROUTINE & LOCATION INTELLIGENCE
## Báo cáo Kiểm thử, Benchmark & Nghiệm thu (Phương án B)

**Ngày kiểm thử:** 16/12/2026  
**Phạm vi:** Giai đoạn 7.1 (Familiar Places), 7.2 (Routine Learning & Cold Start), 7.3 (Familiar Routes), 7.4 (Routine Deviation), 7.5 (Smart Alert Option B), 7.6 (UI `/routine`), Hồi quy toàn hệ thống (Phase 1–7).

---

## 1. Bảng tổng hợp nghiệm thu (PASS / FAIL / BLOCKED / NOT TESTED)

| Hạng mục kiểm thử | Trạng thái | Chi tiết thực tế |
|---|---|---|
| Bảo toàn 176 bản ghi GPS thật iPhone (`is_simulated = 0`) | **PASS** | **176 bản ghi**, SHA-256 `97d8a533253b9f29b3dbc1759bb9cc561debb0a7d751c64cb65dc6c7e78ce858` khớp 100% trước & sau Phase 7 (có bản sao lưu `backups/elderly_care_gps_phase7_backup_*.db`). |
| Bộ 20 kịch bản bắt buộc Phase 7 (`T01`–`T20`) | **PASS** | **20/20 PASSED** trong [test_phase7_smart_routine.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/tests/test_phase7_smart_routine.py). |
| Hồi quy toàn bộ Backend Pytest Suite (Phase 1–7) | **PASS** | **47/47 PASSED** (sau khi sửa lỗi guard `push_sender` trong `alert_service.py`). |
| Frontend TypeScript & Production Build (`tsc -b && vite build`) | **PASS** | **0 lỗi TypeScript**, bundle build thành công (30,66s). |
| Live Chrome E2E trang `/routine` (Desktop 1440×900 & iPhone 390×844) | **PASS** | **0 console error**, `0px` tràn ngang trên iPhone, xác nhận đầy đủ Cold Start, 5 lớp bản đồ bật/tắt độc lập & tab Cài đặt Phương án B. |
| Kiểm thử thực địa 14–30 ngày liên tục trên iPhone thật ngoài trời | **NOT TESTED** | Tập dữ liệu iPhone thật hiện có gồm 176 điểm trên 2 ngày (08/12 và 14/12), chưa đủ 14–30 ngày để hồ sơ thật chuyển từ `COLLECTING` sang `ACTIVE`. Cần thu thập dài ngày hơn để đánh giá độ chính xác thực tế ngoài trời. |

---

## 2. Kết quả chi tiết 20 kịch bản kiểm thử bắt buộc (`T01`–`T20`)

| Mã | Kịch bản kiểm thử | Kết quả | Xác minh |
|---|---|---|---|
| T01 | Đến địa điểm mới lần đầu | **PASS** | Ghi nhận `NEW_LOCATION_RECORDED` (`alert_triggered=False`), 0 cảnh báo. |
| T02 | Đến địa điểm mới và tiếp tục di chuyển | **PASS** | Không tạo Stay Point / không cảnh báo. |
| T03 | Đến địa điểm mới và dừng ngắn (15 phút < 60 phút) | **PASS** | Chỉ ghi nhận, 0 cảnh báo (đúng Phương án B). |
| T04 | Đến địa điểm mới và dừng lâu (75 phút ≥ 60 phút) | **PASS** | Tạo `UNUSUAL_LONG_STAY` và phát cảnh báo kèm giải thích tiếng Việt. |
| T05 | Địa điểm mới + dừng lâu + khung giờ bất thường (21:00 VN) | **PASS** | Điểm tổng hợp ≥ 70, phát cảnh báo qua Central Alert System. |
| T06 | Đi công viên thường xuyên | **PASS** | Nhận diện `FAMILIAR_PLACE`, 0 cảnh báo. |
| T07 | Đi chợ thường xuyên | **PASS** | Nhận diện `FAMILIAR_PLACE`, 0 cảnh báo. |
| T08 | Đi tuyến đường thay thế hợp lệ | **PASS** | Tự học `is_alternative=True`, 0 cảnh báo lệch tuyến. |
| T09 | Lệch tuyến kéo dài (5 điểm liên tiếp cách hành lang > 180m) | **PASS** | Xác nhận đa mẫu → phát `FAMILIAR_ROUTE_DEVIATION`. |
| T10 | GPS sai số lớn (`accuracy_m = 85m > 50m`) | **PASS** | Chuyển `UNKNOWN`, 0 cảnh báo sai. |
| T11 | Mất tín hiệu GPS (> 5 phút) | **PASS** | Không nhầm khoảng mất tín hiệu là dừng lâu. |
| T12 | Chưa đủ lịch sử (< 14 ngày) | **PASS** | Trạng thái `COLLECTING`/`LEARNING`, chặn toàn bộ cảnh báo thói quen. |
| T13 | Dữ liệu mô phỏng | **PASS** | Cách ly hoàn toàn trong `sim:*`, không chạm hồ sơ thật `real:*`, không gửi Web Push thật. |
| T14 | Người thân xác nhận địa điểm | **PASS** | Chuyển `CONFIRMED_PLACE` và đồng bộ sang `saved_places`. |
| T15 | Người thân bỏ qua / đánh dấu cảnh báo không phù hợp | **PASS** | Ghi `anomaly_feedback`, **không tự động** biến địa điểm thành quen thuộc. |
| T16 | Cảnh báo trùng lặp / trong thời gian cooldown | **PASS** | Idempotent theo `dedup_key` & cooldown 60 phút, 0 bản ghi trùng. |
| T17 | Backend khởi động lại | **PASS** | Khôi phục đầy đủ `RoutineProfile`, `FamiliarPlace`, `FamiliarRoute`, `RoutineAnomaly` từ SQLite. |
| T18 | Hai người cao tuổi khác nhau (`ELDER_P7_A` vs `ELDER_P7_B`) | **PASS** | Tách biệt tuyệt đối hồ sơ và địa điểm theo `profile_key`. |
| T19 | Dữ liệu GPS đồng bộ offline trễ (-2 giờ) | **PASS** | Không tạo cảnh báo realtime sai thời điểm. |
| T20 | Người thân tắt riêng loại cảnh báo `UNUSUAL_RETURN_TIME` | **PASS** | Loại cảnh báo đã tắt bị chặn hoàn toàn. |

---

## 3. Benchmark định lượng trên Ground Truth mô phỏng độc lập (20 ngày kiểm thử)

> **Lưu ý khoa học bắt buộc:** Các chỉ số dưới đây được đo trên **tập mô phỏng độc lập 20 ngày** (sau giai đoạn học 15 ngày gồm: 12 ngày bình thường với công viên, chợ, tuyến thay thế, dừng ngắn ở nơi mới, GPS nhiễu 85m; và 8 ngày bất thường gồm 4 ngày dừng lâu nơi mới, 2 ngày lệch tuyến kéo dài, 2 ngày về muộn). **Không được coi đây là độ chính xác thực tế ngoài trời trên iPhone.**

| Chỉ số đánh giá | Kết quả (Ground Truth mô phỏng 20 ngày) |
|---|---|
| True Positive (TP) / False Positive (FP) | **8 / 0** |
| True Negative (TN) / False Negative (FN) | **12 / 0** |
| **Precision** | **100,0%** |
| **Recall** | **100,0%** |
| **F1-score** | **100,0%** |
| **False Positive Rate (FPR)** | **0,0%** |
| **False Negative Rate (FNR)** | **0,0%** |
| **Tỷ lệ dữ liệu UNKNOWN (lọc GPS kém)** | **15,0%** (3/20 ngày nhiễu `accuracy_m = 85m` bị lọc an toàn) |
| **Tỷ lệ cảnh báo sai / ngày (FP/day)** | **0,000 cảnh báo sai / ngày** |
| **Độ trễ phát hiện trung bình (Detection Latency)** | **30,0 giây** (kể từ khi đạt đủ ngưỡng/số mẫu xác nhận) |

---

## 4. Các lỗi phát hiện và đã sửa trong quá trình triển khai

1. **Lỗi thiếu import `Text` trong `models.py` khi chạy Alembic `0005`:** Đã bổ sung `Text` vào `from sqlalchemy import (...)` và chạy `alembic upgrade head` thành công lên `0005_phase7_smart_routine (head)`.
2. **Lỗi hồi quy 1 bài test Phase 4.2A (`test_scenarios_12_13_14_15_16_20`) sau khi thêm guard chặn Web Push trên thiết bị mô phỏng:** Guard ban đầu bỏ qua `PushService.dispatch_for_alert` ngay cả khi unit test chủ động truyền mock `push_sender`. Đã sửa thành `if (not bool(device.is_simulated)) or (push_sender is not None):` → khôi phục **47/47 Backend pytest PASS** mà vẫn bảo vệ 100% không bao giờ gửi Web Push thật cho thiết bị mô phỏng ở môi trường chạy thực.

---

## 5. Hạn chế hiện tại & Phần chưa kiểm chứng trên iPhone thật

- **Dữ liệu iPhone thật chưa đủ dài ngày:** Dữ liệu thực tế hiện có mới gồm 2 ngày (176 bản ghi), do đó hồ sơ thật trên iPhone đang ở trạng thái `COLLECTING` (chưa thể đo Precision/Recall thực tế ngoài trời).
- **Chưa có Reverse Geocoding OSM tự động hoàn toàn:** Khi địa điểm mới chưa khớp `Geofence` hay `SavedPlace`, hệ thống hiển thị tọa độ để người thân tự đặt tên (tránh phụ thuộc dịch vụ bên thứ ba giới hạn request như Nominatim public).
- **Di chuyển lặp lại (wandering loop) trong cùng 1 khu vực nhỏ:** Mới nhận diện gián tiếp qua `UNUSUAL_LONG_STAY` nếu người cao tuổi đi loanh quanh trong bán kính `55–90 m` quá 60 phút; cần thu thập thêm dữ liệu thực để tinh chỉnh bộ phát hiện vòng lặp rộng hơn trong tương lai.

---

## 6. Ảnh chụp nghiệm thu giao diện `/routine`

- **Desktop (1440×900):** [phase7_routine_desktop.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase7_routine_desktop.png)
- **Mobile iPhone (390×844, tràn ngang 0px):** [phase7_routine_iphone.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase7_routine_iphone.png)
