from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    create_ws_ticket,
    revoke_token_jti,
    verify_password,
)
from app.database.session import get_db
from app.models import User
from app.schemas.auth import (
    DemoRoleLoginRequest,
    LoginRequest,
    LogoutResponse,
    TokenResponse,
    UserResponse,
    WsTicketRequest,
    WsTicketResponse,
)
from app.services.auth_service import (
    AuthContext,
    check_device_permission,
    get_auth_context,
    get_current_user,
)

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == payload.username))
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tên đăng nhập hoặc mật khẩu không đúng.",
        )

    settings = get_settings()
    token = create_access_token(subject=user.id, role=user.role, token_type="user")
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user),
    )


@router.post("/demo-role", response_model=TokenResponse)
def login_demo_role(payload: DemoRoleLoginRequest, db: Session = Depends(get_db)):
    """Quick role selector for local demo mode only (automatically disabled when SEED_DEMO_USERS=false)."""
    settings = get_settings()
    if not settings.SEED_DEMO_USERS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chế độ chọn vai trò nhanh chỉ khả dụng trong môi trường demo cục bộ.",
        )

    user = db.scalar(select(User).where(User.username == payload.role, User.is_active.is_(True)))
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy vai trò demo '{payload.role}'.",
        )

    token = create_access_token(subject=user.id, role=user.role, token_type="user")
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user),
    )


@router.post("/logout", response_model=LogoutResponse)
def logout(auth: AuthContext = Depends(get_auth_context)):
    revoke_token_jti(auth.token_jti)
    return LogoutResponse(message="Đăng xuất thành công.")


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)):
    return UserResponse.model_validate(user)


@router.post("/ws-ticket", response_model=WsTicketResponse)
def issue_ws_ticket(
    payload: WsTicketRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """Issue a short-lived, single-use WebSocket ticket so long-lived JWTs are never placed in WS URLs."""
    if auth.token_type != "user" or not auth.user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chỉ tài khoản người dùng mới được cấp ticket xem WebSocket.",
        )
    check_device_permission(db, auth, payload.device_id, "view")
    settings = get_settings()
    ticket = create_ws_ticket(user_id=auth.user.id, device_id=payload.device_id)
    return WsTicketResponse(
        ticket=ticket,
        expires_in=settings.WS_TICKET_EXPIRE_SECONDS,
        device_id=payload.device_id,
    )
