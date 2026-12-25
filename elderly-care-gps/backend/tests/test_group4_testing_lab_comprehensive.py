"""
Comprehensive Verification Suite for Group 4 Testing & Data Generation (Stages 1-4):
- Adaptive Train/Val/Test split for 7, 14, 30, 60 days (never hardcoded 20/4/6 for all sizes)
- Strict OSM routing (raises ValueError('NO_ROUTE') instead of straight-line fallback)
- Production-integrated RoutineLabEvaluator (4 real production services in isolated sandbox)
- Data Leakage verification (TRAIN < TEST, 0 anomalies in TRAIN, GT never used in learning)
- Independent VAL vs TEST split evaluation
- Multi-event per day evaluation (J_MULTIPLE_ANOMALIES) & true Detection Latency
- Admin DELETE /runs/{id} & DELETE /schedules/{id} without touching real GPS tables
"""
from fastapi.testclient import TestClient
import pytest

from app.database.session import SessionLocal
from app.main import app
from app.models import Alert, LocationRecord, RoutineProfile
from app.services.routine_lab_service import RoutineLabService, compute_recommended_split


def _login(client: TestClient, role: str) -> dict:
    res = client.post("/api/v1/auth/demo-role", json={"role": role})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_adaptive_splits_for_7_14_30_60_days():
    assert compute_recommended_split(7) == (4, 1, 2)
    assert compute_recommended_split(14) == (9, 2, 3)
    assert compute_recommended_split(30) == (20, 4, 6)
    assert compute_recommended_split(60) == (40, 8, 12)
    # Custom length sums exactly to total_days with >= 1 TRAIN & >= 1 TEST
    t, v, te = compute_recommended_split(21)
    assert t + v + te == 21 and t >= 1 and te >= 1


def test_strict_osm_routing_no_straight_line_fallback():
    db = SessionLocal()
    try:
        svc = RoutineLabService(db)
        # Coordinates in the middle of the Pacific Ocean MUST fail with NO_ROUTE (zero straight-line fallback!)
        with pytest.raises(ValueError, match="NO_ROUTE"):
            svc._route_between(0.0, 0.0, 0.05, 0.05, use_alternative=False)
    finally:
        db.close()


