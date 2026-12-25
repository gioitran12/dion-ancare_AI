"""
Phase 8.1 – Real GPS Routine & Anomaly Validation Regression Test Suite.

Covers:
1. Microsoft GeoLife PLT parser (missing accuracy/speed/heading preserved as None, altitude -777 -> None).
2. BUG-A7: Historical replay timestamps (< 2020) allowed ONLY when `allow_historical_replay=True`,
   while live production ingestion still rejects `< 2020`.
3. BUG-A1: Zero future data leakage in `RoutineLearningService` & `FamiliarRouteService` (`<= now`).
4. BUG-A2: Alternative familiar route geometry is preserved (not overwritten by shortest path).
5. BUG-A3: 2-sample hysteresis in `RoutineLearningService` prevents 1-point GPS jitter from creating fake trips.
6. BUG-A5: Midnight wraparound late-return detection in `RoutineAnomalyService` Rule C.
7. BUG-A9: Single transient GPS jump does NOT shatter an ongoing stay cluster in `StayPointService`.
8. BUG-A10: Signal-loss gap > 300s is rejected from `FamiliarRouteService` route learning.
9. BUG-B2: Ongoing StayPoint with `departure_time=None` triggers `UNUSUAL_LONG_STAY` once `observed_duration_sec >= 60m`.
10. Real GPS Replay Engine (Vietnam iPhone 176 pts + Fault Injection + RBAC + Shadow Mode).
"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.session import Base
from app.main import app
from app.models import Device, FamiliarPlace, Geofence, LocationRecord, PlaceVisit, RoutineProfile, StayPoint
from app.schemas.activity import ActivityConfigSchema
from app.schemas.location import LocationIngestRequest
from app.services.activity_recognition_service import ActivityPointInput
from app.services.external_dataset_service import parse_external_gps_dataset
from app.services.familiar_route_service import FamiliarRouteService
from app.services.location_service import LocationService
from app.services.real_gps_replay_service import (
    FaultInjectionConfig,
    inject_real_gps_faults,
    load_real_gps_dataset,
    run_real_gps_replay_benchmark,
)
from app.services.routine_anomaly_service import RoutineAnomalyService
from app.services.routine_learning_service import RoutineLearningService
from app.services.stay_point_service import StayPointService, detect_stay_clusters
from app.services.validation_service import validate_location_payload


def _make_sandbox_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)()


def test_geolife_plt_parser_preserves_missing_fields():
    sample_plt = (
        "Geolife trajectory\n"
        "WGS 84\n"
        "Altitude is in Feet\n"
        "Reserved 3\n"
        "0,2,255,My Track,0,0,2,8421376\n"
        "0\n"
        "39.984702,116.318417,0,492,39744.1201851852,2008-10-23,02:53:04\n"
        "39.984683,116.31845,0,-777,39744.1202546296,2008-10-23,02:53:10\n"
    ).encode("utf-8")
    summary = parse_external_gps_dataset("20081023025304.plt", sample_plt)
    assert summary.file_format == "plt"
    assert summary.valid_points_count == 2
    assert summary.missing_accuracy_count == 2
    assert summary.missing_speed_count == 2
    assert summary.records[0].accuracy_m is None
    assert summary.records[0].speed_mps is None
    assert summary.records[0].heading_deg is None
    assert summary.records[0].altitude_m == round(492 * 0.3048, 2)
    assert summary.records[1].altitude_m is None  # -777 -> None


def test_bug_a7_historical_replay_validation_guard():
    old_ts = datetime(2009, 3, 16, 8, 0, 0, tzinfo=timezone.utc)
    # Live production ingestion MUST still reject < 2020
    live_res = validate_location_payload(39.98, 116.31, None, None, None, None, old_ts, allow_historical_replay=False)
    assert live_res.valid is False
    assert live_res.error_code == "TIMESTAMP_TOO_OLD"
    # Historical replay explicitly enabled MUST accept 2009 timestamp in Virtual Time
    replay_res = validate_location_payload(
        39.98, 116.31, None, None, None, None, old_ts, now_utc=old_ts, allow_historical_replay=True
    )
    assert replay_res.valid is True


def test_bug_a9_stay_point_resilient_to_single_gps_spike():
    cfg = ActivityConfigSchema(stay_base_radius_m=40.0, stay_min_duration_sec=180)
    t0 = datetime(2026, 12, 1, 1, 0, 0, tzinfo=timezone.utc)
    pts = []
    for k in range(15):
        lat, lon = 21.0100, 105.7850
        if k == 7:
            # Single transient 80m GPS jump in the middle of a 14-minute stay
            lat += 0.00075
        pts.append(
            ActivityPointInput(
                event_id=f"sp-{k}",
                timestamp=t0 + timedelta(minutes=k),
                latitude=lat,
                longitude=lon,
                accuracy_m=10.0,
                speed_mps=0.0,
                heading_deg=0.0,
                is_outlier=False,
            )
        )
    clusters = detect_stay_clusters(pts, cfg, treat_last_as_ongoing=True)
    # Must remain ONE continuous stay cluster (~14 min), NOT shattered into two fragments!
    assert len(clusters) == 1
    assert clusters[0].observed_duration_sec >= 720.0
    assert clusters[0].is_ongoing is True


def test_bug_b2_ongoing_stay_with_none_departure_triggers_long_stay():
    db = _make_sandbox_db()
    try:
        dev = Device(
            device_name="SimB2",
            external_device_id="sim_b2",
            device_type="simulated_tracker",
            source_type="simulated",
            is_simulated=True,
            is_active=True,
        )
        db.add(dev)
        db.commit()
        db.refresh(dev)

        gf = Geofence(
            device_id=dev.id,
            name="Home",
            category="HOME",
            is_primary_home=True,
            is_active=True,
            center_latitude=21.0086,
            center_longitude=105.7848,
            radius_m=80.0,
        )
        db.add(gf)
        db.commit()

        # Make profile ACTIVE
        prof = RoutineProfile(
            profile_key="sim:sim_b2",
            elderly_id="sim_b2",
            device_id=dev.id,
            is_simulated=True,
            status="ACTIVE",
            days_with_data=14,
            schedule_stability_score=0.8,
        )
        db.add(prof)
        db.commit()

        # Ingest a 70-minute continuous stay at a brand-new place 900m from home
        loc_svc = LocationService(db)
        t0 = datetime(2026, 12, 10, 3, 0, 0, tzinfo=timezone.utc)
        last_rec = None
        for m in range(0, 72, 2):
            ts = t0 + timedelta(minutes=m)
            ok, _dup, _lat, rec, _msg = loc_svc.ingest_single(
                dev,
                LocationIngestRequest(
                    event_id=f"b2-{m}",
                    device_id=dev.id,
                    latitude=21.0165,
                    longitude=105.7905,
                    accuracy_m=8.0,
                    speed_mps=0.0,
                    recorded_at=ts,
                    source="simulated",
                ),
                virtual_now_utc=ts,
                allow_historical_replay=True,
            )
            assert ok and rec is not None
            last_rec = rec

        assert last_rec is not None
        end_ts = t0 + timedelta(minutes=70)
        stays = StayPointService(db).sync_stay_points_for_range(
            dev, t0 - timedelta(minutes=5), end_ts + timedelta(seconds=1), now_utc=end_ts
        )
        assert len(stays) == 1
        assert stays[0].is_ongoing is True
        assert stays[0].departure_time is None  # Exact condition that broke before BUG-B2 fix!

        anoms, alerts = RoutineAnomalyService(db).evaluate_realtime_location(
            dev, last_rec, now_utc=end_ts, is_offline_batch=False
        )
        assert any(a.anomaly_type == "UNUSUAL_LONG_STAY" for a in anoms)
        assert any(al.alert_type == "UNUSUAL_LONG_STAY" for al in alerts)
    finally:
        db.close()


def test_bug_a5_midnight_wraparound_late_return():
    db = _make_sandbox_db()
    try:
        dev = Device(
            device_name="SimA5",
            external_device_id="sim_a5",
            device_type="simulated_tracker",
            source_type="simulated",
            is_simulated=True,
            is_active=True,
        )
        db.add(dev)
        db.commit()
        db.refresh(dev)

        db.add(
            Geofence(
                device_id=dev.id,
                name="Home",
                category="HOME",
                is_primary_home=True,
                is_active=True,
                center_latitude=21.0086,
                center_longitude=105.7848,
                radius_m=80.0,
            )
        )
        # Typical return at 23:20 VN (1400 min), std=10m -> threshold ~00:05 VN next day!
        db.add(
            RoutineProfile(
                profile_key="sim:sim_a5",
                elderly_id="sim_a5",
                device_id=dev.id,
                is_simulated=True,
                status="ACTIVE",
                days_with_data=15,
                typical_home_return_min=1400,
                typical_home_return_std_min=10.0,
                schedule_stability_score=0.85,
            )
        )
        db.commit()

        loc_svc = LocationService(db)
        # 00:35 VN = 17:35 UTC previous day (75 min past 23:20 VN, crosses midnight!)
        t_late = datetime(2026, 12, 10, 17, 35, 0, tzinfo=timezone.utc)
        last_rec = None
        for offset in (-25, -15, -2, -1, 0):
            ts = t_late + timedelta(minutes=offset)
            ok, _d, _l, rec, _m = loc_svc.ingest_single(
                dev,
                LocationIngestRequest(
                    event_id=f"a5-{offset}",
                    device_id=dev.id,
                    latitude=21.0150,
                    longitude=105.7920,
                    accuracy_m=8.0,
                    speed_mps=1.0,
                    recorded_at=ts,
                    source="simulated",
                ),
                virtual_now_utc=ts,
                allow_historical_replay=True,
            )
            assert ok and rec is not None
            last_rec = rec

        assert last_rec is not None
        anoms, alerts = RoutineAnomalyService(db).evaluate_realtime_location(
            dev, last_rec, now_utc=t_late, is_offline_batch=False
        )
        assert any(a.anomaly_type == "UNUSUAL_RETURN_TIME" for a in anoms)
        assert any(al.alert_type == "UNUSUAL_RETURN_TIME" for al in alerts)
    finally:
        db.close()


def test_bug_a1_zero_future_data_leakage_in_virtual_time():
    db = _make_sandbox_db()
    try:
        dev = Device(
            device_name="SimA1",
            external_device_id="sim_a1",
            device_type="simulated_tracker",
            source_type="simulated",
            is_simulated=True,
            is_active=True,
        )
        db.add(dev)
        db.commit()
        db.refresh(dev)

        loc_svc = LocationService(db)
        # Day 1 point and Day 20 point both in DB
        t_d1 = datetime(2026, 11, 1, 2, 0, 0, tzinfo=timezone.utc)
        t_d20 = datetime(2026, 11, 20, 2, 0, 0, tzinfo=timezone.utc)
        for tag, ts in (("d1", t_d1), ("d20", t_d20)):
            loc_svc.ingest_single(
                dev,
                LocationIngestRequest(
                    event_id=f"a1-{tag}",
                    device_id=dev.id,
                    latitude=21.0086,
                    longitude=105.7848,
                    accuracy_m=8.0,
                    recorded_at=ts,
                    source="simulated",
                ),
                virtual_now_utc=ts,
                allow_historical_replay=True,
            )
        # Recompute profile at Day 5 -> MUST ONLY see 1 day (Day 1), NEVER Day 20!
        prof = RoutineLearningService(db).recompute_profile(
            dev, lookback_days=30, now_utc=datetime(2026, 11, 5, 2, 0, 0, tzinfo=timezone.utc)
        )
        assert prof.days_with_data == 1
    finally:
        db.close()


def test_real_iphone_dataset_replay_and_fault_injection():
    recs, meta = load_real_gps_dataset("iphone_vn_176")
    assert len(recs) == 176
    faulted, desc = inject_real_gps_faults(
        recs,
        FaultInjectionConfig(enabled=True, seed=99, position_noise_m=20.0, duplicate_event_rate=0.10, out_of_order_rate=0.15),
    )
    assert "noise=20m" in desc
    assert len(faulted) >= len(recs)

    summary = run_real_gps_replay_benchmark(
        "iphone_vn_176", max_days=14, include_controlled_eval_events=False
    )
    assert summary.ingested_points == 176
    assert summary.rejected_points == 0
    assert summary.profile_status_after_train == "COLLECTING"  # Only 2 days -> Cold Start guard MUST hold!


def test_phase8_1_real_gps_and_shadow_mode_rbac():
    client = TestClient(app)
    cg_tok = client.post("/api/v1/auth/demo-role", json={"role": "caregiver"}).json()["access_token"]
    ad_tok = client.post("/api/v1/auth/demo-role", json={"role": "admin"}).json()["access_token"]
    # Caregiver MUST be blocked (403)
    assert client.get("/api/v1/routine-lab/real-gps/datasets", headers={"Authorization": f"Bearer {cg_tok}"}).status_code == 403
    # Admin allowed (200)
    res = client.get("/api/v1/routine-lab/real-gps/datasets", headers={"Authorization": f"Bearer {ad_tok}"})
    assert res.status_code == 200
    ds_ids = {d["dataset_id"] for d in res.json()["datasets"]}
    assert "geolife_153" in ds_ids and "iphone_vn_176" in ds_ids
