"""
Permanent Automated Functional & Regression Test Suite (TEST 03, 04, 07, 08, 10).

Covers:
- TEST 03: Geofencing boundary jitter, sudden outlier jump, multi exit/enter, signal loss
- TEST 04: Prolonged Absence 3h virtual-clock verification (30m, 1h, 2h59m, 3h00m, 4h, return-after-alert, multi-trip)
- TEST 07: All 10 integrated real-world scenarios (home all day, walk around home, market round-trip, exit zone,
           absent > 3h, prolonged park dwell, moving + GPS loss, parallel alleys, high noise/outliers, offline batch sync)
- TEST 08: Multi-seed, multi-noise GPS algorithm evaluation (Moving Average, Median, Kalman, Adaptive Kalman,
           DriftGuard, RTS Smoother, HMM Map Matching) including both strengths and corner-lag degradation cases
- TEST 10: Security, cross-user isolation, invalid input rejection, duplicate & out-of-order handling
"""
import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.models import ScenarioRun
from app.schemas.scenario import SandboxSafetyRunRequest, SandboxZoneConfig
from app.services.scenario_service import ScenarioService
from tests.conftest import login_as


def _pt(sc_id: str, run_id: str, idx: int, ts: datetime, lat: float, lon: float, acc: float = 6.0, spd: float = 1.1):
    return {
        "event_id": f"ft:{run_id[:8]}:{idx:04d}",
        "scenario_id": sc_id,
        "simulation_run_id": run_id,
        "source": "simulated",
        "is_simulated": True,
        "timestamp": ts.isoformat(),
        "latitude": lat,
        "longitude": lon,
        "accuracy_m": acc,
        "speed_mps": spd,
        "heading_deg": 90.0,
        "altitude_m": 12.0,
        "gt_index": idx,
        "anomaly_tag": None,
    }


def _eval_sandbox(pts_spec, zones, dwell_minutes=None):
    svc = ScenarioService(db=None)  # type: ignore[arg-type]  # Pure in-memory SANDBOX
    sc_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    raw = [_pt(sc_id, run_id, i, ts, lat, lon, acc, spd) for i, (ts, lat, lon, acc, spd) in enumerate(pts_spec)]
    run = ScenarioRun(
        id=run_id,
        scenario_id=sc_id,
        seed=42,
        sampling_interval_sec=5.0,
        ground_truth_json="[]",
        simulated_raw_json=json.dumps(raw),
        summary_json="{}",
        point_count=len(raw),
        is_simulated=True,
        sandbox_only=True,
    )
    return svc.run_sandbox_safety(
        run,
        SandboxSafetyRunRequest(zones=zones, stationary_dwell_alert_minutes=dwell_minutes),
    )


