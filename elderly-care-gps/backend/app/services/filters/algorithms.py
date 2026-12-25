"""
Phase 2 GPS Accuracy Optimization Algorithms implementing LocationFilterInterface:
1. raw              - Raw GPS (unmodified)
2. phase1_rules     - Phase 1 Accuracy + Speed Outlier Filtering
3. moving_average   - Causal Moving Average Filter in local ENU meters
4. median           - Causal Median Filter in local ENU meters
5. kalman_standard  - Standard 2D Constant-Velocity Kalman Filter (fixed R)
6. kalman_adaptive  - Adaptive-R 2D Constant-Velocity Kalman Filter (R adapts to accuracy_m)
+ Optional independent post-step: Stationary Drift Suppression
"""
from collections import deque
import math
import statistics
from typing import Deque, Dict, List, Optional, Tuple, Type

from app.adapters.base import (
    FilteredCoordinate,
    FilterInputPoint,
    FilterOutputPoint,
    FilterParams,
    LocationFilterInterface,
)
from app.services.filters.kalman_2d import AdaptiveKalmanRTSSmoother, Kalman2DFilter
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


def _is_signal_gap(dt: Optional[float], step_dist_m: float, cfg: FilterParams) -> bool:
    if dt is None:
        return False
    return (dt > cfg.gap_reset_sec) or (dt > cfg.short_gap_sec and step_dist_m > cfg.short_gap_dist_m)


class RawGPSFilter(LocationFilterInterface):
    name = "raw"
    is_causal = True

    def filter_point(
        self, latitude: float, longitude: float, accuracy_m: Optional[float], timestamp_s: float
    ) -> FilteredCoordinate:
        return FilteredCoordinate(latitude=latitude, longitude=longitude, accuracy_m=accuracy_m, is_filtered=False, filter_name=self.name)

    def filter_sequence(
        self, points: List[FilterInputPoint], params: Optional[FilterParams] = None
    ) -> List[FilterOutputPoint]:
        if not points:
            return []
        cfg = params or FilterParams()
        ordered = sorted(points, key=lambda p: ensure_utc(p.recorded_at) or p.recorded_at)
        out: List[FilterOutputPoint] = []
        prev_t = None
        prev_p = None
        seg_idx = 0

        for p in ordered:
            t_curr = ensure_utc(p.recorded_at)
            assert t_curr is not None
            dt = (t_curr - prev_t).total_seconds() if prev_t is not None else None
            step_d = (
                haversine_distance_m(prev_p.latitude, prev_p.longitude, p.latitude, p.longitude)
                if prev_p is not None
                else 0.0
            )
            if _is_signal_gap(dt, step_d, cfg):
                seg_idx += 1
            spd = (step_d / dt) if (prev_p is not None and dt is not None and dt > 0) else None

            out.append(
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
                    is_outlier=p.is_outlier,
                    was_modified=False,
                    was_dropped=False,
                    displacement_from_raw_m=0.0,
                    segment_index=seg_idx,
                    dt_sec=round(dt, 3) if dt is not None else None,
                    derived_speed_mps=round(spd, 3) if spd is not None else None,
                )
            )
            prev_t = t_curr
            prev_p = p
        return out


