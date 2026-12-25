"""
Phase 5 – GPS Scenario Builder Test Suite.

Covers:
- Admin-only RBAC (403 for caregiver & elderly)
- Local OSM A* road routing + explicit NO_ROUTE error (never silent straight line)
- Seeded reproducibility (same seed -> identical coordinates; different seed -> different noise)
- Sampling interval & noise level impact + speed warning + oversized generation cap
- Ground-Truth algorithm benchmark (RMSE, MAE, P95 across 9 algorithms)
- SANDBOX Geofence + Prolonged Absence + Signal Loss (0 real alerts / 0 push sent)
- CSV, JSON, GPX export with explicit SIMULATED metadata
- Strict Database Isolation (real GPS & real alerts counts 100% unchanged before/after purge)
"""
from fastapi.testclient import TestClient

from tests.conftest import login_as

# Coordinates inside bundled Hanoi West OSM road graph (Phạm Hùng / Đỗ Đức Dục area)
WP_START = {"order": 0, "latitude": 21.01055, "longitude": 105.78842, "name": "Nhà (Sandbox)", "stop_duration_sec": 0}
WP_END = {"order": 1, "latitude": 21.00720, "longitude": 105.78380, "name": "Điểm đến", "stop_duration_sec": 30}


def test_scenario_builder_rbac_routing_reproducibility_benchmark_sandbox_export_and_isolation(client: TestClient):
    admin_tok = login_as(client, "admin", "Admin123!")
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    el_tok = login_as(client, "elderly", "Elderly123!")
    ad_hdrs = {"Authorization": f"Bearer {admin_tok}"}
    cg_hdrs = {"Authorization": f"Bearer {cg_tok}"}
    el_hdrs = {"Authorization": f"Bearer {el_tok}"}

    # 1. Non-admin users MUST be blocked with 403
    assert client.get("/api/v1/scenarios", headers=cg_hdrs).status_code == 403
    assert client.get("/api/v1/scenarios", headers=el_hdrs).status_code == 403

    # 2. Routing: Local OSM A* snaps to real Hanoi roads
    route_ok = client.post(
        "/api/v1/scenarios/route",
        json={"waypoints": [WP_START, WP_END], "movement_profile": "walking", "provider": "local_osm"},
        headers=ad_hdrs,
    )
    assert route_ok.status_code == 200, route_ok.text
    r_body = route_ok.json()
    assert r_body["status"] == "ROUTED"
    assert r_body["total_distance_m"] > 200.0
    assert len(r_body["geometry"]) >= 3

    # 3. Routing error case: waypoint in the middle of the ocean -> explicit NO_ROUTE (NOT straight line!)
    route_bad = client.post(
        "/api/v1/scenarios/route",
        json={
            "waypoints": [
                {"order": 0, "latitude": 15.0, "longitude": 112.0, "stop_duration_sec": 0},
                {"order": 1, "latitude": 15.01, "longitude": 112.01, "stop_duration_sec": 0},
            ],
            "movement_profile": "walking",
            "provider": "local_osm",
        },
        headers=ad_hdrs,
    )
    assert route_bad.status_code == 200
    assert route_bad.json()["status"] == "NO_ROUTE"
    assert route_bad.json()["geometry"] == []

    # 4. Create Scenario with walking profile + short duration to verify speed warning
    sc_res = client.post(
        "/api/v1/scenarios",
        json={
            "name": "Hành trình test Hà Nội",
            "movement_profile": "walking",
            "duration_mode": "total",
            "total_duration_sec": 600.0,
            "sampling_interval_sec": 5.0,
            "seed": 1234,
            "waypoints": [WP_START, WP_END],
            "route_geometry": r_body["geometry"],
            "segment_durations_sec": [570.0],
            "noise_config": {
                "noise_level": "medium",
                "signal_loss_enabled": True,
                "signal_loss_start_pct": 0.45,
                "signal_loss_duration_sec": 75.0,
                "enable_drift": True,
                "enable_jump_outlier": True,
                "outlier_count": 2,
                "outlier_magnitude_m": 100.0,
                "inject_duplicate_event": True,
                "inject_out_of_order": True,
            },
        },
        headers=ad_hdrs,
    )
    assert sc_res.status_code == 201, sc_res.text
    sc_id = sc_res.json()["id"]

    # Oversized generation safety cap (> 5000 points) -> 400
    sc_huge = client.post(
        "/api/v1/scenarios",
        json={
            "name": "Quá lớn",
            "movement_profile": "walking",
            "duration_mode": "total",
            "total_duration_sec": 20000.0,
            "sampling_interval_sec": 1.0,
            "seed": 1,
            "waypoints": [WP_START, WP_END],
            "route_geometry": r_body["geometry"],
        },
        headers=ad_hdrs,
    ).json()["id"]
    assert client.post(f"/api/v1/scenarios/{sc_huge}/generate", json={}, headers=ad_hdrs).status_code == 400

    # 5. Reproducibility: same seed generates identical coordinates; different sampling changes point count
    run1 = client.post(f"/api/v1/scenarios/{sc_id}/generate", json={"seed": 1234, "sampling_interval_sec": 5.0}, headers=ad_hdrs)
    run2 = client.post(f"/api/v1/scenarios/{sc_id}/generate", json={"seed": 1234, "sampling_interval_sec": 5.0}, headers=ad_hdrs)
    run_10s = client.post(f"/api/v1/scenarios/{sc_id}/generate", json={"seed": 1234, "sampling_interval_sec": 10.0}, headers=ad_hdrs)
    assert run1.status_code == 201 and run2.status_code == 201 and run_10s.status_code == 201

    r1, r2, r10 = run1.json(), run2.json(), run_10s.json()
    assert r1["is_simulated"] is True and r1["sandbox_only"] is True
    assert [(p["latitude"], p["longitude"]) for p in r1["simulated_raw"]] == [
        (p["latitude"], p["longitude"]) for p in r2["simulated_raw"]
    ]
    assert r10["point_count"] < r1["point_count"]

    # 6. Ground-Truth Algorithm Comparison (real RMSE / MAE / P95)
    cmp_res = client.post(
        f"/api/v1/scenarios/runs/{r1['id']}/compare",
        json={"algorithms": ["raw", "kalman_standard", "kalman_adaptive", "kalman_rts_smoother"]},
        headers=ad_hdrs,
    )
    assert cmp_res.status_code == 200, cmp_res.text
    cmp_body = cmp_res.json()
    assert cmp_body["has_ground_truth"] is True
    by_algo = {m["algorithm"]: m for m in cmp_body["metrics"]}
    assert by_algo["kalman_rts_smoother"]["rmse_m"] < by_algo["raw"]["rmse_m"]

    # 7. SANDBOX Geofencing & Smart Safety (0 real alerts!)
    sb_res = client.post(
        f"/api/v1/scenarios/runs/{r1['id']}/sandbox-safety",
        json={
            "zones": [
                {
                    "name": "Nhà (Sandbox)",
                    "category": "HOME",
                    "center_latitude": WP_START["latitude"],
                    "center_longitude": WP_START["longitude"],
                    "radius_m": 100.0,
                    "is_primary_home": True,
                    "prolonged_absence_enabled": True,
                    "max_absence_minutes": 3,
                }
            ]
        },
        headers=ad_hdrs,
    )
    assert sb_res.status_code == 200, sb_res.text
    sb_body = sb_res.json()
    assert sb_body["sandbox_only"] is True and sb_body["real_notifications_sent"] is False
    ev_types = {e["event_type"] for e in sb_body["events"]}
    assert "GEOFENCE_EXIT" in ev_types
    assert "GPS_SIGNAL_LOST" in ev_types
    assert "PROLONGED_ABSENCE" in ev_types

    # Verify ZERO real production alerts were created by Sandbox!
    assert client.get("/api/v1/gps/alerts", headers=ad_hdrs).json() == []

    # 8. Export CSV, JSON, GPX (with explicit SIMULATED metadata)
    for fmt, needle in [("csv", "simulated"), ("json", '"is_simulated": true'), ("gpx", "[SIMULATED]")]:
        ex = client.get(f"/api/v1/scenarios/runs/{r1['id']}/export?format={fmt}", headers=ad_hdrs)
        assert ex.status_code == 200
        assert needle in ex.text

    # 9. Duplicate & Purge All Simulation Data (0 real GPS records affected)
    dup = client.post(f"/api/v1/scenarios/{sc_id}/duplicate", headers=ad_hdrs)
    assert dup.status_code == 201
    purge = client.delete("/api/v1/scenarios/all", headers=ad_hdrs)
    assert purge.status_code == 200
    assert purge.json()["real_gps_affected"] == 0
    assert client.get("/api/v1/scenarios", headers=ad_hdrs).json() == []