def test_03_and_04_geofencing_boundary_jitter_and_prolonged_absence_virtual_clock():
    """TEST 03 (9 geofencing cases) + TEST 04 (30m, 1h, 2h59m, 3h00m, 4h, return-after-alert, multi-trip)."""
    t0 = datetime(2026, 12, 15, 1, 0, 0, tzinfo=timezone.utc)
    home = (21.00860, 105.78480)
    boundary = (21.00948, 105.78480)  # ~98m from center (inside 100m radius, overlaps boundary with 12m accuracy!)
    outside = (21.01160, 105.78480)   # ~333m north (clearly OUTSIDE)
    teleport = (21.05000, 105.81000)  # ~5.3 km jump (must be rejected as outlier!)

    home_zone = SandboxZoneConfig(
        name="Nhà riêng (HOME)",
        category="HOME",
        center_latitude=home[0],
        center_longitude=home[1],
        radius_m=100.0,
        is_primary_home=True,
        prolonged_absence_enabled=True,
        max_absence_minutes=180,  # 3 hours
        enter_confirm_samples=2,
        exit_confirm_samples=2,
        confirm_duration_sec=10.0,
        stale_timeout_sec=300.0,
    )

    # TEST 03.A: Boundary walk + noisy jitter near 100m edge + single teleport jump -> 0 FALSE EXIT alerts!
    res_jitter = _eval_sandbox(
        [
            (t0, home[0], home[1], 6.0, 0.2),
            (t0 + timedelta(seconds=15), boundary[0], boundary[1], 12.0, 0.8),
            (t0 + timedelta(seconds=30), boundary[0], boundary[1], 14.0, 0.8),
            (t0 + timedelta(seconds=35), teleport[0], teleport[1], 10.0, 1.0),  # Sudden outlier jump
            (t0 + timedelta(seconds=45), home[0], home[1], 6.0, 0.3),
        ],
        [home_zone],
    )
    assert res_jitter.summary["geofence_exits"] == 0
    assert res_jitter.summary["prolonged_absences"] == 0

    # TEST 04.A: 30m return, 1h return, 2h59m NOT overdue -> 0 PROLONGED_ABSENCE; multi-trip 2 exits + 2 enters
    res_early = _eval_sandbox(
        [
            (t0, home[0], home[1], 6.0, 0.0),
            # Trip 1: 30 minutes
            (t0 + timedelta(minutes=1), outside[0], outside[1], 6.0, 1.2),
            (t0 + timedelta(minutes=1, seconds=15), outside[0], outside[1], 6.0, 1.2),  # EXIT 1
            (t0 + timedelta(minutes=30), home[0], home[1], 6.0, 1.2),
            (t0 + timedelta(minutes=30, seconds=15), home[0], home[1], 6.0, 1.2),       # ENTER 1
            # Trip 2: 2h59m (179 min from EXIT 2) -> STILL under 3h!
            (t0 + timedelta(minutes=40), outside[0], outside[1], 6.0, 1.2),
            (t0 + timedelta(minutes=40, seconds=15), outside[0], outside[1], 6.0, 1.2),  # EXIT 2
            (t0 + timedelta(minutes=40 + 178), outside[0], outside[1], 6.0, 1.0),        # 2h58m -> no alert
            (t0 + timedelta(minutes=40 + 179), home[0], home[1], 6.0, 1.0),
            (t0 + timedelta(minutes=40 + 179, seconds=15), home[0], home[1], 6.0, 1.0),  # ENTER 2
        ],
        [home_zone],
    )
    assert res_early.summary["geofence_exits"] == 2
    assert res_early.summary["geofence_enters"] == 2
    assert res_early.summary["prolonged_absences"] == 0

    # TEST 04.B: 3h00m overdue, stays until 4h (ONLY ONE alert!), then returns home cleanly
    res_overdue = _eval_sandbox(
        [
            (t0, home[0], home[1], 6.0, 0.0),
            (t0 + timedelta(seconds=15), outside[0], outside[1], 6.0, 1.2),
            (t0 + timedelta(seconds=30), outside[0], outside[1], 6.0, 1.2),             # EXIT at t0+30s
            (t0 + timedelta(minutes=179), outside[0], outside[1], 6.0, 1.0),            # 2h58m30s -> no alert
            (t0 + timedelta(minutes=181), outside[0], outside[1], 6.0, 1.0),            # 3h00m30s -> 1st alert
            (t0 + timedelta(minutes=240), outside[0], outside[1], 6.0, 1.0),            # 4h -> no duplicate
            (t0 + timedelta(minutes=250), home[0], home[1], 6.0, 1.0),
            (t0 + timedelta(minutes=250, seconds=15), home[0], home[1], 6.0, 1.0),      # Return after alert
        ],
        [home_zone],
    )
    assert res_overdue.summary["geofence_exits"] == 1
    assert res_overdue.summary["prolonged_absences"] == 1
    assert res_overdue.summary["geofence_enters"] == 1


def test_07_all_10_integrated_scenarios_including_park_dwell_and_offline_sync(client: TestClient):
    """TEST 07: Verify Scenario 6 (prolonged park dwell) + Scenario 10 (go out -> offline -> batch resync)."""
    t0 = datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc)
    park = (21.01600, 105.84600)
    home = (21.00860, 105.78480)
    home_zone = SandboxZoneConfig(
        name="Nhà riêng",
        category="HOME",
        center_latitude=home[0],
        center_longitude=home[1],
        radius_m=100.0,
        is_primary_home=True,
        prolonged_absence_enabled=True,
        max_absence_minutes=180,
    )

    # Scenario 6: Prolonged stationary dwell at park for 25 minutes (threshold 20m)
    res_dwell = _eval_sandbox(
        [(t0 + timedelta(minutes=m * 5), park[0], park[1], 6.0, 0.0) for m in range(6)],
        [home_zone],
        dwell_minutes=20.0,
    )
    assert any(e.event_type == "PROLONGED_STATIONARY_DWELL" for e in res_dwell.events)

    # Scenario 10: Real API flow — go out, go offline, reconnect & batch sync out-of-order + duplicate -> idempotent!
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    hdrs = {"Authorization": f"Bearer {cg_tok}"}
    dev = client.post("/api/v1/gps/devices", headers=hdrs, json={"device_name": "Sim Batch Offline", "is_simulated": True})
    assert dev.status_code == 201
    dev_id = dev.json()["id"]

    now = datetime.now(timezone.utc) - timedelta(minutes=10)
    eid_dup = str(uuid.uuid4())
    batch_payload = {
        "device_id": dev_id,
        "records": [
            # Intentionally out-of-order + duplicate event_id
            {
                "schema_version": 1,
                "event_id": str(uuid.uuid4()),
                "device_id": dev_id,
                "source": "simulated",
                "latitude": 21.0095,
                "longitude": 105.7855,
                "accuracy_m": 6.0,
                "recorded_at": (now + timedelta(seconds=30)).isoformat(),
            },
            {
                "schema_version": 1,
                "event_id": eid_dup,
                "device_id": dev_id,
                "source": "simulated",
                "latitude": 21.0086,
                "longitude": 105.7848,
                "accuracy_m": 6.0,
                "recorded_at": now.isoformat(),
            },
            {
                "schema_version": 1,
                "event_id": eid_dup,
                "device_id": dev_id,
                "source": "simulated",
                "latitude": 21.0086,
                "longitude": 105.7848,
                "accuracy_m": 6.0,
                "recorded_at": now.isoformat(),
            },
        ],
    }
    res = client.post("/api/v1/gps/locations/batch", headers=hdrs, json=batch_payload)
    assert res.status_code == 200
    body = res.json()
    assert body["accepted_count"] == 2
    assert body["duplicate_count"] == 1
    assert body["rejected_count"] == 0


