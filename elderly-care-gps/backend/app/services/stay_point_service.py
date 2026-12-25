"""
Phase 6.2 – Stay Point Detection & Familiar Saved Places Service.

Algorithm:
- Spatial-Temporal clustering with Adaptive Radius = max(base_radius_m, min(max_radius_m, median_acc * 1.5)).
- Robust Median Centroid resistant to indoor GPS jitter & drift.
- Rejects short stops (e.g. traffic lights < min_duration_sec, default 180s = 3 min).
- Explicitly tracks `observed_duration_sec` vs `signal_gap_sec`: NEVER counts GPS signal-loss
  gaps as confirmed stay duration!
- Resolves place names in strict priority order:
  1. Caregiver SavedPlace
  2. Active Geofence (HOME, PARK, HOSPITAL, FAMILY -> RELATIVE_HOME, CUSTOM)
  3. UNKNOWN ("Địa điểm chưa xác định") — never guesses a shop/hospital solely from proximity.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import statistics
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Device, Geofence, LocationRecord, SavedPlace, StayPoint
from app.schemas.activity import (
    ActivityConfigSchema,
    PlaceType,
    SavedPlaceCreateRequest,
    SavedPlaceResponse,
    SavedPlaceUpdateRequest,
    StayPointResponse,
    StayPointUpdateRequest,
)
from app.services.activity_recognition_service import ActivityPointInput, compute_data_quality_score
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

GEOFENCE_TO_PLACE_TYPE = {
    "HOME": "HOME",
    "PARK": "PARK",
    "HOSPITAL": "HOSPITAL",
    "FAMILY": "RELATIVE_HOME",
    "CUSTOM": "CUSTOM",
}


@dataclass
class DetectedStayCluster:
    latitude: float
    longitude: float
    radius_m: float
    arrival_time: datetime
    departure_time: datetime
    duration_sec: float
    observed_duration_sec: float
    signal_gap_sec: float
    sample_count: int
    data_quality_score: float
    is_ongoing: bool = False


def detect_stay_clusters(
    points: List[ActivityPointInput],
    config: ActivityConfigSchema,
    treat_last_as_ongoing: bool = False,
) -> List[DetectedStayCluster]:
    """
    Pure, deterministic Stay Point detector over chronologically sorted valid GPS points.
    Can be reused both for DB synchronization and for Scenario Builder Ground-Truth evaluation!
    """
    valid = [
        p for p in points
        if not p.is_outlier and (p.accuracy_m is None or p.accuracy_m <= config.max_accuracy_m)
    ]
    if len(valid) < 2:
        return []

    clusters: List[DetectedStayCluster] = []
    n = len(valid)
    i = 0

    while i < n:
        anchor = valid[i]
        cluster_pts = [anchor]
        observed_sec = 0.0
        gap_sec = 0.0
        j = i + 1

        while j < n:
            cand = valid[j]
            prev = valid[j - 1]
            t_cand = ensure_utc(cand.timestamp) or cand.timestamp
            t_prev = ensure_utc(prev.timestamp) or prev.timestamp
            dt = max(0.0, (t_cand - t_prev).total_seconds())

            # Compute current robust median centroid & adaptive radius
            med_lat = statistics.median(p.latitude for p in cluster_pts)
            med_lon = statistics.median(p.longitude for p in cluster_pts)
            accs = [p.accuracy_m for p in cluster_pts if p.accuracy_m is not None]
            med_acc = statistics.median(accs) if accs else 12.0
            eff_radius = max(
                config.stay_base_radius_m,
                min(config.stay_max_radius_m, med_acc * 1.5),
            )

            dist = haversine_distance_m(med_lat, med_lon, cand.latitude, cand.longitude)
            # Allow 1-sample GPS jitter spike if the very next sample returns within eff_radius (BUG-A9 fix)
            if dist <= eff_radius:
                cluster_pts.append(cand)
                if dt <= config.signal_lost_timeout_sec:
                    observed_sec += dt
                else:
                    gap_sec += dt
                j += 1
            elif j + 1 < n:
                nxt = valid[j + 1]
                nxt_dist = haversine_distance_m(med_lat, med_lon, nxt.latitude, nxt.longitude)
                t_nxt = ensure_utc(nxt.timestamp) or nxt.timestamp
                dt_skip = max(0.0, (t_nxt - t_prev).total_seconds())
                if nxt_dist <= eff_radius and dt_skip <= config.signal_lost_timeout_sec:
                    # Skip single transient GPS spike without shattering the real stay cluster
                    j += 1
                else:
                    break
            else:
                break

        t_start = ensure_utc(cluster_pts[0].timestamp) or cluster_pts[0].timestamp
        t_end = ensure_utc(cluster_pts[-1].timestamp) or cluster_pts[-1].timestamp
        wall_dur = max(0.0, (t_end - t_start).total_seconds())

        # Promote to Stay Point ONLY if CONFIRMED observed duration >= min_stay_duration_sec
        # (short stops like traffic lights & pure signal-loss gaps are rejected!)
        if len(cluster_pts) >= 2 and observed_sec >= config.stay_min_duration_sec:
            med_lat = round(statistics.median(p.latitude for p in cluster_pts), 7)
            med_lon = round(statistics.median(p.longitude for p in cluster_pts), 7)
            accs = [p.accuracy_m for p in cluster_pts if p.accuracy_m is not None]
            med_acc = statistics.median(accs) if accs else 12.0
            eff_radius = round(
                max(config.stay_base_radius_m, min(config.stay_max_radius_m, med_acc * 1.5)),
                1,
            )
            q = compute_data_quality_score(med_acc, config.max_accuracy_m, "derived", len(cluster_pts))
            clusters.append(
                DetectedStayCluster(
                    latitude=med_lat,
                    longitude=med_lon,
                    radius_m=eff_radius,
                    arrival_time=t_start,
                    departure_time=t_end,
                    duration_sec=round(wall_dur, 1),
                    observed_duration_sec=round(observed_sec, 1),
                    signal_gap_sec=round(gap_sec, 1),
                    sample_count=len(cluster_pts),
                    data_quality_score=q,
                    is_ongoing=(treat_last_as_ongoing and j >= n),
                )
            )
            i = j
        else:
            i += 1

    return clusters


class StayPointService:
    def __init__(self, db: Session, config: Optional[ActivityConfigSchema] = None):
        self.db = db
        self.config = config or ActivityConfigSchema()

    def _resolve_place_match(
        self,
        device_id: str,
        lat: float,
        lon: float,
    ) -> Tuple[str, PlaceType, Optional[str], Optional[str]]:
        """
        Priority: SavedPlace -> Geofence -> UNKNOWN ("Địa điểm chưa xác định").
        Returns (location_name, location_type, geofence_id, saved_place_id).
        """
        saved = list(
            self.db.execute(select(SavedPlace).where(SavedPlace.device_id == device_id)).scalars().all()
        )
        for sp in saved:
            if haversine_distance_m(lat, lon, sp.latitude, sp.longitude) <= sp.radius_m:
                return sp.name, sp.location_type, None, sp.id  # type: ignore[return-value]

        zones = list(
            self.db.execute(select(Geofence).where(Geofence.device_id == device_id)).scalars().all()
        )
        # Prefer primary HOME first if overlapping
        zones.sort(key=lambda z: (not bool(z.is_primary_home), z.radius_m))
        for z in zones:
            if haversine_distance_m(lat, lon, z.center_latitude, z.center_longitude) <= z.radius_m:
                ptype: PlaceType = GEOFENCE_TO_PLACE_TYPE.get(z.category, "CUSTOM")  # type: ignore[assignment]
                return z.name, ptype, z.id, None

        return "Địa điểm chưa xác định", "UNKNOWN", None, None

    def sync_stay_points_for_range(
        self,
        device: Device,
        start_utc: datetime,
        end_utc: datetime,
        now_utc: Optional[datetime] = None,
    ) -> List[StayPoint]:
        """
        Detect and upsert StayPoints for `device` in [start_utc, end_utc] cleanly without losing
        caregiver-edited names/types on existing StayPoint rows!
        """
        now = now_utc or datetime.now(timezone.utc)
        rows = list(
            self.db.execute(
                select(LocationRecord)
                .where(
                    LocationRecord.device_id == device.id,
                    LocationRecord.is_outlier.is_(False),
                    LocationRecord.recorded_at >= start_utc,
                    LocationRecord.recorded_at <= end_utc,
                )
                .order_by(LocationRecord.recorded_at.asc())
            )
            .scalars()
            .all()
        )
        pts = [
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
        # Only mark the last cluster as ongoing if its last sample is fresh within signal_lost_timeout_sec
        is_recent_tail = bool(
            pts and (now - pts[-1].timestamp).total_seconds() <= self.config.signal_lost_timeout_sec
        )
        clusters = detect_stay_clusters(pts, self.config, treat_last_as_ongoing=is_recent_tail)
        if not clusters:
            return []

        existing = list(
            self.db.execute(
                select(StayPoint)
                .where(
                    StayPoint.device_id == device.id,
                    StayPoint.arrival_time >= start_utc,
                    StayPoint.arrival_time <= end_utc,
                )
                .order_by(StayPoint.arrival_time.asc())
            )
            .scalars()
            .all()
        )

        data_source = "simulated" if device.is_simulated else "real"
        result: List[StayPoint] = []

        for cl in clusters:
            # Match existing StayPoint by arrival_time within 60s & proximity within 60m (idempotent!)
            matched: Optional[StayPoint] = None
            for ex in existing:
                ex_arr = ensure_utc(ex.arrival_time) or ex.arrival_time
                if (
                    abs((ex_arr - cl.arrival_time).total_seconds()) <= 60.0
                    and haversine_distance_m(ex.latitude, ex.longitude, cl.latitude, cl.longitude) <= 60.0
                ):
                    matched = ex
                    break

            loc_name, loc_type, gf_id, sp_id = self._resolve_place_match(device.id, cl.latitude, cl.longitude)
            if matched is not None:
                matched.latitude = cl.latitude
                matched.longitude = cl.longitude
                matched.radius_m = cl.radius_m
                matched.departure_time = None if cl.is_ongoing else cl.departure_time
                matched.is_ongoing = cl.is_ongoing
                matched.duration_sec = cl.duration_sec
                matched.observed_duration_sec = cl.observed_duration_sec
                matched.signal_gap_sec = cl.signal_gap_sec
                matched.sample_count = cl.sample_count
                matched.data_quality_score = cl.data_quality_score
                # Preserve caregiver custom name if already renamed; otherwise refresh from SavedPlace/Geofence
                if not matched.location_name or matched.location_type == "UNKNOWN":
                    matched.location_name = loc_name
                    matched.location_type = loc_type
                    matched.geofence_id = gf_id
                    matched.saved_place_id = sp_id
                result.append(matched)
            else:
                row = StayPoint(
                    elderly_id=device.external_device_id,
                    device_id=device.id,
                    latitude=cl.latitude,
                    longitude=cl.longitude,
                    radius_m=cl.radius_m,
                    arrival_time=cl.arrival_time,
                    departure_time=None if cl.is_ongoing else cl.departure_time,
                    is_ongoing=cl.is_ongoing,
                    duration_sec=cl.duration_sec,
                    observed_duration_sec=cl.observed_duration_sec,
                    signal_gap_sec=cl.signal_gap_sec,
                    location_name=loc_name,
                    location_type=loc_type,
                    geofence_id=gf_id,
                    saved_place_id=sp_id,
                    data_quality_score=cl.data_quality_score,
                    sample_count=cl.sample_count,
                    data_source=data_source,
                )
                self.db.add(row)
                result.append(row)

        self.db.commit()
        for r in result:
            self.db.refresh(r)
        return result

    def update_stay_point(
        self,
        sp: StayPoint,
        payload: StayPointUpdateRequest,
        actor_user_id: Optional[str],
    ) -> StayPoint:
        sp.location_name = payload.location_name.strip()
        sp.location_type = payload.location_type
        if payload.save_as_familiar_place:
            place = SavedPlace(
                elderly_id=sp.elderly_id,
                device_id=sp.device_id,
                name=sp.location_name,
                location_type=payload.location_type,
                latitude=sp.latitude,
                longitude=sp.longitude,
                radius_m=payload.place_radius_m,
                created_by_user_id=actor_user_id,
            )
            self.db.add(place)
            self.db.flush()
            sp.saved_place_id = place.id
        self.db.commit()
        self.db.refresh(sp)
        return sp

    def create_saved_place(
        self,
        device: Device,
        payload: SavedPlaceCreateRequest,
        actor_user_id: Optional[str],
    ) -> SavedPlace:
        place = SavedPlace(
            elderly_id=device.external_device_id,
            device_id=device.id,
            name=payload.name.strip(),
            location_type=payload.location_type,
            latitude=payload.latitude,
            longitude=payload.longitude,
            radius_m=payload.radius_m,
            notes=payload.notes.strip() if payload.notes else None,
            created_by_user_id=actor_user_id,
        )
        self.db.add(place)
        self.db.commit()
        self.db.refresh(place)
        return place

    def update_saved_place(self, place: SavedPlace, payload: SavedPlaceUpdateRequest) -> SavedPlace:
        data = payload.model_dump(exclude_unset=True)
        for k, v in data.items():
            if k in ("name", "notes") and isinstance(v, str):
                v = v.strip() or None
            setattr(place, k, v)
        self.db.commit()
        self.db.refresh(place)
        return place

    def serialize_stay_point(self, sp: StayPoint) -> StayPointResponse:
        return StayPointResponse(
            id=sp.id,
            elderly_id=sp.elderly_id,
            device_id=sp.device_id,
            latitude=sp.latitude,
            longitude=sp.longitude,
            radius_m=sp.radius_m,
            arrival_time=ensure_utc(sp.arrival_time) or sp.arrival_time,
            departure_time=ensure_utc(sp.departure_time) if sp.departure_time else None,
            is_ongoing=bool(sp.is_ongoing),
            duration_sec=round(sp.duration_sec, 1),
            observed_duration_sec=round(sp.observed_duration_sec, 1),
            signal_gap_sec=round(sp.signal_gap_sec, 1),
            location_name=sp.location_name or "Địa điểm chưa xác định",
            location_type=sp.location_type,  # type: ignore[arg-type]
            geofence_id=sp.geofence_id,
            saved_place_id=sp.saved_place_id,
            data_quality_score=round(sp.data_quality_score, 3),
            sample_count=sp.sample_count,
            data_source=sp.data_source,
        )

    def serialize_saved_place(self, p: SavedPlace) -> SavedPlaceResponse:
        return SavedPlaceResponse(
            id=p.id,
            elderly_id=p.elderly_id,
            device_id=p.device_id,
            name=p.name,
            location_type=p.location_type,  # type: ignore[arg-type]
            latitude=p.latitude,
            longitude=p.longitude,
            radius_m=p.radius_m,
            notes=p.notes,
            created_at=ensure_utc(p.created_at) or p.created_at,
            updated_at=ensure_utc(p.updated_at) or p.updated_at,
        )
