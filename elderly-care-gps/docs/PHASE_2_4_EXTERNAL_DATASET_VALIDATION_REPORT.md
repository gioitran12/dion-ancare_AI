# BÁO CÁO KIỂM CHỨNG DỮ LIỆU GPS BÊN NGOÀI (PHASE 2.4)

**Dự án**: Elderly Care – GPS Tracking Module  
**Ngày thực hiện**: 14/12/2026  
**Phạm vi**: Kiểm chứng khả năng đọc file GPX/CSV/JSON độc lập, hiển thị bản đồ, chạy so sánh 9 thuật toán lọc/khớp đường và kiểm tra hồi quy thuật toán **Parallel-Alley U-Turn Pruning** trên dữ liệu GPS thật tại Hà Nội.

---

## 1. Tình trạng Nguồn Dữ liệu Kiểm thử

1. **Bộ dữ liệu thực tế đã kiểm chứng**: **`Hanoi_Cycling.gpx`** (do người dùng tải về từ nguồn bên ngoài, sao lưu tách biệt tại `research/external_datasets/raw/Hanoi_Cycling.gpx`).
   - Dữ liệu đã chuyển đổi sang CSV & JSON chuẩn của dự án tại:
     - `research/external_datasets/processed/Hanoi_Cycling.csv`
     - `research/external_datasets/processed/Hanoi_Cycling.json`
   - **Cách ly dữ liệu tuyệt đối**: 100% xử lý stateless qua API `/api/v1/gps/analysis/external/*`, **không ghi bất kỳ bản ghi nào** vào cơ sở dữ liệu SQLite (`elderly_care_gps.db`) và không trộn với 102 bản ghi GPS cá nhân hay dữ liệu mô phỏng.
2. **Ghi nhận trung thực về 3 link OSM Traces ban đầu** (`11384196`, `11384131`, `11384200`):
   - Trên mạng Wi-Fi hiện tại của laptop, kết nối TLS tới `www.openstreetmap.org` (`167.82.49.55`) bị ngắt kết nối (`WinError 10054 / ECONNRESET`) trên Python, `curl` và Chrome; còn `api.openstreetmap.org/api/0.6/gpx/{id}/data` trả về `401 Unauthorized` (yêu cầu OAuth).
   - Hệ thống tuyệt đối **không tự tạo dữ liệu giả** thay thế; toàn bộ số liệu dưới đây là kết quả đo thực tế trên `Hanoi_Cycling.gpx` (2.689 điểm thật) và kiểm tra hồi quy trên chuyến `Đường về trọ` (102 điểm thật).

---

## 2. Kết quả Đọc và Kiểm tra Chất lượng GPX (`Hanoi_Cycling.gpx`)

| Chỉ số | Kết quả thực tế | Ghi chú kiểm định |
|---|---:|---|
| Định dạng nguồn | GPX (XML, 563,5 KB) | Đọc thành công qua `parse_external_gps_dataset` |
| Tổng số điểm GPX gốc | **2.689** | Toàn bộ nằm trong khung Hà Nội (Ba Đình – Tây Hồ – Đông Anh – Long Biên – Hoàn Kiếm) |
| Số điểm đọc hợp lệ | **2.689 (100%)** | 0 điểm bị loại (tất cả hợp lệ theo WGS84 & ISO-8601 UTC) |
| Trùng timestamp / Sai thứ tự thời gian | **0 / 0** | Chuỗi thời gian tăng dần nghiêm ngặt |
| Tọa độ trùng liên tiếp | **64** | Xảy ra ở các điểm dừng đèn đỏ / nghỉ đạp xe |
| Khoảng thời gian ghi nhận (UTC) | `2021-02-13T22:31:17Z` → `2021-02-14T01:15:19Z` | 2 giờ 44 phút (`05:31 → 08:15` giờ Việt Nam) |
| Chu kỳ lấy mẫu (`dt`) | Min `1,0s` • Median `3,0s` • Max `13,0s` | **0 khoảng mất tín hiệu > 30s** |
| Độ cao (`altitude_m`) | Đầy đủ **2.689/2.689** điểm | Giữ nguyên từ thẻ `<ele>` |
| Sai số (`accuracy_m`) & Tốc độ (`speed_mps`) | **Null 100% (2.689/2.689)** | Nguồn GPX không cung cấp → giữ nguyên `null`, **không tự bịa** |
| Tốc độ suy ra (`derived_speed_mps`) | Tính từ Haversine / `dt` | Gắn nhãn rõ là giá trị suy ra |
| Điểm đầu / Điểm cuối | `(21.035255, 105.823067)` → `(21.040562, 105.848450)` | Ba Đình → vòng Đông Anh → Hoàn Kiếm |
| Quãng đường Raw GPS | **68.408,06 m (68,41 km)** | Vòng đạp xe thực tế quy mô lớn |

