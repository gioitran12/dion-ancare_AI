"""
Phase 2 Unit & Integration Tests:
- Synthetic Ground-Truth tests (strictly separated from real smartphone data)
  to verify mathematical correctness, causality, numerical covariance stability,
  edge-case handling (duplicate timestamps, out-of-order, missing accuracy/speed,
  irregular dt, long gap resets without interpolating fake points).
- Integration & Security tests for /api/v1/gps/analysis/compare and /export.
"""
from datetime import datetime, timedelta, timezone
import math
import random

from fastapi.testclient import TestClient

from app.adapters.base import FilterInputPoint, FilterParams
from app.services.filters.algorithms import (
    AdaptiveKalmanFilter,
    CausalMedianFilter,
    CausalMovingAverageFilter,
    StandardKalmanFilter,
    apply_stationary_drift_suppression,
)
from app.services.filters.kalman_2d import AdaptiveKalmanRTSSmoother, is_covariance_valid
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m
from tests.conftest import login_as


def _build_synthetic_ground_truth_track(seed: int = 12345):
    """
    Synthetic ground-truth track (NOT real data):
    - Segment 1: 20 points walking East at 1.5 m/s with irregular dt (2s..8s)
    - Segment 2: 90-degree turn North for 15 points at 1.5 m/s
    - Segment 3: 10 stationary points at the end
    Returns (truth_enu, noisy_inputs, projector).
    """
    rng = random.Random(seed)
    proj = LocalENUProjector(21.0285, 105.8542)
    t = datetime(2026, 12, 9, 1, 0, 0, tzinfo=timezone.utc)
    x, y = 0.0, 0.0
    truth = []
    noisy = []

    for i in range(45):
        dt = rng.choice([2.0, 4.0, 5.0, 8.0]) if i > 0 else 0.0
        t = t + timedelta(seconds=dt)
        if 1 <= i < 20:
            x += 1.5 * dt
        elif 20 <= i < 35:
            y += 1.5 * dt
        # i >= 35: stationary
        truth.append((x, y))

        # Mix good (5m) and degraded (25m) synthetic measurement noise
        sigma = 25.0 if i % 7 == 0 else 5.0
        nx = x + rng.gauss(0.0, sigma * 0.7)
        ny = y + rng.gauss(0.0, sigma * 0.7)
        lat, lon = proj.to_wgs84(nx, ny)
        noisy.append(
            FilterInputPoint(
                event_id=f"syn-{i}",
                latitude=lat,
                longitude=lon,
                recorded_at=t,
                accuracy_m=sigma,
                speed_mps=0.0 if i >= 35 else 1.5,
                quality_status="EXCELLENT" if sigma <= 10 else "GOOD",
                is_outlier=False,
            )
        )
    return truth, noisy, proj


def _rmse_m(truth, outputs, proj: LocalENUProjector) -> float:
    sq = []
    for (tx, ty), out in zip(truth, outputs):
        fx, fy = proj.to_enu(out.latitude, out.longitude)
        sq.append((fx - tx) ** 2 + (fy - ty) ** 2)
    return math.sqrt(sum(sq) / len(sq))


def test_enu_projector_roundtrip():
    proj = LocalENUProjector(21.0285, 105.8542)
    x, y = proj.to_enu(21.0310, 105.8590)
    assert x > 400 and y > 200
    lat2, lon2 = proj.to_wgs84(x, y)
    assert abs(lat2 - 21.0310) < 1e-9
    assert abs(lon2 - 105.8590) < 1e-9


def test_synthetic_ground_truth_filters_reduce_rmse_and_stay_stable():
    truth, noisy, proj = _build_synthetic_ground_truth_track(seed=2026)
    raw_rmse = _rmse_m(
        truth,
        [type("P", (), {"latitude": p.latitude, "longitude": p.longitude})() for p in noisy],
        proj,
    )

    params = FilterParams(ma_window=3, median_window=3, process_noise_a=0.5, standard_r_m=10.0)
    ma_out = CausalMovingAverageFilter().filter_sequence(noisy, params)
    med_out = CausalMedianFilter().filter_sequence(noisy, params)

    k_std = StandardKalmanFilter()
    k_std_out = k_std.filter_sequence(noisy, params)
    assert k_std.last_P is not None and is_covariance_valid(k_std.last_P)

    k_adap = AdaptiveKalmanFilter()
    k_adap_out = k_adap.filter_sequence(noisy, params)
    assert k_adap.last_P is not None and is_covariance_valid(k_adap.last_P)

    # All filters should reduce synthetic noise RMSE relative to raw noisy input
    assert _rmse_m(truth, ma_out, proj) < raw_rmse
    assert _rmse_m(truth, med_out, proj) < raw_rmse
    assert _rmse_m(truth, k_std_out, proj) < raw_rmse
    assert _rmse_m(truth, k_adap_out, proj) < raw_rmse
    # Adaptive Kalman should outperform fixed-R when accuracy varies between 5m and 25m
    assert _rmse_m(truth, k_adap_out, proj) <= _rmse_m(truth, k_std_out, proj) + 1.0


