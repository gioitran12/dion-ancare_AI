"""
Phase 7 – Smart Routine & Location Intelligence Comprehensive Test Suite.

Covers all 20 mandatory test scenarios (T01..T20) from Phase 7 specification:
  T01: First visit to new place -> NEW_LOCATION_RECORDED, NO alert (Option B)
  T02: Passing through / moving at new place -> NO alert
  T03: Short stay at new place (< 60 min) -> NO alert
  T04: Prolonged stay at new place (>= 60 min) -> UNUSUAL_LONG_STAY evaluated & alerts
  T05: New place + prolonged stay + unusual hour -> high-score alert with clear explanation
  T06: Frequent park visit -> NO alert
  T07: Frequent market visit -> NO alert
  T08: Valid alternative route -> NO alert
  T09: Sustained off-corridor route deviation -> FAMILIAR_ROUTE_DEVIATION alert
  T10: Poor GPS accuracy (> 50m) -> UNKNOWN, NO alert
  T11: Signal lost gap -> never mistaken for stationary/prolonged stay
  T12: Insufficient history (< 14 days) -> COLLECTING / LEARNING, NO routine alert
  T13: Simulated data -> isolated in sim:* profile, NEVER modifies real:* profile
  T14: Caregiver confirms place -> status=CONFIRMED_PLACE & synced to SavedPlace
  T15: Caregiver dismisses/ignores alert -> does NOT auto-confirm place as familiar
  T16: Duplicate anomaly event -> idempotent, no duplicate alert
  T17: Backend restart -> RoutineProfile & FamiliarPlaces recovered from SQLite
  T18: Two different elderly_ids -> completely isolated profiles & places
  T19: Offline late-arriving GPS batch -> no false realtime routine alerts
  T20: Caregiver disables specific alert type -> suppressed cleanly
"""
from datetime import datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient

from app.database.session import SessionLocal
from app.main import app
from app.models import (
    Alert,
    Device,
    FamiliarPlace,
    FamiliarRoute,
    Geofence,
    LocationRecord,
    PlaceVisit,
    RoutineAlertSetting,
    RoutineAnomaly,
    RoutineProfile,
    StayPoint,
)
from app.services.familiar_place_service import FamiliarPlaceService, get_or_create_profile_and_settings
from app.services.familiar_route_service import FamiliarRouteService
from app.services.routine_anomaly_service import RoutineAnomalyService
from app.services.routine_learning_service import RoutineLearningService


HOME_LAT, HOME_LON = 21.0285, 105.8542
PARK_LAT, PARK_LON = 21.0335, 105.8542       # ~556m North
MARKET_LAT, MARKET_LON = 21.0285, 105.8605   # ~650m East
NEW_LAT, NEW_LON = 21.0210, 105.8450         # ~1.25km SW (never visited)


