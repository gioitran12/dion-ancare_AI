"""
Phase 2.1 Comprehensive Validation & Ablation Script.
- Read-only on real SQLite database (never modifies raw records).
- Strictly separates real-data ablation results from synthetic Ground-Truth results.
- Outputs JSON to research/phase2_1_validation_results.json.
"""
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import random
import statistics
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from app.adapters.base import FilterInputPoint, FilterOutputPoint, FilterParams  # noqa: E402
from app.database.session import create_db_engine  # noqa: E402
from app.models import Device  # noqa: E402
from app.repositories.location_repository import LocationRepository  # noqa: E402
from app.services.analysis_service import _compute_metrics, _detect_stationary_runs  # noqa: E402
from app.services.filters.algorithms import (  # noqa: E402
    AdaptiveKalmanFilter,
    CausalMedianFilter,
    CausalMovingAverageFilter,
    Phase1RuleFilter,
    RawGPSFilter,
    StandardKalmanFilter,
    apply_stationary_drift_suppression,
)
from app.utils.enu import LocalENUProjector  # noqa: E402
from app.utils.geo import haversine_distance_m  # noqa: E402
from app.utils.time_utils import ensure_utc  # noqa: E402

DB_FILE = ROOT / "backend" / "elderly_care_gps.db"
OUT_JSON = ROOT / "research" / "phase2_1_validation_results.json"


def pct(vals: List[float], p: float) -> float:
    if not vals:
        return 0.0
    xs = sorted(vals)
    k = (len(xs) - 1) * (p / 100.0)
    f, c = math.floor(k), math.ceil(k)
    return round(xs[int(k)] if f == c else xs[f] + (xs[c] - xs[f]) * (k - f), 3)


def load_real_102() -> List[FilterInputPoint]:
    engine = create_db_engine(f"sqlite:///{DB_FILE.as_posix()}")
    Session = sessionmaker(bind=engine, future=True)
    db = Session()
    try:
        dev = db.scalar(select(Device).where(Device.is_simulated.is_(False), Device.device_name == "Đường về trọ"))
        assert dev is not None
        recs = LocationRepository(db).query_all_in_range(dev.id)
        return [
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
            for r in recs
        ]
    finally:
        db.close()
        engine.dispose()


def audit_distance_discrepancy(raw_pts: List[FilterInputPoint]) -> Dict[str, Any]:
    gaps_over_120 = []
    gaps_over_30 = []
    total_connected = 0.0
    observed_120 = 0.0
    unobserved_120 = 0.0
    for i in range(1, len(raw_pts)):
        p0, p1 = raw_pts[i - 1], raw_pts[i]
        dt = (p1.recorded_at - p0.recorded_at).total_seconds()
        d = haversine_distance_m(p0.latitude, p0.longitude, p1.latitude, p1.longitude)
        total_connected += d
        if dt > 30.0:
            gaps_over_30.append({"from_idx": i - 1, "to_idx": i, "dt_sec": round(dt, 2), "step_m": round(d, 2)})
        if dt > 120.0:
            unobserved_120 += d
            gaps_over_120.append({
                "from_idx": i - 1,
                "to_idx": i,
                "from_utc": p0.recorded_at.isoformat(),
                "to_utc": p1.recorded_at.isoformat(),
                "dt_sec": round(dt, 2),
                "straight_line_m": round(d, 2),
                "implied_speed_mps": round(d / dt, 2),
            })
        else:
            observed_120 += d
    return {
        "total_connected_300s_m": round(total_connected, 2),
        "observed_distance_120s_m": round(observed_120, 2),
        "unobserved_gap_distance_120s_m": round(unobserved_120, 2),
        "sum_check_m": round(observed_120 + unobserved_120, 2),
        "gaps_over_120s": gaps_over_120,
        "gaps_over_30s_count": len(gaps_over_30),
    }


