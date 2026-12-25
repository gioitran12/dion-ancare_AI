from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import create_access_token, generate_pairing_code, hash_secret_code
from app.database.session import get_db
from app.models import Device, DeviceAccess, DeviceStatus, User
from app.schemas.device import (
    DeviceCreate,
    DevicePairRequest,
    DevicePairResponse,
    DeviceResponse,
    DeviceRevokeRequest,
    DeviceRevokeResponse,
    DeviceStatusSummary,
    DeviceUpdate,
    HeartbeatRequest,
    HeartbeatResponse,
)
from app.services.auth_service import (
    AuthContext,
    check_device_permission,
    get_auth_context,
    get_current_user,
    get_user_device_roles,
)
from app.services.device_status_service import compute_live_status
from app.utils.time_utils import ensure_utc
from app.websocket.manager import ws_manager

router = APIRouter(prefix="/api/v1/gps/devices", tags=["Devices"])


def _build_device_response(db: Session, device: Device, user: Optional[User]) -> DeviceResponse:
    status_row = db.get(DeviceStatus, device.id)
    live = compute_live_status(db, device.id, status_row)
    roles = ["admin"] if (user and user.role == "admin") else (
        get_user_device_roles(db, user, device.id) if user else []
    )
    return DeviceResponse(
        id=device.id,
        external_device_id=device.external_device_id,
        device_name=device.device_name,
        device_type=device.device_type,
        source_type=device.source_type,
        created_at=device.created_at,
        updated_at=device.updated_at,
        last_seen_at=device.last_seen_at,
        is_active=device.is_active,
        is_simulated=device.is_simulated,
        my_roles=roles,
        status=DeviceStatusSummary(**live),
    )


@router.post("", response_model=DeviceResponse, status_code=status.HTTP_201_CREATED)
def create_device(
    payload: DeviceCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.is_simulated and user.role == "elderly":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản người cao tuổi không có quyền tạo thiết bị mô phỏng.",
        )
    if payload.external_device_id:
        dup = db.scalar(
            select(Device).where(Device.external_device_id == payload.external_device_id)
        )
        if dup:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="external_device_id đã tồn tại.",
            )

    source_type = "simulated" if payload.is_simulated else payload.source_type
    device_type = "simulated_tracker" if payload.is_simulated else payload.device_type

    device = Device(
        device_name=payload.device_name.strip(),
        external_device_id=payload.external_device_id,
        device_type=device_type,
        source_type=source_type,
        is_simulated=payload.is_simulated,
        is_active=True,
    )
    db.add(device)
    db.flush()

    db.add(
        DeviceAccess(
            user_id=user.id,
            device_id=device.id,
            access_role="owner",
        )
    )
    db.add(
        DeviceStatus(
            device_id=device.id,
            connection_status="UNKNOWN",
            tracking_status="STOPPED",
        )
    )
    db.commit()
    db.refresh(device)
    return _build_device_response(db, device, user)


@router.get("", response_model=List[DeviceResponse])
def list_devices(
    is_simulated: Optional[bool] = Query(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role == "admin":
        stmt = select(Device)
    else:
        stmt = (
            select(Device)
            .join(DeviceAccess, DeviceAccess.device_id == Device.id)
            .where(
                DeviceAccess.user_id == user.id,
                DeviceAccess.revoked_at.is_(None),
            )
            .distinct()
        )
    if is_simulated is not None:
        stmt = stmt.where(Device.is_simulated == is_simulated)

    devices = list(db.scalars(stmt.order_by(Device.created_at.desc())).all())
    return [_build_device_response(db, d, user) for d in devices]


@router.get("/{device_id}", response_model=DeviceResponse)
def get_device(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    return _build_device_response(db, device, auth.user)


@router.patch("/{device_id}", response_model=DeviceResponse)
def update_device(
    device_id: str,
    payload: DeviceUpdate,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "manage")
    if payload.device_name is not None:
        device.device_name = payload.device_name.strip()
    if payload.external_device_id is not None:
        dup = db.scalar(
            select(Device).where(
                Device.external_device_id == payload.external_device_id,
                Device.id != device.id,
            )
        )
        if dup:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="external_device_id đã được sử dụng bởi thiết bị khác.",
            )
        device.external_device_id = payload.external_device_id
    if payload.is_active is not None:
        device.is_active = payload.is_active
    device.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(device)
    return _build_device_response(db, device, auth.user)


@router.delete("/{device_id}")
def delete_device(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "manage")
    db.delete(device)
    db.commit()
    return {"deleted": True, "device_id": device_id, "message": "Đã xóa thiết bị và toàn bộ dữ liệu liên quan."}


from fastapi.security import HTTPAuthorizationCredentials
from app.services.auth_service import bearer_scheme


def _optional_auth(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Optional[AuthContext]:
    if not credentials or not credentials.credentials:
        return None
    return get_auth_context(credentials=credentials, db=db)


@router.post("/{device_id}/pair", response_model=DevicePairResponse)
def pair_device(
    device_id: str,
    payload: DevicePairRequest,
    auth: Optional[AuthContext] = Depends(_optional_auth),
    db: Session = Depends(get_db),
):
    device = db.get(Device, device_id)
    if not device or not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy thiết bị đang hoạt động.",
        )

    if payload.mode == "claim":
        if not payload.pairing_code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cần cung cấp mã ghép nối (pairing_code).",
            )
        if not device.pairing_code_hash or not device.pairing_code_expires_at:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Thiết bị chưa có mã ghép nối khả dụng.",
            )
        exp_utc = ensure_utc(device.pairing_code_expires_at)
        if exp_utc is None or datetime.now(timezone.utc) > exp_utc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mã ghép nối đã hết hạn. Vui lòng tạo mã mới.",
            )
        if hash_secret_code(payload.pairing_code.strip().upper()) != device.pairing_code_hash:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Mã ghép nối không chính xác.",
            )

        # Consume pairing code so it is single-use
        device.pairing_code_hash = None
        device.pairing_code_expires_at = None
        db.commit()

        # Issue scoped device sender token (24h demo TTL, revocable via sender_token_version)
        device_token = create_access_token(
            subject=f"device:{device.id}:v{device.sender_token_version}",
            role="device_sender",
            token_type="device_sender",
            device_id=device.id,
            expires_minutes=60 * 24,
        )
        return DevicePairResponse(
            device_id=device.id,
            mode="claim",
            device_token=device_token,
            message="Ghép nối thiết bị thành công. Đã cấp token gửi vị trí.",
        )

    # Modes 'generate' and 'grant_user' require manage permission
    if not auth:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Yêu cầu đăng nhập để thực hiện thao tác ghép nối.",
        )
    check_device_permission(db, auth, device_id, "manage")

    if payload.mode == "generate":
        code = generate_pairing_code(6)
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
        device.pairing_code_hash = hash_secret_code(code)
        device.pairing_code_expires_at = expires_at
        db.commit()
        return DevicePairResponse(
            device_id=device.id,
            mode="generate",
            pairing_code=code,
            expires_at=expires_at,
            message="Đã tạo mã ghép nối có hiệu lực trong 15 phút.",
        )

    if payload.mode == "grant_user":
        if not payload.target_username:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cần cung cấp target_username để cấp quyền.",
            )
        target = db.scalar(select(User).where(User.username == payload.target_username.strip()))
        if not target or not target.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy người dùng mục tiêu.",
            )
        existing = db.scalar(
            select(DeviceAccess).where(
                DeviceAccess.user_id == target.id,
                DeviceAccess.device_id == device.id,
                DeviceAccess.access_role == payload.access_role,
                DeviceAccess.revoked_at.is_(None),
            )
        )
        if not existing:
            db.add(
                DeviceAccess(
                    user_id=target.id,
                    device_id=device.id,
                    access_role=payload.access_role,
                )
            )
            db.commit()
        return DevicePairResponse(
            device_id=device.id,
            mode="grant_user",
            granted_username=target.username,
            granted_role=payload.access_role,
            message=f"Đã cấp quyền '{payload.access_role}' cho tài khoản '{target.username}'.",
        )

    raise HTTPException(status_code=400, detail="Chế độ ghép nối không hợp lệ.")


