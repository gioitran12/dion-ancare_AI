"""
Smart Safety Monitoring Engine — Phase 4.2A (Prolonged Absence + Signal Loss Recovery).

Key safety guarantees:
- Reuses Phase 4.1 GeofenceEngine (`GeofenceEvent`, `GeofenceState`) without rewriting it.
- Persists `started_at`, `due_at`, `status`, and `last_valid_location_at` in SQLite
  (`absence_sessions`) so Backend restarts NEVER lose active absence tracking.
- Never fires `PROLONGED_ABSENCE` when GPS is stale/lost: transitions session to
  `PENDING_VERIFICATION` and optionally emits `GPS_SIGNAL_LOST`.
- When GPS recovers: if confirmed still OUTSIDE -> emits `PROLONGED_ABSENCE`;
  if confirmed INSIDE (returned home) -> closes as `RETURNED` with ZERO false absence alerts.
- Enforces at most ONE alert per absence session (idempotent `event_id`).
"""
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AbsenceSession,
    Alert,
    Device,
    Geofence,
    GeofenceEvent,
    GeofenceState,
    LocationRecord,
)
from app.schemas.safety import AbsenceSessionResponse, AbsenceStatusResponse
from app.services.alert_service import AlertService
from app.utils.time_utils import ensure_utc


def _format_duration_vi(minutes: float) -> str:
    total_m = max(0, int(round(minutes)))
    h, m = divmod(total_m, 60)
    if h > 0 and m > 0:
        return f"{h} giờ {m} phút"
    if h > 0:
        return f"{h} giờ"
    return f"{m} phút"


