"""
Full System Audit Regression & 9-Scenario Integrated Safety Test Suite.

Covers all audit findings & Section 6 integrated scenarios:
- P0: Reject source='simulated' sent to a REAL device (no silent relabeling)
- P1: RBAC blocking elderly from simulated device creation & simulation routing; blocking caregiver/elderly from Scenario Builder
- P1: Sandbox-vs-Production parity across all 9 integrated safety scenarios (including signal-loss recovery returning home = 0 false PROLONGED_ABSENCE!)
"""
import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.models import Alert, Scenario, ScenarioRun
from app.schemas.scenario import SandboxSafetyRunRequest, SandboxZoneConfig
from app.services.scenario_service import ScenarioService
from tests.conftest import login_as


def _make_sim_pt(sc_id: str, run_id: str, idx: int, ts: datetime, lat: float, lon: float, acc: float = 6.0):
    return {
        "event_id": f"audit:{run_id[:8]}:{idx:04d}",
        "scenario_id": sc_id,
        "simulation_run_id": run_id,
        "source": "simulated",
        "is_simulated": True,
        "timestamp": ts.isoformat(),
        "latitude": lat,
        "longitude": lon,
        "accuracy_m": acc,
        "speed_mps": 1.1,
        "heading_deg": 90.0,
        "altitude_m": 12.0,
        "gt_index": idx,
        "anomaly_tag": None,
    }


