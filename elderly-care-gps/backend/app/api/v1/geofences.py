import csv
import io
from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import Device, DeviceAccess, Geofence, GeofenceEvent, GeofenceState
from app.schemas.geofence import (
    GeofenceCreateRequest,
    GeofenceEventResponse,
    GeofenceEventType,
    GeofenceResponse,
    GeofenceSummaryResponse,
    GeofenceToggleRequest,
    GeofenceUpdateRequest,
)
from app.services.auth_service import AuthContext, check_device_permission, get_auth_context
from app.services.geofence_service import (
    GeofenceService,
    serialize_geofence,
    serialize_geofence_event,
)
from app.utils.time_utils import ensure_utc

router = APIRouter(prefix="/api/v1/gps/geofences", tags=["Geofences"])


def _accessible_device_ids(db: Session, auth: AuthContext) -> List[str]:
    if auth.token_type == "device_sender":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token thiết bị không có quyền truy cập quản lý vùng an toàn.",
        )
    assert auth.user is not None
    if auth.user.role == "admin":
        return list(db.execute(select(Device.id)).scalars().all())
    rows = db.execute(
        select(DeviceAccess.device_id).where(
            DeviceAccess.user_id == auth.user.id,
            DeviceAccess.revoked_at.is_(None),
        )
    ).scalars().all()
    return list(set(rows))


def _get_geofence_or_404(db: Session, geofence_id: str) -> Geofence:
    gf = db.get(Geofence, geofence_id)
    if not gf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy vùng an toàn.",
        )
    return gf


@router.post("", response_model=GeofenceResponse, status_code=status.HTTP_201_CREATED)
def create_geofence(
    payload: GeofenceCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, payload.device_id, "manage")
    actor_id = auth.user.id if auth.user else None
    svc = GeofenceService(db)
    gf = svc.create_geofence(payload, actor_user_id=actor_id)
    st = db.execute(select(GeofenceState).where(GeofenceState.geofence_id == gf.id)).scalar_one_or_none()
    return serialize_geofence(
        gf,
        device_name=device.device_name,
        elderly_id=device.external_device_id,
        st=st,
    )


