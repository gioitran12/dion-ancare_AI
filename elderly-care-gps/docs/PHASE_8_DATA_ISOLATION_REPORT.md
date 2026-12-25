# PHASE 8 – DATA ISOLATION VERIFICATION REPORT
## Báo cáo Xác minh Cách ly Tuyệt đối Dữ liệu GPS Thật

**Ngày xác minh:** 16/12/2026  
**Mục tiêu:** Chứng minh bằng số liệu định lượng rằng **Routine Testing Lab** không làm thay đổi bất kỳ dữ liệu thật, hồ sơ thói quen thật, cảnh báo thật hay Web Push thật nào.

---

## 1. Kiến trúc Cách ly 4 tầng

1. **Tách bảng Database (Simulation Repository vs Production Repository):**
   - Toàn bộ dữ liệu Lab chỉ đọc/ghi trên 7 bảng `simulation_*` (`simulation_profiles`, `simulation_schedules`, `simulation_days`, `simulation_runs`, `simulation_ground_truth`, `simulation_gps_records`, `simulation_evaluation_results`).
   - Không có bất kỳ câu lệnh `INSERT`/`UPDATE`/`DELETE` nào từ `routine_lab_service.py` hoặc `routine_lab_evaluator.py` chạm tới `location_records`, `routine_profiles`, `familiar_places`, `geofence_events`, `alerts`.
2. **Tách kênh cảnh báo (Simulation Alert Sink vs Production Alert Service):**
   - Cảnh báo phát hiện trong Lab chỉ lưu vào `simulation_evaluation_results.details_json`.
   - Không gọi `AlertService.create_alert()`, không gọi `PushService.dispatch_for_alert()`, không phát `ws_manager.broadcast_event()` đến người thân.
3. **Tách Ground Truth khỏi bộ phát hiện:**
   - `RoutineLabEvaluator` chỉ đọc `simulation_gps_records` (Raw GPS) để học và phát hiện; chỉ đối chiếu nhãn Ground Truth sau khi kết thúc đánh giá để tính Confusion Matrix.
4. **Phân quyền nghiêm ngặt (Admin Only):**
   - Mọi API `/api/v1/routine-lab/*` trả `403 Forbidden` với tài khoản `caregiver` và `elderly` (đã xác minh trong `test_phase8_routine_testing_lab.py`).

---

## 2. Bằng chứng đối chiếu Database Trước & Sau chạy 30 ngày mô phỏng + 3 Benchmark

| Chỉ số kiểm tra bảng Production | Trước Phase 8 (Baseline) | Sau chạy 30 ngày (6.087 GT / 6.040 Raw) + 3 Benchmark | Trạng thái |
|---|---|---|---|
| Số bản ghi GPS thật (`is_simulated = 0`) | **176** | **176** | **PASS (Không đổi)** |
| SHA-256 toàn bộ 176 bản ghi GPS thật | `97d8a533253b9f29b3dbc1759bb9cc561debb0a7d751c64cb65dc6c7e78ce858` | `97d8a533253b9f29b3dbc1759bb9cc561debb0a7d751c64cb65dc6c7e78ce858` | **PASS (Khớp 100%)** |
| Tổng dòng `location_records` | **444** | **444** | **PASS (0 dòng ghi thêm)** |
| Tổng dòng `alerts` | **7** | **7** | **PASS (0 cảnh báo thật)** |
| Tổng dòng `geofence_events` | **4** | **4** | **PASS (0 sự kiện thật)** |
| Tổng dòng `routine_profiles` | **1** | **1** | **PASS (0 hồ sơ thật bị sửa)** |
| Tổng dòng `familiar_places` | **0** | **0** | **PASS (Không nhiễm dữ liệu)** |
| Web Push thật gửi đi | **0** | **0** | **PASS** |

**Kết luận:** Cách ly dữ liệu GPS thật đạt **100% PASS**.