---

## 3. So sánh 9 Thuật toán trên `Hanoi_Cycling.gpx` (2.689 điểm thật)

Mạng lưới đường công khai OSM cục bộ được nạp cho vùng xuất phát **Ba Đình – Hồ Tây** (`backend/app/data/road_networks/hanoi_badinh_tayho_roads.geojson`, 2.055 tuyến đường, 593 KB; bao phủ **72/2.689 điểm**), phần còn lại ngoài ô bản đồ cục bộ (2.617 điểm qua Đông Anh – Long Biên) được dùng để kiểm chứng cơ chế **fallback an toàn không ép tọa độ**.

| # | Thuật toán | Quãng đường quan sát (m) | Quãng đường theo đường OSM (m) | Dịch chuyển TB so với Raw (m) | Dịch chuyển Max (m) | Điểm loại / Pruned | Thời gian xử lý (ms) | Nhận xét |
|---|---|---:|---:|---:|---:|---:|---:|---|
| 1 | **Raw GPS (Gốc)** | 68.408,1 | — | 0,00 | 0,00 | 0 / 0 | 30,2 | Nguyên bản, không lọc |
| 2 | **Phase 1 Rules** | 68.408,1 | — | 0,00 | 0,00 | 0 / 0 | 34,2 | Không có điểm teleport/outlier bất thường |
| 3 | **Moving Average (w=3, ≤20s)** | 68.221,0 | — | 25,41 | 69,42 | 0 / 0 | 48,6 | Trễ bám vị trí rõ rệt ở tốc độ xe đạp (~6–8 m/s) |
| 4 | **Median Filter (w=3, ≤20s)** | 68.306,5 | — | 25,42 | 72,43 | 0 / 0 | 50,2 | Tương tự MA, bị kéo lùi ~1 mẫu khi đi nhanh |
| 5 | **Standard 2D Kalman** | 68.593,5 | — | 1,12 | 28,40 | 0 / 0 | 597,1 | Bám sát đường cong, dịch chuyển rất nhỏ (1,12 m) |
| 6 | **Adaptive-R 2D Kalman** | 68.681,9 | — | 2,15 | 49,82 | 0 / 0 | 577,4 | Dùng `default_r_m = 20m` khi `accuracy_m = null` |
| 7 | **Adaptive-R Kalman + DriftGuard** | 68.474,7 | — | 2,69 | 49,82 | 0 / 0 | 595,1 | Giữ ổn định tại 43 cửa sổ đứng yên (đèn đỏ/nghỉ) |
| 8 | **Local HMM Map Matching** | 68.436,6 | 906,51 *(vùng Ba Đình)* | 0,10 | 9,95 | 0 / 0 | 199,5 | Khớp 60/72 điểm trong vùng OSM, fallback sạch ngoài vùng |
| 9 | **Adaptive-R Kalman + HMM Map Matching** | 68.707,4 | 966,86 *(vùng Ba Đình)* | 2,19 | 49,82 | 0 / **1** | 647,7 | Loại đúng 1 điểm nhảy đường song song (+169 m), giữ nguyên khúc cua thật |

---

## 4. Lỗi Phát hiện được và Đã Sửa nhờ Kiểm thử Độc lập

### Lỗi: `Parallel-Alley U-Turn Pruning` phân loại nhầm người đang đạp xe thành "đứng yên/trong nhà" khi file GPX không có thẻ `<speed>`
- **Phát hiện thực tế trên `Hanoi_Cycling.gpx`**:
  - Trước khi sửa, khi chạy trên `Hanoi_Cycling.gpx` (vốn có `speed_mps = None` và `accuracy_m = None`), điều kiện cũ `(spd_b is None or spd_b < 0.5)` đã gán nhầm điểm `ext-00048` trên **Phố Vạn Bảo** (tốc độ thực suy ra `4,56 m/s ≈ 16,4 km/h`, độ lệch vòng `+32 m`) là "trôi GPS đứng yên/trong nhà" và cắt bỏ khỏi lộ trình!