class SafetyMonitoringService:
    def __init__(self, db: Session):
        self.db = db
        self.alert_svc = AlertService(db)

    def get_primary_home(self, device_id: str) -> Optional[Geofence]:
        home = self.db.execute(
            select(Geofence).where(
                Geofence.device_id == device_id,
                Geofence.is_primary_home.is_(True),
            )
        ).scalar_one_or_none()
        if home:
            return home
        # Fallback: active HOME category zone if explicitly marked only as category=HOME?
        # Per spec: ONLY use primary HOME to compute Prolonged Absence.
        return None

    def get_open_absence_session(self, device_id: str) -> Optional[AbsenceSession]:
        return self.db.execute(
            select(AbsenceSession)
            .where(
                AbsenceSession.device_id == device_id,
                AbsenceSession.status.in_(("ACTIVE", "OVERDUE_ALERTED", "PENDING_VERIFICATION")),
            )
            .order_by(AbsenceSession.started_at.desc())
        ).scalar_one_or_none()

    def _latest_valid_location(self, device_id: str) -> Optional[LocationRecord]:
        return self.db.execute(
            select(LocationRecord)
            .where(LocationRecord.device_id == device_id, LocationRecord.is_outlier.is_(False))
            .order_by(LocationRecord.recorded_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def handle_geofence_events(
        self,
        device: Device,
        gf_events: List[GeofenceEvent],
        now_utc: Optional[datetime] = None,
    ) -> List[Alert]:
        """
        Called after GeofenceService.evaluate_location emits confirmed GEOFENCE_ENTER / GEOFENCE_EXIT.
        1. Routes every confirmed GeofenceEvent into Central Alert System (severity=INFO).
        2. Starts or closes Prolonged Absence sessions when the event is on the device's Primary HOME.
        Returns list of newly created Alerts (for WebSocket broadcast).
        """
        now = now_utc or datetime.now(timezone.utc)
        created_alerts: List[Alert] = []

        for gfe in gf_events:
            gf = self.db.get(Geofence, gfe.geofence_id)
            zone_name = gf.name if gf else "vùng an toàn"
            is_exit = gfe.event_type == "GEOFENCE_EXIT"

            # 1. Central Alert for GEOFENCE_EXIT / GEOFENCE_ENTER (clean, human-friendly Vietnamese)
            title = (
                f"Đã rời khỏi {zone_name}"
                if is_exit
                else f"Đã trở về {zone_name}"
            )
            dist_rounded = int(round(gfe.distance_to_center_m))
            msg = (
                f"{device.device_name} đã đi ra khỏi khu vực {zone_name} (cách tâm khoảng {dist_rounded} m)."
                if is_exit
                else f"{device.device_name} đã trở về khu vực {zone_name} an toàn."
            )

            alert, is_new = self.alert_svc.create_alert(
                event_id=f"alert:{gfe.event_id}",
                device=device,
                source_type="GEOFENCE",
                alert_type=gfe.event_type,
                severity="INFO",
                title=title,
                message=msg,
                latitude=gfe.latitude,
                longitude=gfe.longitude,
                accuracy_m=gfe.accuracy_m,
                location_recorded_at=gfe.recorded_at,
                geofence_id=gfe.geofence_id,
            )
            if is_new:
                created_alerts.append(alert)

            # 2. Prolonged Absence lifecycle on Primary HOME
            if gf and gf.is_primary_home and gf.is_active:
                rec_utc = ensure_utc(gfe.recorded_at) or now
                if is_exit and gf.prolonged_absence_enabled:
                    self._start_absence_session(device, gf, gfe.event_id, rec_utc)
                elif not is_exit:
                    self._complete_absence_session_on_return(device, gf, rec_utc)

        return created_alerts

    def _start_absence_session(
        self,
        device: Device,
        home_gf: Geofence,
        trigger_event_id: str,
        started_at: datetime,
    ) -> AbsenceSession:
        # Idempotency check by trigger_event_id
        existing_by_trigger = self.db.execute(
            select(AbsenceSession).where(AbsenceSession.trigger_event_id == trigger_event_id)
        ).scalar_one_or_none()
        if existing_by_trigger:
            return existing_by_trigger

        # Prevent overlapping open sessions for the same device
        open_sess = self.get_open_absence_session(device.id)
        if open_sess:
            if open_sess.home_geofence_id == home_gf.id:
                return open_sess
            open_sess.status = "CANCELLED"
            open_sess.notes = "Đóng phiên cũ do bắt đầu phiên rời nhà mới."

        max_mins = max(5, int(home_gf.max_absence_minutes or 180))
        due_at = started_at + timedelta(minutes=max_mins)
        sess = AbsenceSession(
            elderly_id=device.external_device_id,
            device_id=device.id,
            home_geofence_id=home_gf.id,
            trigger_event_id=trigger_event_id,
            started_at=started_at,
            due_at=due_at,
            status="ACTIVE",
            last_valid_location_at=started_at,
        )
        self.db.add(sess)
        self.db.commit()
        self.db.refresh(sess)
        return sess

    def _complete_absence_session_on_return(
        self,
        device: Device,
        home_gf: Geofence,
        returned_at: datetime,
    ) -> Optional[AbsenceSession]:
        open_sess = self.get_open_absence_session(device.id)
        if not open_sess:
            return None
        started = ensure_utc(open_sess.started_at) or returned_at
        actual_min = max(0.0, round((returned_at - started).total_seconds() / 60.0, 2))
        open_sess.returned_at = returned_at
        open_sess.last_valid_location_at = returned_at
        open_sess.actual_absence_minutes = actual_min
        open_sess.status = "RETURNED"
        open_sess.notes = f"Đã trở về {home_gf.name} sau {_format_duration_vi(actual_min)}."
        self.db.commit()
        self.db.refresh(open_sess)
        return open_sess

    def on_valid_location_received(
        self,
        device: Device,
        record: LocationRecord,
        now_utc: Optional[datetime] = None,
    ) -> List[Alert]:
        """
        Called on every non-outlier LocationRecord after GeofenceService.evaluate_location.
        - Updates `last_valid_location_at` on open AbsenceSession.
        - Emits `GPS_SIGNAL_RECOVERED` if an unresolved `GPS_SIGNAL_LOST` alert existed.
        - Evaluates `check_due_absences` (e.g., promotes `PENDING_VERIFICATION` once fresh GPS confirms still outside).
        """
        if record.is_outlier:
            return []

        now = now_utc or datetime.now(timezone.utc)
        rec_utc = ensure_utc(record.recorded_at) or now
        created_alerts: List[Alert] = []

        open_sess = self.get_open_absence_session(device.id)
        if open_sess:
            prev_valid = ensure_utc(open_sess.last_valid_location_at)
            if prev_valid is None or rec_utc > prev_valid:
                open_sess.last_valid_location_at = rec_utc
                self.db.commit()

        # Check if device previously had an open GPS_SIGNAL_LOST alert -> emit GPS_SIGNAL_RECOVERED
        last_sig_lost = self.db.execute(
            select(Alert)
            .where(
                Alert.device_id == device.id,
                Alert.alert_type == "GPS_SIGNAL_LOST",
                Alert.status.in_(("NEW", "ACKNOWLEDGED")),
            )
            .order_by(Alert.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if last_sig_lost is not None:
            rec_alert, is_new = self.alert_svc.create_alert(
                event_id=f"sigrec:{last_sig_lost.id}:{record.event_id}",
                device=device,
                source_type="GPS_SIGNAL",
                alert_type="GPS_SIGNAL_RECOVERED",
                severity="INFO",
                title="Tín hiệu GPS đã hoạt động lại",
                message=f"{device.device_name} đã kết nối và gửi lại vị trí bình thường.",
                latitude=record.latitude,
                longitude=record.longitude,
                accuracy_m=record.accuracy_m,
                location_recorded_at=rec_utc,
            )
            if is_new:
                created_alerts.append(rec_alert)
            # Mark prior GPS_SIGNAL_LOST resolved automatically on recovery
            last_sig_lost.status = "RESOLVED"
            last_sig_lost.resolved_at = now
            last_sig_lost.resolution_note = "Tín hiệu GPS đã tự động phục hồi."
            self.db.commit()

        # Check due absences for this device using max(now, rec_utc)
        eval_now = max(now, rec_utc)
        created_alerts.extend(self.check_due_absences(now_utc=eval_now, device_id=device.id))
        return created_alerts

    def check_due_absences(
        self,
        now_utc: Optional[datetime] = None,
        device_id: Optional[str] = None,
    ) -> List[Alert]:
        """
        Database-driven due-absence & signal-loss evaluator.
        Safe to call on startup (recovery after restart), periodically, on ingest, or on status read.
        """
        now = now_utc or datetime.now(timezone.utc)
        stmt = select(AbsenceSession).where(
            AbsenceSession.status.in_(("ACTIVE", "PENDING_VERIFICATION"))
        )
        if device_id:
            stmt = stmt.where(AbsenceSession.device_id == device_id)

        sessions = list(self.db.execute(stmt).scalars().all())
        emitted: List[Alert] = []

        for sess in sessions:
            device = self.db.get(Device, sess.device_id)
            home_gf = self.db.get(Geofence, sess.home_geofence_id) if sess.home_geofence_id else None
            if not device or not home_gf or not home_gf.is_active or not home_gf.prolonged_absence_enabled:
                continue

            gf_state = self.db.execute(
                select(GeofenceState).where(GeofenceState.geofence_id == home_gf.id)
            ).scalar_one_or_none()

            # If already confirmed back INSIDE home -> close safely without false absence alert!
            if gf_state and gf_state.current_state == "INSIDE":
                ret_time = ensure_utc(gf_state.last_transition_at) or now
                self._complete_absence_session_on_return(device, home_gf, ret_time)
                continue

            # If a fresh GPS fix already shows candidate_state == INSIDE (returning home,
            # awaiting 2nd hysteresis sample), wait for confirmation instead of firing false overdue!
            if gf_state and gf_state.candidate_state == "INSIDE":
                continue

            last_valid = ensure_utc(sess.last_valid_location_at) or ensure_utc(
                gf_state.last_location_at if gf_state else None
            )
            age_sec = (now - last_valid).total_seconds() if last_valid else float("inf")
            is_gps_stale = age_sec > float(home_gf.stale_timeout_sec or 300.0)
            due_at = ensure_utc(sess.due_at) or now

            # Case C: GPS signal lost -> do NOT emit fake PROLONGED_ABSENCE
            if is_gps_stale:
                if now >= due_at and sess.status == "ACTIVE":
                    sess.status = "PENDING_VERIFICATION"
                    sess.notes = "Đã quá thời hạn vắng nhà nhưng mất tín hiệu GPS; đang chờ xác minh khi có vị trí mới."
                    self.db.commit()

                if home_gf.signal_lost_alert_enabled and last_valid is not None:
                    sig_event_id = f"siglost:{device.id}:{int(last_valid.timestamp())}"
                    latest_loc = self._latest_valid_location(device.id)
                    sig_alert, is_new = self.alert_svc.create_alert(
                        event_id=sig_event_id,
                        device=device,
                        source_type="GPS_SIGNAL",
                        alert_type="GPS_SIGNAL_LOST",
                        severity="WARNING",
                        title="Mất tín hiệu GPS",
                        message=(
                            f"Không nhận được vị trí mới từ {device.device_name} trong "
                            f"{_format_duration_vi(age_sec / 60.0)}. Hãy kiểm tra kết nối mạng hoặc pin điện thoại."
                        ),
                        latitude=latest_loc.latitude if latest_loc else None,
                        longitude=latest_loc.longitude if latest_loc else None,
                        accuracy_m=latest_loc.accuracy_m if latest_loc else None,
                        location_recorded_at=last_valid,
                        geofence_id=home_gf.id,
                        absence_session_id=sess.id,
                    )
                    if is_new:
                        emitted.append(sig_alert)
                continue

            # GPS is fresh & confirmed OUTSIDE -> check if overdue
            if now >= due_at and (gf_state is None or gf_state.current_state == "OUTSIDE"):
                started = ensure_utc(sess.started_at) or now
                elapsed_min = max(0.0, (now - started).total_seconds() / 60.0)
                latest_loc = self._latest_valid_location(device.id)
                acc_text = (
                    f"±{latest_loc.accuracy_m:.1f}m"
                    if latest_loc and latest_loc.accuracy_m is not None
                    else "N/A"
                )

                alert, is_new = self.alert_svc.create_alert(
                    event_id=f"abs:{sess.id}:PROLONGED_ABSENCE",
                    device=device,
                    source_type="ABSENCE",
                    alert_type="PROLONGED_ABSENCE",
                    severity="WARNING",
                    title=f"Vắng nhà quá {_format_duration_vi(home_gf.max_absence_minutes)}",
                    message=(
                        f"{device.device_name} đã rời khỏi {home_gf.name} được {_format_duration_vi(elapsed_min)} "
                        f"và chưa trở về. Hãy kiểm tra vị trí hoặc gọi điện hỏi thăm."
                    ),
                    latitude=latest_loc.latitude if latest_loc else None,
                    longitude=latest_loc.longitude if latest_loc else None,
                    accuracy_m=latest_loc.accuracy_m if latest_loc else None,
                    location_recorded_at=latest_loc.recorded_at if latest_loc else last_valid,
                    geofence_id=home_gf.id,
                    absence_session_id=sess.id,
                )
                sess.status = "OVERDUE_ALERTED"
                sess.alert_created_at = now
                sess.notes = f"Đã phát cảnh báo vắng nhà quá hạn sau {_format_duration_vi(elapsed_min)}."
                self.db.commit()
                if is_new:
                    emitted.append(alert)

        return emitted

    def serialize_session(
        self,
        sess: AbsenceSession,
        device_name: Optional[str] = None,
        home_name: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> AbsenceSessionResponse:
        now = now_utc or datetime.now(timezone.utc)
        started = ensure_utc(sess.started_at) or now
        due = ensure_utc(sess.due_at) or now
        returned = ensure_utc(sess.returned_at)
        end_ref = returned or now
        elapsed_min = round(max(0.0, (end_ref - started).total_seconds() / 60.0), 1)
        remaining_min = (
            round((due - now).total_seconds() / 60.0, 1)
            if sess.status in ("ACTIVE", "PENDING_VERIFICATION")
            else None
        )
        return AbsenceSessionResponse(
            id=sess.id,
            elderly_id=sess.elderly_id,
            device_id=sess.device_id,
            device_name=device_name,
            home_geofence_id=sess.home_geofence_id,
            home_geofence_name=home_name,
            started_at=started,
            due_at=due,
            returned_at=returned,
            status=sess.status,  # type: ignore[arg-type]
            last_valid_location_at=ensure_utc(sess.last_valid_location_at),
            alert_created_at=ensure_utc(sess.alert_created_at),
            actual_absence_minutes=sess.actual_absence_minutes,
            elapsed_minutes=elapsed_min,
            remaining_minutes=remaining_min,
            notes=sess.notes,
            created_at=ensure_utc(sess.created_at) or sess.created_at,
        )

    def get_device_absence_status(
        self,
        device: Device,
        now_utc: Optional[datetime] = None,
    ) -> AbsenceStatusResponse:
        now = now_utc or datetime.now(timezone.utc)
        # Re-evaluate due sessions on read (DB-persisted, works even across restarts)
        self.check_due_absences(now_utc=now, device_id=device.id)

        home_gf = self.get_primary_home(device.id)
        open_sess = self.get_open_absence_session(device.id)
        latest_loc = self._latest_valid_location(device.id)

        last_loc_at = ensure_utc(latest_loc.recorded_at) if latest_loc else None
        stale_limit = float(home_gf.stale_timeout_sec) if home_gf else 300.0
        if last_loc_at is None:
            gps_status = "NO_DATA"
            age_min = None
        else:
            age_sec = max(0.0, (now - last_loc_at).total_seconds())
            age_min = round(age_sec / 60.0, 1)
            gps_status = "STALE" if age_sec > stale_limit else "UPDATING"

        presence = "UNKNOWN"
        if home_gf and gps_status == "UPDATING":
            gf_state = self.db.execute(
                select(GeofenceState).where(GeofenceState.geofence_id == home_gf.id)
            ).scalar_one_or_none()
            if gf_state:
                if gf_state.current_state == "INSIDE":
                    presence = "AT_HOME"
                elif gf_state.current_state == "OUTSIDE":
                    presence = "AWAY_FROM_HOME"

        return AbsenceStatusResponse(
            device_id=device.id,
            elderly_id=device.external_device_id,
            device_name=device.device_name,
            home_geofence_id=home_gf.id if home_gf else None,
            home_geofence_name=home_gf.name if home_gf else None,
            home_radius_m=home_gf.radius_m if home_gf else None,
            prolonged_absence_enabled=bool(home_gf.prolonged_absence_enabled) if home_gf else False,
            max_absence_minutes=int(home_gf.max_absence_minutes) if home_gf else 180,
            alert_on_exit=bool(home_gf.alert_on_exit) if home_gf else True,
            alert_on_enter=bool(home_gf.alert_on_enter) if home_gf else True,
            signal_lost_alert_enabled=bool(home_gf.signal_lost_alert_enabled) if home_gf else True,
            presence_status=presence,  # type: ignore[arg-type]
            gps_signal_status=gps_status,  # type: ignore[arg-type]
            last_valid_location_at=last_loc_at,
            signal_age_minutes=age_min,
            active_session=(
                self.serialize_session(open_sess, device.device_name, home_gf.name if home_gf else None, now)
                if open_sess
                else None
            ),
        )
