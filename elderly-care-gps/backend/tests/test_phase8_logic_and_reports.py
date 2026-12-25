"""
Phase 8 – Regression Tests for GPS Logic, Daily/Weekly Report Consistency & Hysteresis.

Covers all 10 mandatory scenarios strictly in an isolated in-memory SQLite DB
(ZERO touches to production DB, ZERO real alerts, ZERO Web Push):
1. Normal leave home and return home (home_exits_count == 1, home_returns_count == 1).
2. Leave home with mid-route GPS signal loss (signal loss never counted as exit or distance).
3. GPS jitter near HOME boundary (hysteresis prevents false/duplicate exits).
4. Historical batch ingestion with out-of-order timestamps (sorted by recorded_at).
5. Sparse day with only a few GPS points.
6. Week with only 1-2 active days (avg_daily_distance_m divides by active_days_count, NOT 7).
7. Day with zero data (has_data=False, distance=0, not averaged into active days).
8. Journey crossing 00:00 VN midnight (properly clipped across 2 days).
9. Multiple trips in 1 day (2 distinct home exits & 2 returns).
10. GPS gap mid-route: Daily Report distance == Route History distance (no straight-line jump).
"""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.session import Base
from app.models import Device, Geofence, LocationRecord, SavedPlace
from app.services.daily_activity_service import DailyActivityService
from app.services.location_service import LocationService


@pytest.fixture()
def mem_db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        yield db
    finally:
        db.close()


def _make_device_with_home(db, use_saved_place_only=False):
    dev = Device(
        device_name="Phase8 Audit Device",
        external_device_id="P8_ELDER",
        is_simulated=True,
        is_active=True,
    )
    db.add(dev)
    db.flush()
    if use_saved_place_only:
        db.add(
            SavedPlace(
                device_id=dev.id,
                name="Nhà riêng (Saved)",
                location_type="HOME",
                latitude=21.0086,
                longitude=105.7848,
                radius_m=80.0,
            )
        )
    else:
        db.add(
            Geofence(
                device_id=dev.id,
                name="Nhà riêng",
                category="HOME",
                center_latitude=21.0086,
                center_longitude=105.7848,
                radius_m=80.0,
                is_primary_home=True,
                is_active=True,
            )
        )
    db.commit()
    return dev


def _add_pt(db, dev_id, ts_utc, lat, lon, acc=6.0, spd=1.2, is_out=False):
    r = LocationRecord(
        event_id=f"p8-{ts_utc.timestamp()}-{lat:.5f}-{lon:.5f}",
        device_id=dev_id,
        source="simulated",
        is_simulated=True,
        latitude=lat,
        longitude=lon,
        accuracy_m=acc,
        speed_mps=spd,
        recorded_at=ts_utc,
        received_at=ts_utc,
        quality_status="VERY_POOR" if acc > 100 else "GOOD",
        is_outlier=is_out,
    )
    db.add(r)
    return r


def test_scenarios_1_4_9_batch_multi_trip_and_out_of_order(mem_db):
    """Scenarios 1, 4, 9: Out-of-order historical batch with 2 full home exits & 2 returns."""
    dev = _make_device_with_home(mem_db)
    base = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)  # 07:00 VN

    pts = []
    # 07:00-07:04 at Home
    for m in range(0, 5):
        pts.append((base + timedelta(minutes=m), 21.0086, 105.7848, 5.0, 0.0))
    # Trip 1: 07:05-07:12 walk 350m away from home, stay, walk back
    for i in range(1, 9):
        pts.append((base + timedelta(minutes=4 + i), 21.0086 + i * 0.0004, 105.7848 + i * 0.0003, 6.0, 1.3))
    for i in range(1, 9):
        pts.append((base + timedelta(minutes=12 + i), 21.0118 - i * 0.0004, 105.7872 - i * 0.0003, 6.0, 1.3))
    # Home rest 07:21-07:25
    for m in range(21, 26):
        pts.append((base + timedelta(minutes=m), 21.0086, 105.7848, 5.0, 0.0))
    # Trip 2: 07:26-07:42 second exit & return
    for i in range(1, 9):
        pts.append((base + timedelta(minutes=25 + i), 21.0086 - i * 0.0004, 105.7848 - i * 0.0003, 6.0, 1.3))
    for i in range(1, 9):
        pts.append((base + timedelta(minutes=33 + i), 21.0054 + i * 0.0004, 105.7824 + i * 0.0003, 6.0, 1.3))
    for m in range(42, 46):
        pts.append((base + timedelta(minutes=m), 21.0086, 105.7848, 5.0, 0.0))

    # Insert deliberately reversed (out-of-order batch!)
    for ts, lat, lon, acc, spd in reversed(pts):
        _add_pt(mem_db, dev.id, ts, lat, lon, acc, spd)
    mem_db.commit()

    daily = DailyActivityService(mem_db).get_daily_summary(dev, date(2026, 12, 10))
    assert daily.has_data is True
    assert daily.home_exits_count == 2
    assert daily.home_returns_count == 2
    assert daily.location_distribution.at_home_sec > 0
    assert daily.location_distribution.outside_home_sec > 0

    # Scenario 10: Exact distance consistency with Route History
    day_start = datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc)
    day_end = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
    hist_summary = LocationService(mem_db).compute_summary(dev, day_start, day_end)
    assert abs(daily.total_distance_m - hist_summary.estimated_distance_m) <= 0.1


