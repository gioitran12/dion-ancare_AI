"""
Phase 7.4 & 7.5 – Routine Deviation Detection & Smart Alert Integration (STRICT OPTION B).

OPTION B CORE POLICY:
1. Arriving at a new place alone -> `NEW_LOCATION_RECORDED` (internal record ONLY, NEVER alerts!).
2. Passing through / moving at a new place -> monitor only, NO alert.
3. Short stay at a new place (< configurable `new_place_long_stay_minutes`, default 60m) -> NO alert.
4. New place + prolonged observed stay (>= threshold, excluding GPS signal-loss gaps!) + reliable GPS
   + ACTIVE routine profile -> `UNUSUAL_LONG_STAY` / `ROUTINE_DEVIATION` alert via Central Alert System.
5. Valid alternative familiar route -> NO alert.
6. Sustained off-corridor route deviation (>= `route_deviation_min_samples` consecutive reliable points
   outside all familiar & alternative routes) -> `FAMILIAR_ROUTE_DEVIATION`.
7. Late return past personal `typical_home_return_min + grace` while confirmed outside HOME -> `UNUSUAL_RETURN_TIME`.
8. Poor GPS accuracy (> `max_accuracy_m`) -> UNKNOWN, NEVER alerts.
9. Signal lost -> NEVER mistaken for stationary/long stay.
10. Offline late-arriving batch records -> NEVER trigger false realtime alerts.
11. Caregiver ignoring/dismissing an alert NEVER auto-confirms a place as familiar!
12. Simulated devices NEVER dispatch real Web Push notifications.
"""
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Alert,
    AnomalyFeedback,
    Device,
    FamiliarPlace,
    Geofence,
    LocationRecord,
    RoutineAlertSetting,
    RoutineAnomaly,
    RoutinePattern,
    RoutineProfile,
    StayPoint,
)
from app.schemas.routine import (
    AnomalyFeedbackRequest,
    RoutineAlertSettingResponse,
    RoutineAlertSettingUpdateRequest,
    RoutineAnomalyResponse,
)
from app.services.alert_service import AlertService
from app.services.familiar_place_service import (
    FamiliarPlaceService,
    format_minute_of_day,
    get_or_create_profile_and_settings,
    get_profile_device_ids,
    vn_date_key,
    vn_minute_of_day,
    vn_weekday,
)
from app.services.familiar_route_service import FamiliarRouteService
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


def _minutes_diff_circular(a: int, b: int) -> int:
    diff = abs((a % 1440) - (b % 1440))
    return min(diff, 1440 - diff)


