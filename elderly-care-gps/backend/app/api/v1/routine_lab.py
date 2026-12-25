"""
Phase 8 – Routine Testing Lab Admin-Only REST API (`/api/v1/routine-lab/*`).

Strictly restricted to `admin` role (`403` for caregiver & elderly).
Zero interaction with production GPS, production alerts, or Web Push.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import (
    Device,
    DeviceAccess,
    FamiliarPlace,
    FamiliarRoute,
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
    User,
)
from app.schemas.routine_lab import (
    AutoScheduleGenerateRequest,
    DayStreamResponse,
    EvaluateConfigSpec,
    RunSimulationRequest,
    SimulationDayResponse,
    SimulationDayUpdateRequest,
    SimulationEvaluationResponse,
    SimulationProfileCreate,
    SimulationProfileResponse,
    SimulationRunResponse,
    SimulationScheduleResponse,
)
from app.services.auth_service import AuthContext, get_auth_context
from app.services.routine_lab_evaluator import RoutineLabEvaluator
from app.services.routine_lab_service import RoutineLabService

router = APIRouter(prefix="/api/v1/routine-lab", tags=["Routine Testing Lab (Admin)"])


def _require_admin(auth: AuthContext) -> None:
    if not auth.user or auth.user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Routine Testing Lab chỉ dành cho tài khoản Quản trị viên (Admin).",
        )


# --- Module 1: Profiles ---


@router.get("/profiles", response_model=List[SimulationProfileResponse])
def list_profiles(auth: AuthContext = Depends(get_auth_context), db: Session = Depends(get_db)):
    _require_admin(auth)
    svc = RoutineLabService(db)
    rows = svc.ensure_starter_profiles()
    return [svc.serialize_profile(p) for p in rows]


@router.post("/profiles", response_model=SimulationProfileResponse, status_code=201)
def create_profile(
    payload: SimulationProfileCreate,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    svc = RoutineLabService(db)
    p = svc.create_profile(payload, user_id=auth.user.id if auth.user else None)
    return svc.serialize_profile(p)


@router.post("/profiles/{profile_id}/duplicate", response_model=SimulationProfileResponse, status_code=201)
def duplicate_profile(
    profile_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    src = db.get(SimulationProfile, profile_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy hồ sơ mô phỏng.")
    svc = RoutineLabService(db)
    dup = svc.duplicate_profile(src, user_id=auth.user.id if auth.user else None)
    return svc.serialize_profile(dup)


@router.delete("/profiles/{profile_id}")
def delete_profile(
    profile_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    p = db.get(SimulationProfile, profile_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy hồ sơ mô phỏng.")
    db.delete(p)
    db.commit()
    return {"deleted": True, "id": profile_id}


# --- Module 2 & 3: Schedules & Days ---


@router.get("/schedules", response_model=List[SimulationScheduleResponse])
def list_schedules(
    profile_id: Optional[str] = Query(None),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    stmt = select(SimulationSchedule).order_by(SimulationSchedule.created_at.desc())
    if profile_id:
        stmt = stmt.where(SimulationSchedule.profile_id == profile_id)
    rows = list(db.execute(stmt).scalars().all())
    svc = RoutineLabService(db)
    return [svc.serialize_schedule(s, include_days=False) for s in rows]


@router.post("/schedules/auto-generate", response_model=SimulationScheduleResponse, status_code=201)
def auto_generate_schedule(
    payload: AutoScheduleGenerateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    svc = RoutineLabService(db)
    try:
        sched = svc.generate_auto_schedule(payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return svc.serialize_schedule(sched, include_days=True)


@router.get("/schedules/{schedule_id}", response_model=SimulationScheduleResponse)
def get_schedule(
    schedule_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    s = db.get(SimulationSchedule, schedule_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lịch trình mô phỏng.")
    return RoutineLabService(db).serialize_schedule(s, include_days=True)


@router.patch("/days/{day_id}", response_model=SimulationDayResponse)
def update_day(
    day_id: str,
    payload: SimulationDayUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    day = db.get(SimulationDay, day_id)
    if day is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy ngày mô phỏng.")
    svc = RoutineLabService(db)
    updated = svc.update_single_day(day, payload)
    return svc.serialize_day(updated)


@router.post("/schedules/{schedule_id}/copy-day")
def copy_day(
    schedule_id: str,
    source_day_index: int = Query(..., ge=0),
    target_day_indices: List[int] = Query(...),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    updated = RoutineLabService(db).copy_day_to_targets(schedule_id, source_day_index, target_day_indices)
    return {"copied_days": updated}


# --- Module 4: Accelerated Simulation Runs ---


@router.post("/schedules/{schedule_id}/run", response_model=SimulationRunResponse, status_code=201)
def run_simulation(
    schedule_id: str,
    payload: RunSimulationRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    sched = db.get(SimulationSchedule, schedule_id)
    if sched is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy lịch trình mô phỏng.")
    svc = RoutineLabService(db)
    run = svc.run_accelerated_simulation(sched, payload)
    return svc.serialize_run(run)


@router.get("/runs", response_model=List[SimulationRunResponse])
def list_runs(
    schedule_id: Optional[str] = Query(None),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    stmt = select(SimulationRun).order_by(SimulationRun.created_at.desc()).limit(30)
    if schedule_id:
        stmt = stmt.where(SimulationRun.schedule_id == schedule_id)
    rows = list(db.execute(stmt).scalars().all())
    svc = RoutineLabService(db)
    return [svc.serialize_run(r) for r in rows]


@router.delete("/schedules/{schedule_id}")
def delete_schedule(
    schedule_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    try:
        return RoutineLabService(db).delete_schedule(schedule_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/runs/{run_id}")
def delete_run(
    run_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    try:
        return RoutineLabService(db).delete_run(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/all-simulation-data")
def delete_all_simulation_data(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """Admin-only cleanup of all Routine Lab simulation_* rows. Never touches real GPS data."""
    _require_admin(auth)
    return RoutineLabService(db).delete_all_simulation_data()


@router.get("/runs/{run_id}/days/{day_index}/stream", response_model=DayStreamResponse)
def get_day_stream(
    run_id: str,
    day_index: int,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    import json as _json

    _require_admin(auth)
    run = db.get(SimulationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên mô phỏng.")
    day = db.execute(
        select(SimulationDay).where(
            SimulationDay.schedule_id == run.schedule_id,
            SimulationDay.day_index == day_index,
        )
    ).scalar_one_or_none()
    gt_rows = list(
        db.execute(
            select(SimulationGroundTruth)
            .where(SimulationGroundTruth.run_id == run_id, SimulationGroundTruth.day_index == day_index)
            .order_by(SimulationGroundTruth.virtual_ts.asc())
        ).scalars().all()
    )
    raw_rows = list(
        db.execute(
            select(SimulationGpsRecord)
            .where(SimulationGpsRecord.run_id == run_id, SimulationGpsRecord.day_index == day_index)
            .order_by(SimulationGpsRecord.virtual_ts.asc())
        ).scalars().all()
    )
    timeline = []
    if day is not None:
        for act in _json.loads(day.activities_json or "[]"):
            sm = int(act.get("start_min", 0))
            dm = int(act.get("duration_min", 0))
            em = min(1439, sm + dm)
            timeline.append(
                {
                    "id": act.get("id"),
                    "start_time": f"{sm // 60:02d}:{sm % 60:02d}",
                    "end_time": f"{em // 60:02d}:{em % 60:02d}",
                    "duration_min": dm,
                    "activity_state": act.get("activity_state"),
                    "place_name": act.get("place_name"),
                    "place_category": act.get("place_category"),
                    "anomaly_label": act.get("anomaly_label", "NORMAL"),
                    "is_alternative_route": bool(act.get("is_alternative_route", False)),
                }
            )
        for anom in _json.loads(day.anomalies_json or "[]"):
            tm = int(anom.get("trigger_min", 0))
            dm = int(anom.get("duration_min", 0))
            em = min(1439, tm + dm)
            timeline.append(
                {
                    "id": anom.get("event_id") or f"anom_{anom.get('scenario_code')}",
                    "start_time": f"{tm // 60:02d}:{tm % 60:02d}",
                    "end_time": f"{em // 60:02d}:{em % 60:02d}",
                    "duration_min": dm,
                    "activity_state": "ANOMALY_SCENARIO",
                    "place_name": anom.get("note") or anom.get("scenario_code"),
                    "place_category": "ANOMALY",
                    "anomaly_label": anom.get("scenario_code"),
                    "expected_alert": bool(anom.get("expected_alert", False)),
                }
            )
        timeline.sort(key=lambda x: x["start_time"])
    return DayStreamResponse(
        run_id=run_id,
        day_index=day_index,
        virtual_date_vn=day.virtual_date_vn if day else "",
        split_role=day.split_role if day else "TRAIN",
        ground_truth=[
            {
                "virtual_ts": g.virtual_ts.isoformat(),
                "latitude": g.latitude,
                "longitude": g.longitude,
                "speed_mps": g.speed_mps,
                "heading_deg": g.heading_deg,
                "activity_state": g.activity_state,
                "place_label": g.place_label,
                "anomaly_label": g.anomaly_label,
            }
            for g in gt_rows
        ],
        simulated_raw=[
            {
                "virtual_ts": r.virtual_ts.isoformat(),
                "latitude": r.latitude,
                "longitude": r.longitude,
                "accuracy_m": r.accuracy_m,
                "speed_mps": r.speed_mps,
                "heading_deg": r.heading_deg,
                "is_outlier": r.is_outlier,
                "anomaly_tag": r.anomaly_tag,
            }
            for r in raw_rows
        ],
        timeline=timeline,
    )


# --- Module 5, 6, 7: Routine Testing & Multi-Config Evaluation ---


@router.post("/runs/{run_id}/evaluate", response_model=SimulationEvaluationResponse, status_code=201)
def evaluate_run(
    run_id: str,
    payload: EvaluateConfigSpec,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    run = db.get(SimulationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên mô phỏng.")
    ev_svc = RoutineLabEvaluator(db)
    ev = ev_svc.evaluate_run(run, payload)
    return ev_svc.serialize_evaluation(ev)


@router.get("/runs/{run_id}/evaluations", response_model=List[SimulationEvaluationResponse])
def list_evaluations(
    run_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    rows = list(
        db.execute(
            select(SimulationEvaluationResult)
            .where(SimulationEvaluationResult.run_id == run_id)
            .order_by(SimulationEvaluationResult.created_at.desc())
        ).scalars().all()
    )
    ev_svc = RoutineLabEvaluator(db)
    return [ev_svc.serialize_evaluation(r) for r in rows]


@router.get("/runs/{run_id}/export")
def export_run_evaluations(
    run_id: str,
    fmt: str = Query("json", pattern="^(json|csv)$"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    rows = list(
        db.execute(
            select(SimulationEvaluationResult)
            .where(SimulationEvaluationResult.run_id == run_id)
            .order_by(SimulationEvaluationResult.created_at.desc())
        ).scalars().all()
    )
    ev_svc = RoutineLabEvaluator(db)
    data = [ev_svc.serialize_evaluation(r).model_dump(mode="json") for r in rows]
    if fmt == "csv":
        header = "config_name,tp,fp,tn,fn,precision,recall,f1_score,fpr,fnr,avg_latency_sec,fp_per_day,place_acc,route_acc,unknown_rate,runtime_ms\n"
        lines = [
            f"{d['config_name']},{d['tp']},{d['fp']},{d['tn']},{d['fn']},{d['precision']},{d['recall']},{d['f1_score']},{d['fpr']},{d['fnr']},{d['avg_detection_latency_sec']},{d['false_alerts_per_day']},{d['place_recognition_accuracy']},{d['route_recognition_accuracy']},{d['unknown_rate']},{d['runtime_ms']}"
            for d in data
        ]
        return Response(content="\ufeff" + header + "\n".join(lines), media_type="text/csv; charset=utf-8")
    import json as _json
    return Response(content=_json.dumps(data, ensure_ascii=False, indent=2), media_type="application/json; charset=utf-8")


@router.post("/runs/{run_id}/sync-demo-device")
def sync_run_to_demo_device(
    run_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """
    Explicit Admin action: Syncs learned places, familiar routes, and simulated anomalies
    from a Routine Lab run onto a dedicated SIMULATED demo device (`LAB_ROUTINE_DEMO`,
    `is_simulated=True`) so Admin/Caregiver can preview & present the full Caregiver `/routine` UI.
    NEVER modifies any real device, NEVER writes to `location_records`, NEVER sends Web Push.
    """
    import json as _json
    from datetime import datetime, timezone
    from app.utils.geo import haversine_distance_m
    from app.utils.time_utils import utc_now

    _require_admin(auth)
    run = db.get(SimulationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên mô phỏng.")

    sched = db.get(SimulationSchedule, run.schedule_id)
    sim_profile = db.get(SimulationProfile, sched.profile_id) if sched else None

    # Auto-evaluate with default Option B if not evaluated yet
    ev_svc = RoutineLabEvaluator(db)
    latest_ev = db.execute(
        select(SimulationEvaluationResult)
        .where(SimulationEvaluationResult.run_id == run.id)
        .order_by(SimulationEvaluationResult.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest_ev is None or not run.learned_routine_json:
        latest_ev = ev_svc.evaluate_run(
            run,
            EvaluateConfigSpec(
                config_name="Mặc định – Phương án B (60 phút)",
                new_place_long_stay_minutes=60,
                route_deviation_distance_m=180.0,
                route_deviation_min_samples=4,
            ),
        )
        db.refresh(run)

    learned = _json.loads(run.learned_routine_json or "{}")
    ev_details = _json.loads(latest_ev.details_json or "{}") if latest_ev else {}
    sim_places_meta = _json.loads(sim_profile.places_json or "[]") if sim_profile else []

    # 1. Find or create dedicated SIMULATED demo device (never touches real devices)
    demo_dev = db.execute(
        select(Device).where(Device.external_device_id == "LAB_ROUTINE_DEMO")
    ).scalar_one_or_none()
    if demo_dev is None:
        demo_dev = Device(
            external_device_id="LAB_ROUTINE_DEMO",
            device_name="Thiết bị Demo Thói quen (Lab)",
            device_type="simulator",
            source_type="simulated",
            is_active=True,
            is_simulated=True,
            last_seen_at=utc_now(),
        )
        db.add(demo_dev)
        db.flush()
    else:
        demo_dev.is_simulated = True
        demo_dev.is_active = True
        demo_dev.last_seen_at = utc_now()

    # Ensure caregiver & admin users can view this simulated demo device
    viewer_users = list(
        db.execute(select(User).where(User.role.in_(["admin", "caregiver"]))).scalars().all()
    )
    for u in viewer_users:
        existing_acc = db.execute(
            select(DeviceAccess).where(
                DeviceAccess.user_id == u.id,
                DeviceAccess.device_id == demo_dev.id,
            )
        ).scalar_one_or_none()
        if existing_acc is None:
            db.add(
                DeviceAccess(
                    user_id=u.id,
                    device_id=demo_dev.id,
                    access_role="manager",
                )
            )
        else:
            existing_acc.revoked_at = None

    # 2. Reset & populate ONLY this simulated device's RoutineProfile via official helper
    from app.services.familiar_place_service import get_or_create_profile_and_settings
    rp, _settings_row = get_or_create_profile_and_settings(db, demo_dev)
    db.flush()

    # Clear previous demo rows for this simulated demo device
    for old_an in db.execute(select(RoutineAnomaly).where(RoutineAnomaly.device_id == demo_dev.id)).scalars().all():
        db.delete(old_an)
    for old_rt in db.execute(select(FamiliarRoute).where(FamiliarRoute.device_id == demo_dev.id)).scalars().all():
        db.delete(old_rt)
    for old_pt in db.execute(select(RoutinePattern).where(RoutinePattern.profile_id == rp.id)).scalars().all():
        db.delete(old_pt)
    for old_fp in db.execute(select(FamiliarPlace).where(FamiliarPlace.device_id == demo_dev.id)).scalars().all():
        db.delete(old_fp)
    db.flush()

    rp.is_simulated = True
    rp.status = learned.get("status", "ACTIVE")
    rp.days_with_data = int(learned.get("train_days_used", run.total_days))
    rp.valid_trips_count = int(
        learned.get(
            "valid_trips_count",
            sum(int(r.get("usage_count", 1)) for r in learned.get("familiar_routes", [])),
        )
    )
    rp.valid_visits_count = int(
        learned.get(
            "valid_visits_count",
            sum(int(p.get("visits", 1)) for p in learned.get("familiar_places", [])),
        )
    )
    rp.gps_completeness_ratio = float(learned.get("gps_completeness_ratio", 0.0))
    rp.schedule_stability_score = float(learned.get("schedule_stability_score", 0.0))
    rp.avg_daily_distance_m = float(learned.get("avg_daily_distance_m", 0.0))
    rp.typical_home_exit_min = learned.get("typical_exit_min")
    rp.typical_home_return_min = learned.get("typical_return_min")
    rp.typical_walking_hours_json = _json.dumps(learned.get("typical_walking_hours", []))
    rp.last_learned_at = utc_now()

    # 3. Sync Familiar Places FIRST (match readable place names from profile metadata when close)
    place_id_map = {}
    place_name_map = {}
    for fp_data in learned.get("familiar_places", []):
        lat = float(fp_data["lat"])
        lon = float(fp_data["lon"])
        label = fp_data.get("name") or "Địa điểm quen thuộc"
        category = fp_data.get("category") or "CUSTOM"
        if label.startswith("Địa điểm"):
            for mp in sim_places_meta:
                if haversine_distance_m(lat, lon, float(mp["latitude"]), float(mp["longitude"])) <= 120.0:
                    label = mp["name"]
                    category = mp.get("category", category)
                    break

        row = FamiliarPlace(
            profile_id=rp.id,
            device_id=demo_dev.id,
            name=label,
            category=category,
            status=fp_data.get("status", "FAMILIAR_PLACE"),
            center_latitude=lat,
            center_longitude=lon,
            radius_m=float(fp_data.get("radius_m", 60.0)),
            visit_count=int(fp_data.get("visits", 1)),
            distinct_days_count=int(fp_data.get("distinct_days", 1)),
            avg_duration_sec=float(fp_data.get("avg_duration_sec", 0.0)),
            confidence_score=float(fp_data.get("confidence_score", 0.5)),
            is_simulated=True,
        )
        db.add(row)
        db.flush()
        place_id_map[fp_data["id"]] = row.id
        place_name_map[fp_data["id"]] = label

    for pt in learned.get("routine_patterns", []):
        raw_lbl = pt.get("label_vi", "Lịch trình quen thuộc")
        pid_ref = pt.get("familiar_place_id")
        resolved_pid = place_id_map.get(pid_ref) if pid_ref else None
        if pid_ref and pid_ref in place_name_map:
            fnm = place_name_map[pid_ref]
            raw_lbl = f"Ở nhà ({fnm})" if pt.get("pattern_type") == "AT_HOME" else f"Ghé {fnm}"
        elif "Địa điểm mới (" in raw_lbl:
            # Resolve legacy coordinate labels against sim_places_meta
            import re as _re
            m = _re.search(r"\(([0-9.\-]+),\s*([0-9.\-]+)\)", raw_lbl)
            if m:
                plat, plon = float(m.group(1)), float(m.group(2))
                for mp in sim_places_meta:
                    if haversine_distance_m(plat, plon, float(mp["latitude"]), float(mp["longitude"])) <= 130.0:
                        raw_lbl = f"Ghé {mp['name']}"
                        break
        db.add(
            RoutinePattern(
                profile_id=rp.id,
                weekday=int(pt.get("weekday", -1)),
                start_minute=int(pt.get("start_minute", 360)),
                end_minute=int(pt.get("end_minute", 420)),
                pattern_type=pt.get("pattern_type", "PLACE_VISIT"),
                familiar_place_id=resolved_pid,
                label_vi=raw_lbl,
                occurrence_count=int(pt.get("occurrence_count", 1)),
                avg_duration_min=float(pt.get("avg_duration_min", 20.0)),
                stability_score=float(pt.get("stability_score", 0.5)),
            )
        )

    # 4. Sync Familiar Routes — ALWAYS snap cleanly along real OSM pedestrian roads (no noisy GPS wiggles!)
    from app.schemas.scenario import WaypointSchema
    from app.services.routing_provider import resolve_route

    place_coord_map = {
        fp_data["id"]: (float(fp_data["lat"]), float(fp_data["lon"]))
        for fp_data in learned.get("familiar_places", [])
    }
    routes_synced = 0
    for idx, rt in enumerate(learned.get("familiar_routes", [])):
        orig_name = place_name_map.get(rt.get("origin_id"), "Nhà riêng")
        dest_name = place_name_map.get(rt.get("dest_id"), f"Điểm đến #{idx + 1}")
        poly = rt.get("polyline", [])
        orig_coord = place_coord_map.get(rt.get("origin_id")) or (tuple(poly[0]) if len(poly) >= 1 else None)
        dest_coord = place_coord_map.get(rt.get("dest_id")) or (tuple(poly[-1]) if len(poly) >= 2 else None)

        if orig_coord and dest_coord:
            try:
                routed = resolve_route(
                    waypoints=[
                        WaypointSchema(order=0, latitude=orig_coord[0], longitude=orig_coord[1], name=orig_name),
                        WaypointSchema(order=1, latitude=dest_coord[0], longitude=dest_coord[1], name=dest_name),
                    ],
                    movement_profile="walking",
                    provider="auto",
                    request_alternatives=False,
                )
                if routed.status == "ROUTED" and len(routed.geometry) >= 2:
                    poly = [[round(p[0], 6), round(p[1], 6)] for p in routed.geometry]
            except Exception:
                pass

        dist_m = 0.0
        for i in range(1, len(poly)):
            dist_m += haversine_distance_m(poly[i - 1][0], poly[i - 1][1], poly[i][0], poly[i][1])
        db.add(
            FamiliarRoute(
                profile_id=rp.id,
                device_id=demo_dev.id,
                name=f"{orig_name} → {dest_name}",
                origin_place_id=place_id_map.get(rt.get("origin_id")),
                destination_place_id=place_id_map.get(rt.get("dest_id")),
                origin_name=orig_name,
                destination_name=dest_name,
                polyline_json=_json.dumps(poly),
                corridor_width_m=65.0,
                usage_count=int(rt.get("usage_count", 2)),
                distinct_days_count=int(rt.get("usage_count", 2)),
                avg_distance_m=round(dist_m, 1),
                avg_duration_sec=round(dist_m / 1.05, 1) if dist_m > 0 else 420.0,
                is_alternative=bool(rt.get("is_alternative", False)),
                is_familiar=True,
                is_simulated=True,
            )
        )
        routes_synced += 1

    # 5. Sync Detected Simulated Anomalies (Option B — with real coordinates, deviation polyline & friendly titles)
    anomalies_synced = 0
    for idx, al in enumerate(ev_details.get("detected_alerts", [])):
        vdate = al.get("virtual_date_vn") or "2026-11-22"
        det_iso = al.get("detected_at")
        try:
            det_dt = datetime.fromisoformat(det_iso.replace("Z", "+00:00")) if det_iso else datetime.fromisoformat(f"{vdate}T10:30:00+07:00").astimezone(timezone.utc)
        except Exception:
            det_dt = utc_now()
        atype = al.get("alert_type", "UNUSUAL_LONG_STAY")
        title_map = {
            "UNUSUAL_LONG_STAY": "Dừng quá lâu tại địa điểm lạ (Mô phỏng)",
            "UNUSUAL_LONG_STAY_AT_NEW_PLACE": "Dừng quá lâu tại địa điểm lạ (Mô phỏng)",
            "FAMILIAR_ROUTE_DEVIATION": "Đi lệch tuyến đường quen thuộc (Mô phỏng)",
            "SUSTAINED_ROUTE_DEVIATION": "Đi lệch tuyến đường quen thuộc (Mô phỏng)",
            "UNUSUAL_RETURN_TIME": "Về nhà muộn bất thường (Mô phỏng)",
        }
        sig_payload = {
            "gt_scenario": al.get("gt_scenario"),
            "day_index": al.get("day_index"),
            "detection_latency_sec": al.get("detection_latency_sec"),
            "processing_latency_sec": al.get("processing_latency_sec"),
            "typical_return_str": learned.get("typical_return_str"),
            "threshold_min": 60,
        }
        # Attach genuine OSM deviated segment for FAMILIAR_ROUTE_DEVIATION so /routine map highlights Red vs Blue
        if atype == "FAMILIAR_ROUTE_DEVIATION" and al.get("day_index") is not None:
            dev_gt_rows = list(
                db.execute(
                    select(SimulationGroundTruth)
                    .where(
                        SimulationGroundTruth.run_id == run.id,
                        SimulationGroundTruth.day_index == int(al["day_index"]),
                        SimulationGroundTruth.anomaly_label == "D_ROUTE_DEVIATION",
                    )
                    .order_by(SimulationGroundTruth.virtual_ts.asc())
                ).scalars().all()
            )
            if len(dev_gt_rows) >= 2:
                sig_payload["deviation_polyline"] = [
                    [round(g.latitude, 6), round(g.longitude, 6)] for g in dev_gt_rows
                ]
        db.add(
            RoutineAnomaly(
                dedup_key=f"lab-demo:{run.id[:8]}:{idx}:{vdate}:{atype}",
                profile_id=rp.id,
                device_id=demo_dev.id,
                anomaly_type=atype,
                severity="WARNING",
                score=int(al.get("score", 80)),
                alert_triggered=True,
                latitude=al.get("latitude"),
                longitude=al.get("longitude"),
                accuracy_m=8.0,
                title_vi=title_map.get(atype, f"Bất thường thói quen: {atype}"),
                explanation_vi=al.get("explanation_vi", "Phát hiện bất thường từ kịch bản mô phỏng Routine Lab."),
                signals_json=_json.dumps(sig_payload, ensure_ascii=False),
                status="OPEN",
                detected_at=det_dt,
                is_simulated=True,
            )
        )
        anomalies_synced += 1

    # 6. Also sync 7 most recent TRAIN simulated days + HOME Geofence + SavedPlaces for LAB_ROUTINE_DEMO
    # so `/map` (Activity Monitoring) works seamlessly with the demo device (strictly is_simulated=True, ZERO real GPS impact!)
    from datetime import timedelta
    from sqlalchemy import delete as _sql_delete
    from app.models import ActivitySession, Geofence, LocationRecord, SavedPlace, StayPoint
    from app.services.stay_point_service import StayPointService

    if sim_profile is not None:
        # Ensure primary HOME Geofence for demo_dev (alerts disabled so zero real alerts)
        existing_home = db.execute(
            select(Geofence).where(Geofence.device_id == demo_dev.id, Geofence.is_primary_home.is_(True)).limit(1)
        ).scalar_one_or_none()
        if existing_home is None:
            db.add(
                Geofence(
                    device_id=demo_dev.id,
                    name="Nhà riêng (Demo)",
                    category="HOME",
                    center_latitude=sim_profile.home_latitude,
                    center_longitude=sim_profile.home_longitude,
                    radius_m=sim_profile.home_radius_m,
                    is_active=True,
                    is_primary_home=True,
                    alert_on_enter=False,
                    alert_on_exit=False,
                    prolonged_absence_enabled=False,
                )
            )
        # Sync SavedPlaces so StayPoints on /map show friendly Vietnamese names
        db.execute(_sql_delete(SavedPlace).where(SavedPlace.device_id == demo_dev.id))
        db.add(
            SavedPlace(
                device_id=demo_dev.id,
                name="Nhà riêng",
                location_type="HOME",
                latitude=sim_profile.home_latitude,
                longitude=sim_profile.home_longitude,
                radius_m=sim_profile.home_radius_m,
            )
        )
        for mp in sim_places_meta:
            db.add(
                SavedPlace(
                    device_id=demo_dev.id,
                    name=mp["name"],
                    location_type=mp.get("category", "CUSTOM"),
                    latitude=float(mp["latitude"]),
                    longitude=float(mp["longitude"]),
                    radius_m=65.0,
                )
            )

        # Clear old simulated LocationRecords / StayPoints / ActivitySessions ONLY for demo_dev (is_simulated=True)
        db.execute(_sql_delete(StayPoint).where(StayPoint.device_id == demo_dev.id))
        db.execute(_sql_delete(ActivitySession).where(ActivitySession.device_id == demo_dev.id))
        db.execute(
            _sql_delete(LocationRecord).where(
                LocationRecord.device_id == demo_dev.id,
                LocationRecord.is_simulated.is_(True),
            )
        )
        db.flush()

        # Copy the last 7 TRAIN days from SimulationGpsRecord shifted to end today (VN date)
        train_day_indices = [
            d.day_index
            for d in db.execute(
                select(SimulationDay)
                .where(SimulationDay.schedule_id == run.schedule_id, SimulationDay.split_role == "TRAIN")
                .order_by(SimulationDay.day_index.desc())
                .limit(7)
            ).scalars().all()
        ]
        train_day_indices.sort()
        if train_day_indices:
            vn_tz = timezone(timedelta(hours=7))
            today_vn = datetime.now(vn_tz).date()
            sim_locs_to_add = []
            max_shifted_ts = None
            for offset_from_start, d_idx in enumerate(train_day_indices):
                target_date = today_vn - timedelta(days=(len(train_day_indices) - 1 - offset_from_start))
                day_recs = list(
                    db.execute(
                        select(SimulationGpsRecord)
                        .where(SimulationGpsRecord.run_id == run.id, SimulationGpsRecord.day_index == d_idx)
                        .order_by(SimulationGpsRecord.virtual_ts.asc())
                    ).scalars().all()
                )
                for r in day_recs:
                    orig_vn = (r.virtual_ts.replace(tzinfo=timezone.utc) if r.virtual_ts.tzinfo is None else r.virtual_ts).astimezone(vn_tz)
                    shifted_vn = datetime(
                        target_date.year, target_date.month, target_date.day,
                        orig_vn.hour, orig_vn.minute, orig_vn.second, tzinfo=vn_tz,
                    )
                    shifted_utc = shifted_vn.astimezone(timezone.utc)
                    if max_shifted_ts is None or shifted_utc > max_shifted_ts:
                        max_shifted_ts = shifted_utc
                    sim_locs_to_add.append(
                        LocationRecord(
                            event_id=f"labdemo_{run.id[:8]}_{r.id}",
                            device_id=demo_dev.id,
                            source="routine_lab_sim",
                            latitude=r.latitude,
                            longitude=r.longitude,
                            accuracy_m=r.accuracy_m,
                            speed_mps=r.speed_mps,
                            heading_deg=r.heading_deg,
                            recorded_at=shifted_utc,
                            received_at=shifted_utc,
                            quality_status="GOOD" if r.accuracy_m <= 50 else "POOR",
                            is_outlier=bool(r.is_outlier),
                            is_simulated=True,
                        )
                    )
            if sim_locs_to_add:
                db.bulk_save_objects(sim_locs_to_add)
                demo_dev.last_seen_at = max_shifted_ts or utc_now()
                db.flush()
                StayPointService(db).sync_stay_points_for_range(
                    demo_dev,
                    datetime.now(timezone.utc) - timedelta(days=8),
                    datetime.now(timezone.utc) + timedelta(days=1),
                )

    db.commit()
    return {
        "device_id": demo_dev.id,
        "device_name": demo_dev.device_name,
        "places_synced": len(place_id_map),
        "routes_synced": routes_synced,
        "anomalies_synced": anomalies_synced,
        "routine_url": "/routine",
    }


def _get_or_create_demo_device(db: Session) -> Device:
    from app.utils.time_utils import utc_now

    demo_dev = db.execute(
        select(Device).where(Device.external_device_id == "LAB_ROUTINE_DEMO")
    ).scalar_one_or_none()
    if demo_dev is None:
        demo_dev = Device(
            external_device_id="LAB_ROUTINE_DEMO",
            device_name="Thiết bị Demo Thói quen (Lab)",
            device_type="simulator",
            source_type="simulated",
            is_active=True,
            is_simulated=True,
            last_seen_at=utc_now(),
        )
        db.add(demo_dev)
        db.flush()
    else:
        demo_dev.is_simulated = True
        demo_dev.is_active = True
        demo_dev.last_seen_at = utc_now()

    viewer_users = list(
        db.execute(select(User).where(User.role.in_(["admin", "caregiver"]))).scalars().all()
    )
    for u in viewer_users:
        existing_acc = db.execute(
            select(DeviceAccess).where(
                DeviceAccess.user_id == u.id,
                DeviceAccess.device_id == demo_dev.id,
            )
        ).scalar_one_or_none()
        if existing_acc is None:
            db.add(DeviceAccess(user_id=u.id, device_id=demo_dev.id, access_role="manager"))
        else:
            existing_acc.revoked_at = None
    db.commit()
    return demo_dev


@router.get("/demo-device")
def get_or_create_demo_device_endpoint(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """Returns the dedicated SIMULATED demo device (`LAB_ROUTINE_DEMO`) for live dual-tab demo streaming."""
    _require_admin(auth)
    dev = _get_or_create_demo_device(db)
    return {"device_id": dev.id, "device_name": dev.device_name, "is_simulated": True}


from pydantic import BaseModel as _BaseModel


class DemoAlertPayload(_BaseModel):
    device_id: Optional[str] = None
    alert_type: str
    severity: str = "WARNING"
    title: str
    message: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    deviation_polyline: Optional[List[List[float]]] = None


class QuickSeedRoutinePayload(_BaseModel):
    total_days: int = 30
    seed: int = 42


@router.post("/devices/{device_id}/quick-seed-routine")
def quick_seed_routine_for_sim_device(
    device_id: str,
    payload: QuickSeedRoutinePayload,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """
    One-click routine training (7 / 14 / 30 days) for ANY selected SIMULATED device on `/simulation`.
    - Strictly rejects real devices (`is_simulated=False`) with HTTP 400 (ZERO impact on 176 real iPhone records!).
    - Generates genuine OSM multi-day data, runs the 4 REAL Production Services in an isolated sandbox,
      syncs learned places, routes, patterns, anomalies, HOME geofence, SavedPlaces & 7-day activity history
      onto the selected simulated device, then cleans up temporary lab schedule/run rows.
    """
    import json as _json
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import delete as _sql_delete
    from app.models import ActivitySession, Geofence, LocationRecord, SavedPlace, StayPoint
    from app.schemas.scenario import WaypointSchema
    from app.services.familiar_place_service import get_or_create_profile_and_settings
    from app.services.routing_provider import resolve_route
    from app.services.stay_point_service import StayPointService
    from app.utils.geo import haversine_distance_m
    from app.utils.time_utils import utc_now

    if not auth.user or auth.user.role not in ("admin", "caregiver"):
        raise HTTPException(status_code=403, detail="Chỉ Người thân hoặc Quản trị viên mới được phép thao tác.")

    dev = db.get(Device, device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị mô phỏng.")
    if not dev.is_simulated:
        raise HTTPException(
            status_code=400,
            detail="Không được phép nạp dữ liệu mô phỏng vào thiết bị GPS thật!",
        )

    days_n = payload.total_days if payload.total_days in (7, 14, 30, 60) else 30
    lab_svc = RoutineLabService(db)
    profiles = lab_svc.ensure_starter_profiles()
    sim_profile = profiles[0]
    sim_places_meta = _json.loads(sim_profile.places_json or "[]")

    sched = lab_svc.generate_auto_schedule(
        AutoScheduleGenerateRequest(
            profile_id=sim_profile.id,
            name=f"QuickSeed {days_n}d ({dev.device_name})",
            total_days=days_n,
            start_date_vn="2026-11-01",
            seed=payload.seed,
            auto_inject_test_anomalies=True,
        )
    )
    run = lab_svc.run_accelerated_simulation(sched, RunSimulationRequest(speed_multiplier=120))
    ev = RoutineLabEvaluator(db).evaluate_run(
        run,
        EvaluateConfigSpec(
            config_name=f"QuickSeed {days_n} ngày (Phương án B)",
            target_split="TEST",
            new_place_long_stay_minutes=60,
            route_deviation_distance_m=180.0,
            route_deviation_min_samples=4,
            late_return_grace_minutes=45,
        ),
    )
    db.refresh(run)
    learned = _json.loads(run.learned_routine_json or "{}")
    ev_details = _json.loads(ev.details_json or "{}")

    # Sync learned RoutineProfile, FamiliarPlaces, RoutinePatterns, FamiliarRoutes & RoutineAnomalies onto `dev`
    rp, _settings_row = get_or_create_profile_and_settings(db, dev)
    db.flush()

    for old_an in db.execute(select(RoutineAnomaly).where(RoutineAnomaly.device_id == dev.id)).scalars().all():
        db.delete(old_an)
    for old_rt in db.execute(select(FamiliarRoute).where(FamiliarRoute.device_id == dev.id)).scalars().all():
        db.delete(old_rt)
    for old_pt in db.execute(select(RoutinePattern).where(RoutinePattern.profile_id == rp.id)).scalars().all():
        db.delete(old_pt)
    for old_fp in db.execute(select(FamiliarPlace).where(FamiliarPlace.device_id == dev.id)).scalars().all():
        db.delete(old_fp)
    db.flush()

    rp.is_simulated = True
    rp.status = learned.get("status", "ACTIVE" if days_n >= 14 else "LEARNING")
    rp.days_with_data = int(learned.get("train_days_used", days_n))
    rp.valid_trips_count = int(learned.get("valid_trips_count", 0))
    rp.valid_visits_count = int(learned.get("valid_visits_count", 0))
    rp.gps_completeness_ratio = float(learned.get("gps_completeness_ratio", 1.0))
    rp.schedule_stability_score = float(learned.get("schedule_stability_score", 0.8))
    rp.avg_daily_distance_m = float(learned.get("avg_daily_distance_m", 0.0))
    rp.typical_home_exit_min = learned.get("typical_exit_min")
    rp.typical_home_return_min = learned.get("typical_return_min")
    rp.typical_walking_hours_json = _json.dumps(learned.get("typical_walking_hours", []))
    rp.last_learned_at = utc_now()

    place_id_map = {}
    place_name_map = {}
    place_coord_map = {}
    for fp_data in learned.get("familiar_places", []):
        lat, lon = float(fp_data["lat"]), float(fp_data["lon"])
        label = fp_data.get("name") or "Địa điểm quen thuộc"
        category = fp_data.get("category") or "CUSTOM"
        row = FamiliarPlace(
            profile_id=rp.id,
            device_id=dev.id,
            name=label,
            category=category,
            status=fp_data.get("status", "FAMILIAR_PLACE"),
            center_latitude=lat,
            center_longitude=lon,
            radius_m=float(fp_data.get("radius_m", 60.0)),
            visit_count=int(fp_data.get("visits", 1)),
            distinct_days_count=int(fp_data.get("distinct_days", 1)),
            avg_duration_sec=float(fp_data.get("avg_duration_sec", 0.0)),
            confidence_score=float(fp_data.get("confidence_score", 0.5)),
            is_simulated=True,
        )
        db.add(row)
        db.flush()
        place_id_map[fp_data["id"]] = row.id
        place_name_map[fp_data["id"]] = label
        place_coord_map[fp_data["id"]] = (lat, lon)

    for pt in learned.get("routine_patterns", []):
        pid_ref = pt.get("familiar_place_id")
        resolved_pid = place_id_map.get(pid_ref) if pid_ref else None
        lbl = pt.get("label_vi", "Lịch trình quen thuộc")
        if pid_ref and pid_ref in place_name_map:
            fnm = place_name_map[pid_ref]
            lbl = f"Ở nhà ({fnm})" if pt.get("pattern_type") == "AT_HOME" else f"Ghé {fnm}"
        db.add(
            RoutinePattern(
                profile_id=rp.id,
                weekday=int(pt.get("weekday", -1)),
                start_minute=int(pt.get("start_minute", 360)),
                end_minute=int(pt.get("end_minute", 420)),
                pattern_type=pt.get("pattern_type", "PLACE_VISIT"),
                familiar_place_id=resolved_pid,
                label_vi=lbl,
                occurrence_count=int(pt.get("occurrence_count", 1)),
                avg_duration_min=float(pt.get("avg_duration_min", 20.0)),
                stability_score=float(pt.get("stability_score", 0.5)),
            )
        )

    routes_synced = 0
    for idx, rt in enumerate(learned.get("familiar_routes", [])):
        orig_name = place_name_map.get(rt.get("origin_id"), "Nhà riêng")
        dest_name = place_name_map.get(rt.get("dest_id"), f"Điểm đến #{idx + 1}")
        poly = rt.get("polyline", [])
        orig_coord = place_coord_map.get(rt.get("origin_id"))
        dest_coord = place_coord_map.get(rt.get("dest_id"))
        if orig_coord and dest_coord:
            try:
                routed = resolve_route(
                    waypoints=[
                        WaypointSchema(order=0, latitude=orig_coord[0], longitude=orig_coord[1], name=orig_name),
                        WaypointSchema(order=1, latitude=dest_coord[0], longitude=dest_coord[1], name=dest_name),
                    ],
                    movement_profile="walking",
                    provider="auto",
                    request_alternatives=False,
                )
                if routed.status == "ROUTED" and len(routed.geometry) >= 2:
                    poly = [[round(p[0], 6), round(p[1], 6)] for p in routed.geometry]
            except Exception:
                pass
        dist_m = sum(
            haversine_distance_m(poly[i - 1][0], poly[i - 1][1], poly[i][0], poly[i][1])
            for i in range(1, len(poly))
        )
        db.add(
            FamiliarRoute(
                profile_id=rp.id,
                device_id=dev.id,
                name=f"{orig_name} → {dest_name}",
                origin_place_id=place_id_map.get(rt.get("origin_id")),
                destination_place_id=place_id_map.get(rt.get("dest_id")),
                origin_name=orig_name,
                destination_name=dest_name,
                polyline_json=_json.dumps(poly),
                corridor_width_m=65.0,
                usage_count=int(rt.get("usage_count", 2)),
                distinct_days_count=int(rt.get("usage_count", 2)),
                avg_distance_m=round(dist_m, 1),
                avg_duration_sec=round(dist_m / 1.05, 1) if dist_m > 0 else 420.0,
                is_alternative=bool(rt.get("is_alternative", False)),
                is_familiar=True,
                is_simulated=True,
            )
        )
        routes_synced += 1

    anomalies_synced = 0
    title_map = {
        "UNUSUAL_LONG_STAY": "Dừng quá lâu tại địa điểm lạ (Mô phỏng)",
        "FAMILIAR_ROUTE_DEVIATION": "Đi lệch tuyến đường quen thuộc (Mô phỏng)",
        "UNUSUAL_RETURN_TIME": "Về nhà muộn bất thường (Mô phỏng)",
    }
    for idx, al in enumerate(ev_details.get("detected_alerts", [])):
        atype = al.get("alert_type", "UNUSUAL_LONG_STAY")
        det_iso = al.get("detected_at")
        try:
            det_dt = datetime.fromisoformat(det_iso.replace("Z", "+00:00")) if det_iso else utc_now()
        except Exception:
            det_dt = utc_now()
        db.add(
            RoutineAnomaly(
                dedup_key=f"qseed:{dev.id[:8]}:{run.id[:8]}:{idx}:{atype}",
                profile_id=rp.id,
                device_id=dev.id,
                anomaly_type=atype,
                severity="WARNING",
                score=int(al.get("score", 80)),
                alert_triggered=True,
                latitude=al.get("latitude"),
                longitude=al.get("longitude"),
                accuracy_m=8.0,
                title_vi=title_map.get(atype, f"Bất thường thói quen: {atype}"),
                explanation_vi=al.get("explanation_vi", "Phát hiện bất thường trên thiết bị mô phỏng."),
                signals_json=_json.dumps(
                    {
                        "gt_scenario": al.get("gt_scenario"),
                        "typical_return_str": learned.get("typical_return_str"),
                        "threshold_min": 60,
                    },
                    ensure_ascii=False,
                ),
                status="OPEN",
                detected_at=det_dt,
                is_simulated=True,
            )
        )
        anomalies_synced += 1

    # Sync HOME Geofence, SavedPlaces & 7-day activity history onto `dev` so `/map` works seamlessly
    existing_home = db.execute(
        select(Geofence).where(Geofence.device_id == dev.id, Geofence.is_primary_home.is_(True)).limit(1)
    ).scalar_one_or_none()
    if existing_home is None:
        db.add(
            Geofence(
                device_id=dev.id,
                name="Nhà riêng (Mô phỏng)",
                category="HOME",
                center_latitude=sim_profile.home_latitude,
                center_longitude=sim_profile.home_longitude,
                radius_m=sim_profile.home_radius_m,
                is_active=True,
                is_primary_home=True,
                alert_on_enter=False,
                alert_on_exit=False,
                prolonged_absence_enabled=False,
            )
        )
    db.execute(_sql_delete(SavedPlace).where(SavedPlace.device_id == dev.id))
    db.add(
        SavedPlace(
            device_id=dev.id,
            name="Nhà riêng",
            location_type="HOME",
            latitude=sim_profile.home_latitude,
            longitude=sim_profile.home_longitude,
            radius_m=sim_profile.home_radius_m,
        )
    )
    for mp in sim_places_meta:
        db.add(
            SavedPlace(
                device_id=dev.id,
                name=mp["name"],
                location_type=mp.get("category", "CUSTOM"),
                latitude=float(mp["latitude"]),
                longitude=float(mp["longitude"]),
                radius_m=65.0,
            )
        )

    db.execute(_sql_delete(StayPoint).where(StayPoint.device_id == dev.id))
    db.execute(_sql_delete(ActivitySession).where(ActivitySession.device_id == dev.id))
    db.execute(
        _sql_delete(LocationRecord).where(
            LocationRecord.device_id == dev.id,
            LocationRecord.is_simulated.is_(True),
        )
    )
    db.flush()

    train_day_indices = [
        d.day_index
        for d in db.execute(
            select(SimulationDay)
            .where(SimulationDay.schedule_id == run.schedule_id, SimulationDay.split_role == "TRAIN")
            .order_by(SimulationDay.day_index.desc())
            .limit(min(7, days_n))
        ).scalars().all()
    ]
    train_day_indices.sort()
    if train_day_indices:
        vn_tz = timezone(timedelta(hours=7))
        today_vn = datetime.now(vn_tz).date()
        sim_locs_to_add = []
        max_shifted_ts = None
        for offset_i, d_idx in enumerate(train_day_indices):
            target_date = today_vn - timedelta(days=(len(train_day_indices) - 1 - offset_i))
            day_recs = list(
                db.execute(
                    select(SimulationGpsRecord)
                    .where(SimulationGpsRecord.run_id == run.id, SimulationGpsRecord.day_index == d_idx)
                    .order_by(SimulationGpsRecord.virtual_ts.asc())
                ).scalars().all()
            )
            for r in day_recs:
                orig_vn = (
                    r.virtual_ts.replace(tzinfo=timezone.utc) if r.virtual_ts.tzinfo is None else r.virtual_ts
                ).astimezone(vn_tz)
                shifted_utc = datetime(
                    target_date.year, target_date.month, target_date.day,
                    orig_vn.hour, orig_vn.minute, orig_vn.second, tzinfo=vn_tz,
                ).astimezone(timezone.utc)
                if max_shifted_ts is None or shifted_utc > max_shifted_ts:
                    max_shifted_ts = shifted_utc
                sim_locs_to_add.append(
                    LocationRecord(
                        event_id=f"qseed_{dev.id[:6]}_{run.id[:6]}_{r.id}",
                        device_id=dev.id,
                        source="simulated",
                        latitude=r.latitude,
                        longitude=r.longitude,
                        accuracy_m=r.accuracy_m,
                        speed_mps=r.speed_mps,
                        heading_deg=r.heading_deg,
                        recorded_at=shifted_utc,
                        received_at=shifted_utc,
                        quality_status="GOOD" if r.accuracy_m <= 50 else "POOR",
                        is_outlier=bool(r.is_outlier),
                        is_simulated=True,
                    )
                )
        if sim_locs_to_add:
            db.bulk_save_objects(sim_locs_to_add)
            dev.last_seen_at = max_shifted_ts or utc_now()
            db.flush()
            StayPointService(db).sync_stay_points_for_range(
                dev,
                datetime.now(timezone.utc) - timedelta(days=8),
                datetime.now(timezone.utc) + timedelta(days=1),
            )

    db.commit()
    # Clean up temporary lab schedule/run so SQLite stays lean
    try:
        lab_svc.delete_schedule(sched.id)
    except Exception:
        pass

    return {
        "device_id": dev.id,
        "device_name": dev.device_name,
        "total_days": days_n,
        "profile_status": rp.status,
        "places_synced": len(place_id_map),
        "routes_synced": routes_synced,
        "anomalies_synced": anomalies_synced,
        "typical_exit_str": learned.get("typical_exit_str"),
        "typical_return_str": learned.get("typical_return_str"),
    }


@router.post("/demo-stream/alert")
async def emit_demo_sandbox_alert(
    payload: DemoAlertPayload,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """
    Emits a simulated routine violation alert for a SIMULATED device into the Central Alert System
    and RoutineAnomaly table, and broadcasts `ALERT_CREATED` over WebSocket so `/map`, `/routine`,
    `/alerts`, and the notification bell receive it in real time. Strictly rejects real devices!
    """
    import json as _json
    from uuid import uuid4
    from app.services.alert_service import AlertService
    from app.services.familiar_place_service import get_or_create_profile_and_settings
    from app.websocket.manager import ws_manager
    from app.utils.time_utils import utc_now

    if not auth.user or auth.user.role not in ("admin", "caregiver"):
        raise HTTPException(status_code=403, detail="Chỉ Người thân hoặc Quản trị viên mới được phép thao tác.")

    if payload.device_id:
        dev = db.get(Device, payload.device_id)
        if dev is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị mô phỏng.")
        if not dev.is_simulated:
            raise HTTPException(status_code=400, detail="Không được phép phát cảnh báo mô phỏng lên thiết bị GPS thật!")
    else:
        dev = _get_or_create_demo_device(db)

    alert_svc = AlertService(db)
    ev_id = f"demo-sandbox:{uuid4().hex[:12]}"
    mapped_alert_type = (
        "ROUTE_DEVIATION"
        if payload.alert_type in ("FAMILIAR_ROUTE_DEVIATION", "ROUTE_DEVIATION")
        else "UNUSUAL_ACTIVITY"
    )
    al, _is_new = alert_svc.create_alert(
        event_id=ev_id,
        device=dev,
        alert_type=mapped_alert_type,
        severity=payload.severity,
        title=f"[Mô phỏng] {payload.title}",
        message=payload.message,
        source_type="SYSTEM",
        latitude=payload.latitude,
        longitude=payload.longitude,
        accuracy_m=6.0,
        created_by="routine_sandbox_demo",
    )

    # Also log into RoutineAnomaly for this simulated device so /routine shows it cleanly
    rp, _ = get_or_create_profile_and_settings(db, dev)
    sig_data = {"demo_sandbox": True, "threshold_min": 60}
    if payload.deviation_polyline and len(payload.deviation_polyline) >= 2:
        sig_data["deviation_polyline"] = payload.deviation_polyline
    db.add(
        RoutineAnomaly(
            dedup_key=ev_id,
            profile_id=rp.id,
            device_id=dev.id,
            anomaly_type=payload.alert_type,
            severity=payload.severity,
            score=85,
            alert_triggered=True,
            alert_id=al.id,
            latitude=payload.latitude,
            longitude=payload.longitude,
            accuracy_m=6.0,
            title_vi=f"{payload.title} (Mô phỏng)",
            explanation_vi=payload.message,
            signals_json=_json.dumps(sig_data, ensure_ascii=False),
            status="OPEN",
            detected_at=utc_now(),
            is_simulated=True,
        )
    )
    db.commit()

    serialized = alert_svc.serialize_alerts([al])
    if serialized:
        s_al = serialized[0]
        await ws_manager.broadcast_event(
            device_id=dev.id,
            elderly_id=dev.external_device_id,
            user_id=auth.user.id if auth.user else None,
            event_type="ALERT_CREATED",
            event_id=s_al.event_id,
            payload={"alert": s_al.model_dump(mode="json")},
        )
        return {"ok": True, "alert_id": s_al.id, "device_id": dev.id}
    return {"ok": True, "alert_id": al.id, "device_id": dev.id}


# =============================================================================
# PHASE 8.1 – REAL GPS REPLAY, FAULT INJECTION & SHADOW MODE (ADMIN ONLY)
# =============================================================================
from pydantic import BaseModel as _Phase81BaseModel, Field as _Phase81Field


class RealGpsFaultConfigPayload(_Phase81BaseModel):
    enabled: bool = False
    seed: int = 20260801
    position_noise_m: float = 0.0
    stationary_drift_m: float = 0.0
    jump_rate: float = 0.0
    jump_distance_m: float = 450.0
    signal_loss_gap_minutes: int = 0
    downsample_step: int = 1
    uneven_drop_rate: float = 0.0
    out_of_order_rate: float = 0.0
    duplicate_event_rate: float = 0.0
    strip_accuracy: bool = False
    strip_speed: bool = False
    strip_heading: bool = False
    simulate_backend_restart: bool = False


class RealGpsReplayRequest(_Phase81BaseModel):
    dataset_id: str = "geolife_153"
    max_days: int = 30
    train_days: int = 14
    val_days: int = 7
    replay_mode: str = "virtual_time"
    min_interval_sec: float = 60.0
    include_controlled_eval_events: bool = True
    fault_config: RealGpsFaultConfigPayload = _Phase81Field(default_factory=RealGpsFaultConfigPayload)


class ShadowModeEvaluateRequest(_Phase81BaseModel):
    device_id: str
    lookback_hours: int = 24


class ShadowModeFeedbackRequest(_Phase81BaseModel):
    prediction_id: str
    device_id: str
    anomaly_type: str
    verdict: str  # TRUE_POSITIVE | FALSE_POSITIVE | UNCERTAIN
    notes: str = ""


@router.get("/real-gps/datasets")
def list_real_gps_datasets_endpoint(auth: AuthContext = Depends(get_auth_context)):
    """Stage I – Dataset Manager: list verified real GPS datasets (GeoLife, iPhone VN, Hanoi GPX)."""
    _require_admin(auth)
    from app.services.real_gps_replay_service import list_available_real_datasets

    return {"datasets": list_available_real_datasets()}


@router.post("/real-gps/replay")
def run_real_gps_replay_endpoint(
    payload: RealGpsReplayRequest,
    auth: AuthContext = Depends(get_auth_context),
):
    """
    Stage I – Real GPS Replay & Fault Injection Benchmark:
    Runs real GPS trajectories through ALL Production Services in an isolated in-memory sandbox
    (zero writes to production SQLite, zero real Web Push).
    """
    _require_admin(auth)
    from dataclasses import asdict
    from app.services.real_gps_replay_service import (
        FaultInjectionConfig,
        run_real_gps_replay_benchmark,
    )

    fcfg = FaultInjectionConfig(**payload.fault_config.model_dump())
    try:
        summary = run_real_gps_replay_benchmark(
            payload.dataset_id,
            max_days=max(1, min(60, payload.max_days)),
            train_days=max(1, min(45, payload.train_days)),
            val_days=max(0, min(14, payload.val_days)),
            replay_mode=payload.replay_mode,
            fault_config=fcfg,
            include_controlled_eval_events=payload.include_controlled_eval_events,
            min_interval_sec=max(5.0, min(300.0, payload.min_interval_sec)),
        )
        return asdict(summary)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/shadow-mode/evaluate")
def shadow_mode_evaluate_real_device(
    payload: ShadowModeEvaluateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """
    Stage J – Shadow Mode for real iPhone/Android GPS testing:
    Evaluates a real device's recent GPS through Production Services in read-only shadow mode
    (records predicted anomalies for tester verification WITHOUT sending caregiver alerts or Web Push).
    """
    _require_admin(auth)
    import json as _json
    import os as _os
    from uuid import uuid4
    from app.services.familiar_place_service import FamiliarPlaceService, get_or_create_profile_and_settings
    from app.services.familiar_route_service import FamiliarRouteService
    from app.services.routine_learning_service import RoutineLearningService
    from app.utils.time_utils import ensure_utc, utc_now

    dev = db.get(Device, payload.device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị.")

    now = utc_now()
    since = now - timedelta(hours=max(1, min(168, payload.lookback_hours)))
    locs = list(
        db.execute(
            select(LocationRecord)
            .where(
                LocationRecord.device_id == dev.id,
                LocationRecord.recorded_at >= since,
                LocationRecord.is_outlier.is_(False),
            )
            .order_by(LocationRecord.recorded_at.asc())
        ).scalars().all()
    )
    profile, settings = get_or_create_profile_and_settings(db, dev)
    fp_svc = FamiliarPlaceService(db)
    fr_svc = FamiliarRouteService(db)

    predictions: List[Dict[str, Any]] = []
    # Shadow-evaluate points without writing to Alert table or dispatching Web Push!
    for loc in locs[-50:]:
        rec_ts = ensure_utc(loc.recorded_at) or now
        if loc.accuracy_m is not None and loc.accuracy_m > settings.max_accuracy_m:
            continue
        matched_place, _ = fp_svc.find_matching_place(profile.id, loc.latitude, loc.longitude, loc.accuracy_m)
        nearest_r, dist_m = fr_svc.min_distance_to_known_routes(profile.id, loc.latitude, loc.longitude)
        if nearest_r is not None and dist_m > settings.route_deviation_distance_m and matched_place is None:
            predictions.append(
                {
                    "prediction_id": f"shadow-{uuid4().hex[:10]}",
                    "device_id": dev.id,
                    "anomaly_type": "FAMILIAR_ROUTE_DEVIATION",
                    "predicted_at": rec_ts.isoformat(),
                    "latitude": loc.latitude,
                    "longitude": loc.longitude,
                    "accuracy_m": loc.accuracy_m,
                    "detail": f"Cách tuyến quen '{nearest_r.name}' {dist_m:.0f} m (Shadow Mode — không gửi cảnh báo người thân).",
                    "caregiver_notified": False,
                    "web_push_sent": False,
                }
            )
            break

    log_dir = _os.path.abspath(_os.path.join(_os.path.dirname(__file__), "..", "..", "..", "data"))
    _os.makedirs(log_dir, exist_ok=True)
    log_path = _os.path.join(log_dir, "shadow_mode_predictions.jsonl")
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(
            _json.dumps(
                {
                    "evaluated_at": now.isoformat(),
                    "device_id": dev.id,
                    "is_simulated": bool(dev.is_simulated),
                    "points_inspected": len(locs),
                    "profile_status": profile.status,
                    "predictions_count": len(predictions),
                },
                ensure_ascii=False,
            )
            + "\n"
        )

    return {
        "shadow_mode": True,
        "device_id": dev.id,
        "device_name": dev.device_name,
        "profile_status": profile.status,
        "points_inspected": len(locs),
        "caregiver_alerts_sent": 0,
        "web_push_sent": 0,
        "predictions": predictions,
    }


@router.post("/shadow-mode/feedback")
def shadow_mode_record_feedback(
    payload: ShadowModeFeedbackRequest,
    auth: AuthContext = Depends(get_auth_context),
):
    """Stage J – Record tester verification (TRUE_POSITIVE / FALSE_POSITIVE / UNCERTAIN) for Shadow Mode."""
    _require_admin(auth)
    import json as _json
    import os as _os
    from app.utils.time_utils import utc_now

    if payload.verdict not in ("TRUE_POSITIVE", "FALSE_POSITIVE", "UNCERTAIN"):
        raise HTTPException(status_code=400, detail="verdict phải là TRUE_POSITIVE, FALSE_POSITIVE hoặc UNCERTAIN.")

    log_dir = _os.path.abspath(_os.path.join(_os.path.dirname(__file__), "..", "..", "..", "data"))
    _os.makedirs(log_dir, exist_ok=True)
    log_path = _os.path.join(log_dir, "shadow_mode_feedback.jsonl")
    entry = {
        "recorded_at": utc_now().isoformat(),
        "tester": auth.user.username if auth.user else "admin",
        "prediction_id": payload.prediction_id,
        "device_id": payload.device_id,
        "anomaly_type": payload.anomaly_type,
        "verdict": payload.verdict,
        "notes": payload.notes,
    }
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(_json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, "entry": entry}
