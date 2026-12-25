import math
import statistics
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.adapters.base import FilterInputPoint, FilterOutputPoint, FilterParams
from app.models import Device, LocationRecord
from app.repositories.location_repository import LocationRepository
from app.schemas.analysis import (
    AlgorithmKey,
    AlgorithmMetricsResponse,
    AlgorithmResultResponse,
    AnalysisCompareRequest,
    AnalysisCompareResponse,
    AnalysisPointResponse,
    DataGapResponse,
)
from app.services.filters.algorithms import (
    FILTER_REGISTRY,
    AdaptiveKalmanFilter,
    RawGPSFilter,
    apply_stationary_drift_suppression,
)
from app.services.map_matching.hmm_matcher import (
    LocalRoadGraph,
    apply_local_hmm_map_matching,
)
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

ALGORITHM_LABELS: Dict[str, str] = {
    "raw": "Raw GPS (Gốc)",
    "phase1_rules": "Phase 1 (Accuracy + Speed)",
    "moving_average": "Moving Average (Causal ENU)",
    "median": "Median Filter (Causal ENU)",
    "kalman_standard": "Standard 2D Kalman (Fixed R)",
    "kalman_adaptive": "Adaptive-R 2D Kalman (Gating + Velocity)",
    "kalman_adaptive_drift": "Adaptive-R Kalman + DriftGuard",
    "kalman_rts_smoother": "Adaptive-R Kalman + RTS Smoother (0-lag)",
    "map_matching": "Local HMM Map Matching",
    "kalman_adaptive_map_matching": "Adaptive-R Kalman + Map Matching",
    "kalman_adaptive_drift_map_matching": "Adaptive-R Kalman + DriftGuard + Map Matching",
}

IRREGULAR_DT_NOTES: Dict[str, str] = {
    "raw": "Giữ nguyên toàn bộ điểm theo timestamp gốc, tách đoạn theo gap.",
    "phase1_rules": "Chỉ loại outlier/VERY_POOR và tách đoạn theo gap.",
    "moving_average": "Cửa sổ giới hạn thời gian (max_window_sec), tự reset khi gặp gap.",
    "median": "Cửa sổ trung vị giới hạn thời gian (max_window_sec), tự reset khi gặp gap.",
    "kalman_standard": "Cập nhật F(dt), Q(dt) theo dt thực tế, tự reset trạng thái khi gặp gap.",
    "kalman_adaptive": "Cập nhật F(dt), Q(dt) theo dt thực tế, thích nghi R theo accuracy_m, Mahalanobis gating và tích hợp vận tốc [vx, vy].",
    "kalman_adaptive_drift": "Adaptive-R 2D Kalman kết hợp khóa neo chống GPS drift đứng yên.",
    "kalman_rts_smoother": "Làm mượt hai chiều Rauch-Tung-Striebel (non-causal 0-lag) theo từng đoạn liên tục; dùng cho phân tích & xem lại lịch sử.",
    "map_matching": "HMM Viterbi cục bộ trên hệ ENU (không ép điểm ngoài đường / sai số lớn).",
    "kalman_adaptive_map_matching": "Adaptive-R Kalman làm mượt trước khi khớp HMM cục bộ theo từng đoạn.",
    "kalman_adaptive_drift_map_matching": "Adaptive-R Kalman + DriftGuard + HMM cục bộ (tự fallback nếu tin cậy thấp).",
}


def _percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    xs = sorted(values)
    k = (len(xs) - 1) * (p / 100.0)
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return round(xs[int(k)], 3)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


def _detect_stationary_runs(raw_points: List[FilterInputPoint]) -> List[List[int]]:
    runs: List[List[int]] = []
    curr: List[int] = []
    for idx, p in enumerate(raw_points):
        is_stat = False
        if p.speed_mps is not None and p.speed_mps <= 0.3:
            is_stat = True
        elif idx > 0:
            prev = raw_points[idx - 1]
            dt = (ensure_utc(p.recorded_at) - ensure_utc(prev.recorded_at)).total_seconds()  # type: ignore[operator]
            d = haversine_distance_m(prev.latitude, prev.longitude, p.latitude, p.longitude)
            if dt >= 2.0 and d < 5.0:
                is_stat = True
        if is_stat:
            curr.append(idx)
        else:
            if len(curr) >= 3:
                runs.append(curr)
            curr = []
    if len(curr) >= 3:
        runs.append(curr)
    return runs