def test_causal_property_future_points_do_not_change_past():
    _, noisy, _ = _build_synthetic_ground_truth_track(seed=99)
    params = FilterParams(ma_window=5, median_window=5)
    prefix = noisy[:15]
    full = noisy[:30]

    for cls in (CausalMovingAverageFilter, CausalMedianFilter, StandardKalmanFilter, AdaptiveKalmanFilter):
        out_prefix = cls().filter_sequence(prefix, params)
        out_full = cls().filter_sequence(full, params)
        for a, b in zip(out_prefix, out_full[:15]):
            assert abs(a.latitude - b.latitude) < 1e-12
            assert abs(a.longitude - b.longitude) < 1e-12


def test_kalman_edge_cases_duplicate_ts_out_of_order_missing_fields_and_gap_reset():
    t0 = datetime(2026, 12, 9, 2, 0, 0, tzinfo=timezone.utc)
    pts = [
        # Out-of-order second point before first
        FilterInputPoint("e2", 21.0286, 105.8543, t0 + timedelta(seconds=5), accuracy_m=None, speed_mps=None),
        FilterInputPoint("e1", 21.0285, 105.8542, t0, accuracy_m=8.0, speed_mps=None),
        # Duplicate timestamp (dt = 0)
        FilterInputPoint("e3", 21.02862, 105.85431, t0 + timedelta(seconds=5), accuracy_m=10.0, speed_mps=None),
        # Long gap (300s > gap_reset_sec=120s) -> must reset state, NOT fabricate intermediate points
        FilterInputPoint("e4", 21.0320, 105.8580, t0 + timedelta(seconds=305), accuracy_m=6.0, speed_mps=1.2),
    ]
    flt = AdaptiveKalmanFilter()
    out = flt.filter_sequence(pts, FilterParams(gap_reset_sec=120.0))

    assert len(out) == 4  # No synthetic interpolated points created
    assert [p.event_id for p in out] == ["e1", "e2", "e3", "e4"]
    assert out[3].segment_index == 1  # Reset triggered a new segment
    assert out[3].displacement_from_raw_m == 0.0  # Fresh state init at e4
    assert flt.last_P is not None and is_covariance_valid(flt.last_P)


def test_stationary_drift_suppression_reduces_spurious_distance():
    t0 = datetime(2026, 12, 9, 3, 0, 0, tzinfo=timezone.utc)
    # 6 stationary points jittering +/- 3m
    pts = [
        FilterInputPoint(f"s{i}", 21.0285 + (0.000025 if i % 2 else -0.000025), 105.8542, t0 + timedelta(seconds=5 * i), accuracy_m=10.0, speed_mps=0.0)
        for i in range(6)
    ]
    params = FilterParams(stationary_drift_suppression=True, drift_radius_m=8.0)
    raw_out = CausalMovingAverageFilter().filter_sequence(pts, FilterParams(ma_window=1))
    suppressed = apply_stationary_drift_suppression(raw_out, params)

    sup_dist = sum(
        haversine_distance_m(suppressed[i - 1].latitude, suppressed[i - 1].longitude, suppressed[i].latitude, suppressed[i].longitude)
        for i in range(1, len(suppressed))
    )
    assert sup_dist == 0.0


def test_time_bounded_window_prevents_stale_backward_drag():
    t0 = datetime(2026, 12, 9, 3, 30, 0, tzinfo=timezone.utc)
    # Two points at t=0, t=5s near origin, then a 60s gap (below 120s reset) with 120m travel
    pts = [
        FilterInputPoint("tb-1", 21.0285, 105.8542, t0, accuracy_m=5.0),
        FilterInputPoint("tb-2", 21.02855, 105.8542, t0 + timedelta(seconds=5), accuracy_m=5.0),
        FilterInputPoint("tb-3", 21.02965, 105.8542, t0 + timedelta(seconds=65), accuracy_m=5.0),
    ]
    unbounded = CausalMovingAverageFilter().filter_sequence(pts, FilterParams(ma_window=3, max_window_sec=0.0))
    bounded = CausalMovingAverageFilter().filter_sequence(pts, FilterParams(ma_window=3, max_window_sec=20.0))

    # Unbounded drags tb-3 strongly backward (~80m); time-bounded evicts stale points (>20s) -> 0m drag
    assert unbounded[2].displacement_from_raw_m > 50.0
    assert bounded[2].displacement_from_raw_m == 0.0


