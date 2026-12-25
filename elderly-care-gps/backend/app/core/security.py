import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import bcrypt
import jwt

from app.core.config import get_settings

ALGORITHM = "HS256"

# In-memory revoked token JTI set & single-use WS ticket store (Phase 1 single-process).
# Phase 2: replace with Redis with TTL.
_revoked_jtis: set[str] = set()
_ws_tickets: Dict[str, Dict[str, Any]] = {}


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def hash_secret_code(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def generate_pairing_code(length: int = 6) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def create_access_token(
    subject: str,
    role: str,
    token_type: str = "user",
    device_id: Optional[str] = None,
    expires_minutes: Optional[int] = None,
) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=expires_minutes or settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload: Dict[str, Any] = {
        "sub": subject,
        "role": role,
        "typ": token_type,
        "jti": secrets.token_urlsafe(16),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    if device_id is not None:
        payload["device_id"] = device_id
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    jti = payload.get("jti")
    if jti and jti in _revoked_jtis:
        return None
    return payload


def revoke_token_jti(jti: Optional[str]) -> None:
    if jti:
        _revoked_jtis.add(jti)


def create_ws_ticket(user_id: str, device_id: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    # Clean expired tickets
    expired = [k for k, v in _ws_tickets.items() if v["exp"] <= now]
    for k in expired:
        _ws_tickets.pop(k, None)

    ticket = secrets.token_urlsafe(24)
    _ws_tickets[ticket] = {
        "user_id": user_id,
        "device_id": device_id,
        "exp": now + timedelta(seconds=settings.WS_TICKET_EXPIRE_SECONDS),
    }
    return ticket


def consume_ws_ticket(ticket: str, device_id: str) -> Optional[str]:
    entry = _ws_tickets.pop(ticket, None)
    if not entry:
        return None
    now = datetime.now(timezone.utc)
    if entry["exp"] <= now:
        return None
    if entry["device_id"] != device_id:
        return None
    return entry["user_id"]
