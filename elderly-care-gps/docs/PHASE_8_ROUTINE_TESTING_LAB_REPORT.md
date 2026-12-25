# PHASE 8 – ROUTINE TESTING LAB
## Báo cáo Kiến trúc, Triển khai & Hướng dẫn sử dụng

**Dự án:** Elderly Care – GPS Tracking Module  
**Module:** Routine Testing Lab (`/routine-testing-lab` — Admin Only)  
**Quyết định thiết kế đã chốt:**
1. **Accelerated Simulation (Virtual Time ≠ Wall-clock Time):** Mô phỏng 7 / 14 / 30 / 60 ngày chỉ trong vài giây (30 ngày ~6.087 điểm xử lý trong **1,80 giây**) nhưng giữ nguyên timestamp lịch sử giả lập (`06:00–07:00`, `2026-11-01`...).
2. **Hỗ trợ cả Auto Schedule Generator & Manual Schedule Designer:** Dùng chung định dạng `simulation_days.activities_json` & `anomalies_json` để tạo tự động, chỉnh sửa từng ngày độc lập, sao chép ngày và chèn kịch bản bất thường A–J.

---

## 1. Kiến trúc & Tái sử dụng Module hiện có

| Module / Thuật toán | Nguồn tái sử dụng | Vai trò trong Phase 8 |
|---|---|---|
| `LocalOSMAStarRoutingProvider` | Phase 5 (`routing_provider.py`) | Bám đường OSM thực tế cho các chuyến đi giả lập giữa Nhà và Công viên / Chợ / Nhà người thân. |
| `detect_stay_clusters` | Phase 6 (`stay_point_service.py`) | Phát hiện điểm dừng chân (≥ 3 phút, loại trừ khoảng mất tín hiệu) trên tập TRAIN & TEST. |
| `circular_mean_and_std_minutes` | Phase 7 (`familiar_place_service.py`) | Học giờ rời nhà & về nhà trung bình vòng tròn theo múi giờ Việt Nam (`UTC+7`). |
| `resample_polyline`, `symmetric_trajectory_distance_m`, `point_to_polyline_min_dist_m` | Phase 7 (`familiar_route_service.py`) | Học tuyến đường quen thuộc, tuyến thay thế và đo độ lệch hành lang. |
| `GpsMap` (MapLibre 2D/3D) | Phase 4 / 5 (`GpsMap.tsx`) | Hiển thị bản đồ Ground Truth, Simulated Raw GPS và Địa điểm đã học trong Tab Simulation. |

### Thành phần triển khai mới (Cách ly hoàn toàn)
- **Database Migration:** [0006_phase8_routine_testing_lab.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/migrations/versions/0006_phase8_routine_testing_lab.py) — 7 bảng độc lập: `simulation_profiles`, `simulation_schedules`, `simulation_days`, `simulation_runs`, `simulation_ground_truth`, `simulation_gps_records`, `simulation_evaluation_results`.
- **Services:** [routine_lab_service.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_service.py) (Modules 1–4) và [routine_lab_evaluator.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/services/routine_lab_evaluator.py) (Modules 5–7 với Simulation Repository & Simulation Alert Sink).
- **Admin REST API:** [routine_lab.py](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/backend/app/api/v1/routine_lab.py) — 14 endpoint dưới `/api/v1/routine-lab/*` (chặn `403` với `caregiver` & `elderly`).
- **Frontend 5-Tab Lab UI:** [RoutineTestingLabPage.tsx](file:///c:/Project_AI/vistafa_AI_marketing-mi-sprint6/elderly-care-gps/frontend/src/pages/RoutineTestingLabPage.tsx).

---

## 2. Hướng dẫn sử dụng nhanh (5 bước)

1. Chuyển vai trò sang **Admin** → mở menu **Nâng cao & Lab → Routine Testing Lab (Admin)** (`/routine-testing-lab`).
2. **Tab 1 – Profiles & Scenarios:** Chọn `PROFILE_001` (hoặc tạo/sao chép hồ sơ mới), chọn số ngày (`7`, `14`, `30`, `60`), `Seed`, mức nhiễu GPS → bấm **Sinh lịch trình**.
3. **Tab 2 – Schedule Designer:** Xem lịch trình từng ngày (`TRAIN` / `VAL` / `TEST`), chèn hoặc chỉnh sửa 10 kịch bản bất thường **A–J** cho bất kỳ ngày nào mà không ảnh hưởng ngày khác.
4. **Tab 3 – Simulation (Accelerated):** Chọn tốc độ (`10x`–`300x`), bấm **Run Entire Scenario (Accelerated)** để sinh toàn bộ Ground Truth & Simulated Raw GPS, sau đó dùng **Replay / Pause / Reset** để phát lại từng ngày theo **Virtual Time**.
5. **Tab 4 & 5 – Routine Testing & Evaluation:** Bấm **Chạy cấu hình Mặc định (60m)**, **Chặt (90m)** và **Nhạy (30m)** trên **cùng một Run & Seed** để so sánh Precision, Recall, F1, Confusion Matrix, FP/ngày, Detection Latency và xuất **CSV / JSON**.
