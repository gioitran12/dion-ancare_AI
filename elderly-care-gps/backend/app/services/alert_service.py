"""
Central Alert System (Alert Center) — Phase 4.2A.

Unified storage, authorization-scoped fan-out, deduplication (idempotent by `event_id`),
lifecycle management (NEW -> ACKNOWLEDGED -> RESOLVED | CANCELLED), and audit trail.
Prepared for future Phase 4.2B `EMERGENCY_SOS`, `UNUSUAL_ACTIVITY`, and `ROUTE_DEVIATION`.
"""
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Alert,
    AlertRecipient,
    Device,
    DeviceAccess,
    Geofence,
    User,
)
from app.schemas.safety import AlertRecipientResponse, AlertResponse, AlertStatsResponse
from app.services.push_service import PushService
from app.utils.time_utils import ensure_utc


class AlertService:
    def __init__(self, db: Session):
        self.db = db

    def resolve_authorized_recipient_ids(self, device_id: str) -> List[str]:
        """Return all user_ids authorized to receive alerts for `device_id` (DeviceAccess + active admins)."""
        access_uids = set(
            self.db.execute(
                select(DeviceAccess.user_id).where(
                    DeviceAccess.device_id == device_id,
                    DeviceAccess.revoked_at.is_(None),
                )
            ).scalars().all()
        )
        admin_uids = set(
            self.db.execute(
                select(User.id).where(User.role == "admin", User.is_active.is_(True))
            ).scalars().all()
        )
        return sorted(access_uids | admin_uids)

    def create_alert(
        self,
        *,
        event_id: str,
        device: Device,
        source_type: str,
        alert_type: str,
        severity: str,
        title: str,
        message: str,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        accuracy_m: Optional[float] = None,
        location_recorded_at: Optional[datetime] = None,
        geofence_id: Optional[str] = None,
        absence_session_id: Optional[str] = None,
        created_by: str = "system",
        push_sender=None,
    ) -> Tuple[Alert, bool]:
        """
        Idempotent alert creation by `event_id`.
        Returns (alert, was_newly_created). Never creates duplicate alerts.
        """
        existing = self.db.execute(
            select(Alert).where(Alert.event_id == event_id)
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False

        alert = Alert(
            event_id=event_id,
            elderly_id=device.external_device_id,
            device_id=device.id,
            geofence_id=geofence_id,
            absence_session_id=absence_session_id,
            source_type=source_type,
            alert_type=alert_type,
            severity=severity,
            title=title[:200],
            message=message[:1000],
            latitude=latitude,
            longitude=longitude,
            accuracy_m=accuracy_m,
            location_recorded_at=ensure_utc(location_recorded_at),
            status="NEW",
            created_by=created_by,
        )
        self.db.add(alert)
        self.db.flush()

        recipient_ids = self.resolve_authorized_recipient_ids(device.id)
        recipients: List[AlertRecipient] = []
        for uid in recipient_ids:
            rec = AlertRecipient(
                alert_id=alert.id,
                user_id=uid,
                delivery_status="IN_APP_ONLY",
            )
            self.db.add(rec)
            recipients.append(rec)
        self.db.flush()

        # Dispatch Web Push (NEVER send real Web Push for simulated devices; allow injected mock push_sender in tests)
        if (not bool(device.is_simulated)) or (push_sender is not None):
            PushService(self.db).dispatch_for_alert(alert, recipients, push_sender=push_sender)

        self.db.commit()
        self.db.refresh(alert)
        return alert, True

    def mark_read(self, alert: Alert, user_id: str) -> Alert:
        rec = self.db.execute(
            select(AlertRecipient).where(
                AlertRecipient.alert_id == alert.id,
                AlertRecipient.user_id == user_id,
            )
        ).scalar_one_or_none()
        now = datetime.now(timezone.utc)
        if rec is None:
            rec = AlertRecipient(alert_id=alert.id, user_id=user_id, read_at=now)
            self.db.add(rec)
        elif rec.read_at is None:
            rec.read_at = now
        self.db.commit()
        self.db.refresh(alert)
        return alert

    def acknowledge_alert(self, alert: Alert, user_id: str) -> Alert:
        now = datetime.now(timezone.utc)
        if alert.status == "NEW":
            alert.status = "ACKNOWLEDGED"
            alert.acknowledged_at = now
            alert.acknowledged_by_user_id = user_id
            alert.updated_at = now

        rec = self.db.execute(
            select(AlertRecipient).where(
                AlertRecipient.alert_id == alert.id,
                AlertRecipient.user_id == user_id,
            )
        ).scalar_one_or_none()
        if rec:
            if rec.read_at is None:
                rec.read_at = now
            if rec.acknowledged_at is None:
                rec.acknowledged_at = now

        self.db.commit()
        self.db.refresh(alert)
        return alert

    def resolve_alert(self, alert: Alert, user_id: str, resolution_note: Optional[str] = None) -> Alert:
        now = datetime.now(timezone.utc)
        alert.status = "RESOLVED"
        alert.resolved_at = now
        alert.resolved_by_user_id = user_id
        if alert.acknowledged_at is None:
            alert.acknowledged_at = now
            alert.acknowledged_by_user_id = user_id
        if resolution_note is not None:
            alert.resolution_note = resolution_note.strip()[:1000] or None
        alert.updated_at = now

        rec = self.db.execute(
            select(AlertRecipient).where(
                AlertRecipient.alert_id == alert.id,
                AlertRecipient.user_id == user_id,
            )
        ).scalar_one_or_none()
        if rec:
            if rec.read_at is None:
                rec.read_at = now
            if rec.acknowledged_at is None:
                rec.acknowledged_at = now

        self.db.commit()
        self.db.refresh(alert)
        return alert

    def serialize_alerts(self, alerts: List[Alert], current_user_id: Optional[str] = None) -> List[AlertResponse]:
        if not alerts:
            return []
        dev_ids = list({a.device_id for a in alerts})
        gf_ids = list({a.geofence_id for a in alerts if a.geofence_id})
        alert_ids = [a.id for a in alerts]

        dev_map = {
            d.id: d for d in self.db.execute(select(Device).where(Device.id.in_(dev_ids))).scalars().all()
        }
        gf_map = (
            {g.id: g for g in self.db.execute(select(Geofence).where(Geofence.id.in_(gf_ids))).scalars().all()}
            if gf_ids
            else {}
        )
        all_recs = list(
            self.db.execute(select(AlertRecipient).where(AlertRecipient.alert_id.in_(alert_ids))).scalars().all()
        )
        user_ids = list(
            {
                uid
                for uid in (
                    [r.user_id for r in all_recs]
                    + [a.acknowledged_by_user_id for a in alerts]
                    + [a.resolved_by_user_id for a in alerts]
                )
                if uid
            }
        )
        user_map = (
            {u.id: u.username for u in self.db.execute(select(User).where(User.id.in_(user_ids))).scalars().all()}
            if user_ids
            else {}
        )

        recs_by_alert: Dict[str, List[AlertRecipient]] = {}
        for r in all_recs:
            recs_by_alert.setdefault(r.alert_id, []).append(r)

        out: List[AlertResponse] = []
        for a in alerts:
            recs = recs_by_alert.get(a.id, [])
            my_rec = next((r for r in recs if current_user_id and r.user_id == current_user_id), None)
            out.append(
                AlertResponse(
                    id=a.id,
                    event_id=a.event_id,
                    elderly_id=a.elderly_id or (dev_map[a.device_id].external_device_id if a.device_id in dev_map else None),
                    device_id=a.device_id,
                    device_name=dev_map[a.device_id].device_name if a.device_id in dev_map else None,
                    geofence_id=a.geofence_id,
                    geofence_name=gf_map[a.geofence_id].name if a.geofence_id and a.geofence_id in gf_map else None,
                    absence_session_id=a.absence_session_id,
                    source_type=a.source_type,  # type: ignore[arg-type]
                    alert_type=a.alert_type,  # type: ignore[arg-type]
                    severity=a.severity,  # type: ignore[arg-type]
                    title=a.title,
                    message=a.message,
                    latitude=a.latitude,
                    longitude=a.longitude,
                    accuracy_m=a.accuracy_m,
                    location_recorded_at=ensure_utc(a.location_recorded_at),
                    status=a.status,  # type: ignore[arg-type]
                    created_by=a.created_by,
                    acknowledged_by_user_id=a.acknowledged_by_user_id,
                    acknowledged_by_username=user_map.get(a.acknowledged_by_user_id) if a.acknowledged_by_user_id else None,
                    resolved_by_user_id=a.resolved_by_user_id,
                    resolved_by_username=user_map.get(a.resolved_by_user_id) if a.resolved_by_user_id else None,
                    resolution_note=a.resolution_note,
                    created_at=ensure_utc(a.created_at) or a.created_at,
                    acknowledged_at=ensure_utc(a.acknowledged_at),
                    resolved_at=ensure_utc(a.resolved_at),
                    is_read_by_me=bool(my_rec and my_rec.read_at is not None),
                    my_delivery_status=my_rec.delivery_status if my_rec else None,
                    recipients=[
                        AlertRecipientResponse(
                            user_id=r.user_id,
                            username=user_map.get(r.user_id),
                            delivery_status=r.delivery_status,
                            read_at=ensure_utc(r.read_at),
                            acknowledged_at=ensure_utc(r.acknowledged_at),
                        )
                        for r in recs
                    ],
                )
            )
        return out

    def compute_stats(self, allowed_device_ids: List[str], current_user_id: str) -> AlertStatsResponse:
        if not allowed_device_ids:
            return AlertStatsResponse(
                total=0, new_count=0, unacknowledged_count=0, acknowledged_count=0, resolved_count=0, unread_count=0
            )
        alerts = list(
            self.db.execute(select(Alert).where(Alert.device_id.in_(allowed_device_ids))).scalars().all()
        )
        alert_ids = [a.id for a in alerts]
        read_ids = (
            set(
                self.db.execute(
                    select(AlertRecipient.alert_id).where(
                        AlertRecipient.alert_id.in_(alert_ids),
                        AlertRecipient.user_id == current_user_id,
                        AlertRecipient.read_at.is_not(None),
                    )
                ).scalars().all()
            )
            if alert_ids
            else set()
        )
        return AlertStatsResponse(
            total=len(alerts),
            new_count=sum(1 for a in alerts if a.status == "NEW"),
            unacknowledged_count=sum(1 for a in alerts if a.status == "NEW"),
            acknowledged_count=sum(1 for a in alerts if a.status == "ACKNOWLEDGED"),
            resolved_count=sum(1 for a in alerts if a.status == "RESOLVED"),
            unread_count=sum(1 for a in alerts if a.id not in read_ids and a.status != "CANCELLED"),
        )
