from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import DeviceStatus, LocationRecord
from app.utils.time_utils import ensure_utc


def compute_live_status(
    db: Session,
    device_id: str,
    status_row: Optional[DeviceStatus],
    now_utc: Optional[datetime] = None,
) -> dict:
    """
    Distinguishes three independent status dimensions:
    1. connection_status: ONLINE | OFFLINE | UNKNOWN
    2. tracking_status:   ACTIVE | PAUSED | STOPPED | UNKNOWN
    3. location_status:   FRESH | STALE | POOR_ACCURACY | UNAVAILABLE
    """
    settings = get_settings()
    now = now_utc or datetime.now(timezone.utc)

    if not status_row:
        return {
            "connection_status": "UNKNOWN",
            "tracking_status": "UNKNOWN",
            "location_status": "UNAVAILABLE",
            "last_location_at": None,
            "last_heartbeat_at": None,
            "updated_at": None,
        }

    # 1. Connection status based on last_heartbeat_at (or last_location_at fallback)
    last_hb = ensure_utc(status_row.last_heartbeat_at)
    last_loc = ensure_utc(status_row.last_location_at)
    latest_contact = max([t for t in (last_hb, last_loc) if t is not None], default=None)

    if latest_contact is None:
        connection_status = "UNKNOWN"
    else:
        elapsed_contact = (now - latest_contact).total_seconds()
        if elapsed_contact <= settings.DEVICE_OFFLINE_TIMEOUT_SEC:
            connection_status = "ONLINE"
        else:
            connection_status = "OFFLINE"

    # 2. Tracking status
    tracking_status = status_row.tracking_status or "UNKNOWN"

    # 3. Location status based on latest location record & freshness
    latest_record = db.scalar(
        select(LocationRecord)
        .where(LocationRecord.device_id == device_id)
        .order_by(desc(LocationRecord.recorded_at))
        .limit(1)
    )

    if latest_record is None or last_loc is None:
        location_status = "UNAVAILABLE"
    else:
        elapsed_loc = (now - last_loc).total_seconds()
        if elapsed_loc > settings.DEVICE_LOCATION_STALE_SEC:
            location_status = "STALE"
        elif latest_record.quality_status in ("POOR", "VERY_POOR"):
            location_status = "POOR_ACCURACY"
        else:
            location_status = "FRESH"

    return {
        "connection_status": connection_status,
        "tracking_status": tracking_status,
        "location_status": location_status,
        "last_location_at": last_loc,
        "last_heartbeat_at": last_hb,
        "updated_at": ensure_utc(status_row.updated_at),
    }