- **Cách khắc phục trong `backend/app/services/map_matching/hmm_matcher.py`**:
  - Sử dụng vận tốc hiệu dụng `eff_speed = speed_mps if speed_mps is not None else derived_speed_mps`.
  - Tách 2 ngưỡng rõ ràng:
    - Trạng thái đứng yên / đi rất chậm trong nhà (`eff_speed < 1,5 m/s` và `accuracy ≥ 10 m` hoặc `null`): cắt nhánh nhảy ngách song song khi độ lệch vòng `> 30 m`.
    - Trạng thái đang di chuyển nhanh (`eff_speed ≥ 1,5 m/s`, như đạp xe/xe máy): **không coi là trong nhà**, chỉ loại bỏ điểm lỗi nhảy sang đường gom song song cực đoan khi độ lệch vòng `> 80 m`.
- **Kết quả xác minh sau khi sửa (không gây hồi quy)**:
  - Trên `Hanoi_Cycling.gpx`: Điểm `ext-00048` trên **Phố Vạn Bảo** (`4,56 m/s`) được **giữ nguyên** (`Map Matched: Phố Vạn Bảo, cách 8,9 m, tin cậy 53%`), chỉ loại đúng 1 điểm lỗi `ext-00061` (`+169 m`).
  - Trên chuyến cá nhân `Đường về trọ` (102 điểm): Điểm `#96` nhảy sang **Ngách 32/136 Phố Đồng Me** (`+73 m`) **vẫn bị loại bỏ chính xác**, lộ trình giữ đúng **Ngõ 32 → Ngách 32/150 Phố Đồng Me** (`1.713,38 m`).

---

## 5. Chức năng Nhập dữ liệu GPS bên ngoài (Import GPS Dataset) & Đối chiếu Bản đồ

- Đã bổ sung đầy đủ tính năng **Nhập GPX / CSV / JSON** trong **Phòng thí nghiệm GPS (`/analysis`)**:
  - Backend: `POST /api/v1/gps/analysis/external/parse`, `/compare`, `/export` (stateless, không ghi vào SQLite).
  - Frontend: Chuyển chế độ `Nhập GPX / CSV / JSON`, tải file, xem trước dữ liệu & bảng kiểm định hợp lệ, so sánh 9 thuật toán trên bản đồ Leaflet và xuất CSV/JSON.
- **Đối chiếu trực quan**:
  - Biểu đồ hành trình GPX gốc dựng độc lập bằng Python SVG: `docs/phase2_4_gpx_independent_plot.svg`.
  - Ảnh chụp thực tế giao diện `/analysis` sau khi tải lên `Hanoi_Cycling.gpx` trên Chrome HTTPS: `docs/phase2_4_system_analysis_hanoi_cycling.png` (**0 Console Error, 0 Page Error**).
  - Hình dạng vòng đạp xe 68,41 km, điểm đầu (Ba Đình), điểm cuối (Hoàn Kiếm) và thứ tự tọa độ trên hệ thống khớp 100% với file GPX gốc; ngoài vùng bản đồ OSM cục bộ, hệ thống tự động fallback an toàn không cắt góc hay ép lên đường sai.

---

## 6. Kết quả Kiểm thử Toàn hệ thống sau Phase 2.4

- **Backend `pytest -v`**: **23/23 PASS** (bao gồm 2 test mới tại `backend/tests/test_phase2_4_external_import.py` xác minh đọc GPX/CSV/JSON, giữ `null` khi thiếu `accuracy`/`speed`, và chứng minh số dòng trong SQLite không thay đổi).
- **Frontend `vitest`**: **9/9 PASS**.
- **Production Build (`tsc -b && vite build`)**: **PASS** (0 lỗi TypeScript/Vite).

---

## 7. Hạn chế còn tồn tại & Khuyến nghị

1. **Chưa có Ground Truth tuyệt đối**: GPX gốc và mạng lưới đường OSM chỉ là dữ liệu tham chiếu thực nghiệm, không dùng để kết luận RMSE tuyệt đối.
2. **Mạng lưới đường OSM cục bộ hiện phủ theo vùng quận**: Với các hành trình xuyên tỉnh/ngoại thành dài 68 km như `Hanoi_Cycling.gpx`, cần nạp gói GeoJSON toàn Hà Nội hoặc tự host **Valhalla Docker cục bộ** ở Phase 3 nếu muốn Map Matching toàn tuyến 100% offline.
3. **Khi `accuracy_m = null` (đặc trưng của file GPX tiêu chuẩn)**: Adaptive-R Kalman tự fallback về `default_r_m = 20 m`, khiến độ dịch chuyển TB (2,15 m) lớn hơn nhẹ so với Standard Kalman (`standard_r_m = 10 m`, dịch chuyển TB 1,12 m). Điều này cần được lưu ý khi cấu hình tham số cho thiết bị GPS tracker không xuất `accuracy`.
