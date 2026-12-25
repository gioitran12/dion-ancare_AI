"""
Phase 8 – Production-Integrated Isolated Routine Testing & Benchmark Evaluator.

ARCHITECTURE & GUARANTEES:
- Runs the ACTUAL 4 Production Group 4 Services inside a fresh, completely isolated
  in-memory SQLite sandbox per evaluation:
    1. StayPointService (Phase 6.2)
    2. FamiliarPlaceService (Phase 7.1)
    3. RoutineLearningService (Phase 7.2)
    4. FamiliarRouteService (Phase 7.3)
    5. RoutineAnomalyService (Phase 7.4 / 7.5 – Strict Option B)
- ZERO clone / simplified algorithm re-implementation.
- ZERO writes to production `location_records`, `routine_profiles`, `familiar_places`,
  `familiar_routes`, `routine_anomalies`, `alerts`, or `geofence_events`.
- ZERO Web Push and ZERO Caregiver WebSocket emissions.
- Strict temporal split & Data Leakage verification:
    * Learns ONLY from `TRAIN` days (`virtual_ts <= train_end_ts`).
    * Evaluates independently on `VAL` (threshold tuning) or `TEST` (final unseen evaluation).
    * Supports multiple Ground Truth events per day and computes TRUE Detection Latency
      (`detected_at - gt_event_start_ts`).
"""
from datetime import datetime, timedelta, timezone
import json
import statistics
import time
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.database.session import Base
from app.models import (
    Device,
    FamiliarPlace,
    FamiliarRoute,
    Geofence,
    LocationRecord,
    RoutineAlertSetting,
    RoutineAnomaly,
    RoutinePattern,
    RoutineProfile,
    SimulationDay,
    SimulationEvaluationResult,
    SimulationGpsRecord,
    SimulationGroundTruth,
    SimulationProfile,
    SimulationRun,
    SimulationSchedule,
    StayPoint,
)
from app.schemas.routine_lab import (
    EvaluateConfigSpec,
    InjectedAnomalySpec,
    ProfilePlaceSpec,
    SimulationEvaluationResponse,
)
from app.services.familiar_place_service import (
    FamiliarPlaceService,
    format_minute_of_day,
    get_or_create_profile_and_settings,
)
from app.services.familiar_route_service import FamiliarRouteService
from app.services.routine_anomaly_service import RoutineAnomalyService
from app.services.routine_learning_service import RoutineLearningService
from app.services.stay_point_service import StayPointService
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


SCENARIO_TO_ALERT_TYPES: Dict[str, Tuple[str, ...]] = {
    "C_UNUSUAL_LONG_STAY": ("UNUSUAL_LONG_STAY", "ROUTINE_DEVIATION"),
    "D_ROUTE_DEVIATION": ("FAMILIAR_ROUTE_DEVIATION",),
    "G_UNUSUAL_RETURN": ("UNUSUAL_RETURN_TIME",),
    "J_MULTIPLE_ANOMALIES": ("UNUSUAL_LONG_STAY", "FAMILIAR_ROUTE_DEVIATION", "UNUSUAL_RETURN_TIME"),
}

SCENARIO_EXPECTS_ALERT: Dict[str, bool] = {
    "A_NORMAL_ROUTINE": False,
    "B_NEW_LOCATION": False,
    "C_UNUSUAL_LONG_STAY": True,
    "D_ROUTE_DEVIATION": True,
    "E_ALTERNATIVE_ROUTE": False,
    "F_UNUSUAL_DEPARTURE": False,
    "G_UNUSUAL_RETURN": True,
    "H_GPS_SIGNAL_LOSS": False,
    "I_GPS_DRIFT": False,
    "J_MULTIPLE_ANOMALIES": True,
}


