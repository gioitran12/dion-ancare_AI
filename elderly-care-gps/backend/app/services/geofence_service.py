"""
Phase 4.1 – Geofencing & Safe Zone Engine (geofence_service.py).

Design principles:
- Uses Haversine distance (WGS84) between incoming GPS point and safe-zone center.
- Accuracy-aware classification: accounts for `accuracy_m` and never fires ENTER/EXIT
  when the GPS uncertainty circle overlaps the zone boundary (`UNCERTAIN`), or when
  `accuracy_m > max_accuracy_m` or `accuracy_m >= radius_m`.
- Movement Hysteresis: requires consecutive confirming samples (`enter_confirm_samples` /
  `exit_confirm_samples`), confirmation duration (`confirm_duration_sec`), and radius-aware
  Entry/Exit buffers so boundary jitter or a single GPS outlier never triggers false alarms.
- Signal-loss safety: never emits a fake EXIT event when GPS updates stop; instead marks
  live effective state as `UNKNOWN` (stale) and tags any transition after signal recovery
  as `POST_SIGNAL_LOSS_CONFIRMED`.
- Strict idempotency: deterministic `event_id` prevents duplicate events on offline batch
  re-sync or WebSocket reconnect.
"""
import math
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AbsenceSession, Device, Geofence, GeofenceEvent, GeofenceState, LocationRecord
from app.schemas.geofence import (
    GeofenceCreateRequest,
    GeofenceEventResponse,
    GeofenceResponse,
    GeofenceStateResponse,
    GeofenceSummaryResponse,
    GeofenceUpdateRequest,
)
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


def compute_effective_buffers_for_radius(
    radius_m: float,
    entry_buffer_m: Optional[float] = None,
    exit_buffer_m: Optional[float] = None,
) -> Tuple[float, float]:
    """
    Shared pure buffer calculator used by both Production GeofenceService and Scenario Sandbox.
    Never uses one fixed buffer blindly for both 50m and 1000m zones unless explicitly overridden.
    """
    entry_buf = (
        float(entry_buffer_m)
        if entry_buffer_m is not None
        else round(min(15.0, max(3.0, radius_m * 0.10)), 2)
    )
    exit_buf = (
        float(exit_buffer_m)
        if exit_buffer_m is not None
        else round(min(25.0, max(5.0, radius_m * 0.15)), 2)
    )
    entry_buf = min(entry_buf, radius_m * 0.45)
    return entry_buf, exit_buf


def compute_effective_buffers(gf: Geofence) -> Tuple[float, float]:
    return compute_effective_buffers_for_radius(gf.radius_m, gf.entry_buffer_m, gf.exit_buffer_m)