def run_ablation_7way(raw_pts: List[FilterInputPoint]) -> List[Dict[str, Any]]:
    stat_runs = _detect_stationary_runs(raw_pts)
    configs = [
        ("Raw GPS", "raw", RawGPSFilter, False),
        ("Raw GPS + DriftGuard", "raw", RawGPSFilter, True),
        ("Phase 1 Rules", "phase1_rules", Phase1RuleFilter, False),
        ("Standard Kalman", "kalman_standard", StandardKalmanFilter, False),
        ("Standard Kalman + DriftGuard", "kalman_standard", StandardKalmanFilter, True),
        ("Adaptive-R Kalman", "kalman_adaptive", AdaptiveKalmanFilter, False),
        ("Adaptive-R Kalman + DriftGuard", "kalman_adaptive", AdaptiveKalmanFilter, True),
    ]
    rows = []
    for name, key, cls, use_drift in configs:
        params = FilterParams(gap_reset_sec=120.0, stationary_drift_suppression=use_drift)
        t0 = time.perf_counter()
        out = cls().filter_sequence(raw_pts, params)
        if use_drift:
            out = apply_stationary_drift_suppression(out, params)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        m = _compute_metrics(key, out, stat_runs, params, elapsed_ms)  # type: ignore[arg-type]
        rows.append({
            "method": name,
            "observed_distance_m": m.total_distance_m,
            "unobserved_gap_distance_m": m.unobserved_gap_distance_m,
            "stationary_drift_m": m.stationary_drift_distance_m,
            "stationary_max_radius_m": m.stationary_max_radius_m,
            "mean_disp_vs_raw_m": m.mean_displacement_from_raw_m,
            "p95_disp_vs_raw_m": m.p95_displacement_from_raw_m,
            "max_disp_vs_raw_m": m.max_displacement_from_raw_m,
            "mean_turn_deg": m.mean_turn_angle_deg,
            "points_modified": m.points_modified,
            "processing_ms": m.processing_time_ms,
        })
    return rows


def run_time_bounded_window_experiment(raw_pts: List[FilterInputPoint]) -> List[Dict[str, Any]]:
    stat_runs = _detect_stationary_runs(raw_pts)
    rows = []
    for max_sec in [0.0, 30.0, 20.0, 15.0]:
        for label, key, cls in [
            ("Moving Average (w=3)", "moving_average", CausalMovingAverageFilter),
            ("Median Filter (w=3)", "median", CausalMedianFilter),
        ]:
            params = FilterParams(ma_window=3, median_window=3, max_window_sec=max_sec, gap_reset_sec=120.0)
            t0 = time.perf_counter()
            out = cls().filter_sequence(raw_pts, params)
            ms = (time.perf_counter() - t0) * 1000.0
            m = _compute_metrics(key, out, stat_runs, params, ms)  # type: ignore[arg-type]
            rows.append({
                "method": label,
                "max_window_sec": "unbounded" if max_sec == 0 else max_sec,
                "observed_distance_m": m.total_distance_m,
                "stationary_drift_m": m.stationary_drift_distance_m,
                "mean_disp_vs_raw_m": m.mean_displacement_from_raw_m,
                "max_disp_vs_raw_m": m.max_displacement_from_raw_m,
                "mean_turn_deg": m.mean_turn_angle_deg,
            })
    return rows


def run_adaptive_scale_sensitivity(raw_pts: List[FilterInputPoint]) -> List[Dict[str, Any]]:
    stat_runs = _detect_stationary_runs(raw_pts)
    rows = []
    for scale in [0.5, 0.7071, 1.0, 1.5]:
        params = FilterParams(adaptive_r_scale=scale, gap_reset_sec=120.0)
        t0 = time.perf_counter()
        out = AdaptiveKalmanFilter().filter_sequence(raw_pts, params)
        ms = (time.perf_counter() - t0) * 1000.0
        m = _compute_metrics("kalman_adaptive", out, stat_runs, params, ms)
        rows.append({
            "adaptive_r_scale": scale,
            "observed_distance_m": m.total_distance_m,
            "stationary_drift_m": m.stationary_drift_distance_m,
            "mean_disp_vs_raw_m": m.mean_displacement_from_raw_m,
            "max_disp_vs_raw_m": m.max_displacement_from_raw_m,
            "mean_turn_deg": m.mean_turn_angle_deg,
        })
    return rows


