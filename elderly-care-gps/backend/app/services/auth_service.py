from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decode_access_token, hash_password
from app.database.session import get_db
from app.models import Device, DeviceAccess, User

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class AuthContext:
    user: Optional[User] = None
    token_type: str = "user"  # "user" | "device_sender"
    device_id: Optional[str] = None
    token_jti: Optional[str] = None
    sender_token_version: Optional[int] = None


def seed_demo_users(db: Session) -> None:
    settings = get_settings()
    if not settings.SEED_DEMO_USERS:
        return

    demo_accounts = [
        ("admin", settings.DEMO_ADMIN_PASSWORD, "admin"),
        ("caregiver", settings.DEMO_CAREGIVER_PASSWORD, "caregiver"),
        ("elderly", settings.DEMO_ELDERLY_PASSWORD, "elderly"),
    ]
    for username, password, role in demo_accounts:
        existing = db.scalar(select(User).where(User.username == username))
        if not existing:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password(password),
                    role=role,
                    is_active=True,
                )
            )
    db.commit()


def get_auth_context(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> AuthContext:
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Thiếu thông tin xác thực.",
        )

    payload = decode_access_token(credentials.credentials)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token không hợp lệ hoặc đã hết hạn.",
        )

    token_type = payload.get("typ", "user")
    jti = payload.get("jti")

    if token_type == "device_sender":
        device_id = payload.get("device_id")
        sub = payload.get("sub", "")
        # sub encodes "device:<device_id>:v<version>"
        device = db.get(Device, device_id) if device_id else None
        if not device or not device.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Thiết bị không tồn tại hoặc đã bị vô hiệu hóa.",
            )
        expected_sub = f"device:{device.id}:v{device.sender_token_version}"
        if sub != expected_sub:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Quyền gửi dữ liệu của thiết bị đã bị thu hồi.",
            )
        return AuthContext(
            user=None,
            token_type="device_sender",
            device_id=device.id,
            token_jti=jti,
            sender_token_version=device.sender_token_version,
        )

    user_id = payload.get("sub")
    user = db.get(User, user_id) if user_id else None
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tài khoản không tồn tại hoặc đã bị khóa.",
        )

    return AuthContext(user=user, token_type="user", token_jti=jti)


def get_current_user(auth: AuthContext = Depends(get_auth_context)) -> User:
    if auth.token_type != "user" or not auth.user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Yêu cầu tài khoản người dùng hợp lệ.",
        )
    return auth.user


def get_user_device_roles(db: Session, user: User, device_id: str) -> list[str]:
    rows = db.scalars(
        select(DeviceAccess.access_role).where(
            DeviceAccess.user_id == user.id,
            DeviceAccess.device_id == device_id,
            DeviceAccess.revoked_at.is_(None),
        )
    ).all()
    return list(rows)


def check_device_permission(
    db: Session,
    auth: AuthContext,
    device_id: str,
    required_permission: str,  # "view" | "send" | "manage"
) -> Device:
    device = db.get(Device, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy thiết bị.",
        )

    if auth.token_type == "device_sender":
        if required_permission == "send" and auth.device_id == device.id:
            return device
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token thiết bị chỉ có quyền gửi dữ liệu cho đúng thiết bị đã ghép nối.",
        )

    assert auth.user is not None
    if auth.user.role == "admin":
        return device

    roles = set(get_user_device_roles(db, auth.user, device.id))
    allowed_map = {
        "view": {"owner", "manager", "viewer", "sender"},
        "send": {"owner", "manager", "sender"},
        "manage": {"owner", "manager"},
    }
    if roles & allowed_map[required_permission]:
        return device

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Bạn không có quyền thực hiện thao tác này trên thiết bị.",
    )
