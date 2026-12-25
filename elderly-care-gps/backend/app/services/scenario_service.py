"""
Phase 5 – GPS Scenario Builder Service (scenario_service.py).

- 100% isolated from real GPS tables (`location_records`, `alerts`, `absence_sessions`).
- Deterministic seeded generation (Ground Truth strictly separated from Simulated Raw GPS).
- Reuses Phase 2 AnalysisService for real Ground-Truth RMSE/MAE/P95 benchmarking.
- Reuses Phase 4.1 classify_point_for_geofence math for pure in-memory SANDBOX safety testing.
"""
import csv
import io
import json
import math
import random
import statistics
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import FilterInputPoint, FilterParams
from app.models import Scenario, ScenarioRun
from app.schemas.analysis import AlgorithmKey
from app.schemas.scenario import (
    GenerateRunRequest,
    GroundTruthAlgorithmMetric,
    GroundTruthPoint,
    MovementProfile,
    NoiseConfigSchema,
    SandboxSafetyEventItem,
    SandboxSafetyResponse,
    SandboxSafetyRunRequest,
    ScenarioCompareRequest,
    ScenarioCompareResponse,
    ScenarioCreateRequest,
    ScenarioResponse,
    ScenarioRunListItem,
    ScenarioRunResponse,
    ScenarioUpdateRequest,
    SimulatedGpsPoint,
    WaypointSchema,
)
from app.services.analysis_service import AnalysisService
from app.services.geofence_service import classify_point_for_geofence, compute_effective_buffers_for_radius
from app.services.gps_processing_service import ReferencePoint, assess_gps_point
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

MAX_GENERATED_POINTS = 5000

PROFILE_SPEED_BOUNDS_MPS: Dict[MovementProfile, Tuple[float, float]] = {
    "stationary": (0.0, 0.35),
    "walking": (0.2, 2.6),
    "cycling": (1.2, 9.5),
    "motorbike": (1.5, 23.0),
    "car": (1.5, 34.0),
}

NOISE_PRESET_SIGMA_M: Dict[str, Tuple[float, float]] = {
    "low": (3.5, 6.0),       # (position_sigma_m, base_accuracy_m)
    "medium": (8.0, 14.0),
    "high": (18.0, 32.0),
}


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    return round((math.degrees(math.atan2(y, x)) + 360.0) % 360.0, 2)


def _polyline_distance(pts: List[Tuple[float, float]]) -> float:
    return sum(
        haversine_distance_m(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])
        for i in range(1, len(pts))
    )


def _interpolate_along_polyline(
    pts: List[Tuple[float, float]], target_dist_m: float
) -> Tuple[float, float, float]:
    """
    Return (lat, lon, heading_deg) at `target_dist_m` along `pts` using Local ENU metric interpolation
    (never interpolating directly in raw lat/lon degrees).
    """
    if not pts:
        return 0.0, 0.0, 0.0
    if len(pts) == 1 or target_dist_m <= 0.0:
        hdg = _bearing_deg(pts[0][0], pts[0][1], pts[1][0], pts[1][1]) if len(pts) > 1 else 0.0
        return pts[0][0], pts[0][1], hdg

    acc = 0.0
    for i in range(1, len(pts)):
        a_lat, a_lon = pts[i - 1]
        b_lat, b_lon = pts[i]
        seg_d = haversine_distance_m(a_lat, a_lon, b_lat, b_lon)
        if acc + seg_d >= target_dist_m and seg_d > 1e-6:
            frac = (target_dist_m - acc) / seg_d
            proj = LocalENUProjector(a_lat, a_lon)
            bx, by = proj.to_enu(b_lat, b_lon)
            lat, lon = proj.to_wgs84(frac * bx, frac * by)
            hdg = _bearing_deg(a_lat, a_lon, b_lat, b_lon)
            return round(lat, 7), round(lon, 7), hdg
        acc += seg_d
    hdg = _bearing_deg(pts[-2][0], pts[-2][1], pts[-1][0], pts[-1][1]) if len(pts) > 1 else 0.0
    return pts[-1][0], pts[-1][1], hdg


def _split_geometry_at_waypoints(
    geom: List[Tuple[float, float]],
    waypoints: List[WaypointSchema],
) -> List[List[Tuple[float, float]]]:
    """
    Partition routed `geom` monotonically into `len(waypoints) - 1` sub-polylines
    matching each waypoint-to-waypoint segment so per-segment durations and stops are exact.
    """
    if len(waypoints) <= 1 or len(geom) < 2:
        return [geom] if geom else []
    if len(waypoints) == 2:
        return [geom]

    split_indices: List[int] = [0]
    search_start = 0
    for wp in waypoints[1:-1]:
        best_i = search_start
        best_d = float("inf")
        for i in range(search_start, len(geom)):
            d = haversine_distance_m(wp.latitude, wp.longitude, geom[i][0], geom[i][1])
            if d < best_d:
                best_d = d
                best_i = i
        split_indices.append(best_i)
        search_start = best_i
    split_indices.append(len(geom) - 1)

    sub_geoms: List[List[Tuple[float, float]]] = []
    for k in range(len(split_indices) - 1):
        i0, i1 = split_indices[k], split_indices[k + 1]
        if i1 <= i0:
            sub_geoms.append([geom[i0], geom[min(i0 + 1, len(geom) - 1)]])
        else:
            sub_geoms.append(geom[i0 : i1 + 1])
    return sub_geoms