def classify_point_for_geofence(
    distance_m: float,
    accuracy_m: Optional[float],
    radius_m: float,
    entry_buffer_m: float,
    exit_buffer_m: float,
    max_accuracy_m: float,
    previous_state: str,
) -> Tuple[str, str]:
    """
    Accuracy-aware classification with Entry/Exit hysteresis buffers.
    Returns (raw_observation_state, reason_note).
    raw_observation_state in {'INSIDE', 'OUTSIDE', 'UNCERTAIN'}.
    """
    eff_acc = float(accuracy_m) if accuracy_m is not None else 20.0

    # 1. Poor accuracy or zone smaller than GPS uncertainty -> cannot conclude safely
    if eff_acc > max_accuracy_m:
        return "UNCERTAIN", f"Sai số GPS ({eff_acc:.1f}m) vượt ngưỡng cho phép ({max_accuracy_m:.1f}m)."
    if eff_acc >= radius_m:
        return "UNCERTAIN", f"Sai số GPS ({eff_acc:.1f}m) lớn hơn hoặc bằng bán kính vùng ({radius_m:.1f}m)."

    # 2. Inner/outer thresholds with Entry/Exit hysteresis
    # To enter from OUTSIDE/UNKNOWN, require deeper margin (radius - entry_buffer).
    # To stay INSIDE once already INSIDE, allow up to (radius + exit_buffer) before considering exit.
    inside_threshold = (radius_m - entry_buffer_m) if previous_state != "INSIDE" else radius_m
    outside_threshold = (radius_m + exit_buffer_m) if previous_state != "OUTSIDE" else radius_m

    # Definitely inside: even the worst-case edge of the accuracy circle is within inside_threshold
    if (distance_m + eff_acc) <= inside_threshold:
        return "INSIDE", f"Cách tâm {distance_m:.1f}m + sai số {eff_acc:.1f}m ≤ ngưỡng vào {inside_threshold:.1f}m."

    # Definitely outside: even the nearest edge of the accuracy circle is beyond outside_threshold
    if (distance_m - eff_acc) >= outside_threshold:
        return "OUTSIDE", f"Cách tâm {distance_m:.1f}m - sai số {eff_acc:.1f}m ≥ ngưỡng ra {outside_threshold:.1f}m."

    # Accuracy circle overlaps the boundary / hysteresis band -> UNCERTAIN
    return (
        "UNCERTAIN",
        f"Vòng sai số ±{eff_acc:.1f}m tại khoảng cách {distance_m:.1f}m giao với ranh giới vùng {radius_m:.1f}m.",
    )


def build_state_response(
    gf: Geofence,
    st: Optional[GeofenceState],
    now_utc: Optional[datetime] = None,
) -> GeofenceStateResponse:
    now = now_utc or datetime.now(timezone.utc)
    if st is None or st.last_location_at is None:
        return GeofenceStateResponse(
            geofence_id=gf.id,
            device_id=gf.device_id,
            current_state="UNKNOWN",
            effective_state="UNKNOWN",
            is_stale=True,
            stale_reason="Chưa có dữ liệu vị trí GPS cho thiết bị.",
            candidate_state=None,
            confirmation_count=0,
        )

    last_loc = ensure_utc(st.last_location_at)
    age_sec = (now - last_loc).total_seconds() if last_loc else float("inf")
    is_stale = age_sec > gf.stale_timeout_sec
    effective_state = "UNKNOWN" if is_stale else st.current_state
    stale_reason = (
        f"Mất cập nhật GPS {int(age_sec)} giây (vượt ngưỡng {int(gf.stale_timeout_sec)}s); không tự tạo cảnh báo EXIT."
        if is_stale
        else None
    )
    return GeofenceStateResponse(
        geofence_id=gf.id,
        device_id=gf.device_id,
        current_state=st.current_state,  # type: ignore[arg-type]
        effective_state=effective_state,  # type: ignore[arg-type]
        is_stale=is_stale,
        stale_reason=stale_reason,
        candidate_state=st.candidate_state,  # type: ignore[arg-type]
        confirmation_count=st.confirmation_count,
        last_distance_m=round(st.last_distance_m, 2) if st.last_distance_m is not None else None,
        last_accuracy_m=round(st.last_accuracy_m, 2) if st.last_accuracy_m is not None else None,
        last_location_at=last_loc,
        last_transition_at=ensure_utc(st.last_transition_at),
        last_evaluated_at=ensure_utc(st.last_evaluated_at),
    )


