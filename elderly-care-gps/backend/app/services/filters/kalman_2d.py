"""
2D Constant-Velocity Kalman Filter & RTS Smoother in local ENU meters.
- State vector: x = [px, py, vx, vy]^T
- Uses actual variable delta_t between consecutive timestamps.
- Numerically stable Joseph-form covariance update: P = (I - K H) P (I - K H)^T + K R K^T.
- Adaptive-R mode upgrades:
  1. Innovation Gating (Mahalanobis distance chi-squared 99% gate, d^2 > 9.21):
     smoothly inflates R on sudden multipath jumps instead of letting outliers yank the track.
  2. Velocity Measurement Update ([vx, vy] from speed_mps + heading_deg when available & reliable):
     improves turn responsiveness and reduces heading lag.
- Rauch-Tung-Striebel (RTS) Smoother (`kalman_rts_smoother`, non-causal):
  runs a backward smoothing pass over each continuous segment for History & Analysis Lab,
  eliminating forward-filter corner lag while never modifying raw GPS records.
"""
import math
from typing import List, Optional, Tuple

from app.adapters.base import (
    FilteredCoordinate,
    FilterInputPoint,
    FilterOutputPoint,
    FilterParams,
    LocationFilterInterface,
)
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

Mat4 = List[List[float]]
Vec4 = List[float]

# 99% chi-squared threshold for 2 degrees of freedom (position innovation gating)
CHI2_2DOF_99 = 9.21


def _mat4_mul(A: Mat4, B: Mat4) -> Mat4:
    return [
        [sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)]
        for i in range(4)
    ]


def _mat4_transpose(A: Mat4) -> Mat4:
    return [[A[j][i] for j in range(4)] for i in range(4)]


def _mat4_add(A: Mat4, B: Mat4) -> Mat4:
    return [[A[i][j] + B[i][j] for j in range(4)] for i in range(4)]


def _mat4_vec(A: Mat4, v: Vec4) -> Vec4:
    return [sum(A[i][k] * v[k] for k in range(4)) for i in range(4)]


def _mat4_inv(M: Mat4) -> Optional[Mat4]:
    """Invert a 4x4 matrix via Gauss-Jordan elimination with partial pivoting."""
    aug = [
        [M[i][j] for j in range(4)] + [1.0 if i == j else 0.0 for j in range(4)]
        for i in range(4)
    ]
    for col in range(4):
        pivot_row = max(range(col, 4), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot_row][col]) < 1e-10:
            return None
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        piv = aug[col][col]
        for j in range(8):
            aug[col][j] /= piv
        for r in range(4):
            if r == col:
                continue
            factor = aug[r][col]
            if factor != 0.0:
                for j in range(8):
                    aug[r][j] -= factor * aug[col][j]
    return [row[4:] for row in aug]


def _enforce_psd_symmetry(P: Mat4, min_diag: float = 1e-4) -> Mat4:
    """Enforce exact symmetry and positive diagonal entries for numerical stability."""
    sym = [[0.5 * (P[i][j] + P[j][i]) for j in range(4)] for i in range(4)]
    for i in range(4):
        if not math.isfinite(sym[i][i]) or sym[i][i] < min_diag:
            sym[i][i] = min_diag
        for j in range(4):
            if not math.isfinite(sym[i][j]):
                sym[i][j] = 0.0
    return sym


def is_covariance_valid(P: Mat4) -> bool:
    """Check symmetry, finiteness, and positive diagonal elements (numerical stability check)."""
    for i in range(4):
        if not math.isfinite(P[i][i]) or P[i][i] <= 0.0:
            return False
        for j in range(4):
            if not math.isfinite(P[i][j]) or abs(P[i][j] - P[j][i]) > 1e-6:
                return False
    return True


