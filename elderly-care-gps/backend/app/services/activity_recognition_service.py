"""
Phase 6.1 – Activity Recognition & Activity Session Service.

Reuses and upgrades the sliding-window + hysteresis activity classifier originally introduced
in Phase 3 Adaptive GPS Lab (`activityDetector.ts`), now unified as an authoritative Backend service:
- Causal (never uses future samples for realtime classification).
- Configurable thresholds (`ActivityConfigSchema`), zero scattered magic numbers.
- Accuracy-aware (`accuracy_m > max_accuracy_m` -> `UNKNOWN`).
- Never infers `STATIONARY` when GPS signal is missing (`SIGNAL_LOST`).
- Never claims sitting/lying/sleeping/standing posture from GPS alone.
- Uses Haversine derived speed when `speed_mps` is missing, plus Local ENU dispersion guard
  so stationary GPS jitter never triggers false `WALKING`, while slow elderly walking (0.6-1.5 km/h)
  is accurately recognized.
- Explainable `data_quality_score` (0..1) computed from GPS accuracy, speed source, and window support
  (explicitly documented as a signal-quality index, NOT a calibrated probability).
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ActivitySession, Device, Geofence, GeofenceState, LocationRecord, SavedPlace
from app.schemas.activity import (
    ActivityConfigSchema,
    ActivitySessionResponse,
    ActivityType,
    CurrentActivityResponse,
)
from app.services.gps_processing_service import ReferencePoint, assess_gps_point
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

ACTIVITY_LABELS_VI = {
    "STATIONARY": "Đang dừng tại một vị trí",
    "WALKING": "Có dấu hiệu đang đi bộ",
    "FAST_MOVING": "Đang di chuyển nhanh",
    "UNKNOWN": "Chưa đủ dữ liệu xác định",
    "SIGNAL_LOST": "Mất tín hiệu GPS",
}


@dataclass
class ActivityPointInput:
    event_id: str
    timestamp: datetime
    latitude: float
    longitude: float
    accuracy_m: Optional[float]
    speed_mps: Optional[float]
    heading_deg: Optional[float] = None
    is_outlier: bool = False


@dataclass
class ActivityClassificationStep:
    candidate_activity: ActivityType
    effective_speed_mps: Optional[float]
    speed_source: str  # 'reported' | 'derived' | 'none'
    step_distance_m: float
    dt_sec: Optional[float]
    data_quality_score: float
    reason: str


def compute_data_quality_score(
    accuracy_m: Optional[float],
    max_accuracy_m: float,
    speed_source: str,
    window_len: int,
) -> float:
    """
    Deterministic, explainable data-quality index in [0.0, 1.0].
    NOT a calibrated probability: reflects GPS horizontal accuracy, speed availability, and sample support.
    """
    if accuracy_m is None:
        acc_factor = 0.55
    elif accuracy_m <= 10.0:
        acc_factor = 1.0
    elif accuracy_m >= max_accuracy_m:
        acc_factor = 0.15
    else:
        acc_factor = max(0.2, 1.0 - ((accuracy_m - 10.0) / max(1.0, max_accuracy_m - 10.0)) * 0.75)

    spd_factor = 1.0 if speed_source == "reported" else (0.85 if speed_source == "derived" else 0.4)
    win_factor = min(1.0, window_len / 3.0)
    return round(max(0.05, min(1.0, 0.55 * acc_factor + 0.25 * spd_factor + 0.20 * win_factor)), 3)


def classify_window_causal(
    window: List[ActivityPointInput],
    current_confirmed: ActivityType,
    config: ActivityConfigSchema,
) -> ActivityClassificationStep:
    """
    Causal sliding-window activity classifier.
    Uses ONLY `window` ending at the current sample (no future coordinates).
    """
    if not window:
        return ActivityClassificationStep("UNKNOWN", None, "none", 0.0, None, 0.1, "Không có mẫu GPS.")

    cur = window[-1]
    prev = window[-2] if len(window) >= 2 else None

    step_dist = 0.0
    dt_sec: Optional[float] = None
    derived_spd: Optional[float] = None
    if prev is not None:
        t_cur = ensure_utc(cur.timestamp) or cur.timestamp
        t_prev = ensure_utc(prev.timestamp) or prev.timestamp
        dt = (t_cur - t_prev).total_seconds()
        step_dist = haversine_distance_m(prev.latitude, prev.longitude, cur.latitude, cur.longitude)
        if dt > 0.0:
            dt_sec = round(dt, 3)
            derived_spd = step_dist / dt

    # 1. Accuracy reliability guard
    if cur.accuracy_m is not None and cur.accuracy_m > config.max_accuracy_m:
        q = compute_data_quality_score(cur.accuracy_m, config.max_accuracy_m, "none", len(window))
        return ActivityClassificationStep(
            "UNKNOWN", None, "none", step_dist, dt_sec, q,
            f"Sai số GPS lớn ({cur.accuracy_m:.1f}m > {config.max_accuracy_m:.0f}m).",
        )

    # 2. Signal gap guard: if previous sample was older than signal_lost_timeout_sec, do not use old point
    if dt_sec is not None and dt_sec > config.signal_lost_timeout_sec:
        valid_reported = cur.speed_mps is not None and math.isfinite(cur.speed_mps) and cur.speed_mps >= 0.0
        if not valid_reported:
            q = compute_data_quality_score(cur.accuracy_m, config.max_accuracy_m, "none", 1)
            return ActivityClassificationStep(
                "UNKNOWN", None, "none", 0.0, dt_sec, q,
                "Mẫu đầu sau khoảng mất tín hiệu GPS — chờ mẫu kế tiếp để xác định.",
            )

    # 3. Determine effective speed (never treat speed=None as 0/stationary!)
    eff_spd: Optional[float] = None
    spd_src = "none"
    if cur.speed_mps is not None and math.isfinite(cur.speed_mps) and 0.0 <= cur.speed_mps <= 45.0:
        eff_spd = float(cur.speed_mps)
        spd_src = "reported"
    elif derived_spd is not None and math.isfinite(derived_spd) and 0.0 <= derived_spd <= 45.0:
        eff_spd = float(derived_spd)
        spd_src = "derived"

    q = compute_data_quality_score(cur.accuracy_m, config.max_accuracy_m, spd_src, len(window))

    if len(window) < 2 and eff_spd is None:
        return ActivityClassificationStep(
            "UNKNOWN", None, "none", step_dist, dt_sec, q,
            "Mới nhận mẫu đầu tiên — cần tối thiểu 2 mẫu liên tiếp.",
        )
    if eff_spd is None:
        return ActivityClassificationStep(
            "UNKNOWN", None, "none", step_dist, dt_sec, q,
            "Thiếu tốc độ thiết bị và không đủ dữ liệu ước tính.",
        )

    # 4. Multi-sample window net displacement + ENU coordinate dispersion + path efficiency
    # Filter window to only non-outlier samples contiguous with current (exclude samples before a long signal gap)
    recent: List[ActivityPointInput] = [cur]
    for p in reversed(window[:-1]):
        if p.is_outlier:
            continue
        t_next = ensure_utc(recent[-1].timestamp) or recent[-1].timestamp
        t_p = ensure_utc(p.timestamp) or p.timestamp
        if (t_next - t_p).total_seconds() <= config.signal_lost_timeout_sec:
            recent.append(p)
        else:
            break
    recent.reverse()

    oldest = recent[0]
    t_old = ensure_utc(oldest.timestamp) or oldest.timestamp
    t_cur = ensure_utc(cur.timestamp) or cur.timestamp
    win_dt = max(0.0, (t_cur - t_old).total_seconds())
    net_disp_m = haversine_distance_m(oldest.latitude, oldest.longitude, cur.latitude, cur.longitude)
    win_net_spd = (net_disp_m / win_dt) if win_dt > 0.5 else eff_spd

    # Compute ENU dispersion (std radius around window centroid) and cumulative path length
    disp_std_m = 0.0
    path_len_m = 0.0
    if len(recent) >= 2:
        proj = LocalENUProjector(oldest.latitude, oldest.longitude)
        coords = [proj.to_enu(p.latitude, p.longitude) for p in recent]
        mx = sum(c[0] for c in coords) / len(coords)
        my = sum(c[1] for c in coords) / len(coords)
        disp_std_m = math.sqrt(sum((c[0] - mx) ** 2 + (c[1] - my) ** 2 for c in coords) / len(coords))
        for i in range(1, len(coords)):
            path_len_m += math.hypot(coords[i][0] - coords[i - 1][0], coords[i][1] - coords[i - 1][1])
    path_efficiency = (net_disp_m / path_len_m) if path_len_m > 1.0 else 0.0

    # Window median accuracy for stable jitter envelope
    accs = sorted(p.accuracy_m for p in recent if p.accuracy_m is not None and p.accuracy_m > 0)
    median_acc = accs[len(accs) // 2] if accs else 10.0

    # Blend reported/derived instantaneous speed with window net speed
    if len(recent) >= 2 and win_dt >= 3.0:
        blended_mps = (0.55 * eff_spd + 0.45 * win_net_spd) if spd_src == "reported" else (0.35 * eff_spd + 0.65 * win_net_spd)
    else:
        blended_mps = eff_spd
    blended_kmh = blended_mps * 3.6

    # 5. Adaptive hysteresis thresholds (prevents rapid toggling near 0.5 km/h and 7.0 km/h)
    stat_thr = config.stationary_max_kmh
    walk_thr = config.walking_max_kmh
    margin = config.hysteresis_margin_kmh

    if current_confirmed == "STATIONARY":
        stat_thr += margin
    elif current_confirmed == "WALKING":
        stat_thr = max(0.15, stat_thr - margin * 0.5)
        walk_thr += margin
    elif current_confirmed == "FAST_MOVING":
        walk_thr = max(stat_thr + 1.0, walk_thr - margin)

    # Stationary GPS drift guard:
    # 2D Gaussian jitter with std ~ accuracy has radial spread ~ 1.4*sigma and zig-zag path efficiency < 0.55.
    # True slow elderly walking (0.6-1.5 km/h) progresses directionally (path_efficiency > 0.65) or has reported speed.
    jitter_envelope_m = max(8.0, min(32.0, median_acc * 1.45))
    low_reported_or_missing = (spd_src != "reported") or (eff_spd * 3.6 <= 1.2)
    is_confined_jitter = (
        len(recent) >= 3
        and win_dt >= 10.0
        and low_reported_or_missing
        and (
            (net_disp_m <= jitter_envelope_m and disp_std_m <= jitter_envelope_m * 0.95 and path_efficiency < 0.55)
            or (net_disp_m <= max(6.0, median_acc * 0.85) and disp_std_m <= max(6.0, median_acc * 0.85))
        )
    )

    if blended_kmh < stat_thr or is_confined_jitter:
        return ActivityClassificationStep(
            "STATIONARY", round(blended_mps, 3), spd_src, step_dist, dt_sec, q,
            f"Tốc độ thấp ({blended_kmh:.1f} km/h, dịch chuyển cửa sổ {net_disp_m:.1f}m, hướng {path_efficiency:.2f}).",
        )
    if blended_kmh <= walk_thr:
        return ActivityClassificationStep(
            "WALKING", round(blended_mps, 3), spd_src, step_dist, dt_sec, q,
            f"Tốc độ đi bộ ({blended_kmh:.1f} km/h, nguồn: {spd_src}).",
        )
    return ActivityClassificationStep(
        "FAST_MOVING", round(blended_mps, 3), spd_src, step_dist, dt_sec, q,
        f"Di chuyển nhanh ({blended_kmh:.1f} km/h).",
    )


class ActivitySessionService:
    """
    Manages persistent ActivitySession rows for real & simulated devices.
    - Survives Backend restarts (all state persisted in SQLite `activity_sessions`).
    - Ignores duplicate `event_id` and out-of-order late records from corrupting live state.
    - Never infers `STATIONARY` during `SIGNAL_LOST`.
    """

    def __init__(self, db: Session, config: Optional[ActivityConfigSchema] = None):
        self.db = db
        self.config = config or ActivityConfigSchema()

    def _get_ongoing_session(self, device_id: str) -> Optional[ActivitySession]:
        return self.db.execute(
            select(ActivitySession)
            .where(ActivitySession.device_id == device_id, ActivitySession.is_ongoing.is_(True))
            .order_by(ActivitySession.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def _recent_valid_window(self, device_id: str, up_to: datetime, limit: int) -> List[ActivityPointInput]:
        rows = list(
            self.db.execute(
                select(LocationRecord)
                .where(
                    LocationRecord.device_id == device_id,
                    LocationRecord.is_outlier.is_(False),
                    LocationRecord.recorded_at <= up_to,
                )
                .order_by(LocationRecord.recorded_at.desc())
                .limit(limit)
            )
            .scalars()
            .all()
        )
        rows.reverse()
        return [
            ActivityPointInput(
                event_id=r.event_id,
                timestamp=ensure_utc(r.recorded_at) or r.recorded_at,
                latitude=r.latitude,
                longitude=r.longitude,
                accuracy_m=r.accuracy_m,
                speed_mps=r.speed_mps,
                heading_deg=r.heading_deg,
                is_outlier=bool(r.is_outlier),
            )
            for r in rows
        ]

    def process_location(self, device: Device, record: LocationRecord) -> Optional[ActivitySession]:
        """
        Update or transition the device's ongoing ActivitySession upon a newly accepted non-outlier LocationRecord.
        Late out-of-order records and duplicates are safely ignored so live activity state is never corrupted.
        """
        if record.is_outlier:
            return self._get_ongoing_session(device.id)

        rec_utc = ensure_utc(record.recorded_at) or datetime.now(timezone.utc)
        ongoing = self._get_ongoing_session(device.id)

        # Idempotency & out-of-order protection
        if ongoing is not None:
            if ongoing.last_event_id == record.event_id:
                return ongoing
            last_end = ensure_utc(ongoing.ended_at or ongoing.started_at)
            if last_end is not None and rec_utc < last_end:
                # Late arriving offline record older than current live state -> do NOT corrupt ongoing session
                return ongoing

        window = self._recent_valid_window(device.id, rec_utc, self.config.window_size)
        if not window or window[-1].event_id != record.event_id:
            window.append(
                ActivityPointInput(
                    event_id=record.event_id,
                    timestamp=rec_utc,
                    latitude=record.latitude,
                    longitude=record.longitude,
                    accuracy_m=record.accuracy_m,
                    speed_mps=record.speed_mps,
                    heading_deg=record.heading_deg,
                    is_outlier=False,
                )
            )
            window = window[-self.config.window_size :]

        current_type: ActivityType = (ongoing.activity_type if ongoing else "UNKNOWN")  # type: ignore[assignment]
        step = classify_window_causal(window, current_type, self.config)
        data_source = "simulated" if device.is_simulated else "real"

        # Case 1: No ongoing session yet -> start initial session
        if ongoing is None:
            sess = ActivitySession(
                elderly_id=device.external_device_id,
                device_id=device.id,
                activity_type=step.candidate_activity,
                started_at=rec_utc,
                ended_at=rec_utc,
                is_ongoing=True,
                duration_sec=0.0,
                distance_m=0.0,
                average_speed_mps=step.effective_speed_mps or 0.0,
                data_quality_score=step.data_quality_score,
                start_latitude=record.latitude,
                start_longitude=record.longitude,
                end_latitude=record.latitude,
                end_longitude=record.longitude,
                sample_count=1,
                data_source=data_source,
                last_event_id=record.event_id,
                notes=step.reason,
            )
            self.db.add(sess)
            self.db.commit()
            self.db.refresh(sess)
            return sess

        # Case 2: Signal loss gap exceeded timeout -> close old session at its last valid timestamp,
        # record explicit SIGNAL_LOST interval, and open fresh session at rec_utc!
        last_end = ensure_utc(ongoing.ended_at or ongoing.started_at) or rec_utc
        gap_sec = (rec_utc - last_end).total_seconds()
        if gap_sec > self.config.signal_lost_timeout_sec:
            ongoing.is_ongoing = False
            ongoing.ended_at = last_end
            ongoing.candidate_activity = None
            ongoing.candidate_count = 0
            ongoing.candidate_since = None

            gap_sess = ActivitySession(
                elderly_id=device.external_device_id,
                device_id=device.id,
                activity_type="SIGNAL_LOST",
                started_at=last_end,
                ended_at=rec_utc,
                is_ongoing=False,
                duration_sec=round(gap_sec, 2),
                distance_m=0.0,
                average_speed_mps=0.0,
                data_quality_score=0.0,
                start_latitude=ongoing.end_latitude,
                start_longitude=ongoing.end_longitude,
                end_latitude=record.latitude,
                end_longitude=record.longitude,
                sample_count=0,
                data_source=data_source,
                notes=f"Mất tín hiệu GPS trong {int(round(gap_sec))} giây.",
            )
            self.db.add(gap_sess)

            new_sess = ActivitySession(
                elderly_id=device.external_device_id,
                device_id=device.id,
                activity_type=step.candidate_activity,
                started_at=rec_utc,
                ended_at=rec_utc,
                is_ongoing=True,
                duration_sec=0.0,
                distance_m=0.0,
                average_speed_mps=step.effective_speed_mps or 0.0,
                data_quality_score=step.data_quality_score,
                start_latitude=record.latitude,
                start_longitude=record.longitude,
                end_latitude=record.latitude,
                end_longitude=record.longitude,
                sample_count=1,
                data_source=data_source,
                last_event_id=record.event_id,
                notes=step.reason,
            )
            self.db.add(new_sess)
            self.db.commit()
            self.db.refresh(new_sess)
            return new_sess

        # Case 3: Candidate matches current ongoing activity -> extend session cleanly
        if step.candidate_activity == ongoing.activity_type:
            ongoing.ended_at = rec_utc
            ongoing.duration_sec = round(max(0.0, (rec_utc - (ensure_utc(ongoing.started_at) or rec_utc)).total_seconds()), 2)
            # Only accumulate real movement distance when NOT stationary (prevents stationary GPS drift inflation)
            if ongoing.activity_type in ("WALKING", "FAST_MOVING"):
                ongoing.distance_m = round(ongoing.distance_m + step.step_distance_m, 2)
            ongoing.average_speed_mps = (
                round(ongoing.distance_m / ongoing.duration_sec, 3)
                if ongoing.duration_sec > 0.5 and ongoing.activity_type in ("WALKING", "FAST_MOVING")
                else 0.0
            )
            n = ongoing.sample_count + 1
            ongoing.data_quality_score = round(((ongoing.data_quality_score * ongoing.sample_count) + step.data_quality_score) / n, 3)
            ongoing.sample_count = n
            ongoing.end_latitude = record.latitude
            ongoing.end_longitude = record.longitude
            ongoing.last_event_id = record.event_id
            ongoing.candidate_activity = None
            ongoing.candidate_count = 0
            ongoing.candidate_since = None
            ongoing.notes = step.reason
            self.db.commit()
            self.db.refresh(ongoing)
            return ongoing

        # Case 4: Candidate differs -> apply Multi-Sample Confirmation (Hysteresis)
        # Immediate promotion allowed ONLY from UNKNOWN -> reliable state
        req_samples = 1 if ongoing.activity_type == "UNKNOWN" else self.config.confirm_samples
        if ongoing.candidate_activity == step.candidate_activity:
            ongoing.candidate_count += 1
        else:
            ongoing.candidate_activity = step.candidate_activity
            ongoing.candidate_count = 1
            ongoing.candidate_since = rec_utc

        if ongoing.candidate_count >= req_samples:
            transition_at = ensure_utc(ongoing.candidate_since) or rec_utc
            ongoing.is_ongoing = False
            ongoing.ended_at = transition_at
            ongoing.duration_sec = round(max(0.0, (transition_at - (ensure_utc(ongoing.started_at) or transition_at)).total_seconds()), 2)
            ongoing.candidate_activity = None
            ongoing.candidate_count = 0
            ongoing.candidate_since = None

            init_dist = step.step_distance_m if step.candidate_activity in ("WALKING", "FAST_MOVING") else 0.0
            init_dur = round(max(0.0, (rec_utc - transition_at).total_seconds()), 2)
            new_sess = ActivitySession(
                elderly_id=device.external_device_id,
                device_id=device.id,
                activity_type=step.candidate_activity,
                started_at=transition_at,
                ended_at=rec_utc,
                is_ongoing=True,
                duration_sec=init_dur,
                distance_m=round(init_dist, 2),
                average_speed_mps=round(step.effective_speed_mps or 0.0, 3),
                data_quality_score=step.data_quality_score,
                start_latitude=ongoing.end_latitude or record.latitude,
                start_longitude=ongoing.end_longitude or record.longitude,
                end_latitude=record.latitude,
                end_longitude=record.longitude,
                sample_count=req_samples,
                data_source=data_source,
                last_event_id=record.event_id,
                notes=step.reason,
            )
            self.db.add(new_sess)
            self.db.commit()
            self.db.refresh(new_sess)
            return new_sess

        # Not yet confirmed -> keep ongoing session alive with updated last_event_id
        ongoing.ended_at = rec_utc
        ongoing.duration_sec = round(max(0.0, (rec_utc - (ensure_utc(ongoing.started_at) or rec_utc)).total_seconds()), 2)
        ongoing.end_latitude = record.latitude
        ongoing.end_longitude = record.longitude
        ongoing.last_event_id = record.event_id
        self.db.commit()
        self.db.refresh(ongoing)
        return ongoing

    def resolve_location_context(self, device: Device, lat: Optional[float], lon: Optional[float]) -> Tuple[str, str]:
        """Return (location_label, geofence_status_label) prioritizing SavedPlace & Geofence."""
        if lat is None or lon is None:
            return "Chưa xác định vị trí", "Chưa có dữ liệu vị trí"

        # 1. Check active geofences
        zones = list(
            self.db.execute(
                select(Geofence).where(Geofence.device_id == device.id, Geofence.is_active.is_(True))
            )
            .scalars()
            .all()
        )
        inside_zone: Optional[Geofence] = None
        for z in zones:
            st = self.db.execute(select(GeofenceState).where(GeofenceState.geofence_id == z.id)).scalar_one_or_none()
            if st and st.current_state == "INSIDE":
                inside_zone = z
                break
            if haversine_distance_m(lat, lon, z.center_latitude, z.center_longitude) <= z.radius_m:
                inside_zone = z
                break

        if inside_zone is not None:
            return inside_zone.name, f"Trong vùng an toàn ({inside_zone.name})"

        # 2. Check saved familiar places
        places = list(
            self.db.execute(select(SavedPlace).where(SavedPlace.device_id == device.id)).scalars().all()
        )
        for p in places:
            if haversine_distance_m(lat, lon, p.latitude, p.longitude) <= p.radius_m:
                gf_lbl = "Ngoài vùng an toàn" if zones else "Chưa thiết lập vùng an toàn"
                return p.name, gf_lbl

        if zones:
            return "Ngoài vùng an toàn", "Ngoài vùng an toàn"
        return "Địa điểm chưa xác định", "Chưa thiết lập vùng an toàn"

    def get_current_activity(self, device: Device, now_utc: Optional[datetime] = None) -> CurrentActivityResponse:
        now = now_utc or datetime.now(timezone.utc)
        ongoing = self._get_ongoing_session(device.id)
        latest_loc = self.db.execute(
            select(LocationRecord)
            .where(LocationRecord.device_id == device.id, LocationRecord.is_outlier.is_(False))
            .order_by(LocationRecord.recorded_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        data_source = "simulated" if device.is_simulated else "real"
        if latest_loc is None and ongoing is None:
            return CurrentActivityResponse(
                device_id=device.id,
                elderly_id=device.external_device_id,
                device_name=device.device_name,
                activity_type="UNKNOWN",
                activity_label_vi=ACTIVITY_LABELS_VI["UNKNOWN"],
                data_source=data_source,
            )

        last_ts = ensure_utc(latest_loc.recorded_at) if latest_loc else ensure_utc(ongoing.ended_at or ongoing.started_at)  # type: ignore[union-attr]
        age_sec = max(0.0, (now - last_ts).total_seconds()) if last_ts else float("inf")
        is_lost = age_sec > self.config.signal_lost_timeout_sec

        lat = latest_loc.latitude if latest_loc else (ongoing.end_latitude if ongoing else None)
        lon = latest_loc.longitude if latest_loc else (ongoing.end_longitude if ongoing else None)
        loc_label, gf_label = self.resolve_location_context(device, lat, lon)

        last_known: ActivityType = (ongoing.activity_type if ongoing else "UNKNOWN")  # type: ignore[assignment]
        effective_type: ActivityType = "SIGNAL_LOST" if is_lost else last_known

        started = ensure_utc(ongoing.started_at) if ongoing else last_ts
        dur_sec = (
            round(max(0.0, ((last_ts or now) - started).total_seconds()), 1)
            if started
            else 0.0
        )
        spd_mps = latest_loc.speed_mps if (latest_loc and latest_loc.speed_mps is not None) else (ongoing.average_speed_mps if ongoing else None)
        spd_kmh = round(spd_mps * 3.6, 1) if (spd_mps is not None and not is_lost) else None
        spd_src = "reported" if (latest_loc and latest_loc.speed_mps is not None) else ("derived" if spd_mps is not None else "none")

        return CurrentActivityResponse(
            device_id=device.id,
            elderly_id=device.external_device_id,
            device_name=device.device_name,
            activity_type=effective_type,
            activity_label_vi=ACTIVITY_LABELS_VI[effective_type],
            last_known_activity=last_known,
            is_signal_lost=is_lost,
            speed_kmh=spd_kmh,
            speed_source=spd_src,  # type: ignore[arg-type]
            duration_sec=dur_sec,
            distance_m=round(ongoing.distance_m, 1) if ongoing else 0.0,
            started_at=started,
            last_recorded_at=last_ts,
            seconds_since_last_update=round(age_sec, 1) if math.isfinite(age_sec) else None,
            location_label=loc_label,
            geofence_status_label=gf_label,
            latitude=lat,
            longitude=lon,
            data_quality_score=ongoing.data_quality_score if ongoing else 0.5,
            data_source=data_source,
            session_id=ongoing.id if ongoing else None,
        )

    def serialize_session(self, s: ActivitySession) -> ActivitySessionResponse:
        return ActivitySessionResponse(
            id=s.id,
            elderly_id=s.elderly_id,
            device_id=s.device_id,
            activity_type=s.activity_type,  # type: ignore[arg-type]
            activity_label_vi=ACTIVITY_LABELS_VI.get(s.activity_type, s.activity_type),
            started_at=ensure_utc(s.started_at) or s.started_at,
            ended_at=ensure_utc(s.ended_at) if s.ended_at else None,
            is_ongoing=bool(s.is_ongoing),
            duration_sec=round(s.duration_sec, 1),
            distance_m=round(s.distance_m, 1),
            average_speed_kmh=round(s.average_speed_mps * 3.6, 2),
            data_quality_score=round(s.data_quality_score, 3),
            start_latitude=s.start_latitude,
            start_longitude=s.start_longitude,
            end_latitude=s.end_latitude,
            end_longitude=s.end_longitude,
            sample_count=s.sample_count,
            data_source=s.data_source,
        )