def _compute_mean_turn_angle_deg(points: List[FilterOutputPoint]) -> Optional[float]:
    retained = [p for p in points if not p.was_dropped]
    if len(retained) < 3:
        return None
    proj = LocalENUProjector(retained[0].latitude, retained[0].longitude)
    angles: List[float] = []
    for i in range(1, len(retained) - 1):
        p0, p1, p2 = retained[i - 1], retained[i], retained[i + 1]
        if p0.segment_index != p1.segment_index or p1.segment_index != p2.segment_index:
            continue
        x0, y0 = proj.to_enu(p0.latitude, p0.longitude)
        x1, y1 = proj.to_enu(p1.latitude, p1.longitude)
        x2, y2 = proj.to_enu(p2.latitude, p2.longitude)
        v1x, v1y = x1 - x0, y1 - y0
        v2x, v2y = x2 - x1, y2 - y1
        n1 = math.hypot(v1x, v1y)
        n2 = math.hypot(v2x, v2y)
        if n1 < 1.0 or n2 < 1.0:
            continue
        cos_a = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
        angles.append(math.degrees(math.acos(cos_a)))
    return round(statistics.mean(angles), 2) if angles else None


def _compute_metrics(
    algo: AlgorithmKey,
    points: List[FilterOutputPoint],
    stationary_runs: List[List[int]],
    params: FilterParams,
    elapsed_ms: float,
    map_match_confidence: Optional[float] = None,
    map_match_status: Optional[str] = None,
    matched_route_distance_m: Optional[float] = None,
) -> AlgorithmMetricsResponse:
    retained = [p for p in points if not p.was_dropped]
    total_dist = 0.0
    unobserved_gap_dist = 0.0
    for i in range(1, len(retained)):
        step_d = haversine_distance_m(
            retained[i - 1].latitude,
            retained[i - 1].longitude,
            retained[i].latitude,
            retained[i].longitude,
        )
        if retained[i].segment_index == retained[i - 1].segment_index:
            total_dist += step_d
        else:
            unobserved_gap_dist += step_d

    # Stationary drift metrics evaluated on the SAME stationary windows detected on Raw GPS
    stat_dist = 0.0
    stat_max_r = 0.0
    for run in stationary_runs:
        sub = [points[i] for i in run if i < len(points) and not points[i].was_dropped]
        if len(sub) < 2:
            continue
        c_lat = statistics.mean(p.latitude for p in sub)
        c_lon = statistics.mean(p.longitude for p in sub)
        radii = [haversine_distance_m(c_lat, c_lon, p.latitude, p.longitude) for p in sub]
        if radii:
            stat_max_r = max(stat_max_r, max(radii))
        for j in range(1, len(sub)):
            if sub[j].segment_index == sub[j - 1].segment_index:
                stat_dist += haversine_distance_m(
                    sub[j - 1].latitude, sub[j - 1].longitude, sub[j].latitude, sub[j].longitude
                )

    disps = [p.displacement_from_raw_m for p in retained]
    mean_disp = round(statistics.mean(disps), 3) if disps else 0.0
    max_disp = round(max(disps), 3) if disps else 0.0
    p95_disp = _percentile(disps, 95)

    lag_map: Dict[str, float] = {
        "raw": 0.0,
        "phase1_rules": 0.0,
        "moving_average": round((params.ma_window - 1) / 2.0, 2),
        "median": round((params.median_window - 1) / 2.0, 2),
        "kalman_standard": 0.0,
        "kalman_adaptive": 0.0,
        "kalman_adaptive_drift": 0.0,
        "kalman_rts_smoother": 0.0,
        "map_matching": 0.0,
        "kalman_adaptive_map_matching": 0.0,
        "kalman_adaptive_drift_map_matching": 0.0,
    }

    return AlgorithmMetricsResponse(
        algorithm=algo,
        label=ALGORITHM_LABELS[algo],
        is_causal=(algo != "kalman_rts_smoother"),
        stationary_drift_suppression=(
            (params.stationary_drift_suppression and algo != "raw")
            or algo in ("kalman_adaptive_drift", "kalman_adaptive_drift_map_matching")
        ),
        total_distance_m=round(total_dist, 2),
        unobserved_gap_distance_m=round(unobserved_gap_dist, 2),
        stationary_drift_distance_m=round(stat_dist, 2),
        stationary_max_radius_m=round(stat_max_r, 2),
        mean_displacement_from_raw_m=mean_disp,
        max_displacement_from_raw_m=max_disp,
        p95_displacement_from_raw_m=p95_disp,
        mean_turn_angle_deg=_compute_mean_turn_angle_deg(points),
        points_total=len(points),
        points_retained=len(retained),
        points_modified=sum(1 for p in retained if p.was_modified),
        points_dropped=sum(1 for p in points if p.was_dropped),
        processing_time_ms=round(elapsed_ms, 3),
        algorithmic_lag_samples=lag_map[algo],
        irregular_dt_note=IRREGULAR_DT_NOTES[algo],
        map_match_confidence=map_match_confidence,
        map_match_status=map_match_status,
        matched_route_distance_m=matched_route_distance_m,
    )


