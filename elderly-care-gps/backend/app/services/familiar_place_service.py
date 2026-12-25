"""
Phase 7.1 – Familiar Places & Visit History Service.

Reuses Phase 6 `StayPoint` / `StayPointService`, `SavedPlace`, and `Geofence` without duplicating
stay-point detection. Performs accuracy-aware spatial clustering (DBSCAN-style neighborhood merge)
to group recurring stay points into persistent `FamiliarPlace` entities with lifecycle:
  NEW_PLACE -> CANDIDATE_PLACE -> LEARNING_PLACE -> FAMILIAR_PLACE -> CONFIRMED_PLACE / IGNORED_PLACE.

Strict guarantees:
- Simulated devices use isolated `sim:*` profiles and NEVER touch real `real:*` profiles.
- Different `elderly_id`s NEVER share place clusters.
- A single noisy GPS point NEVER creates a place; only verified StayPoints (>= min_duration) do.
- Default familiar promotion requires >= 3 visits across >= 2 distinct Vietnam-timezone days (configurable).
"""
from datetime import datetime, timedelta, timezone
import math
import statistics
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Device,
    FamiliarPlace,
    Geofence,
    PlaceVisit,
    RoutineAlertSetting,
    RoutineProfile,
    SavedPlace,
    StayPoint,
)
from app.schemas.routine import (
    FamiliarPlaceResponse,
    FamiliarPlaceUpdateRequest,
    PlaceVisitResponse,
)
from app.services.stay_point_service import StayPointService
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

VN_TZ = timezone(timedelta(hours=7))

PLACE_STATUS_LABELS_VI: Dict[str, str] = {
    "NEW_PLACE": "Địa điểm mới",
    "CANDIDATE_PLACE": "Đang ghi nhận",
    "LEARNING_PLACE": "Đang học thói quen",
    "FAMILIAR_PLACE": "Địa điểm quen thuộc",
    "CONFIRMED_PLACE": "Người thân đã xác nhận",
    "IGNORED_PLACE": "Đã loại trừ",
}


def make_profile_key(device: Device) -> str:
    prefix = "sim" if bool(device.is_simulated) else "real"
    scope = device.external_device_id.strip() if device.external_device_id else device.id
    return f"{prefix}:{scope}"


def format_minute_of_day(minute: Optional[int]) -> Optional[str]:
    if minute is None:
        return None
    m = int(minute) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def vn_minute_of_day(dt: datetime) -> int:
    local = (ensure_utc(dt) or dt).astimezone(VN_TZ)
    return local.hour * 60 + local.minute


def vn_date_key(dt: datetime) -> str:
    return (ensure_utc(dt) or dt).astimezone(VN_TZ).strftime("%Y-%m-%d")


def vn_weekday(dt: datetime) -> int:
    return (ensure_utc(dt) or dt).astimezone(VN_TZ).weekday()


def circular_mean_and_std_minutes(minutes: List[int]) -> Tuple[Optional[int], Optional[float]]:
    """Compute circular mean & std (in minutes) across 0..1439 so 23:50 and 00:10 average to 00:00."""
    if not minutes:
        return None, None
    angles = [2.0 * math.pi * (m % 1440) / 1440.0 for m in minutes]
    sin_avg = sum(math.sin(a) for a in angles) / len(angles)
    cos_avg = sum(math.cos(a) for a in angles) / len(angles)
    mean_angle = math.atan2(sin_avg, cos_avg)
    if mean_angle < 0:
        mean_angle += 2.0 * math.pi
    mean_min = int(round((mean_angle / (2.0 * math.pi)) * 1440.0)) % 1440
    r_len = min(1.0, max(1e-6, math.hypot(sin_avg, cos_avg)))
    circ_std_rad = math.sqrt(max(0.0, -2.0 * math.log(r_len)))
    std_min = round(circ_std_rad * (1440.0 / (2.0 * math.pi)), 1)
    return mean_min, std_min