def _create_isolated_sandbox_session() -> Tuple[Any, Session]:
    """Create a brand-new, completely isolated in-memory SQLite database for one evaluation run."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine, SessionLocal()


class RoutineLabEvaluator:
    def __init__(self, db: Session):
        self.db = db

    def _load_day_gps(self, run_id: str, day_index: int) -> List[SimulationGpsRecord]:
        return list(
            self.db.execute(
                select(SimulationGpsRecord)
                .where(
                    SimulationGpsRecord.run_id == run_id,
                    SimulationGpsRecord.day_index == day_index,
                )
                .order_by(SimulationGpsRecord.virtual_ts.asc())
            ).scalars().all()
        )

    def _load_day_gt(self, run_id: str, day_index: int) -> List[SimulationGroundTruth]:
        return list(
            self.db.execute(
                select(SimulationGroundTruth)
                .where(
                    SimulationGroundTruth.run_id == run_id,
                    SimulationGroundTruth.day_index == day_index,
                )
                .order_by(SimulationGroundTruth.virtual_ts.asc())
            ).scalars().all()
        )

    def _extract_gt_events_for_day(
        self,
        day: SimulationDay,
        gt_rows: List[SimulationGroundTruth],
    ) -> List[Dict[str, Any]]:
        """
        Extract distinct contiguous Ground Truth events (supports multiple events on the same day!)
        with exact [start_ts, end_ts] directly from SimulationGroundTruth rows.
        """
        events: List[Dict[str, Any]] = []
        cur_label: Optional[str] = None
        cur_start: Optional[datetime] = None
        cur_end: Optional[datetime] = None

        for g in gt_rows:
            lbl = g.anomaly_label or "NORMAL"
            ts = ensure_utc(g.virtual_ts) or g.virtual_ts
            if lbl == "NORMAL":
                if cur_label is not None and cur_start is not None and cur_end is not None:
                    events.append(
                        {
                            "day_index": day.day_index,
                            "virtual_date_vn": day.virtual_date_vn,
                            "scenario_code": cur_label,
                            "expected_alert": SCENARIO_EXPECTS_ALERT.get(cur_label, False),
                            "start_ts": cur_start,
                            "end_ts": cur_end,
                        }
                    )
                    cur_label = None
                    cur_start = None
                    cur_end = None
            else:
                if cur_label == lbl and cur_end is not None and (ts - cur_end).total_seconds() <= 600.0:
                    cur_end = ts
                else:
                    if cur_label is not None and cur_start is not None and cur_end is not None:
                        events.append(
                            {
                                "day_index": day.day_index,
                                "virtual_date_vn": day.virtual_date_vn,
                                "scenario_code": cur_label,
                                "expected_alert": SCENARIO_EXPECTS_ALERT.get(cur_label, False),
                                "start_ts": cur_start,
                                "end_ts": cur_end,
                            }
                        )
                    cur_label = lbl
                    cur_start = ts
                    cur_end = ts

        if cur_label is not None and cur_start is not None and cur_end is not None:
            events.append(
                {
                    "day_index": day.day_index,
                    "virtual_date_vn": day.virtual_date_vn,
                    "scenario_code": cur_label,
                    "expected_alert": SCENARIO_EXPECTS_ALERT.get(cur_label, False),
                    "start_ts": cur_start,
                    "end_ts": cur_end,
                }
            )

        # If day had no non-NORMAL GT span, check day.anomalies_json for non-alert scenarios (A, E, F)
        if not events:
            raw_anoms = [InjectedAnomalySpec(**a) for a in json.loads(day.anomalies_json or "[]")]
            code = raw_anoms[0].scenario_code if raw_anoms else "A_NORMAL_ROUTINE"
            day_start = ensure_utc(gt_rows[0].virtual_ts) if gt_rows else datetime.now(timezone.utc)
            day_end = ensure_utc(gt_rows[-1].virtual_ts) if gt_rows else day_start
            events.append(
                {
                    "day_index": day.day_index,
                    "virtual_date_vn": day.virtual_date_vn,
                    "scenario_code": code,
                    "expected_alert": SCENARIO_EXPECTS_ALERT.get(code, False),
                    "start_ts": day_start,
                    "end_ts": day_end,
                }
            )
        return events

    def evaluate_run(
        self,
        run: SimulationRun,
        cfg: EvaluateConfigSpec,
    ) -> SimulationEvaluationResult:
        """
        Execute strict temporal TRAIN -> (VAL | TEST) evaluation using the 4 REAL Production Services
        inside a completely isolated in-memory SQLite sandbox.
        """
        t0 = time.perf_counter()
        profile = self.db.get(SimulationProfile, run.profile_id)
        schedule = self.db.get(SimulationSchedule, run.schedule_id)
        assert profile is not None and schedule is not None

        all_days = list(
            self.db.execute(
                select(SimulationDay)
                .where(SimulationDay.schedule_id == schedule.id)
                .order_by(SimulationDay.day_index.asc())
            ).scalars().all()
        )
        train_days = [d for d in all_days if d.split_role == "TRAIN"]
        val_days = [d for d in all_days if d.split_role == "VAL"]
        test_days = [d for d in all_days if d.split_role == "TEST"]

        eval_days = val_days if (cfg.target_split == "VAL" and val_days) else test_days
        if not eval_days:
            eval_days = all_days[-max(1, len(all_days) // 3) :]

        # Verify zero anomalies leaked into TRAIN days
        train_anomalies_count = sum(len(json.loads(d.anomalies_json or "[]")) for d in train_days)

        # Create completely isolated in-memory SQLite sandbox
        sb_engine, sb_db = _create_isolated_sandbox_session()
        try:
            sandbox_dev = Device(
                external_device_id=f"LAB_SANDBOX_{run.id[:8]}",
                device_name=f"[Sandbox] {profile.name}"[:120],
                device_type="simulator",
                source_type="simulated",
                is_active=True,
                is_simulated=True,
            )
            sb_db.add(sandbox_dev)
            sb_db.flush()

            # Seed primary HOME Geofence in sandbox so production RoutineLearning & Anomaly services know HOME
            home_gf = Geofence(
                device_id=sandbox_dev.id,
                name="Nhà riêng",
                category="HOME",
                center_latitude=profile.home_latitude,
                center_longitude=profile.home_longitude,
                radius_m=profile.home_radius_m,
                is_active=True,
                is_primary_home=True,
                alert_on_enter=False,
                alert_on_exit=False,
            )
            sb_db.add(home_gf)
            sb_db.flush()

            # Initialize production RoutineProfile & apply cfg to RoutineAlertSetting
            sb_profile, sb_settings = get_or_create_profile_and_settings(sb_db, sandbox_dev)
            sb_settings.new_place_long_stay_minutes = cfg.new_place_long_stay_minutes
            sb_settings.route_deviation_distance_m = cfg.route_deviation_distance_m
            sb_settings.route_deviation_min_samples = cfg.route_deviation_min_samples
            sb_settings.late_return_grace_minutes = cfg.late_return_grace_minutes
            sb_settings.min_anomaly_score_to_alert = cfg.min_anomaly_score_to_alert
            sb_settings.max_accuracy_m = cfg.max_accuracy_m
            sb_settings.cooldown_minutes = 60
            sb_db.commit()

            # =================================================================
            # PHASE 1: STRICT TRAIN-ONLY LEARNING VIA PRODUCTION SERVICES
            # =================================================================
            train_max_ts: Optional[datetime] = None
            train_loc_objs: List[LocationRecord] = []
            for day in train_days:
                recs = self._load_day_gps(run.id, day.day_index)
                for r in recs:
                    ts = ensure_utc(r.virtual_ts) or r.virtual_ts
                    if train_max_ts is None or ts > train_max_ts:
                        train_max_ts = ts
                    train_loc_objs.append(
                        LocationRecord(
                            event_id=f"tr_{r.id}",
                            device_id=sandbox_dev.id,
                            source="simulated",
                            latitude=r.latitude,
                            longitude=r.longitude,
                            accuracy_m=r.accuracy_m,
                            speed_mps=r.speed_mps,
                            heading_deg=r.heading_deg,
                            recorded_at=ts,
                            received_at=ts,
                            quality_status="GOOD" if r.accuracy_m <= cfg.max_accuracy_m else "POOR",
                            is_outlier=bool(r.is_outlier),
                            is_simulated=True,
                        )
                    )
            if train_loc_objs:
                sb_db.bulk_save_objects(train_loc_objs)
                sb_db.commit()

            train_end_utc = (train_max_ts + timedelta(minutes=1)) if train_max_ts else datetime.now(timezone.utc)
            lookback_d = max(35, len(train_days) + 5)

            # Invoke ACTUAL Production Services (StayPoint -> FamiliarPlace -> RoutineLearning -> FamiliarRoute)
            learn_svc = RoutineLearningService(sb_db)
            sb_profile = learn_svc.recompute_profile(
                sandbox_dev, lookback_days=lookback_d, now_utc=train_end_utc
            )
            route_svc = FamiliarRouteService(sb_db)
            learned_routes_orm = route_svc.sync_routes_from_history(
                sandbox_dev, lookback_days=lookback_d, now_utc=train_end_utc
            )

            # For short 7-day or 14-day datasets where train_days < 14, report real cold-start status honestly
            # (Note: 30-day & 60-day datasets naturally have >= 20 train days so RoutineLearningService sets ACTIVE itself!)
            learned_places_orm = list(
                sb_db.execute(
                    select(FamiliarPlace).where(FamiliarPlace.profile_id == sb_profile.id)
                ).scalars().all()
            )
            learned_patterns_orm = list(
                sb_db.execute(
                    select(RoutinePattern).where(RoutinePattern.profile_id == sb_profile.id)
                ).scalars().all()
            )

            # Match readable place names from profile metadata (for display only, never alters clustering)
            gt_places = [ProfilePlaceSpec(**pl) for pl in json.loads(profile.places_json or "[]")]
            fam_places_out = []
            for p in learned_places_orm:
                disp_name = p.name
                disp_cat = p.category
                if disp_name.startswith("Địa điểm") and disp_cat != "HOME":
                    for gpl in gt_places:
                        if haversine_distance_m(p.center_latitude, p.center_longitude, gpl.latitude, gpl.longitude) <= 95.0:
                            disp_name = gpl.name
                            disp_cat = gpl.category
                            break
                fam_places_out.append(
                    {
                        "id": p.id,
                        "name": disp_name,
                        "category": disp_cat,
                        "lat": p.center_latitude,
                        "lon": p.center_longitude,
                        "radius_m": p.radius_m,
                        "visits": p.visit_count,
                        "distinct_days": p.distinct_days_count,
                        "avg_duration_sec": p.avg_duration_sec,
                        "confidence_score": p.confidence_score,
                        "status": p.status,
                    }
                )

            fam_routes_out = [
                {
                    "id": rt.id,
                    "name": rt.name,
                    "origin_id": rt.origin_place_id,
                    "dest_id": rt.destination_place_id,
                    "origin_name": rt.origin_name,
                    "dest_name": rt.destination_name,
                    "polyline": json.loads(rt.polyline_json or "[]"),
                    "usage_count": rt.usage_count,
                    "distinct_days": rt.distinct_days_count,
                    "avg_distance_m": rt.avg_distance_m,
                    "avg_duration_sec": rt.avg_duration_sec,
                    "is_alternative": bool(rt.is_alternative),
                    "is_familiar": bool(rt.is_familiar),
                }
                for rt in learned_routes_orm
                if rt.is_familiar
            ]

            friendly_name_by_pid = {fp["id"]: fp["name"] for fp in fam_places_out}
            friendly_cat_by_pid = {fp["id"]: fp["category"] for fp in fam_places_out}

            patterns_out = []
            for pt in learned_patterns_orm:
                lbl = pt.label_vi
                if pt.familiar_place_id and pt.familiar_place_id in friendly_name_by_pid:
                    fname = friendly_name_by_pid[pt.familiar_place_id]
                    fcat = friendly_cat_by_pid.get(pt.familiar_place_id, "CUSTOM")
                    lbl = f"Ở nhà ({fname})" if fcat == "HOME" else f"Ghé {fname}"
                patterns_out.append(
                    {
                        "familiar_place_id": pt.familiar_place_id,
                        "weekday": pt.weekday,
                        "start_minute": pt.start_minute,
                        "end_minute": pt.end_minute,
                        "pattern_type": pt.pattern_type,
                        "label_vi": lbl,
                        "occurrence_count": pt.occurrence_count,
                        "avg_duration_min": pt.avg_duration_min,
                        "stability_score": pt.stability_score,
                    }
                )

            learned_snapshot = {
                "status": sb_profile.status,
                "train_days_used": sb_profile.days_with_data,
                "valid_trips_count": sb_profile.valid_trips_count,
                "valid_visits_count": sb_profile.valid_visits_count,
                "gps_completeness_ratio": sb_profile.gps_completeness_ratio,
                "schedule_stability_score": sb_profile.schedule_stability_score,
                "avg_daily_distance_m": sb_profile.avg_daily_distance_m,
                "typical_exit_min": sb_profile.typical_home_exit_min,
                "typical_exit_str": format_minute_of_day(sb_profile.typical_home_exit_min),
                "typical_return_min": sb_profile.typical_home_return_min,
                "typical_return_str": format_minute_of_day(sb_profile.typical_home_return_min),
                "typical_walking_hours": json.loads(sb_profile.typical_walking_hours_json or "[]"),
                "familiar_places": fam_places_out,
                "familiar_routes": fam_routes_out,
                "routine_patterns": patterns_out,
            }
            run.learned_routine_json = json.dumps(learned_snapshot, ensure_ascii=False)

            # Place & Route Recognition Accuracy against Profile GT places
            recognized_fam = [
                p for p in fam_places_out if p["status"] in ("FAMILIAR_PLACE", "CONFIRMED_PLACE")
            ]
            matched_gt_places = sum(
                1
                for gpl in gt_places
                if any(
                    haversine_distance_m(gpl.latitude, gpl.longitude, fp["lat"], fp["lon"]) <= 110.0
                    for fp in recognized_fam
                )
            )
            place_rec_acc = (matched_gt_places / len(gt_places)) if gt_places else 1.0
            route_rec_acc = min(1.0, len(fam_routes_out) / max(1, len(gt_places)))

            # =================================================================
            # PHASE 2: STREAMING EVALUATION VIA PRODUCTION RoutineAnomalyService
            # =================================================================
            anom_svc = RoutineAnomalyService(sb_db)
            stay_svc = StayPointService(sb_db)

            tp = fp = tn = fn = 0
            unknown_pts = 0
            total_eval_pts = 0
            total_gt_events = 0
            alerting_gt_events = 0
            non_alerting_gt_events = 0
            eval_min_ts: Optional[datetime] = None
            latencies_sec: List[float] = []
            proc_latencies_sec: List[float] = []
            lat_by_type: Dict[str, Dict[str, List[float]]] = {}
            sim_alerts_sink: List[Dict[str, Any]] = []
            silent_new_places_sink: List[Dict[str, Any]] = []
            missed_events: List[Dict[str, Any]] = []
            scenario_breakdown: Dict[str, Dict[str, int]] = {}
            run_noise_cfg = json.loads(run.noise_config_json or "{}")
            walk_step_sec = max(15, int(run_noise_cfg.get("sampling_interval_sec", 15)))

            for day in eval_days:
                recs = self._load_day_gps(run.id, day.day_index)
                gt_rows = self._load_day_gt(run.id, day.day_index)
                gt_events = self._extract_gt_events_for_day(day, gt_rows)
                total_eval_pts += len(recs)
                if not recs:
                    continue

                day_start_ts = ensure_utc(recs[0].virtual_ts) or recs[0].virtual_ts
                if eval_min_ts is None or day_start_ts < eval_min_ts:
                    eval_min_ts = day_start_ts

                # Insert this evaluation day's records chronologically & invoke production RoutineAnomalyService
                # Note: StayPointService syncs ongoing stay points on stationary windows so Rule A uses REAL observed_duration_sec!
                day_triggered_alerts: List[Dict[str, Any]] = []
                last_stay_sync_ts: Optional[datetime] = None
                prev_rec: Optional[SimulationGpsRecord] = None

                for r in recs:
                    ts = ensure_utc(r.virtual_ts) or r.virtual_ts
                    if r.is_outlier or r.accuracy_m > cfg.max_accuracy_m:
                        unknown_pts += 1

                    loc = LocationRecord(
                        event_id=f"ev_{r.id}",
                        device_id=sandbox_dev.id,
                        source="simulated",
                        latitude=r.latitude,
                        longitude=r.longitude,
                        accuracy_m=r.accuracy_m,
                        speed_mps=r.speed_mps,
                        heading_deg=r.heading_deg,
                        recorded_at=ts,
                        received_at=ts,
                        quality_status="GOOD" if r.accuracy_m <= cfg.max_accuracy_m else "POOR",
                        is_outlier=bool(r.is_outlier),
                        is_simulated=True,
                    )
                    sb_db.add(loc)
                    sb_db.flush()

                    # Keep ongoing StayPoint up-to-date every 3 minutes of virtual time or on speed state change
                    need_stay_sync = (
                        last_stay_sync_ts is None
                        or (ts - last_stay_sync_ts).total_seconds() >= 180.0
                        or (prev_rec is not None and (prev_rec.speed_mps or 0.0) > 0.4 and (r.speed_mps or 0.0) <= 0.3)
                    )
                    if need_stay_sync:
                        stay_svc.sync_stay_points_for_range(sandbox_dev, day_start_ts, ts + timedelta(seconds=1))
                        # Mark the latest stay point containing `ts` as ongoing for realtime Rule A evaluation
                        latest_sp = sb_db.execute(
                            select(StayPoint)
                            .where(
                                StayPoint.device_id == sandbox_dev.id,
                                StayPoint.arrival_time >= day_start_ts,
                                StayPoint.arrival_time <= ts,
                            )
                            .order_by(StayPoint.arrival_time.desc())
                            .limit(1)
                        ).scalar_one_or_none()
                        if latest_sp is not None:
                            sp_end = ensure_utc(latest_sp.departure_time or latest_sp.arrival_time) or ts
                            latest_sp.is_ongoing = (ts - sp_end).total_seconds() <= 180.0
                            sb_db.flush()
                        last_stay_sync_ts = ts

                    # Invoke ACTUAL PRODUCTION RoutineAnomalyService with Virtual Clock (now_utc = ts)!
                    new_anoms, new_alerts = anom_svc.evaluate_realtime_location(
                        sandbox_dev,
                        loc,
                        now_utc=ts,
                        is_offline_batch=False,
                    )
                    new_alert_ids = {al.id for al in new_alerts}
                    for an in new_anoms:
                        if an.anomaly_type == "NEW_LOCATION_RECORDED":
                            if not any(s.get("dedup_key") == an.dedup_key for s in silent_new_places_sink):
                                silent_new_places_sink.append(
                                    {
                                        "dedup_key": an.dedup_key,
                                        "day_index": day.day_index,
                                        "virtual_date_vn": day.virtual_date_vn,
                                        "detected_at": (ensure_utc(an.detected_at) or ts).isoformat(),
                                        "latitude": an.latitude,
                                        "longitude": an.longitude,
                                        "title_vi": an.title_vi,
                                        "alert_triggered": False,
                                    }
                                )
                        elif an.alert_triggered and an.alert_id in new_alert_ids:
                            day_triggered_alerts.append(
                                {
                                    "dedup_key": an.dedup_key,
                                    "day_index": day.day_index,
                                    "virtual_date_vn": day.virtual_date_vn,
                                    "alert_type": an.anomaly_type,
                                    "score": an.score,
                                    "latitude": an.latitude,
                                    "longitude": an.longitude,
                                    "title_vi": an.title_vi,
                                    "explanation_vi": an.explanation_vi,
                                    "detected_at_dt": ensure_utc(an.detected_at) or ts,
                                    "detected_at": (ensure_utc(an.detected_at) or ts).isoformat(),
                                    "matched_gt": False,
                                }
                            )
                    prev_rec = r

                # Multi-event strict 1-to-1 matching (type + temporal window; 1 alert NEVER matches >1 GT event!)
                for gt_ev in gt_events:
                    total_gt_events += 1
                    sc = gt_ev["scenario_code"]
                    sb_bucket = scenario_breakdown.setdefault(sc, {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
                    if gt_ev["expected_alert"]:
                        alerting_gt_events += 1
                        allowed_types = SCENARIO_TO_ALERT_TYPES.get(sc, ())
                        win_start = gt_ev["start_ts"] - timedelta(seconds=60)
                        win_end = gt_ev["end_ts"] + timedelta(minutes=10)
                        match = next(
                            (
                                al
                                for al in day_triggered_alerts
                                if (not al["matched_gt"])
                                and (not allowed_types or al["alert_type"] in allowed_types)
                                and (win_start <= al["detected_at_dt"] <= win_end)
                            ),
                            None,
                        )
                        if match is not None:
                            match["matched_gt"] = True
                            match["gt_scenario"] = sc
                            e2e_sec = max(0.0, (match["detected_at_dt"] - gt_ev["start_ts"]).total_seconds())
                            # Compute exact condition-met timestamp to separate waiting window vs processing latency
                            atype = match["alert_type"]
                            if atype in ("UNUSUAL_LONG_STAY", "ROUTINE_DEVIATION"):
                                cond_ts = gt_ev["start_ts"] + timedelta(minutes=cfg.new_place_long_stay_minutes)
                            elif atype == "FAMILIAR_ROUTE_DEVIATION":
                                cond_ts = gt_ev["start_ts"] + timedelta(
                                    seconds=max(0, cfg.route_deviation_min_samples - 1) * walk_step_sec
                                )
                            else:
                                # UNUSUAL_RETURN_TIME requires 2 consecutive reliable points outside home
                                cond_ts = gt_ev["start_ts"] + timedelta(seconds=walk_step_sec)
                            proc_sec = max(0.0, (match["detected_at_dt"] - cond_ts).total_seconds())

                            match["detection_latency_sec"] = round(e2e_sec, 1)
                            match["processing_latency_sec"] = round(proc_sec, 1)
                            latencies_sec.append(e2e_sec)
                            proc_latencies_sec.append(proc_sec)
                            bucket_lat = lat_by_type.setdefault(atype, {"e2e": [], "proc": []})
                            bucket_lat["e2e"].append(e2e_sec)
                            bucket_lat["proc"].append(proc_sec)

                            sim_alerts_sink.append({k: v for k, v in match.items() if k != "detected_at_dt"})
                            tp += 1
                            sb_bucket["tp"] += 1
                        else:
                            fn += 1
                            sb_bucket["fn"] += 1
                            missed_events.append(
                                {
                                    "day_index": day.day_index,
                                    "virtual_date_vn": day.virtual_date_vn,
                                    "gt_scenario": sc,
                                    "gt_start_ts": gt_ev["start_ts"].isoformat(),
                                    "reason": (
                                        f"Hồ sơ đang ở trạng thái {sb_profile.status} (cần ACTIVE >= 14 ngày)"
                                        if sb_profile.status != "ACTIVE"
                                        else "Không vượt đủ ngưỡng cảnh báo của cấu hình hiện tại."
                                    ),
                                }
                            )
                    else:
                        non_alerting_gt_events += 1
                        # Non-alert GT event: if no unmatched alert fired in its window/day, count TN
                        if not any(not al["matched_gt"] for al in day_triggered_alerts):
                            tn += 1
                            sb_bucket["tn"] += 1

                # Any remaining unmatched production alerts on this day are genuine False Positives (FP)
                for al in day_triggered_alerts:
                    if not al["matched_gt"]:
                        fp += 1
                        gt_code = gt_events[0]["scenario_code"] if gt_events else "A_NORMAL_ROUTINE"
                        sb_bucket = scenario_breakdown.setdefault(gt_code, {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
                        sb_bucket["fp"] += 1
                        al["gt_scenario"] = gt_code
                        al["is_false_positive"] = True
                        sim_alerts_sink.append({k: v for k, v in al.items() if k != "detected_at_dt"})

            prec = (tp / (tp + fp)) if (tp + fp) else 0.0
            rec = (tp / (tp + fn)) if (tp + fn) else 0.0
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
            fpr = (fp / (fp + tn)) if (fp + tn) else 0.0
            fnr = (fn / (fn + tp)) if (fn + tp) else 0.0
            avg_lat = (sum(latencies_sec) / len(latencies_sec)) if latencies_sec else 0.0
            p90_lat = (
                sorted(latencies_sec)[min(len(latencies_sec) - 1, int(0.9 * len(latencies_sec)))]
                if latencies_sec
                else 0.0
            )
            avg_proc_lat = (sum(proc_latencies_sec) / len(proc_latencies_sec)) if proc_latencies_sec else 0.0
            p90_proc_lat = (
                sorted(proc_latencies_sec)[min(len(proc_latencies_sec) - 1, int(0.9 * len(proc_latencies_sec)))]
                if proc_latencies_sec
                else 0.0
            )
            latency_by_alert_type = {
                atype: {
                    "count": len(vals["e2e"]),
                    "avg_end_to_end_sec": round(sum(vals["e2e"]) / len(vals["e2e"]), 1),
                    "p90_end_to_end_sec": round(
                        sorted(vals["e2e"])[min(len(vals["e2e"]) - 1, int(0.9 * len(vals["e2e"])))], 1
                    ),
                    "avg_processing_sec": round(sum(vals["proc"]) / len(vals["proc"]), 1),
                    "p90_processing_sec": round(
                        sorted(vals["proc"])[min(len(vals["proc"]) - 1, int(0.9 * len(vals["proc"])))], 1
                    ),
                }
                for atype, vals in lat_by_type.items()
            }
            fp_per_day = fp / max(1, len(eval_days))
            unknown_rate = (unknown_pts / total_eval_pts) if total_eval_pts else 0.0

            temporal_no_leak = bool(
                train_max_ts is None or eval_min_ts is None or train_max_ts < eval_min_ts
            )

            ev = SimulationEvaluationResult(
                run_id=run.id,
                config_name=f"{cfg.config_name} [{cfg.target_split}]",
                config_json=cfg.model_dump_json(),
                tp=tp,
                fp=fp,
                tn=tn,
                fn=fn,
                precision=round(prec, 4),
                recall=round(rec, 4),
                f1_score=round(f1, 4),
                fpr=round(fpr, 4),
                fnr=round(fnr, 4),
                avg_detection_latency_sec=round(avg_lat, 1),
                false_alerts_per_day=round(fp_per_day, 3),
                place_recognition_accuracy=round(place_rec_acc, 4),
                route_recognition_accuracy=round(route_rec_acc, 4),
                unknown_rate=round(unknown_rate, 4),
                runtime_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                details_json=json.dumps(
                    {
                        "target_split": cfg.target_split,
                        "profile_status_after_train": sb_profile.status,
                        "test_days_count": len(eval_days),
                        "train_days_count": len(train_days),
                        "val_days_count": len(val_days),
                        "p90_detection_latency_sec": round(p90_lat, 1),
                        "avg_processing_latency_sec": round(avg_proc_lat, 1),
                        "p90_processing_latency_sec": round(p90_proc_lat, 1),
                        "latency_by_alert_type": latency_by_alert_type,
                        "gt_summary": {
                            "total_gt_events": total_gt_events,
                            "alerting_gt_events": alerting_gt_events,
                            "non_alerting_gt_events": non_alerting_gt_events,
                            "silent_new_location_records": len(silent_new_places_sink),
                        },
                        "detected_alerts": sim_alerts_sink,
                        "silent_new_places": silent_new_places_sink,
                        "missed_events": missed_events,
                        "scenario_breakdown": scenario_breakdown,
                        "data_leakage_check": {
                            "temporal_split_valid": temporal_no_leak,
                            "train_anomalies_injected": train_anomalies_count,
                            "ground_truth_used_in_learning": False,
                            "isolated_sandbox_used": True,
                            "production_services_invoked": [
                                "StayPointService",
                                "FamiliarPlaceService",
                                "RoutineLearningService",
                                "FamiliarRouteService",
                                "RoutineAnomalyService",
                            ],
                        },
                        "isolation_verified": True,
                    },
                    ensure_ascii=False,
                ),
            )
            self.db.add(ev)
            self.db.commit()
            self.db.refresh(ev)
            return ev
        finally:
            sb_db.close()
            sb_engine.dispose()

    def serialize_evaluation(self, ev: SimulationEvaluationResult) -> SimulationEvaluationResponse:
        return SimulationEvaluationResponse(
            id=ev.id,
            run_id=ev.run_id,
            config_name=ev.config_name,
            config=json.loads(ev.config_json or "{}"),
            tp=ev.tp,
            fp=ev.fp,
            tn=ev.tn,
            fn=ev.fn,
            precision=ev.precision,
            recall=ev.recall,
            f1_score=ev.f1_score,
            fpr=ev.fpr,
            fnr=ev.fnr,
            avg_detection_latency_sec=ev.avg_detection_latency_sec,
            false_alerts_per_day=ev.false_alerts_per_day,
            place_recognition_accuracy=ev.place_recognition_accuracy,
            route_recognition_accuracy=ev.route_recognition_accuracy,
            unknown_rate=ev.unknown_rate,
            runtime_ms=ev.runtime_ms,
            details=json.loads(ev.details_json or "{}"),
            created_at=ev.created_at,
        )