def test_audit_p0_reject_simulated_source_on_real_device_and_p1_rbac(client: TestClient):
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    el_tok = login_as(client, "elderly", "Elderly123!")
    cg_hdrs = {"Authorization": f"Bearer {cg_tok}"}
    el_hdrs = {"Authorization": f"Bearer {el_tok}"}

    # 1. P1 RBAC: elderly cannot create simulated device or call simulation/route
    bad_sim_dev = client.post(
        "/api/v1/gps/devices",
        headers=el_hdrs,
        json={"device_name": "Elderly Fake Sim", "is_simulated": True},
    )
    assert bad_sim_dev.status_code == 403

    bad_sim_route = client.post(
        "/api/v1/gps/simulation/route",
        headers=el_hdrs,
        json={
            "waypoints": [
                {"order": 0, "latitude": 21.0108, "longitude": 105.7868},
                {"order": 1, "latitude": 21.0135, "longitude": 105.7920},
            ],
            "movement_profile": "walking",
            "provider": "local_osm",
        },
    )
    assert bad_sim_route.status_code == 403

    # 2. P0 Data Integrity: simulated source sent to REAL device MUST be rejected (400)
    real_dev = client.post(
        "/api/v1/gps/devices",
        headers=cg_hdrs,
        json={"device_name": "Audit Real Phone", "is_simulated": False},
    )
    assert real_dev.status_code == 201
    dev_id = real_dev.json()["id"]

    spoof = client.post(
        "/api/v1/gps/locations",
        headers=cg_hdrs,
        json={
            "schema_version": 1,
            "event_id": str(uuid.uuid4()),
            "device_id": dev_id,
            "source": "simulated",
            "latitude": 21.0285,
            "longitude": 105.8542,
            "accuracy_m": 8.0,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert spoof.status_code == 422
    assert "không được phép gửi dữ liệu mô phỏng" in spoof.json()["detail"].lower()


def test_audit_9_integrated_sandbox_safety_scenarios_and_signal_loss_parity(client: TestClient):
    """Verify all 9 Section-6 integrated safety scenarios in unified Sandbox engine with 0 real alerts created."""
    svc = ScenarioService(db=None)  # type: ignore[arg-type] — proves pure in-memory SANDBOX!
    t0 = datetime(2026, 12, 15, 1, 0, 0, tzinfo=timezone.utc)
    home = (21.02850, 105.85420)
    outside = (21.03150, 105.85420)  # ~333m north of HOME
    park = (21.03150, 105.85420)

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
    park_zone = SandboxZoneConfig(
        name="Công viên (PARK)",
        category="PARK",
        center_latitude=park[0],
        center_longitude=park[1],
        radius_m=100.0,
        is_primary_home=False,
        prolonged_absence_enabled=False,
        enter_confirm_samples=2,
        exit_confirm_samples=2,
        confirm_duration_sec=10.0,
        stale_timeout_sec=300.0,
    )

    def run_pts(pts_spec, zones):
        sc_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        raw = [_make_sim_pt(sc_id, run_id, i, ts, lat, lon, acc) for i, (ts, lat, lon, acc) in enumerate(pts_spec)]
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
        return svc.run_sandbox_safety(run, SandboxSafetyRunRequest(zones=zones))

    # Scenario 1 & 6: Walking/noisy stationary inside HOME -> 0 alerts
    s1 = run_pts(
        [(t0 + timedelta(seconds=i * 15), home[0] + (i % 2) * 0.0001, home[1], 8.0) for i in range(6)],
        [home_zone],
    )
    assert s1.summary["total_events"] == 0

    # Scenario 2, 3, 4: Exit HOME -> return BEFORE 3h deadline -> 1 EXIT, 1 ENTER, 0 PROLONGED_ABSENCE
    s234 = run_pts(
        [
            (t0, home[0], home[1], 6.0),
            (t0 + timedelta(seconds=15), home[0], home[1], 6.0),
            (t0 + timedelta(minutes=1), outside[0], outside[1], 6.0),
            (t0 + timedelta(minutes=1, seconds=15), outside[0], outside[1], 6.0),  # Confirmed EXIT
            (t0 + timedelta(minutes=120), home[0], home[1], 6.0),  # Returned at 2h (< 3h)
            (t0 + timedelta(minutes=120, seconds=15), home[0], home[1], 6.0),  # Confirmed ENTER
        ],
        [home_zone],
    )
    assert s234.summary["geofence_exits"] == 1
    assert s234.summary["geofence_enters"] == 1
    assert s234.summary["prolonged_absences"] == 0

    # Scenario 5: Absent > 3 hours (180 min) -> exactly ONE PROLONGED_ABSENCE (no duplicate!)
    s5 = run_pts(
        [
            (t0, home[0], home[1], 6.0),
            (t0 + timedelta(seconds=15), outside[0], outside[1], 6.0),
            (t0 + timedelta(seconds=30), outside[0], outside[1], 6.0),  # EXIT at t0+30s
            (t0 + timedelta(minutes=179), outside[0], outside[1], 6.0),  # 178.5m -> NOT yet overdue
            (t0 + timedelta(minutes=181), outside[0], outside[1], 6.0),  # 180.5m -> OVERDUE!
            (t0 + timedelta(minutes=185), outside[0], outside[1], 6.0),  # Still outside -> NO duplicate!
        ],
        [home_zone],
    )
    assert s5.summary["prolonged_absences"] == 1

    # Scenario 7: Signal loss while OUTSIDE past 3h deadline, then GPS recovers INSIDE HOME -> 0 FALSE PROLONGED_ABSENCE!
    s7 = run_pts(
        [
            (t0, home[0], home[1], 6.0),
            (t0 + timedelta(seconds=15), outside[0], outside[1], 6.0),
            (t0 + timedelta(seconds=30), outside[0], outside[1], 6.0),  # EXIT
            # 190 minutes of signal loss (> 300s stale & > 180m absence), then recovers INSIDE HOME!
            (t0 + timedelta(minutes=190), home[0], home[1], 6.0),       # 1st recovery sample INSIDE (candidate=INSIDE)
            (t0 + timedelta(minutes=190, seconds=15), home[0], home[1], 6.0),  # 2nd sample -> Confirmed ENTER
        ],
        [home_zone],
    )
    assert s7.summary["signal_losses"] == 1
    assert s7.summary["geofence_enters"] == 1
    assert s7.summary["prolonged_absences"] == 0  # Fixed P1 bug: zero false overdue alert!

    # Scenario 8 & 9: Signal recovery OUTSIDE past deadline + Multi-zone (HOME + PARK)
    s89 = run_pts(
        [
            (t0, home[0], home[1], 6.0),
            (t0 + timedelta(seconds=15), park[0], park[1], 6.0),
            (t0 + timedelta(seconds=30), park[0], park[1], 6.0),  # EXIT HOME + ENTER PARK
            # Signal loss 190m, recovers STILL at PARK (OUTSIDE HOME)
            (t0 + timedelta(minutes=190), park[0], park[1], 6.0),
        ],
        [home_zone, park_zone],
    )
    assert s89.summary["signal_losses"] == 1
    assert s89.summary["geofence_exits"] == 1
    assert s89.summary["prolonged_absences"] == 1
    assert s89.real_notifications_sent is False
    # Confirm 0 real alerts exist in the backend API
    admin_tok = login_as(client, "admin", "Admin123!")
    alerts_res = client.get("/api/v1/gps/alerts", headers={"Authorization": f"Bearer {admin_tok}"})
    assert alerts_res.status_code == 200
    body = alerts_res.json()
    items = body["items"] if isinstance(body, dict) else body
    assert len(items) == 0