def run_driftguard_slow_elderly_audit() -> List[Dict[str, Any]]:
    """
    Synthetic test: elderly user stands still for 60s (dt=5s, 12 pts) then walks slowly
    at v = 0.4, 0.6, 0.8 m/s for 60s (12 pts). Measures departure lag & distance lost.
    """
    proj = LocalENUProjector(21.0285, 105.8542)
    t0 = datetime(2026, 12, 9, 4, 0, 0, tzinfo=timezone.utc)
    rows = []
    for speed in [0.4, 0.6, 0.8]:
        pts = []
        true_walk_dist = 0.0
        x = 0.0
        for i in range(25):
            t = t0 + timedelta(seconds=5 * i)
            if i > 12:
                x += speed * 5.0
                true_walk_dist += speed * 5.0
            lat, lon = proj.to_wgs84(x, 0.0)
            pts.append(FilterInputPoint(f"slow-{i}", lat, lon, t, accuracy_m=5.0, speed_mps=0.0 if i <= 12 else speed))

        for r_m in [6.0, 4.0, 3.0]:
            params = FilterParams(stationary_drift_suppression=True, drift_radius_m=r_m, drift_speed_threshold_mps=0.4)
            raw_out = RawGPSFilter().filter_sequence(pts, params)
            dg_out = apply_stationary_drift_suppression(raw_out, params)
            # First index > 12 where output actually moved away from anchor (0,0)
            first_move_idx = next((i for i in range(13, len(dg_out)) if haversine_distance_m(dg_out[12].latitude, dg_out[12].longitude, dg_out[i].latitude, dg_out[i].longitude) > 0.5), None)
            delay_sec = (first_move_idx - 13) * 5.0 if first_move_idx is not None else 60.0
            dg_dist = sum(haversine_distance_m(dg_out[i - 1].latitude, dg_out[i - 1].longitude, dg_out[i].latitude, dg_out[i].longitude) for i in range(1, len(dg_out)))
            rows.append({
                "walk_speed_mps": speed,
                "drift_radius_m": r_m,
                "true_distance_m": round(true_walk_dist, 1),
                "driftguard_distance_m": round(dg_dist, 1),
                "distance_lost_m": round(true_walk_dist - dg_dist, 1),
                "departure_delay_sec": delay_sec,
            })
    return rows