class RoutineAnomalyService:
    def __init__(self, db: Session):
        self.db = db

    def _in_cooldown(
        self,
        profile_id: str,
        anomaly_type: str,
        now: datetime,
        cooldown_minutes: int,
    ) -> bool:
        cutoff = now - timedelta(minutes=cooldown_minutes)
        recent = self.db.execute(
            select(RoutineAnomaly)
            .where(
                RoutineAnomaly.profile_id == profile_id,
                RoutineAnomaly.anomaly_type == anomaly_type,
                RoutineAnomaly.alert_triggered.is_(True),
                RoutineAnomaly.detected_at >= cutoff,
                RoutineAnomaly.detected_at <= now,
            )
            .limit(1)
        ).scalar_one_or_none()
        return recent is not None

    def _create_or_get_anomaly(
        self,
        *,
        dedup_key: str,
        profile: RoutineProfile,
        device: Device,
        anomaly_type: str,
        severity: str,
        score: int,
        should_alert: bool,
        title_vi: str,
        explanation_vi: str,
        signals: Dict[str, Any],
        latitude: Optional[float],
        longitude: Optional[float],
        accuracy_m: Optional[float],
        detected_at: datetime,
        familiar_place_id: Optional[str] = None,
    ) -> Tuple[RoutineAnomaly, Optional[Alert]]:
        existing = self.db.execute(
            select(RoutineAnomaly).where(RoutineAnomaly.dedup_key == dedup_key)
        ).scalar_one_or_none()
        if existing is not None:
            return existing, None

        created_alert: Optional[Alert] = None
        alert_id: Optional[str] = None
        if should_alert and anomaly_type != "NEW_LOCATION_RECORDED":
            alert_svc = AlertService(self.db)
            al, is_new = alert_svc.create_alert(
                event_id=f"routine:{dedup_key}",
                device=device,
                source_type="ROUTINE_INTELLIGENCE",
                alert_type=anomaly_type,
                severity=severity,
                title=title_vi,
                message=explanation_vi,
                latitude=latitude,
                longitude=longitude,
                accuracy_m=accuracy_m,
                location_recorded_at=detected_at,
                created_by="routine_engine",
            )
            alert_id = al.id
            if is_new:
                created_alert = al

        row = RoutineAnomaly(
            dedup_key=dedup_key,
            profile_id=profile.id,
            elderly_id=device.external_device_id,
            device_id=device.id,
            anomaly_type=anomaly_type,
            severity=severity,
            score=max(0, min(100, int(score))),
            alert_triggered=bool(should_alert and alert_id is not None),
            alert_id=alert_id,
            familiar_place_id=familiar_place_id,
            latitude=latitude,
            longitude=longitude,
            accuracy_m=accuracy_m,
            title_vi=title_vi[:200],
            explanation_vi=explanation_vi,
            signals_json=json.dumps(signals, ensure_ascii=False),
            status="OPEN",
            detected_at=ensure_utc(detected_at) or detected_at,
            is_simulated=bool(device.is_simulated),
        )
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        return row, created_alert

    def evaluate_realtime_location(
        self,
        device: Device,
        record: LocationRecord,
        *,
        now_utc: Optional[datetime] = None,
        is_offline_batch: bool = False,
    ) -> Tuple[List[RoutineAnomaly], List[Alert]]:
        """
        Evaluate a newly received GPS point against the personalized RoutineProfile (STRICT OPTION B).
        Returns (new_anomalies, newly_created_alerts).
        """
        now = ensure_utc(now_utc) or datetime.now(timezone.utc)
        rec_ts = ensure_utc(record.recorded_at) or now
        profile, settings = get_or_create_profile_and_settings(self.db, device)

        # Guard 1: Offline / stale late-arriving records NEVER trigger realtime routine alerts!
        if is_offline_batch or (now - rec_ts).total_seconds() > 600.0:
            return [], []

        # Guard 2: Outlier or poor GPS accuracy -> UNKNOWN, never conclude anomaly!
        if record.is_outlier or (record.accuracy_m is not None and record.accuracy_m > settings.max_accuracy_m):
            return [], []

        dev_ids = get_profile_device_ids(self.db, device)
        fp_svc = FamiliarPlaceService(self.db)
        matched_place, _ = fp_svc.find_matching_place(
            profile.id, record.latitude, record.longitude, record.accuracy_m
        )

        # Find HOME reference for distance calculation
        home_gf = self.db.execute(
            select(Geofence)
            .where(
                Geofence.device_id.in_(dev_ids),
                Geofence.is_active.is_(True),
                Geofence.is_primary_home.is_(True),
            )
            .limit(1)
        ).scalar_one_or_none()
        dist_from_home_m = (
            round(haversine_distance_m(record.latitude, record.longitude, home_gf.center_latitude, home_gf.center_longitude), 1)
            if home_gf
            else None
        )
        is_at_home = bool(home_gf and dist_from_home_m is not None and dist_from_home_m <= home_gf.radius_m)

        new_anomalies: List[RoutineAnomaly] = []
        new_alerts: List[Alert] = []
        day_str = vn_date_key(rec_ts)
        cur_min = vn_minute_of_day(rec_ts)

        # Fetch latest ongoing StayPoint (with observed duration excluding signal gaps!)
        ongoing_stay = self.db.execute(
            select(StayPoint)
            .where(
                StayPoint.device_id == device.id,
                StayPoint.is_ongoing.is_(True),
            )
            .order_by(StayPoint.arrival_time.desc())
            .limit(1)
        ).scalar_one_or_none()

        # Verify ongoing stay is spatially consistent with current point AND not stale/signal-lost
        # BUG-B2 fix: when `is_ongoing=True`, `departure_time` is None so compute expected end from
        # `arrival_time + duration_sec` (not raw `arrival_time`, which wrongly rejected every stay > 5 min!)
        active_stay_obs_min = 0.0
        if ongoing_stay is not None:
            stay_dist = haversine_distance_m(
                record.latitude, record.longitude, ongoing_stay.latitude, ongoing_stay.longitude
            )
            arr_ts = ensure_utc(ongoing_stay.arrival_time) or rec_ts
            last_stay_ts = (
                ensure_utc(ongoing_stay.departure_time)
                if ongoing_stay.departure_time is not None
                else (arr_ts + timedelta(seconds=float(ongoing_stay.duration_sec or 0.0)))
            )
            gap_since_stay = abs((rec_ts - last_stay_ts).total_seconds())
            if stay_dist <= max(70.0, ongoing_stay.radius_m * 1.2) and gap_since_stay <= 300.0:
                active_stay_obs_min = round(ongoing_stay.observed_duration_sec / 60.0, 1)

        # =====================================================================
        # RULE A: NEW PLACE RECORDING & PROLONGED STAY (STRICT OPTION B)
        # =====================================================================
        is_known_or_ignored = (
            matched_place is not None
            and matched_place.status in ("FAMILIAR_PLACE", "CONFIRMED_PLACE", "IGNORED_PLACE")
        )
        if not is_at_home and not is_known_or_ignored and active_stay_obs_min >= 3.0:
            grid_key = f"{round(record.latitude, 3)}_{round(record.longitude, 3)}"
            # 1. Always quietly record NEW_LOCATION_RECORDED (ZERO alert!)
            rec_anom, _ = self._create_or_get_anomaly(
                dedup_key=f"new_loc:{profile.id}:{day_str}:{grid_key}",
                profile=profile,
                device=device,
                anomaly_type="NEW_LOCATION_RECORDED",
                severity="INFO",
                score=25,
                should_alert=False,  # STRICT OPTION B: NEVER alert on new place alone!
                title_vi="Ghi nhận địa điểm mới",
                explanation_vi=(
                    f"Phát hiện điểm dừng mới tại ({record.latitude:.5f}, {record.longitude:.5f}), "
                    f"thời gian dừng hiện tại {active_stay_obs_min:.0f} phút. Hệ thống chỉ ghi nhận và tiếp tục theo dõi."
                ),
                signals={
                    "new_place": True,
                    "observed_stay_min": active_stay_obs_min,
                    "accuracy_m": record.accuracy_m,
                    "dist_from_home_m": dist_from_home_m,
                },
                latitude=record.latitude,
                longitude=record.longitude,
                accuracy_m=record.accuracy_m,
                detected_at=rec_ts,
                familiar_place_id=matched_place.id if matched_place else None,
            )
            new_anomalies.append(rec_anom)

            # 2. Check multi-signal UNUSUAL_LONG_STAY (only when profile is ACTIVE & stay >= threshold!)
            if (
                profile.status == "ACTIVE"
                and active_stay_obs_min >= float(settings.new_place_long_stay_minutes)
            ):
                unusual_hour = False
                if profile.typical_home_exit_min is not None and profile.typical_home_return_min is not None:
                    if cur_min < (profile.typical_home_exit_min - 90) or cur_min > (profile.typical_home_return_min + 60):
                        unusual_hour = True

                # Explainable multi-signal internal score (0..100, NOT danger probability)
                score = 35  # New place
                score += 35  # Exceeded prolonged stay threshold
                if unusual_hour:
                    score += 15
                if dist_from_home_m is not None and dist_from_home_m >= 500.0:
                    score += 10
                if profile.schedule_stability_score >= 0.5:
                    score += 5
                score = min(100, score)

                reasons = [
                    "Địa điểm chưa từng xuất hiện trong danh sách quen thuộc",
                    f"thời gian dừng quan sát được ({active_stay_obs_min:.0f} phút) đã vượt ngưỡng {settings.new_place_long_stay_minutes} phút",
                ]
                if unusual_hour:
                    reasons.append("thời điểm ghé thăm khác đáng kể so với khung giờ sinh hoạt thường ngày")
                if dist_from_home_m is not None and dist_from_home_m >= 500.0:
                    reasons.append(f"cách nhà khoảng {dist_from_home_m:.0f} m")

                can_alert = (
                    settings.alert_unusual_long_stay
                    and score >= settings.min_anomaly_score_to_alert
                    and not self._in_cooldown(profile.id, "UNUSUAL_LONG_STAY", rec_ts, settings.cooldown_minutes)
                )
                anom, al = self._create_or_get_anomaly(
                    dedup_key=f"long_stay:{profile.id}:{day_str}:{grid_key}",
                    profile=profile,
                    device=device,
                    anomaly_type="UNUSUAL_LONG_STAY",
                    severity="WARNING" if score < 85 else "CRITICAL",
                    score=score,
                    should_alert=can_alert,
                    title_vi=f"Dừng lâu bất thường tại địa điểm mới ({active_stay_obs_min:.0f} phút)",
                    explanation_vi="; ".join(reasons).capitalize() + ".",
                    signals={
                        "new_place": True,
                        "observed_stay_min": active_stay_obs_min,
                        "threshold_min": settings.new_place_long_stay_minutes,
                        "unusual_hour": unusual_hour,
                        "dist_from_home_m": dist_from_home_m,
                        "accuracy_m": record.accuracy_m,
                        "profile_status": profile.status,
                    },
                    latitude=record.latitude,
                    longitude=record.longitude,
                    accuracy_m=record.accuracy_m,
                    detected_at=rec_ts,
                    familiar_place_id=matched_place.id if matched_place else None,
                )
                new_anomalies.append(anom)
                if al:
                    new_alerts.append(al)

        # =====================================================================
        # RULE B: SUSTAINED FAMILIAR ROUTE DEVIATION (MULTI-SAMPLE CONFIRMATION)
        # =====================================================================
        if profile.status == "ACTIVE" and not is_at_home and not is_known_or_ignored and active_stay_obs_min < 3.0:
            route_svc = FamiliarRouteService(self.db)
            nearest_r, cur_dist_m = route_svc.min_distance_to_known_routes(
                profile.id, record.latitude, record.longitude
            )
            if nearest_r is not None and cur_dist_m > settings.route_deviation_distance_m:
                # Confirm across the last `route_deviation_min_samples` consecutive reliable points
                recent_pts = list(
                    self.db.execute(
                        select(LocationRecord)
                        .where(
                            LocationRecord.device_id == device.id,
                            LocationRecord.is_outlier.is_(False),
                            LocationRecord.recorded_at <= rec_ts,
                            LocationRecord.recorded_at >= rec_ts - timedelta(minutes=15),
                        )
                        .order_by(LocationRecord.recorded_at.desc())
                        .limit(settings.route_deviation_min_samples)
                    ).scalars().all()
                )
                reliable_recent = [
                    p for p in recent_pts if p.accuracy_m is None or p.accuracy_m <= settings.max_accuracy_m
                ]
                if len(reliable_recent) >= settings.route_deviation_min_samples:
                    dists = [
                        route_svc.min_distance_to_known_routes(profile.id, p.latitude, p.longitude)[1]
                        for p in reliable_recent
                    ]
                    if all(d > settings.route_deviation_distance_m for d in dists):
                        avg_dev = round(sum(dists) / len(dists), 1)
                        score = min(100, 50 + int(min(30, avg_dev / 15.0)) + (10 if (dist_from_home_m or 0) > 400 else 0))
                        can_alert = (
                            settings.alert_route_deviation
                            and score >= settings.min_anomaly_score_to_alert
                            and not self._in_cooldown(profile.id, "FAMILIAR_ROUTE_DEVIATION", rec_ts, settings.cooldown_minutes)
                        )
                        hour_bucket = rec_ts.astimezone(timezone(timedelta(hours=7))).strftime("%Y-%m-%d-%H")
                        anom, al = self._create_or_get_anomaly(
                            dedup_key=f"route_dev:{profile.id}:{hour_bucket}",
                            profile=profile,
                            device=device,
                            anomaly_type="FAMILIAR_ROUTE_DEVIATION",
                            severity="WARNING",
                            score=score,
                            should_alert=can_alert,
                            title_vi="Di chuyển lệch khỏi các tuyến đường quen thuộc",
                            explanation_vi=(
                                f"Ghi nhận {len(reliable_recent)} điểm GPS liên tiếp cách tuyến đường quen thuộc gần nhất "
                                f"trung bình {avg_dev:.0f} m (vượt ngưỡng {settings.route_deviation_distance_m:.0f} m)."
                            ),
                            signals={
                                "avg_deviation_m": avg_dev,
                                "confirmed_samples": len(reliable_recent),
                                "threshold_m": settings.route_deviation_distance_m,
                                "nearest_route_name": nearest_r.name,
                                "accuracy_m": record.accuracy_m,
                            },
                            latitude=record.latitude,
                            longitude=record.longitude,
                            accuracy_m=record.accuracy_m,
                            detected_at=rec_ts,
                        )
                        new_anomalies.append(anom)
                        if al:
                            new_alerts.append(al)

        # =====================================================================
        # RULE C: UNUSUAL RETURN TIME (OUTSIDE HOME PAST PERSONAL SCHEDULE)
        # Uses learned RoutinePatterns (weekday-aware), circular return std,
        # signal-loss hysteresis, and active-incident deduplication.
        # =====================================================================
        if (
            profile.status == "ACTIVE"
            and not is_at_home
            and home_gf is not None
            and profile.typical_home_return_min is not None
        ):
            cur_wd = vn_weekday(rec_ts)
            # 1. Weekday-specific & overall learned PLACE_VISIT patterns
            learned_patterns = list(
                self.db.execute(
                    select(RoutinePattern).where(
                        RoutinePattern.profile_id == profile.id,
                        RoutinePattern.pattern_type == "PLACE_VISIT",
                        RoutinePattern.weekday.in_([cur_wd, -1]),
                    )
                ).scalars().all()
            )
            # If currently at a familiar place inside its learned schedule window -> normal schedule, NOT late!
            in_scheduled_visit = is_known_or_ignored and any(
                (p.start_minute - 20) <= cur_min <= (p.end_minute + 20) for p in learned_patterns
            )
            max_pattern_end = max((p.end_minute for p in learned_patterns), default=profile.typical_home_return_min)
            effective_return_min = max(profile.typical_home_return_min, max_pattern_end)
            # Cap std_grace at 90 min so noisy real-world schedules don't disable late-return detection
            std_grace = min(90, int(round(1.5 * float(profile.typical_home_return_std_min or 0.0))))
            effective_grace = max(int(settings.late_return_grace_minutes), std_grace)
            late_threshold_min = (effective_return_min + effective_grace) % 1440
            # BUG-A5 fix: circular forward delay past late_threshold_min (handles midnight wraparound!)
            overdue_past_threshold = (cur_min - late_threshold_min) % 1440

            if (not in_scheduled_visit) and 0 < overdue_past_threshold < 360:
                # 2. Multi-sample outside-HOME hysteresis + no immediate signal-loss gap (> 120s)
                recent_window = list(
                    self.db.execute(
                        select(LocationRecord)
                        .where(
                            LocationRecord.device_id == device.id,
                            LocationRecord.is_outlier.is_(False),
                            LocationRecord.recorded_at <= rec_ts,
                            LocationRecord.recorded_at >= rec_ts - timedelta(minutes=25),
                        )
                        .order_by(LocationRecord.recorded_at.desc())
                        .limit(40)
                    ).scalars().all()
                )
                reliable_win = [
                    p for p in recent_window if p.accuracy_m is None or p.accuracy_m <= settings.max_accuracy_m
                ]
                has_immediate_gap = (
                    len(reliable_win) >= 2
                    and (
                        (ensure_utc(reliable_win[0].recorded_at) or rec_ts)
                        - (ensure_utc(reliable_win[1].recorded_at) or rec_ts)
                    ).total_seconds()
                    > 120.0
                )
                # Confirm at least 2 recent reliable points are outside HOME
                outside_recent = [
                    p
                    for p in reliable_win[:3]
                    if haversine_distance_m(p.latitude, p.longitude, home_gf.center_latitude, home_gf.center_longitude)
                    > home_gf.radius_m
                ]
                # Check if person was confirmed at HOME < 20 min ago (brand-new short outing -> monitor, don't alert!)
                recent_at_home = any(
                    (
                        (rec_ts - (ensure_utc(p.recorded_at) or rec_ts)).total_seconds() < 1200.0
                        and haversine_distance_m(
                            p.latitude, p.longitude, home_gf.center_latitude, home_gf.center_longitude
                        )
                        <= home_gf.radius_m
                    )
                    for p in reliable_win
                )
                # Suppress secondary duplicate alert if an active route-deviation or long-stay alert fired in last 90m
                recent_primary_alert = (
                    self.db.execute(
                        select(RoutineAnomaly)
                        .where(
                            RoutineAnomaly.profile_id == profile.id,
                            RoutineAnomaly.anomaly_type.in_(["FAMILIAR_ROUTE_DEVIATION", "UNUSUAL_LONG_STAY"]),
                            RoutineAnomaly.alert_triggered.is_(True),
                            RoutineAnomaly.detected_at >= rec_ts - timedelta(minutes=90),
                            RoutineAnomaly.detected_at <= rec_ts,
                        )
                        .limit(1)
                    ).scalar_one_or_none()
                    is not None
                )

                if (
                    len(outside_recent) >= 2
                    and not has_immediate_gap
                    and not recent_at_home
                    and not recent_primary_alert
                ):
                    delay_min = (cur_min - effective_return_min) % 1440
                    score = min(100, 55 + int(min(30, delay_min / 4.0)) + (10 if not is_known_or_ignored else 0))
                    can_alert = (
                        settings.alert_unusual_return
                        and score >= settings.min_anomaly_score_to_alert
                        and not self._in_cooldown(profile.id, "UNUSUAL_RETURN_TIME", rec_ts, settings.cooldown_minutes)
                    )
                    anom, al = self._create_or_get_anomaly(
                        dedup_key=f"late_return:{profile.id}:{day_str}",
                        profile=profile,
                        device=device,
                        anomaly_type="UNUSUAL_RETURN_TIME",
                        severity="WARNING",
                        score=score,
                        should_alert=can_alert,
                        title_vi="Chưa trở về nhà theo khung giờ thường ngày",
                        explanation_vi=(
                            f"Người cao tuổi vẫn đang ở ngoài nhà lúc {format_minute_of_day(cur_min)}, "
                            f"muộn hơn {delay_min} phút so với khung giờ trở về thường lệ ({format_minute_of_day(effective_return_min)})."
                        ),
                        signals={
                            "current_min_vn": cur_min,
                            "typical_return_min_vn": profile.typical_home_return_min,
                            "effective_return_min_vn": effective_return_min,
                            "effective_grace_min": effective_grace,
                            "delay_min": delay_min,
                            "dist_from_home_m": dist_from_home_m,
                            "accuracy_m": record.accuracy_m,
                        },
                        latitude=record.latitude,
                        longitude=record.longitude,
                        accuracy_m=record.accuracy_m,
                        detected_at=rec_ts,
                    )
                    new_anomalies.append(anom)
                    if al:
                        new_alerts.append(al)

        return new_anomalies, new_alerts

    def submit_feedback(
        self,
        anomaly: RoutineAnomaly,
        payload: AnomalyFeedbackRequest,
        user_id: Optional[str] = None,
    ) -> RoutineAnomaly:
        """
        Record caregiver feedback on a RoutineAnomaly.
        STRICT RULE: Dismissing / marking FALSE_ALARM or CONFIRM_NORMAL NEVER auto-confirms a place as familiar!
        Only explicit `MARK_FAMILIAR` updates the linked FamiliarPlace to `CONFIRMED_PLACE`.
        """
        fb = AnomalyFeedback(
            anomaly_id=anomaly.id,
            user_id=user_id,
            action=payload.action,
            note=payload.note,
        )
        self.db.add(fb)

        if payload.action == "CONFIRM_NORMAL":
            anomaly.status = "NORMAL_CONFIRMED"
        elif payload.action == "FALSE_ALARM":
            anomaly.status = "FALSE_ALARM"
        elif payload.action == "KEEP_MONITORING":
            anomaly.status = "MONITORING"
        elif payload.action == "MARK_FAMILIAR":
            anomaly.status = "RESOLVED"
            if anomaly.familiar_place_id:
                fp = self.db.get(FamiliarPlace, anomaly.familiar_place_id)
                if fp is not None:
                    from app.schemas.routine import FamiliarPlaceUpdateRequest
                    FamiliarPlaceService(self.db).update_place(
                        fp,
                        FamiliarPlaceUpdateRequest(
                            name=payload.place_name or fp.name,
                            category=payload.place_category or fp.category,
                            status="CONFIRMED_PLACE",
                        ),
                        user_id=user_id,
                    )
        self.db.commit()
        self.db.refresh(anomaly)
        return anomaly

    def update_settings(
        self,
        settings: RoutineAlertSetting,
        payload: RoutineAlertSettingUpdateRequest,
    ) -> RoutineAlertSetting:
        for field, value in payload.model_dump(exclude_unset=True).items():
            setattr(settings, field, value)
        self.db.commit()
        self.db.refresh(settings)
        return settings

    def serialize_settings(self, s: RoutineAlertSetting) -> RoutineAlertSettingResponse:
        return RoutineAlertSettingResponse(
            profile_id=s.profile_id,
            new_place_long_stay_minutes=s.new_place_long_stay_minutes,
            route_deviation_distance_m=s.route_deviation_distance_m,
            route_deviation_min_samples=s.route_deviation_min_samples,
            late_return_grace_minutes=s.late_return_grace_minutes,
            familiar_min_visits=s.familiar_min_visits,
            familiar_min_days=s.familiar_min_days,
            min_anomaly_score_to_alert=s.min_anomaly_score_to_alert,
            cooldown_minutes=s.cooldown_minutes,
            max_accuracy_m=s.max_accuracy_m,
            alert_unusual_long_stay=bool(s.alert_unusual_long_stay),
            alert_routine_deviation=bool(s.alert_routine_deviation),
            alert_route_deviation=bool(s.alert_route_deviation),
            alert_unusual_return=bool(s.alert_unusual_return),
        )

    def serialize_anomaly(self, a: RoutineAnomaly) -> RoutineAnomalyResponse:
        try:
            sigs = json.loads(a.signals_json or "{}")
        except Exception:
            sigs = {}
        return RoutineAnomalyResponse(
            id=a.id,
            dedup_key=a.dedup_key,
            profile_id=a.profile_id,
            elderly_id=a.elderly_id,
            device_id=a.device_id,
            anomaly_type=a.anomaly_type,  # type: ignore[arg-type]
            severity=a.severity,
            score=a.score,
            alert_triggered=bool(a.alert_triggered),
            alert_id=a.alert_id,
            familiar_place_id=a.familiar_place_id,
            latitude=a.latitude,
            longitude=a.longitude,
            accuracy_m=a.accuracy_m,
            title_vi=a.title_vi,
            explanation_vi=a.explanation_vi,
            signals=sigs,
            status=a.status,  # type: ignore[arg-type]
            detected_at=ensure_utc(a.detected_at) or a.detected_at,
            is_simulated=bool(a.is_simulated),
        )