def serialize_geofence(
    gf: Geofence,
    device_name: Optional[str] = None,
    elderly_id: Optional[str] = None,
    st: Optional[GeofenceState] = None,
    now_utc: Optional[datetime] = None,
) -> GeofenceResponse:
    eff_entry, eff_exit = compute_effective_buffers(gf)
    area = round(math.pi * gf.radius_m * gf.radius_m, 1)
    return GeofenceResponse(
        id=gf.id,
        device_id=gf.device_id,
        elderly_id=elderly_id,
        device_name=device_name,
        name=gf.name,
        description=gf.description,
        category=gf.category,  # type: ignore[arg-type]
        center_latitude=gf.center_latitude,
        center_longitude=gf.center_longitude,
        radius_m=gf.radius_m,
        area_m2=area,
        alert_on_enter=gf.alert_on_enter,
        alert_on_exit=gf.alert_on_exit,
        is_active=gf.is_active,
        is_primary_home=bool(gf.is_primary_home),
        prolonged_absence_enabled=bool(gf.prolonged_absence_enabled),
        max_absence_minutes=int(gf.max_absence_minutes or 180),
        signal_lost_alert_enabled=bool(gf.signal_lost_alert_enabled),
        entry_buffer_m=gf.entry_buffer_m,
        exit_buffer_m=gf.exit_buffer_m,
        effective_entry_buffer_m=eff_entry,
        effective_exit_buffer_m=eff_exit,
        enter_confirm_samples=gf.enter_confirm_samples,
        exit_confirm_samples=gf.exit_confirm_samples,
        confirm_duration_sec=gf.confirm_duration_sec,
        max_accuracy_m=gf.max_accuracy_m,
        stale_timeout_sec=gf.stale_timeout_sec,
        created_by_user_id=gf.created_by_user_id,
        updated_by_user_id=gf.updated_by_user_id,
        created_at=ensure_utc(gf.created_at) or gf.created_at,
        updated_at=ensure_utc(gf.updated_at) or gf.updated_at,
        state=build_state_response(gf, st, now_utc=now_utc),
    )


def serialize_geofence_event(
    ev: GeofenceEvent,
    geofence_name: Optional[str] = None,
    geofence_category: Optional[str] = None,
    device_name: Optional[str] = None,
    elderly_id: Optional[str] = None,
) -> GeofenceEventResponse:
    return GeofenceEventResponse(
        id=ev.id,
        event_id=ev.event_id,
        geofence_id=ev.geofence_id,
        geofence_name=geofence_name,
        geofence_category=geofence_category,
        device_id=ev.device_id,
        elderly_id=elderly_id,
        device_name=device_name,
        location_event_id=ev.location_event_id,
        event_type=ev.event_type,  # type: ignore[arg-type]
        latitude=ev.latitude,
        longitude=ev.longitude,
        accuracy_m=ev.accuracy_m,
        distance_to_center_m=round(ev.distance_to_center_m, 2),
        confidence_status=ev.confidence_status,
        confirmation_details=ev.confirmation_details,
        recorded_at=ensure_utc(ev.recorded_at) or ev.recorded_at,
        created_at=ensure_utc(ev.created_at) or ev.created_at,
        acknowledged=ev.acknowledged,
        acknowledged_at=ensure_utc(ev.acknowledged_at),
        acknowledged_by_user_id=ev.acknowledged_by_user_id,
    )


