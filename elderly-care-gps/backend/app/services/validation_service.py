import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.config import get_settings
from app.utils.time_utils import ensure_utc


@dataclass
class ValidationResult:
    valid: bool
    error_code: Optional[str] = None
    message: Optional[str] = None


def _is_finite(val: Optional[float]) -> bool:
    if val is None:
        return True
    return math.isfinite(val)


def validate_location_payload(
    latitude: float,
    longitude: float,
    accuracy_m: Optional[float],
    altitude_m: Optional[float],
    speed_mps: Optional[float],
    heading_deg: Optional[float],
    recorded_at: datetime,
    now_utc: Optional[datetime] = None,
    allow_historical_replay: bool = False,
) -> ValidationResult:
    settings = get_settings()

    if not math.isfinite(latitude) or not math.isfinite(longitude):
        return ValidationResult(False, "INVALID_COORDINATES", "Tọa độ không hợp lệ (NaN hoặc Infinity).")

    if latitude < -90.0 or latitude > 90.0:
        return ValidationResult(False, "LATITUDE_OUT_OF_RANGE", "Vĩ độ phải nằm trong khoảng [-90, 90].")

    if longitude < -180.0 or longitude > 180.0:
        return ValidationResult(False, "LONGITUDE_OUT_OF_RANGE", "Kinh độ phải nằm trong khoảng [-180, 180].")

    if not _is_finite(accuracy_m):
        return ValidationResult(False, "INVALID_ACCURACY", "Sai số vị trí không hợp lệ (NaN hoặc Infinity).")
    if accuracy_m is not None and accuracy_m < 0.0:
        return ValidationResult(False, "NEGATIVE_ACCURACY", "Sai số vị trí không được âm.")

    if not _is_finite(altitude_m):
        return ValidationResult(False, "INVALID_ALTITUDE", "Độ cao không hợp lệ (NaN hoặc Infinity).")

    if not _is_finite(speed_mps):
        return ValidationResult(False, "INVALID_SPEED", "Tốc độ không hợp lệ (NaN hoặc Infinity).")
    if speed_mps is not None and speed_mps < 0.0:
        return ValidationResult(False, "NEGATIVE_SPEED", "Tốc độ không được âm.")

    if not _is_finite(heading_deg):
        return ValidationResult(False, "INVALID_HEADING", "Hướng di chuyển không hợp lệ (NaN hoặc Infinity).")
    if heading_deg is not None and (heading_deg < 0.0 or heading_deg > 360.0):
        return ValidationResult(False, "HEADING_OUT_OF_RANGE", "Hướng di chuyển phải nằm trong khoảng [0, 360].")

    rec_utc = ensure_utc(recorded_at)
    if rec_utc is None:
        return ValidationResult(False, "INVALID_TIMESTAMP", "Thời gian ghi nhận không hợp lệ.")

    ref_now = now_utc or datetime.now(timezone.utc)
    max_future = ref_now + timedelta(seconds=settings.GPS_MAX_FUTURE_SKEW_SECONDS)
    if rec_utc > max_future:
        return ValidationResult(
            False,
            "FUTURE_TIMESTAMP",
            "Thời gian ghi nhận vượt quá giới hạn lệch đồng hồ cho phép trong tương lai.",
        )

    min_year = 2000 if allow_historical_replay else 2020
    if rec_utc.year < min_year:
        return ValidationResult(False, "TIMESTAMP_TOO_OLD", "Thời gian ghi nhận không hợp lệ (quá cũ).")

    return ValidationResult(True)
