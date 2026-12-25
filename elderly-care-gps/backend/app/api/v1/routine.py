"""
Phase 7 – Smart Routine & Location Intelligence REST API.

All endpoints enforce JWT + `check_device_permission` (RBAC & elderly_id data isolation).
Simulated devices are strictly isolated from real routine profiles.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import (
    Device,
    FamiliarPlace,
    FamiliarRoute,
    RoutineAnomaly,
)
from app.schemas.routine import (
    AnomalyFeedbackRequest,
    FamiliarPlaceResponse,
    FamiliarPlaceUpdateRequest,
    FamiliarRouteResponse,
    PlaceVisitResponse,
    RoutineAlertSettingResponse,
    RoutineAlertSettingUpdateRequest,
    RoutineAnomalyResponse,
    RoutineOverviewResponse,
    RoutineProfileResponse,
)
from app.services.auth_service import AuthContext, check_device_permission, get_auth_context
from app.services.familiar_place_service import FamiliarPlaceService, get_or_create_profile_and_settings
from app.services.familiar_route_service import FamiliarRouteService
from app.services.routine_anomaly_service import RoutineAnomalyService
from app.services.routine_learning_service import RoutineLearningService

router = APIRouter(prefix="/api/v1/gps/routine", tags=["Smart Routine & Location Intelligence"])


def _require_manage_role(auth: AuthContext) -> None:
    if not auth.user or auth.user.role not in ("caregiver", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chỉ tài khoản Người thân hoặc Quản trị viên mới có quyền chỉnh sửa thói quen và địa điểm.",
        )


@router.get("/devices/{device_id}/overview", response_model=RoutineOverviewResponse)
def get_routine_overview(
    device_id: str,
    refresh: bool = Query(False, description="Tự động đồng bộ & học lại hồ sơ trước khi trả về"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    learn_svc = RoutineLearningService(db)
    fp_svc = FamiliarPlaceService(db)
    route_svc = FamiliarRouteService(db)
    anom_svc = RoutineAnomalyService(db)

    profile, settings = get_or_create_profile_and_settings(db, device)
    if refresh or profile.last_learned_at is None:
        profile = learn_svc.recompute_profile(device)
        route_svc.sync_routes_from_history(device)
        profile, settings = get_or_create_profile_and_settings(db, device)

    all_places = list(
        db.execute(
            select(FamiliarPlace)
            .where(FamiliarPlace.profile_id == profile.id)
            .order_by(FamiliarPlace.visit_count.desc(), FamiliarPlace.last_seen_at.desc())
        ).scalars().all()
    )
    familiar_places = [
        fp_svc.serialize_place(p)
        for p in all_places
        if p.status in ("FAMILIAR_PLACE", "CONFIRMED_PLACE")
    ]
    new_places = [
        fp_svc.serialize_place(p)
        for p in all_places
        if p.status in ("NEW_PLACE", "CANDIDATE_PLACE", "LEARNING_PLACE", "IGNORED_PLACE")
    ]

    routes = list(
        db.execute(
            select(FamiliarRoute)
            .where(FamiliarRoute.profile_id == profile.id)
            .order_by(FamiliarRoute.usage_count.desc(), FamiliarRoute.last_used_at.desc())
        ).scalars().all()
    )
    anomalies = list(
        db.execute(
            select(RoutineAnomaly)
            .where(RoutineAnomaly.profile_id == profile.id)
            .order_by(RoutineAnomaly.detected_at.desc())
            .limit(40)
        ).scalars().all()
    )
    visits = fp_svc.list_visits(profile.id, limit=40)

    return RoutineOverviewResponse(
        profile=learn_svc.serialize_profile(profile),
        settings=anom_svc.serialize_settings(settings),
        familiar_places=familiar_places,
        new_places=new_places,
        familiar_routes=[route_svc.serialize_route(r) for r in routes],
        recent_anomalies=[anom_svc.serialize_anomaly(a) for a in anomalies],
        recent_visits=visits,
    )


@router.post("/devices/{device_id}/recompute", response_model=RoutineProfileResponse)
def recompute_routine(
    device_id: str,
    lookback_days: int = Query(30, ge=1, le=90),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    learn_svc = RoutineLearningService(db)
    profile = learn_svc.recompute_profile(device, lookback_days=lookback_days)
    FamiliarRouteService(db).sync_routes_from_history(device, lookback_days=lookback_days)
    return learn_svc.serialize_profile(profile)


@router.get("/devices/{device_id}/places", response_model=List[FamiliarPlaceResponse])
def list_familiar_places(
    device_id: str,
    status_filter: Optional[str] = Query(None),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    profile, _ = get_or_create_profile_and_settings(db, device)
    stmt = select(FamiliarPlace).where(FamiliarPlace.profile_id == profile.id)
    if status_filter:
        stmt = stmt.where(FamiliarPlace.status == status_filter)
    rows = list(db.execute(stmt.order_by(FamiliarPlace.visit_count.desc())).scalars().all())
    fp_svc = FamiliarPlaceService(db)
    return [fp_svc.serialize_place(p) for p in rows]


@router.patch("/places/{place_id}", response_model=FamiliarPlaceResponse)
def update_familiar_place(
    place_id: str,
    payload: FamiliarPlaceUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_manage_role(auth)
    place = db.get(FamiliarPlace, place_id)
    if place is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy địa điểm.")
    check_device_permission(db, auth, place.device_id, "view")
    fp_svc = FamiliarPlaceService(db)
    updated = fp_svc.update_place(place, payload, user_id=auth.user.id if auth.user else None)
    return fp_svc.serialize_place(updated)


@router.get("/devices/{device_id}/visits", response_model=List[PlaceVisitResponse])
def list_place_visits(
    device_id: str,
    place_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=300),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    profile, _ = get_or_create_profile_and_settings(db, device)
    return FamiliarPlaceService(db).list_visits(profile.id, place_id=place_id, limit=limit)


@router.get("/devices/{device_id}/routes", response_model=List[FamiliarRouteResponse])
def list_familiar_routes(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    profile, _ = get_or_create_profile_and_settings(db, device)
    rows = list(
        db.execute(
            select(FamiliarRoute)
            .where(FamiliarRoute.profile_id == profile.id)
            .order_by(FamiliarRoute.usage_count.desc())
        ).scalars().all()
    )
    route_svc = FamiliarRouteService(db)
    return [route_svc.serialize_route(r) for r in rows]


@router.get("/devices/{device_id}/anomalies", response_model=List[RoutineAnomalyResponse])
def list_routine_anomalies(
    device_id: str,
    alerts_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    profile, _ = get_or_create_profile_and_settings(db, device)
    stmt = select(RoutineAnomaly).where(RoutineAnomaly.profile_id == profile.id)
    if alerts_only:
        stmt = stmt.where(RoutineAnomaly.alert_triggered.is_(True))
    rows = list(db.execute(stmt.order_by(RoutineAnomaly.detected_at.desc()).limit(limit)).scalars().all())
    anom_svc = RoutineAnomalyService(db)
    return [anom_svc.serialize_anomaly(a) for a in rows]


@router.post("/anomalies/{anomaly_id}/feedback", response_model=RoutineAnomalyResponse)
def submit_anomaly_feedback(
    anomaly_id: str,
    payload: AnomalyFeedbackRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_manage_role(auth)
    anom = db.get(RoutineAnomaly, anomaly_id)
    if anom is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy sự kiện bất thường.")
    check_device_permission(db, auth, anom.device_id, "view")
    anom_svc = RoutineAnomalyService(db)
    updated = anom_svc.submit_feedback(anom, payload, user_id=auth.user.id if auth.user else None)
    return anom_svc.serialize_anomaly(updated)


@router.get("/devices/{device_id}/settings", response_model=RoutineAlertSettingResponse)
def get_routine_settings(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    _, settings = get_or_create_profile_and_settings(db, device)
    return RoutineAnomalyService(db).serialize_settings(settings)


@router.patch("/devices/{device_id}/settings", response_model=RoutineAlertSettingResponse)
def update_routine_settings(
    device_id: str,
    payload: RoutineAlertSettingUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_manage_role(auth)
    device = check_device_permission(db, auth, device_id, "view")
    _, settings = get_or_create_profile_and_settings(db, device)
    anom_svc = RoutineAnomalyService(db)
    updated = anom_svc.update_settings(settings, payload)
    return anom_svc.serialize_settings(updated)