def build_9_gt_scenarios() -> Dict[str, Tuple[List[Tuple[float, float]], List[FilterInputPoint], LocalENUProjector, float]]:
    """9 synthetic Ground-Truth scenarios (strictly separated from real data)."""
    proj = LocalENUProjector(21.0285, 105.8542)
    t0 = datetime(2026, 12, 9, 5, 0, 0, tzinfo=timezone.utc)
    scenarios = {}

    def gen(name: str, seed: int, steps: List[Tuple[float, float, float, float, Optional[float], bool]]):
        # steps: (dt, true_x, true_y, acc_m, rep_speed, is_outlier_flag)
        rng = random.Random(seed)
        t = t0
        truth, pts = [], []
        true_dist = 0.0
        for i, (dt, tx, ty, acc, spd, is_out) in enumerate(steps):
            t = t + timedelta(seconds=dt)
            if i > 0 and dt <= 120.0:
                true_dist += math.hypot(tx - steps[i - 1][1], ty - steps[i - 1][2])
            truth.append((tx, ty))
            if is_out:
                nx, ny = tx + 500.0, ty + 300.0
            else:
                sigma_1d = acc * 0.7071
                nx = tx + rng.gauss(0.0, sigma_1d)
                ny = ty + rng.gauss(0.0, sigma_1d)
            lat, lon = proj.to_wgs84(nx, ny)
            pts.append(FilterInputPoint(f"{name}-{i}", lat, lon, t, accuracy_m=acc, speed_mps=spd, quality_status="EXCELLENT" if acc <= 10 else "MEDIUM", is_outlier=is_out))
        scenarios[name] = (truth, pts, proj, true_dist)

    # 1. Stationary (30 pts, 5s, acc 12m)
    gen("1_stationary", 101, [(0 if i == 0 else 5.0, 0.0, 0.0, 12.0, 0.0, False) for i in range(30)])
    # 2. Slow elderly walk (0.7 m/s, 30 pts, 5s, acc 8m)
    gen("2_slow_walk", 102, [(0 if i == 0 else 5.0, i * 3.5, 0.0, 8.0, 0.7, False) for i in range(30)])
    # 3. Sharp 90 & 180 turns (1.4 m/s)
    s3 = []
    x = y = 0.0
    for i in range(36):
        dt = 0.0 if i == 0 else 5.0
        if 1 <= i <= 12:
            x += 7.0
        elif 13 <= i <= 24:
            y += 7.0
        elif i >= 25:
            y -= 7.0
        s3.append((dt, x, y, 8.0, 1.4, False))
    gen("3_sharp_turns", 103, s3)
    # 4. Stop -> Wait -> Resume
    s4 = []
    x = 0.0
    for i in range(36):
        dt = 0.0 if i == 0 else 5.0
        moving = (1 <= i <= 10) or (i >= 23)
        if moving:
            x += 6.0
        s4.append((dt, x, 0.0, 8.0, 1.2 if moving else 0.0, False))
    gen("4_stop_resume", 104, s4)
    # 5. Vehicle (12 m/s ~ 43 km/h)
    gen("5_vehicle", 105, [(0 if i == 0 else 5.0, i * 60.0, 0.0, 10.0, 12.0, False) for i in range(30)])
    # 6. Stationary GPS Drift (correlated drift up to 10m)
    rng6 = random.Random(106)
    t = t0
    truth6, pts6 = [], []
    dx = dy = 0.0
    for i in range(30):
        t = t + timedelta(seconds=0 if i == 0 else 5)
        dx = max(-9.0, min(9.0, dx + rng6.gauss(0.0, 2.2)))
        dy = max(-9.0, min(9.0, dy + rng6.gauss(0.0, 2.2)))
        truth6.append((0.0, 0.0))
        lat, lon = proj.to_wgs84(dx, dy)
        pts6.append(FilterInputPoint(f"drift-{i}", lat, lon, t, accuracy_m=15.0, speed_mps=0.0, quality_status="GOOD", is_outlier=False))
    scenarios["6_gps_drift"] = (truth6, pts6, proj, 0.0)
    # 7. GPS Outlier spike (+500m at i=15, flagged by Phase 1)
    gen("7_gps_outlier", 107, [(0 if i == 0 else 5.0, i * 7.0, 0.0, 8.0, 1.4, i == 15) for i in range(30)])
    # 8. Irregular dt (1s..65s, mixed acc 5m & 35m)
    rng8 = random.Random(108)
    s8 = []
    x = 0.0
    for i in range(30):
        dt = 0.0 if i == 0 else rng8.choice([1.0, 4.0, 5.0, 15.0, 45.0, 65.0])
        x += 1.5 * dt
        acc = 35.0 if i % 4 == 0 else 5.0
        s8.append((dt, x, 0.0, acc, 1.5, False))
    gen("8_irregular_dt", 108, s8)
    # 9. Long data gap (dt=200s > 120s at i=15)
    s9 = []
    x = 0.0
    for i in range(30):
        dt = 0.0 if i == 0 else (200.0 if i == 15 else 5.0)
        x += 1.5 * dt
        s9.append((dt, x, 0.0, 8.0, 1.5, False))
    gen("9_long_data_gap", 109, s9)

    return scenarios


