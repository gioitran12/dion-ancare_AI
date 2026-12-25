"""
Phase 8 – Routine Testing Lab Core Service (Modules 1, 2, 3, 4).

STRICT DATA ISOLATION:
- Reads/writes ONLY `simulation_*` tables.
- NEVER writes to `location_records`, `routine_profiles`, `familiar_places`, `alerts`, or `geofence_events`.
- NEVER dispatches Web Push or Caregiver WebSocket events.
- Reuses Phase 5 `LocalOSMAStarRoutingProvider` for genuine OSM road-snapped routes (no straight-line fallback
  for Manual Designer; returns `NO_ROUTE` when unroutable).
"""
from datetime import datetime, timedelta, timezone
import json
import math
import random
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    SimulationDay,
    SimulationGpsRecord,
    SimulationGroundTruth,
    SimulationProfile,
    SimulationRun,
    SimulationSchedule,
)
from app.schemas.routine_lab import (
    AutoScheduleGenerateRequest,
    DayActivitySpec,
    InjectedAnomalySpec,
    LabNoiseConfig,
    ProfilePlaceSpec,
    RunSimulationRequest,
    SimulationDayResponse,
    SimulationDayUpdateRequest,
    SimulationProfileCreate,
    SimulationProfileResponse,
    SimulationRunResponse,
    SimulationScheduleResponse,
)
from app.schemas.scenario import WaypointSchema
from app.services.routing_provider import LocalOSMAStarRoutingProvider
from app.services.scenario_service import _interpolate_along_polyline as _enu_interpolate_along_polyline
from app.utils.geo import haversine_distance_m

VN_TZ = timezone(timedelta(hours=7))

NOISE_SIGMA_M = {
    "none": 0.0,
    "low": 3.5,
    "medium": 9.0,
    "high": 20.0,
}

# Verified OSM-snapped coordinates inside the bundled Hanoi pedestrian graph (Nam Từ Liêm – Mễ Trì – Trung Hòa)
OSM_NEW_PLACE_CANDIDATES = [
    (21.00520, 105.78120),
    (21.00439, 105.78814),
]
OSM_DEVIATION_PAIR = ((21.00594, 105.78035), (21.00376, 105.78215))


def compute_recommended_split(total_days: int) -> Tuple[int, int, int]:
    """
    Adaptive Train / Validation / Test split scaled to total_days:
      - 7 days  -> 4 / 1 / 2
      - 14 days -> 9 / 2 / 3
      - 30 days -> 20 / 4 / 6
      - 60 days -> 40 / 8 / 12
      - custom  -> ~67% TRAIN / ~13% VAL / ~20% TEST (always >= 1 TRAIN & >= 1 TEST)
    """
    presets = {
        7: (4, 1, 2),
        14: (9, 2, 3),
        30: (20, 4, 6),
        60: (40, 8, 12),
    }
    if total_days in presets:
        return presets[total_days]
    train_d = max(1, int(round(total_days * 0.67)))
    val_d = max(1 if total_days >= 5 else 0, int(round(total_days * 0.13)))
    if train_d + val_d >= total_days:
        train_d = max(1, total_days - (2 if total_days >= 4 else 1))
        val_d = min(val_d, max(0, total_days - train_d - 1))
    test_d = max(1, total_days - train_d - val_d)
    return train_d, val_d, test_d

