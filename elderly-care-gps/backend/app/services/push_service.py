"""
Free VAPID Web Push Notification Service (pywebpush).

- Auto-generates & stores local EC P-256 VAPID keys in backend/.vapid_keys.json
  (never hardcoded in source control; can be overridden via VAPID_PUBLIC_KEY /
  VAPID_PRIVATE_KEY / VAPID_CLAIMS_SUB environment variables).
- Dispatches Web Push payloads to active subscriptions of authorized recipients.
- Automatically deactivates expired subscriptions (HTTP 404 / 410 Gone) and
  never crashes alert creation when push delivery is unavailable.
"""
import base64
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Alert, AlertRecipient, PushSubscription

logger = logging.getLogger("elderly-care-gps.push")

VAPID_FILE = Path(__file__).resolve().parents[2] / ".vapid_keys.json"

try:
    from pywebpush import WebPushException, webpush  # type: ignore[import-untyped]
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization

    PYWEBPUSH_AVAILABLE = True
except Exception:
    PYWEBPUSH_AVAILABLE = False
    WebPushException = Exception  # type: ignore[assignment,misc]
    webpush = None  # type: ignore[assignment]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _load_or_create_vapid_keys() -> Tuple[Optional[str], Optional[str], str]:
    sub = os.getenv("VAPID_CLAIMS_SUB", "mailto:admin@elderly-care-gps.local")
    env_pub = os.getenv("VAPID_PUBLIC_KEY")
    env_priv = os.getenv("VAPID_PRIVATE_KEY")
    if env_pub and env_priv:
        return env_pub, env_priv, sub

    if VAPID_FILE.exists():
        try:
            data = json.loads(VAPID_FILE.read_text(encoding="utf-8"))
            if data.get("public_key") and data.get("private_key_pem"):
                return data["public_key"], data["private_key_pem"], data.get("sub", sub)
        except Exception:
            pass

    if not PYWEBPUSH_AVAILABLE:
        return None, None, sub

    try:
        priv = ec.generate_private_key(ec.SECP256R1())
        pub_bytes = priv.public_key().public_bytes(
            encoding=serialization.Encoding.X962,
            format=serialization.PublicFormat.UncompressedPoint,
        )
        priv_pem = priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
        pub_b64 = _b64url(pub_bytes)
        VAPID_FILE.write_text(
            json.dumps({"public_key": pub_b64, "private_key_pem": priv_pem, "sub": sub}, indent=2),
            encoding="utf-8",
        )
        return pub_b64, priv_pem, sub
    except Exception as exc:
        logger.warning("Could not generate VAPID keys: %s", type(exc).__name__)
        return None, None, sub