def _clamped_gauss(rng: random.Random, sigma: float, max_sigma_mult: float = 2.5) -> float:
    if sigma <= 0.0:
        return 0.0
    val = rng.gauss(0.0, sigma)
    limit = sigma * max_sigma_mult
    return max(-limit, min(limit, val))


def reconcile_durations_and_warnings(
    waypoints: List[WaypointSchema],
    route_geometry: List[Tuple[float, float]],
    duration_mode: str,
    total_duration_sec: float,
    segment_durations_sec: List[float],
    movement_profile: MovementProfile,
) -> Tuple[List[float], float, List[str]]:
    """
    Guarantee zero contradiction between segment durations, waypoint stop times, and total duration.
    Checks speed plausibility and emits Vietnamese warnings without silently altering user intent.
    """
    num_segs = max(0, len(waypoints) - 1)
    stop_total = sum(w.stop_duration_sec for w in waypoints)
    total_dist_m = _polyline_distance(route_geometry) if len(route_geometry) >= 2 else sum(
        haversine_distance_m(
            waypoints[i].latitude, waypoints[i].longitude, waypoints[i + 1].latitude, waypoints[i + 1].longitude
        )
        for i in range(num_segs)
    )

    warnings: List[str] = []
    if num_segs == 0:
        final_total = max(10.0, total_duration_sec if total_duration_sec > 0 else max(60.0, stop_total))
        return [], round(final_total, 2), warnings

    # Estimate per-segment distance weights
    wp_dists = [
        max(
            1.0,
            haversine_distance_m(
                waypoints[i].latitude, waypoints[i].longitude, waypoints[i + 1].latitude, waypoints[i + 1].longitude
            ),
        )
        for i in range(num_segs)
    ]
    sum_wp_d = sum(wp_dists)

    if duration_mode == "total":
        travel_budget = max(float(num_segs), total_duration_sec - stop_total)
        if total_duration_sec <= stop_total:
            warnings.append(
                f"Tổng thời gian ({total_duration_sec:.0f}s) nhỏ hơn hoặc bằng tổng thời gian dừng ({stop_total:.0f}s)."
            )
        seg_durs = [round(travel_budget * (d / sum_wp_d), 2) for d in wp_dists]
        final_total = round(sum(seg_durs) + stop_total, 2)
    else:
        if len(segment_durations_sec) == num_segs and all(d > 0 for d in segment_durations_sec):
            seg_durs = [round(float(d), 2) for d in segment_durations_sec]
        else:
            # Default proportional split using 1.2 m/s walking baseline or total_duration_sec
            travel_budget = max(10.0, total_duration_sec - stop_total)
            seg_durs = [round(travel_budget * (d / sum_wp_d), 2) for d in wp_dists]
        final_total = round(sum(seg_durs) + stop_total, 2)

    # Check overall average travel speed against movement profile
    travel_time = sum(seg_durs)
    if travel_time > 0 and total_dist_m > 0:
        avg_spd = total_dist_m / travel_time
        lo, hi = PROFILE_SPEED_BOUNDS_MPS.get(movement_profile, (0.0, 35.0))
        if avg_spd > hi:
            warnings.append(
                f"Tốc độ trung bình ({avg_spd:.2f} m/s ≈ {avg_spd * 3.6:.1f} km/h) cao bất thường so với chế độ '{movement_profile}' (tối đa ~{hi * 3.6:.0f} km/h)."
            )
        elif movement_profile != "stationary" and avg_spd < lo:
            warnings.append(
                f"Tốc độ trung bình ({avg_spd:.2f} m/s ≈ {avg_spd * 3.6:.1f} km/h) rất chậm so với chế độ '{movement_profile}'."
            )

    return seg_durs, final_total, warnings


def _percentile(vals: List[float], p: float) -> float:
    if not vals:
        return 0.0
    xs = sorted(vals)
    k = (len(xs) - 1) * (p / 100.0)
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return round(xs[int(k)], 3)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


