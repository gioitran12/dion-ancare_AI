"""
Phase 7.2 – Routine Learning Engine.

Builds and updates a personalized `RoutineProfile` & `RoutinePattern` table for each elderly person
(strictly isolated by `elderly_id` and `is_simulated` flag — simulated data NEVER alters real profiles).

Cold Start states:
- COLLECTING: < min_days_learning (default 7 days)
- LEARNING: min_days_learning <= days < min_days_active (default 7-13 days)
- ACTIVE: >= min_days_active (default 14 days) with sufficient valid visits & GPS completeness
- INSUFFICIENT_DATA: days >= min_days_learning but GPS completeness or data quality is too low
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from typing import Dict, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    ActivitySession,
    Device,
    FamiliarPlace,
    Geofence,
    LocationRecord,
    PlaceVisit,
    RoutinePattern,
    RoutineProfile,
)
from app.schemas.routine import RoutinePatternResponse, RoutineProfileResponse
from app.services.familiar_place_service import (
    FamiliarPlaceService,
    VN_TZ,
    circular_mean_and_std_minutes,
    format_minute_of_day,
    get_or_create_profile_and_settings,
    get_profile_device_ids,
    vn_date_key,
    vn_minute_of_day,
    vn_weekday,
)
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

PROFILE_STATUS_LABELS_VI = {
    "COLLECTING": "Đang thu thập dữ liệu ban đầu",
    "LEARNING": "Đang học thói quen",
    "ACTIVE": "Đã hình thành hồ sơ thói quen",
    "INSUFFICIENT_DATA": "Dữ liệu chưa đủ ổn định",
}

WEEKDAY_LABELS_VI = {
    -1: "Hằng ngày",
    0: "Thứ 2",
    1: "Thứ 3",
    2: "Thứ 4",
    3: "Thứ 5",
    4: "Thứ 6",
    5: "Thứ 7",
    6: "Chủ nhật",
}


class RoutineLearningService:
    def __init__(self, db: Session):
        self.db = db

    def recompute_profile(
        self,
        device: Device,
        lookback_days: int = 30,
        now_utc: Optional[datetime] = None,
    ) -> RoutineProfile:
        now = ensure_utc(now_utc) or datetime.now(timezone.utc)
        start_utc = now - timedelta(days=lookback_days)
        profile, settings = get_or_create_profile_and_settings(self.db, device)
        dev_ids = get_profile_device_ids(self.db, device)

        # 1. Sync Familiar Places & Visits first (Stage 7.1)
        fp_svc = FamiliarPlaceService(self.db)
        places = fp_svc.sync_from_stay_points(device, lookback_days=lookback_days, now_utc=now)
        place_by_id = {p.id: p for p in places}

        # 2. Fetch reliable GPS locations in window [start_utc, now] (BUG-A1: strict <= now prevents future leakage!)
        locs = list(
            self.db.execute(
                select(LocationRecord)
                .where(
                    LocationRecord.device_id.in_(dev_ids),
                    LocationRecord.recorded_at >= start_utc,
                    LocationRecord.recorded_at <= now,
                    LocationRecord.is_outlier.is_(False),
                )
                .order_by(LocationRecord.recorded_at.asc())
            ).scalars().all()
        )
        reliable_locs = [
            l for l in locs if l.accuracy_m is None or l.accuracy_m <= settings.max_accuracy_m
        ]

        # Group reliable locations by VN date
        by_day: Dict[str, List[LocationRecord]] = defaultdict(list)
        for l in reliable_locs:
            by_day[vn_date_key(l.recorded_at)].append(l)

        days_with_data = len(by_day)
        gps_completeness = (len(reliable_locs) / len(locs)) if locs else 0.0

        # Average daily distance (ignoring gaps > 5 min)
        daily_dists: List[float] = []
        for day_pts in by_day.values():
            d_sum = 0.0
            for i in range(1, len(day_pts)):
                dt = (
                    (ensure_utc(day_pts[i].recorded_at) or day_pts[i].recorded_at)
                    - (ensure_utc(day_pts[i - 1].recorded_at) or day_pts[i - 1].recorded_at)
                ).total_seconds()
                if 0 < dt <= 300:
                    d_sum += haversine_distance_m(
                        day_pts[i - 1].latitude,
                        day_pts[i - 1].longitude,
                        day_pts[i].latitude,
                        day_pts[i].longitude,
                    )
            daily_dists.append(d_sum)
        avg_daily_dist = round(sum(daily_dists) / len(daily_dists), 1) if daily_dists else 0.0

        # 3. Analyze Home exit & Home return times from HOME geofence (or HOME familiar place)
        home_gf = self.db.execute(
            select(Geofence)
            .where(
                Geofence.device_id.in_(dev_ids),
                Geofence.is_active.is_(True),
                Geofence.is_primary_home.is_(True),
            )
            .limit(1)
        ).scalar_one_or_none()
        home_lat: Optional[float] = home_gf.center_latitude if home_gf else None
        home_lon: Optional[float] = home_gf.center_longitude if home_gf else None
        home_rad: float = home_gf.radius_m if home_gf else 80.0
        if home_lat is None:
            home_fp = next((p for p in places if p.category == "HOME"), None)
            if home_fp:
                home_lat, home_lon, home_rad = home_fp.center_latitude, home_fp.center_longitude, home_fp.radius_m

        exit_mins: List[int] = []
        return_mins: List[int] = []
        valid_trips = 0
        if home_lat is not None and home_lon is not None:
            for day_pts in by_day.values():
                # BUG-A3 fix: 2-sample hysteresis so 1 noisy GPS jump never creates a fake home exit/return
                confirmed_home: Optional[bool] = None
                consec_out = 0
                consec_in = 0
                first_exit_today: Optional[int] = None
                last_return_today: Optional[int] = None
                for l in day_pts:
                    dist_home = haversine_distance_m(l.latitude, l.longitude, home_lat, home_lon)
                    is_home = dist_home <= home_rad
                    if is_home:
                        consec_in += 1
                        consec_out = 0
                        if confirmed_home is None:
                            confirmed_home = True
                        elif confirmed_home is False and consec_in >= 2:
                            last_return_today = vn_minute_of_day(l.recorded_at)
                            confirmed_home = True
                    else:
                        consec_out += 1
                        consec_in = 0
                        if confirmed_home is None:
                            confirmed_home = False
                        elif confirmed_home is True and consec_out >= 2:
                            valid_trips += 1
                            if first_exit_today is None:
                                first_exit_today = vn_minute_of_day(l.recorded_at)
                            confirmed_home = False
                if first_exit_today is not None:
                    exit_mins.append(first_exit_today)
                if last_return_today is not None:
                    return_mins.append(last_return_today)

        exit_mean, exit_std = circular_mean_and_std_minutes(exit_mins)
        ret_mean, ret_std = circular_mean_and_std_minutes(return_mins)

        # 4. Typical walking hours from Phase 6 ActivitySessions (BUG-A1: strict <= now)
        walk_sessions = list(
            self.db.execute(
                select(ActivitySession).where(
                    ActivitySession.device_id.in_(dev_ids),
                    ActivitySession.activity_type == "WALKING",
                    ActivitySession.started_at >= start_utc,
                    ActivitySession.started_at <= now,
                )
            ).scalars().all()
        )
        hour_counts: Dict[int, int] = defaultdict(int)
        for ws in walk_sessions:
            h = (ensure_utc(ws.started_at) or ws.started_at).astimezone(VN_TZ).hour
            hour_counts[h] += 1
        typical_walk_hours = sorted([h for h, cnt in hour_counts.items() if cnt >= 2])

        # 5. Build RoutinePatterns (both weekday-specific and overall) from PlaceVisits (BUG-A1: strict <= now)
        visits = list(
            self.db.execute(
                select(PlaceVisit)
                .where(
                    PlaceVisit.profile_id == profile.id,
                    PlaceVisit.arrival_time >= start_utc,
                    PlaceVisit.arrival_time <= now,
                )
                .order_by(PlaceVisit.arrival_time.asc())
            ).scalars().all()
        )
        valid_visits_count = len(visits)

        # Replace patterns atomically
        self.db.execute(delete(RoutinePattern).where(RoutinePattern.profile_id == profile.id))

        # Group visits by (place_id, 2-hour slot) across all days and per weekday
        by_place_all: Dict[str, List[PlaceVisit]] = defaultdict(list)
        by_place_day: Dict[tuple, List[PlaceVisit]] = defaultdict(list)
        for v in visits:
            fp = place_by_id.get(v.familiar_place_id)
            if not fp or fp.status == "IGNORED_PLACE":
                continue
            by_place_all[v.familiar_place_id].append(v)
            by_place_day[(v.familiar_place_id, v.weekday)].append(v)

        stabilities: List[float] = []
        for pid, p_visits in by_place_all.items():
            if len(p_visits) < 2:
                continue
            fp = place_by_id[pid]
            arr_mins = [vn_minute_of_day(v.arrival_time) for v in p_visits]
            mean_m, std_m = circular_mean_and_std_minutes(arr_mins)
            if mean_m is None:
                continue
            avg_dur_min = round(sum(v.observed_duration_sec for v in p_visits) / len(p_visits) / 60.0, 1)
            end_m = min(1439, mean_m + max(15, int(round(avg_dur_min))))
            stab = round(max(0.1, min(1.0, 1.0 - ((std_m or 60.0) / 180.0))), 3)
            stabilities.append(stab)
            self.db.add(
                RoutinePattern(
                    profile_id=profile.id,
                    weekday=-1,
                    start_minute=mean_m,
                    end_minute=end_m,
                    pattern_type="AT_HOME" if fp.category == "HOME" else "PLACE_VISIT",
                    familiar_place_id=fp.id,
                    label_vi=f"Ở nhà ({fp.name})" if fp.category == "HOME" else f"Ghé {fp.name}",
                    occurrence_count=len(p_visits),
                    avg_duration_min=avg_dur_min,
                    stability_score=stab,
                )
            )

        for (pid, wd), p_visits in by_place_day.items():
            if len(p_visits) < 2:
                continue
            fp = place_by_id[pid]
            arr_mins = [vn_minute_of_day(v.arrival_time) for v in p_visits]
            mean_m, std_m = circular_mean_and_std_minutes(arr_mins)
            if mean_m is None:
                continue
            avg_dur_min = round(sum(v.observed_duration_sec for v in p_visits) / len(p_visits) / 60.0, 1)
            end_m = min(1439, mean_m + max(15, int(round(avg_dur_min))))
            stab = round(max(0.1, min(1.0, 1.0 - ((std_m or 60.0) / 180.0))), 3)
            self.db.add(
                RoutinePattern(
                    profile_id=profile.id,
                    weekday=wd,
                    start_minute=mean_m,
                    end_minute=end_m,
                    pattern_type="AT_HOME" if fp.category == "HOME" else "PLACE_VISIT",
                    familiar_place_id=fp.id,
                    label_vi=f"Ở nhà ({fp.name})" if fp.category == "HOME" else f"Ghé {fp.name}",
                    occurrence_count=len(p_visits),
                    avg_duration_min=avg_dur_min,
                    stability_score=stab,
                )
            )

        # 6. Cold Start status evaluation
        schedule_stability = round(sum(stabilities) / len(stabilities), 3) if stabilities else 0.0
        if days_with_data < profile.min_days_learning:
            status = "COLLECTING"
        elif gps_completeness < 0.30 or valid_visits_count < 2:
            status = "INSUFFICIENT_DATA"
        elif days_with_data < profile.min_days_active:
            status = "LEARNING"
        elif gps_completeness >= 0.40 and valid_visits_count >= 5:
            status = "ACTIVE"
        else:
            status = "INSUFFICIENT_DATA"

        profile.status = status
        profile.days_with_data = days_with_data
        profile.valid_trips_count = max(valid_trips, len(walk_sessions))
        profile.valid_visits_count = valid_visits_count
        profile.gps_completeness_ratio = round(gps_completeness, 3)
        profile.schedule_stability_score = schedule_stability
        profile.avg_daily_distance_m = avg_daily_dist
        profile.typical_home_exit_min = exit_mean
        profile.typical_home_exit_std_min = exit_std
        profile.typical_home_return_min = ret_mean
        profile.typical_home_return_std_min = ret_std
        profile.typical_walking_hours_json = json.dumps(typical_walk_hours)
        profile.last_learned_at = now

        self.db.commit()
        self.db.refresh(profile)
        return profile

    def serialize_profile(self, profile: RoutineProfile) -> RoutineProfileResponse:
        patterns = list(
            self.db.execute(
                select(RoutinePattern)
                .where(RoutinePattern.profile_id == profile.id)
                .order_by(RoutinePattern.weekday.asc(), RoutinePattern.start_minute.asc())
            ).scalars().all()
        )
        try:
            walk_hours = json.loads(profile.typical_walking_hours_json or "[]")
        except Exception:
            walk_hours = []

        return RoutineProfileResponse(
            id=profile.id,
            profile_key=profile.profile_key,
            elderly_id=profile.elderly_id,
            device_id=profile.device_id,
            is_simulated=bool(profile.is_simulated),
            status=profile.status,  # type: ignore[arg-type]
            status_label_vi=PROFILE_STATUS_LABELS_VI.get(profile.status, profile.status),
            days_with_data=profile.days_with_data,
            valid_trips_count=profile.valid_trips_count,
            valid_visits_count=profile.valid_visits_count,
            gps_completeness_ratio=profile.gps_completeness_ratio,
            schedule_stability_score=profile.schedule_stability_score,
            avg_daily_distance_m=profile.avg_daily_distance_m,
            typical_home_exit_min=profile.typical_home_exit_min,
            typical_home_exit_str=format_minute_of_day(profile.typical_home_exit_min),
            typical_home_exit_std_min=profile.typical_home_exit_std_min,
            typical_home_return_min=profile.typical_home_return_min,
            typical_home_return_str=format_minute_of_day(profile.typical_home_return_min),
            typical_home_return_std_min=profile.typical_home_return_std_min,
            typical_walking_hours=walk_hours,
            min_days_learning=profile.min_days_learning,
            min_days_active=profile.min_days_active,
            stability_window_days=profile.stability_window_days,
            last_learned_at=ensure_utc(profile.last_learned_at) if profile.last_learned_at else None,
            patterns=[
                RoutinePatternResponse(
                    id=pt.id,
                    weekday=pt.weekday,
                    weekday_vi=WEEKDAY_LABELS_VI.get(pt.weekday, f"Thứ {pt.weekday + 2}"),
                    start_minute=pt.start_minute,
                    end_minute=pt.end_minute,
                    time_range_vi=f"{format_minute_of_day(pt.start_minute)}–{format_minute_of_day(pt.end_minute)}",
                    pattern_type=pt.pattern_type,
                    familiar_place_id=pt.familiar_place_id,
                    label_vi=pt.label_vi,
                    occurrence_count=pt.occurrence_count,
                    avg_duration_min=pt.avg_duration_min,
                    stability_score=pt.stability_score,
                )
                for pt in patterns
            ],
        )