def eval_gt_scenarios() -> Dict[str, Any]:
    scenarios = build_9_gt_scenarios()
    algos = [
        ("Raw", RawGPSFilter, False),
        ("MA_time20s", CausalMovingAverageFilter, False),
        ("Median_time20s", CausalMedianFilter, False),
        ("StdKalman", StandardKalmanFilter, False),
        ("AdaptiveKalman", AdaptiveKalmanFilter, False),
        ("AdaptiveKalman+DG", AdaptiveKalmanFilter, True),
    ]
    params_base = FilterParams(ma_window=3, median_window=3, max_window_sec=20.0, gap_reset_sec=120.0)
    results: Dict[str, Any] = {}

    for s_name, (truth, pts, proj, true_dist) in scenarios.items():
        results[s_name] = {"true_observed_distance_m": round(true_dist, 2), "methods": {}}
        for m_name, cls, use_dg in algos:
            p = FilterParams(**{**params_base.__dict__, "stationary_drift_suppression": use_dg})
            out = cls().filter_sequence(pts, p)
            if use_dg:
                out = apply_stationary_drift_suppression(out, p)

            errs = []
            lags = []
            obs_dist = 0.0
            retained = [o for o in out if not o.was_dropped]
            for i in range(1, len(retained)):
                if retained[i].segment_index == retained[i - 1].segment_index:
                    obs_dist += haversine_distance_m(retained[i - 1].latitude, retained[i - 1].longitude, retained[i].latitude, retained[i].longitude)

            for (tx, ty), o in zip(truth, out):
                if o.was_dropped:
                    continue
                fx, fy = proj.to_enu(o.latitude, o.longitude)
                e = math.hypot(fx - tx, fy - ty)
                errs.append(e)
            # Along-track lag approximation on moving points (signed backward lag)
            for idx in range(1, len(out)):
                if out[idx].was_dropped or out[idx - 1].was_dropped:
                    continue
                tx0, ty0 = truth[idx - 1]
                tx1, ty1 = truth[idx]
                vx, vy = tx1 - tx0, ty1 - ty0
                norm = math.hypot(vx, vy)
                if norm > 1.0:
                    fx, fy = proj.to_enu(out[idx].latitude, out[idx].longitude)
                    # Positive lag means filtered point is behind true position along velocity vector
                    lag = ((tx1 - fx) * vx + (ty1 - fy) * vy) / norm
                    lags.append(lag)

            rmse = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else 0.0
            dist_err = obs_dist - true_dist
            dist_err_pct = (dist_err / true_dist * 100.0) if true_dist > 0 else None
            results[s_name]["methods"][m_name] = {
                "rmse_m": round(rmse, 2),
                "median_err_m": round(statistics.median(errs), 2) if errs else 0.0,
                "p95_err_m": pct(errs, 95),
                "observed_dist_m": round(obs_dist, 2),
                "dist_err_m": round(dist_err, 2),
                "dist_err_pct": round(dist_err_pct, 1) if dist_err_pct is not None else None,
                "mean_tracking_lag_m": round(statistics.mean(lags), 2) if lags else 0.0,
            }
    return results


def main() -> None:
    raw_pts = load_real_102()
    payload = {
        "distance_reconciliation": audit_distance_discrepancy(raw_pts),
        "real_data_7way_ablation": run_ablation_7way(raw_pts),
        "real_data_time_bounded_window": run_time_bounded_window_experiment(raw_pts),
        "real_data_adaptive_scale_sensitivity": run_adaptive_scale_sensitivity(raw_pts),
        "synthetic_driftguard_slow_elderly": run_driftguard_slow_elderly_audit(),
        "synthetic_9_scenarios_ground_truth": eval_gt_scenarios(),
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(payload, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