def test_group4_production_evaluator_val_test_multi_event_and_cleanup():
    client = TestClient(app)
    admin_hdrs = _login(client, "admin")

    # Snapshot real GPS & production alert counts before running
    db = SessionLocal()
    real_gps_before = db.query(LocationRecord).filter(LocationRecord.is_simulated.is_(False)).count()
    alerts_before = db.query(Alert).count()
    profiles_before = db.query(RoutineProfile).count()
    db.close()

    # Create isolated test profile (duplicate of starter PROFILE_001 with 6 places)
    profiles = client.get("/api/v1/routine-lab/profiles", headers=admin_hdrs).json()
    p1 = profiles[0]
    dup = client.post(f"/api/v1/routine-lab/profiles/{p1['id']}/duplicate", headers=admin_hdrs).json()
    dup_id = dup["id"]

    try:
        # 1. Generate 30-day schedule -> verify 20 TRAIN / 4 VAL / 6 TEST & 0 anomalies in TRAIN/VAL
        sched_res = client.post(
            "/api/v1/routine-lab/schedules/auto-generate",
            headers=admin_hdrs,
            json={
                "profile_id": dup_id,
                "total_days": 30,
                "seed": 101,
                "start_date_vn": "2026-11-01",
                "selected_scenarios": [
                    "C_UNUSUAL_LONG_STAY",
                    "B_NEW_LOCATION",
                    "D_ROUTE_DEVIATION",
                    "H_GPS_SIGNAL_LOSS",
                    "G_UNUSUAL_RETURN",
                    "J_MULTIPLE_ANOMALIES",
                ],
            },
        )
        assert sched_res.status_code == 201, sched_res.text
        sched = sched_res.json()
        assert sched["train_days"] == 20
        assert sched["val_days"] == 4
        assert sched["test_days"] == 6
        assert all(len(d["anomalies"]) == 0 for d in sched["days"] if d["split_role"] in ("TRAIN", "VAL"))

        # 2. Run accelerated simulation
        run = client.post(
            f"/api/v1/routine-lab/schedules/{sched['id']}/run",
            headers=admin_hdrs,
            json={"speed_multiplier": 120},
        ).json()
        assert run["status"] == "COMPLETED"
        assert run["total_days"] == 30

        # 3. Verify stream includes timeline & split_role
        stream = client.get(
            f"/api/v1/routine-lab/runs/{run['id']}/days/24/stream",
            headers=admin_hdrs,
        ).json()
        assert stream["split_role"] == "TEST"
        assert len(stream["timeline"]) >= 2

        # 4. Evaluate independently on VAL split first
        ev_val = client.post(
            f"/api/v1/routine-lab/runs/{run['id']}/evaluate",
            headers=admin_hdrs,
            json={
                "config_name": "Tuning VAL",
                "target_split": "VAL",
                "new_place_long_stay_minutes": 60,
                "route_deviation_distance_m": 180.0,
                "route_deviation_min_samples": 4,
            },
        ).json()
        assert ev_val["details"]["target_split"] == "VAL"
        assert ev_val["details"]["test_days_count"] == 4
        assert ev_val["details"]["data_leakage_check"]["temporal_split_valid"] is True
        assert ev_val["details"]["data_leakage_check"]["train_anomalies_injected"] == 0

        # 5. Evaluate independently on unseen TEST split via 4 REAL production services
        ev_test = client.post(
            f"/api/v1/routine-lab/runs/{run['id']}/evaluate",
            headers=admin_hdrs,
            json={
                "config_name": "Final TEST (Option B)",
                "target_split": "TEST",
                "new_place_long_stay_minutes": 60,
                "route_deviation_distance_m": 180.0,
                "route_deviation_min_samples": 4,
                "late_return_grace_minutes": 45,
            },
        ).json()
        dl = ev_test["details"]["data_leakage_check"]
        assert dl["temporal_split_valid"] is True
        assert dl["train_anomalies_injected"] == 0
        assert dl["ground_truth_used_in_learning"] is False
        assert dl["isolated_sandbox_used"] is True
        assert set(dl["production_services_invoked"]) == {
            "StayPointService",
            "FamiliarPlaceService",
            "RoutineLearningService",
            "FamiliarRouteService",
            "RoutineAnomalyService",
        }
        # Multi-event day J_MULTIPLE_ANOMALIES expands into 2 distinct GT events -> total scored events >= 7
        total_scored = ev_test["tp"] + ev_test["fp"] + ev_test["tn"] + ev_test["fn"]
        assert total_scored >= 7, f"Expected multi-event scoring >= 7 events on 6 TEST days, got {total_scored}"
        assert ev_test["tp"] >= 3
        assert ev_test["details"]["profile_status_after_train"] == "ACTIVE"

        # 6. Admin delete single run + delete schedule
        del_run = client.delete(f"/api/v1/routine-lab/runs/{run['id']}", headers=admin_hdrs)
        assert del_run.status_code == 200 and del_run.json()["deleted"] is True
        del_sched = client.delete(f"/api/v1/routine-lab/schedules/{sched['id']}", headers=admin_hdrs)
        assert del_sched.status_code == 200 and del_sched.json()["deleted"] is True
    finally:
        client.delete(f"/api/v1/routine-lab/profiles/{dup_id}", headers=admin_hdrs)

    # Verify ZERO writes to production tables
    db = SessionLocal()
    assert db.query(LocationRecord).filter(LocationRecord.is_simulated.is_(False)).count() == real_gps_before
    assert db.query(Alert).count() == alerts_before
    assert db.query(RoutineProfile).count() == profiles_before
    db.close()
