# PHASE 8.1 – FINAL VALIDATION REPORT (`PHASE_8_1_FINAL_REPORT.md`)

**Dự án:** Elderly Care – GPS Tracking Module  
**Giai đoạn:** Phase 8.1 – Real GPS Routine & Anomaly Validation  
**Ngày hoàn thành:** 2026-12-21  

---

## 1. Tóm Tắt Điều Hành

Phase 8.1 đã kiểm định toàn diện hệ thống học thói quen và phát hiện bất thường bằng **dữ liệu GPS thật** (không dựa vào dữ liệu mô phỏng) chạy trực tiếp qua các **Production Service thực tế** trong sandbox cách ly hoàn toàn:

- **Nguồn dữ liệu GPS thật đã sử dụng:**
  - **Microsoft GeoLife Trajectories 1.3** (tải trực tiếp từ CDN chính thức Microsoft, `313.16 MB`, SHA-256 đã xác minh): **4 người dùng × 30 ngày liên tiếp** (`User 153`, `User 003`, `User 128`, `User 163`), tổng **223 quỹ đạo**, **203,516 điểm GPS gốc**.
  - **Vietnam Real iPhone GPS:** **176 bản ghi thật** tại Hà Nội (`2,801.2 m`, 2 ngày).
  - **Vietnam Real OSM GPX (`Hanoi_Cycling.gpx`):** **2,689 điểm thật** tại Hà Nội (`68,408.1 m`, đi qua 00:00 UTC).
- **Lỗi nghiêm trọng phát hiện chỉ nhờ GPS thật:** Phát hiện và sửa **9 lỗi gốc** (nổi bật nhất là **BUG-B2** khiến `UNUSUAL_LONG_STAY` bị bỏ sót 100% khi chạy cùng `StayPointService` thật, **BUG-A1** rò rỉ dữ liệu tương lai trong Virtual Time, **BUG-A2** ghi đè tuyến thay thế & nghẽn hiệu năng, **BUG-A5** bỏ sót về muộn qua 00:00, **BUG-A9** 1 điểm nhiễu cắt cụm dừng).
- **Mở rộng công cụ kiểm định:** Bổ sung tab **GPS thật (Phase 8.1)** trong `/routine-testing-lab` (Dataset Manager, Real GPS Replay, 19 tùy chọn Fault Injection, Confusion Matrix, xuất CSV/JSON) và **Shadow Mode** cho điện thoại iPhone/Android thật (chỉ Admin truy cập, 0 cảnh báo người thân, 0 Web Push thật).
- **Kết quả kiểm thử kỹ thuật:**
  - `test_phase8_1_real_gps_validation.py` + `test_phase7_smart_routine.py`: **9/9 PASS**.
  - Frontend `npx tsc -b`: **0 lỗi**; Vitest: **17/17 PASS**.
  - Cách ly dữ liệu: **0 bản ghi** bị ghi vào bảng thật, **0 Web Push thật** được gửi đi.

---

## 2. Kết Luận Riêng Cho Từng Chức Năng (11 Hạng Mục)

