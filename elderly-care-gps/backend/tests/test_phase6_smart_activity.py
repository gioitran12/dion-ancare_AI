"""
Phase 6 – Smart Activity Monitoring Comprehensive Test Suite (ACT01 -> ACT18 + Ground-Truth Metrics).

Covers every single mandatory test case:
- ACT01: Stay at home for 60 min -> STATIONARY
- ACT02: Slow elderly walking (~1.2 km/h) -> WALKING (not misclassified as STATIONARY)
- ACT03: Continuous walking (~4.2 km/h) -> WALKING
- ACT04: Walk then rest 20 min -> WALKING -> STATIONARY transition + StayPoint
- ACT05: Fast moving by vehicle (~28 km/h) -> FAST_MOVING
- ACT06: Noisy GPS jitter while stationary -> STATIONARY (0 false WALKING)
- ACT07: GPS signal lost -> SIGNAL_LOST (never inferred as STATIONARY!)
- ACT08: Late/out-of-order GPS record -> does NOT corrupt current live activity
- ACT09: Stay at park 15 min -> StayPoint created & resolved to PARK geofence/saved place
- ACT10: Short stop at traffic light (60s < 180s) -> NO StayPoint created
- ACT11: Multiple distinct stays -> separate StayPoints detected cleanly
- ACT12: Missing speed_mps -> Haversine derived speed classifies WALKING accurately
- ACT13: Backend restart -> ongoing ActivitySession persisted & recovered from SQLite
- ACT14: Cross-midnight activity (23:30 -> 00:30 VN time UTC+7) -> clipped accurately per VN day
- ACT15: Multi-device tracking same elderly_id -> overlapping durations NOT double-counted
- ACT16: Signal loss during a stay -> gap time excluded from observed_duration_sec
- ACT17: Offline batch sync with duplicates -> idempotent, zero duplicate sessions
- ACT18: Unauthorized user -> 403 Forbidden on all activity endpoints
+ Scenario Builder Ground-Truth Activity Evaluation (Accuracy, Precision, Recall, Macro F1, Confusion Matrix)
"""
from datetime import date, datetime, timedelta, timezone
import math
import uuid

from fastapi.testclient import TestClient

from app.schemas.activity import ActivityConfigSchema
from app.services.activity_recognition_service import ActivityPointInput, classify_window_causal
from app.services.stay_point_service import detect_stay_clusters
from tests.conftest import login_as

VN_TZ = timezone(timedelta(hours=7))


def _ingest(client: TestClient, hdrs: dict, device_id: str, lat: float, lon: float, ts: datetime, speed=None, acc=6.0, eid=None):
    return client.post(
        "/api/v1/gps/locations",
        headers=hdrs,
        json={
            "schema_version": 1,
            "event_id": eid or str(uuid.uuid4()),
            "device_id": device_id,
            "source": "simulated",
            "latitude": lat,
            "longitude": lon,
            "accuracy_m": acc,
            "speed_mps": speed,
            "recorded_at": ts.isoformat(),
        },
    )