class Phase1RuleFilter(LocationFilterInterface):
    name = "phase1_rules"
    is_causal = True

    def filter_point(
        self, latitude: float, longitude: float, accuracy_m: Optional[float], timestamp_s: float
    ) -> FilteredCoordinate:
        return FilteredCoordinate(latitude=latitude, longitude=longitude, accuracy_m=accuracy_m, is_filtered=False, filter_name=self.name)

    def filter_sequence(
        self, points: List[FilterInputPoint], params: Optional[FilterParams] = None
    ) -> List[FilterOutputPoint]:
        if not points:
            return []
        cfg = params or FilterParams()
        ordered = sorted(points, key=lambda p: ensure_utc(p.recorded_at) or p.recorded_at)
        out: List[FilterOutputPoint] = []
        prev_t = None
        prev_valid = None
        seg_idx = 0

        for p in ordered:
            t_curr = ensure_utc(p.recorded_at)
            assert t_curr is not None
            dt = (t_curr - prev_t).total_seconds() if prev_t is not None else None
            step_d = (
                haversine_distance_m(prev_valid.latitude, prev_valid.longitude, p.latitude, p.longitude)
                if prev_valid is not None
                else 0.0
            )
            if _is_signal_gap(dt, step_d, cfg):
                seg_idx += 1
                prev_valid = None

            dropped = bool(p.is_outlier or p.quality_status == "VERY_POOR")
            spd = None
            if not dropped and prev_valid is not None and dt is not None and dt > 0:
                spd = haversine_distance_m(prev_valid.latitude, prev_valid.longitude, p.latitude, p.longitude) / dt

            out.append(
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
                    is_outlier=p.is_outlier,
                    was_modified=False,
                    was_dropped=dropped,
                    displacement_from_raw_m=0.0,
                    segment_index=seg_idx,
                    dt_sec=round(dt, 3) if dt is not None else None,
                    derived_speed_mps=round(spd, 3) if spd is not None else None,
                    note="Loại bởi luật Phase 1 (outlier hoặc VERY_POOR)" if dropped else None,
                )
            )
            prev_t = t_curr
            if not dropped:
                prev_valid = p
        return out


class CausalMovingAverageFilter(LocationFilterInterface):
    """
    Strictly causal Moving Average Filter in local ENU meters.
    Uses only past + current points (never future points). Resets window across long gaps.
    Supports optional inverse-variance weighting based on accuracy_m.
    """

    name = "moving_average"
    is_causal = True

    def __init__(self) -> None:
        self._stream_buf: Deque[Tuple[float, float, float]] = deque(maxlen=5)
        self._stream_proj: Optional[LocalENUProjector] = None

    def filter_point(
        self, latitude: float, longitude: float, accuracy_m: Optional[float], timestamp_s: float
    ) -> FilteredCoordinate:
        if self._stream_proj is None:
            self._stream_proj = LocalENUProjector(latitude, longitude)
        x, y = self._stream_proj.to_enu(latitude, longitude)
        sigma = max(3.0, accuracy_m if accuracy_m and accuracy_m > 0 else 20.0)
        self._stream_buf.append((x, y, 1.0 / (sigma * sigma)))
        w_sum = sum(item[2] for item in self._stream_buf)
        fx = sum(item[0] * item[2] for item in self._stream_buf) / w_sum
        fy = sum(item[1] * item[2] for item in self._stream_buf) / w_sum
        f_lat, f_lon = self._stream_proj.to_wgs84(fx, fy)
        return FilteredCoordinate(latitude=f_lat, longitude=f_lon, accuracy_m=accuracy_m, is_filtered=True, filter_name=self.name)

    def filter_sequence(
        self, points: List[FilterInputPoint], params: Optional[FilterParams] = None
    ) -> List[FilterOutputPoint]:
        if not points:
            return []
        cfg = params or FilterParams()
        w_size = max(1, min(15, cfg.ma_window))
        ordered = sorted(points, key=lambda p: ensure_utc(p.recorded_at) or p.recorded_at)
        proj = LocalENUProjector(ordered[0].latitude, ordered[0].longitude)

        window: Deque[Tuple[float, float, float, float]] = deque(maxlen=w_size)
        prev_t = None
        prev_out_lat: Optional[float] = None
        prev_out_lon: Optional[float] = None
        seg_idx = 0
        out: List[FilterOutputPoint] = []

        for p in ordered:
            t_curr = ensure_utc(p.recorded_at)
            assert t_curr is not None
            t_curr_s = t_curr.timestamp()
            dt = (t_curr - prev_t).total_seconds() if prev_t is not None else None

            if p.is_outlier:
                out.append(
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
                        was_dropped=True,
                        segment_index=seg_idx,
                        dt_sec=round(dt, 3) if dt is not None else None,
                        note="Bỏ qua điểm outlier",
                    )
                )
                continue

            note = None
            if dt is not None and dt > cfg.gap_reset_sec:
                seg_idx += 1
                window.clear()
                prev_out_lat = None
                prev_out_lon = None
                note = f"Reset cửa sổ MA do khoảng trống ({dt:.1f}s)"

            # Evict stale samples older than max_window_sec to prevent backward drag under irregular dt
            if cfg.max_window_sec > 0:
                while window and (t_curr_s - window[0][3]) > cfg.max_window_sec:
                    window.popleft()

            x, y = proj.to_enu(p.latitude, p.longitude)
            if cfg.ma_weighted:
                sigma = max(cfg.min_r_m, p.accuracy_m if p.accuracy_m and p.accuracy_m > 0 else cfg.default_r_m)
                weight = 1.0 / (sigma * sigma)
            else:
                weight = 1.0

            window.append((x, y, weight, t_curr_s))
            w_sum = sum(item[2] for item in window)
            fx = sum(item[0] * item[2] for item in window) / w_sum
            fy = sum(item[1] * item[2] for item in window) / w_sum

            f_lat, f_lon = proj.to_wgs84(fx, fy)
            disp = haversine_distance_m(p.latitude, p.longitude, f_lat, f_lon)
            spd = None
            if prev_out_lat is not None and prev_out_lon is not None and dt is not None and dt > 0:
                spd = haversine_distance_m(prev_out_lat, prev_out_lon, f_lat, f_lon) / dt

            out.append(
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
                    segment_index=seg_idx,
                    dt_sec=round(dt, 3) if dt is not None else None,
                    derived_speed_mps=round(spd, 3) if spd is not None else None,
                    note=note,
                )
            )
            prev_t = t_curr
            prev_out_lat = f_lat
            prev_out_lon = f_lon

        return out