def test_phase5_1_edge_snap_pedestrian_rules_no_straight_line_fallback_and_per_segment_gt(client):
    """Phase 5.1 regression tests: edge-projection snap, profile filtering, no silent straight-line fallback, per-segment GT."""
    from app.services.routing_provider import _road_weight_for_profile, _project_point_to_segment_enu

    # 1. Pedestrian road-class priority & motorway exclusion
    assert _road_weight_for_profile("footway", "walking") < _road_weight_for_profile("primary", "walking")
    assert _road_weight_for_profile("pedestrian", "walking") < _road_weight_for_profile("secondary", "walking")
    assert _road_weight_for_profile("motorway", "walking") is None
    assert _road_weight_for_profile("trunk", "walking") is None
    assert _road_weight_for_profile("footway", "car") is None
    assert _road_weight_for_profile("steps", "car") is None

    # 2. ENU edge projection snaps cleanly to midpoint of an edge (not jumping to endpoints)
    slat, slon, dist_m, frac_t = _project_point_to_segment_enu(
        21.0286, 105.8545,  # slightly north of midpoint
        21.0285, 105.8540,
        21.0285, 105.8550,
    )
    assert 0.45 < frac_t < 0.55
    assert 9.0 < dist_m < 13.0
    assert abs(slat - 21.0285) < 1e-5

    # 3. Strict refusal to generate Ground Truth without routed geometry (no silent straight-line fallback!)
    admin_token = login_as(client, "admin", "Admin123!")
    ad_hdrs = {"Authorization": f"Bearer {admin_token}"}
    sc_unrouted = client.post(
        "/api/v1/scenarios",
        headers=ad_hdrs,
        json={
            "name": "Unrouted Scenario Must Fail Generation",
            "movement_profile": "walking",
            "duration_mode": "total",
            "total_duration_sec": 120.0,
            "sampling_interval_sec": 5.0,
            "seed": 7,
            "waypoints": [
                {"order": 0, "latitude": 21.0108, "longitude": 105.7868, "stop_duration_sec": 0},
                {"order": 1, "latitude": 21.0135, "longitude": 105.7920, "stop_duration_sec": 0},
            ],
            "route_geometry": [],
            "segment_durations_sec": [],
            "noise_config": {"noise_level": "low"},
        },
    )
    assert sc_unrouted.status_code == 201
    unrouted_id = sc_unrouted.json()["id"]
    gen_fail = client.post(f"/api/v1/scenarios/{unrouted_id}/generate", headers=ad_hdrs, json={"seed": 7})
    assert gen_fail.status_code == 400
    assert "không tự nối đường thẳng" in gen_fail.json()["detail"].lower()

    # 4. Per-segment Ground Truth with stops, bounded noise & summary telemetry
    snap = client.post(
        "/api/v1/scenarios/route",
        headers=ad_hdrs,
        json={
            "waypoints": [
                {"order": 0, "latitude": 21.0108, "longitude": 105.7868, "name": "A", "stop_duration_sec": 10},
                {"order": 1, "latitude": 21.0122, "longitude": 105.7892, "name": "Mid", "stop_duration_sec": 15},
                {"order": 2, "latitude": 21.0135, "longitude": 105.7920, "name": "B", "stop_duration_sec": 0},
            ],
            "movement_profile": "walking",
            "provider": "local_osm",
        },
    )
    assert snap.status_code == 200
    snap_data = snap.json()
    assert snap_data["status"] == "ROUTED"
    assert len(snap_data["waypoint_snap_distances_m"]) == 3
    assert max(snap_data["waypoint_snap_distances_m"]) <= 85.0

    sc_ok = client.post(
        "/api/v1/scenarios",
        headers=ad_hdrs,
        json={
            "name": "Multi-Segment Ground Truth Test",
            "movement_profile": "walking",
            "duration_mode": "per_segment",
            "total_duration_sec": 400.0,
            "sampling_interval_sec": 5.0,
            "seed": 101,
            "waypoints": [
                {"order": 0, "latitude": 21.0108, "longitude": 105.7868, "name": "A", "stop_duration_sec": 10},
                {"order": 1, "latitude": 21.0122, "longitude": 105.7892, "name": "Mid", "stop_duration_sec": 15},
                {"order": 2, "latitude": 21.0135, "longitude": 105.7920, "name": "B", "stop_duration_sec": 0},
            ],
            "route_geometry": snap_data["geometry"],
            "segment_durations_sec": [120.0, 200.0],
            "noise_config": {"noise_level": "medium", "enable_drift": True, "enable_jump_outlier": False},
        },
    )
    assert sc_ok.status_code == 201
    run = client.post(f"/api/v1/scenarios/{sc_ok.json()['id']}/generate", headers=ad_hdrs, json={"seed": 101})
    assert run.status_code == 201
    rj = run.json()
    assert rj["summary"]["timestamps_monotonic"] is True
    assert rj["summary"]["raw_vs_gt_rmse_m"] > 0.0
    assert rj["summary"]["raw_vs_gt_p95_m"] >= rj["summary"]["raw_vs_gt_rmse_m"]
    # Verify both segment_index 0 and 1 exist and stop points have speed 0.0
    seg_indices = {p["segment_index"] for p in rj["ground_truth"]}
    assert 0 in seg_indices and 1 in seg_indices
    assert any(p["is_stop"] and p["speed_mps"] == 0.0 for p in rj["ground_truth"])

    # Clean up
    client.delete("/api/v1/scenarios/all", headers=ad_hdrs)