def _group_segments(points: List[FilterOutputPoint]) -> List[List[str]]:
    segs: Dict[int, List[str]] = {}
    for p in points:
        if p.was_dropped:
            continue
        segs.setdefault(p.segment_index, []).append(p.event_id)
    return [segs[k] for k in sorted(segs.keys())]


class AnalysisService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = LocationRepository(db)

    def compare_algorithms(
        self,
        device: Device,
        req: AnalysisCompareRequest,
    ) -> AnalysisCompareResponse:
        records: List[LocationRecord] = self.repo.query_all_in_range(
            device_id=device.id,
            start_time=ensure_utc(req.from_time),
            end_time=ensure_utc(req.to_time),
        )

        raw_inputs = [
            FilterInputPoint(
                event_id=r.event_id,
                latitude=r.latitude,
                longitude=r.longitude,
                recorded_at=ensure_utc(r.recorded_at) or r.recorded_at,
                accuracy_m=r.accuracy_m,
                speed_mps=r.speed_mps,
                heading_deg=r.heading_deg,
                quality_status=r.quality_status,
                is_outlier=r.is_outlier,
            )
            for r in records
        ]

        return self.compare_raw_inputs(
            raw_inputs=raw_inputs,
            device_id=device.id,
            device_name=device.device_name,
            is_simulated=device.is_simulated,
            algorithms=req.algorithms,
            params=FilterParams(**req.params.model_dump()),
        )

    @staticmethod
    def compare_raw_inputs(
        raw_inputs: List[FilterInputPoint],
        device_id: str,
        device_name: str,
        is_simulated: bool,
        algorithms: List[AlgorithmKey],
        params: FilterParams,
    ) -> AnalysisCompareResponse:
        # Detect data gaps (> 30s) and stationary windows on Raw GPS
        data_gaps: List[DataGapResponse] = []
        for i in range(1, len(raw_inputs)):
            p0, p1 = raw_inputs[i - 1], raw_inputs[i]
            dt = (p1.recorded_at - p0.recorded_at).total_seconds()
            step_d = haversine_distance_m(p0.latitude, p0.longitude, p1.latitude, p1.longitude)
            if dt > 30.0:
                triggered = (dt > params.gap_reset_sec) or (
                    dt > params.short_gap_sec and step_d > params.short_gap_dist_m
                )
                data_gaps.append(
                    DataGapResponse(
                        from_event_id=p0.event_id,
                        to_event_id=p1.event_id,
                        from_lat=p0.latitude,
                        from_lon=p0.longitude,
                        to_lat=p1.latitude,
                        to_lon=p1.longitude,
                        gap_seconds=round(dt, 2),
                        triggered_reset=triggered,
                    )
                )

        stationary_runs = _detect_stationary_runs(raw_inputs)
        local_road_graph = LocalRoadGraph.load_default_local()

        # Always preserve requested algorithm order; deduplicate while keeping order
        algo_list: List[AlgorithmKey] = list(dict.fromkeys(algorithms))
        results: Dict[str, AlgorithmResultResponse] = {}

        for algo in algo_list:
            t_start = time.perf_counter()
            mm_conf: Optional[float] = None
            mm_status: Optional[str] = None
            mm_polylines: List[List[tuple[float, float]]] = []
            mm_route_dist: Optional[float] = None

            if algo == "kalman_adaptive_drift":
                out_points = AdaptiveKalmanFilter().filter_sequence(raw_inputs, params)
                out_points = apply_stationary_drift_suppression(out_points, params)
            elif algo == "map_matching":
                base_pts = RawGPSFilter().filter_sequence(raw_inputs, params)
                mm = apply_local_hmm_map_matching(base_pts, params, local_road_graph)
                out_points, mm_conf, mm_status = mm.points, mm.mean_confidence, mm.status_note
                mm_polylines, mm_route_dist = mm.matched_route_polylines, mm.matched_route_distance_m
            elif algo == "kalman_adaptive_map_matching":
                base_pts = AdaptiveKalmanFilter().filter_sequence(raw_inputs, params)
                mm = apply_local_hmm_map_matching(base_pts, params, local_road_graph)
                out_points, mm_conf, mm_status = mm.points, mm.mean_confidence, mm.status_note
                mm_polylines, mm_route_dist = mm.matched_route_polylines, mm.matched_route_distance_m
            elif algo == "kalman_adaptive_drift_map_matching":
                base_pts = AdaptiveKalmanFilter().filter_sequence(raw_inputs, params)
                base_pts = apply_stationary_drift_suppression(base_pts, params)
                mm = apply_local_hmm_map_matching(base_pts, params, local_road_graph)
                out_points, mm_conf, mm_status = mm.points, mm.mean_confidence, mm.status_note
                mm_polylines, mm_route_dist = mm.matched_route_polylines, mm.matched_route_distance_m
            else:
                filter_cls = FILTER_REGISTRY[algo]
                out_points = filter_cls().filter_sequence(raw_inputs, params)
                if params.stationary_drift_suppression and algo != "raw":
                    out_points = apply_stationary_drift_suppression(out_points, params)

            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            metrics = _compute_metrics(
                algo,
                out_points,
                stationary_runs,
                params,
                elapsed_ms,
                mm_conf,
                mm_status,
                mm_route_dist,
            )
            results[algo] = AlgorithmResultResponse(
                algorithm=algo,
                label=ALGORITHM_LABELS[algo],
                metrics=metrics,
                points=[
                    AnalysisPointResponse(
                        event_id=p.event_id,
                        recorded_at=p.recorded_at,
                        raw_latitude=p.raw_latitude,
                        raw_longitude=p.raw_longitude,
                        latitude=p.latitude,
                        longitude=p.longitude,
                        accuracy_m=p.accuracy_m,
                        speed_mps=p.speed_mps,
                        quality_status=p.quality_status,
                        is_outlier=p.is_outlier,
                        was_modified=p.was_modified,
                        was_dropped=p.was_dropped,
                        displacement_from_raw_m=p.displacement_from_raw_m,
                        segment_index=p.segment_index,
                        dt_sec=p.dt_sec,
                        derived_speed_mps=p.derived_speed_mps,
                        note=p.note,
                    )
                    for p in out_points
                ],
                segments=_group_segments(out_points),
                matched_route_polylines=mm_polylines,
            )

        return AnalysisCompareResponse(
            device_id=device_id,
            device_name=device_name,
            is_simulated=is_simulated,
            record_count=len(raw_inputs),
            data_gaps=data_gaps,
            stationary_window_count=len(stationary_runs),
            results=results,
        )