class CausalMedianFilter(LocationFilterInterface):
    """
    Strictly causal Median Filter in local ENU meters.
    Robust to isolated 1-2 point spikes without corner blurring of large averages.
    """

    name = "median"
    is_causal = True

    def __init__(self) -> None:
        self._stream_buf: Deque[Tuple[float, float]] = deque(maxlen=5)
        self._stream_proj: Optional[LocalENUProjector] = None

    def filter_point(
        self, latitude: float, longitude: float, accuracy_m: Optional[float], timestamp_s: float
    ) -> FilteredCoordinate:
        if self._stream_proj is None:
            self._stream_proj = LocalENUProjector(latitude, longitude)
        x, y = self._stream_proj.to_enu(latitude, longitude)
        self._stream_buf.append((x, y))
        fx = statistics.median(item[0] for item in self._stream_buf)
        fy = statistics.median(item[1] for item in self._stream_buf)
        f_lat, f_lon = self._stream_proj.to_wgs84(fx, fy)
        return FilteredCoordinate(latitude=f_lat, longitude=f_lon, accuracy_m=accuracy_m, is_filtered=True, filter_name=self.name)

    def filter_sequence(
        self, points: List[FilterInputPoint], params: Optional[FilterParams] = None
    ) -> List[FilterOutputPoint]:
        if not points:
            return []
        cfg = params or FilterParams()
        w_size = max(1, min(15, cfg.median_window))
        ordered = sorted(points, key=lambda p: ensure_utc(p.recorded_at) or p.recorded_at)
        proj = LocalENUProjector(ordered[0].latitude, ordered[0].longitude)

        window: Deque[Tuple[float, float, float]] = deque(maxlen=w_size)
        prev_t = None
        prev_out_lat: Optional[float] = None
        prev_out_lon: Optional[float] = None
        seg_idx = 0
        out: List[FilterOutputPoint] = []

        for p in ordered:
            t_curr = ensure_utc(p.recorded_at)
            assert t_curr is not None
            t_curr_s = t_curr.timestamp()
            dt = (t_curr - prev_t).total_seconds() if prev_t is not None else None

            if p.is_outlier:
                out.append(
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
                        was_dropped=True,
                        segment_index=seg_idx,
                        dt_sec=round(dt, 3) if dt is not None else None,
                        note="Bỏ qua điểm outlier",
                    )
                )
                continue

            note = None
            if dt is not None and dt > cfg.gap_reset_sec:
                seg_idx += 1
                window.clear()
                prev_out_lat = None
                prev_out_lon = None
                note = f"Reset cửa sổ Median do khoảng trống ({dt:.1f}s)"

            # Evict stale samples older than max_window_sec
            if cfg.max_window_sec > 0:
                while window and (t_curr_s - window[0][2]) > cfg.max_window_sec:
                    window.popleft()

            x, y = proj.to_enu(p.latitude, p.longitude)
            window.append((x, y, t_curr_s))
            fx = statistics.median(item[0] for item in window)
            fy = statistics.median(item[1] for item in window)

            f_lat, f_lon = proj.to_wgs84(fx, fy)
            disp = haversine_distance_m(p.latitude, p.longitude, f_lat, f_lon)
            spd = None
            if prev_out_lat is not None and prev_out_lon is not None and dt is not None and dt > 0:
                spd = haversine_distance_m(prev_out_lat, prev_out_lon, f_lat, f_lon) / dt

            out.append(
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
                    segment_index=seg_idx,
                    dt_sec=round(dt, 3) if dt is not None else None,
                    derived_speed_mps=round(spd, 3) if spd is not None else None,
                    note=note,
                )
            )
            prev_t = t_curr
            prev_out_lat = f_lat
            prev_out_lon = f_lon

        return out