def get_or_create_profile_and_settings(db: Session, device: Device) -> Tuple[RoutineProfile, RoutineAlertSetting]:
    pkey = make_profile_key(device)
    profile = db.execute(
        select(RoutineProfile).where(RoutineProfile.profile_key == pkey)
    ).scalar_one_or_none()
    if profile is None:
        profile = RoutineProfile(
            profile_key=pkey,
            elderly_id=device.external_device_id,
            device_id=device.id,
            is_simulated=bool(device.is_simulated),
            status="COLLECTING",
        )
        db.add(profile)
        db.flush()

    settings = db.execute(
        select(RoutineAlertSetting).where(RoutineAlertSetting.profile_id == profile.id)
    ).scalar_one_or_none()
    if settings is None:
        settings = RoutineAlertSetting(profile_id=profile.id)
        db.add(settings)
        db.flush()
    return profile, settings


def get_profile_device_ids(db: Session, device: Device) -> List[str]:
    """Return all device IDs belonging to the same elderly_id & simulation isolation flag."""
    if not device.external_device_id:
        return [device.id]
    rows = list(
        db.execute(
            select(Device.id).where(
                Device.external_device_id == device.external_device_id,
                Device.is_simulated.is_(bool(device.is_simulated)),
            )
        ).scalars().all()
    )
    return rows if rows else [device.id]


