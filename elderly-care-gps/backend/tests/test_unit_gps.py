import math
from datetime import datetime, timedelta, timezone

from app.services.gps_processing_service import (
    ReferencePoint,
    assess_gps_point,
    classify_accuracy,
)
from app.services.validation_service import validate_location_payload
from app.utils.geo import haversine_distance_m


def test_haversine_known_distance():
    # Hanoi Hoan Kiem Lake (21.0285, 105.8542) to Hanoi Opera House (21.0245, 105.8576) ~ 567m
    d = haversine_distance_m(21.0285, 105.8542, 21.0245, 105.8576)
    assert 500 < d < 650
    # Same point = 0
    assert haversine_distance_m(21.0285, 105.8542, 21.0285, 105.8542) == 0.0


def test_validation_coordinates_and_bounds():
    now = datetime.now(timezone.utc)
    assert validate_location_payload(21.0285, 105.8542, 8.5, 12.0, 1.2, 90.0, now).valid is True
    assert validate_location_payload(91.0, 105.8542, 8.5, None, None, None, now).valid is False
    assert validate_location_payload(21.0285, 181.0, 8.5, None, None, None, now).valid is False
    assert validate_location_payload(math.nan, 105.8542, 8.5, None, None, None, now).valid is False
    assert validate_location_payload(21.0285, math.inf, 8.5, None, None, None, now).valid is False
    assert validate_location_payload(21.0285, 105.8542, -5.0, None, None, None, now).valid is False
    assert validate_location_payload(21.0285, 105.8542, 10.0, None, -1.0, None, now).valid is False
    assert validate_location_payload(21.0285, 105.8542, 10.0, None, None, 365.0, now).valid is False


def test_validation_timestamp_future_and_past():
    now = datetime.now(timezone.utc)
    future = now + timedelta(minutes=20)
    assert validate_location_payload(21.0, 105.8, 10.0, None, None, None, future, now_utc=now).valid is False
    ancient = datetime(2015, 1, 1, tzinfo=timezone.utc)
    assert validate_location_payload(21.0, 105.8, 10.0, None, None, None, ancient, now_utc=now).valid is False


def test_accuracy_classification():
    assert classify_accuracy(None) == "UNKNOWN"
    assert classify_accuracy(5.0) == "EXCELLENT"
    assert classify_accuracy(10.0) == "EXCELLENT"
    assert classify_accuracy(25.0) == "GOOD"
    assert classify_accuracy(45.0) == "MEDIUM"
    assert classify_accuracy(80.0) == "POOR"
    assert classify_accuracy(150.0) == "VERY_POOR"


def test_outlier_detection_walking_vehicle_and_teleport():
    t0 = datetime(2026, 12, 8, 7, 0, 0, tzinfo=timezone.utc)
    prev = ReferencePoint(latitude=21.0285, longitude=105.8542, accuracy_m=10.0, recorded_at=t0)

    # Normal walking (~1.4 m/s over 10s = ~14m)
    res_walk = assess_gps_point(21.02862, 105.8542, 10.0, 1.3, t0 + timedelta(seconds=10), prev)
    assert res_walk.is_outlier is False

    # Normal vehicle (~20 m/s = 72 km/h over 10s = 200m) -> NOT an outlier!
    res_car = assess_gps_point(21.0303, 105.8542, 12.0, 20.0, t0 + timedelta(seconds=10), prev)
    assert res_car.is_outlier is False

    # Teleport jump (~5 km in 5 seconds = 1000 m/s) -> OUTLIER!
    res_jump = assess_gps_point(21.0735, 105.8542, 10.0, None, t0 + timedelta(seconds=5), prev)
    assert res_jump.is_outlier is True
    assert res_jump.rejection_reason is not None

    # After a long data gap (10 minutes), 5 km is plausible (~8.3 m/s) -> NOT an outlier
    res_gap = assess_gps_point(21.0735, 105.8542, 10.0, None, t0 + timedelta(minutes=10), prev)
    assert res_gap.is_outlier is False
