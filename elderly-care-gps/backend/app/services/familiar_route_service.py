"""
Phase 7.3 – Familiar Route Learning Service.

Learns recurring directional routes between FamiliarPlaces (e.g., Nhà -> Công viên, Công viên -> Nhà)
using speed-invariant resampled trajectory comparison (Symmetric Mean / P90 Corridor Distance).

Handles:
- GPS noise & multipath jitter (corridor tolerance width, default 65m).
- Different travel speeds (spatial arc-length resampling to N=24 points).
- Valid alternative routes between the same origin & destination (`is_alternative=True`).
- Distinct outbound vs return directions.
- Signal gaps (never joins points across gaps > 5 min).
"""
from datetime import datetime, timedelta, timezone
import json
import math
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Device, FamiliarPlace, FamiliarRoute, LocationRecord, PlaceVisit
from app.schemas.routine import FamiliarRouteResponse
from app.services.familiar_place_service import (
    format_minute_of_day,
    get_or_create_profile_and_settings,
    get_profile_device_ids,
    vn_date_key,
    vn_minute_of_day,
)
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


def polyline_length_m(pts: List[Tuple[float, float]]) -> float:
    if len(pts) < 2:
        return 0.0
    return sum(
        haversine_distance_m(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])
        for i in range(1, len(pts))
    )


def resample_polyline(pts: List[Tuple[float, float]], n_samples: int = 24) -> List[Tuple[float, float]]:
    """Resample a polyline uniformly by arc length (speed-invariant representation)."""
    if len(pts) <= 1 or n_samples <= 1:
        return list(pts)
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + haversine_distance_m(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]))
    total = cum[-1]
    if total <= 1.0:
        return [pts[0]] * n_samples

    out: List[Tuple[float, float]] = []
    seg_idx = 0
    for k in range(n_samples):
        target = (total * k) / (n_samples - 1)
        while seg_idx < len(cum) - 2 and cum[seg_idx + 1] < target:
            seg_idx += 1
        seg_len = cum[seg_idx + 1] - cum[seg_idx]
        t = ((target - cum[seg_idx]) / seg_len) if seg_len > 1e-6 else 0.0
        lat = pts[seg_idx][0] + t * (pts[seg_idx + 1][0] - pts[seg_idx][0])
        lon = pts[seg_idx][1] + t * (pts[seg_idx + 1][1] - pts[seg_idx][1])
        out.append((round(lat, 6), round(lon, 6)))
    return out


def point_to_polyline_min_dist_m(lat: float, lon: float, poly: List[Tuple[float, float]]) -> float:
    """Minimum Haversine distance from a GPS point to vertices of a resampled polyline."""
    if not poly:
        return float("inf")
    return min(haversine_distance_m(lat, lon, p[0], p[1]) for p in poly)


def symmetric_trajectory_distance_m(
    poly_a: List[Tuple[float, float]],
    poly_b: List[Tuple[float, float]],
) -> float:
    """
    Mean symmetric point-to-polyline corridor distance (meters) between two resampled routes.
    Robust to GPS noise and small detours while distinguishing parallel streets > 95m apart.
    """
    if not poly_a or not poly_b:
        return float("inf")
    ra = resample_polyline(poly_a, 24)
    rb = resample_polyline(poly_b, 24)
    d_ab = sum(point_to_polyline_min_dist_m(p[0], p[1], rb) for p in ra) / len(ra)
    d_ba = sum(point_to_polyline_min_dist_m(p[0], p[1], ra) for p in rb) / len(rb)
    return round(0.5 * (d_ab + d_ba), 2)


