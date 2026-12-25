from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import ActivitySession, SavedPlace, StayPoint
from app.schemas.activity import (
    ActivitySessionResponse,
    CurrentActivityResponse,
    DailyActivitySummaryResponse,
    SavedPlaceCreateRequest,
    SavedPlaceResponse,
    SavedPlaceUpdateRequest,
    StayPointResponse,
    StayPointUpdateRequest,
    WeeklyActivitySummaryResponse,
)
from app.services.activity_recognition_service import ActivitySessionService
from app.services.auth_service import AuthContext, check_device_permission, get_auth_context
from app.services.daily_activity_service import VN_TZ, DailyActivityService, vn_day_bounds_utc
from app.services.stay_point_service import StayPointService

router = APIRouter(prefix="/api/v1/gps/activity", tags=["Smart Activity Monitoring (Phase 6)"])


def _parse_vn_date(date_str: Optional[str]) -> date:
    if not date_str:
        return datetime.now(VN_TZ).date()
    try:
        return date.fromisoformat(date_str)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Định dạng ngày không hợp lệ (cần YYYY-MM-DD).",
        ) from exc


@router.get("/devices/{device_id}/current", response_model=CurrentActivityResponse)
def get_current_activity(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    return ActivitySessionService(db).get_current_activity(device)


@router.get("/devices/{device_id}/sessions", response_model=List[ActivitySessionResponse])
def list_activity_sessions(
    device_id: str,
    date_vn: Optional[str] = Query(None, description="Ngày theo giờ Việt Nam (YYYY-MM-DD)"),
    limit: int = Query(100, ge=1, le=500),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    act_svc = ActivitySessionService(db)
    stmt = select(ActivitySession).where(ActivitySession.device_id == device.id)
    if date_vn:
        d = _parse_vn_date(date_vn)
        s_utc, e_utc = vn_day_bounds_utc(d)
        stmt = stmt.where(ActivitySession.started_at >= s_utc - timedelta(days=1), ActivitySession.started_at < e_utc)
    rows = list(db.execute(stmt.order_by(ActivitySession.started_at.desc()).limit(limit)).scalars().all())
    return [act_svc.serialize_session(r) for r in rows]


@router.get("/devices/{device_id}/daily", response_model=DailyActivitySummaryResponse)
def get_daily_activity(
    device_id: str,
    date_vn: Optional[str] = Query(None, description="Ngày theo giờ Việt Nam (YYYY-MM-DD)"),
    include_elderly_devices: bool = Query(False, description="Gộp chống trùng nhiều thiết bị cùng elderly_id"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    target = _parse_vn_date(date_vn)
    return DailyActivityService(db).get_daily_summary(
        device, target, include_elderly_devices=include_elderly_devices
    )


@router.get("/devices/{device_id}/weekly", response_model=WeeklyActivitySummaryResponse)
def get_weekly_activity(
    device_id: str,
    end_date_vn: Optional[str] = Query(None, description="Ngày kết thúc tuần (YYYY-MM-DD, giờ VN)"),
    include_elderly_devices: bool = Query(False),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    target = _parse_vn_date(end_date_vn)
    return DailyActivityService(db).get_weekly_summary(
        device, target, include_elderly_devices=include_elderly_devices
    )


@router.get("/devices/{device_id}/stay-points", response_model=List[StayPointResponse])
def list_stay_points(
    device_id: str,
    date_vn: Optional[str] = Query(None, description="Ngày theo giờ Việt Nam (YYYY-MM-DD)"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    target = _parse_vn_date(date_vn)
    s_utc, e_utc = vn_day_bounds_utc(target)
    svc = StayPointService(db)
    rows = svc.sync_stay_points_for_range(device, s_utc, e_utc)
    return [svc.serialize_stay_point(r) for r in rows]


@router.patch("/stay-points/{stay_point_id}", response_model=StayPointResponse)
def update_stay_point(
    stay_point_id: str,
    payload: StayPointUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    sp = db.get(StayPoint, stay_point_id)
    if not sp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy điểm dừng.")
    check_device_permission(db, auth, sp.device_id, "manage")
    svc = StayPointService(db)
    updated = svc.update_stay_point(sp, payload, actor_user_id=auth.user.id if auth.user else None)
    return svc.serialize_stay_point(updated)


@router.get("/devices/{device_id}/places", response_model=List[SavedPlaceResponse])
def list_saved_places(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    svc = StayPointService(db)
    rows = list(
        db.execute(select(SavedPlace).where(SavedPlace.device_id == device.id).order_by(SavedPlace.created_at.desc()))
        .scalars()
        .all()
    )
    return [svc.serialize_saved_place(r) for r in rows]


@router.post("/places", response_model=SavedPlaceResponse, status_code=status.HTTP_201_CREATED)
def create_saved_place(
    payload: SavedPlaceCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, payload.device_id, "manage")
    svc = StayPointService(db)
    place = svc.create_saved_place(device, payload, actor_user_id=auth.user.id if auth.user else None)
    return svc.serialize_saved_place(place)


@router.patch("/places/{place_id}", response_model=SavedPlaceResponse)
def update_saved_place(
    place_id: str,
    payload: SavedPlaceUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    place = db.get(SavedPlace, place_id)
    if not place:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy địa điểm quen thuộc.")
    check_device_permission(db, auth, place.device_id, "manage")
    svc = StayPointService(db)
    updated = svc.update_saved_place(place, payload)
    return svc.serialize_saved_place(updated)


@router.delete("/places/{place_id}")
def delete_saved_place(
    place_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    place = db.get(SavedPlace, place_id)
    if not place:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy địa điểm quen thuộc.")
    check_device_permission(db, auth, place.device_id, "manage")
    db.delete(place)
    db.commit()
    return {"deleted": True, "place_id": place_id}