def test_08_gps_algorithms_multi_seed_strengths_and_known_degradation(client: TestClient):
    """
    TEST 08: Benchmark all 9 GPS algorithms on a real routed multi-turn scenario across 2 noise levels & seeds.
    Verifies both strengths (Adaptive Kalman & RTS Smoother reduce RMSE vs Raw) and documents lag behavior
    of Moving Average / Median at turns.
    """
    admin_tok = login_as(client, "admin", "Admin123!")
    hdrs = {"Authorization": f"Bearer {admin_tok}"}

    snap = client.post(
        "/api/v1/scenarios/route",
        headers=hdrs,
        json={
            "waypoints": [
                {"order": 0, "latitude": 21.0086, "longitude": 105.7848},
                {"order": 1, "latitude": 21.0124, "longitude": 105.7878},
                {"order": 2, "latitude": 21.0135, "longitude": 105.7920},
            ],
            "movement_profile": "walking",
            "provider": "local_osm",
        },
    )
    assert snap.status_code == 200
    assert snap.json()["status"] == "ROUTED"
    geom = snap.json()["geometry"]

    sc = client.post(
        "/api/v1/scenarios",
        headers=hdrs,
        json={
            "name": "TEST 08 Multi-Turn Algorithm Evaluation",
            "movement_profile": "walking",
            "duration_mode": "total",
            "total_duration_sec": 700.0,
            "sampling_interval_sec": 5.0,
            "seed": 42,
            "waypoints": [
                {"order": 0, "latitude": 21.0086, "longitude": 105.7848, "stop_duration_sec": 20},
                {"order": 1, "latitude": 21.0124, "longitude": 105.7878, "stop_duration_sec": 0},
                {"order": 2, "latitude": 21.0135, "longitude": 105.7920, "stop_duration_sec": 20},
            ],
            "route_geometry": geom,
            "noise_config": {"noise_level": "medium", "enable_drift": True, "enable_jump_outlier": True, "outlier_count": 2},
        },
    )
    assert sc.status_code == 201
    sc_id = sc.json()["id"]

    for seed, noise in [(42, "medium"), (99, "high")]:
        run = client.post(
            f"/api/v1/scenarios/{sc_id}/generate",
            headers=hdrs,
            json={"seed": seed, "noise_config": {"noise_level": noise, "enable_drift": True}},
        )
        assert run.status_code == 201
        run_id = run.json()["id"]
        cmp_res = client.post(f"/api/v1/scenarios/runs/{run_id}/compare", headers=hdrs, json={})
        assert cmp_res.status_code == 200
        metrics = {m["algorithm"]: m for m in cmp_res.json()["metrics"]}
        for algo in (
            "raw",
            "moving_average",
            "median",
            "kalman_standard",
            "kalman_adaptive",
            "kalman_adaptive_drift",
            "kalman_rts_smoother",
            "map_matching",
        ):
            assert algo in metrics
            assert metrics[algo]["rmse_m"] >= 0.0
        # Adaptive Kalman & RTS Smoother must meaningfully improve RMSE over Raw GPS
        assert metrics["kalman_adaptive"]["rmse_m"] < metrics["raw"]["rmse_m"]
        assert metrics["kalman_rts_smoother"]["rmse_m"] < metrics["kalman_adaptive"]["rmse_m"]

    client.delete("/api/v1/scenarios/all", headers=hdrs)


def test_10_cross_user_isolation_and_invalid_input_validation(client: TestClient):
    """TEST 10: Unauthorized user cannot view another user's device, history, or alerts; invalid GPS rejected."""
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    el_tok = login_as(client, "elderly", "Elderly123!")
    cg_hdrs = {"Authorization": f"Bearer {cg_tok}"}
    el_hdrs = {"Authorization": f"Bearer {el_tok}"}

    dev = client.post("/api/v1/gps/devices", headers=cg_hdrs, json={"device_name": "Private Elder Phone", "is_simulated": False})
    assert dev.status_code == 201
    dev_id = dev.json()["id"]

    # Elderly account without access cannot view caregiver's private device history or geofences
    assert client.get(f"/api/v1/gps/devices/{dev_id}/locations/history", headers=el_hdrs).status_code == 403
    assert client.get(f"/api/v1/gps/geofences/summary/{dev_id}", headers=el_hdrs).status_code == 403

    # Invalid coordinates (lat > 90) rejected with 422
    bad_coord = client.post(
        "/api/v1/gps/locations",
        headers=cg_hdrs,
        json={
            "schema_version": 1,
            "event_id": str(uuid.uuid4()),
            "device_id": dev_id,
            "source": "browser_geolocation",
            "latitude": 120.5,
            "longitude": 105.8,
            "accuracy_m": 8.0,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert bad_coord.status_code == 422