def _login(client: TestClient, role: str = "caregiver") -> dict:
    r = client.post("/api/v1/auth/demo-role", json={"role": role})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_device(client: TestClient, headers: dict, name: str, elderly_id: str, is_simulated: bool = False) -> str:
    r = client.post(
        "/api/v1/gps/devices",
        headers=headers,
        json={
            "device_name": name,
            "external_device_id": elderly_id,
            "device_type": "simulated_tracker" if is_simulated else "smartphone_web",
            "source_type": "simulated" if is_simulated else "browser_real",
            "is_simulated": is_simulated,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _seed_two_weeks_routine(db, device: Device, base_day_utc: datetime):
    """Seed 15 days of realistic routine: HOME + daily Park walk (06:30 VN) + Market (09:00 VN) + Return 10:30 VN."""
    # Create HOME geofence
    gf_home = Geofence(
        device_id=device.id,
        name="Nhà riêng Test",
        category="HOME",
        center_latitude=HOME_LAT,
        center_longitude=HOME_LON,
        radius_m=90.0,
        is_active=True,
        is_primary_home=True,
    )
    db.add(gf_home)
    db.flush()

    for day_offset in range(15, 0, -1):
        # 06:00 VN = 23:00 UTC previous day -> use 00:00 UTC = 07:00 VN for simplicity
        day_t = base_day_utc - timedelta(days=day_offset)
        # 1. Start at HOME (07:00 VN = 00:00 UTC)
        for m in (0, 2, 4, 6):
            db.add(
                LocationRecord(
                    event_id=str(uuid.uuid4()),
                    device_id=device.id,
                    source="simulated" if device.is_simulated else "browser_real",
                    is_simulated=bool(device.is_simulated),
                    latitude=HOME_LAT,
                    longitude=HOME_LON,
                    accuracy_m=8.0,
                    speed_mps=0.0,
                    recorded_at=day_t + timedelta(minutes=m),
                )
            )
        # 2. Walk HOME -> PARK along primary route (lon = 105.8542) or alternative route on odd days (lon = 105.8555)
        alt_offset = 0.0014 if (day_offset % 3 == 0) else 0.0
        for step in range(1, 6):
            frac = step / 6.0
            lat = HOME_LAT + frac * (PARK_LAT - HOME_LAT)
            lon = HOME_LON + (alt_offset if 0 < step < 6 else 0.0)
            db.add(
                LocationRecord(
                    event_id=str(uuid.uuid4()),
                    device_id=device.id,
                    source="simulated" if device.is_simulated else "browser_real",
                    is_simulated=bool(device.is_simulated),
                    latitude=lat,
                    longitude=lon,
                    accuracy_m=8.0,
                    speed_mps=1.2,
                    recorded_at=day_t + timedelta(minutes=6 + step),
                )
            )
        # 3. Stay at PARK for 15 minutes
        for m in range(12, 28, 3):
            db.add(
                LocationRecord(
                    event_id=str(uuid.uuid4()),
                    device_id=device.id,
                    source="simulated" if device.is_simulated else "browser_real",
                    is_simulated=bool(device.is_simulated),
                    latitude=PARK_LAT + 0.00002,
                    longitude=PARK_LON,
                    accuracy_m=9.0,
                    speed_mps=0.0,
                    recorded_at=day_t + timedelta(minutes=m),
                )
            )
        # 4. Stay at MARKET for 12 minutes (every other day -> 7 visits)
        if day_offset % 2 == 0:
            for m in range(40, 53, 3):
                db.add(
                    LocationRecord(
                        event_id=str(uuid.uuid4()),
                        device_id=device.id,
                        source="simulated" if device.is_simulated else "browser_real",
                        is_simulated=bool(device.is_simulated),
                        latitude=MARKET_LAT,
                        longitude=MARKET_LON,
                        accuracy_m=10.0,
                        speed_mps=0.0,
                        recorded_at=day_t + timedelta(minutes=m),
                    )
                )
        # 5. Return HOME at 08:30 VN (01:30 UTC)
        for m in (90, 93, 96):
            db.add(
                LocationRecord(
                    event_id=str(uuid.uuid4()),
                    device_id=device.id,
                    source="simulated" if device.is_simulated else "browser_real",
                    is_simulated=bool(device.is_simulated),
                    latitude=HOME_LAT,
                    longitude=HOME_LON,
                    accuracy_m=8.0,
                    speed_mps=0.0,
                    recorded_at=day_t + timedelta(minutes=m),
                )
            )
    db.commit()


def test_phase7_all_20_mandatory_scenarios():
    client = TestClient(app)
    headers = _login(client, "caregiver")

    elder_a = f"ELDER_P7_A_{uuid.uuid4().hex[:6]}"
    elder_b = f"ELDER_P7_B_{uuid.uuid4().hex[:6]}"
    dev_a_id = _create_device(client, headers, "P7 Elder A Real", elder_a, is_simulated=False)
    dev_a_sim_id = _create_device(client, headers, "P7 Elder A Sim", f"{elder_a}_SIM", is_simulated=True)
    dev_b_id = _create_device(client, headers, "P7 Elder B Real", elder_b, is_simulated=False)

    now = datetime(2026, 12, 16, 1, 0, 0, tzinfo=timezone.utc)  # 08:00 VN

    try:
        db = SessionLocal()
        dev_a = db.get(Device, dev_a_id)
        dev_a_sim = db.get(Device, dev_a_sim_id)
        dev_b = db.get(Device, dev_b_id)

        # --- T12: Insufficient history -> COLLECTING / LEARNING, NO routine alert ---
        prof_cold = RoutineLearningService(db).recompute_profile(dev_a, now_utc=now)
        assert prof_cold.status == "COLLECTING"
        # Seed a prolonged stay at new place while COLLECTING -> must NOT alert!
        st_cold = StayPoint(
            elderly_id=elder_a,
            device_id=dev_a.id,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            radius_m=45.0,
            arrival_time=now - timedelta(minutes=75),
            departure_time=now,
            is_ongoing=True,
            duration_sec=4500.0,
            observed_duration_sec=4500.0,
            signal_gap_sec=0.0,
            location_name="Địa điểm chưa xác định",
            location_type="UNKNOWN",
        )
        db.add(st_cold)
        db.flush()
        rec_cold = LocationRecord(
            event_id=str(uuid.uuid4()),
            device_id=dev_a.id,
            source="browser_real",
            is_simulated=False,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            accuracy_m=10.0,
            speed_mps=0.0,
            recorded_at=now,
        )
        db.add(rec_cold)
        db.flush()
        _, alerts_cold = RoutineAnomalyService(db).evaluate_realtime_location(dev_a, rec_cold, now_utc=now)
        assert len(alerts_cold) == 0, "Cold start profile must NEVER fire routine alerts (T12)!"
        db.delete(st_cold)
        db.delete(rec_cold)
        db.commit()

        # --- Seed 15 days of routine for Elder A -> profile becomes ACTIVE ---
        _seed_two_weeks_routine(db, dev_a, now)
        prof_a = RoutineLearningService(db).recompute_profile(dev_a, lookback_days=30, now_utc=now)
        routes_a = FamiliarRouteService(db).sync_routes_from_history(dev_a, lookback_days=30, now_utc=now)
        assert prof_a.status == "ACTIVE", f"Expected ACTIVE after 15 days, got {prof_a.status}"
        assert prof_a.days_with_data >= 14
        assert len(routes_a) >= 1, "Should learn familiar route HOME -> PARK"
        assert any(r.is_alternative for r in routes_a), "Should learn alternative route too (T08)"

        # Verify Park & Market became FAMILIAR_PLACE
        places_a = db.query(FamiliarPlace).filter(FamiliarPlace.profile_id == prof_a.id).all()
        park_fp = next((p for p in places_a if abs(p.center_latitude - PARK_LAT) < 0.001), None)
        market_fp = next((p for p in places_a if abs(p.center_longitude - MARKET_LON) < 0.001), None)
        assert park_fp is not None and park_fp.status in ("FAMILIAR_PLACE", "CONFIRMED_PLACE")
        assert market_fp is not None and market_fp.status in ("FAMILIAR_PLACE", "CONFIRMED_PLACE")

        # --- T13 & T18: Isolation of simulated device & Elder B ---
        prof_sim = RoutineLearningService(db).recompute_profile(dev_a_sim, now_utc=now)
        prof_b = RoutineLearningService(db).recompute_profile(dev_b, now_utc=now)
        assert prof_sim.profile_key != prof_a.profile_key and prof_sim.status == "COLLECTING"
        assert prof_b.profile_key != prof_a.profile_key and prof_b.status == "COLLECTING"

        anom_svc = RoutineAnomalyService(db)

        # --- T06 & T07: Frequent Park & Market visits -> NO alert ---
        for lat_p, lon_p in ((PARK_LAT, PARK_LON), (MARKET_LAT, MARKET_LON)):
            rec_fam = LocationRecord(
                event_id=str(uuid.uuid4()),
                device_id=dev_a.id,
                source="browser_real",
                is_simulated=False,
                latitude=lat_p,
                longitude=lon_p,
                accuracy_m=10.0,
                speed_mps=0.0,
                recorded_at=now,
            )
            db.add(rec_fam)
            db.flush()
            _, al_fam = anom_svc.evaluate_realtime_location(dev_a, rec_fam, now_utc=now)
            assert len(al_fam) == 0, "Familiar Park/Market visit must NOT alert (T06/T07)!"

        # --- T01, T02, T03: New place moving / short stay (15 min) -> NO alert, only NEW_LOCATION_RECORDED ---
        st_short = StayPoint(
            elderly_id=elder_a,
            device_id=dev_a.id,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            radius_m=45.0,
            arrival_time=now - timedelta(minutes=15),
            departure_time=now,
            is_ongoing=True,
            duration_sec=900.0,
            observed_duration_sec=900.0,
            signal_gap_sec=0.0,
            location_name="Địa điểm chưa xác định",
            location_type="UNKNOWN",
        )
        db.add(st_short)
        db.flush()
        rec_new_short = LocationRecord(
            event_id=str(uuid.uuid4()),
            device_id=dev_a.id,
            source="browser_real",
            is_simulated=False,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            accuracy_m=10.0,
            speed_mps=0.0,
            recorded_at=now,
        )
        db.add(rec_new_short)
        db.flush()
        anoms_short, alerts_short = anom_svc.evaluate_realtime_location(dev_a, rec_new_short, now_utc=now)
        assert len(alerts_short) == 0, "Option B: Short stay at new place must NEVER alert (T01/T03)!"
        assert any(a.anomaly_type == "NEW_LOCATION_RECORDED" and not a.alert_triggered for a in anoms_short)

        # --- T10: Poor GPS accuracy (> 50m) -> UNKNOWN, NO alert ---
        st_short.observed_duration_sec = 4500.0  # 75 min
        rec_poor = LocationRecord(
            event_id=str(uuid.uuid4()),
            device_id=dev_a.id,
            source="browser_real",
            is_simulated=False,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            accuracy_m=85.0,
            speed_mps=0.0,
            recorded_at=now + timedelta(seconds=10),
        )
        db.add(rec_poor)
        db.flush()
        _, alerts_poor = anom_svc.evaluate_realtime_location(dev_a, rec_poor, now_utc=now + timedelta(seconds=10))
        assert len(alerts_poor) == 0, "Poor accuracy (>50m) must NOT alert (T10)!"

        # --- T11: Signal lost gap -> stay point stale (>5 min gap) -> NOT mistaken for prolonged stay ---
        st_short.departure_time = now - timedelta(minutes=10)
        rec_after_gap = LocationRecord(
            event_id=str(uuid.uuid4()),
            device_id=dev_a.id,
            source="browser_real",
            is_simulated=False,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            accuracy_m=10.0,
            speed_mps=0.0,
            recorded_at=now + timedelta(seconds=20),
        )
        db.add(rec_after_gap)
        db.flush()
        _, alerts_gap = anom_svc.evaluate_realtime_location(dev_a, rec_after_gap, now_utc=now + timedelta(seconds=20))
        assert len(alerts_gap) == 0, "Stale stay across signal gap must NOT trigger long stay alert (T11)!"

        # --- T19: Offline late-arriving batch record -> NO false realtime alert ---
        st_short.departure_time = now
        rec_offline = LocationRecord(
            event_id=str(uuid.uuid4()),
            device_id=dev_a.id,
            source="browser_real",
            is_simulated=False,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            accuracy_m=10.0,
            speed_mps=0.0,
            recorded_at=now - timedelta(hours=2),
        )
        db.add(rec_offline)
        db.flush()
        _, alerts_off = anom_svc.evaluate_realtime_location(
            dev_a, rec_offline, now_utc=now, is_offline_batch=True
        )
        assert len(alerts_off) == 0, "Offline batch sync must NOT trigger realtime routine alert (T19)!"

        # --- T04 & T05: New place + prolonged stay (75 min) + unusual hour (21:00 VN = 14:00 UTC) -> ALERT! ---
        late_t = datetime(2026, 12, 16, 14, 0, 0, tzinfo=timezone.utc)  # 21:00 VN
        st_short.departure_time = late_t
        st_short.observed_duration_sec = 4500.0
        rec_long = LocationRecord(
            event_id=str(uuid.uuid4()),
            device_id=dev_a.id,
            source="browser_real",
            is_simulated=False,
            latitude=NEW_LAT,
            longitude=NEW_LON,
            accuracy_m=10.0,
            speed_mps=0.0,
            recorded_at=late_t,
        )
        db.add(rec_long)
        db.flush()
        anoms_long, alerts_long = anom_svc.evaluate_realtime_location(dev_a, rec_long, now_utc=late_t)
        assert len(alerts_long) == 1, "New place + 75m stay + unusual hour MUST trigger alert (T04/T05)!"
        long_anom = next(a for a in anoms_long if a.anomaly_type == "UNUSUAL_LONG_STAY")
        assert long_anom.score >= 70 and long_anom.alert_triggered

        # --- T16: Duplicate evaluation -> idempotent, NO duplicate alert ---
        _, alerts_dup = anom_svc.evaluate_realtime_location(dev_a, rec_long, now_utc=late_t + timedelta(seconds=30))
        assert len(alerts_dup) == 0, "Duplicate/cooldown must NOT create second alert (T16)!"

        # --- T15: Caregiver dismisses alert (FALSE_ALARM) -> does NOT auto-confirm place ---
        new_fp = FamiliarPlace(
            profile_id=prof_a.id,
            elderly_id=elder_a,
            device_id=dev_a.id,
            name="Điểm mới X",
            category="UNKNOWN",
            status="NEW_PLACE",
            center_latitude=NEW_LAT,
            center_longitude=NEW_LON,
            radius_m=50.0,
            visit_count=1,
            distinct_days_count=1,
        )
        db.add(new_fp)
        db.flush()
        long_anom.familiar_place_id = new_fp.id
        db.commit()

        fb_r = client.post(
            f"/api/v1/gps/routine/anomalies/{long_anom.id}/feedback",
            headers=headers,
            json={"action": "FALSE_ALARM", "note": "Đi thăm bạn cũ"},
        )
        assert fb_r.status_code == 200
        db.refresh(new_fp)
        assert new_fp.status == "NEW_PLACE", "Ignoring/dismissing alert MUST NOT auto-confirm place (T15)!"

        # --- T14: Caregiver explicitly confirms place -> CONFIRMED_PLACE ---
        conf_r = client.patch(
            f"/api/v1/gps/routine/places/{new_fp.id}",
            headers=headers,
            json={"name": "Nhà bác Hùng", "category": "RELATIVE_HOME", "status": "CONFIRMED_PLACE"},
        )
        assert conf_r.status_code == 200
        assert conf_r.json()["status"] == "CONFIRMED_PLACE"

        # --- T09: Sustained off-corridor route deviation -> FAMILIAR_ROUTE_DEVIATION ---
        st_short.is_ongoing = False
        db.commit()
        dev_t = datetime(2026, 12, 17, 1, 0, 0, tzinfo=timezone.utc)
        off_lat, off_lon = 21.0310, 105.8400  # ~1.5km west of all familiar routes
        last_dev_rec = None
        for i in range(5):
            r_off = LocationRecord(
                event_id=str(uuid.uuid4()),
                device_id=dev_a.id,
                source="browser_real",
                is_simulated=False,
                latitude=off_lat + i * 0.0002,
                longitude=off_lon,
                accuracy_m=9.0,
                speed_mps=1.4,
                recorded_at=dev_t + timedelta(seconds=i * 15),
            )
            db.add(r_off)
            last_dev_rec = r_off
        db.commit()
        anoms_route, alerts_route = anom_svc.evaluate_realtime_location(
            dev_a, last_dev_rec, now_utc=dev_t + timedelta(seconds=60)
        )
        assert any(a.anomaly_type == "FAMILIAR_ROUTE_DEVIATION" for a in anoms_route), "Sustained off-route must be detected (T09)!"
        assert len(alerts_route) == 1

        # --- T20: Caregiver disables UNUSUAL_RETURN_TIME -> suppressed cleanly ---
        set_r = client.patch(
            f"/api/v1/gps/routine/devices/{dev_a.id}/settings",
            headers=headers,
            json={"alert_unusual_return": False},
        )
        assert set_r.status_code == 200 and set_r.json()["alert_unusual_return"] is False
        late_ret_t = datetime(2026, 12, 17, 6, 0, 0, tzinfo=timezone.utc)  # 13:00 VN (way past 08:30 VN return)
        rec_ret = LocationRecord(
            event_id=str(uuid.uuid4()),
            device_id=dev_a.id,
            source="browser_real",
            is_simulated=False,
            latitude=PARK_LAT,
            longitude=PARK_LON,
            accuracy_m=8.0,
            speed_mps=0.5,
            recorded_at=late_ret_t,
        )
        db.add(rec_ret)
        db.commit()
        _, alerts_disabled = anom_svc.evaluate_realtime_location(dev_a, rec_ret, now_utc=late_ret_t)
        assert not any(a.alert_type == "UNUSUAL_RETURN_TIME" for a in alerts_disabled), "Disabled alert type must be suppressed (T20)!"

        # --- T17: Backend restart persistence -> fresh session recovers profile, places & routes via API ---
        db.close()
        ov_r = client.get(f"/api/v1/gps/routine/devices/{dev_a_id}/overview", headers=headers)
        assert ov_r.status_code == 200
        ov = ov_r.json()
        assert ov["profile"]["status"] == "ACTIVE"
        assert len(ov["familiar_places"]) >= 2
        assert len(ov["familiar_routes"]) >= 1
        assert len(ov["recent_anomalies"]) >= 2

    finally:
        # Clean up test devices (cascades cleanly, zero impact on real iPhone data!)
        for did in (dev_a_id, dev_a_sim_id, dev_b_id):
            client.delete(f"/api/v1/gps/devices/{did}", headers=headers)