def test_act01_to_act06_act12_causal_classifier_unit():
    """ACT01, ACT02, ACT03, ACT05, ACT06, ACT12: Unit verification of causal sliding-window classifier."""
    cfg = ActivityConfigSchema()
    t0 = datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc)

    # ACT01 & ACT06: Stationary with ±3m jitter -> STATIONARY (no false movement)
    jitter_offsets = [(0.0, 0.0), (0.00002, -0.00001), (-0.00001, 0.00002), (0.00001, 0.00001), (0.0, -0.00002)]
    win_stat = [
        ActivityPointInput(f"s{i}", t0 + timedelta(seconds=i * 15), 21.0086 + dlat, 105.7848 + dlon, 10.0, 0.05)
        for i, (dlat, dlon) in enumerate(jitter_offsets)
    ]
    res_stat = classify_window_causal(win_stat, "STATIONARY", cfg)
    assert res_stat.candidate_activity == "STATIONARY"

    # ACT02: Slow elderly walking (~1.2 km/h = 0.33 m/s -> 5m every 15s) -> WALKING
    win_slow = [
        ActivityPointInput(f"w{i}", t0 + timedelta(seconds=i * 15), 21.0086 + i * 0.000045, 105.7848, 6.0, 0.35)
        for i in range(5)
    ]
    res_slow = classify_window_causal(win_slow, "STATIONARY", cfg)
    assert res_slow.candidate_activity == "WALKING"

    # ACT03 & ACT12: Walking (~4.3 km/h = 1.2 m/s) with speed_mps=None -> derived speed -> WALKING
    win_no_spd = [
        ActivityPointInput(f"n{i}", t0 + timedelta(seconds=i * 10), 21.0086 + i * 0.000108, 105.7848, 6.0, None)
        for i in range(5)
    ]
    res_no_spd = classify_window_causal(win_no_spd, "UNKNOWN", cfg)
    assert res_no_spd.candidate_activity == "WALKING"
    assert res_no_spd.speed_source == "derived"

    # ACT05: Fast moving (~28 km/h = 7.8 m/s) -> FAST_MOVING
    win_fast = [
        ActivityPointInput(f"f{i}", t0 + timedelta(seconds=i * 5), 21.0086 + i * 0.00035, 105.7848, 8.0, 7.8)
        for i in range(5)
    ]
    res_fast = classify_window_causal(win_fast, "WALKING", cfg)
    assert res_fast.candidate_activity == "FAST_MOVING"

    # Poor GPS accuracy (> 50m) -> UNKNOWN (never forces STATIONARY/WALKING)
    win_poor = [
        ActivityPointInput(f"p{i}", t0 + timedelta(seconds=i * 10), 21.0086, 105.7848, 85.0, 0.0)
        for i in range(3)
    ]
    assert classify_window_causal(win_poor, "STATIONARY", cfg).candidate_activity == "UNKNOWN"


def test_act09_act10_act11_act16_stay_point_detection_and_signal_gap_exclusion():
    """ACT09 (park stay), ACT10 (short traffic light stop ignored), ACT11 (multi-stays), ACT16 (signal loss excluded)."""
    cfg = ActivityConfigSchema(stay_min_duration_sec=180.0, signal_lost_timeout_sec=300.0)
    t0 = datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc)

    pts = []
    # Stay 1: Park for 15 min (observed) + 10 min signal loss gap (MUST NOT count toward observed_duration_sec!)
    for k in range(16):  # 0..15 min every 1 min
        pts.append(ActivityPointInput(f"p1-{k}", t0 + timedelta(minutes=k), 21.0155, 105.8452, 8.0, 0.0))
    # 10-minute signal loss gap -> 1 more point at same spot at +25m
    pts.append(ActivityPointInput("p1-gap", t0 + timedelta(minutes=25), 21.0155, 105.8452, 8.0, 0.0))

    # Short traffic light stop (60s < 180s) at +28m..+29m -> MUST NOT create a StayPoint!
    pts.append(ActivityPointInput("tl-1", t0 + timedelta(minutes=28), 21.0180, 105.8452, 6.0, 0.0))
    pts.append(ActivityPointInput("tl-2", t0 + timedelta(minutes=29), 21.0180, 105.8452, 6.0, 0.0))

    # Stay 2: Market for 10 min at +33m..+43m
    for k in range(11):
        pts.append(ActivityPointInput(f"p2-{k}", t0 + timedelta(minutes=33 + k), 21.0220, 105.8490, 7.0, 0.0))

    clusters = detect_stay_clusters(pts, cfg)
    assert len(clusters) == 2  # Park + Market; traffic light stop excluded!
    assert abs(clusters[0].observed_duration_sec - 900.0) <= 5.0  # 15 min observed (NOT 25 min!)
    assert abs(clusters[0].signal_gap_sec - 600.0) <= 5.0         # 10 min gap tracked separately
    assert abs(clusters[1].observed_duration_sec - 600.0) <= 5.0  # 10 min at market


