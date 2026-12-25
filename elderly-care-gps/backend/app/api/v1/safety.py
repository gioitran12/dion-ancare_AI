import csv
import io
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import AbsenceSession, Alert, Device, DeviceAccess, Geofence
from app.schemas.safety import (
    AbsenceConfigUpdateRequest,
    AbsenceSessionResponse,
    AbsenceStatusResponse,
    AlertResolveRequest,
    AlertResponse,
    AlertSeverity,
    AlertStatsResponse,
    AlertStatus,
    AlertType,
    PushConfigResponse,
    PushSubscribeRequest,
    PushSubscriptionResponse,
    PushToggleRequest,
)
from app.services.alert_service import AlertService
from app.services.auth_service import AuthContext, check_device_permission, get_auth_context
from app.services.geofence_service import GeofenceService
from app.services.push_service import PushService
from app.services.safety_monitoring_service import SafetyMonitoringService
from app.utils.time_utils import ensure_utc

router = APIRouter(prefix="/api/v1/gps", tags=["Smart Safety & Alerts"])


def _require_user(auth: AuthContext) -> str:
    if auth.token_type == "device_sender" or auth.user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chỉ tài khoản người dùng được phân quyền mới có quyền truy cập chức năng này.",
        )
    return auth.user.id


def _accessible_device_ids(db: Session, auth: AuthContext) -> List[str]:
    _require_user(auth)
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


# ===========================
# 1. ABSENCE MONITORING APIs
# ===========================