class FamiliarPlaceService:
    def __init__(self, db: Session):
        self.db = db

    def _compute_status(
        self,
        current_status: str,
        visit_count: int,
        distinct_days: int,
        avg_quality: float,
        settings: RoutineAlertSetting,
        linked_geofence_or_saved: bool = False,
    ) -> str:
        # Caregiver explicit decisions are always preserved
        if current_status in ("CONFIRMED_PLACE", "IGNORED_PLACE"):
            return current_status
        if linked_geofence_or_saved:
            return "CONFIRMED_PLACE"
        if (
            visit_count >= settings.familiar_min_visits
            and distinct_days >= settings.familiar_min_days
            and avg_quality >= 0.45
        ):
            return "FAMILIAR_PLACE"
        if distinct_days >= 2 or visit_count >= 2:
            return "LEARNING_PLACE" if distinct_days >= 2 else "CANDIDATE_PLACE"
        return "NEW_PLACE"

    def _compute_confidence(
        self,
        visit_count: int,
        distinct_days: int,
        avg_quality: float,
        status: str,
    ) -> float:
        if status == "CONFIRMED_PLACE":
            return 1.0
        if status == "IGNORED_PLACE":
            return 0.0
        visit_factor = min(1.0, visit_count / 5.0)
        day_factor = min(1.0, distinct_days / 4.0)
        return round(max(0.1, min(0.95, 0.45 * visit_factor + 0.35 * day_factor + 0.20 * avg_quality)), 3)

    def sync_from_stay_points(
        self,
        device: Device,
        lookback_days: int = 45,
        now_utc: Optional[datetime] = None,
    ) -> List[FamiliarPlace]:
        """
        Sync Phase 6 StayPoints (reusing StayPointService) into Phase 7 FamiliarPlaces & PlaceVisits.
        Uses accuracy-aware DBSCAN-like spatial merge radius so GPS jitter never splits a real place.
        """
        now = ensure_utc(now_utc) or datetime.now(timezone.utc)
        start_utc = now - timedelta(days=lookback_days)
        profile, settings = get_or_create_profile_and_settings(self.db, device)
        dev_ids = get_profile_device_ids(self.db, device)

        # Ensure Phase 6 stay_points are up to date for this device
        stay_svc = StayPointService(self.db)
        for did in dev_ids:
            dev_obj = self.db.get(Device, did)
            if dev_obj is not None:
                stay_svc.sync_stay_points_for_range(dev_obj, start_utc, now)

        # Seed existing active Geofences & SavedPlaces so HOME / Hospital / Park are recognized immediately
        geofences = list(
            self.db.execute(
                select(Geofence).where(Geofence.device_id.in_(dev_ids), Geofence.is_active.is_(True))
            ).scalars().all()
        )
        saved_places = list(
            self.db.execute(
                select(SavedPlace).where(SavedPlace.device_id.in_(dev_ids))
            ).scalars().all()
        )
        existing_places = list(
            self.db.execute(
                select(FamiliarPlace).where(FamiliarPlace.profile_id == profile.id)
            ).scalars().all()
        )

        # Ensure each active Geofence has a CONFIRMED_PLACE anchor
        for gf in geofences:
            matched = next((p for p in existing_places if p.geofence_id == gf.id), None)
            if matched is None:
                matched = next(
                    (
                        p
                        for p in existing_places
                        if haversine_distance_m(p.center_latitude, p.center_longitude, gf.center_latitude, gf.center_longitude)
                        <= max(60.0, min(120.0, gf.radius_m))
                    ),
                    None,
                )
            if matched is None:
                fp = FamiliarPlace(
                    profile_id=profile.id,
                    elderly_id=device.external_device_id,
                    device_id=gf.device_id,
                    name=gf.name,
                    category=gf.category,
                    status="CONFIRMED_PLACE",
                    center_latitude=gf.center_latitude,
                    center_longitude=gf.center_longitude,
                    radius_m=max(45.0, min(150.0, gf.radius_m)),
                    visit_count=0,
                    distinct_days_count=0,
                    avg_duration_sec=0.0,
                    confidence_score=1.0,
                    geofence_id=gf.id,
                    is_simulated=bool(device.is_simulated),
                )
                self.db.add(fp)
                self.db.flush()
                existing_places.append(fp)
            else:
                matched.geofence_id = gf.id
                if matched.status != "IGNORED_PLACE":
                    matched.status = "CONFIRMED_PLACE"
                    matched.name = gf.name
                    matched.category = gf.category

        # Ensure each SavedPlace has a CONFIRMED_PLACE anchor
        for sp_saved in saved_places:
            matched = next((p for p in existing_places if p.saved_place_id == sp_saved.id), None)
            if matched is None:
                matched = next(
                    (
                        p
                        for p in existing_places
                        if haversine_distance_m(
                            p.center_latitude, p.center_longitude, sp_saved.latitude, sp_saved.longitude
                        )
                        <= max(55.0, sp_saved.radius_m)
                    ),
                    None,
                )
            if matched is None:
                fp = FamiliarPlace(
                    profile_id=profile.id,
                    elderly_id=device.external_device_id,
                    device_id=sp_saved.device_id,
                    name=sp_saved.name,
                    category=sp_saved.location_type,
                    status="CONFIRMED_PLACE",
                    center_latitude=sp_saved.latitude,
                    center_longitude=sp_saved.longitude,
                    radius_m=max(45.0, min(120.0, sp_saved.radius_m)),
                    visit_count=0,
                    distinct_days_count=0,
                    avg_duration_sec=0.0,
                    confidence_score=1.0,
                    saved_place_id=sp_saved.id,
                    is_simulated=bool(device.is_simulated),
                )
                self.db.add(fp)
                self.db.flush()
                existing_places.append(fp)
            else:
                matched.saved_place_id = sp_saved.id
                if matched.status != "IGNORED_PLACE":
                    matched.status = "CONFIRMED_PLACE"
                    matched.name = sp_saved.name
                    matched.category = sp_saved.location_type

        # Fetch all StayPoints in window for this profile's devices
        stay_points = list(
            self.db.execute(
                select(StayPoint)
                .where(
                    StayPoint.device_id.in_(dev_ids),
                    StayPoint.arrival_time >= start_utc,
                )
                .order_by(StayPoint.arrival_time.asc())
            ).scalars().all()
        )

        # Link each StayPoint to an existing FamiliarPlace cluster or create a new NEW_PLACE cluster
        for st in stay_points:
            if st.observed_duration_sec < 180.0:
                continue  # Ignore ultra-short stops

            existing_visit = self.db.execute(
                select(PlaceVisit).where(PlaceVisit.stay_point_id == st.id)
            ).scalar_one_or_none()
            if existing_visit is not None:
                # Refresh ongoing duration if stay point grew
                existing_visit.departure_time = st.departure_time
                existing_visit.observed_duration_sec = st.observed_duration_sec
                existing_visit.signal_gap_sec = st.signal_gap_sec
                continue

            # Find nearest FamiliarPlace within accuracy-aware cluster radius
            best_place: Optional[FamiliarPlace] = None
            best_dist = float("inf")
            for p in existing_places:
                d = haversine_distance_m(st.latitude, st.longitude, p.center_latitude, p.center_longitude)
                merge_r = max(60.0, min(110.0, max(p.radius_m, st.radius_m) * 1.15))
                if d <= merge_r and d < best_dist:
                    best_dist = d
                    best_place = p

            if best_place is None:
                label = (
                    st.location_name
                    if st.location_name and st.location_name != "Địa điểm chưa xác định"
                    else f"Địa điểm mới ({st.latitude:.4f}, {st.longitude:.4f})"
                )
                best_place = FamiliarPlace(
                    profile_id=profile.id,
                    elderly_id=device.external_device_id,
                    device_id=st.device_id,
                    name=label,
                    category=st.location_type or "UNKNOWN",
                    status="NEW_PLACE",
                    center_latitude=st.latitude,
                    center_longitude=st.longitude,
                    radius_m=max(45.0, min(90.0, st.radius_m)),
                    visit_count=0,
                    distinct_days_count=0,
                    avg_duration_sec=0.0,
                    confidence_score=0.2,
                    geofence_id=st.geofence_id,
                    saved_place_id=st.saved_place_id,
                    first_seen_at=ensure_utc(st.arrival_time) or now,
                    last_seen_at=ensure_utc(st.departure_time or st.arrival_time) or now,
                    is_simulated=bool(device.is_simulated),
                )
                self.db.add(best_place)
                self.db.flush()
                existing_places.append(best_place)

            visit = PlaceVisit(
                profile_id=profile.id,
                familiar_place_id=best_place.id,
                stay_point_id=st.id,
                device_id=st.device_id,
                arrival_time=ensure_utc(st.arrival_time) or now,
                departure_time=ensure_utc(st.departure_time) if st.departure_time else None,
                observed_duration_sec=st.observed_duration_sec,
                signal_gap_sec=st.signal_gap_sec,
                weekday=vn_weekday(st.arrival_time),
                data_quality_score=st.data_quality_score,
            )
            self.db.add(visit)
        self.db.flush()

        # Recompute aggregate stats & lifecycle status for every FamiliarPlace
        for p in existing_places:
            visits = list(
                self.db.execute(
                    select(PlaceVisit)
                    .where(PlaceVisit.familiar_place_id == p.id)
                    .order_by(PlaceVisit.arrival_time.asc())
                ).scalars().all()
            )
            p.visit_count = len(visits)
            if visits:
                days = {vn_date_key(v.arrival_time) for v in visits}
                p.distinct_days_count = len(days)
                p.avg_duration_sec = round(
                    sum(v.observed_duration_sec for v in visits) / len(visits), 1
                )
                arr_mins = [vn_minute_of_day(v.arrival_time) for v in visits]
                mean_m, std_m = circular_mean_and_std_minutes(arr_mins)
                p.typical_arrival_min = mean_m
                p.typical_arrival_std_min = std_m
                p.first_seen_at = ensure_utc(visits[0].arrival_time) or p.first_seen_at
                p.last_seen_at = ensure_utc(visits[-1].departure_time or visits[-1].arrival_time) or p.last_seen_at
                avg_q = sum(v.data_quality_score for v in visits) / len(visits)
            else:
                p.distinct_days_count = 0
                p.avg_duration_sec = 0.0
                avg_q = 0.8 if (p.geofence_id or p.saved_place_id) else 0.3

            p.status = self._compute_status(
                p.status,
                p.visit_count,
                p.distinct_days_count,
                avg_q,
                settings,
                linked_geofence_or_saved=bool(p.geofence_id or p.saved_place_id),
            )
            p.confidence_score = self._compute_confidence(
                p.visit_count, p.distinct_days_count, avg_q, p.status
            )

        self.db.commit()
        return existing_places

    def find_matching_place(
        self,
        profile_id: str,
        latitude: float,
        longitude: float,
        accuracy_m: Optional[float] = None,
    ) -> Tuple[Optional[FamiliarPlace], float]:
        places = list(
            self.db.execute(
                select(FamiliarPlace).where(FamiliarPlace.profile_id == profile_id)
            ).scalars().all()
        )
        best: Optional[FamiliarPlace] = None
        best_dist = float("inf")
        acc_pad = min(25.0, (accuracy_m or 10.0) * 0.5)
        for p in places:
            d = haversine_distance_m(latitude, longitude, p.center_latitude, p.center_longitude)
            if d <= (p.radius_m + acc_pad) and d < best_dist:
                best_dist = d
                best = p
        return best, best_dist

    def update_place(
        self,
        place: FamiliarPlace,
        payload: FamiliarPlaceUpdateRequest,
        user_id: Optional[str] = None,
    ) -> FamiliarPlace:
        if payload.name is not None:
            place.name = payload.name.strip()
        if payload.category is not None:
            place.category = payload.category
        if payload.radius_m is not None:
            place.radius_m = float(payload.radius_m)
        if payload.status is not None:
            place.status = payload.status
            if payload.status == "CONFIRMED_PLACE":
                place.confidence_score = 1.0
                # Also sync to Phase 6 SavedPlace so Activity Timeline uses the confirmed name!
                if not place.saved_place_id:
                    sp = SavedPlace(
                        elderly_id=place.elderly_id,
                        device_id=place.device_id,
                        name=place.name,
                        location_type=place.category if place.category != "UNKNOWN" else "CUSTOM",
                        latitude=place.center_latitude,
                        longitude=place.center_longitude,
                        radius_m=place.radius_m,
                        created_by_user_id=user_id,
                    )
                    self.db.add(sp)
                    self.db.flush()
                    place.saved_place_id = sp.id
            elif payload.status == "IGNORED_PLACE":
                place.confidence_score = 0.0
        self.db.commit()
        self.db.refresh(place)
        return place

    def serialize_place(self, p: FamiliarPlace) -> FamiliarPlaceResponse:
        return FamiliarPlaceResponse(
            id=p.id,
            profile_id=p.profile_id,
            elderly_id=p.elderly_id,
            device_id=p.device_id,
            name=p.name,
            category=p.category,
            status=p.status,  # type: ignore[arg-type]
            status_label_vi=PLACE_STATUS_LABELS_VI.get(p.status, p.status),
            center_latitude=p.center_latitude,
            center_longitude=p.center_longitude,
            radius_m=p.radius_m,
            visit_count=p.visit_count,
            distinct_days_count=p.distinct_days_count,
            avg_duration_sec=p.avg_duration_sec,
            typical_arrival_min=p.typical_arrival_min,
            typical_arrival_str=format_minute_of_day(p.typical_arrival_min),
            confidence_score=p.confidence_score,
            geofence_id=p.geofence_id,
            saved_place_id=p.saved_place_id,
            osm_label=p.osm_label,
            first_seen_at=ensure_utc(p.first_seen_at) or p.first_seen_at,
            last_seen_at=ensure_utc(p.last_seen_at) or p.last_seen_at,
            is_simulated=bool(p.is_simulated),
        )

    def list_visits(self, profile_id: str, place_id: Optional[str] = None, limit: int = 100) -> List[PlaceVisitResponse]:
        stmt = select(PlaceVisit).where(PlaceVisit.profile_id == profile_id)
        if place_id:
            stmt = stmt.where(PlaceVisit.familiar_place_id == place_id)
        rows = list(
            self.db.execute(stmt.order_by(PlaceVisit.arrival_time.desc()).limit(limit)).scalars().all()
        )
        places_map = {
            p.id: p.name
            for p in self.db.execute(
                select(FamiliarPlace).where(FamiliarPlace.profile_id == profile_id)
            ).scalars().all()
        }
        return [
            PlaceVisitResponse(
                id=v.id,
                familiar_place_id=v.familiar_place_id,
                place_name=places_map.get(v.familiar_place_id, "Địa điểm"),
                stay_point_id=v.stay_point_id,
                device_id=v.device_id,
                arrival_time=ensure_utc(v.arrival_time) or v.arrival_time,
                departure_time=ensure_utc(v.departure_time) if v.departure_time else None,
                observed_duration_sec=v.observed_duration_sec,
                signal_gap_sec=v.signal_gap_sec,
                weekday=v.weekday,
                data_quality_score=v.data_quality_score,
            )
            for v in rows
        ]