class PushService:
    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def get_vapid_public_key() -> Optional[str]:
        pub, _, _ = _load_or_create_vapid_keys()
        return pub

    @staticmethod
    def is_supported() -> bool:
        pub, priv, _ = _load_or_create_vapid_keys()
        return bool(PYWEBPUSH_AVAILABLE and pub and priv)

    def register_subscription(
        self,
        user_id: str,
        endpoint: str,
        public_key: str,
        auth_key: str,
        user_agent: Optional[str] = None,
    ) -> PushSubscription:
        now = datetime.now(timezone.utc)
        existing = self.db.execute(
            select(PushSubscription).where(PushSubscription.endpoint == endpoint)
        ).scalar_one_or_none()
        if existing:
            existing.user_id = user_id
            existing.public_key = public_key
            existing.auth_key = auth_key
            existing.user_agent = user_agent
            existing.is_active = True
            existing.last_status = "REGISTERED"
            existing.updated_at = now
            self.db.commit()
            self.db.refresh(existing)
            return existing

        sub = PushSubscription(
            user_id=user_id,
            endpoint=endpoint,
            public_key=public_key,
            auth_key=auth_key,
            user_agent=user_agent,
            is_active=True,
            last_status="REGISTERED",
        )
        self.db.add(sub)
        self.db.commit()
        self.db.refresh(sub)
        return sub

    def unregister_subscription(self, user_id: str, endpoint: str) -> bool:
        sub = self.db.execute(
            select(PushSubscription).where(
                PushSubscription.user_id == user_id,
                PushSubscription.endpoint == endpoint,
            )
        ).scalar_one_or_none()
        if not sub:
            return False
        self.db.delete(sub)
        self.db.commit()
        return True

    def toggle_user_subscriptions(self, user_id: str, is_active: bool) -> int:
        subs = list(
            self.db.execute(
                select(PushSubscription).where(PushSubscription.user_id == user_id)
            ).scalars().all()
        )
        now = datetime.now(timezone.utc)
        for s in subs:
            s.is_active = is_active
            s.last_status = "ENABLED" if is_active else "PAUSED_BY_USER"
            s.updated_at = now
        self.db.commit()
        return len(subs)

    def list_user_subscriptions(self, user_id: str) -> List[PushSubscription]:
        return list(
            self.db.execute(
                select(PushSubscription)
                .where(PushSubscription.user_id == user_id)
                .order_by(PushSubscription.updated_at.desc())
            ).scalars().all()
        )

    def dispatch_for_alert(
        self,
        alert: Alert,
        recipients: List[AlertRecipient],
        push_sender=None,
    ) -> Dict[str, str]:
        """
        Attempt Web Push delivery to all active subscriptions of each recipient.
        Updates `recipient.delivery_status` and deactivates expired (404/410) subscriptions.
        `push_sender` can be injected in unit tests to verify 410 expiration handling cleanly.
        """
        pub, priv_pem, sub_claim = _load_or_create_vapid_keys()
        sender = push_sender or webpush
        results: Dict[str, str] = {}

        if not sender or not pub or not priv_pem:
            for r in recipients:
                r.delivery_status = "IN_APP_ONLY"
                results[r.user_id] = "IN_APP_ONLY"
            self.db.flush()
            return results

        payload_str = json.dumps(
            {
                "alert_id": alert.id,
                "event_id": alert.event_id,
                "alert_type": alert.alert_type,
                "severity": alert.severity,
                "title": alert.title,
                "message": alert.message,
                "device_id": alert.device_id,
                "elderly_id": alert.elderly_id,
                "url": f"/alerts?alert_id={alert.id}",
                "timestamp": alert.created_at.isoformat() if alert.created_at else datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
        )

        now = datetime.now(timezone.utc)
        for rec in recipients:
            subs = list(
                self.db.execute(
                    select(PushSubscription).where(
                        PushSubscription.user_id == rec.user_id,
                        PushSubscription.is_active.is_(True),
                    )
                ).scalars().all()
            )
            if not subs:
                rec.delivery_status = "IN_APP_ONLY"
                results[rec.user_id] = "IN_APP_ONLY"
                continue

            sent_any = False
            expired_any = False
            failed_any = False
            for s in subs:
                try:
                    sender(
                        subscription_info={
                            "endpoint": s.endpoint,
                            "keys": {"p256dh": s.public_key, "auth": s.auth_key},
                        },
                        data=payload_str,
                        vapid_private_key=priv_pem,
                        vapid_claims={"sub": sub_claim},
                        ttl=300,
                    )
                    s.last_status = "SENT"
                    s.updated_at = now
                    sent_any = True
                except Exception as exc:
                    status_code = getattr(getattr(exc, "response", None), "status_code", None)
                    if status_code in (404, 410):
                        s.is_active = False
                        s.last_status = f"EXPIRED_{status_code}"
                        s.updated_at = now
                        expired_any = True
                    else:
                        s.last_status = f"FAILED_{status_code or type(exc).__name__}"[:64]
                        s.updated_at = now
                        failed_any = True

            if sent_any:
                rec.delivery_status = "PUSH_SENT"
            elif expired_any and not failed_any:
                rec.delivery_status = "PUSH_EXPIRED"
            else:
                rec.delivery_status = "PUSH_FAILED"
            results[rec.user_id] = rec.delivery_status

        self.db.flush()
        return results