class ScenarioService:
    def __init__(self, db: Session):
        self.db = db

    def serialize_scenario(self, sc: Scenario) -> ScenarioResponse:
        wps = [WaypointSchema(**w) for w in json.loads(sc.waypoints_json or "[]")]
        geom = [tuple(p) for p in json.loads(sc.route_geometry_json or "[]")]
        seg_durs = [float(x) for x in json.loads(sc.segment_durations_json or "[]")]
        nc = NoiseConfigSchema(**json.loads(sc.noise_config_json or "{}"))
        seg_durs, total_dur, warnings = reconcile_durations_and_warnings(
            wps, geom, sc.duration_mode, sc.total_duration_sec, seg_durs, sc.movement_profile  # type: ignore[arg-type]
        )
        return ScenarioResponse(
            id=sc.id,
            name=sc.name,
            description=sc.description,
            movement_profile=sc.movement_profile,  # type: ignore[arg-type]
            duration_mode=sc.duration_mode,  # type: ignore[arg-type]
            total_duration_sec=total_dur,
            sampling_interval_sec=sc.sampling_interval_sec,
            seed=sc.seed,
            waypoints=wps,
            route_geometry=geom,  # type: ignore[arg-type]
            segment_durations_sec=seg_durs,
            noise_config=nc,
            speed_warnings=warnings,
            created_at=ensure_utc(sc.created_at) or sc.created_at,
            updated_at=ensure_utc(sc.updated_at) or sc.updated_at,
        )

    def create_scenario(self, payload: ScenarioCreateRequest, actor_user_id: Optional[str]) -> Scenario:
        seg_durs, total_dur, _ = reconcile_durations_and_warnings(
            payload.waypoints,
            payload.route_geometry,
            payload.duration_mode,
            payload.total_duration_sec,
            payload.segment_durations_sec,
            payload.movement_profile,
        )
        sc = Scenario(
            name=payload.name.strip(),
            description=payload.description.strip() if payload.description else None,
            movement_profile=payload.movement_profile,
            duration_mode=payload.duration_mode,
            total_duration_sec=total_dur,
            sampling_interval_sec=payload.sampling_interval_sec,
            seed=payload.seed,
            waypoints_json=json.dumps([w.model_dump() for w in payload.waypoints]),
            route_geometry_json=json.dumps([list(p) for p in payload.route_geometry]),
            segment_durations_json=json.dumps(seg_durs),
            noise_config_json=json.dumps(payload.noise_config.model_dump()),
            created_by_user_id=actor_user_id,
        )
        self.db.add(sc)
        self.db.commit()
        self.db.refresh(sc)
        return sc

    def update_scenario(self, sc: Scenario, payload: ScenarioUpdateRequest) -> Scenario:
        seg_durs, total_dur, _ = reconcile_durations_and_warnings(
            payload.waypoints,
            payload.route_geometry,
            payload.duration_mode,
            payload.total_duration_sec,
            payload.segment_durations_sec,
            payload.movement_profile,
        )
        sc.name = payload.name.strip()
        sc.description = payload.description.strip() if payload.description else None
        sc.movement_profile = payload.movement_profile
        sc.duration_mode = payload.duration_mode
        sc.total_duration_sec = total_dur
        sc.sampling_interval_sec = payload.sampling_interval_sec
        sc.seed = payload.seed
        sc.waypoints_json = json.dumps([w.model_dump() for w in payload.waypoints])
        sc.route_geometry_json = json.dumps([list(p) for p in payload.route_geometry])
        sc.segment_durations_json = json.dumps(seg_durs)
        sc.noise_config_json = json.dumps(payload.noise_config.model_dump())
        sc.updated_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(sc)
        return sc

    def generate_run(
        self,
        sc: Scenario,
        req: GenerateRunRequest,
        actor_user_id: Optional[str],
    ) -> ScenarioRun:
        sc_resp = self.serialize_scenario(sc)
        seed = req.seed if req.seed is not None else sc_resp.seed
        dt_sec = req.sampling_interval_sec if req.sampling_interval_sec is not None else sc_resp.sampling_interval_sec
        noise_cfg = req.noise_config or sc_resp.noise_config

        wps = sc_resp.waypoints
        if sc_resp.movement_profile == "stationary":
            geom = sc_resp.route_geometry if sc_resp.route_geometry else [(w.latitude, w.longitude) for w in wps[:1]]
        else:
            if len(sc_resp.route_geometry) < 2:
                raise ValueError(
                    "Kịch bản chưa có tuyến đường giao thông hợp lệ (ROUTED). "
                    "Hệ thống không tự nối đường thẳng để sinh Ground Truth — vui lòng bấm 'Bám đường' trước."
                )
            geom = sc_resp.route_geometry
        if not geom:
            raise ValueError("Kịch bản không có tọa độ hợp lệ để sinh dữ liệu GPS.")

        seg_durs, total_dur, warnings = reconcile_durations_and_warnings(
            wps, geom, sc_resp.duration_mode, sc_resp.total_duration_sec, sc_resp.segment_durations_sec, sc_resp.movement_profile
        )
        estimated_points = int(math.ceil(total_dur / max(1.0, dt_sec))) + len(wps) + 4
        if estimated_points > MAX_GENERATED_POINTS:
            raise ValueError(
                f"Số điểm mô phỏng dự kiến ({estimated_points}) vượt giới hạn an toàn ({MAX_GENERATED_POINTS} điểm). "
                "Vui lòng tăng Sampling Interval hoặc giảm tổng thời gian."
            )

        rng = random.Random(seed)
        run_id = str(uuid.uuid4())
        t0 = ensure_utc(req.start_time_utc) or datetime(2026, 12, 14, 1, 0, 0, tzinfo=timezone.utc)

        # Build Ground Truth timeline strictly along routed OSM segment geometries + exact waypoint stops
        total_dist_m = _polyline_distance(geom) if len(geom) >= 2 else 0.0
        gt_points: List[GroundTruthPoint] = []

        if len(geom) == 1 or sc_resp.movement_profile == "stationary":
            steps = max(2, int(total_dur // dt_sec) + 1)
            for k in range(steps):
                gt_points.append(
                    GroundTruthPoint(
                        index=k,
                        timestamp=t0 + timedelta(seconds=round(k * dt_sec, 2)),
                        latitude=round(geom[0][0], 7),
                        longitude=round(geom[0][1], 7),
                        segment_index=0,
                        speed_mps=0.0,
                        heading_deg=0.0,
                        is_stop=True,
                    )
                )
        else:
            sub_geoms = _split_geometry_at_waypoints(geom, wps)
            # Align seg_durs count with sub_geoms
            if len(seg_durs) != len(sub_geoms):
                sub_dists = [max(0.5, _polyline_distance(sg)) for sg in sub_geoms]
                sum_sd = sum(sub_dists) or 1.0
                travel_budget = max(float(len(sub_geoms)), total_dur - sum(w.stop_duration_sec for w in wps))
                seg_durs = [round(travel_budget * (d / sum_sd), 2) for d in sub_dists]

            idx = 0
            t_cur = 0.0

            def emit_stop(stop_sec: float, slat: float, slon: float, seg_i: int) -> None:
                nonlocal idx, t_cur
                if stop_sec <= 0.0:
                    return
                stop_steps = max(1, int(round(stop_sec / dt_sec)))
                for _ in range(stop_steps):
                    if idx >= MAX_GENERATED_POINTS:
                        break
                    gt_points.append(
                        GroundTruthPoint(
                            index=idx,
                            timestamp=t0 + timedelta(seconds=round(t_cur, 2)),
                            latitude=round(slat, 7),
                            longitude=round(slon, 7),
                            segment_index=seg_i,
                            speed_mps=0.0,
                            heading_deg=0.0,
                            is_stop=True,
                        )
                    )
                    idx += 1
                    t_cur += dt_sec

            # Optional start stop at waypoint 0
            if len(wps) >= 1 and wps[0].stop_duration_sec > 0:
                emit_stop(wps[0].stop_duration_sec, sub_geoms[0][0][0], sub_geoms[0][0][1], 0)

            for s_idx, sg in enumerate(sub_geoms):
                seg_dist = _polyline_distance(sg)
                seg_dur = max(dt_sec, seg_durs[s_idx] if s_idx < len(seg_durs) else 60.0)
                seg_spd = (seg_dist / seg_dur) if seg_dur > 0 else 0.0
                n_steps = max(1, int(math.ceil(seg_dur / dt_sec)))
                for k in range(n_steps + (1 if s_idx == len(sub_geoms) - 1 else 0)):
                    if idx >= MAX_GENERATED_POINTS:
                        break
                    frac = min(1.0, (k * dt_sec) / seg_dur) if seg_dur > 0 else 1.0
                    d_along = frac * seg_dist
                    lat, lon, hdg = _interpolate_along_polyline(sg, d_along)
                    gt_points.append(
                        GroundTruthPoint(
                            index=idx,
                            timestamp=t0 + timedelta(seconds=round(t_cur, 2)),
                            latitude=round(lat, 7),
                            longitude=round(lon, 7),
                            segment_index=s_idx,
                            speed_mps=round(seg_spd, 3),
                            heading_deg=hdg,
                            is_stop=False,
                        )
                    )
                    idx += 1
                    t_cur += dt_sec

                # Optional stop at the end waypoint of segment s_idx
                end_wp_idx = s_idx + 1
                if end_wp_idx < len(wps) and wps[end_wp_idx].stop_duration_sec > 0:
                    emit_stop(wps[end_wp_idx].stop_duration_sec, sg[-1][0], sg[-1][1], s_idx)

        # Noise parameters
        if noise_cfg.noise_level == "custom":
            sigma_m = noise_cfg.custom_sigma_m if noise_cfg.custom_sigma_m is not None else 8.0
            base_acc = noise_cfg.custom_accuracy_m if noise_cfg.custom_accuracy_m is not None else max(5.0, sigma_m * 1.5)
        else:
            sigma_m, base_acc = NOISE_PRESET_SIGMA_M.get(noise_cfg.noise_level, (8.0, 14.0))
            if noise_cfg.custom_accuracy_m is not None:
                base_acc = noise_cfg.custom_accuracy_m

        # Pre-select outlier indices deterministically
        n_gt = len(gt_points)
        outlier_indices = set()
        if noise_cfg.enable_jump_outlier and n_gt >= 5 and noise_cfg.outlier_count > 0:
            candidates = list(range(2, n_gt - 2))
            k = min(noise_cfg.outlier_count, len(candidates))
            outlier_indices = set(rng.sample(candidates, k))

        # Signal loss time window (omits records -> true timestamp gap, never fabricates points)
        actual_total_dur = (gt_points[-1].timestamp - gt_points[0].timestamp).total_seconds() if len(gt_points) >= 2 else total_dur
        loss_start_s = actual_total_dur * noise_cfg.signal_loss_start_pct if noise_cfg.signal_loss_enabled else -1.0
        loss_end_s = loss_start_s + noise_cfg.signal_loss_duration_sec if noise_cfg.signal_loss_enabled else -1.0

        proj = LocalENUProjector(gt_points[0].latitude, gt_points[0].longitude)
        sim_raw: List[SimulatedGpsPoint] = []
        raw_errors_m: List[float] = []
        drift_x, drift_y = 0.0, 0.0
        dropped_for_signal_loss = 0

        for g in gt_points:
            rel_s = (g.timestamp - t0).total_seconds()
            if noise_cfg.signal_loss_enabled and loss_start_s <= rel_s < loss_end_s:
                dropped_for_signal_loss += 1
                continue

            gx, gy = proj.to_enu(g.latitude, g.longitude)
            # Correlated AR(1) drift when stationary; bounded Gaussian noise in ENU meters when moving
            if noise_cfg.enable_drift and g.is_stop:
                drift_x = max(-2.5 * sigma_m, min(2.5 * sigma_m, 0.75 * drift_x + _clamped_gauss(rng, sigma_m * 0.45)))
                drift_y = max(-2.5 * sigma_m, min(2.5 * sigma_m, 0.75 * drift_y + _clamped_gauss(rng, sigma_m * 0.45)))
                dx, dy = drift_x, drift_y
            else:
                drift_x, drift_y = 0.0, 0.0
                dx = _clamped_gauss(rng, sigma_m, 2.5)
                dy = _clamped_gauss(rng, sigma_m, 2.5)

            nx, ny = gx + dx, gy + dy
            anomaly_tag: Optional[str] = None
            inst_err = math.hypot(dx, dy)
            acc_val = max(3.0, round(0.65 * base_acc + 0.55 * inst_err + rng.uniform(-1.5, 2.5), 2))
            if g.index in outlier_indices:
                angle = rng.uniform(0.0, 2.0 * math.pi)
                nx += noise_cfg.outlier_magnitude_m * math.cos(angle)
                ny += noise_cfg.outlier_magnitude_m * math.sin(angle)
                anomaly_tag = "OUTLIER_JUMP"
                acc_val = round(max(acc_val, 22.0), 2)
                inst_err = math.hypot(nx - gx, ny - gy)

            raw_errors_m.append(inst_err)
            slat, slon = proj.to_wgs84(nx, ny)
            spd_obs = 0.0 if g.is_stop else max(0.0, round(g.speed_mps + _clamped_gauss(rng, 0.15, 2.0), 3))
            hdg_obs = None if g.is_stop else round((g.heading_deg + _clamped_gauss(rng, 4.0, 2.0)) % 360.0, 2)
            alt_obs = round(noise_cfg.altitude_base_m + _clamped_gauss(rng, 1.2, 2.0), 2)

            sim_raw.append(
                SimulatedGpsPoint(
                    event_id=f"sim:{sc.id[:8]}:{run_id[:8]}:{g.index:04d}",
                    scenario_id=sc.id,
                    simulation_run_id=run_id,
                    source="simulated",
                    is_simulated=True,
                    timestamp=g.timestamp,
                    latitude=round(slat, 7),
                    longitude=round(slon, 7),
                    accuracy_m=acc_val,
                    speed_mps=spd_obs,
                    heading_deg=hdg_obs,
                    altitude_m=alt_obs,
                    gt_index=g.index,
                    anomaly_tag=anomaly_tag,
                )
            )

        # Optional abnormal event injections
        if noise_cfg.inject_duplicate_event and len(sim_raw) >= 3:
            dup = sim_raw[2].model_copy(update={"anomaly_tag": "DUPLICATE_EVENT"})
            sim_raw.insert(3, dup)
        if noise_cfg.inject_out_of_order and len(sim_raw) >= 5:
            sim_raw[3], sim_raw[4] = sim_raw[4], sim_raw[3]
            sim_raw[3] = sim_raw[3].model_copy(update={"anomaly_tag": "OUT_OF_ORDER"})

        raw_rmse = round(math.sqrt(sum(e * e for e in raw_errors_m) / len(raw_errors_m)), 3) if raw_errors_m else 0.0
        raw_p95 = _percentile(raw_errors_m, 95.0)
        ts_monotonic = all(
            gt_points[i].timestamp >= gt_points[i - 1].timestamp for i in range(1, len(gt_points))
        )

        summary = {
            "gt_points": len(gt_points),
            "simulated_points": len(sim_raw),
            "dropped_for_signal_loss": dropped_for_signal_loss,
            "outliers_injected": len(outlier_indices),
            "noise_level": noise_cfg.noise_level,
            "sigma_m": sigma_m,
            "total_distance_m": round(total_dist_m, 2),
            "total_duration_sec": round(actual_total_dur, 2),
            "timestamps_monotonic": ts_monotonic,
            "raw_vs_gt_rmse_m": raw_rmse,
            "raw_vs_gt_p95_m": raw_p95,
            "speed_warnings": warnings,
        }

        run = ScenarioRun(
            id=run_id,
            scenario_id=sc.id,
            seed=seed,
            sampling_interval_sec=dt_sec,
            is_simulated=True,
            sandbox_only=True,
            point_count=len(sim_raw),
            total_distance_m=round(total_dist_m, 2),
            total_duration_sec=round(total_dur, 2),
            ground_truth_json=json.dumps([p.model_dump(mode="json") for p in gt_points]),
            simulated_raw_json=json.dumps([p.model_dump(mode="json") for p in sim_raw]),
            summary_json=json.dumps(summary),
            created_by_user_id=actor_user_id,
        )
        self.db.add(run)
        self.db.commit()
        self.db.refresh(run)
        return run

    def serialize_run(self, run: ScenarioRun, scenario_name: Optional[str] = None) -> ScenarioRunResponse:
        gt = [GroundTruthPoint(**p) for p in json.loads(run.ground_truth_json or "[]")]
        raw = [SimulatedGpsPoint(**p) for p in json.loads(run.simulated_raw_json or "[]")]
        summary = json.loads(run.summary_json or "{}")
        return ScenarioRunResponse(
            id=run.id,
            scenario_id=run.scenario_id,
            scenario_name=scenario_name,
            seed=run.seed,
            sampling_interval_sec=run.sampling_interval_sec,
            is_simulated=True,
            sandbox_only=True,
            point_count=run.point_count,
            total_distance_m=run.total_distance_m,
            total_duration_sec=run.total_duration_sec,
            speed_warnings=summary.get("speed_warnings", []),
            ground_truth=gt,
            simulated_raw=raw,
            summary=summary,
            created_at=ensure_utc(run.created_at) or run.created_at,
        )

    def compare_run_algorithms(
        self,
        run: ScenarioRun,
        req: ScenarioCompareRequest,
    ) -> ScenarioCompareResponse:
        """
        Run existing Phase 2/2.3 algorithms on Simulated Raw GPS and evaluate REAL
        RMSE, MAE, P95 Position Error, and Distance Error against the separated Ground Truth!
        """
        gt_list = [GroundTruthPoint(**p) for p in json.loads(run.ground_truth_json or "[]")]
        raw_list = [SimulatedGpsPoint(**p) for p in json.loads(run.simulated_raw_json or "[]")]
        gt_by_idx = {g.index: g for g in gt_list}

        # Deduplicate exact duplicate event_ids for fair algorithm input (keeping chronological order)
        seen_eids = set()
        event_to_gt: Dict[str, GroundTruthPoint] = {}
        filter_inputs: List[FilterInputPoint] = []
        for p in sorted(raw_list, key=lambda x: x.timestamp):
            if p.event_id in seen_eids:
                continue
            seen_eids.add(p.event_id)
            if p.gt_index in gt_by_idx:
                event_to_gt[p.event_id] = gt_by_idx[p.gt_index]
            filter_inputs.append(
                FilterInputPoint(
                    event_id=p.event_id,
                    latitude=p.latitude,
                    longitude=p.longitude,
                    recorded_at=ensure_utc(p.timestamp) or p.timestamp,
                    accuracy_m=p.accuracy_m,
                    speed_mps=p.speed_mps,
                    heading_deg=p.heading_deg,
                    quality_status="GOOD" if p.accuracy_m <= 20 else "MEDIUM",
                    is_outlier=(p.anomaly_tag == "OUTLIER_JUMP"),
                )
            )

        comp = AnalysisService.compare_raw_inputs(
            raw_inputs=filter_inputs,
            device_id=f"scenario:{run.scenario_id}",
            device_name=f"Scenario Run {run.id[:8]}",
            is_simulated=True,
            algorithms=req.algorithms,
            params=FilterParams(**req.params.model_dump()),
        )

        metrics_out: List[GroundTruthAlgorithmMetric] = []
        trajectories: Dict[str, List[Tuple[float, float]]] = {
            "ground_truth": [(g.latitude, g.longitude) for g in gt_list]
        }

        for algo_key in req.algorithms:
            res = comp.results[algo_key]
            retained = [pt for pt in res.points if not pt.was_dropped]
            errs = [
                haversine_distance_m(
                    pt.latitude,
                    pt.longitude,
                    event_to_gt[pt.event_id].latitude,
                    event_to_gt[pt.event_id].longitude,
                )
                for pt in retained
                if pt.event_id in event_to_gt
            ]
            rmse = round(math.sqrt(sum(e * e for e in errs) / len(errs)), 3) if errs else 0.0
            mae = round(statistics.mean(errs), 3) if errs else 0.0
            p95 = _percentile(errs, 95)
            max_e = round(max(errs), 3) if errs else 0.0
            est_dist = res.metrics.total_distance_m
            metrics_out.append(
                GroundTruthAlgorithmMetric(
                    algorithm=algo_key,
                    label=res.label,
                    rmse_m=rmse,
                    mae_m=mae,
                    p95_error_m=p95,
                    max_error_m=max_e,
                    gt_distance_m=run.total_distance_m,
                    estimated_distance_m=est_dist,
                    distance_error_m=round(est_dist - run.total_distance_m, 2),
                    mean_turn_angle_deg=res.metrics.mean_turn_angle_deg,
                    processing_time_ms=res.metrics.processing_time_ms,
                    points_retained=res.metrics.points_retained,
                    points_dropped=res.metrics.points_dropped,
                )
            )
            trajectories[algo_key] = [(pt.latitude, pt.longitude) for pt in retained]

        return ScenarioCompareResponse(
            run_id=run.id,
            scenario_id=run.scenario_id,
            is_simulated=True,
            has_ground_truth=True,
            gt_distance_m=run.total_distance_m,
            metrics=metrics_out,
            trajectories=trajectories,
        )

    def run_sandbox_safety(
        self,
        run: ScenarioRun,
        req: SandboxSafetyRunRequest,
    ) -> SandboxSafetyResponse:
        """
        Pure in-memory SANDBOX evaluation of Geofencing + Prolonged Absence + Signal Loss + Dwell.
        NEVER writes to production `alerts` / `geofence_events`, NEVER sends Web Push or SOS.
        """
        raw_list = sorted(
            [SimulatedGpsPoint(**p) for p in json.loads(run.simulated_raw_json or "[]")],
            key=lambda x: x.timestamp,
        )
        events: List[SandboxSafetyEventItem] = []

        zone_states: Dict[int, Dict[str, Any]] = {
            idx: {
                "current": "UNKNOWN",
                "cand": None,
                "cand_since": None,
                "count": 0,
                "absence_started_at": None,
                "absence_alerted": False,
                "pending_verification": False,
            }
            for idx in range(len(req.zones))
        }
        prev_ts: Optional[datetime] = None
        prev_valid_ref: Optional[ReferencePoint] = None
        dwell_anchor: Optional[Tuple[float, float, datetime]] = None
        dwell_alerted = False
        seen_eids = set()

        for pt in raw_list:
            if pt.event_id in seen_eids:
                continue
            seen_eids.add(pt.event_id)
            ts = ensure_utc(pt.timestamp) or pt.timestamp

            # Check signal loss gap before this sample (matches production SafetyMonitoringService)
            if prev_ts is not None:
                gap_s = (ts - prev_ts).total_seconds()
                stale_lim = min(z.stale_timeout_sec for z in req.zones)
                if gap_s > stale_lim:
                    # Reset pending candidate transitions & mark overdue open absences as PENDING_VERIFICATION
                    for idx, z in enumerate(req.zones):
                        st = zone_states[idx]
                        st["cand"] = None
                        st["cand_since"] = None
                        st["count"] = 0
                        if (
                            z.is_primary_home
                            and z.prolonged_absence_enabled
                            and st["current"] == "OUTSIDE"
                            and st["absence_started_at"] is not None
                            and not st["absence_alerted"]
                        ):
                            st["pending_verification"] = True

                    events.append(
                        SandboxSafetyEventItem(
                            timestamp=prev_ts + timedelta(seconds=stale_lim),
                            event_type="GPS_SIGNAL_LOST",
                            zone_name=None,
                            latitude=pt.latitude,
                            longitude=pt.longitude,
                            accuracy_m=pt.accuracy_m,
                            geofence_state="UNKNOWN",
                            alert_status="SANDBOX_WARNING",
                            confirmation_sec=round(gap_s, 1),
                            reason=f"Mất cập nhật GPS {gap_s:.0f}s > ngưỡng {stale_lim:.0f}s (chuyển PENDING_VERIFICATION, không tạo EXIT/ABSENCE giả).",
                        )
                    )
                    events.append(
                        SandboxSafetyEventItem(
                            timestamp=ts,
                            event_type="GPS_SIGNAL_RECOVERED",
                            zone_name=None,
                            latitude=pt.latitude,
                            longitude=pt.longitude,
                            accuracy_m=pt.accuracy_m,
                            geofence_state="UNKNOWN",
                            alert_status="SANDBOX_INFO",
                            confirmation_sec=0.0,
                            reason="Tín hiệu GPS đã phục hồi — đánh giá lại trạng thái thực tế.",
                        )
                    )
            prev_ts = ts

            # Use real production speed-based outlier detection (NOT peeking at anomaly_tag!)
            assessment = assess_gps_point(
                latitude=pt.latitude,
                longitude=pt.longitude,
                accuracy_m=pt.accuracy_m,
                speed_mps=pt.speed_mps,
                recorded_at=ts,
                prev_point=prev_valid_ref,
            )
            if assessment.is_outlier:
                continue
            prev_valid_ref = ReferencePoint(
                latitude=pt.latitude,
                longitude=pt.longitude,
                accuracy_m=pt.accuracy_m,
                recorded_at=ts,
            )

            # Optional prolonged dwell check at a single spot
            if req.stationary_dwell_alert_minutes:
                if dwell_anchor is None:
                    dwell_anchor = (pt.latitude, pt.longitude, ts)
                    dwell_alerted = False
                else:
                    d_anchor = haversine_distance_m(dwell_anchor[0], dwell_anchor[1], pt.latitude, pt.longitude)
                    if d_anchor <= max(15.0, pt.accuracy_m):
                        dwell_min = (ts - dwell_anchor[2]).total_seconds() / 60.0
                        if dwell_min >= req.stationary_dwell_alert_minutes and not dwell_alerted:
                            dwell_alerted = True
                            events.append(
                                SandboxSafetyEventItem(
                                    timestamp=ts,
                                    event_type="PROLONGED_STATIONARY_DWELL",
                                    zone_name=None,
                                    latitude=pt.latitude,
                                    longitude=pt.longitude,
                                    accuracy_m=pt.accuracy_m,
                                    geofence_state="STATIONARY",
                                    alert_status="SANDBOX_WARNING",
                                    confirmation_sec=round(dwell_min * 60.0, 1),
                                    reason=f"Dừng tại một vị trí quá {dwell_min:.1f} phút.",
                                )
                            )
                    else:
                        dwell_anchor = (pt.latitude, pt.longitude, ts)
                        dwell_alerted = False

            # Evaluate every Sandbox safe zone using shared production helpers
            for idx, z in enumerate(req.zones):
                st = zone_states[idx]
                dist_m = haversine_distance_m(pt.latitude, pt.longitude, z.center_latitude, z.center_longitude)
                entry_buf, exit_buf = compute_effective_buffers_for_radius(z.radius_m)
                obs, reason = classify_point_for_geofence(
                    dist_m, pt.accuracy_m, z.radius_m, entry_buf, exit_buf, z.max_accuracy_m, st["current"]
                )
                if obs == "UNCERTAIN":
                    continue
                if st["current"] in ("UNKNOWN", "UNCERTAIN"):
                    st["current"] = obs
                    continue
                if obs == st["current"]:
                    st["cand"] = None
                    st["cand_since"] = None
                    st["count"] = 0
                else:
                    if st["cand"] != obs:
                        st["cand"] = obs
                        st["cand_since"] = ts
                        st["count"] = 1
                    else:
                        st["count"] += 1
                    req_n = z.enter_confirm_samples if obs == "INSIDE" else z.exit_confirm_samples
                    elapsed = (ts - st["cand_since"]).total_seconds()
                    if st["count"] >= req_n and (req_n <= 1 or elapsed >= z.confirm_duration_sec):
                        st["current"] = obs
                        st["cand"] = None
                        st["cand_since"] = None
                        st["count"] = 0
                        ev_type = "GEOFENCE_ENTER" if obs == "INSIDE" else "GEOFENCE_EXIT"
                        events.append(
                            SandboxSafetyEventItem(
                                timestamp=ts,
                                event_type=ev_type,
                                zone_name=z.name,
                                latitude=pt.latitude,
                                longitude=pt.longitude,
                                accuracy_m=pt.accuracy_m,
                                geofence_state=obs,
                                alert_status="SANDBOX_INFO",
                                confirmation_sec=round(elapsed, 1),
                                reason=reason,
                            )
                        )
                        if z.is_primary_home and z.prolonged_absence_enabled:
                            if ev_type == "GEOFENCE_EXIT":
                                st["absence_started_at"] = ts
                                st["absence_alerted"] = False
                                st["pending_verification"] = False
                            elif ev_type == "GEOFENCE_ENTER":
                                st["absence_started_at"] = None
                                st["absence_alerted"] = False
                                st["pending_verification"] = False

                # Production parity: if candidate_state == INSIDE (returning home awaiting 2nd sample),
                # DO NOT fire a false PROLONGED_ABSENCE alert!
                if st["cand"] == "INSIDE":
                    continue

                # Check prolonged absence if currently confirmed OUTSIDE primary HOME
                if (
                    z.is_primary_home
                    and z.prolonged_absence_enabled
                    and st["current"] == "OUTSIDE"
                    and st["absence_started_at"] is not None
                    and not st["absence_alerted"]
                ):
                    abs_min = (ts - st["absence_started_at"]).total_seconds() / 60.0
                    if abs_min >= z.max_absence_minutes:
                        st["absence_alerted"] = True
                        st["pending_verification"] = False
                        events.append(
                            SandboxSafetyEventItem(
                                timestamp=ts,
                                event_type="PROLONGED_ABSENCE",
                                zone_name=z.name,
                                latitude=pt.latitude,
                                longitude=pt.longitude,
                                accuracy_m=pt.accuracy_m,
                                geofence_state="OUTSIDE",
                                alert_status="SANDBOX_WARNING",
                                confirmation_sec=round(abs_min * 60.0, 1),
                                reason=f"Vắng khỏi {z.name} được {abs_min:.1f} phút ≥ ngưỡng {z.max_absence_minutes} phút.",
                            )
                        )

        return SandboxSafetyResponse(
            run_id=run.id,
            sandbox_only=True,
            real_notifications_sent=False,
            events=events,
            summary={
                "total_events": len(events),
                "geofence_exits": sum(1 for e in events if e.event_type == "GEOFENCE_EXIT"),
                "geofence_enters": sum(1 for e in events if e.event_type == "GEOFENCE_ENTER"),
                "prolonged_absences": sum(1 for e in events if e.event_type == "PROLONGED_ABSENCE"),
                "signal_losses": sum(1 for e in events if e.event_type == "GPS_SIGNAL_LOST"),
            },
        )

    def export_run(self, run: ScenarioRun, sc_name: str, fmt: str) -> Tuple[str, str, str]:
        """Return (content, media_type, filename) for CSV, JSON, or GPX with explicit SIMULATED metadata."""
        raw = [SimulatedGpsPoint(**p) for p in json.loads(run.simulated_raw_json or "[]")]
        gt = [GroundTruthPoint(**p) for p in json.loads(run.ground_truth_json or "[]")]
        slug = run.id[:8]

        if fmt == "json":
            payload = {
                "is_simulated": True,
                "source": "simulated",
                "disclaimer": "Synthetic GPS data generated by Elderly Care GPS Scenario Builder. NOT real smartphone GPS data.",
                "scenario_id": run.scenario_id,
                "scenario_name": sc_name,
                "simulation_run_id": run.id,
                "seed": run.seed,
                "sampling_interval_sec": run.sampling_interval_sec,
                "ground_truth": [p.model_dump(mode="json") for p in gt],
                "simulated_raw": [p.model_dump(mode="json") for p in raw],
            }
            return json.dumps(payload, ensure_ascii=False, indent=2), "application/json", f"scenario_{slug}.json"

        if fmt == "gpx":
            lines = [
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<gpx version="1.1" creator="ElderlyCareGPS-ScenarioBuilder-SIMULATED" xmlns="http://www.topografix.com/GPX/1/1">',
                "  <metadata>",
                f"    <name>[SIMULATED] {xml_escape(sc_name)}</name>",
                f"    <desc>SYNTHETIC GPS DATA (is_simulated=true, scenario_id={run.scenario_id}, simulation_run_id={run.id}, seed={run.seed}). NOT real GPS data.</desc>",
                "  </metadata>",
                "  <trk>",
                f"    <name>[SIMULATED] {xml_escape(sc_name)} (seed={run.seed})</name>",
                "    <src>simulated</src>",
                "    <trkseg>",
            ]
            for p in raw:
                lines.append(f'      <trkpt lat="{p.latitude:.7f}" lon="{p.longitude:.7f}">')
                if p.altitude_m is not None:
                    lines.append(f"        <ele>{p.altitude_m:.2f}</ele>")
                lines.append(f"        <time>{p.timestamp.isoformat()}</time>")
                lines.append(f"        <cmt>simulated;acc={p.accuracy_m}m;event_id={xml_escape(p.event_id)}</cmt>")
                lines.append("      </trkpt>")
            lines.extend(["    </trkseg>", "  </trk>", "</gpx>"])
            return "\n".join(lines), "application/gpx+xml; charset=utf-8", f"scenario_{slug}_simulated.gpx"

        # Default: CSV UTF-8 BOM
        buf = io.StringIO()
        buf.write("\ufeff")
        w = csv.writer(buf)
        w.writerow(
            [
                "event_id",
                "scenario_id",
                "simulation_run_id",
                "source",
                "is_simulated",
                "timestamp",
                "latitude",
                "longitude",
                "accuracy_m",
                "speed_mps",
                "heading_deg",
                "altitude_m",
                "gt_index",
                "anomaly_tag",
            ]
        )
        for p in raw:
            w.writerow(
                [
                    p.event_id,
                    p.scenario_id,
                    p.simulation_run_id,
                    p.source,
                    "true",
                    p.timestamp.isoformat(),
                    p.latitude,
                    p.longitude,
                    p.accuracy_m,
                    p.speed_mps if p.speed_mps is not None else "",
                    p.heading_deg if p.heading_deg is not None else "",
                    p.altitude_m if p.altitude_m is not None else "",
                    p.gt_index,
                    p.anomaly_tag or "",
                ]
            )
        return buf.getvalue(), "text/csv; charset=utf-8", f"scenario_{slug}_simulated.csv"