@router.get("/absence/{device_id}/status", response_model=AbsenceStatusResponse)
def get_absence_status(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    return SafetyMonitoringService(db).get_device_absence_status(device)


@router.patch("/absence/{device_id}/config", response_model=AbsenceStatusResponse)
def update_absence_config(
    device_id: str,
    payload: AbsenceConfigUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    device = check_device_permission(db, auth, device_id, "manage")
    safety = SafetyMonitoringService(db)
    gf_svc = GeofenceService(db)

    home_gf: Optional[Geofence] = None
    if payload.home_geofence_id:
        home_gf = db.get(Geofence, payload.home_geofence_id)
        if not home_gf or home_gf.device_id != device.id:
            raise HTTPException(status_code=404, detail="Không tìm thấy vùng an toàn HOME thuộc thiết bị này.")
        home_gf.is_primary_home = True
        gf_svc._enforce_single_primary_home(device.id, home_gf.id)
    else:
        home_gf = safety.get_primary_home(device.id)
        if home_gf is None:
            raise HTTPException(
                status_code=400,
                detail="Thiết bị chưa có vùng HOME chính. Vui lòng tạo hoặc chọn một vùng an toàn làm HOME chính trước.",
            )

    if payload.prolonged_absence_enabled is not None:
        home_gf.prolonged_absence_enabled = payload.prolonged_absence_enabled
    if payload.max_absence_minutes is not None:
        home_gf.max_absence_minutes = payload.max_absence_minutes
    if payload.alert_on_exit is not None:
        home_gf.alert_on_exit = payload.alert_on_exit
    if payload.alert_on_enter is not None:
        home_gf.alert_on_enter = payload.alert_on_enter
    if payload.signal_lost_alert_enabled is not None:
        home_gf.signal_lost_alert_enabled = payload.signal_lost_alert_enabled
    home_gf.updated_by_user_id = user_id
    home_gf.updated_at = datetime.now(timezone.utc)
    db.commit()

    return safety.get_device_absence_status(device)


@router.get("/absence/{device_id}/sessions", response_model=List[AbsenceSessionResponse])
def list_absence_sessions(
    device_id: str,
    limit: int = Query(100, ge=1, le=500),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    safety = SafetyMonitoringService(db)
    safety.check_due_absences(device_id=device.id)
    sessions = list(
        db.execute(
            select(AbsenceSession)
            .where(AbsenceSession.device_id == device.id)
            .order_by(AbsenceSession.started_at.desc())
            .limit(limit)
        ).scalars().all()
    )
    gf_ids = list({s.home_geofence_id for s in sessions if s.home_geofence_id})
    gf_map = (
        {g.id: g.name for g in db.execute(select(Geofence).where(Geofence.id.in_(gf_ids))).scalars().all()}
        if gf_ids
        else {}
    )
    return [
        safety.serialize_session(s, device.device_name, gf_map.get(s.home_geofence_id or ""))
        for s in sessions
    ]


@router.get("/absence/{device_id}/sessions/export")
def export_absence_sessions_csv(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    sessions = list_absence_sessions(device_id=device_id, limit=500, auth=auth, db=db)
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerow(
        [
            "session_id",
            "elderly_id",
            "device_id",
            "device_name",
            "home_geofence_name",
            "started_at",
            "due_at",
            "returned_at",
            "status",
            "actual_absence_minutes",
            "elapsed_minutes",
            "alert_created_at",
            "notes",
        ]
    )
    for s in sessions:
        w.writerow(
            [
                s.id,
                s.elderly_id or "",
                s.device_id,
                s.device_name or "",
                s.home_geofence_name or "",
                s.started_at.isoformat(),
                s.due_at.isoformat(),
                s.returned_at.isoformat() if s.returned_at else "",
                s.status,
                s.actual_absence_minutes if s.actual_absence_minutes is not None else "",
                s.elapsed_minutes,
                s.alert_created_at.isoformat() if s.alert_created_at else "",
                s.notes or "",
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="absence_sessions.csv"'},
    )


# ===========================
# 2. CENTRAL ALERT CENTER APIs
# ===========================

@router.get("/alerts/stats", response_model=AlertStatsResponse)
def get_alert_stats(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    allowed_ids = _accessible_device_ids(db, auth)
    # Refresh any due absence sessions on accessible devices
    if allowed_ids:
        SafetyMonitoringService(db).check_due_absences()
    return AlertService(db).compute_stats(allowed_ids, user_id)


@router.get("/alerts", response_model=List[AlertResponse])
def list_alerts(
    device_id: Optional[str] = Query(None),
    elderly_id: Optional[str] = Query(None),
    alert_type: Optional[AlertType] = Query(None),
    severity: Optional[AlertSeverity] = Query(None),
    alert_status: Optional[AlertStatus] = Query(None, alias="status"),
    q: Optional[str] = Query(None, max_length=120),
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    limit: int = Query(200, ge=1, le=500),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    if device_id:
        check_device_permission(db, auth, device_id, "view")
        allowed_ids = [device_id]
    else:
        allowed_ids = _accessible_device_ids(db, auth)
        if not allowed_ids:
            return []

    SafetyMonitoringService(db).check_due_absences(device_id=device_id)

    stmt = select(Alert).where(Alert.device_id.in_(allowed_ids))
    if elderly_id:
        stmt = stmt.where(Alert.elderly_id == elderly_id)
    if alert_type:
        stmt = stmt.where(Alert.alert_type == alert_type)
    if severity:
        stmt = stmt.where(Alert.severity == severity)
    if alert_status:
        stmt = stmt.where(Alert.status == alert_status)
    if from_time:
        stmt = stmt.where(Alert.created_at >= ensure_utc(from_time))
    if to_time:
        stmt = stmt.where(Alert.created_at <= ensure_utc(to_time))
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Alert.title.ilike(like), Alert.message.ilike(like)))

    rows = list(db.execute(stmt.order_by(Alert.created_at.desc()).limit(limit)).scalars().all())
    return AlertService(db).serialize_alerts(rows, current_user_id=user_id)


@router.get("/alerts/export")
def export_alerts_csv(
    device_id: Optional[str] = Query(None),
    alert_type: Optional[AlertType] = Query(None),
    alert_status: Optional[AlertStatus] = Query(None, alias="status"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    alerts = list_alerts(
        device_id=device_id,
        elderly_id=None,
        alert_type=alert_type,
        severity=None,
        alert_status=alert_status,
        q=None,
        from_time=None,
        to_time=None,
        limit=500,
        auth=auth,
        db=db,
    )
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerow(
        [
            "alert_id",
            "event_id",
            "created_at",
            "elderly_id",
            "device_name",
            "alert_type",
            "severity",
            "status",
            "title",
            "message",
            "latitude",
            "longitude",
            "accuracy_m",
            "acknowledged_by",
            "resolved_by",
            "resolution_note",
        ]
    )
    for a in alerts:
        w.writerow(
            [
                a.id,
                a.event_id,
                a.created_at.isoformat(),
                a.elderly_id or "",
                a.device_name or a.device_id,
                a.alert_type,
                a.severity,
                a.status,
                a.title,
                a.message,
                a.latitude if a.latitude is not None else "",
                a.longitude if a.longitude is not None else "",
                a.accuracy_m if a.accuracy_m is not None else "",
                a.acknowledged_by_username or "",
                a.resolved_by_username or "",
                a.resolution_note or "",
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="safety_alerts.csv"'},
    )


@router.get("/alerts/{alert_id}", response_model=AlertResponse)
def get_alert_detail(
    alert_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    alert = db.get(Alert, alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
    check_device_permission(db, auth, alert.device_id, "view")
    return AlertService(db).serialize_alerts([alert], current_user_id=user_id)[0]


@router.patch("/alerts/{alert_id}/read", response_model=AlertResponse)
def mark_alert_read(
    alert_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    alert = db.get(Alert, alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
    check_device_permission(db, auth, alert.device_id, "view")
    updated = AlertService(db).mark_read(alert, user_id)
    return AlertService(db).serialize_alerts([updated], current_user_id=user_id)[0]


@router.patch("/alerts/{alert_id}/acknowledge", response_model=AlertResponse)
def acknowledge_alert(
    alert_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    alert = db.get(Alert, alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
    check_device_permission(db, auth, alert.device_id, "view")
    updated = AlertService(db).acknowledge_alert(alert, user_id)
    return AlertService(db).serialize_alerts([updated], current_user_id=user_id)[0]


@router.patch("/alerts/{alert_id}/resolve", response_model=AlertResponse)
def resolve_alert(
    alert_id: str,
    payload: AlertResolveRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    alert = db.get(Alert, alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Không tìm thấy cảnh báo.")
    check_device_permission(db, auth, alert.device_id, "manage")
    updated = AlertService(db).resolve_alert(alert, user_id, payload.resolution_note)
    return AlertService(db).serialize_alerts([updated], current_user_id=user_id)[0]


# ===========================
# 3. WEB PUSH NOTIFICATION APIs
# ===========================

@router.get("/push/config", response_model=PushConfigResponse)
def get_push_config(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    svc = PushService(db)
    subs = svc.list_user_subscriptions(user_id)
    return PushConfigResponse(
        vapid_public_key=svc.get_vapid_public_key(),
        web_push_supported_by_server=svc.is_supported(),
        active_subscriptions_count=sum(1 for s in subs if s.is_active),
        subscriptions=[
            PushSubscriptionResponse(
                id=s.id,
                user_id=s.user_id,
                endpoint=s.endpoint,
                is_active=s.is_active,
                last_status=s.last_status,
                created_at=ensure_utc(s.created_at) or s.created_at,
                updated_at=ensure_utc(s.updated_at) or s.updated_at,
            )
            for s in subs
        ],
        ios_safari_note=(
            "Trên iPhone (iOS 16.4+), Web Push chỉ hoạt động sau khi bạn thêm trang web vào Màn hình chính "
            "(Chia sẻ → Thêm vào MH chính) và mở ứng dụng từ biểu tượng đó để cấp quyền Thông báo. "
            "Nếu trình duyệt không hỗ trợ Push, mọi cảnh báo vẫn được lưu và hiển thị đầy đủ trong Alert Center."
        ),
    )


@router.post("/push/subscribe", response_model=PushSubscriptionResponse, status_code=status.HTTP_201_CREATED)
def subscribe_push(
    payload: PushSubscribeRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    s = PushService(db).register_subscription(
        user_id=user_id,
        endpoint=payload.endpoint,
        public_key=payload.p256dh,
        auth_key=payload.auth,
        user_agent=payload.user_agent,
    )
    return PushSubscriptionResponse(
        id=s.id,
        user_id=s.user_id,
        endpoint=s.endpoint,
        is_active=s.is_active,
        last_status=s.last_status,
        created_at=ensure_utc(s.created_at) or s.created_at,
        updated_at=ensure_utc(s.updated_at) or s.updated_at,
    )


@router.post("/push/unsubscribe")
def unsubscribe_push(
    endpoint: str = Query(..., min_length=10),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    removed = PushService(db).unregister_subscription(user_id, endpoint)
    return {"removed": removed}


@router.patch("/push/toggle")
def toggle_push(
    payload: PushToggleRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    user_id = _require_user(auth)
    count = PushService(db).toggle_user_subscriptions(user_id, payload.is_active)
    return {"updated_count": count, "is_active": payload.is_active}
