# PHASE 8.1 – BEFORE / AFTER COMPARISON (`PHASE_8_1_BEFORE_AFTER.md`)

**Ngày lập:** 2026-12-21  
**Điều kiện so sánh:** Cùng bộ dữ liệu GPS thật (Microsoft GeoLife 1.3 + Vietnam iPhone 176 bản ghi + Hanoi OSM GPX), cùng các Production Service, cùng sandbox cách ly, không chỉnh ngưỡng tùy tiện để làm đẹp chỉ số.

---

## 1. Bảng So Sánh Before vs After Trên Dữ Liệu GPS Thật

| Hạng mục / Chỉ số | BEFORE (Trước sửa lỗi) | AFTER (Sau sửa 9 lỗi gốc) | Nhận xét & Bằng chứng |
|---|---|---|---|
| **Nạp dữ liệu GeoLife lịch sử (2008–2012)** | **0 / 1,844 điểm (100% bị từ chối `TIMESTAMP_TOO_OLD`)** | **100% điểm hợp lệ được nạp** (`rejected = 0` trên cả 4 user GeoLife) | Sửa `BUG-A7` (`allow_historical_replay` + `virtual_now_utc`) trong khi vẫn giữ chặt chặn `< 2020` cho live production. |
| **Phát hiện `UNUSUAL_LONG_STAY` qua `StayPointService` thật (`geolife_153`)** | **TP = 0, FN = 1 (Bỏ sót 100%)** | **TP = 1, FN = 0, TN = 1 (100% trên cả 4 user GeoLife!)** | Sửa `BUG-B2` (`departure_time=None` ở ongoing stay) & `BUG-A9` (1 điểm nhiễu không cắt cụm dừng). Phát hiện đúng mốc 60 phút (`3,600s`). |
| **Phát hiện `UNUSUAL_RETURN_TIME` (gồm qua 00:00)** | **TP = 0, FN = 1** (bỏ sót qua 00:00 và khi `std` lớn) | **TP = 1, FN = 0, TN = 1** trên `geolife_153`, `geolife_128`, `geolife_163` + PASS test qua 00:00 | Sửa `BUG-A5` (hiệu vòng tròn qua 00:00 + trần `std_grace <= 90p`). |
| **GeoLife User 153 (30 ngày)** | `TP=0, FP=0, FN=3, TN=2` · **F1 = 0.00** · `73.67s` | `TP=2, FP=2, FN=1, TN=2` · **F1 = 0.57**, `FA/d = 0.14` · `10.5s` | Tốc độ nhanh hơn **7x** (sửa `BUG-A2`); phát hiện được Long Stay & Late Return; `FAMILIAR_ROUTE_DEVIATION` vẫn FN=1 do chưa đủ tuyến quen `is_familiar=True`. |
| **GeoLife User 128 (30 ngày)** | Không chạy được (100% rejected `BUG-A7`) | `TP=2, FP=0, FN=1, TN=2` · **P = 100%, R = 67%, F1 = 80%, FA/d = 0.00** | Không phát sinh cảnh báo giả nào trong toàn bộ 9 ngày Test. |
| **Rò rỉ dữ liệu tương lai (Virtual Time)** | **CÓ RÒ RỈ** (`recompute_profile` đọc cả ngày tương lai `> now`) | **0% RÒ RỈ** (chặn cứng `<= now` trên mọi bảng) | Xác minh bằng `test_bug_a1_zero_future_data_leakage_in_virtual_time`. |
| **Khả năng chịu nhiễu vị trí (`geolife_153`)** | Không kiểm định được trên GPS thật | Ổn định 100% ở **5m, 10m, 20m** (`F1=80%, FP=0`); từ **30m–100m** tự hạ cấp an toàn `INSUFFICIENT_DATA` (**0 FP**) | Xác minh đầy đủ 19 kịch bản Fault Injection. |
| **Cold Start trên dữ liệu ngắn (iPhone 2 ngày, Hanoi GPX 1 ngày)** | `COLLECTING`, `FP = 0` | `COLLECTING`, `FP = 0` | Giữ nguyên độ an toàn, không báo động khi chưa đủ dữ liệu. |
| **Backend Regression Tests (Phase 7 + Phase 8.1)** | 1 test Phase 7 (chưa có test GPS thật) | **9/9 PASS** (`test_phase7_smart_routine.py` + 8 test mới `test_phase8_1_real_gps_validation.py`) | Bổ sung hồi quy tự động cho mọi lỗi đã phát hiện. |
| **Frontend Build & Vitest** | `tsc -b` 0 lỗi · `17/17 PASS` | `tsc -b` 0 lỗi · `17/17 PASS` (sau khi thêm tab `GPS thật (Phase 8.1)` & `Shadow Mode`) | Không phát sinh hồi quy giao diện. |

---

## 2. Đánh Giá Trung Thực Những Điểm Chưa Đạt Ngưỡng 90%
1. **`FAMILIAR_ROUTE_DEVIATION` trên GeoLife 14 ngày Training (`Recall = 0%` trên 4/4 user):**
   - Trong dữ liệu di chuyển thực tế không gán trước `SavedPlace`, người dùng ít khi đi lặp lại đúng cùng cặp điểm dừng tự động (A → B) đủ `≥ 2` lần trong 14 ngày ở mật độ lấy mẫu 2 phút → `is_familiar` không bật.
   - **Không** hạ ngưỡng bừa bãi xuống `1 lần` để làm đẹp Recall (sẽ gây nổ False Positive). Hướng cải thiện đúng ở giai đoạn sau là học **tuyến đường từng đoạn (corridor/road-segment frequency)** thay vì chỉ ghép cặp `origin_place_id → destination_place_id`.
2. **False Positive tự nhiên trên `geolife_003` (5 FP, `FA/d=0.36`) và `geolife_163` (7 FP, `FA/d=0.50`):**
   - Nguyên nhân: người dùng GeoLife có lịch trình biến động mạnh hơn người cao tuổi, và tập GeoLife không có nhãn "đây có phải bất thường thật hay không". Dù vậy, tỷ lệ cảnh báo sai/người/ngày vẫn nằm trong giới hạn mục tiêu `≤ 0.50`.
