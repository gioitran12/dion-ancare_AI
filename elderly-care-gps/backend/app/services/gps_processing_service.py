from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from app.adapters.base import LocationFilterInterface, NoOpLocationFilter
from app.core.config import get_settings
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


@dataclass
class ReferencePoint:
    latitude: float
    longitude: float
    accuracy_m: Optional[float]
    recorded_at: datetime


@dataclass
class GPSAssessmentResult:
    quality_status: str
    is_outlier: bool
    rejection_reason: Optional[str]
    derived_speed_mps: Optional[float] = None
    distance_from_prev_m: Optional[float] = None


def classify_accuracy(accuracy_m: Optional[float]) -> str:
    """
    Experimental accuracy tier classification (configurable via environment).
    NOTE: Reported accuracy is an OS/browser estimate, not a verified ground-truth error.
    """
    if accuracy_m is None:
        return "UNKNOWN"
    settings = get_settings()
    if accuracy_m <= settings.GPS_ACCURACY_EXCELLENT_M:
        return "EXCELLENT"
    if accuracy_m <= settings.GPS_ACCURACY_GOOD_M:
        return "GOOD"
    if accuracy_m <= settings.GPS_ACCURACY_MEDIUM_M:
        return "MEDIUM"
    if accuracy_m <= settings.GPS_ACCURACY_POOR_M:
        return "POOR"
    return "VERY_POOR"


def assess_gps_point(
    latitude: float,
    longitude: float,
    accuracy_m: Optional[float],
    speed_mps: Optional[float],
    recorded_at: datetime,
    prev_point: Optional[ReferencePoint] = None,
    location_filter: Optional[LocationFilterInterface] = None,
) -> GPSAssessmentResult:
    """
    Step 2 (Accuracy Assessment) + Step 3 (Speed-based Outlier Detection).
    Raw points are NEVER deleted; outliers are flagged with a clear reason.
    """
    settings = get_settings()
    active_filter = location_filter or NoOpLocationFilter()
    rec_utc = ensure_utc(recorded_at)
    assert rec_utc is not None

    # Pass through filter boundary (Phase 1: NoOp; Phase 2: Kalman/Smoothing)
    _ = active_filter.filter_point(latitude, longitude, accuracy_m, rec_utc.timestamp())

    quality_status = classify_accuracy(accuracy_m)

    if prev_point is None:
        return GPSAssessmentResult(
            quality_status=quality_status,
            is_outlier=False,
            rejection_reason=None,
        )

    prev_utc = ensure_utc(prev_point.recorded_at)
    assert prev_utc is not None
    dt = (rec_utc - prev_utc).total_seconds()

    # If out-of-order or same timestamp, compute distance safely
    if dt <= 0:
        dist = haversine_distance_m(prev_point.latitude, prev_point.longitude, latitude, longitude)
        combined_acc = (prev_point.accuracy_m or 0.0) + (accuracy_m or 0.0)
        if dt == 0 and dist > max(settings.GPS_OUTLIER_MIN_DISTANCE_M, combined_acc * 1.5):
            return GPSAssessmentResult(
                quality_status=quality_status,
                is_outlier=True,
                rejection_reason=f"GPS jump at identical timestamp ({dist:.1f}m)",
                derived_speed_mps=None,
                distance_from_prev_m=dist,
            )
        return GPSAssessmentResult(
            quality_status=quality_status,
            is_outlier=False,
            rejection_reason=None,
            distance_from_prev_m=dist,
        )

    dist = haversine_distance_m(prev_point.latitude, prev_point.longitude, latitude, longitude)

    # Long data gap: do not falsely flag as outlier solely because the device moved while offline
    if dt > settings.GPS_SEGMENT_GAP_SECONDS:
        return GPSAssessmentResult(
            quality_status=quality_status,
            is_outlier=False,
            rejection_reason=None,
            derived_speed_mps=dist / dt,
            distance_from_prev_m=dist,
        )

    # Account for combined accuracy uncertainty so jitter within accuracy radius isn't misclassified
    acc1 = prev_point.accuracy_m if prev_point.accuracy_m is not None else 15.0
    acc2 = accuracy_m if accuracy_m is not None else 15.0
    effective_dist = max(0.0, dist - (acc1 + acc2))
    derived_speed = effective_dist / dt if dt > 0 else 0.0

    # Allow vehicle speeds up to GPS_OUTLIER_MAX_SPEED_MPS (default 45 m/s ~ 162 km/h).
    # If browser reports a plausible vehicle speed consistent with derived speed, respect it up to max limit.
    max_speed = settings.GPS_OUTLIER_MAX_SPEED_MPS
    if speed_mps is not None and 0 <= speed_mps <= max_speed:
        effective_limit = max(max_speed, speed_mps * 1.5)
    else:
        effective_limit = max_speed

    if dist >= settings.GPS_OUTLIER_MIN_DISTANCE_M and derived_speed > effective_limit:
        return GPSAssessmentResult(
            quality_status=quality_status,
            is_outlier=True,
            rejection_reason=(
                f"Unrealistic speed jump: {derived_speed:.1f} m/s "
                f"({dist:.1f}m in {dt:.1f}s, limit {effective_limit:.1f} m/s)"
            ),
            derived_speed_mps=derived_speed,
            distance_from_prev_m=dist,
        )

    return GPSAssessmentResult(
        quality_status=quality_status,
        is_outlier=False,
        rejection_reason=None,
        derived_speed_mps=derived_speed,
        distance_from_prev_m=dist,
    )