# Built-in starter personas (strictly simulated lab templates — never attached to real elderly users)
DEFAULT_STARTER_PROFILES = [
    {
        "code": "PROFILE_001",
        "name": "Hồ sơ mẫu #1 – Người cao tuổi đi bộ sáng & đi chợ (Hà Nội)",
        "region": "Nam Từ Liêm – Cầu Giấy, Hà Nội",
        "description": "Đi bộ công viên buổi sáng (~06:30), ghé chợ buổi sáng (~08:30), trở về trước trưa, chiều nghỉ hoặc dạo nhẹ.",
        "home_latitude": 21.0086,
        "home_longitude": 105.7848,
        "home_radius_m": 80.0,
        "avg_walking_speed_kmh": 3.8,
        "typical_exit_min": 390,
        "typical_return_min": 630,
        "schedule_stability": 0.82,
        "active_weekdays": [0, 1, 2, 3, 4, 5, 6],
        "places": [
            {
                "id": "p_park",
                "name": "Công viên Mễ Trì",
                "category": "PARK",
                "latitude": 21.0114,
                "longitude": 105.7866,
                "stay_min": 25,
                "visit_prob": 0.85,
                "preferred_start_min": 395,
            },
            {
                "id": "p_market",
                "name": "Chợ Mễ Trì Hạ",
                "category": "MARKET",
                "latitude": 21.00989,
                "longitude": 105.78151,
                "stay_min": 22,
                "visit_prob": 0.65,
                "preferred_start_min": 510,
            },
            {
                "id": "p_pharmacy",
                "name": "Hiệu thuốc gần Chợ (cách Chợ ~124m)",
                "category": "PHARMACY",
                "latitude": 21.01096,
                "longitude": 105.78223,
                "stay_min": 14,
                "visit_prob": 0.35,
                "preferred_start_min": 555,
            },
            {
                "id": "p_hospital",
                "name": "Phòng khám / Bệnh viện khu vực",
                "category": "HOSPITAL",
                "latitude": 21.01423,
                "longitude": 105.78347,
                "stay_min": 45,
                "visit_prob": 0.25,
                "preferred_start_min": 540,
            },
            {
                "id": "p_relative",
                "name": "Nhà người thân (Trung Hòa)",
                "category": "RELATIVE_HOME",
                "latitude": 21.01320,
                "longitude": 105.79051,
                "stay_min": 45,
                "visit_prob": 0.35,
                "preferred_start_min": 960,
            },
        ],
    },
    {
        "code": "PROFILE_002",
        "name": "Hồ sơ mẫu #2 – Chủ yếu ở nhà, ít thay đổi lịch trình",
        "region": "Cầu Giấy, Hà Nội",
        "description": "Chủ yếu ở nhà, mỗi ngày thường chỉ ra ngoài đi dạo 1 lần quanh khu vực gần nhà.",
        "home_latitude": 21.0086,
        "home_longitude": 105.7848,
        "home_radius_m": 85.0,
        "avg_walking_speed_kmh": 3.0,
        "typical_exit_min": 420,
        "typical_return_min": 510,
        "schedule_stability": 0.90,
        "active_weekdays": [0, 1, 2, 3, 4, 5],
        "places": [
            {
                "id": "p_park2",
                "name": "Vườn hoa gần nhà",
                "category": "PARK",
                "latitude": 21.0108,
                "longitude": 105.7861,
                "stay_min": 20,
                "visit_prob": 0.80,
                "preferred_start_min": 425,
            },
        ],
    },
]


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def _interpolate_polyline(
    pts: List[Tuple[float, float]],
    duration_sec: float,
    step_sec: int,
) -> List[Tuple[float, float, float, float, float]]:
    """Return list of (offset_sec, lat, lon, speed_mps, heading_deg) along polyline using Local ENU metric interpolation."""
    if len(pts) < 2 or duration_sec <= 0:
        lat, lon = pts[0] if pts else (21.0086, 105.7848)
        n = max(1, int(duration_sec // max(1, step_sec)))
        return [(i * step_sec, lat, lon, 0.0, 0.0) for i in range(n + 1)]

    total_m = sum(
        haversine_distance_m(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])
        for i in range(1, len(pts))
    )
    speed_mps = total_m / max(1.0, duration_sec)
    n_steps = max(1, int(round(duration_sec / max(1, step_sec))))

    out: List[Tuple[float, float, float, float, float]] = []
    for k in range(n_steps + 1):
        frac = k / n_steps
        target_m = frac * total_m
        lat, lon, hdg = _enu_interpolate_along_polyline(pts, target_m)
        out.append((frac * duration_sec, lat, lon, speed_mps, hdg))
    return out


class RoutineLabService:
    def __init__(self, db: Session):
        self.db = db
        self._osm_router = LocalOSMAStarRoutingProvider()

    # =========================================================================
    # MODULE 1: SIMULATION PROFILE MANAGER
    # =========================================================================

    def ensure_starter_profiles(self) -> List[SimulationProfile]:
        existing = list(self.db.execute(select(SimulationProfile)).scalars().all())
        if existing:
            return existing
        created: List[SimulationProfile] = []
        for tpl in DEFAULT_STARTER_PROFILES:
            p = SimulationProfile(
                code=tpl["code"],
                name=tpl["name"],
                region=tpl["region"],
                description=tpl["description"],
                home_latitude=tpl["home_latitude"],
                home_longitude=tpl["home_longitude"],
                home_radius_m=tpl["home_radius_m"],
                avg_walking_speed_kmh=tpl["avg_walking_speed_kmh"],
                typical_exit_min=tpl["typical_exit_min"],
                typical_return_min=tpl["typical_return_min"],
                schedule_stability=tpl["schedule_stability"],
                active_weekdays_json=json.dumps(tpl["active_weekdays"]),
                places_json=json.dumps(tpl["places"], ensure_ascii=False),
            )
            self.db.add(p)
            created.append(p)
        self.db.commit()
        return created

    def create_profile(self, payload: SimulationProfileCreate, user_id: Optional[str] = None) -> SimulationProfile:
        code = (payload.code or f"PROFILE_{uuid.uuid4().hex[:6].upper()}").strip()
        p = SimulationProfile(
            code=code,
            name=payload.name.strip(),
            region=payload.region.strip(),
            description=payload.description,
            home_latitude=payload.home_latitude,
            home_longitude=payload.home_longitude,
            home_radius_m=payload.home_radius_m,
            avg_walking_speed_kmh=payload.avg_walking_speed_kmh,
            typical_exit_min=payload.typical_exit_min,
            typical_return_min=payload.typical_return_min,
            schedule_stability=payload.schedule_stability,
            active_weekdays_json=json.dumps(payload.active_weekdays),
            places_json=json.dumps([pl.model_dump() for pl in payload.places], ensure_ascii=False),
            created_by_user_id=user_id,
        )
        self.db.add(p)
        self.db.commit()
        self.db.refresh(p)
        return p

    def duplicate_profile(self, src: SimulationProfile, user_id: Optional[str] = None) -> SimulationProfile:
        dup = SimulationProfile(
            code=f"{src.code}_COPY_{uuid.uuid4().hex[:4].upper()}"[:48],
            name=f"{src.name} (Bản sao)"[:160],
            region=src.region,
            description=src.description,
            home_latitude=src.home_latitude,
            home_longitude=src.home_longitude,
            home_radius_m=src.home_radius_m,
            avg_walking_speed_kmh=src.avg_walking_speed_kmh,
            typical_exit_min=src.typical_exit_min,
            typical_return_min=src.typical_return_min,
            schedule_stability=src.schedule_stability,
            active_weekdays_json=src.active_weekdays_json,
            places_json=src.places_json,
            created_by_user_id=user_id,
        )
        self.db.add(dup)
        self.db.commit()
        self.db.refresh(dup)
        return dup

    def serialize_profile(self, p: SimulationProfile) -> SimulationProfileResponse:
        return SimulationProfileResponse(
            id=p.id,
            code=p.code,
            name=p.name,
            region=p.region,
            description=p.description,
            home_latitude=p.home_latitude,
            home_longitude=p.home_longitude,
            home_radius_m=p.home_radius_m,
            avg_walking_speed_kmh=p.avg_walking_speed_kmh,
            typical_exit_min=p.typical_exit_min,
            typical_return_min=p.typical_return_min,
            schedule_stability=p.schedule_stability,
            active_weekdays=json.loads(p.active_weekdays_json or "[0,1,2,3,4,5,6]"),
            places=[ProfilePlaceSpec(**pl) for pl in json.loads(p.places_json or "[]")],
            created_at=p.created_at,
        )

    # =========================================================================
    # MODULE 2 & 3: AUTO SCHEDULE GENERATOR + MANUAL OSM ROUTE SNAPPING
    # =========================================================================

    def _route_between(
        self,
        lat1: float,
        lon1: float,
        lat2: float,
        lon2: float,
        use_alternative: bool = False,
    ) -> List[Tuple[float, float]]:
        """
        Strict OSM road-snapped routing via Phase 5 LocalOSMAStarRoutingProvider.
        NEVER falls back to straight-line segments; raises ValueError('NO_ROUTE: ...') if unroutable.
        """
        wps = [
            WaypointSchema(order=0, latitude=lat1, longitude=lon1),
            WaypointSchema(order=1, latitude=lat2, longitude=lon2),
        ]
        res = self._osm_router.route(wps, "walking", request_alternatives=use_alternative)
        if res.status != "ROUTED" or len(res.geometry) < 2:
            raise ValueError(
                f"NO_ROUTE: Không tìm thấy tuyến đường đi bộ OSM hợp lệ giữa "
                f"({lat1:.5f}, {lon1:.5f}) và ({lat2:.5f}, {lon2:.5f})."
            )
        if use_alternative and res.alternatives and len(res.alternatives) >= 2:
            alt_geom = res.alternatives[1].geometry
            if len(alt_geom) >= 2:
                return [(float(p[0]), float(p[1])) for p in alt_geom]
        return [(float(p[0]), float(p[1])) for p in res.geometry]

    def generate_auto_schedule(self, payload: AutoScheduleGenerateRequest) -> SimulationSchedule:
        """Deterministic seeded Auto Schedule Generator (7/14/30/60/custom days) with natural variability & strict OSM routing."""
        profile = self.db.get(SimulationProfile, payload.profile_id)
        if profile is None:
            raise ValueError("Không tìm thấy hồ sơ mô phỏng.")

        rng = random.Random(payload.seed)
        places = [ProfilePlaceSpec(**pl) for pl in json.loads(profile.places_json or "[]")]
        active_wds = set(json.loads(profile.active_weekdays_json or "[0,1,2,3,4,5,6]"))

        total = payload.total_days
        rec_train, rec_val, _rec_test = compute_recommended_split(total)
        train_d = payload.train_days if payload.train_days is not None else rec_train
        val_d = payload.val_days if payload.val_days is not None else rec_val
        if train_d + val_d >= total:
            train_d = max(1, total - 2)
            val_d = min(val_d, max(0, total - train_d - 1))
        test_d = max(1, total - train_d - val_d)

        sched = SimulationSchedule(
            profile_id=profile.id,
            name=(payload.name or f"Lịch trình {total} ngày (Seed {payload.seed})").strip(),
            creation_mode="AUTO",
            total_days=total,
            start_date_vn=payload.start_date_vn,
            seed=payload.seed,
            train_days=train_d,
            val_days=val_d,
            test_days=test_d,
            noise_config_json=payload.noise_config.model_dump_json(),
        )
        self.db.add(sched)
        self.db.flush()

        # Precompute strict OSM routes for each profile place (primary + genuine OSM alternative)
        route_cache: Dict[str, List[Tuple[float, float]]] = {}
        for pl in places:
            route_cache[f"home->{pl.id}"] = self._route_between(
                profile.home_latitude, profile.home_longitude, pl.latitude, pl.longitude, use_alternative=False
            )
            route_cache[f"home->{pl.id}:alt"] = self._route_between(
                profile.home_latitude, profile.home_longitude, pl.latitude, pl.longitude, use_alternative=True
            )
            route_cache[f"{pl.id}->home"] = list(reversed(route_cache[f"home->{pl.id}"]))

        start_dt = datetime.strptime(payload.start_date_vn, "%Y-%m-%d")

        # Built-in test-split anomaly catalog (Scenarios A..J) — strictly injected ONLY into TEST split!
        expected_alert_map = {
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
        if payload.selected_scenarios:
            test_anomaly_plan = [(sc, expected_alert_map.get(sc, False)) for sc in payload.selected_scenarios]
        else:
            test_anomaly_plan = [
                ("C_UNUSUAL_LONG_STAY", True),
                ("B_NEW_LOCATION", False),
                ("D_ROUTE_DEVIATION", True),
                ("H_GPS_SIGNAL_LOSS", False),
                ("G_UNUSUAL_RETURN", True),
                ("J_MULTIPLE_ANOMALIES", True),
                ("E_ALTERNATIVE_ROUTE", False),
                ("I_GPS_DRIFT", False),
                ("A_NORMAL_ROUTINE", False),
                ("F_UNUSUAL_DEPARTURE", False),
            ]

        for d_idx in range(total):
            cur_date = start_dt + timedelta(days=d_idx)
            wd = cur_date.weekday()
            is_weekend = wd in (5, 6)
            split_role = "TRAIN" if d_idx < train_d else ("VAL" if d_idx < train_d + val_d else "TEST")

            # Natural rest day probability (higher on inactive weekdays)
            rest_prob = 0.08 if wd in active_wds else 0.45
            is_rest = (split_role != "TEST") and (rng.random() < rest_prob)

            activities: List[DayActivitySpec] = []
            anomalies: List[InjectedAnomalySpec] = []

            # Morning stay at HOME before departure
            jitter_max = int(round((1.0 - profile.schedule_stability) * 45 + 10))
            exit_min = max(300, min(720, profile.typical_exit_min + rng.randint(-jitter_max, jitter_max) + (30 if is_weekend else 0)))

            activities.append(
                DayActivitySpec(
                    id=f"d{d_idx}_home_am",
                    start_min=max(0, exit_min - 15),
                    duration_min=15,
                    activity_state="STATIONARY",
                    place_name="Nhà riêng",
                    place_category="HOME",
                    start_lat=profile.home_latitude,
                    start_lon=profile.home_longitude,
                    end_lat=profile.home_latitude,
                    end_lon=profile.home_longitude,
                    waypoints=[(profile.home_latitude, profile.home_longitude)],
                    speed_kmh=0.0,
                )
            )

            cursor_min = exit_min
            if not is_rest and places:
                for pl_idx, pl in enumerate(places):
                    prob = pl.visit_prob * (0.75 if is_weekend and pl.category == "MARKET" else 1.0)
                    if split_role == "TEST" and pl_idx == 0:
                        prob = 1.0
                    if rng.random() <= prob:
                        use_alt = (d_idx % 4 == 0)
                        poly = route_cache[f"home->{pl.id}:alt" if use_alt else f"home->{pl.id}"]
                        walk_dur = max(6, int(round(haversine_distance_m(profile.home_latitude, profile.home_longitude, pl.latitude, pl.longitude) / max(0.5, profile.avg_walking_speed_kmh / 3.6) / 60.0)))
                        stay_dur = max(10, pl.stay_min + rng.randint(-6, 8))

                        activities.append(
                            DayActivitySpec(
                                id=f"d{d_idx}_walk_to_{pl.id}",
                                start_min=cursor_min,
                                duration_min=walk_dur,
                                activity_state="WALKING",
                                place_name=f"Đi tới {pl.name}",
                                place_category=pl.category,
                                start_lat=profile.home_latitude,
                                start_lon=profile.home_longitude,
                                end_lat=pl.latitude,
                                end_lon=pl.longitude,
                                waypoints=poly,
                                speed_kmh=profile.avg_walking_speed_kmh,
                                is_alternative_route=use_alt,
                            )
                        )
                        cursor_min += walk_dur

                        activities.append(
                            DayActivitySpec(
                                id=f"d{d_idx}_stay_{pl.id}",
                                start_min=cursor_min,
                                duration_min=stay_dur,
                                activity_state="STATIONARY",
                                place_name=pl.name,
                                place_category=pl.category,
                                start_lat=pl.latitude,
                                start_lon=pl.longitude,
                                end_lat=pl.latitude,
                                end_lon=pl.longitude,
                                waypoints=[(pl.latitude, pl.longitude)],
                                speed_kmh=0.0,
                            )
                        )
                        cursor_min += stay_dur

                        ret_poly = route_cache[f"{pl.id}->home"]
                        activities.append(
                            DayActivitySpec(
                                id=f"d{d_idx}_return_from_{pl.id}",
                                start_min=cursor_min,
                                duration_min=walk_dur,
                                activity_state="WALKING",
                                place_name=f"Từ {pl.name} về Nhà riêng",
                                place_category="HOME",
                                start_lat=pl.latitude,
                                start_lon=pl.longitude,
                                end_lat=profile.home_latitude,
                                end_lon=profile.home_longitude,
                                waypoints=ret_poly,
                                speed_kmh=profile.avg_walking_speed_kmh,
                            )
                        )
                        cursor_min += walk_dur

                        activities.append(
                            DayActivitySpec(
                                id=f"d{d_idx}_home_after_{pl.id}",
                                start_min=cursor_min,
                                duration_min=15,
                                activity_state="STATIONARY",
                                place_name="Nhà riêng",
                                place_category="HOME",
                                start_lat=profile.home_latitude,
                                start_lon=profile.home_longitude,
                                end_lat=profile.home_latitude,
                                end_lon=profile.home_longitude,
                                waypoints=[(profile.home_latitude, profile.home_longitude)],
                                speed_kmh=0.0,
                            )
                        )
                        cursor_min += 20

            # Auto-inject diverse Anomaly Scenarios A..J strictly in TEST split (NEVER in TRAIN or VAL!)
            if payload.auto_inject_test_anomalies and split_role == "TEST":
                test_idx = d_idx - (train_d + val_d)
                sc_code, exp_alert = test_anomaly_plan[test_idx % len(test_anomaly_plan)]
                cand_lat, cand_lon = OSM_NEW_PLACE_CANDIDATES[test_idx % len(OSM_NEW_PLACE_CANDIDATES)]
                anomalies.append(
                    InjectedAnomalySpec(
                        event_id=f"ev_d{d_idx}_{sc_code}",
                        scenario_code=sc_code,  # type: ignore[arg-type]
                        expected_alert=exp_alert,
                        trigger_min=min(1200, max(540, cursor_min + 20)),
                        duration_min=75 if sc_code in ("C_UNUSUAL_LONG_STAY", "J_MULTIPLE_ANOMALIES") else 20,
                        latitude=cand_lat,
                        longitude=cand_lon,
                        note=f"Auto-injected test scenario {sc_code} (OSM-snapped)",
                    )
                )

            self.db.add(
                SimulationDay(
                    schedule_id=sched.id,
                    day_index=d_idx,
                    virtual_date_vn=cur_date.strftime("%Y-%m-%d"),
                    weekday=wd,
                    split_role=split_role,
                    is_rest_day=is_rest,
                    activities_json=json.dumps([a.model_dump() for a in activities], ensure_ascii=False),
                    anomalies_json=json.dumps([a.model_dump() for a in anomalies], ensure_ascii=False),
                )
            )

        self.db.commit()
        self.db.refresh(sched)
        return sched

    def update_single_day(self, day: SimulationDay, payload: SimulationDayUpdateRequest) -> SimulationDay:
        """Edit one day in Manual Schedule Designer without altering any other day."""
        if payload.is_rest_day is not None:
            day.is_rest_day = payload.is_rest_day
        if payload.activities is not None:
            day.activities_json = json.dumps([a.model_dump() for a in payload.activities], ensure_ascii=False)
        if payload.anomalies is not None:
            day.anomalies_json = json.dumps([a.model_dump() for a in payload.anomalies], ensure_ascii=False)
        sched = self.db.get(SimulationSchedule, day.schedule_id)
        if sched and sched.creation_mode == "AUTO":
            sched.creation_mode = "HYBRID"
        self.db.commit()
        self.db.refresh(day)
        return day

    def copy_day_to_targets(self, schedule_id: str, source_day_index: int, target_day_indices: List[int]) -> int:
        src = self.db.execute(
            select(SimulationDay).where(
                SimulationDay.schedule_id == schedule_id,
                SimulationDay.day_index == source_day_index,
            )
        ).scalar_one_or_none()
        if src is None:
            return 0
        updated = 0
        for t_idx in target_day_indices:
            if t_idx == source_day_index:
                continue
            dst = self.db.execute(
                select(SimulationDay).where(
                    SimulationDay.schedule_id == schedule_id,
                    SimulationDay.day_index == t_idx,
                )
            ).scalar_one_or_none()
            if dst is not None:
                dst.is_rest_day = src.is_rest_day
                dst.activities_json = src.activities_json
                dst.anomalies_json = src.anomalies_json
                updated += 1
        self.db.commit()
        return updated

    def serialize_day(self, d: SimulationDay) -> SimulationDayResponse:
        return SimulationDayResponse(
            id=d.id,
            schedule_id=d.schedule_id,
            day_index=d.day_index,
            virtual_date_vn=d.virtual_date_vn,
            weekday=d.weekday,
            split_role=d.split_role,  # type: ignore[arg-type]
            is_rest_day=bool(d.is_rest_day),
            activities=[DayActivitySpec(**a) for a in json.loads(d.activities_json or "[]")],
            anomalies=[InjectedAnomalySpec(**a) for a in json.loads(d.anomalies_json or "[]")],
        )

    def serialize_schedule(self, s: SimulationSchedule, include_days: bool = True) -> SimulationScheduleResponse:
        days: List[SimulationDayResponse] = []
        if include_days:
            rows = list(
                self.db.execute(
                    select(SimulationDay)
                    .where(SimulationDay.schedule_id == s.id)
                    .order_by(SimulationDay.day_index.asc())
                ).scalars().all()
            )
            days = [self.serialize_day(r) for r in rows]
        return SimulationScheduleResponse(
            id=s.id,
            profile_id=s.profile_id,
            name=s.name,
            creation_mode=s.creation_mode,
            total_days=s.total_days,
            start_date_vn=s.start_date_vn,
            seed=s.seed,
            train_days=s.train_days,
            val_days=s.val_days,
            test_days=s.test_days,
            noise_config=LabNoiseConfig(**json.loads(s.noise_config_json or "{}")),
            days=days,
            created_at=s.created_at,
        )

    # =========================================================================
    # MODULE 4: MULTI-DAY ACCELERATED SIMULATION ENGINE (VIRTUAL TIME)
    # =========================================================================

    def run_accelerated_simulation(
        self,
        schedule: SimulationSchedule,
        req: RunSimulationRequest,
    ) -> SimulationRun:
        """
        Generate Ground Truth & Simulated Raw GPS day-by-day in streaming batches.
        Strictly preserves Virtual Time timestamps (e.g. 06:00 VN on 2026-11-01) regardless of wall-clock speed.
        ZERO writes to production tables!
        """
        t0 = time.perf_counter()
        noise_cfg = req.noise_config or LabNoiseConfig(**json.loads(schedule.noise_config_json or "{}"))
        profile = self.db.get(SimulationProfile, schedule.profile_id)
        assert profile is not None

        stmt = (
            select(SimulationDay)
            .where(SimulationDay.schedule_id == schedule.id)
            .order_by(SimulationDay.day_index.asc())
        )
        if req.day_start is not None:
            stmt = stmt.where(SimulationDay.day_index >= req.day_start)
        if req.day_end is not None:
            stmt = stmt.where(SimulationDay.day_index <= req.day_end)
        days = list(self.db.execute(stmt).scalars().all())

        run = SimulationRun(
            profile_id=schedule.profile_id,
            schedule_id=schedule.id,
            seed=schedule.seed,
            speed_multiplier=req.speed_multiplier,
            status="RUNNING",
            progress_pct=0.0,
            current_day_index=0,
            total_days=len(days),
            noise_config_json=noise_cfg.model_dump_json(),
        )
        self.db.add(run)
        self.db.flush()

        rng = random.Random(schedule.seed)
        sigma_m = NOISE_SIGMA_M.get(noise_cfg.noise_level, 3.5)
        step_sec = max(5, noise_cfg.sampling_interval_sec)

        total_gt = 0
        total_raw = 0

        for idx, day in enumerate(days):
            day_midnight_vn = datetime.strptime(day.virtual_date_vn, "%Y-%m-%d").replace(tzinfo=VN_TZ)
            activities = [DayActivitySpec(**a) for a in json.loads(day.activities_json or "[]")]
            anomalies = [InjectedAnomalySpec(**a) for a in json.loads(day.anomalies_json or "[]")]

            # Expand injected anomaly scenarios A..J into virtual OSM-snapped activities with independent GT labels
            # Guard: NEVER inject anomalies into TRAIN split to prevent Data Leakage!
            if day.split_role == "TRAIN":
                anomalies = []
            for anom_i, anom in enumerate(anomalies):
                cand_lat, cand_lon = OSM_NEW_PLACE_CANDIDATES[(day.day_index + anom_i) % len(OSM_NEW_PLACE_CANDIDATES)]
                a_lat = anom.latitude if anom.latitude is not None else cand_lat
                a_lon = anom.longitude if anom.longitude is not None else cand_lon
                if anom.scenario_code == "B_NEW_LOCATION":
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_B_{anom_i}",
                            start_min=anom.trigger_min,
                            duration_min=18,  # short stay < 60m -> Option B: NO alert
                            activity_state="STATIONARY",
                            place_name="Địa điểm mới (dừng ngắn)",
                            place_category="UNKNOWN",
                            start_lat=a_lat,
                            start_lon=a_lon,
                            end_lat=a_lat,
                            end_lon=a_lon,
                            waypoints=[(a_lat, a_lon)],
                            speed_kmh=0.0,
                            anomaly_label="B_NEW_LOCATION",
                        )
                    )
                elif anom.scenario_code == "C_UNUSUAL_LONG_STAY":
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_C_{anom_i}",
                            start_min=anom.trigger_min,
                            duration_min=max(75, anom.duration_min),
                            activity_state="STATIONARY",
                            place_name="Địa điểm mới (dừng lâu)",
                            place_category="UNKNOWN",
                            start_lat=a_lat,
                            start_lon=a_lon,
                            end_lat=a_lat,
                            end_lon=a_lon,
                            waypoints=[(a_lat, a_lon)],
                            speed_kmh=0.0,
                            anomaly_label="C_UNUSUAL_LONG_STAY",
                        )
                    )
                elif anom.scenario_code == "J_MULTIPLE_ANOMALIES":
                    # Inject TWO distinct OSM-snapped anomalies on the same TEST day (Multi-event evaluation!)
                    dev_a, dev_b = OSM_DEVIATION_PAIR
                    dev_poly = self._route_between(dev_a[0], dev_a[1], dev_b[0], dev_b[1], use_alternative=False)
                    trig_dev = min(1080, anom.trigger_min)
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_J_dev_{anom_i}",
                            start_min=trig_dev,
                            duration_min=12,
                            activity_state="WALKING",
                            place_name="Đi lệch tuyến (Kịch bản kép)",
                            place_category="UNKNOWN",
                            start_lat=dev_poly[0][0],
                            start_lon=dev_poly[0][1],
                            end_lat=dev_poly[-1][0],
                            end_lon=dev_poly[-1][1],
                            waypoints=dev_poly,
                            speed_kmh=4.0,
                            anomaly_label="D_ROUTE_DEVIATION",
                        )
                    )
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_J_stay_{anom_i}",
                            start_min=min(1220, trig_dev + 25),
                            duration_min=max(75, anom.duration_min),
                            activity_state="STATIONARY",
                            place_name="Địa điểm mới dừng lâu (Kịch bản kép)",
                            place_category="UNKNOWN",
                            start_lat=a_lat,
                            start_lon=a_lon,
                            end_lat=a_lat,
                            end_lon=a_lon,
                            waypoints=[(a_lat, a_lon)],
                            speed_kmh=0.0,
                            anomaly_label="C_UNUSUAL_LONG_STAY",
                        )
                    )
                elif anom.scenario_code == "D_ROUTE_DEVIATION":
                    dev_a, dev_b = OSM_DEVIATION_PAIR
                    dev_poly = self._route_between(dev_a[0], dev_a[1], dev_b[0], dev_b[1], use_alternative=False)
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_D_{anom_i}",
                            start_min=anom.trigger_min,
                            duration_min=12,
                            activity_state="WALKING",
                            place_name="Đi lệch tuyến kéo dài",
                            place_category="UNKNOWN",
                            start_lat=dev_poly[0][0],
                            start_lon=dev_poly[0][1],
                            end_lat=dev_poly[-1][0],
                            end_lon=dev_poly[-1][1],
                            waypoints=dev_poly,
                            speed_kmh=4.0,
                            anomaly_label="D_ROUTE_DEVIATION",
                        )
                    )
                elif anom.scenario_code == "G_UNUSUAL_RETURN":
                    # Still outside home 2+ hours past typical_return_min, walking along a real OSM street
                    late_min = min(1320, max(profile.typical_return_min + 120, 780))
                    ret_poly = self._route_between(
                        profile.home_latitude, profile.home_longitude, 21.01142, 105.78658, use_alternative=False
                    )
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_G_{anom_i}",
                            start_min=late_min,
                            duration_min=15,
                            activity_state="WALKING",
                            place_name="Chưa về nhà đúng giờ",
                            place_category="PARK",
                            start_lat=ret_poly[0][0],
                            start_lon=ret_poly[0][1],
                            end_lat=ret_poly[-1][0],
                            end_lon=ret_poly[-1][1],
                            waypoints=ret_poly,
                            speed_kmh=3.2,
                            anomaly_label="G_UNUSUAL_RETURN",
                        )
                    )
                elif anom.scenario_code == "H_GPS_SIGNAL_LOSS":
                    # Genuine OSM walk where middle GPS points are dropped (never fakes positions!)
                    gap_poly = self._route_between(
                        profile.home_latitude, profile.home_longitude, 21.00989, 105.78151, use_alternative=False
                    )
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_H_{anom_i}",
                            start_min=anom.trigger_min,
                            duration_min=12,
                            activity_state="WALKING",
                            place_name="Đoạn mất tín hiệu GPS",
                            place_category="UNKNOWN",
                            start_lat=gap_poly[0][0],
                            start_lon=gap_poly[0][1],
                            end_lat=gap_poly[-1][0],
                            end_lon=gap_poly[-1][1],
                            waypoints=gap_poly,
                            speed_kmh=3.6,
                            anomaly_label="H_GPS_SIGNAL_LOSS",
                        )
                    )
                elif anom.scenario_code == "I_GPS_DRIFT":
                    activities.append(
                        DayActivitySpec(
                            id=f"anom_{day.day_index}_I_{anom_i}",
                            start_min=anom.trigger_min,
                            duration_min=20,
                            activity_state="STATIONARY",
                            place_name="Nhà riêng (GPS Drift)",
                            place_category="HOME",
                            start_lat=profile.home_latitude,
                            start_lon=profile.home_longitude,
                            end_lat=profile.home_latitude,
                            end_lon=profile.home_longitude,
                            waypoints=[(profile.home_latitude, profile.home_longitude)],
                            speed_kmh=0.0,
                            anomaly_label="I_GPS_DRIFT",
                        )
                    )

            activities.sort(key=lambda a: a.start_min)

            gt_batch: List[SimulationGroundTruth] = []
            raw_batch: List[SimulationGpsRecord] = []

            for act in activities:
                act_start_utc = (day_midnight_vn + timedelta(minutes=act.start_min)).astimezone(timezone.utc)
                pts = act.waypoints if act.waypoints else [(act.start_lat, act.start_lon), (act.end_lat, act.end_lon)]
                # Use coarser step during long stationary periods (60s) to keep 30-60 day runs fast & light on RAM
                eff_step = max(step_sec, 60) if act.activity_state == "STATIONARY" else max(step_sec, 15)
                samples = _interpolate_polyline(pts, act.duration_min * 60.0, eff_step)

                for s_i, (off_sec, lat, lon, spd_mps, hdg) in enumerate(samples):
                    v_ts = act_start_utc + timedelta(seconds=off_sec)
                    gt_batch.append(
                        SimulationGroundTruth(
                            run_id=run.id,
                            day_index=day.day_index,
                            virtual_ts=v_ts,
                            latitude=lat,
                            longitude=lon,
                            speed_mps=round(spd_mps, 3),
                            heading_deg=round(hdg, 1),
                            activity_state=act.activity_state,
                            place_label=act.place_name,
                            anomaly_label=act.anomaly_label,
                        )
                    )

                    # Signal loss scenario drops middle points cleanly (never fakes positions!)
                    if act.anomaly_label == "H_GPS_SIGNAL_LOSS" and 1 <= s_i <= len(samples) - 2:
                        continue
                    if noise_cfg.signal_loss_enabled and rng.random() < 0.04:
                        continue

                    drift_sig = 12.0 if act.anomaly_label == "I_GPS_DRIFT" else (sigma_m * 0.7 if noise_cfg.gps_drift_enabled else 0.0)
                    eff_sig = drift_sig if act.activity_state == "STATIONARY" else sigma_m
                    n_lat = lat + (rng.gauss(0, eff_sig) / 111320.0 if eff_sig > 0 else 0.0)
                    n_lon = lon + (rng.gauss(0, eff_sig) / (111320.0 * max(0.2, math.cos(math.radians(lat)))) if eff_sig > 0 else 0.0)
                    acc = max(3.5, round(noise_cfg.accuracy_m + rng.gauss(0, 1.8), 1))
                    is_out = False
                    anom_tag = None
                    if noise_cfg.outlier_jump_enabled and rng.random() < 0.015:
                        n_lat += 0.0045
                        is_out = True
                        anom_tag = "OUTLIER_JUMP"

                    raw_rec = SimulationGpsRecord(
                        run_id=run.id,
                        day_index=day.day_index,
                        virtual_ts=v_ts,
                        latitude=n_lat,
                        longitude=n_lon,
                        accuracy_m=acc,
                        speed_mps=round(max(0.0, spd_mps + rng.gauss(0, 0.15)), 3),
                        heading_deg=round(hdg, 1),
                        source="routine_lab_sim",
                        is_simulated=True,
                        is_outlier=is_out,
                        anomaly_tag=anom_tag,
                    )
                    raw_batch.append(raw_rec)

                    if noise_cfg.duplicate_enabled and rng.random() < 0.02:
                        raw_batch.append(
                            SimulationGpsRecord(
                                run_id=run.id,
                                day_index=day.day_index,
                                virtual_ts=v_ts,
                                latitude=n_lat,
                                longitude=n_lon,
                                accuracy_m=acc,
                                speed_mps=raw_rec.speed_mps,
                                heading_deg=raw_rec.heading_deg,
                                source="routine_lab_sim",
                                is_simulated=True,
                                is_outlier=is_out,
                                anomaly_tag="DUPLICATE",
                            )
                        )

            if noise_cfg.out_of_order_enabled and len(raw_batch) >= 4:
                for k in range(1, len(raw_batch) - 1, 25):
                    raw_batch[k], raw_batch[k + 1] = raw_batch[k + 1], raw_batch[k]

            # Flush day batch immediately to SQLite (keeps RAM footprint small even for 60 days!)
            self.db.bulk_save_objects(gt_batch)
            self.db.bulk_save_objects(raw_batch)
            total_gt += len(gt_batch)
            total_raw += len(raw_batch)
            run.current_day_index = day.day_index
            run.progress_pct = round(((idx + 1) / max(1, len(days))) * 100.0, 1)
            self.db.commit()

        run.status = "COMPLETED"
        run.progress_pct = 100.0
        run.total_gt_points = total_gt
        run.total_raw_points = total_raw
        run.runtime_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        self.db.commit()
        self.db.refresh(run)
        return run

    def serialize_run(self, r: SimulationRun) -> SimulationRunResponse:
        return SimulationRunResponse(
            id=r.id,
            profile_id=r.profile_id,
            schedule_id=r.schedule_id,
            seed=r.seed,
            speed_multiplier=r.speed_multiplier,
            status=r.status,
            progress_pct=r.progress_pct,
            current_day_index=r.current_day_index,
            total_days=r.total_days,
            total_gt_points=r.total_gt_points,
            total_raw_points=r.total_raw_points,
            runtime_ms=r.runtime_ms,
            noise_config=LabNoiseConfig(**json.loads(r.noise_config_json or "{}")),
            learned_routine=json.loads(r.learned_routine_json or "{}"),
            created_at=r.created_at,
        )

    # =========================================================================
    # ADMIN ISOLATED CLEANUP (NEVER TOUCHES REAL GPS / REAL DEVICES)
    # =========================================================================

    def delete_run(self, run_id: str) -> Dict[str, Any]:
        """Delete a single SimulationRun and all cascaded GT, Raw GPS, and Evaluation rows."""
        run = self.db.get(SimulationRun, run_id)
        if run is None:
            raise ValueError("Không tìm thấy phiên mô phỏng.")
        self.db.delete(run)
        self.db.commit()
        return {"deleted": True, "run_id": run_id}

    def delete_schedule(self, schedule_id: str) -> Dict[str, Any]:
        """Delete a SimulationSchedule and all cascaded days, runs, GT, Raw GPS, and evaluations."""
        sched = self.db.get(SimulationSchedule, schedule_id)
        if sched is None:
            raise ValueError("Không tìm thấy lịch trình mô phỏng.")
        self.db.delete(sched)
        self.db.commit()
        return {"deleted": True, "schedule_id": schedule_id}

    def delete_all_simulation_data(self) -> Dict[str, int]:
        """
        Admin-only cleanup of ALL Routine Lab simulation tables (`simulation_*`).
        Strictly NEVER touches `location_records`, real `devices`, `alerts`, or real `routine_profiles`.
        """
        from app.models import SimulationEvaluationResult

        ev_cnt = self.db.execute(delete(SimulationEvaluationResult)).rowcount or 0
        raw_cnt = self.db.execute(delete(SimulationGpsRecord)).rowcount or 0
        gt_cnt = self.db.execute(delete(SimulationGroundTruth)).rowcount or 0
        run_cnt = self.db.execute(delete(SimulationRun)).rowcount or 0
        day_cnt = self.db.execute(delete(SimulationDay)).rowcount or 0
        sched_cnt = self.db.execute(delete(SimulationSchedule)).rowcount or 0
        self.db.commit()
        return {
            "evaluations_deleted": ev_cnt,
            "raw_gps_deleted": raw_cnt,
            "ground_truth_deleted": gt_cnt,
            "runs_deleted": run_cnt,
            "days_deleted": day_cnt,
            "schedules_deleted": sched_cnt,
        }
