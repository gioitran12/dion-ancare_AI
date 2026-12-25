from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.models import DeviceStatus, TrackingSession
from app.schemas.location import (
    TrackingSessionResponse,
    TrackingStartRequest,
    TrackingStatusResponse,
    TrackingStopRequest,
)
from app.services.auth_service import AuthContext, check_device_permission, get_auth_context
from app.services.device_status_service import compute_live_status
from app.websocket.manager import ws_manager

router = APIRouter(prefix="/api/v1/gps/tracking", tags=["Tracking"])


@router.post("/start", response_model=TrackingSessionResponse)
async def start_tracking(
    payload: TrackingStartRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, payload.device_id, "send")
    now_utc = datetime.now(timezone.utc)

    # Stop any stale active sessions for this device to prevent duplicate active sessions
    active_sessions = list(
        db.scalars(
            select(TrackingSession).where(
                TrackingSession.device_id == device.id,
                TrackingSession.status == "ACTIVE",
            )
        ).all()
    )
    for s in active_sessions:
        s.status = "STOPPED"
        s.stopped_at = now_utc

    session_obj = TrackingSession(
        device_id=device.id,
        started_at=now_utc,
        status="ACTIVE",
    )
    db.add(session_obj)

    status_row = db.get(DeviceStatus, device.id)
    if not status_row:
        status_row = DeviceStatus(
            device_id=device.id,
            connection_status="ONLINE",
            tracking_status="ACTIVE",
            last_heartbeat_at=now_utc,
            updated_at=now_utc,
        )
        db.add(status_row)
    else:
        status_row.connection_status = "ONLINE"
        status_row.tracking_status = "ACTIVE"
        status_row.last_heartbeat_at = now_utc
        status_row.updated_at = now_utc

    device.last_seen_at = now_utc
    db.commit()
    db.refresh(session_obj)

    await ws_manager.broadcast_event(
        device_id=device.id,
        event_type="TRACKING_STARTED",
        payload={
            "session_id": session_obj.id,
            "started_at": session_obj.started_at.isoformat(),
            "tracking_status": "ACTIVE",
            "connection_status": "ONLINE",
        },
    )
    return TrackingSessionResponse.model_validate(session_obj)


@router.post("/stop", response_model=TrackingSessionResponse)
async def stop_tracking(
    payload: TrackingStopRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, payload.device_id, "send")
    now_utc = datetime.now(timezone.utc)

    target_session = None
    if payload.session_id:
        candidate = db.get(TrackingSession, payload.session_id)
        if candidate and candidate.device_id == device.id:
            target_session = candidate

    if not target_session:
        target_session = db.scalar(
            select(TrackingSession)
            .where(
                TrackingSession.device_id == device.id,
                TrackingSession.status == "ACTIVE",
            )
            .order_by(desc(TrackingSession.started_at))
            .limit(1)
        )

    if target_session:
        target_session.status = "STOPPED"
        target_session.stopped_at = now_utc
    else:
        target_session = TrackingSession(
            device_id=device.id,
            started_at=now_utc,
            stopped_at=now_utc,
            status="STOPPED",
        )
        db.add(target_session)

    status_row = db.get(DeviceStatus, device.id)
    if not status_row:
        status_row = DeviceStatus(
            device_id=device.id,
            connection_status="ONLINE",
            tracking_status="STOPPED",
            last_heartbeat_at=now_utc,
            updated_at=now_utc,
        )
        db.add(status_row)
    else:
        status_row.tracking_status = "STOPPED"
        status_row.last_heartbeat_at = now_utc
        status_row.updated_at = now_utc

    db.commit()
    db.refresh(target_session)

    await ws_manager.broadcast_event(
        device_id=device.id,
        event_type="TRACKING_STOPPED",
        payload={
            "session_id": target_session.id,
            "stopped_at": target_session.stopped_at.isoformat() if target_session.stopped_at else now_utc.isoformat(),
            "tracking_status": "STOPPED",
        },
    )
    return TrackingSessionResponse.model_validate(target_session)


@router.get("/status/{device_id}", response_model=TrackingStatusResponse)
def get_tracking_status(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    status_row = db.get(DeviceStatus, device.id)
    live = compute_live_status(db, device.id, status_row)

    active_session = db.scalar(
        select(TrackingSession)
        .where(
            TrackingSession.device_id == device.id,
            TrackingSession.status == "ACTIVE",
        )
        .order_by(desc(TrackingSession.started_at))
        .limit(1)
    )
    settings = get_settings()

    return TrackingStatusResponse(
        device_id=device.id,
        connection_status=live["connection_status"],
        tracking_status=live["tracking_status"],
        location_status=live["location_status"],
        active_session=TrackingSessionResponse.model_validate(active_session) if active_session else None,
        last_location_at=live["last_location_at"],
        last_heartbeat_at=live["last_heartbeat_at"],
        thresholds={
            "heartbeat_interval_sec": settings.DEVICE_HEARTBEAT_INTERVAL_SEC,
            "location_stale_sec": settings.DEVICE_LOCATION_STALE_SEC,
            "offline_timeout_sec": settings.DEVICE_OFFLINE_TIMEOUT_SEC,
        },
    )