def test_analysis_api_compare_export_and_authorization(client: TestClient):
    cg_token = login_as(client, "caregiver", "Caregiver123!")
    el_token = login_as(client, "elderly", "Elderly123!")
    cg_hdrs = {"Authorization": f"Bearer {cg_token}"}
    el_hdrs = {"Authorization": f"Bearer {el_token}"}

    dev_id = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "Analysis Test Device", "is_simulated": True},
        headers=cg_hdrs,
    ).json()["id"]

    t0 = datetime.now(timezone.utc) - timedelta(seconds=60)
    for i in range(6):
        client.post(
            "/api/v1/gps/locations",
            json={
                "schema_version": 1,
                "event_id": f"an-evt-{i}",
                "device_id": dev_id,
                "source": "simulated",
                "latitude": 21.0285 + i * 0.0001,
                "longitude": 105.8542 + (0.00003 if i % 2 else 0.0),
                "accuracy_m": 8.0 if i % 2 == 0 else 25.0,
                "recorded_at": (t0 + timedelta(seconds=i * 5)).isoformat(),
            },
            headers=cg_hdrs,
        )

    # Unauthorized user rejected with 403
    unauth = client.post(
        "/api/v1/gps/analysis/compare",
        json={"device_id": dev_id, "algorithms": ["raw", "kalman_adaptive"]},
        headers=el_hdrs,
    )
    assert unauth.status_code == 403

    # Authorized compare returns all 6 algorithms + metrics + ground_truth_notice
    res = client.post(
        "/api/v1/gps/analysis/compare",
        json={
            "device_id": dev_id,
            "algorithms": ["raw", "phase1_rules", "moving_average", "median", "kalman_standard", "kalman_adaptive"],
            "params": {"ma_window": 3, "median_window": 3, "stationary_drift_suppression": False},
        },
        headers=cg_hdrs,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["has_ground_truth"] is False
    assert body["record_count"] == 6
    assert set(body["results"].keys()) == {
        "raw", "phase1_rules", "moving_average", "median", "kalman_standard", "kalman_adaptive"
    }

    # Export CSV & JSON
    csv_res = client.post(
        "/api/v1/gps/analysis/export",
        json={"device_id": dev_id, "algorithms": ["raw", "kalman_adaptive"], "format": "csv"},
        headers=cg_hdrs,
    )
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "kalman_adaptive" in csv_res.text

    json_res = client.post(
        "/api/v1/gps/analysis/export",
        json={"device_id": dev_id, "algorithms": ["raw", "kalman_adaptive"], "format": "json"},
        headers=cg_hdrs,
    )
    assert json_res.status_code == 200
    assert json_res.json()["device_id"] == dev_id


def test_adaptive_kalman_innovation_gating_dampens_multipath_spike():
    """
    Synthetic test: a single 60m multipath spike with misleadingly small reported accuracy (5m)
    must be dampened by Mahalanobis innovation gating (d² > 9.21) instead of yanking the track.
    """
    t0 = datetime(2026, 12, 14, 1, 0, 0, tzinfo=timezone.utc)
    proj = LocalENUProjector(21.0285, 105.8542)
    pts = []
    for i in range(12):
        x = i * 5.0
        y = 0.0
        if i == 7:
            y = 60.0  # 60m lateral multipath jump despite low reported accuracy
        lat, lon = proj.to_wgs84(x, y)
        pts.append(
            FilterInputPoint(
                event_id=f"gate-{i}",
                latitude=lat,
                longitude=lon,
                recorded_at=t0 + timedelta(seconds=i * 3),
                accuracy_m=5.0,
            )
        )

    out = AdaptiveKalmanFilter().filter_sequence(pts, FilterParams())
    spike_out = out[7]
    _, spike_y = proj.to_enu(spike_out.latitude, spike_out.longitude)
    # Without gating, 5m reported accuracy would yank y > 35m; with Mahalanobis gating it stays dampened
    assert abs(spike_y) < 18.0
    assert spike_out.note and "Innovation gating" in spike_out.note


def test_adaptive_kalman_velocity_update_uses_speed_heading():
    """
    Synthetic test: providing reliable speed_mps + heading_deg improves corner tracking
    on a 90-degree turn without instability.
    """
    t0 = datetime(2026, 12, 14, 1, 10, 0, tzinfo=timezone.utc)
    proj = LocalENUProjector(21.0285, 105.8542)
    rng = random.Random(99)
    truth = []
    pts_no_vel = []
    pts_with_vel = []
    x, y = 0.0, 0.0
    for i in range(24):
        if i < 12:
            heading = 90.0  # East
            x += 4.0
        else:
            heading = 0.0  # North (sharp 90-deg turn)
            y += 4.0
        truth.append((x, y))
        nx = x + rng.gauss(0.0, 6.0)
        ny = y + rng.gauss(0.0, 6.0)
        lat, lon = proj.to_wgs84(nx, ny)
        ts = t0 + timedelta(seconds=i * 2)
        pts_no_vel.append(FilterInputPoint(f"nv-{i}", lat, lon, ts, accuracy_m=8.0))
        pts_with_vel.append(
            FilterInputPoint(f"wv-{i}", lat, lon, ts, accuracy_m=8.0, speed_mps=2.0, heading_deg=heading)
        )

    out_no_vel = AdaptiveKalmanFilter().filter_sequence(pts_no_vel, FilterParams())
    out_with_vel = AdaptiveKalmanFilter().filter_sequence(pts_with_vel, FilterParams())

    def rmse(outs):
        return math.sqrt(
            sum(
                (proj.to_enu(o.latitude, o.longitude)[0] - tx) ** 2
                + (proj.to_enu(o.latitude, o.longitude)[1] - ty) ** 2
                for o, (tx, ty) in zip(outs, truth)
            )
            / len(truth)
        )

    assert rmse(out_with_vel) <= rmse(out_no_vel)


def test_rts_smoother_improves_rmse_and_respects_signal_gaps():
    """
    Synthetic Ground-Truth test: Rauch-Tung-Striebel backward smoother (non-causal)
    must achieve lower RMSE than both Raw GPS and forward Adaptive-R Kalman, and
    must NOT smooth across a long signal gap (> 60s).
    """
    truth, noisy_inputs, proj = _build_synthetic_ground_truth_track(seed=12345)
    params = FilterParams()
    fwd = AdaptiveKalmanFilter().filter_sequence(noisy_inputs, params)
    rts = AdaptiveKalmanRTSSmoother().filter_sequence(noisy_inputs, params)

    assert AdaptiveKalmanRTSSmoother.is_causal is False

    def rmse(outs):
        return math.sqrt(
            sum(
                (proj.to_enu(o.latitude, o.longitude)[0] - tx) ** 2
                + (proj.to_enu(o.latitude, o.longitude)[1] - ty) ** 2
                for o, (tx, ty) in zip(outs, truth)
            )
            / len(truth)
        )

    raw_rmse = math.sqrt(
        sum(
            (proj.to_enu(p.latitude, p.longitude)[0] - tx) ** 2
            + (proj.to_enu(p.latitude, p.longitude)[1] - ty) ** 2
            for p, (tx, ty) in zip(noisy_inputs, truth)
        )
        / len(truth)
    )
    fwd_rmse = rmse(fwd)
    rts_rmse = rmse(rts)
    assert rts_rmse < fwd_rmse < raw_rmse

    # Verify RTS never smooths across a 180s signal gap
    t0 = datetime(2026, 12, 14, 2, 0, 0, tzinfo=timezone.utc)
    gap_pts = [
        FilterInputPoint("g-1", 21.02850, 105.85420, t0, accuracy_m=6.0),
        FilterInputPoint("g-2", 21.02855, 105.85420, t0 + timedelta(seconds=5), accuracy_m=6.0),
        # 180s gap and 500m jump -> segment_index must increment and g-2 must NOT be pulled toward g-3
        FilterInputPoint("g-3", 21.03300, 105.85420, t0 + timedelta(seconds=185), accuracy_m=6.0),
        FilterInputPoint("g-4", 21.03305, 105.85420, t0 + timedelta(seconds=190), accuracy_m=6.0),
    ]
    gap_rts = AdaptiveKalmanRTSSmoother().filter_sequence(gap_pts, params)
    assert gap_rts[1].segment_index == 0
    assert gap_rts[2].segment_index == 1
    # g-2 stays near 21.02855 (not pulled 100m+ north toward 21.03300)
    assert haversine_distance_m(gap_rts[1].latitude, gap_rts[1].longitude, 21.02855, 105.85420) < 10.0