class StandardKalmanFilter(Kalman2DFilter):
    def __init__(self) -> None:
        super().__init__(adaptive=False)


class AdaptiveKalmanFilter(Kalman2DFilter):
    def __init__(self) -> None:
        super().__init__(adaptive=True)


def apply_stationary_drift_suppression(
    points: List[FilterOutputPoint],
    params: FilterParams,
) -> List[FilterOutputPoint]:
    """
    Independent optional causal post-processing step.
    When the device appears stationary (displacement from anchor <= drift_radius_m
    and reported/derived speed <= drift_speed_threshold_mps), locks output to the
    stationary anchor so GPS drift does not inflate cumulative distance.
    Never modifies raw_latitude / raw_longitude.
    """
    if not points:
        return []

    anchor_lat: Optional[float] = None
    anchor_lon: Optional[float] = None
    anchor_seg: Optional[int] = None
    out: List[FilterOutputPoint] = []

    for p in points:
        if p.was_dropped:
            out.append(p)
            continue

        if anchor_lat is None or anchor_lon is None or p.segment_index != anchor_seg:
            anchor_lat = p.latitude
            anchor_lon = p.longitude
            anchor_seg = p.segment_index
            out.append(p)
            continue

        dist_from_anchor = haversine_distance_m(anchor_lat, anchor_lon, p.latitude, p.longitude)
        low_reported_speed = p.speed_mps is not None and p.speed_mps <= params.drift_speed_threshold_mps
        low_derived_speed = p.derived_speed_mps is not None and p.derived_speed_mps <= params.drift_speed_threshold_mps

        if dist_from_anchor <= params.drift_radius_m and (low_reported_speed or low_derived_speed or p.speed_mps is None):
            new_disp = haversine_distance_m(p.raw_latitude, p.raw_longitude, anchor_lat, anchor_lon)
            out.append(
                FilterOutputPoint(
                    event_id=p.event_id,
                    recorded_at=p.recorded_at,
                    raw_latitude=p.raw_latitude,
                    raw_longitude=p.raw_longitude,
                    latitude=anchor_lat,
                    longitude=anchor_lon,
                    accuracy_m=p.accuracy_m,
                    speed_mps=p.speed_mps,
                    quality_status=p.quality_status,
                    is_outlier=p.is_outlier,
                    was_modified=True,
                    was_dropped=False,
                    displacement_from_raw_m=round(new_disp, 3),
                    segment_index=p.segment_index,
                    dt_sec=p.dt_sec,
                    derived_speed_mps=0.0,
                    note="Giữ neo chống GPS drift đứng yên",
                )
            )
        else:
            anchor_lat = p.latitude
            anchor_lon = p.longitude
            anchor_seg = p.segment_index
            out.append(p)

    return out


FILTER_REGISTRY: Dict[str, Type[LocationFilterInterface]] = {
    "raw": RawGPSFilter,
    "phase1_rules": Phase1RuleFilter,
    "moving_average": CausalMovingAverageFilter,
    "median": CausalMedianFilter,
    "kalman_standard": StandardKalmanFilter,
    "kalman_adaptive": AdaptiveKalmanFilter,
    "kalman_rts_smoother": AdaptiveKalmanRTSSmoother,
}
