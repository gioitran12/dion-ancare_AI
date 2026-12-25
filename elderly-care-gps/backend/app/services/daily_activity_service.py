"""
Phase 6.3 – Daily & Weekly Activity Monitoring + Activity Timeline + Scenario Ground-Truth Evaluator.

Key guarantees:
- Exact Vietnam Timezone (UTC+7) day boundaries with cross-midnight session clipping.
- Multi-device `elderly_id` interval merging so overlapping devices NEVER double-count durations.
- Strictly separates Motion Distribution (walking / fast_moving / stationary / unknown / signal_lost)
  from Location Distribution (at_home / outside_home / unknown).
- NEVER counts signal-loss gaps as stationary time, at-home time, or straight-line distance.
- Includes quantitative Ground-Truth Activity Evaluator (Accuracy, Precision, Recall, Macro F1,
  Confusion Matrix, transition latency, stay-point duration/position error) for Scenario Builder.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import math
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ActivitySession,
    Device,
    Geofence,
    GeofenceEvent,
    LocationRecord,
    SavedPlace,
    ScenarioRun,
    StayPoint,
)
from app.schemas.activity import (
    ActivityClassMetrics,
    ActivityConfigSchema,
    ActivityGroundTruthEvalResponse,
    ActivityType,
    DailyActivitySummaryResponse,
    LocationDistribution,
    MotionDistribution,
    StayPointResponse,
    TimelineEntryResponse,
    WeeklyActivitySummaryResponse,
    WeeklyDayMetric,
)
from app.schemas.scenario import GroundTruthPoint, SimulatedGpsPoint
from app.services.activity_recognition_service import (
    ACTIVITY_LABELS_VI,
    ActivityPointInput,
    ActivitySessionService,
    classify_window_causal,
)
from app.services.gps_processing_service import ReferencePoint, assess_gps_point
from app.services.stay_point_service import StayPointService, detect_stay_clusters
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

VN_TZ = timezone(timedelta(hours=7))
WEEKDAYS_VI = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]


def vn_day_bounds_utc(target_date: date) -> Tuple[datetime, datetime]:
    """Return [start_utc, end_utc) for a Vietnam calendar date (UTC+7)."""
    start_vn = datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0, tzinfo=VN_TZ)
    end_vn = start_vn + timedelta(days=1)
    return start_vn.astimezone(timezone.utc), end_vn.astimezone(timezone.utc)


def _merge_intervals(intervals: List[Tuple[float, float]]) -> float:
    """Merge overlapping [start_ts, end_ts] intervals and return total non-overlapping seconds."""
    valid = sorted((a, b) for a, b in intervals if b > a)
    if not valid:
        return 0.0
    total = 0.0
    cur_s, cur_e = valid[0]
    for s, e in valid[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    return round(total, 1)


def _format_min_vi(sec: float) -> str:
    mins = max(1, int(round(sec / 60.0)))
    h, m = divmod(mins, 60)
    if h > 0 and m > 0:
        return f"{h} giờ {m} phút"
    if h > 0:
        return f"{h} giờ"
    return f"{m} phút"


class DailyActivityService:
    def __init__(self, db: Session, config: Optional[ActivityConfigSchema] = None):
        self.db = db
        self.config = config or ActivityConfigSchema()
        self.act_svc = ActivitySessionService(db, self.config)
        self.stay_svc = StayPointService(db, self.config)

    def _related_device_ids(self, device: Device, include_elderly_devices: bool = False) -> Tuple[List[str], bool]:
        """If include_elderly_devices and device has elderly_id, gather all same-type devices for deduplication."""
        if not include_elderly_devices or not device.external_device_id:
            return [device.id], False
        siblings = list(
            self.db.execute(
                select(Device.id).where(
                    Device.external_device_id == device.external_device_id,
                    Device.is_simulated.is_(bool(device.is_simulated)),
                )
            )
            .scalars()
            .all()
        )
        return (siblings if siblings else [device.id]), len(siblings) > 1

    def _compute_day_sessions_from_locations(
        self,
        device: Device,
        start_utc: datetime,
        end_utc: datetime,
    ) -> List[ActivitySession]:
        """
        Fetch persisted ActivitySessions overlapping [start_utc, end_utc].
        If historical LocationRecords exist for this day (e.g. legacy real iPhone trips recorded before Phase 6)
        without corresponding ActivitySessions, synthesize transient sessions on-the-fly without mutating DB!
        """
        persisted = list(
            self.db.execute(
                select(ActivitySession)
                .where(
                    ActivitySession.device_id == device.id,
                    ActivitySession.started_at < end_utc,
                )
                .order_by(ActivitySession.started_at.asc())
            )
            .scalars()
            .all()
        )
        overlapping = [
            s for s in persisted
            if (ensure_utc(s.ended_at) or datetime.now(timezone.utc)) > start_utc
        ]
        if overlapping:
            return overlapping

        # Fallback read-only reconstruction for historical records recorded before Phase 6
        locs = list(
            self.db.execute(
                select(LocationRecord)
                .where(
                    LocationRecord.device_id == device.id,
                    LocationRecord.is_outlier.is_(False),
                    LocationRecord.recorded_at >= start_utc,
                    LocationRecord.recorded_at < end_utc,
                )
                .order_by(LocationRecord.recorded_at.asc())
            )
            .scalars()
            .all()
        )
        if not locs:
            return []

        return self._reconstruct_transient_sessions(device, locs)

    def _reconstruct_transient_sessions(
        self,
        device: Device,
        locs: List[LocationRecord],
    ) -> List[ActivitySession]:
        """Pure in-memory session builder over chronological LocationRecords (zero DB writes)."""
        window: List[ActivityPointInput] = []
        sessions: List[ActivitySession] = []
        cur_type: ActivityType = "UNKNOWN"
        cur_sess: Optional[ActivitySession] = None
        cand_type: Optional[ActivityType] = None
        cand_count = 0
        cand_since: Optional[datetime] = None
        data_source = "simulated" if device.is_simulated else "real"

        for r in locs:
            ts = ensure_utc(r.recorded_at) or r.recorded_at
            pt = ActivityPointInput(
                event_id=r.event_id,
                timestamp=ts,
                latitude=r.latitude,
                longitude=r.longitude,
                accuracy_m=r.accuracy_m,
                speed_mps=r.speed_mps,
                heading_deg=r.heading_deg,
                is_outlier=bool(r.is_outlier),
            )
            window.append(pt)
            if len(window) > self.config.window_size:
                window.pop(0)

            step = classify_window_causal(window, cur_type, self.config)
            if cur_sess is None:
                cur_type = step.candidate_activity
                cur_sess = ActivitySession(
                    id=f"hist-{r.id[:8]}",
                    elderly_id=device.external_device_id,
                    device_id=device.id,
                    activity_type=cur_type,
                    started_at=ts,
                    ended_at=ts,
                    is_ongoing=False,
                    duration_sec=0.0,
                    distance_m=0.0,
                    average_speed_mps=step.effective_speed_mps or 0.0,
                    data_quality_score=step.data_quality_score,
                    start_latitude=r.latitude,
                    start_longitude=r.longitude,
                    end_latitude=r.latitude,
                    end_longitude=r.longitude,
                    sample_count=1,
                    data_source=data_source,
                )
                sessions.append(cur_sess)
                continue

            last_end = ensure_utc(cur_sess.ended_at or cur_sess.started_at) or ts
            gap_s = (ts - last_end).total_seconds()
            if gap_s > self.config.signal_lost_timeout_sec:
                sessions.append(
                    ActivitySession(
                        id=f"gap-{r.id[:8]}",
                        elderly_id=device.external_device_id,
                        device_id=device.id,
                        activity_type="SIGNAL_LOST",
                        started_at=last_end,
                        ended_at=ts,
                        is_ongoing=False,
                        duration_sec=round(gap_s, 1),
                        distance_m=0.0,
                        average_speed_mps=0.0,
                        data_quality_score=0.0,
                        start_latitude=cur_sess.end_latitude,
                        start_longitude=cur_sess.end_longitude,
                        end_latitude=r.latitude,
                        end_longitude=r.longitude,
                        sample_count=0,
                        data_source=data_source,
                    )
                )
                cur_type = step.candidate_activity
                cur_sess = ActivitySession(
                    id=f"hist-{r.id[:8]}",
                    elderly_id=device.external_device_id,
                    device_id=device.id,
                    activity_type=cur_type,
                    started_at=ts,
                    ended_at=ts,
                    is_ongoing=False,
                    duration_sec=0.0,
                    distance_m=0.0,
                    average_speed_mps=step.effective_speed_mps or 0.0,
                    data_quality_score=step.data_quality_score,
                    start_latitude=r.latitude,
                    start_longitude=r.longitude,
                    end_latitude=r.latitude,
                    end_longitude=r.longitude,
                    sample_count=1,
                    data_source=data_source,
                )
                sessions.append(cur_sess)
                cand_type = None
                cand_count = 0
                continue

            if step.candidate_activity == cur_type:
                cur_sess.ended_at = ts
                cur_sess.duration_sec = round(max(0.0, (ts - (ensure_utc(cur_sess.started_at) or ts)).total_seconds()), 1)
                if cur_type in ("WALKING", "FAST_MOVING"):
                    cur_sess.distance_m = round(cur_sess.distance_m + step.step_distance_m, 1)
                cur_sess.average_speed_mps = (
                    round(cur_sess.distance_m / cur_sess.duration_sec, 3)
                    if cur_sess.duration_sec > 0.5 and cur_type in ("WALKING", "FAST_MOVING")
                    else 0.0
                )
                cur_sess.end_latitude = r.latitude
                cur_sess.end_longitude = r.longitude
                cur_sess.sample_count += 1
                cand_type = None
                cand_count = 0
            else:
                req_n = 1 if cur_type == "UNKNOWN" else self.config.confirm_samples
                if cand_type == step.candidate_activity:
                    cand_count += 1
                else:
                    cand_type = step.candidate_activity
                    cand_count = 1
                    cand_since = ts

                if cand_count >= req_n:
                    tr = cand_since or ts
                    cur_sess.ended_at = tr
                    cur_sess.duration_sec = round(max(0.0, (tr - (ensure_utc(cur_sess.started_at) or tr)).total_seconds()), 1)
                    cur_type = step.candidate_activity
                    cur_sess = ActivitySession(
                        id=f"hist-{r.id[:8]}",
                        elderly_id=device.external_device_id,
                        device_id=device.id,
                        activity_type=cur_type,
                        started_at=tr,
                        ended_at=ts,
                        is_ongoing=False,
                        duration_sec=round(max(0.0, (ts - tr).total_seconds()), 1),
                        distance_m=round(step.step_distance_m if cur_type in ("WALKING", "FAST_MOVING") else 0.0, 1),
                        average_speed_mps=round(step.effective_speed_mps or 0.0, 3),
                        data_quality_score=step.data_quality_score,
                        start_latitude=cur_sess.end_latitude or r.latitude,
                        start_longitude=cur_sess.end_longitude or r.longitude,
                        end_latitude=r.latitude,
                        end_longitude=r.longitude,
                        sample_count=req_n,
                        data_source=data_source,
                    )
                    sessions.append(cur_sess)
                    cand_type = None
                    cand_count = 0
                else:
                    cur_sess.ended_at = ts
                    cur_sess.duration_sec = round(max(0.0, (ts - (ensure_utc(cur_sess.started_at) or ts)).total_seconds()), 1)

        return sessions

    def get_daily_summary(
        self,
        device: Device,
        target_date: date,
        include_elderly_devices: bool = False,
        now_utc: Optional[datetime] = None,
    ) -> DailyActivitySummaryResponse:
        now = now_utc or datetime.now(timezone.utc)
        start_utc, end_utc = vn_day_bounds_utc(target_date)
        cap_end = min(end_utc, now) if end_utc > now and start_utc <= now else end_utc

        dev_ids, is_dedup = self._related_device_ids(device, include_elderly_devices)
        devices_map = {
            d.id: d
            for d in self.db.execute(select(Device).where(Device.id.in_(dev_ids))).scalars().all()
        }

        # 1. Sync & collect Stay Points
        all_stays: List[StayPoint] = []
        for did in dev_ids:
            d_obj = devices_map.get(did)
            if d_obj:
                all_stays.extend(self.stay_svc.sync_stay_points_for_range(d_obj, start_utc, end_utc, now_utc=now))
        all_stays.sort(key=lambda s: ensure_utc(s.arrival_time) or s.arrival_time)
        stay_resps = [self.stay_svc.serialize_stay_point(s) for s in all_stays]

        # 2. Collect Activity Sessions & clip strictly to [start_utc, end_utc) (VN midnight safe!)
        motion_intervals: Dict[str, List[Tuple[float, float]]] = defaultdict(list)
        all_clipped_sessions: List[Tuple[ActivitySession, datetime, datetime, float]] = []
        total_distance_m = 0.0

        for did in dev_ids:
            d_obj = devices_map.get(did)
            if not d_obj:
                continue
            sessions = self._compute_day_sessions_from_locations(d_obj, start_utc, end_utc)
            for s in sessions:
                s_start = ensure_utc(s.started_at) or start_utc
                s_end = ensure_utc(s.ended_at) if s.ended_at else cap_end
                if s.is_ongoing and s_end < cap_end:
                    # Only extend ongoing up to min(cap_end, last_valid + timeout) so missing GPS is never counted
                    s_end = min(cap_end, s_end + timedelta(seconds=self.config.signal_lost_timeout_sec))
                cs = max(s_start, start_utc)
                ce = min(s_end, end_utc)
                if ce <= cs:
                    continue
                clipped_dur = (ce - cs).total_seconds()
                motion_intervals[s.activity_type].append((cs.timestamp(), ce.timestamp()))
                all_clipped_sessions.append((s, cs, ce, clipped_dur))
                # Proportionally scale session distance when clipped across midnight
                if s.activity_type in ("WALKING", "FAST_MOVING") and s.distance_m > 0:
                    full_dur = max(1.0, (s_end - s_start).total_seconds())
                    ratio = min(1.0, clipped_dur / full_dur)
                    total_distance_m += s.distance_m * ratio

        motion_dist = MotionDistribution(
            walking_sec=_merge_intervals(motion_intervals["WALKING"]),
            fast_moving_sec=_merge_intervals(motion_intervals["FAST_MOVING"]),
            stationary_sec=_merge_intervals(motion_intervals["STATIONARY"]),
            unknown_sec=_merge_intervals(motion_intervals["UNKNOWN"]),
            signal_lost_sec=_merge_intervals(motion_intervals["SIGNAL_LOST"]),
        )

        # 2b. Unified observed distance over the day's chronological non-outlier records
        # (shared with Route History `LocationService.compute_observed_distance_m` so
        # `/history` and `/map` Daily Report are 100% consistent and NEVER add straight-line
        # distance across signal-loss gaps!)
        from app.services.location_service import LocationService

        day_locs = list(
            self.db.execute(
                select(LocationRecord)
                .where(
                    LocationRecord.device_id.in_(dev_ids),
                    LocationRecord.recorded_at >= start_utc,
                    LocationRecord.recorded_at < end_utc,
                )
                .order_by(LocationRecord.recorded_at.asc())
            )
            .scalars()
            .all()
        )
        if day_locs:
            total_distance_m, _seg_cnt = LocationService.compute_observed_distance_m(day_locs)
        else:
            total_distance_m = 0.0

        # 3. Compute Location Distribution (at_home vs outside_home vs unknown) & Home Exits/Returns
        # Supports primary HOME Geofence OR fallback SavedPlace(category="HOME").
        # Uses hysteresis + accuracy guard + signal-loss gap guard (NEVER counts GPS loss or jitter as an exit;
        # NEVER emits real alerts during historical/batch recomputation).
        home_gf = self.db.execute(
            select(Geofence)
            .where(Geofence.device_id.in_(dev_ids), Geofence.is_active.is_(True))
            .order_by(Geofence.is_primary_home.desc())
            .limit(1)
        ).scalar_one_or_none()
        if home_gf and not (home_gf.is_primary_home or home_gf.category == "HOME"):
            home_gf = None

        home_anchor: Optional[Tuple[float, float, float, float, float, int, int]] = None
        if home_gf is not None:
            eff_entry_buf = (
                float(home_gf.entry_buffer_m)
                if home_gf.entry_buffer_m is not None
                else max(5.0, min(25.0, home_gf.radius_m * 0.1))
            )
            eff_exit_buf = (
                float(home_gf.exit_buffer_m)
                if home_gf.exit_buffer_m is not None
                else max(10.0, min(30.0, home_gf.radius_m * 0.15))
            )
            home_anchor = (
                home_gf.center_latitude,
                home_gf.center_longitude,
                home_gf.radius_m,
                eff_entry_buf,
                eff_exit_buf,
                max(1, int(home_gf.enter_confirm_samples or 2)),
                max(1, int(home_gf.exit_confirm_samples or 2)),
            )
        else:
            saved_home = self.db.execute(
                select(SavedPlace)
                .where(
                    SavedPlace.device_id.in_(dev_ids),
                    SavedPlace.location_type == "HOME",
                )
                .limit(1)
            ).scalar_one_or_none()
            if saved_home is not None:
                r_m = float(saved_home.radius_m or 80.0)
                home_anchor = (
                    saved_home.latitude,
                    saved_home.longitude,
                    r_m,
                    max(5.0, min(20.0, r_m * 0.1)),
                    max(10.0, min(25.0, r_m * 0.15)),
                    2,
                    2,
                )

        loc_intervals: Dict[str, List[Tuple[float, float]]] = defaultdict(list)
        inferred_home_exits = 0
        inferred_home_returns = 0

        if home_anchor is not None and day_locs:
            h_lat, h_lon, h_rad, h_entry_buf, h_exit_buf, enter_n, exit_n = home_anchor
            valid_locs = [r for r in day_locs if not r.is_outlier]

            # State machine with hysteresis for home_exits / home_returns
            confirmed_state: Optional[str] = None  # "INSIDE" | "OUTSIDE"
            cand_state: Optional[str] = None
            cand_streak = 0
            prev_valid_ts: Optional[datetime] = None

            for idx, rec in enumerate(valid_locs):
                ts = ensure_utc(rec.recorded_at) or start_utc
                eff_acc = rec.accuracy_m if rec.accuracy_m is not None else 15.0
                d_home = haversine_distance_m(rec.latitude, rec.longitude, h_lat, h_lon)

                # Location distribution interval accumulation (skip signal-loss gaps!)
                if idx > 0:
                    prev_rec = valid_locs[idx - 1]
                    t1 = ensure_utc(prev_rec.recorded_at) or start_utc
                    dt = (ts - t1).total_seconds()
                    if 0 < dt <= self.config.signal_lost_timeout_sec:
                        if eff_acc > self.config.max_accuracy_m:
                            loc_intervals["UNKNOWN"].append((t1.timestamp(), ts.timestamp()))
                        elif d_home <= h_rad:
                            loc_intervals["AT_HOME"].append((t1.timestamp(), ts.timestamp()))
                        else:
                            loc_intervals["OUTSIDE_HOME"].append((t1.timestamp(), ts.timestamp()))

                # Reset pending hysteresis streak across signal-loss gaps so GPS loss is NEVER mistaken for exit
                if prev_valid_ts is not None and (ts - prev_valid_ts).total_seconds() > self.config.signal_lost_timeout_sec:
                    cand_state = None
                    cand_streak = 0
                prev_valid_ts = ts

                # Ignore low-accuracy samples for state transitions (UNKNOWN, never flips INSIDE/OUTSIDE)
                if eff_acc > self.config.max_accuracy_m:
                    continue

                # Determine raw candidate zone with boundary hysteresis + accuracy margin
                if d_home <= max(10.0, h_rad - h_entry_buf) or (confirmed_state is None and d_home <= h_rad):
                    sample_state: Optional[str] = "INSIDE"
                elif d_home >= h_rad + h_exit_buf and (d_home - eff_acc * 0.5) > h_rad:
                    sample_state = "OUTSIDE"
                else:
                    # Inside boundary hysteresis band — hold current confirmed state (anti-jitter!)
                    sample_state = None

                if sample_state is None:
                    cand_state = None
                    cand_streak = 0
                    continue

                if confirmed_state is None:
                    confirmed_state = sample_state
                    cand_state = None
                    cand_streak = 0
                elif sample_state == confirmed_state:
                    cand_state = None
                    cand_streak = 0
                else:
                    if cand_state == sample_state:
                        cand_streak += 1
                    else:
                        cand_state = sample_state
                        cand_streak = 1
                    req = exit_n if sample_state == "OUTSIDE" else enter_n
                    if cand_streak >= req:
                        if confirmed_state == "INSIDE" and sample_state == "OUTSIDE":
                            inferred_home_exits += 1
                        elif confirmed_state == "OUTSIDE" and sample_state == "INSIDE":
                            inferred_home_returns += 1
                        confirmed_state = sample_state
                        cand_state = None
                        cand_streak = 0

        loc_dist = LocationDistribution(
            at_home_sec=_merge_intervals(loc_intervals["AT_HOME"]),
            outside_home_sec=_merge_intervals(loc_intervals["OUTSIDE_HOME"]),
            unknown_sec=_merge_intervals(loc_intervals["UNKNOWN"]),
        )

        # 4. Combine realtime GeofenceEvent counts with hysteresis-verified historical counts
        event_home_exits = 0
        event_home_returns = 0
        if home_gf is not None:
            event_home_exits = len(
                self.db.execute(
                    select(GeofenceEvent.id).where(
                        GeofenceEvent.geofence_id == home_gf.id,
                        GeofenceEvent.event_type == "GEOFENCE_EXIT",
                        GeofenceEvent.recorded_at >= start_utc,
                        GeofenceEvent.recorded_at < end_utc,
                    )
                )
                .scalars()
                .all()
            )
            event_home_returns = len(
                self.db.execute(
                    select(GeofenceEvent.id).where(
                        GeofenceEvent.geofence_id == home_gf.id,
                        GeofenceEvent.event_type == "GEOFENCE_ENTER",
                        GeofenceEvent.recorded_at >= start_utc,
                        GeofenceEvent.recorded_at < end_utc,
                    )
                )
                .scalars()
                .all()
            )
        home_exits = max(event_home_exits, inferred_home_exits)
        home_returns = max(event_home_returns, inferred_home_returns)

        # 5. Build clean chronological Activity Timeline (merging Stay Points + Movement + Signal Loss)
        timeline: List[TimelineEntryResponse] = []
        stay_ranges = [
            (ensure_utc(s.arrival_time) or start_utc, ensure_utc(s.departure_time) or cap_end)
            for s in all_stays
        ]

        for sp in stay_resps:
            is_home = sp.location_type == "HOME"
            title = f"Ở nhà ({sp.location_name})" if is_home else (
                f"Dừng tại {sp.location_name}" if sp.location_type != "UNKNOWN" else "Dừng tại địa điểm chưa xác định"
            )
            sub = f"Lưu lại {_format_min_vi(sp.observed_duration_sec)}"
            if sp.signal_gap_sec > 60:
                sub += f" (không tính {_format_min_vi(sp.signal_gap_sec)} mất GPS)"
            timeline.append(
                TimelineEntryResponse(
                    id=f"stay:{sp.id}",
                    entry_type="STAY_POINT",
                    activity_type="STATIONARY",
                    title_vi=title,
                    subtitle_vi=sub,
                    started_at=sp.arrival_time,
                    ended_at=sp.departure_time,
                    is_ongoing=sp.is_ongoing,
                    duration_sec=sp.duration_sec,
                    observed_duration_sec=sp.observed_duration_sec,
                    latitude=sp.latitude,
                    longitude=sp.longitude,
                    location_name=sp.location_name,
                    location_type=sp.location_type,
                    stay_point_id=sp.id,
                    data_quality_score=sp.data_quality_score,
                )
            )

        for s, cs, ce, clipped_dur in all_clipped_sessions:
            if clipped_dur < 10.0:
                continue
            # Avoid duplicating STATIONARY sessions already represented by a StayPoint in the same interval
            if s.activity_type == "STATIONARY":
                overlaps_stay = any(
                    min(ce, se) - max(cs, ss) > timedelta(seconds=clipped_dur * 0.5)
                    for ss, se in stay_ranges
                )
                if overlaps_stay:
                    continue
            if s.activity_type == "SIGNAL_LOST":
                timeline.append(
                    TimelineEntryResponse(
                        id=f"gap:{s.id}",
                        entry_type="SIGNAL_LOST",
                        activity_type="SIGNAL_LOST",
                        title_vi="Không có dữ liệu GPS",
                        subtitle_vi=f"Mất cập nhật trong {_format_min_vi(clipped_dur)}",
                        started_at=cs,
                        ended_at=ce,
                        is_ongoing=False,
                        duration_sec=round(clipped_dur, 1),
                        observed_duration_sec=0.0,
                        latitude=s.start_latitude,
                        longitude=s.start_longitude,
                        data_quality_score=0.0,
                    )
                )
            else:
                lbl = ACTIVITY_LABELS_VI.get(s.activity_type, s.activity_type)
                sub = _format_min_vi(clipped_dur)
                if s.distance_m >= 10:
                    sub += f" · ~{int(round(s.distance_m))} m"
                timeline.append(
                    TimelineEntryResponse(
                        id=f"act:{s.id}",
                        entry_type="ACTIVITY",
                        activity_type=s.activity_type,  # type: ignore[arg-type]
                        title_vi=lbl,
                        subtitle_vi=sub,
                        started_at=cs,
                        ended_at=None if s.is_ongoing else ce,
                        is_ongoing=bool(s.is_ongoing),
                        duration_sec=round(clipped_dur, 1),
                        observed_duration_sec=round(clipped_dur, 1),
                        distance_m=round(s.distance_m, 1),
                        average_speed_kmh=round(s.average_speed_mps * 3.6, 1) if s.average_speed_mps else None,
                        latitude=s.end_latitude or s.start_latitude,
                        longitude=s.end_longitude or s.start_longitude,
                        data_quality_score=round(s.data_quality_score, 3),
                    )
                )

        timeline.sort(key=lambda e: ensure_utc(e.started_at) or start_utc)

        # Reliable tracking ratio = confirmed motion time / total observed+lost span
        reliable_sec = motion_dist.walking_sec + motion_dist.fast_moving_sec + motion_dist.stationary_sec
        total_span_sec = reliable_sec + motion_dist.unknown_sec + motion_dist.signal_lost_sec
        reliable_ratio = round(reliable_sec / total_span_sec, 3) if total_span_sec > 0 else 0.0

        longest_stay = max(stay_resps, key=lambda x: x.observed_duration_sec) if stay_resps else None
        distinct_places = {
            (sp.saved_place_id or sp.geofence_id or f"{round(sp.latitude, 3)},{round(sp.longitude, 3)}")
            for sp in stay_resps
        }

        has_day_data = bool(
            len([r for r in day_locs if not r.is_outlier]) > 0
            or reliable_sec > 0
            or motion_dist.unknown_sec > 0
            or len(stay_resps) > 0
        )

        return DailyActivitySummaryResponse(
            date_vn=target_date.isoformat(),
            device_id=device.id,
            elderly_id=device.external_device_id,
            total_distance_m=round(total_distance_m, 1),
            motion_distribution=motion_dist,
            location_distribution=loc_dist,
            home_exits_count=home_exits,
            home_returns_count=home_returns,
            has_data=has_day_data,
            visited_places_count=len(distinct_places),
            stay_points_count=len(stay_resps),
            longest_stay=longest_stay,
            reliable_tracking_ratio=reliable_ratio,
            timeline=timeline,
            stay_points=stay_resps,
            multi_device_deduplicated=is_dedup,
            data_source="simulated" if device.is_simulated else "real",
        )

    def get_weekly_summary(
        self,
        device: Device,
        end_date: date,
        include_elderly_devices: bool = False,
    ) -> WeeklyActivitySummaryResponse:
        days: List[WeeklyDayMetric] = []
        total_dist = 0.0
        total_walk_min = 0.0
        total_active_min = 0.0
        total_stays = 0
        total_exits = 0
        active_days = 0
        for offset in range(6, -1, -1):
            d = end_date - timedelta(days=offset)
            daily = self.get_daily_summary(device, d, include_elderly_devices=include_elderly_devices)
            walk_m = round(daily.motion_distribution.walking_sec / 60.0, 1)
            fast_m = round(daily.motion_distribution.fast_moving_sec / 60.0, 1)
            if daily.has_data:
                active_days += 1
                total_dist += daily.total_distance_m
                total_walk_min += walk_m
                total_active_min += walk_m + fast_m
                total_stays += daily.stay_points_count
                total_exits += daily.home_exits_count
            days.append(
                WeeklyDayMetric(
                    date_vn=d.isoformat(),
                    weekday_vi=WEEKDAYS_VI[d.weekday()],
                    has_data=daily.has_data,
                    total_distance_m=daily.total_distance_m,
                    walking_min=walk_m,
                    fast_moving_min=fast_m,
                    stationary_min=round(daily.motion_distribution.stationary_sec / 60.0, 1),
                    at_home_min=round(daily.location_distribution.at_home_sec / 60.0, 1),
                    outside_home_min=round(daily.location_distribution.outside_home_sec / 60.0, 1),
                    stay_points_count=daily.stay_points_count,
                    home_exits_count=daily.home_exits_count,
                    reliable_tracking_ratio=daily.reliable_tracking_ratio,
                )
            )
        avg_daily = round(total_dist / active_days, 1) if active_days > 0 else 0.0
        return WeeklyActivitySummaryResponse(
            end_date_vn=end_date.isoformat(),
            device_id=device.id,
            elderly_id=device.external_device_id,
            days=days,
            active_days_count=active_days,
            total_distance_m=round(total_dist, 1),
            total_walking_min=round(total_walk_min, 1),
            total_active_min=round(total_active_min, 1),
            total_stay_points=total_stays,
            total_home_exits=total_exits,
            avg_daily_distance_m=avg_daily,
        )


def evaluate_scenario_run_activity(
    run: ScenarioRun,
    config: Optional[ActivityConfigSchema] = None,
) -> ActivityGroundTruthEvalResponse:
    """
    Phase 6 + Scenario Builder Integration:
    Evaluates ActivityRecognition & StayPointDetection against synthetic Ground Truth from a ScenarioRun.
    Computes Accuracy, Precision, Recall, Macro F1-score, Confusion Matrix, Stationary False-Movement Rate,
    Transition Latency, Stay-Point Duration/Position Error, and Distance Error.
    """
    cfg = config or ActivityConfigSchema()
    gt_list = [GroundTruthPoint(**g) for g in json.loads(run.ground_truth_json or "[]")]
    raw_list = sorted(
        [SimulatedGpsPoint(**p) for p in json.loads(run.simulated_raw_json or "[]")],
        key=lambda x: x.timestamp,
    )
    gt_by_idx = {g.index: g for g in gt_list}

    def gt_label(g: GroundTruthPoint) -> str:
        kmh = g.speed_mps * 3.6
        if g.is_stop or kmh < cfg.stationary_max_kmh:
            return "STATIONARY"
        if kmh <= cfg.walking_max_kmh:
            return "WALKING"
        return "FAST_MOVING"

    # Run causal Activity Recognition with real outlier check + hysteresis on simulated_raw
    labels = ["STATIONARY", "WALKING", "FAST_MOVING"]
    cm: Dict[str, Dict[str, int]] = {t: {p: 0 for p in labels + ["UNKNOWN"]} for t in labels}

    window: List[ActivityPointInput] = []
    prev_ref: Optional[ReferencePoint] = None
    confirmed: ActivityType = "UNKNOWN"
    cand: Optional[ActivityType] = None
    cand_count = 0
    seen_eids = set()

    preds: List[Tuple[datetime, str, str]] = []  # (ts, gt_lbl, pred_lbl)
    valid_sim_pts: List[ActivityPointInput] = []
    est_dist_m = 0.0
    prev_valid_pt: Optional[ActivityPointInput] = None

    for pt in raw_list:
        if pt.event_id in seen_eids:
            continue
        seen_eids.add(pt.event_id)
        ts = ensure_utc(pt.timestamp) or pt.timestamp

        assess = assess_gps_point(
            latitude=pt.latitude,
            longitude=pt.longitude,
            accuracy_m=pt.accuracy_m,
            speed_mps=pt.speed_mps,
            recorded_at=ts,
            prev_point=prev_ref,
        )
        if assess.is_outlier:
            continue
        prev_ref = ReferencePoint(pt.latitude, pt.longitude, pt.accuracy_m, ts)

        inp = ActivityPointInput(
            event_id=pt.event_id,
            timestamp=ts,
            latitude=pt.latitude,
            longitude=pt.longitude,
            accuracy_m=pt.accuracy_m,
            speed_mps=pt.speed_mps,
            heading_deg=pt.heading_deg,
            is_outlier=False,
        )
        valid_sim_pts.append(inp)
        window.append(inp)
        if len(window) > cfg.window_size:
            window.pop(0)

        step = classify_window_causal(window, confirmed, cfg)
        if step.candidate_activity == confirmed:
            cand = None
            cand_count = 0
        else:
            req_n = 1 if confirmed == "UNKNOWN" else cfg.confirm_samples
            if cand == step.candidate_activity:
                cand_count += 1
            else:
                cand = step.candidate_activity
                cand_count = 1
            if cand_count >= req_n:
                confirmed = step.candidate_activity
                cand = None
                cand_count = 0

        if prev_valid_pt is not None and confirmed in ("WALKING", "FAST_MOVING"):
            dt_v = (ts - prev_valid_pt.timestamp).total_seconds()
            if 0 < dt_v <= cfg.signal_lost_timeout_sec:
                est_dist_m += haversine_distance_m(
                    prev_valid_pt.latitude, prev_valid_pt.longitude, pt.latitude, pt.longitude
                )
        prev_valid_pt = inp

        g = gt_by_idx.get(pt.gt_index)
        if g is not None:
            gl = gt_label(g)
            pl = confirmed if confirmed in labels else "UNKNOWN"
            cm[gl][pl] += 1
            preds.append((ts, gl, pl))

    # Point-level Accuracy, Per-Class Precision/Recall/F1, Macro F1
    total_eval = len(preds)
    correct = sum(1 for _, gl, pl in preds if gl == pl)
    acc = round(correct / total_eval, 4) if total_eval > 0 else 0.0
    unknown_count = sum(1 for _, _, pl in preds if pl == "UNKNOWN")
    unknown_rate = round(unknown_count / total_eval, 4) if total_eval > 0 else 0.0

    per_class: List[ActivityClassMetrics] = []
    f1s: List[float] = []
    for lbl in labels:
        tp = cm[lbl][lbl]
        support = sum(cm[lbl].values())
        pred_pos = sum(cm[t][lbl] for t in labels)
        prec = round(tp / pred_pos, 4) if pred_pos > 0 else 0.0
        rec = round(tp / support, 4) if support > 0 else 0.0
        f1 = round((2 * prec * rec) / (prec + rec), 4) if (prec + rec) > 0 else 0.0
        per_class.append(ActivityClassMetrics(label=lbl, precision=prec, recall=rec, f1=f1, support=support))
        if support > 0:
            f1s.append(f1)
    macro_f1 = round(sum(f1s) / len(f1s), 4) if f1s else 0.0

    stat_support = sum(cm["STATIONARY"].values())
    stat_false_move = cm["STATIONARY"]["WALKING"] + cm["STATIONARY"]["FAST_MOVING"]
    stat_false_rate = round(stat_false_move / stat_support, 4) if stat_support > 0 else 0.0

    # Transition latency (seconds between a GT state change and predictor matching the new state)
    latencies: List[float] = []
    for i in range(1, len(preds)):
        if preds[i][1] != preds[i - 1][1]:
            target_lbl = preds[i][1]
            t_change = preds[i][0]
            for j in range(i, len(preds)):
                if preds[j][2] == target_lbl:
                    latencies.append((preds[j][0] - t_change).total_seconds())
                    break
    avg_latency = round(sum(latencies) / len(latencies), 2) if latencies else 0.0

    # Ground-Truth distance vs estimated distance
    gt_dist_m = sum(
        haversine_distance_m(gt_list[i - 1].latitude, gt_list[i - 1].longitude, gt_list[i].latitude, gt_list[i].longitude)
        for i in range(1, len(gt_list))
    )

    # Stay Point evaluation vs Ground Truth stops
    gt_stay_pts = [
        ActivityPointInput(
            event_id=f"gt-{g.index}",
            timestamp=ensure_utc(g.timestamp) or g.timestamp,
            latitude=g.latitude,
            longitude=g.longitude,
            accuracy_m=1.0,
            speed_mps=g.speed_mps,
        )
        for g in gt_list
    ]
    gt_stays = detect_stay_clusters(gt_stay_pts, cfg)
    det_stays = detect_stay_clusters(valid_sim_pts, cfg)

    dur_errs: List[float] = []
    pos_errs: List[float] = []
    for gs in gt_stays:
        if not det_stays:
            continue
        nearest = min(det_stays, key=lambda ds: haversine_distance_m(gs.latitude, gs.longitude, ds.latitude, ds.longitude))
        pos_errs.append(haversine_distance_m(gs.latitude, gs.longitude, nearest.latitude, nearest.longitude))
        dur_errs.append(abs(gs.observed_duration_sec - nearest.observed_duration_sec))

    return ActivityGroundTruthEvalResponse(
        run_id=run.id,
        total_evaluated_points=total_eval,
        point_accuracy=acc,
        macro_f1=macro_f1,
        per_class=per_class,
        confusion_matrix=cm,
        stationary_false_movement_rate=stat_false_rate,
        avg_transition_latency_sec=avg_latency,
        unknown_rate=unknown_rate,
        gt_distance_m=round(gt_dist_m, 1),
        estimated_distance_m=round(est_dist_m, 1),
        distance_error_m=round(abs(est_dist_m - gt_dist_m), 1),
        gt_stay_points_count=len(gt_stays),
        detected_stay_points_count=len(det_stays),
        avg_stay_duration_error_sec=round(sum(dur_errs) / len(dur_errs), 1) if dur_errs else None,
        avg_stay_position_error_m=round(sum(pos_errs) / len(pos_errs), 1) if pos_errs else None,
    )