def test_scenario_3_boundary_jitter_no_false_exit(mem_db):
    """Scenario 3: GPS jitter oscillating right around the 80m HOME boundary must NOT count false exits."""
    dev = _make_device_with_home(mem_db)
    base = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)

    # Start clearly inside home, then oscillate between 75m and 88m (inside exit buffer 80+12=92m)
    for m in range(0, 4):
        _add_pt(mem_db, dev.id, base + timedelta(minutes=m), 21.0086, 105.7848, 6.0, 0.0)
    for m in range(4, 14):
        # Alternate ~76m and ~87m north (within hysteresis band 80 + 12 = 92m)
        dlat = 0.00068 if m % 2 == 0 else 0.00078
        _add_pt(mem_db, dev.id, base + timedelta(minutes=m), 21.0086 + dlat, 105.7848, 12.0, 0.2)
    mem_db.commit()

    daily = DailyActivityService(mem_db).get_daily_summary(dev, date(2026, 12, 10))
    assert daily.home_exits_count == 0


def test_scenarios_2_10_signal_loss_gap_not_counted_as_exit_or_distance(mem_db):
    """Scenarios 2 & 10: Signal loss mid-route never adds straight-line jump distance or fake exit."""
    dev = _make_device_with_home(mem_db)
    base = datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)

    # At home for 3 min
    for m in range(0, 3):
        _add_pt(mem_db, dev.id, base + timedelta(minutes=m), 21.0086, 105.7848, 5.0, 0.0)
    # 10-minute signal loss gap, then a SINGLE far point (not confirmed by 2nd sample!)
    _add_pt(mem_db, dev.id, base + timedelta(minutes=13), 21.0150, 105.7920, 6.0, 1.0)
    mem_db.commit()

    daily = DailyActivityService(mem_db).get_daily_summary(dev, date(2026, 12, 10))
    day_start = datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc)
    day_end = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
    hist_summary = LocationService(mem_db).compute_summary(dev, day_start, day_end)

    # Straight-line ~1km across the 10-min gap MUST NOT be added!
    assert daily.total_distance_m == 0.0
    assert hist_summary.estimated_distance_m == 0.0
    # Single point after signal loss does not confirm exit (requires 2 consecutive samples)
    assert daily.home_exits_count == 0


def test_scenarios_5_6_7_weekly_active_days_average_and_saved_home(mem_db):
    """Scenarios 5, 6, 7: Weekly avg divides strictly by active days (2/7), not 7; SavedPlace(HOME) works."""
    dev = _make_device_with_home(mem_db, use_saved_place_only=True)

    # Day A (2026-12-10): walk ~400m
    b1 = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)
    for i in range(0, 8):
        _add_pt(mem_db, dev.id, b1 + timedelta(seconds=i * 30), 21.0086 + i * 0.0005, 105.7848, 6.0, 1.5)

    # Day B (2026-12-12): stationary at SavedPlace HOME (0m movement, but HAS data!)
    b2 = datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc)
    for m in range(0, 6):
        _add_pt(mem_db, dev.id, b2 + timedelta(minutes=m), 21.0086, 105.7848, 6.0, 0.0)
    mem_db.commit()

    d_b = DailyActivityService(mem_db).get_daily_summary(dev, date(2026, 12, 12))
    assert d_b.has_data is True
    assert d_b.total_distance_m == 0.0
    assert d_b.location_distribution.at_home_sec > 0  # SavedPlace(HOME) fallback works!

    d_empty = DailyActivityService(mem_db).get_daily_summary(dev, date(2026, 12, 11))
    assert d_empty.has_data is False

    weekly = DailyActivityService(mem_db).get_weekly_summary(dev, date(2026, 12, 14))
    assert weekly.active_days_count == 2
    assert weekly.total_distance_m > 300.0
    # Average must divide by 2 active days, NOT 7!
    assert abs(weekly.avg_daily_distance_m - round(weekly.total_distance_m / 2.0, 1)) <= 0.1


def test_scenario_8_cross_midnight_vn(mem_db):
    """Scenario 8: Journey crossing 00:00 VN (17:00 UTC) splits cleanly across both days."""
    dev = _make_device_with_home(mem_db)
    # 23:52 VN (16:52 UTC) -> 00:08 VN next day (17:08 UTC), 30s intervals
    start = datetime(2026, 12, 10, 16, 52, tzinfo=timezone.utc)
    for i in range(0, 33):
        _add_pt(mem_db, dev.id, start + timedelta(seconds=i * 30), 21.0086 + i * 0.00025, 105.7848, 6.0, 1.1)
    mem_db.commit()

    d1 = DailyActivityService(mem_db).get_daily_summary(dev, date(2026, 12, 10))
    d2 = DailyActivityService(mem_db).get_daily_summary(dev, date(2026, 12, 11))
    assert d1.has_data is True and d1.total_distance_m > 200.0
    assert d2.has_data is True and d2.total_distance_m > 200.0