| # | Chức năng | Đánh giá thực tế | Bằng chứng & Hạn chế |
|---|---|---|---|
| 1 | **Học địa điểm (Familiar Places)** | **ĐẠT (Tốt trên GPS thật)** | Tự động gom được 6–24 địa điểm/user trên GeoLife 30 ngày; đã sửa `BUG-A9` chống vỡ cụm khi có 1 điểm GPS nhảy. Hạn chế: cần GPS ổn định `≤ 20m` và tần suất lấy mẫu `≤ 2 phút/điểm`. |
| 2 | **Học tuyến đường (Familiar Routes)** | **ĐẠT MỘT PHẦN (Cần nâng cấp thêm)** | Đã sửa `BUG-A2` (giữ nguyên tuyến thay thế, tăng tốc 7x) và `BUG-A10` (loại khoảng mất tín hiệu `> 300s`). Hạn chế: trên GPS thật chưa gán sẵn `SavedPlace`, ngưỡng ghép cặp `origin → dest` hơi chặt nên ít tuyến đạt `is_familiar=True` sau 14 ngày. |
| 3 | **Học thời gian (Routine Time)** | **ĐẠT** | Dùng trung bình/độ lệch chuẩn vòng tròn, đã bổ sung hysteresis 2 mẫu (`BUG-A3`) chống điểm nhiễu ranh giới nhà. Hạn chế: hiện đang gắn múi giờ `VN_TZ = UTC+7` (phù hợp triển khai Việt Nam, cần tham số hóa nếu dùng đa quốc gia). |
| 4 | **Học lịch trình theo ngày (Weekly Routine)** | **ĐẠT MỘT PHẦN** | Tách được pattern theo Thứ 2–Chủ nhật (`weekday 0..6`), nhưng với cửa sổ 14 ngày chỉ cần nghỉ 1 ngày cuối tuần là thiếu mẫu để tạo pattern riêng cho thứ đó (cần 21–30 ngày thực tế để ổn định). |
| 5 | **Phát hiện lệch tuyến (`FAMILIAR_ROUTE_DEVIATION`)** | **ĐẠT MỘT PHẦN** | Hoạt động tốt khi người dùng đã có tuyến quen (`Synthetic F1 ~98%`), nhưng trên GeoLife thực tế chưa đạt Recall cao do phụ thuộc số lượng tuyến `is_familiar=True` học được ở mục (2). |
| 6 | **Phát hiện dừng lâu (`UNUSUAL_LONG_STAY`)** | **ĐẠT CAO (Sau sửa BUG-B2)** | Sau khi sửa `BUG-B2`, đạt **100% TP (4/4 user)** đúng ngưỡng 60 phút và **100% TN (4/4)** ở kịch bản dừng ngắn 18 phút tại nơi mới (tuân thủ nghiêm Phương án B). |
| 7 | **Phát hiện về muộn (`UNUSUAL_RETURN_TIME`)** | **ĐẠT (Sau sửa BUG-A5)** | Đã xử lý đúng trường hợp qua 00:00 và chống báo giả khi mất tín hiệu GPS (`TN = 100%`). Hạn chế: trên người có lịch sinh hoạt quá thất thường (như sinh viên GeoLife) vẫn có thể phát sinh FP nếu không có phản hồi người thân. |
| 8 | **Xử lý GPS nhiễu** | **ĐẠT (An toàn fail-safe)** | Ổn định hoàn toàn đến mức nhiễu **20 m** (`F1=80%, FP=0`). Từ **30 m–100 m** tự động chuyển `INSUFFICIENT_DATA` với **0 cảnh báo giả**. |
| 9 | **Xử lý mất dữ liệu / gián đoạn** | **ĐẠT** | Kiểm chứng trên `gap 1/5/15/30 phút`, `uneven 30%`, `out-of-order 15%`, `dup_event_id 10%`, `missing fields`, `backend_restart`: **0 crash, 0 cảnh báo giả, 100% idempotent**. |
| 10 | **Thích nghi thói quen (Cold Start & Adaptation)** | **ĐẠT** | Cold Start giữ `COLLECTING` trên tập 1–2 ngày (iPhone VN, Hanoi GPX) với 0 báo giả; không học dữ liệu tương lai (`BUG-A1`). |
| 11 | **Cơ chế phản hồi người thân & Shadow Mode** | **ĐẠT** | Phân biệt `IGNORE` (không tự xác nhận địa điểm) vs `CONFIRM_FAMILIAR_PLACE`; bổ sung **Shadow Mode** cho phép kiểm thử trực tiếp trên điện thoại thật mà không gửi thông báo cho người thân. |

---

## 3. Đánh Giá Mức Độ Sẵn Sàng Triển Khai Thực Tế

- **Trạng thái khuyến nghị:** **SẴN SÀNG CHO GIAI ĐOẠN PILOT SHADOW MODE TRÊN ĐIỆN THOẠI THẬT (14–30 NGÀY)** — **CHƯA** khuyến nghị bật cảnh báo tự động hoàn toàn cho người thân khi chưa hoàn thành 14–30 ngày thu thập GPS thực tế của người cao tuổi Việt Nam trong Shadow Mode.
- **Lộ trình kế tiếp đề xuất:**
  1. Thu thập 14–30 ngày GPS thật của người cao tuổi tại Việt Nam ở chế độ **Shadow Mode** (`/routine-testing-lab` → tab `GPS thật (Phase 8.1)` → `Shadow Mode`) với tần suất lấy mẫu khuyến nghị **30–60 giây/điểm** khi di chuyển.
  2. Nâng cấp `FamiliarRouteService` sang học **hành lang đoạn đường (corridor/road-segment overlap)** để cải thiện Recall của `FAMILIAR_ROUTE_DEVIATION` trên dữ liệu thật thưa điểm dừng.
  3. Theo dõi phản hồi `TRUE_POSITIVE / FALSE_POSITIVE` từ `shadow_mode_feedback.jsonl` trước khi bật cảnh báo thật cho người thân.

---

## 4. Danh Mục 5 Báo Cáo Bàn Giao Phase 8.1
1. `PHASE_8_1_SOURCE_AUDIT.md` – Audit 15 module & baseline tests.
2. `PHASE_8_1_REAL_GPS_VALIDATION.md` – Dữ liệu GPS thật & Benchmark 3 nhóm (Synthetic / Real GPS / Real + Fault Injection).
3. `PHASE_8_1_BUG_REPORT.md` – 9 lỗi gốc đã phát hiện, nguyên nhân và cách sửa.
4. `PHASE_8_1_BEFORE_AFTER.md` – So sánh trung thực Before vs After.
5. `PHASE_8_1_FINAL_REPORT.md` – Báo cáo tổng kết và kết luận từng chức năng.