class Kalman2DFilter(LocationFilterInterface):
    """
    2D Constant-Velocity Kalman Filter operating in local ENU meters.
    - adaptive=False -> Standard 2D Kalman Filter (fixed R = diag(standard_r_m^2, standard_r_m^2)).
    - adaptive=True  -> Adaptive-R 2D Kalman Filter with Innovation Gating & optional Velocity Update.
    """

    is_causal: bool = True

    def __init__(self, adaptive: bool = False):
        self.adaptive = adaptive
        self.name = "kalman_adaptive" if adaptive else "kalman_standard"
        self.last_P: Optional[Mat4] = None
        self.last_state: Optional[Vec4] = None
        self._stream_projector: Optional[LocalENUProjector] = None
        self._stream_last_ts: Optional[float] = None

    def _measurement_sigma(self, accuracy_m: Optional[float], params: FilterParams) -> float:
        if not self.adaptive:
            return max(params.min_r_m, params.standard_r_m)
        if accuracy_m is None or not math.isfinite(accuracy_m) or accuracy_m <= 0:
            return params.default_r_m
        scaled = accuracy_m * params.adaptive_r_scale
        return min(params.max_r_m, max(params.min_r_m, scaled))

    def _init_state(self, x: float, y: float, r_sigma: float) -> Tuple[Vec4, Mat4]:
        state: Vec4 = [x, y, 0.0, 0.0]
        r_var = r_sigma * r_sigma
        P: Mat4 = [
            [r_var, 0.0, 0.0, 0.0],
            [0.0, r_var, 0.0, 0.0],
            [0.0, 0.0, 4.0, 0.0],  # initial velocity variance (2 m/s)^2
            [0.0, 0.0, 0.0, 4.0],
        ]
        return state, P

    def _predict(self, state: Vec4, P: Mat4, dt: float, sigma_a: float) -> Tuple[Vec4, Mat4, Mat4]:
        dt_eff = max(0.0, dt)
        F: Mat4 = [
            [1.0, 0.0, dt_eff, 0.0],
            [0.0, 1.0, 0.0, dt_eff],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
        q = sigma_a * sigma_a
        dt2 = dt_eff * dt_eff
        dt3 = dt2 * dt_eff
        dt4 = dt3 * dt_eff
        Q: Mat4 = [
            [0.25 * dt4 * q, 0.0, 0.5 * dt3 * q, 0.0],
            [0.0, 0.25 * dt4 * q, 0.0, 0.5 * dt3 * q],
            [0.5 * dt3 * q, 0.0, dt2 * q, 0.0],
            [0.0, 0.5 * dt3 * q, 0.0, dt2 * q],
        ]
        x_pred = _mat4_vec(F, state)
        P_pred = _enforce_psd_symmetry(_mat4_add(_mat4_mul(_mat4_mul(F, P), _mat4_transpose(F)), Q))
        return x_pred, P_pred, F

    def _position_update(
        self,
        x_pred: Vec4,
        P_pred: Mat4,
        z_x: float,
        z_y: float,
        sigma_r: float,
    ) -> Tuple[Vec4, Mat4, bool]:
        r_var = sigma_r * sigma_r
        y0 = z_x - x_pred[0]
        y1 = z_y - x_pred[1]

        s00 = P_pred[0][0] + r_var
        s01 = P_pred[0][1]
        s10 = P_pred[1][0]
        s11 = P_pred[1][1] + r_var
        det = s00 * s11 - s01 * s10
        if abs(det) < 1e-12:
            return x_pred, P_pred, False

        inv_s00 = s11 / det
        inv_s01 = -s01 / det
        inv_s10 = -s10 / det
        inv_s11 = s00 / det

        # Innovation Gating (Mahalanobis distance) in Adaptive mode to dampen multipath jumps
        gated = False
        if self.adaptive:
            mahal2 = y0 * (inv_s00 * y0 + inv_s01 * y1) + y1 * (inv_s10 * y0 + inv_s11 * y1)
            if math.isfinite(mahal2) and mahal2 > CHI2_2DOF_99:
                gated = True
                ratio = mahal2 / CHI2_2DOF_99
                scale_factor = min(400.0, ratio * ratio)
                r_var = r_var * scale_factor
                s00 = P_pred[0][0] + r_var
                s11 = P_pred[1][1] + r_var
                det = s00 * s11 - s01 * s10
                if abs(det) < 1e-12:
                    return x_pred, P_pred, True
                inv_s00 = s11 / det
                inv_s01 = -s01 / det
                inv_s10 = -s10 / det
                inv_s11 = s00 / det

        K = [[0.0, 0.0] for _ in range(4)]
        for i in range(4):
            p_i0 = P_pred[i][0]
            p_i1 = P_pred[i][1]
            K[i][0] = p_i0 * inv_s00 + p_i1 * inv_s10
            K[i][1] = p_i0 * inv_s01 + p_i1 * inv_s11

        x_upd: Vec4 = [x_pred[i] + K[i][0] * y0 + K[i][1] * y1 for i in range(4)]

        I_KH: Mat4 = [
            [1.0 - K[0][0], -K[0][1], 0.0, 0.0],
            [-K[1][0], 1.0 - K[1][1], 0.0, 0.0],
            [-K[2][0], -K[2][1], 1.0, 0.0],
            [-K[3][0], -K[3][1], 0.0, 1.0],
        ]
        term1 = _mat4_mul(_mat4_mul(I_KH, P_pred), _mat4_transpose(I_KH))
        KRKt: Mat4 = [
            [r_var * (K[i][0] * K[j][0] + K[i][1] * K[j][1]) for j in range(4)]
            for i in range(4)
        ]
        P_upd = _enforce_psd_symmetry(_mat4_add(term1, KRKt))
        return x_upd, P_upd, gated

    def _velocity_update(
        self,
        state: Vec4,
        P: Mat4,
        speed_mps: float,
        heading_deg: float,
    ) -> Tuple[Vec4, Mat4]:
        """Fuse reliable device speed + compass heading into [vx, vy] (ENU: 0 deg = North/+Y, 90 deg = East/+X)."""
        rad = math.radians(heading_deg)
        vx_meas = speed_mps * math.sin(rad)
        vy_meas = speed_mps * math.cos(rad)
        sigma_v = max(1.0, 0.25 * speed_mps)
        r_v = sigma_v * sigma_v

        y0 = vx_meas - state[2]
        y1 = vy_meas - state[3]
        s00 = P[2][2] + r_v
        s01 = P[2][3]
        s10 = P[3][2]
        s11 = P[3][3] + r_v
        det = s00 * s11 - s01 * s10
        if abs(det) < 1e-12:
            return state, P

        inv_s00 = s11 / det
        inv_s01 = -s01 / det
        inv_s10 = -s10 / det
        inv_s11 = s00 / det

        K = [[0.0, 0.0] for _ in range(4)]
        for i in range(4):
            p_i2 = P[i][2]
            p_i3 = P[i][3]
            K[i][0] = p_i2 * inv_s00 + p_i3 * inv_s10
            K[i][1] = p_i2 * inv_s01 + p_i3 * inv_s11

        x_upd: Vec4 = [state[i] + K[i][0] * y0 + K[i][1] * y1 for i in range(4)]
        I_KH: Mat4 = [
            [1.0, 0.0, -K[0][0], -K[0][1]],
            [0.0, 1.0, -K[1][0], -K[1][1]],
            [0.0, 0.0, 1.0 - K[2][0], -K[2][1]],
            [0.0, 0.0, -K[3][0], 1.0 - K[3][1]],
        ]
        term1 = _mat4_mul(_mat4_mul(I_KH, P), _mat4_transpose(I_KH))
        KRKt: Mat4 = [
            [r_v * (K[i][0] * K[j][0] + K[i][1] * K[j][1]) for j in range(4)]
            for i in range(4)
        ]
        P_upd = _enforce_psd_symmetry(_mat4_add(term1, KRKt))
        return x_upd, P_upd

    def _step(
        self,
        state: Vec4,
        P: Mat4,
        z_x: float,
        z_y: float,
        dt: float,
        sigma_a: float,
        sigma_r: float,
    ) -> Tuple[Vec4, Mat4]:
        x_pred, P_pred, _F = self._predict(state, P, dt, sigma_a)
        x_upd, P_upd, _gated = self._position_update(x_pred, P_pred, z_x, z_y, sigma_r)
        return x_upd, P_upd

    def filter_point(
        self,
        latitude: float,
        longitude: float,
        accuracy_m: Optional[float],
        timestamp_s: float,
    ) -> FilteredCoordinate:
        params = FilterParams()
        if self._stream_projector is None:
            self._stream_projector = LocalENUProjector(latitude, longitude)
        x, y = self._stream_projector.to_enu(latitude, longitude)
        sigma_r = self._measurement_sigma(accuracy_m, params)

        if (
            self.last_state is None
            or self.last_P is None
            or self._stream_last_ts is None
            or (timestamp_s - self._stream_last_ts) > params.gap_reset_sec
            or (timestamp_s - self._stream_last_ts) < 0
        ):
            self.last_state, self.last_P = self._init_state(x, y, sigma_r)
        else:
            dt = timestamp_s - self._stream_last_ts
            self.last_state, self.last_P = self._step(
                self.last_state, self.last_P, x, y, dt, params.process_noise_a, sigma_r
            )
        self._stream_last_ts = timestamp_s
        f_lat, f_lon = self._stream_projector.to_wgs84(self.last_state[0], self.last_state[1])
        return FilteredCoordinate(
            latitude=f_lat,
            longitude=f_lon,
            accuracy_m=accuracy_m,
            is_filtered=True,
            filter_name=self.name,
        )

    def _run_forward_with_trace(
        self,
        points: List[FilterInputPoint],
        cfg: FilterParams,
    ) -> Tuple[
        List[FilterOutputPoint],
        LocalENUProjector,
        List[Tuple[int, int, Vec4, Mat4, Optional[Vec4], Optional[Mat4], Optional[Mat4]]],
    ]:
        """Runs forward Kalman pass and also returns per-point trace for optional RTS backward smoothing."""
        ordered = sorted(
            points,
            key=lambda p: ensure_utc(p.recorded_at) or p.recorded_at,
        )
        proj = LocalENUProjector(ordered[0].latitude, ordered[0].longitude)

        state: Optional[Vec4] = None
        P: Optional[Mat4] = None
        prev_time = None
        prev_raw_lat: Optional[float] = None
        prev_raw_lon: Optional[float] = None
        prev_out_lat: Optional[float] = None
        prev_out_lon: Optional[float] = None
        segment_idx = 0
        results: List[FilterOutputPoint] = []
        # trace items: (result_idx, segment_idx, x_filt, P_filt, x_pred, P_pred, F)
        trace: List[Tuple[int, int, Vec4, Mat4, Optional[Vec4], Optional[Mat4], Optional[Mat4]]] = []

        for p in ordered:
            t_curr = ensure_utc(p.recorded_at)
            assert t_curr is not None
            dt = (t_curr - prev_time).total_seconds() if prev_time is not None else None
            raw_step_d = (
                haversine_distance_m(prev_raw_lat, prev_raw_lon, p.latitude, p.longitude)
                if (prev_raw_lat is not None and prev_raw_lon is not None)
                else 0.0
            )
            is_gap = dt is not None and (
                dt > cfg.gap_reset_sec
                or (dt > cfg.short_gap_sec and raw_step_d > cfg.short_gap_dist_m)
            )

            if p.is_outlier:
                results.append(
                    FilterOutputPoint(
                        event_id=p.event_id,
                        recorded_at=t_curr,
                        raw_latitude=p.latitude,
                        raw_longitude=p.longitude,
                        latitude=p.latitude,
                        longitude=p.longitude,
                        accuracy_m=p.accuracy_m,
                        speed_mps=p.speed_mps,
                        quality_status=p.quality_status,
                        is_outlier=True,
                        was_modified=False,
                        was_dropped=True,
                        displacement_from_raw_m=0.0,
                        segment_index=segment_idx,
                        dt_sec=dt,
                        note="Bỏ qua điểm outlier đã gắn cờ ở Phase 1",
                    )
                )
                continue

            x_meas, y_meas = proj.to_enu(p.latitude, p.longitude)
            sigma_r = self._measurement_sigma(p.accuracy_m, cfg)
            notes: List[str] = []
            x_pred_rec: Optional[Vec4] = None
            P_pred_rec: Optional[Mat4] = None
            F_rec: Optional[Mat4] = None

            if state is None or P is None:
                state, P = self._init_state(x_meas, y_meas, sigma_r)
                notes.append("Khởi tạo trạng thái Kalman")
            elif is_gap:
                segment_idx += 1
                state, P = self._init_state(x_meas, y_meas, sigma_r)
                prev_out_lat = None
                prev_out_lon = None
                notes.append(f"Reset trạng thái do khoảng mất tín hiệu ({dt:.1f}s, {raw_step_d:.0f}m)")
            else:
                dt_safe = max(0.0, dt or 0.0)
                x_pred_rec, P_pred_rec, F_rec = self._predict(state, P, dt_safe, cfg.process_noise_a)
                state, P, gated = self._position_update(x_pred_rec, P_pred_rec, x_meas, y_meas, sigma_r)
                if dt == 0.0:
                    notes.append("Trùng timestamp (dt=0), hợp nhất đo không tịnh tiến thời gian")
                if gated:
                    notes.append("Innovation gating (giảm trọng số điểm nhảy multipath)")

            # Optional Velocity Update when reliable speed + heading are provided by device
            if (
                self.adaptive
                and p.speed_mps is not None
                and p.heading_deg is not None
                and math.isfinite(p.speed_mps)
                and math.isfinite(p.heading_deg)
                and 0.5 <= p.speed_mps <= 45.0
                and 0.0 <= p.heading_deg <= 360.0
                and (p.accuracy_m is None or p.accuracy_m <= 25.0)
            ):
                state, P = self._velocity_update(state, P, p.speed_mps, p.heading_deg)
                notes.append("Hợp nhất vận tốc/hướng [vx, vy]")

            self.last_state = state
            self.last_P = P

            f_lat, f_lon = proj.to_wgs84(state[0], state[1])
            disp = haversine_distance_m(p.latitude, p.longitude, f_lat, f_lon)

            derived_spd = None
            if prev_out_lat is not None and prev_out_lon is not None and dt is not None and dt > 0:
                derived_spd = haversine_distance_m(prev_out_lat, prev_out_lon, f_lat, f_lon) / dt

            res_idx = len(results)
            results.append(
                FilterOutputPoint(
                    event_id=p.event_id,
                    recorded_at=t_curr,
                    raw_latitude=p.latitude,
                    raw_longitude=p.longitude,
                    latitude=f_lat,
                    longitude=f_lon,
                    accuracy_m=p.accuracy_m,
                    speed_mps=p.speed_mps,
                    quality_status=p.quality_status,
                    is_outlier=False,
                    was_modified=disp > 1e-4,
                    was_dropped=False,
                    displacement_from_raw_m=round(disp, 3),
                    segment_index=segment_idx,
                    dt_sec=round(dt, 3) if dt is not None else None,
                    derived_speed_mps=round(derived_spd, 3) if derived_spd is not None else None,
                    note=" | ".join(notes) if notes else None,
                )
            )
            trace.append((res_idx, segment_idx, list(state), [row[:] for row in P], x_pred_rec, P_pred_rec, F_rec))
            prev_time = t_curr
            prev_raw_lat = p.latitude
            prev_raw_lon = p.longitude
            prev_out_lat = f_lat
            prev_out_lon = f_lon

        return results, proj, trace

    def filter_sequence(
        self,
        points: List[FilterInputPoint],
        params: Optional[FilterParams] = None,
    ) -> List[FilterOutputPoint]:
        if not points:
            return []
        cfg = params or FilterParams()
        results, _proj, _trace = self._run_forward_with_trace(points, cfg)
        return results


class AdaptiveKalmanRTSSmoother(Kalman2DFilter):
    """
    Rauch-Tung-Striebel (RTS) Fixed-Interval Smoother built on Adaptive-R 2D Kalman Filter.
    - Non-causal (is_causal = False): uses past + future samples within each continuous segment.
    - Designed specifically for History (/history) and GPS Analysis Lab (/analysis) to eliminate
      forward-filter lag and corner-cutting on turns while preserving raw GPS data.
    """

    is_causal: bool = False

    def __init__(self):
        super().__init__(adaptive=True)
        self.name = "kalman_rts_smoother"

    def filter_sequence(
        self,
        points: List[FilterInputPoint],
        params: Optional[FilterParams] = None,
    ) -> List[FilterOutputPoint]:
        if not points:
            return []
        cfg = params or FilterParams()
        results, proj, trace = self._run_forward_with_trace(points, cfg)
        if len(trace) < 2:
            return results

        # Group trace indices by continuous segment_index (never smooth across signal gaps!)
        segments: List[List[int]] = []
        curr_seg: List[int] = [0]
        for k in range(1, len(trace)):
            if trace[k][1] == trace[k - 1][1]:
                curr_seg.append(k)
            else:
                segments.append(curr_seg)
                curr_seg = [k]
        segments.append(curr_seg)

        # Exact RTS backward pass per segment
        for seg in segments:
            if len(seg) < 2:
                continue
            n = len(seg)
            x_smooth: List[Vec4] = [trace[idx][2] for idx in seg]
            P_smooth: List[Mat4] = [trace[idx][3] for idx in seg]

            for j in range(n - 2, -1, -1):
                _ri_k, _si_k, x_filt_k, P_filt_k, _, _, _ = trace[seg[j]]
                _ri_next, _si_next, _, _, x_pred_next, P_pred_next, F_next = trace[seg[j + 1]]
                if x_pred_next is None or P_pred_next is None or F_next is None:
                    continue
                P_pred_inv = _mat4_inv(P_pred_next)
                if P_pred_inv is None:
                    continue
                # Smoother gain C_k = P_{k|k} * F_{k+1}^T * P_{k+1|k}^{-1}
                C_k = _mat4_mul(_mat4_mul(P_filt_k, _mat4_transpose(F_next)), P_pred_inv)
                diff_x: Vec4 = [x_smooth[j + 1][m] - x_pred_next[m] for m in range(4)]
                corr = _mat4_vec(C_k, diff_x)
                x_smooth[j] = [x_filt_k[m] + corr[m] for m in range(4)]
                diff_P: Mat4 = [
                    [P_smooth[j + 1][r][c] - P_pred_next[r][c] for c in range(4)]
                    for r in range(4)
                ]
                P_smooth[j] = _enforce_psd_symmetry(
                    _mat4_add(P_filt_k, _mat4_mul(_mat4_mul(C_k, diff_P), _mat4_transpose(C_k)))
                )

            # Write smoothed WGS84 coordinates back into results
            for j, trace_idx in enumerate(seg):
                res_idx = trace[trace_idx][0]
                orig = results[res_idx]
                s_lat, s_lon = proj.to_wgs84(x_smooth[j][0], x_smooth[j][1])
                disp = haversine_distance_m(orig.raw_latitude, orig.raw_longitude, s_lat, s_lon)
                results[res_idx] = FilterOutputPoint(
                    **{
                        **orig.__dict__,
                        "latitude": s_lat,
                        "longitude": s_lon,
                        "was_modified": disp > 1e-4,
                        "displacement_from_raw_m": round(disp, 3),
                        "note": (f"{orig.note} | " if orig.note else "") + "RTS Backward Smoother (0-lag)",
                    }
                )

        return results