@router.get("", response_model=List[GeofenceResponse])
def list_geofences(
    device_id: Optional[str] = Query(None),
    is_active: Optional[bool] = Query(None),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    if device_id:
        device = check_device_permission(db, auth, device_id, "view")
        allowed_ids = [device.id]
    else:
        allowed_ids = _accessible_device_ids(db, auth)
        if not allowed_ids:
            return []

    stmt = select(Geofence).where(Geofence.device_id.in_(allowed_ids))
    if is_active is not None:
        stmt = stmt.where(Geofence.is_active.is_(is_active))
    zones = list(db.execute(stmt.order_by(Geofence.created_at.desc())).scalars().all())
    if not zones:
        return []

    dev_map: Dict[str, Device] = {
        d.id: d
        for d in db.execute(select(Device).where(Device.id.in_(allowed_ids))).scalars().all()
    }
    st_map: Dict[str, GeofenceState] = {
        st.geofence_id: st
        for st in db.execute(select(GeofenceState).where(GeofenceState.device_id.in_(allowed_ids))).scalars().all()
    }
    now_utc = datetime.now(timezone.utc)
    return [
        serialize_geofence(
            gf,
            device_name=dev_map[gf.device_id].device_name if gf.device_id in dev_map else None,
            elderly_id=dev_map[gf.device_id].external_device_id if gf.device_id in dev_map else None,
            st=st_map.get(gf.id),
            now_utc=now_utc,
        )
        for gf in zones
    ]


@router.get("/summary/{device_id}", response_model=GeofenceSummaryResponse)
def get_device_geofence_summary(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    return GeofenceService(db).get_device_summary(device)


@router.get("/events", response_model=List[GeofenceEventResponse])
def list_geofence_events(
    device_id: Optional[str] = Query(None),
    geofence_id: Optional[str] = Query(None),
    event_type: Optional[GeofenceEventType] = Query(None),
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    unacknowledged_only: bool = Query(False),
    limit: int = Query(200, ge=1, le=1000),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    if device_id:
        check_device_permission(db, auth, device_id, "view")
        allowed_ids = [device_id]
    else:
        allowed_ids = _accessible_device_ids(db, auth)
        if not allowed_ids:
            return []

    stmt = select(GeofenceEvent).where(GeofenceEvent.device_id.in_(allowed_ids))
    if geofence_id:
        stmt = stmt.where(GeofenceEvent.geofence_id == geofence_id)
    if event_type:
        stmt = stmt.where(GeofenceEvent.event_type == event_type)
    if from_time:
        stmt = stmt.where(GeofenceEvent.recorded_at >= ensure_utc(from_time))
    if to_time:
        stmt = stmt.where(GeofenceEvent.recorded_at <= ensure_utc(to_time))
    if unacknowledged_only:
        stmt = stmt.where(GeofenceEvent.acknowledged.is_(False))

    events = list(
        db.execute(stmt.order_by(GeofenceEvent.recorded_at.desc()).limit(limit)).scalars().all()
    )
    if not events:
        return []

    gf_ids = list({e.geofence_id for e in events})
    dev_ids = list({e.device_id for e in events})
    gf_map = {
        g.id: g for g in db.execute(select(Geofence).where(Geofence.id.in_(gf_ids))).scalars().all()
    }
    dev_map = {
        d.id: d for d in db.execute(select(Device).where(Device.id.in_(dev_ids))).scalars().all()
    }
    return [
        serialize_geofence_event(
            ev,
            geofence_name=gf_map[ev.geofence_id].name if ev.geofence_id in gf_map else None,
            geofence_category=gf_map[ev.geofence_id].category if ev.geofence_id in gf_map else None,
            device_name=dev_map[ev.device_id].device_name if ev.device_id in dev_map else None,
            elderly_id=dev_map[ev.device_id].external_device_id if ev.device_id in dev_map else None,
        )
        for ev in events
    ]


@router.get("/events/export")
def export_geofence_events_csv(
    device_id: Optional[str] = Query(None),
    geofence_id: Optional[str] = Query(None),
    event_type: Optional[GeofenceEventType] = Query(None),
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    events = list_geofence_events(
        device_id=device_id,
        geofence_id=geofence_id,
        event_type=event_type,
        from_time=from_time,
        to_time=to_time,
        unacknowledged_only=False,
        limit=1000,
        auth=auth,
        db=db,
    )
    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Excel
    writer = csv.writer(buf)
    writer.writerow(
        [
            "event_id",
            "recorded_at",
            "device_name",
            "geofence_name",
            "geofence_category",
            "event_type",
            "latitude",
            "longitude",
            "accuracy_m",
            "distance_to_center_m",
            "confidence_status",
            "acknowledged",
            "confirmation_details",
        ]
    )
    for ev in events:
        writer.writerow(
            [
                ev.event_id,
                ev.recorded_at.isoformat(),
                ev.device_name or ev.device_id,
                ev.geofence_name or ev.geofence_id,
                ev.geofence_category or "",
                ev.event_type,
                ev.latitude,
                ev.longitude,
                ev.accuracy_m if ev.accuracy_m is not None else "",
                ev.distance_to_center_m,
                ev.confidence_status,
                "YES" if ev.acknowledged else "NO",
                ev.confirmation_details or "",
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="geofence_events.csv"'},
    )


@router.patch("/events/{event_row_id}/acknowledge", response_model=GeofenceEventResponse)
def acknowledge_geofence_event(
    event_row_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    ev = db.get(GeofenceEvent, event_row_id)
    if not ev:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy sự kiện cảnh báo.",
        )
    device = check_device_permission(db, auth, ev.device_id, "view")
    if not ev.acknowledged:
        ev.acknowledged = True
        ev.acknowledged_at = datetime.now(timezone.utc)
        ev.acknowledged_by_user_id = auth.user.id if auth.user else None
        db.commit()
        db.refresh(ev)
    gf = db.get(Geofence, ev.geofence_id)
    return serialize_geofence_event(
        ev,
        geofence_name=gf.name if gf else None,
        geofence_category=gf.category if gf else None,
        device_name=device.device_name,
        elderly_id=device.external_device_id,
    )


@router.get("/{geofence_id}", response_model=GeofenceResponse)
def get_geofence(
    geofence_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    gf = _get_geofence_or_404(db, geofence_id)
    device = check_device_permission(db, auth, gf.device_id, "view")
    st = db.execute(select(GeofenceState).where(GeofenceState.geofence_id == gf.id)).scalar_one_or_none()
    return serialize_geofence(
        gf,
        device_name=device.device_name,
        elderly_id=device.external_device_id,
        st=st,
    )


@router.patch("/{geofence_id}", response_model=GeofenceResponse)
def update_geofence(
    geofence_id: str,
    payload: GeofenceUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    gf = _get_geofence_or_404(db, geofence_id)
    device = check_device_permission(db, auth, gf.device_id, "manage")
    actor_id = auth.user.id if auth.user else None
    updated = GeofenceService(db).update_geofence(gf, payload, actor_user_id=actor_id)
    st = db.execute(select(GeofenceState).where(GeofenceState.geofence_id == updated.id)).scalar_one_or_none()
    return serialize_geofence(
        updated,
        device_name=device.device_name,
        elderly_id=device.external_device_id,
        st=st,
    )


@router.patch("/{geofence_id}/toggle", response_model=GeofenceResponse)
def toggle_geofence(
    geofence_id: str,
    payload: GeofenceToggleRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    gf = _get_geofence_or_404(db, geofence_id)
    device = check_device_permission(db, auth, gf.device_id, "manage")
    actor_id = auth.user.id if auth.user else None
    updated = GeofenceService(db).toggle_geofence(gf, payload.is_active, actor_user_id=actor_id)
    st = db.execute(select(GeofenceState).where(GeofenceState.geofence_id == updated.id)).scalar_one_or_none()
    return serialize_geofence(
        updated,
        device_name=device.device_name,
        elderly_id=device.external_device_id,
        st=st,
    )


@router.delete("/{geofence_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_geofence(
    geofence_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    gf = _get_geofence_or_404(db, geofence_id)
    check_device_permission(db, auth, gf.device_id, "manage")
    GeofenceService(db).delete_geofence(gf)
    return None