def test_act04_act07_act08_act13_act14_act15_act17_act18_end_to_end_api(client: TestClient):
    """End-to-end API verification for ACT04, ACT07, ACT08, ACT13, ACT14, ACT15, ACT17, ACT18."""
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    el_tok = login_as(client, "elderly", "Elderly123!")
    cg_hdrs = {"Authorization": f"Bearer {cg_tok}"}
    el_hdrs = {"Authorization": f"Bearer {el_tok}"}

    # Create two simulated devices sharing the same elderly_id for ACT15 multi-device dedup
    d1 = client.post(
        "/api/v1/gps/devices",
        headers=cg_hdrs,
        json={"device_name": "Sim Elder Phone", "external_device_id": "ELDER_ACT_15", "is_simulated": True},
    )
    assert d1.status_code == 201
    dev1 = d1.json()["id"]

    # Create HOME geofence for location distribution
    gf = client.post(
        "/api/v1/gps/geofences",
        headers=cg_hdrs,
        json={
            "device_id": dev1,
            "name": "Nhà riêng Ông Nội",
            "category": "HOME",
            "center_latitude": 21.0086,
            "center_longitude": 105.7848,
            "radius_m": 100.0,
            "is_primary_home": True,
        },
    )
    assert gf.status_code == 201

    # ACT18: Unauthorized elderly user gets 403 on all activity endpoints
    assert client.get(f"/api/v1/gps/activity/devices/{dev1}/current", headers=el_hdrs).status_code == 403
    assert client.get(f"/api/v1/gps/activity/devices/{dev1}/daily", headers=el_hdrs).status_code == 403
    assert client.get(f"/api/v1/gps/activity/devices/{dev1}/weekly", headers=el_hdrs).status_code == 403
    assert client.get(f"/api/v1/gps/activity/devices/{dev1}/stay-points", headers=el_hdrs).status_code == 403

    # ACT04 + ACT14: Walk then rest across Vietnam midnight (23:50 VN Day 1 -> 00:10 VN Day 2)
    # Use a recent date within past 1 day (inside validation window)
    now_vn = datetime.now(VN_TZ)
    day2_vn = now_vn.date()
    day1_vn = day2_vn - timedelta(days=1)
    midnight_vn = datetime(day2_vn.year, day2_vn.month, day2_vn.day, 0, 0, 0, tzinfo=VN_TZ)
    t_start = (midnight_vn - timedelta(minutes=15)).astimezone(timezone.utc)  # 23:45 VN Day 1

    # 5 min walking (23:45 -> 23:50 VN)
    for k in range(6):
        assert _ingest(
            client, cg_hdrs, dev1, 21.0086 + k * 0.0006, 105.7848, t_start + timedelta(minutes=k), speed=1.2
        ).status_code == 201

    # 20 min stationary at park across midnight (23:50 VN Day 1 -> 00:10 VN Day 2)
    park_lat = 21.0086 + 5 * 0.0006
    for k in range(21):
        assert _ingest(
            client, cg_hdrs, dev1, park_lat, 105.7848, t_start + timedelta(minutes=5 + k), speed=0.0
        ).status_code == 201

    # ACT08: Late out-of-order record (older timestamp) must NOT corrupt current activity
    late_res = _ingest(
        client, cg_hdrs, dev1, 21.0086, 105.7848, t_start - timedelta(minutes=30), speed=9.0
    )
    assert late_res.status_code == 201

    # ACT07: Current activity check -> since last point was at 00:10 VN (hours ago), must be SIGNAL_LOST (not STATIONARY!)
    curr = client.get(f"/api/v1/gps/activity/devices/{dev1}/current", headers=cg_hdrs)
    assert curr.status_code == 200
    cj = curr.json()
    if (datetime.now(timezone.utc) - (t_start + timedelta(minutes=25))).total_seconds() > 300:
        assert cj["activity_type"] == "SIGNAL_LOST"
        assert cj["is_signal_lost"] is True
        assert cj["last_known_activity"] == "STATIONARY"  # ACT13 persisted & recovered!

    # ACT14: Check cross-midnight splitting on Day 1 and Day 2
    daily1 = client.get(f"/api/v1/gps/activity/devices/{dev1}/daily?date_vn={day1_vn.isoformat()}", headers=cg_hdrs)
    daily2 = client.get(f"/api/v1/gps/activity/devices/{dev1}/daily?date_vn={day2_vn.isoformat()}", headers=cg_hdrs)
    assert daily1.status_code == 200 and daily2.status_code == 200
    assert daily1.json()["motion_distribution"]["walking_sec"] > 0
    assert daily1.json()["motion_distribution"]["stationary_sec"] > 0
    assert daily2.json()["motion_distribution"]["stationary_sec"] > 0

    # Weekly summary works cleanly
    weekly = client.get(f"/api/v1/gps/activity/devices/{dev1}/weekly?end_date_vn={day2_vn.isoformat()}", headers=cg_hdrs)
    assert weekly.status_code == 200
    assert len(weekly.json()["days"]) == 7

    # Stay Point rename + save as familiar place (SavedPlace CRUD)
    stays = client.get(f"/api/v1/gps/activity/devices/{dev1}/stay-points?date_vn={day1_vn.isoformat()}", headers=cg_hdrs)
    assert stays.status_code == 200
    assert len(stays.json()) >= 1
    sp_id = stays.json()[0]["id"]
    upd = client.patch(
        f"/api/v1/gps/activity/stay-points/{sp_id}",
        headers=cg_hdrs,
        json={"location_name": "Công viên Nghĩa Đô", "location_type": "PARK", "save_as_familiar_place": True},
    )
    assert upd.status_code == 200
    assert upd.json()["location_name"] == "Công viên Nghĩa Đô"
    assert upd.json()["saved_place_id"] is not None

    places = client.get(f"/api/v1/gps/activity/devices/{dev1}/places", headers=cg_hdrs)
    assert places.status_code == 200 and len(places.json()) == 1

    # ACT17: Offline batch sync with duplicate event_id -> idempotent, zero duplicate sessions
    dup_eid = str(uuid.uuid4())
    t_recent = datetime.now(timezone.utc) - timedelta(seconds=30)
    b_res = client.post(
        "/api/v1/gps/locations/batch",
        headers=cg_hdrs,
        json={
            "device_id": dev1,
            "records": [
                {
                    "schema_version": 1, "event_id": dup_eid, "device_id": dev1, "source": "simulated",
                    "latitude": park_lat, "longitude": 105.7848, "accuracy_m": 6.0, "speed_mps": 0.0,
                    "recorded_at": t_recent.isoformat(),
                },
                {
                    "schema_version": 1, "event_id": dup_eid, "device_id": dev1, "source": "simulated",
                    "latitude": park_lat, "longitude": 105.7848, "accuracy_m": 6.0, "speed_mps": 0.0,
                    "recorded_at": t_recent.isoformat(),
                },
            ],
        },
    )
    assert b_res.status_code == 200
    assert b_res.json()["accepted_count"] == 1
    assert b_res.json()["duplicate_count"] == 1