class GeofenceService:
    def __init__(self, db: Session):
        self.db = db

    def create_geofence(
        self,
        payload: GeofenceCreateRequest,
        actor_user_id: Optional[str] = None,
    ) -> Geofence:
        gf = Geofence(
            device_id=payload.device_id,
            name=payload.name.strip(),
            description=payload.description.strip() if payload.description else None,
            category=payload.category,
            center_latitude=payload.center_latitude,
            center_longitude=payload.center_longitude,
            radius_m=payload.radius_m,
            alert_on_enter=payload.alert_on_enter,
            alert_on_exit=payload.alert_on_exit,
            is_active=payload.is_active,
            is_primary_home=payload.is_primary_home,
            prolonged_absence_enabled=payload.prolonged_absence_enabled,
            max_absence_minutes=payload.max_absence_minutes,
            signal_lost_alert_enabled=payload.signal_lost_alert_enabled,
            entry_buffer_m=payload.entry_buffer_m,
            exit_buffer_m=payload.exit_buffer_m,
            enter_confirm_samples=payload.enter_confirm_samples,
            exit_confirm_samples=payload.exit_confirm_samples,
            confirm_duration_sec=payload.confirm_duration_sec,
            max_accuracy_m=payload.max_accuracy_m,
            stale_timeout_sec=payload.stale_timeout_sec,
            created_by_user_id=actor_user_id,
            updated_by_user_id=actor_user_id,
        )
        self.db.add(gf)
        self.db.flush()

        if gf.is_primary_home:
            self._enforce_single_primary_home(gf.device_id, gf.id)

        # Initialize state row
        st = GeofenceState(
            geofence_id=gf.id,
            device_id=gf.device_id,
            current_state="UNKNOWN",
            confirmation_count=0,
        )
        self.db.add(st)
        self.db.commit()
        self.db.refresh(gf)
        return gf

    def update_geofence(
        self,
        gf: Geofence,
        payload: GeofenceUpdateRequest,
        actor_user_id: Optional[str] = None,
    ) -> Geofence:
        data = payload.model_dump(exclude_unset=True)
        geometry_changed = any(k in data for k in ("center_latitude", "center_longitude", "radius_m"))
        for key, value in data.items():
            if key in ("name", "description") and isinstance(value, str):
                value = value.strip() or None
            setattr(gf, key, value)
        gf.updated_by_user_id = actor_user_id
        gf.updated_at = datetime.now(timezone.utc)

        if geometry_changed:
            st = self._get_or_create_state(gf)
            st.candidate_state = None
            st.candidate_since = None
            st.confirmation_count = 0

        if data.get("is_primary_home") is True:
            self._enforce_single_primary_home(gf.device_id, gf.id)

        self.db.commit()
        self.db.refresh(gf)
        return gf

    def _enforce_single_primary_home(self, device_id: str, new_home_id: str) -> None:
        """
        Ensure at most ONE primary HOME per device and safely cancel any open
        AbsenceSession belonging to a previous primary HOME so sessions never overlap.
        """
        others = list(
            self.db.execute(
                select(Geofence).where(
                    Geofence.device_id == device_id,
                    Geofence.id != new_home_id,
                    Geofence.is_primary_home.is_(True),
                )
            ).scalars().all()
        )
        now_utc = datetime.now(timezone.utc)
        for old_home in others:
            old_home.is_primary_home = False
            open_sessions = list(
                self.db.execute(
                    select(AbsenceSession).where(
                        AbsenceSession.device_id == device_id,
                        AbsenceSession.home_geofence_id == old_home.id,
                        AbsenceSession.status.in_(("ACTIVE", "OVERDUE_ALERTED", "PENDING_VERIFICATION")),
                    )
                ).scalars().all()
            )
            for sess in open_sessions:
                sess.status = "CANCELLED"
                sess.notes = "Vùng HOME chính đã được thay đổi; phiên vắng nhà cũ được đóng an toàn."
                sess.updated_at = now_utc

    def toggle_geofence(
        self,
        gf: Geofence,
        is_active: bool,
        actor_user_id: Optional[str] = None,
    ) -> Geofence:
        gf.is_active = is_active
        gf.updated_by_user_id = actor_user_id
        gf.updated_at = datetime.now(timezone.utc)
        st = self._get_or_create_state(gf)
        st.candidate_state = None
        st.candidate_since = None
        st.confirmation_count = 0
        self.db.commit()
        self.db.refresh(gf)
        return gf

    def delete_geofence(self, gf: Geofence) -> None:
        self.db.delete(gf)
        self.db.commit()

    def _get_or_create_state(self, gf: Geofence) -> GeofenceState:
        st = self.db.execute(
            select(GeofenceState).where(GeofenceState.geofence_id == gf.id)
        ).scalar_one_or_none()
        if st is None:
            st = GeofenceState(
                geofence_id=gf.id,
                device_id=gf.device_id,
                current_state="UNKNOWN",
                confirmation_count=0,
            )
            self.db.add(st)
            self.db.flush()
        return st

    def evaluate_location(
        self,
        device: Device,
        record: LocationRecord,
    ) -> List[GeofenceEvent]:
        """
        Evaluate a newly ingested LocationRecord against all active geofences of `device`.
        Returns list of newly emitted GeofenceEvent rows (persisted & committed).
        """
        active_zones = list(
            self.db.execute(
                select(Geofence).where(
                    Geofence.device_id == device.id,
                    Geofence.is_active.is_(True),
                )
            ).scalars().all()
        )
        if not active_zones:
            return []

        rec_utc = ensure_utc(record.recorded_at) or datetime.now(timezone.utc)
        now_utc = datetime.now(timezone.utc)
        emitted: List[GeofenceEvent] = []

        for gf in active_zones:
            st = self._get_or_create_state(gf)

            # Skip duplicate evaluation of the exact same location event
            if st.last_evaluated_event_id == record.event_id:
                continue

            # Ignore out-of-order older records so late offline data cannot corrupt live state
            prev_loc_at = ensure_utc(st.last_location_at)
            if prev_loc_at is not None and rec_utc < prev_loc_at:
                continue

            dist_m = haversine_distance_m(
                record.latitude,
                record.longitude,
                gf.center_latitude,
                gf.center_longitude,
            )
            st.last_evaluated_at = now_utc
            st.last_evaluated_event_id = record.event_id

            # Single GPS jump / outlier: never treat as a zone transition
            if record.is_outlier:
                continue

            is_post_signal_loss = (
                prev_loc_at is not None
                and (rec_utc - prev_loc_at).total_seconds() > gf.stale_timeout_sec
            )
            st.last_location_at = rec_utc
            st.last_distance_m = round(dist_m, 2)
            st.last_accuracy_m = record.accuracy_m

            entry_buf, exit_buf = compute_effective_buffers(gf)
            raw_obs, reason = classify_point_for_geofence(
                distance_m=dist_m,
                accuracy_m=record.accuracy_m,
                radius_m=gf.radius_m,
                entry_buffer_m=entry_buf,
                exit_buffer_m=exit_buf,
                max_accuracy_m=gf.max_accuracy_m,
                previous_state=st.current_state,
            )

            # Boundary overlap / poor accuracy -> UNCERTAIN; do NOT fire alerts
            if raw_obs == "UNCERTAIN":
                if st.current_state == "UNKNOWN":
                    st.current_state = "UNCERTAIN"
                # Do not advance candidate confirmation on uncertain readings
                continue

            # Baseline initialization from UNKNOWN or UNCERTAIN (no fake transition alert)
            if st.current_state in ("UNKNOWN", "UNCERTAIN"):
                st.current_state = raw_obs
                st.candidate_state = None
                st.candidate_since = None
                st.confirmation_count = 0
                st.last_transition_at = rec_utc
                continue

            # Observation matches current confirmed state -> reset pending candidate
            if raw_obs == st.current_state:
                st.candidate_state = None
                st.candidate_since = None
                st.confirmation_count = 0
                continue

            # Candidate transition (INSIDE -> OUTSIDE or OUTSIDE -> INSIDE)
            if st.candidate_state != raw_obs:
                st.candidate_state = raw_obs
                st.candidate_since = rec_utc
                st.confirmation_count = 1
            else:
                st.confirmation_count += 1

            req_samples = gf.enter_confirm_samples if raw_obs == "INSIDE" else gf.exit_confirm_samples
            cand_since = ensure_utc(st.candidate_since) or rec_utc
            elapsed_sec = max(0.0, (rec_utc - cand_since).total_seconds())
            duration_ok = (req_samples <= 1) or (elapsed_sec >= gf.confirm_duration_sec)

            if st.confirmation_count >= req_samples and duration_ok:
                prev_confirmed = st.current_state
                st.current_state = raw_obs
                st.candidate_state = None
                st.candidate_since = None
                confirmed_n = st.confirmation_count
                st.confirmation_count = 0
                st.last_transition_at = rec_utc

                event_type = "GEOFENCE_ENTER" if raw_obs == "INSIDE" else "GEOFENCE_EXIT"
                should_alert = (
                    (event_type == "GEOFENCE_ENTER" and gf.alert_on_enter)
                    or (event_type == "GEOFENCE_EXIT" and gf.alert_on_exit)
                )
                if not should_alert:
                    continue

                det_event_id = f"gf:{gf.id}:{record.event_id}:{event_type}"
                existing_ev = self.db.execute(
                    select(GeofenceEvent).where(GeofenceEvent.event_id == det_event_id)
                ).scalar_one_or_none()
                if existing_ev is not None:
                    continue

                conf_status = "POST_SIGNAL_LOSS_CONFIRMED" if is_post_signal_loss else "CONFIRMED"
                details = (
                    f"Xác nhận {confirmed_n} mẫu liên tiếp trong {elapsed_sec:.1f}s "
                    f"({prev_confirmed} → {raw_obs}). {reason}"
                )
                if is_post_signal_loss:
                    details = f"[Phát hiện sau khoảng mất tín hiệu] {details}"

                ev = GeofenceEvent(
                    event_id=det_event_id,
                    geofence_id=gf.id,
                    device_id=device.id,
                    location_event_id=record.event_id,
                    event_type=event_type,
                    latitude=record.latitude,
                    longitude=record.longitude,
                    accuracy_m=record.accuracy_m,
                    distance_to_center_m=round(dist_m, 2),
                    confidence_status=conf_status,
                    confirmation_details=details[:512],
                    recorded_at=rec_utc,
                )
                self.db.add(ev)
                emitted.append(ev)

        self.db.commit()
        for ev in emitted:
            self.db.refresh(ev)
        return emitted

    def get_device_summary(self, device: Device) -> GeofenceSummaryResponse:
        now_utc = datetime.now(timezone.utc)
        zones = list(
            self.db.execute(
                select(Geofence)
                .where(Geofence.device_id == device.id)
                .order_by(Geofence.created_at.desc())
            ).scalars().all()
        )
        states_by_gf: Dict[str, GeofenceState] = {
            st.geofence_id: st
            for st in self.db.execute(
                select(GeofenceState).where(GeofenceState.device_id == device.id)
            ).scalars().all()
        }
        unack = len(
            self.db.execute(
                select(GeofenceEvent.id).where(
                    GeofenceEvent.device_id == device.id,
                    GeofenceEvent.acknowledged.is_(False),
                )
            ).all()
        )

        serialized = [
            serialize_geofence(
                gf,
                device_name=device.device_name,
                elderly_id=device.external_device_id,
                st=states_by_gf.get(gf.id),
                now_utc=now_utc,
            )
            for gf in zones
        ]
        active = [z for z in serialized if z.is_active]
        inside_c = sum(1 for z in active if z.state and z.state.effective_state == "INSIDE")
        outside_c = sum(1 for z in active if z.state and z.state.effective_state == "OUTSIDE")
        uncertain_c = sum(1 for z in active if z.state and z.state.effective_state == "UNCERTAIN")
        unknown_c = sum(1 for z in active if z.state and z.state.effective_state == "UNKNOWN")

        last_loc_candidates = [
            z.state.last_location_at for z in serialized if z.state and z.state.last_location_at is not None
        ]
        last_loc = max(last_loc_candidates) if last_loc_candidates else None
        is_stale = all(z.state.is_stale for z in active if z.state) if active else (last_loc is None)

        return GeofenceSummaryResponse(
            device_id=device.id,
            elderly_id=device.external_device_id,
            total_zones=len(serialized),
            active_zones=len(active),
            inside_count=inside_c,
            outside_count=outside_c,
            uncertain_count=uncertain_c,
            unknown_count=unknown_c,
            unacknowledged_alerts=unack,
            last_location_at=last_loc,
            is_signal_stale=is_stale,
            zones=serialized,
        )