class FamiliarRouteService:
    def __init__(self, db: Session):
        self.db = db

    def sync_routes_from_history(
        self,
        device: Device,
        lookback_days: int = 30,
        now_utc: Optional[datetime] = None,
    ) -> List[FamiliarRoute]:
        """Extract directional trips between consecutive PlaceVisits and cluster into FamiliarRoutes."""
        now = ensure_utc(now_utc) or datetime.now(timezone.utc)
        start_utc = now - timedelta(days=lookback_days)
        profile, settings = get_or_create_profile_and_settings(self.db, device)
        dev_ids = get_profile_device_ids(self.db, device)

        places = {
            p.id: p
            for p in self.db.execute(
                select(FamiliarPlace).where(FamiliarPlace.profile_id == profile.id)
            ).scalars().all()
        }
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
        if len(visits) < 2:
            return list(
                self.db.execute(
                    select(FamiliarRoute).where(FamiliarRoute.profile_id == profile.id)
                ).scalars().all()
            )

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

        # Extract candidate directional trips between visit[i] -> visit[i+1]
        extracted_trips: List[dict] = []
        for i in range(len(visits) - 1):
            v1 = visits[i]
            v2 = visits[i + 1]
            if v1.familiar_place_id == v2.familiar_place_id:
                continue
            t_start = ensure_utc(v1.departure_time or v1.arrival_time)
            t_end = ensure_utc(v2.arrival_time)
            if not t_start or not t_end:
                continue
            trip_dur = (t_end - t_start).total_seconds()
            if trip_dur < 30.0 or trip_dur > 7200.0:
                continue
            seg_recs = [
                l
                for l in reliable_locs
                if t_start <= (ensure_utc(l.recorded_at) or l.recorded_at) <= t_end
            ]
            if len(seg_recs) < 3:
                continue
            # BUG-A10 fix: never learn a route across a signal-loss gap > 5 min (300s)
            has_signal_gap = False
            for k in range(1, len(seg_recs)):
                dt_k = (
                    (ensure_utc(seg_recs[k].recorded_at) or seg_recs[k].recorded_at)
                    - (ensure_utc(seg_recs[k - 1].recorded_at) or seg_recs[k - 1].recorded_at)
                ).total_seconds()
                if dt_k > 300.0:
                    has_signal_gap = True
                    break
            if has_signal_gap:
                continue
            seg_pts = [(l.latitude, l.longitude) for l in seg_recs]
            dist_m = polyline_length_m(seg_pts)
            if dist_m < 80.0:
                continue
            extracted_trips.append(
                {
                    "origin_id": v1.familiar_place_id,
                    "dest_id": v2.familiar_place_id,
                    "pts": resample_polyline(seg_pts, 24),
                    "dist_m": dist_m,
                    "dur_sec": trip_dur,
                    "start_time": t_start,
                    "day_key": vn_date_key(t_start),
                }
            )

        # Cluster extracted trips by (origin_id, dest_id) + corridor similarity (<= 90m)
        clusters: List[dict] = []
        for tr in extracted_trips:
            matched_cluster = None
            best_sim = float("inf")
            for cl in clusters:
                if cl["origin_id"] == tr["origin_id"] and cl["dest_id"] == tr["dest_id"]:
                    sim = symmetric_trajectory_distance_m(cl["pts"], tr["pts"])
                    if sim <= 90.0 and sim < best_sim:
                        best_sim = sim
                        matched_cluster = cl
            if matched_cluster is None:
                clusters.append(
                    {
                        "origin_id": tr["origin_id"],
                        "dest_id": tr["dest_id"],
                        "pts": tr["pts"],
                        "trips": [tr],
                    }
                )
            else:
                matched_cluster["trips"].append(tr)

        # Persist clustered routes (replacing old auto-learned routes cleanly)
        existing_routes = list(
            self.db.execute(
                select(FamiliarRoute).where(FamiliarRoute.profile_id == profile.id)
            ).scalars().all()
        )
        for r in existing_routes:
            self.db.delete(r)
        self.db.flush()

        # Group clusters by (origin, dest) to identify primary vs valid alternative routes
        pair_counts: dict = {}
        saved: List[FamiliarRoute] = []
        clusters.sort(key=lambda c: len(c["trips"]), reverse=True)
        for cl in clusters:
            pair = (cl["origin_id"], cl["dest_id"])
            idx = pair_counts.get(pair, 0)
            pair_counts[pair] = idx + 1
            o_place = places.get(cl["origin_id"])
            d_place = places.get(cl["dest_id"])
            o_name = o_place.name if o_place else "Điểm đi"
            d_name = d_place.name if d_place else "Điểm đến"
            trips = cl["trips"]
            days = {t["day_key"] for t in trips}
            is_alt = idx > 0
            is_fam = len(trips) >= 2 and (len(days) >= 2 or len(trips) >= 3)
            route_name = f"{o_name} → {d_name}" + (" (Tuyến thay thế)" if is_alt else "")
            start_mins = [vn_minute_of_day(t["start_time"]) for t in trips]
            typ_start = int(round(sum(start_mins) / len(start_mins))) if start_mins else None
            # BUG-A2 fix: preserve actual learned GPS trajectory (do NOT overwrite alternative routes
            # or out-of-Hanoi real GPS routes with external HTTP A* shortest-path lookups!)
            route_pts = [[round(p[0], 6), round(p[1], 6)] for p in cl["pts"]]

            fr = FamiliarRoute(
                profile_id=profile.id,
                elderly_id=device.external_device_id,
                device_id=device.id,
                name=route_name[:160],
                origin_place_id=cl["origin_id"],
                destination_place_id=cl["dest_id"],
                origin_name=o_name[:120],
                destination_name=d_name[:120],
                polyline_json=json.dumps(route_pts),
                corridor_width_m=65.0,
                usage_count=len(trips),
                distinct_days_count=len(days),
                avg_distance_m=round(sum(t["dist_m"] for t in trips) / len(trips), 1),
                avg_duration_sec=round(sum(t["dur_sec"] for t in trips) / len(trips), 1),
                typical_start_min=typ_start,
                is_alternative=is_alt,
                is_familiar=is_fam,
                is_simulated=bool(device.is_simulated),
                last_used_at=max(t["start_time"] for t in trips),
            )
            self.db.add(fr)
            saved.append(fr)

        self.db.commit()
        return saved

    def min_distance_to_known_routes(
        self,
        profile_id: str,
        latitude: float,
        longitude: float,
    ) -> Tuple[Optional[FamiliarRoute], float]:
        """Distance (m) from a GPS point to the nearest familiar (including alternative) route."""
        routes = list(
            self.db.execute(
                select(FamiliarRoute).where(
                    FamiliarRoute.profile_id == profile_id,
                    FamiliarRoute.is_familiar.is_(True),
                )
            ).scalars().all()
        )
        if not routes:
            return None, float("inf")
        best_r: Optional[FamiliarRoute] = None
        best_d = float("inf")
        for r in routes:
            try:
                pts = json.loads(r.polyline_json)
            except Exception:
                continue
            d = point_to_polyline_min_dist_m(latitude, longitude, pts)
            if d < best_d:
                best_d = d
                best_r = r
        return best_r, round(best_d, 1)

    def serialize_route(self, r: FamiliarRoute) -> FamiliarRouteResponse:
        try:
            pts = [(float(p[0]), float(p[1])) for p in json.loads(r.polyline_json or "[]")]
        except Exception:
            pts = []
        return FamiliarRouteResponse(
            id=r.id,
            profile_id=r.profile_id,
            elderly_id=r.elderly_id,
            device_id=r.device_id,
            name=r.name,
            origin_place_id=r.origin_place_id,
            destination_place_id=r.destination_place_id,
            origin_name=r.origin_name,
            destination_name=r.destination_name,
            polyline=pts,
            corridor_width_m=r.corridor_width_m,
            usage_count=r.usage_count,
            distinct_days_count=r.distinct_days_count,
            avg_distance_m=r.avg_distance_m,
            avg_duration_sec=r.avg_duration_sec,
            typical_start_min=r.typical_start_min,
            typical_start_str=format_minute_of_day(r.typical_start_min),
            is_alternative=bool(r.is_alternative),
            is_familiar=bool(r.is_familiar),
            is_simulated=bool(r.is_simulated),
            last_used_at=ensure_utc(r.last_used_at) or r.last_used_at,
        )