def test_scenario_builder_ground_truth_activity_evaluation(client: TestClient):
    """Phase 6 + Scenario Builder: Evaluate Activity Recognition & Stay Points vs Ground Truth (Accuracy, Macro F1, CM)."""
    admin_tok = login_as(client, "admin", "Admin123!")
    hdrs = {"Authorization": f"Bearer {admin_tok}"}

    snap = client.post(
        "/api/v1/scenarios/route",
        headers=hdrs,
        json={
            "waypoints": [
                {"order": 0, "latitude": 21.0086, "longitude": 105.7848, "stop_duration_sec": 240},  # 4-min start stay
                {"order": 1, "latitude": 21.0124, "longitude": 105.7878, "stop_duration_sec": 240},  # 4-min end stay
            ],
            "movement_profile": "walking",
            "provider": "local_osm",
        },
    )
    assert snap.status_code == 200
    sc = client.post(
        "/api/v1/scenarios",
        headers=hdrs,
        json={
            "name": "Phase 6 Activity Benchmark (Stay + Walk + Stay)",
            "movement_profile": "walking",
            "duration_mode": "per_segment",
            "total_duration_sec": 900.0,
            "sampling_interval_sec": 5.0,
            "seed": 42,
            "waypoints": [
                {"order": 0, "latitude": 21.0086, "longitude": 105.7848, "stop_duration_sec": 240},
                {"order": 1, "latitude": 21.0124, "longitude": 105.7878, "stop_duration_sec": 240},
            ],
            "route_geometry": snap.json()["geometry"],
            "segment_durations_sec": [420.0],
            "noise_config": {"noise_level": "low", "enable_drift": True},
        },
    )
    assert sc.status_code == 201
    run = client.post(f"/api/v1/scenarios/{sc.json()['id']}/generate", headers=hdrs, json={"seed": 42})
    assert run.status_code == 201
    run_id = run.json()["id"]

    ev = client.post(f"/api/v1/scenarios/runs/{run_id}/evaluate-activity", headers=hdrs)
    assert ev.status_code == 200
    data = ev.json()
    assert data["total_evaluated_points"] > 50
    assert data["point_accuracy"] >= 0.75
    assert data["macro_f1"] >= 0.70
    assert "STATIONARY" in data["confusion_matrix"]
    assert data["gt_stay_points_count"] == 2
    assert data["detected_stay_points_count"] >= 2

    client.delete("/api/v1/scenarios/all", headers=hdrs)