@router.post("/{device_id}/heartbeat", response_model=HeartbeatResponse)
async def device_heartbeat(
    device_id: str,
    payload: HeartbeatRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "send")
    now_utc = datetime.now(timezone.utc)
    device.last_seen_at = now_utc

    status_row = db.get(DeviceStatus, device.id)
    prev_conn = status_row.connection_status if status_row else "UNKNOWN"
    if not status_row:
        status_row = DeviceStatus(
            device_id=device.id,
            connection_status="ONLINE",
            tracking_status=payload.tracking_status or "UNKNOWN",
            last_heartbeat_at=now_utc,
            updated_at=now_utc,
        )
        db.add(status_row)
    else:
        status_row.connection_status = "ONLINE"
        if payload.tracking_status:
            status_row.tracking_status = payload.tracking_status
        status_row.last_heartbeat_at = now_utc
        status_row.updated_at = now_utc

    db.commit()
    live = compute_live_status(db, device.id, status_row)

    if prev_conn != "ONLINE":
        await ws_manager.broadcast_event(
            device_id=device.id,
            event_type="CONNECTION_STATUS_CHANGED",
            payload={
                "connection_status": live["connection_status"],
                "tracking_status": live["tracking_status"],
                "location_status": live["location_status"],
                "last_heartbeat_at": now_utc.isoformat(),
            },
        )

    return HeartbeatResponse(
        device_id=device.id,
        connection_status=live["connection_status"],
        tracking_status=live["tracking_status"],
        location_status=live["location_status"],
        last_heartbeat_at=now_utc,
    )


@router.post("/{device_id}/revoke", response_model=DeviceRevokeResponse)
async def revoke_device_access(
    device_id: str,
    payload: DeviceRevokeRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "manage")
    now_utc = datetime.now(timezone.utc)

    stmt = select(DeviceAccess).where(
        DeviceAccess.device_id == device.id,
        DeviceAccess.revoked_at.is_(None),
        DeviceAccess.access_role != "owner",
    )
    if payload.user_id:
        stmt = stmt.where(DeviceAccess.user_id == payload.user_id)

    accesses = list(db.scalars(stmt).all())
    for acc in accesses:
        acc.revoked_at = now_utc

    tokens_revoked = False
    if payload.revoke_device_tokens:
        device.sender_token_version += 1
        device.pairing_code_hash = None
        device.pairing_code_expires_at = None
        tokens_revoked = True

    db.commit()

    await ws_manager.broadcast_event(
        device_id=device.id,
        event_type="DEVICE_STATUS_CHANGED",
        payload={
            "action": "ACCESS_REVOKED",
            "revoked_access_count": len(accesses),
            "device_tokens_revoked": tokens_revoked,
        },
    )

    return DeviceRevokeResponse(
        device_id=device.id,
        revoked_access_count=len(accesses),
        device_tokens_revoked=tokens_revoked,
        message="Đã thu hồi quyền truy cập của thiết bị.",
    )
