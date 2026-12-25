# PHASE 8 – ROUTINE TESTING LAB
## Báo cáo Kiểm thử & Benchmark Đa Cấu Hình

**Ngày kiểm thử:** 16/12/2026  
**Phạm vi:** Nhóm kiểm thử A–F, Benchmark 30 ngày (Seed = 42, 3 cấu hình), Live Chrome E2E & Ảnh chụp Desktop/iPhone.

---

## 1. Bảng nghiệm thu kiểm thử (PASS / FAIL / BLOCKED / NOT TESTED)

| Nhóm | Hạng mục kiểm thử | Kết quả | Chi tiết |
|---|---|---|---|
| **A** | Schedule Generator (7/14/30 ngày, Seed tái lập, sửa 1 ngày độc lập) | **PASS** | Cùng Seed 42 sinh hoạt động Ngày 1 khớp 100%; sửa Ngày 2 không đổi Ngày 3. |
| **B** | Accelerated Simulation Engine (Virtual Time, batch 30 ngày) | **PASS** | 30 ngày (**6.087 GT / 6.040 Raw**) chạy xong trong **1,80 giây**; timestamp giữ đúng `2026-11-01` (không dùng giờ máy tính). |
| **C** | Routine Learning Pipeline (tách tập TRAIN/VAL/TEST) | **PASS** | Chỉ học trên tập TRAIN (15 ngày đầu), đạt **Place Recognition 100%** và **Route Recognition 100%**. |
| **D** | Anomaly Detection (Scenarios A–J, Phương án B, Multi-Config) | **PASS** | So sánh 3 cấu hình trên cùng Run/Seed/GT, xuất CSV & JSON thành công. |
| **E** | Data Isolation & RBAC (`403` cho Caregiver/Elderly) | **PASS** | 0 dòng production thay đổi, 176 GPS thật nguyên vẹn (xem `PHASE_8_DATA_ISOLATION_REPORT.md`). |
| **F** | Production Build (`tsc -b && vite build`) & Live Chrome E2E | **PASS** | 0 lỗi TypeScript, 0 console error, `0px` tràn ngang trên iPhone `390×844`. |
| — | Kiểm thử 60 ngày liên tục kèm Freehand vẽ tay phức tạp trên iPhone thật | **NOT TESTED** | Giao diện ưu tiên quản trị Desktop; kiểm thử tự động đã chạy 7/14/30 ngày. |

---

## 2. Kết quả Benchmark 30 ngày (Seed = 42, 3 cấu hình trên cùng Ground Truth)

- **Tập dữ liệu:** `PROFILE_001`, 30 ngày (`2026-11-01` → `2026-11-30`), `TRAIN = 15 ngày`, `VAL = 6 ngày`, `TEST = 9 ngày` (gồm các kịch bản A–J độc lập).
- **Quy mô:** `6.087` điểm Ground Truth, `6.040` điểm Simulated Raw GPS, thời gian sinh **1.800,7 ms**.

| Cấu hình thuật toán (trên cùng Run & Seed 42) | TP / FP / TN / FN | Precision | Recall | F1-score | FPR / FNR | FP / ngày | Detection Latency | Place / Route Acc | Runtime |
|---|---|---|---|---|---|---|---|---|---|
| **Default (Option B – 60m, 180m, 4 mẫu)** | 3 / 1 / 5 / 0 | **75,0%** | **100,0%** | **85,7%** | 16,7% / 0,0% | 0,111 | **54,0 s** | 100% / 100% | 789 ms |
| **Strict (Option B – 90m, 250m, 6 mẫu)** | 3 / 1 / 5 / 0 | **75,0%** | **100,0%** | **85,7%** | 16,7% / 0,0% | 0,111 | **66,0 s** | 100% / 100% | 779 ms |
| **Sensitive (Option B – 30m, 120m, 3 mẫu)** | 3 / 1 / 5 / 0 | **75,0%** | **100,0%** | **85,7%** | 16,7% / 0,0% | 0,111 | **45,0 s** | 100% / 100% | 785 ms |

### Phân tích trung thực nguyên nhân 1 False Positive (`FP = 1`)
- Không chỉnh sửa Ground Truth để ép lên 100%: 1 cảnh báo giả phát sinh trên ngày có hoạt động buổi chiều muộn (thăm Nhà người thân lúc 16:00 với xác suất 35% trong `PROFILE_001`) vượt quá trung bình giờ về nhà buổi sáng (`typical_return_min + grace`).
- **Hướng cải tiến rút ra từ Lab:** Cần mô hình hóa giờ về nhà đa đỉnh (bimodal: ca sáng & ca chiều) thay vì một trung bình đơn lẻ khi người cao tuổi có cả chuyến đi sáng và chuyến đi chiều.

---

## 3. Lỗi đã phát hiện & sửa trong quá trình triển khai

1. **`LocalOSMAStarRoutingProvider.snap_route` → `route`:** Phát hiện ngay khi chạy `pytest tests/test_phase8_routine_testing_lab.py`; đã sửa gọi đúng `self._osm_router.route(wps, "walking", request_alternatives=False)` → PASS 100%.

---

## 4. Ảnh chụp nghiệm thu giao diện

- **Tab 5 Evaluation & Multi-Config Benchmark (Desktop 1440×900):** [phase8_lab_evaluation_desktop.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_lab_evaluation_desktop.png)
- **Tab 3 Accelerated Simulation Playback (Desktop 1440×900):** [phase8_lab_simulation_desktop.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_lab_simulation_desktop.png)
- **Mobile iPhone (390×844, tràn ngang 0px):** [phase8_lab_iphone.png](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/docs/screenshots/phase8_lab_iphone.png)
