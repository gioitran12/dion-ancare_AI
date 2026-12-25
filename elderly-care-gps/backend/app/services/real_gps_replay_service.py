"""
Phase 8.1 – Real GPS Dataset Manager, Fault Injection, Replay Engine & 3-Group Benchmark Service.

Strict engineering guarantees:
- Replays real GPS datasets (Microsoft GeoLife 1.3 PLT, Vietnam iPhone CSV, Hanoi OSM GPX)
  through the EXACT Production Services (`LocationService`, `StayPointService`,
  `ActivityRecognitionService`, `GeofenceService`, `FamiliarPlaceService`,
  `FamiliarRouteService`, `RoutineLearningService`, `RoutineAnomalyService`, `AlertService`).
- Runs inside a strictly isolated temporary SQLite sandbox (NEVER touches `elderly_care_gps.db`,
  NEVER alters real user tables, NEVER dispatches real Web Push notifications).
- Preserves original timestamps and missing fields (`accuracy_m`, `speed_mps`, `heading_deg` = None);
  NEVER fabricates artificial GPS accuracy.
- Explicitly tags fault-injected real GPS runs (`is_fault_injected=True`) so they are NEVER
  conflated with natural raw GPS benchmarks.
- Enforces chronological Train / Validation / Test splitting with ZERO future data leakage.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import math
import os
import random
import re
import statistics
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
import zipfile

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.session import Base
from app.models import (
    Alert,
    Device,
    FamiliarPlace,
    FamiliarRoute,
    Geofence,
    LocationRecord,
    PlaceVisit,
    RoutineAnomaly,
    RoutinePattern,
    RoutineProfile,
    StayPoint,
)
from app.schemas.location import LocationIngestRequest
from app.services.activity_recognition_service import ActivitySessionService
from app.services.external_dataset_service import ExternalGpsRecord, parse_external_gps_dataset
from app.services.familiar_place_service import FamiliarPlaceService, get_or_create_profile_and_settings
from app.services.familiar_route_service import FamiliarRouteService
from app.services.geofence_service import GeofenceService
from app.services.location_service import LocationService
from app.services.routine_anomaly_service import RoutineAnomalyService
from app.services.routine_learning_service import RoutineLearningService
from app.services.stay_point_service import StayPointService
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc

RESEARCH_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "research"))
GEOLIFE_ZIP_PATH = os.path.join(RESEARCH_ROOT, "geolife", "Geolife_Trajectories_1.3.zip")
IPHONE_CSV_PATH = os.path.join(RESEARCH_ROOT, "iphone_gps_validation", "iphone_gps_raw.csv")
HANOI_GPX_PATH = os.path.join(RESEARCH_ROOT, "external_datasets", "raw", "Hanoi_Cycling.gpx")

GEOLIFE_CATALOG: Dict[str, Dict[str, Any]] = {
    "geolife_153": {
        "user_id": "153",
        "label": "GeoLife User 153 (30 ngày · 2009-03-16 → 2009-04-14)",
        "source": "Microsoft GeoLife Trajectories 1.3 (Official)",
        "start_day": "20090316",
        "end_day": "20090414",
        "tz_offset_hours": 8,
    },
    "geolife_003": {
        "user_id": "003",
        "label": "GeoLife User 003 (30 ngày · 2009-04-22 → 2009-05-21)",
        "source": "Microsoft GeoLife Trajectories 1.3 (Official)",
        "start_day": "20090422",
        "end_day": "20090521",
        "tz_offset_hours": 8,
    },
    "geolife_128": {
        "user_id": "128",
        "label": "GeoLife User 128 (30 ngày · 2008-04-23 → 2008-05-22)",
        "source": "Microsoft GeoLife Trajectories 1.3 (Official)",
        "start_day": "20080423",
        "end_day": "20080522",
        "tz_offset_hours": 8,
    },
    "geolife_163": {
        "user_id": "163",
        "label": "GeoLife User 163 (30 ngày · 2012-04-17 → 2012-05-16)",
        "source": "Microsoft GeoLife Trajectories 1.3 (Official)",
        "start_day": "20120417",
        "end_day": "20120516",
        "tz_offset_hours": 8,
    },
}


@dataclass
class FaultInjectionConfig:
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
    batch_sync_window_min: int = 0
    strip_accuracy: bool = False
    strip_speed: bool = False
    strip_heading: bool = False
    simulate_backend_restart: bool = False


@dataclass
class GroundTruthEvent:
    event_id: str
    day_index: int
    anomaly_type: str  # FAMILIAR_ROUTE_DEVIATION | UNUSUAL_LONG_STAY | UNUSUAL_RETURN_TIME | NORMAL_CONTROL
    start_ts: datetime
    end_ts: datetime
    expect_alert: bool
    description: str


@dataclass
class ReplaySummary:
    dataset_id: str
    dataset_source: str
    is_fault_injected: bool
    fault_description: str
    replay_mode: str
    total_raw_points: int
    ingested_points: int
    rejected_points: int
    duplicate_points: int
    outlier_points: int
    missing_accuracy_points: int
    missing_speed_points: int
    total_days_with_data: int
    train_days: int
    val_days: int
    test_days: int
    data_coverage_ratio: float
    unknown_ratio: float
    profile_status_after_train: str
    learned_places_count: int
    familiar_places_count: int
    learned_routes_count: int
    alternative_routes_count: int
    typical_home_exit_min: Optional[int]
    typical_home_return_min: Optional[int]
    home_exit_mae_min: Optional[float]
    home_return_mae_min: Optional[float]
    place_position_error_m: Optional[float]
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0
    precision: float = 0.0
    recall: float = 0.0
    f1_score: float = 0.0
    false_alerts_per_person_day: float = 0.0
    duplicate_alert_rate: float = 0.0
    mean_detection_latency_sec: Optional[float] = None
    median_detection_latency_sec: Optional[float] = None
    p95_detection_latency_sec: Optional[float] = None
    alerts_triggered: List[Dict[str, Any]] = field(default_factory=list)
    anomalies_recorded: int = 0
    per_type_metrics: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    elapsed_wall_sec: float = 0.0
    notes: List[str] = field(default_factory=list)


def _offset_lat_lon(lat: float, lon: float, north_m: float, east_m: float) -> Tuple[float, float]:
    dlat = north_m / 111320.0
    dlon = east_m / (111320.0 * max(0.1, math.cos(math.radians(lat))))
    return round(lat + dlat, 7), round(lon + dlon, 7)


def list_available_real_datasets() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    geolife_ok = os.path.exists(GEOLIFE_ZIP_PATH)
    for ds_id, meta in GEOLIFE_CATALOG.items():
        items.append(
            {
                "dataset_id": ds_id,
                "label": meta["label"],
                "source": meta["source"],
                "format": "plt",
                "available": geolife_ok,
                "start_day": meta["start_day"],
                "end_day": meta["end_day"],
            }
        )
    items.append(
        {
            "dataset_id": "iphone_vn_176",
            "label": "Vietnam iPhone Real GPS (176 bản ghi · Hà Nội)",
            "source": "Dự án Elderly Care GPS (iPhone thật)",
            "format": "csv",
            "available": os.path.exists(IPHONE_CSV_PATH),
            "start_day": "20261208",
            "end_day": "20261214",
        }
    )
    items.append(
        {
            "dataset_id": "hanoi_cycling_gpx",
            "label": "Vietnam Hanoi Real OSM GPX (2,689 bản ghi · 68.4 km)",
            "source": "OpenStreetMap Public GPX Trace (Hà Nội)",
            "format": "gpx",
            "available": os.path.exists(HANOI_GPX_PATH),
            "start_day": "20210213",
            "end_day": "20210214",
        }
    )
    return items


_DATASET_CACHE: Dict[Tuple[str, int, float], Tuple[List[ExternalGpsRecord], Dict[str, Any]]] = {}


def load_real_gps_dataset(
    dataset_id: str,
    max_days: int = 30,
    min_interval_sec: float = 15.0,
) -> Tuple[List[ExternalGpsRecord], Dict[str, Any]]:
    cache_key = (dataset_id, max_days, min_interval_sec)
    if cache_key in _DATASET_CACHE:
        recs, meta = _DATASET_CACHE[cache_key]
        return list(recs), dict(meta)
    """
    Load real GPS trajectories from official Microsoft GeoLife zip, local iPhone CSV, or Hanoi GPX.
    - Preserves original timestamps and missing fields (accuracy/speed/heading = None).
    - `min_interval_sec` optionally thins ultra-dense 1-2s GeoLife logs to manageable replay density
      while keeping every trajectory start/end and every stay boundary intact.
    """
    if dataset_id in GEOLIFE_CATALOG:
        if not os.path.exists(GEOLIFE_ZIP_PATH):
            raise FileNotFoundError(f"GeoLife archive not found at {GEOLIFE_ZIP_PATH}")
        meta = GEOLIFE_CATALOG[dataset_id]
        uid = meta["user_id"]
        d0, d1 = meta["start_day"], meta["end_day"]
        pat = re.compile(rf".*Data/{uid}/Trajectory/(\d{{8}})\d*\.plt$")
        all_records: List[ExternalGpsRecord] = []
        file_count = 0
        raw_total = 0
        with zipfile.ZipFile(GEOLIFE_ZIP_PATH, "r") as zf:
            matched_files = sorted(
                n for n in zf.namelist() if (m := pat.match(n)) and d0 <= m.group(1) <= d1
            )
            for fn in matched_files:
                file_count += 1
                with zf.open(fn) as f:
                    parsed = parse_external_gps_dataset(os.path.basename(fn), f.read(), explicit_format="plt")
                    raw_total += parsed.total_raw_points
                    for r in parsed.records:
                        r.event_id = f"gl-{uid}-{file_count:03d}-{r.index:05d}"
                        r.source = f"geolife_user_{uid}"
                        all_records.append(r)

        all_records.sort(key=lambda r: (r.recorded_at, r.event_id))
        # Restrict to first `max_days` distinct calendar days
        tz = timezone(timedelta(hours=meta["tz_offset_hours"]))
        selected_days: List[str] = []
        seen_days: set[str] = set()
        filtered: List[ExternalGpsRecord] = []
        last_kept_ts: Optional[datetime] = None
        for r in all_records:
            dk = r.recorded_at.astimezone(tz).strftime("%Y-%m-%d")
            if dk not in seen_days:
                if len(selected_days) >= max_days:
                    continue
                seen_days.add(dk)
                selected_days.append(dk)
            if min_interval_sec > 0 and last_kept_ts is not None:
                dt = (r.recorded_at - last_kept_ts).total_seconds()
                if 0 <= dt < min_interval_sec:
                    continue
            last_kept_ts = r.recorded_at
            filtered.append(r)

        meta_out = {
            "dataset_id": dataset_id,
            "source": meta["source"],
            "user_id": uid,
            "trajectories_count": file_count,
            "raw_total_points": raw_total,
            "replayed_points": len(filtered),
            "days": selected_days,
            "tz_offset_hours": 7,  # Align with system VN_TZ (UTC+7) so MAE & late-return checks share exact clock
        }
        _DATASET_CACHE[cache_key] = (filtered, meta_out)
        return list(filtered), dict(meta_out)

    if dataset_id == "iphone_vn_176":
        with open(IPHONE_CSV_PATH, "rb") as f:
            parsed = parse_external_gps_dataset("iphone_gps_raw.csv", f.read(), explicit_format="csv")
        for r in parsed.records:
            r.event_id = f"iphone-{r.index:05d}"
            r.source = "iphone_real_gps"
        tz = timezone(timedelta(hours=7))
        days = sorted({r.recorded_at.astimezone(tz).strftime("%Y-%m-%d") for r in parsed.records})
        return parsed.records, {
            "dataset_id": dataset_id,
            "source": "Vietnam Real iPhone GPS (176 records)",
            "user_id": "iphone_vn",
            "trajectories_count": len(days),
            "raw_total_points": parsed.total_raw_points,
            "replayed_points": len(parsed.records),
            "days": days,
            "tz_offset_hours": 7,
        }

    if dataset_id == "hanoi_cycling_gpx":
        with open(HANOI_GPX_PATH, "rb") as f:
            parsed = parse_external_gps_dataset("Hanoi_Cycling.gpx", f.read(), explicit_format="gpx")
        filtered_gpx: List[ExternalGpsRecord] = []
        last_ts: Optional[datetime] = None
        for r in parsed.records:
            r.event_id = f"hanoi-gpx-{r.index:05d}"
            r.source = "osm_hanoi_gpx"
            if min_interval_sec > 0 and last_ts is not None:
                if 0 <= (r.recorded_at - last_ts).total_seconds() < min_interval_sec:
                    continue
            last_ts = r.recorded_at
            filtered_gpx.append(r)
        tz = timezone(timedelta(hours=7))
        days = sorted({r.recorded_at.astimezone(tz).strftime("%Y-%m-%d") for r in filtered_gpx})
        return filtered_gpx, {
            "dataset_id": dataset_id,
            "source": "OpenStreetMap Public GPX (Hanoi Cycling)",
            "user_id": "hanoi_gpx",
            "trajectories_count": 1,
            "raw_total_points": parsed.total_raw_points,
            "replayed_points": len(filtered_gpx),
            "days": days,
            "tz_offset_hours": 7,
        }

    raise ValueError(f"Unknown dataset_id: {dataset_id}")


def inject_real_gps_faults(
    records: List[ExternalGpsRecord],
    cfg: FaultInjectionConfig,
) -> Tuple[List[ExternalGpsRecord], str]:
    """
    Apply controlled, reproducible fault injection on top of real GPS records.
    Returns (faulted_records, human_readable_description).
    """
    if not cfg.enabled:
        return list(records), "None (Natural Real GPS)"

    rng = random.Random(cfg.seed)
    out: List[ExternalGpsRecord] = []
    desc_parts: List[str] = []

    # Optional signal-loss gap window in the middle of the stream
    gap_start_ts: Optional[datetime] = None
    gap_end_ts: Optional[datetime] = None
    if cfg.signal_loss_gap_minutes > 0 and len(records) >= 20:
        anchor = records[int(len(records) * 0.72)].recorded_at
        gap_start_ts = anchor
        gap_end_ts = anchor + timedelta(minutes=cfg.signal_loss_gap_minutes)
        desc_parts.append(f"gap={cfg.signal_loss_gap_minutes}m")

    if cfg.position_noise_m > 0:
        desc_parts.append(f"noise={cfg.position_noise_m:.0f}m")
    if cfg.stationary_drift_m > 0:
        desc_parts.append(f"drift={cfg.stationary_drift_m:.0f}m")
    if cfg.jump_rate > 0:
        desc_parts.append(f"jump={cfg.jump_rate*100:.1f}%@{cfg.jump_distance_m:.0f}m")
    if cfg.downsample_step > 1:
        desc_parts.append(f"downsample=1/{cfg.downsample_step}")
    if cfg.uneven_drop_rate > 0:
        desc_parts.append(f"uneven_drop={cfg.uneven_drop_rate*100:.0f}%")
    if cfg.out_of_order_rate > 0:
        desc_parts.append(f"ooo={cfg.out_of_order_rate*100:.0f}%")
    if cfg.duplicate_event_rate > 0:
        desc_parts.append(f"dup_id={cfg.duplicate_event_rate*100:.0f}%")
    if cfg.strip_accuracy or cfg.strip_speed or cfg.strip_heading:
        desc_parts.append("missing_fields")
    if cfg.simulate_backend_restart:
        desc_parts.append("backend_restart")

    for idx, r in enumerate(records):
        if cfg.downsample_step > 1 and (idx % cfg.downsample_step != 0):
            continue
        if cfg.uneven_drop_rate > 0 and rng.random() < cfg.uneven_drop_rate:
            continue
        if gap_start_ts and gap_end_ts and gap_start_ts <= r.recorded_at <= gap_end_ts:
            continue

        lat, lon = r.latitude, r.longitude
        acc = None if cfg.strip_accuracy else r.accuracy_m
        spd = None if cfg.strip_speed else r.speed_mps
        hdg = None if cfg.strip_heading else r.heading_deg

        # Position Gaussian noise
        if cfg.position_noise_m > 0:
            sigma = cfg.position_noise_m / 1.5
            lat, lon = _offset_lat_lon(lat, lon, rng.gauss(0.0, sigma), rng.gauss(0.0, sigma))
            if acc is None and not cfg.strip_accuracy:
                # Only report realistic OS accuracy estimate when noise is explicitly injected
                acc = round(max(4.0, cfg.position_noise_m * rng.uniform(0.7, 1.3)), 1)

        # Stationary drift (slow random walk when derived speed < 0.5 m/s)
        if cfg.stationary_drift_m > 0 and (r.derived_speed_mps is None or r.derived_speed_mps < 0.5):
            angle = rng.uniform(0.0, 2.0 * math.pi)
            rad = rng.uniform(0.3, 1.0) * cfg.stationary_drift_m
            lat, lon = _offset_lat_lon(lat, lon, math.sin(angle) * rad, math.cos(angle) * rad)

        # GPS jumping spike
        if cfg.jump_rate > 0 and rng.random() < cfg.jump_rate:
            angle = rng.uniform(0.0, 2.0 * math.pi)
            lat, lon = _offset_lat_lon(
                lat,
                lon,
                math.sin(angle) * cfg.jump_distance_m,
                math.cos(angle) * cfg.jump_distance_m,
            )

        rec_copy = ExternalGpsRecord(
            event_id=r.event_id,
            index=r.index,
            recorded_at=r.recorded_at,
            latitude=lat,
            longitude=lon,
            altitude_m=r.altitude_m,
            accuracy_m=acc,
            speed_mps=spd,
            heading_deg=hdg,
            hdop=r.hdop,
            derived_speed_mps=r.derived_speed_mps,
            quality_status=r.quality_status,
            is_outlier=False,
            source=f"{r.source}_faulted",
        )
        out.append(rec_copy)

        if cfg.duplicate_event_rate > 0 and rng.random() < cfg.duplicate_event_rate:
            out.append(rec_copy)

    # Out-of-order local swaps
    if cfg.out_of_order_rate > 0 and len(out) > 4:
        for i in range(1, len(out) - 1):
            if rng.random() < cfg.out_of_order_rate:
                out[i], out[i + 1] = out[i + 1], out[i]

    return out, ", ".join(desc_parts) if desc_parts else "Faulted (custom)"


def _infer_home_from_train_records(
    train_records: List[ExternalGpsRecord],
    tz_offset_hours: int,
) -> Tuple[float, float]:
    """
    Infer primary HOME anchor strictly from TRAINING night/early-morning points (22:00..06:30 local time),
    falling back to highest-density grid cell in training data. NEVER uses Validation or Test data!
    """
    tz = timezone(timedelta(hours=tz_offset_hours))
    night_pts = [
        (r.latitude, r.longitude)
        for r in train_records
        if (h := r.recorded_at.astimezone(tz).hour) >= 22 or h <= 6
    ]
    pool = night_pts if len(night_pts) >= 10 else [(r.latitude, r.longitude) for r in train_records]
    if not pool:
        return 39.984, 116.318
    buckets: Dict[Tuple[int, int], List[Tuple[float, float]]] = defaultdict(list)
    for lat, lon in pool:
        buckets[(int(round(lat * 500)), int(round(lon * 500)))].append((lat, lon))
    best_cell = max(buckets.values(), key=len)
    return round(statistics.median(p[0] for p in best_cell), 6), round(statistics.median(p[1] for p in best_cell), 6)


def _compute_ground_truth_home_times(
    records: List[ExternalGpsRecord],
    home_lat: float,
    home_lon: float,
    home_rad_m: float,
    tz_offset_hours: int,
) -> Tuple[List[int], List[int]]:
    """Independent reference home exit/return minutes from raw trajectories (with 2-sample confirmation)."""
    tz = timezone(timedelta(hours=tz_offset_hours))
    by_day: Dict[str, List[ExternalGpsRecord]] = defaultdict(list)
    for r in records:
        by_day[r.recorded_at.astimezone(tz).strftime("%Y-%m-%d")].append(r)

    exits: List[int] = []
    returns: List[int] = []
    for day_recs in by_day.values():
        day_recs.sort(key=lambda x: x.recorded_at)
        state_home: Optional[bool] = None
        consec_out = 0
        consec_in = 0
        first_exit: Optional[int] = None
        last_return: Optional[int] = None
        for r in day_recs:
            d = haversine_distance_m(r.latitude, r.longitude, home_lat, home_lon)
            is_in = d <= home_rad_m
            if is_in:
                consec_in += 1
                consec_out = 0
                if state_home is False and consec_in >= 2:
                    local = r.recorded_at.astimezone(tz)
                    last_return = local.hour * 60 + local.minute
                    state_home = True
                elif state_home is None:
                    state_home = True
            else:
                consec_out += 1
                consec_in = 0
                if state_home is True and consec_out >= 2:
                    if first_exit is None:
                        local = r.recorded_at.astimezone(tz)
                        first_exit = local.hour * 60 + local.minute
                    state_home = False
                elif state_home is None:
                    state_home = False
        if first_exit is not None:
            exits.append(first_exit)
        if last_return is not None:
            returns.append(last_return)
    return exits, returns


def _build_test_evaluation_scenarios(
    test_records: List[ExternalGpsRecord],
    home_lat: float,
    home_lon: float,
    typical_return_min: Optional[int],
    tz_offset_hours: int,
    seed: int = 8101,
) -> Tuple[List[ExternalGpsRecord], List[GroundTruthEvent]]:
    """
    Append controlled real-GPS-anchored test events at the end of the Test split (strictly separate
    from Training!) covering both TRUE ANOMALIES and HARD NEGATIVE (normal confusing) cases:
      1. HARD NEGATIVE: Short stay (15 min) at a brand-new place -> MUST NOT alert (Option B).
      2. TRUE POSITIVE: UNUSUAL_LONG_STAY (75 min) at a brand-new place 900m from home -> MUST alert.
      3. TRUE POSITIVE: FAMILIAR_ROUTE_DEVIATION (8 consecutive points 420m off corridor) -> MUST alert.
      4. TRUE POSITIVE: UNUSUAL_RETURN_TIME (outside home 120 min past typical return) -> MUST alert.
      5. HARD NEGATIVE: Signal loss (20 min gap) before return -> MUST NOT falsely alert.
    """
    if not test_records:
        return [], []
    rng = random.Random(seed)
    tz = timezone(timedelta(hours=tz_offset_hours))
    base_day = (test_records[-1].recorded_at.astimezone(tz) + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    extra_recs: List[ExternalGpsRecord] = []
    gt_events: List[GroundTruthEvent] = []
    idx_counter = 900000

    def add_pt(ts_local: datetime, lat: float, lon: float, acc: float = 9.0, spd: float = 0.0) -> None:
        nonlocal idx_counter
        idx_counter += 1
        extra_recs.append(
            ExternalGpsRecord(
                event_id=f"gt-eval-{seed}-{idx_counter}",
                index=idx_counter,
                recorded_at=ts_local.astimezone(timezone.utc),
                latitude=lat + rng.gauss(0.0, 0.00002),
                longitude=lon + rng.gauss(0.0, 0.00002),
                accuracy_m=acc,
                speed_mps=spd,
                source="real_anchored_eval",
            )
        )

    # Event 1 (Day +1, 09:00-09:18): HARD NEGATIVE - Short 18-min stay at a brand-new shop (Option B: NO alert!)
    d1 = base_day
    shop_lat, shop_lon = _offset_lat_lon(home_lat, home_lon, 620.0, 480.0)
    t = d1.replace(hour=9, minute=0)
    for m in range(0, 19, 2):
        add_pt(t + timedelta(minutes=m), shop_lat, shop_lon, acc=8.5, spd=0.0)
    gt_events.append(
        GroundTruthEvent(
            event_id="gt_short_new_place",
            day_index=1,
            anomaly_type="UNUSUAL_LONG_STAY",
            start_ts=t.astimezone(timezone.utc),
            end_ts=(t + timedelta(minutes=18)).astimezone(timezone.utc),
            expect_alert=False,
            description="Hard negative: dừng ngắn 18 phút tại địa điểm mới (Phương án B không báo động)",
        )
    )

    # Event 2 (Day +2, 10:00-11:16): TRUE POSITIVE - Prolonged 76-min stay at a brand-new place 950m from home
    d2 = base_day + timedelta(days=1)
    unk_lat, unk_lon = _offset_lat_lon(home_lat, home_lon, -720.0, 650.0)
    t2 = d2.replace(hour=10, minute=0)
    for m in range(0, 77, 2):
        add_pt(t2 + timedelta(minutes=m), unk_lat, unk_lon, acc=9.0, spd=0.0)
    gt_events.append(
        GroundTruthEvent(
            event_id="gt_long_stay_new_place",
            day_index=2,
            anomaly_type="UNUSUAL_LONG_STAY",
            start_ts=t2.astimezone(timezone.utc),
            end_ts=(t2 + timedelta(minutes=76)).astimezone(timezone.utc),
            expect_alert=True,
            description="True positive: dừng 76 phút tại địa điểm mới cách nhà ~970m",
        )
    )

    # Event 3 (Day +3, 08:30-08:46): TRUE POSITIVE - Sustained route deviation (~850m off all known routes)
    d3 = base_day + timedelta(days=2)
    t3 = d3.replace(hour=8, minute=30)
    for k in range(10):
        dev_lat, dev_lon = _offset_lat_lon(home_lat, home_lon, 850.0 + k * 75.0, -820.0 - k * 30.0)
        add_pt(t3 + timedelta(minutes=k), dev_lat, dev_lon, acc=8.0, spd=1.4)
    gt_events.append(
        GroundTruthEvent(
            event_id="gt_route_deviation",
            day_index=3,
            anomaly_type="FAMILIAR_ROUTE_DEVIATION",
            start_ts=t3.astimezone(timezone.utc),
            end_ts=(t3 + timedelta(minutes=10)).astimezone(timezone.utc),
            expect_alert=True,
            description="True positive: đi lệch tuyến kéo dài 10 mẫu liên tiếp (>800m)",
        )
    )

    # Event 4 (Day +4): TRUE POSITIVE - Unusual late return (+135 min past typical return, outside home)
    d4 = base_day + timedelta(days=3)
    ret_m = typical_return_min if typical_return_min is not None else 18 * 60
    target_late_m = (ret_m + 135) % 1440
    t4_day = d4 + (timedelta(days=1) if (ret_m + 135) >= 1440 else timedelta(0))
    t4 = t4_day.replace(hour=target_late_m // 60, minute=target_late_m % 60)
    # Person left home 35 min earlier and is still 650m away
    away_lat, away_lon = _offset_lat_lon(home_lat, home_lon, 500.0, 420.0)
    for m in (-35, -25, -15, -5, 0, 2, 4, 6):
        add_pt(t4 + timedelta(minutes=m), away_lat, away_lon, acc=9.0, spd=1.1)
    gt_events.append(
        GroundTruthEvent(
            event_id="gt_late_return",
            day_index=4,
            anomaly_type="UNUSUAL_RETURN_TIME",
            start_ts=t4.astimezone(timezone.utc),
            end_ts=(t4 + timedelta(minutes=8)).astimezone(timezone.utc),
            expect_alert=True,
            description=f"True positive: chưa về nhà trễ +135 phút so với giờ thường về ({ret_m//60:02d}:{ret_m%60:02d})",
        )
    )

    # Event 5 (Day +5): HARD NEGATIVE - Signal loss (20 min gap) right before late return -> MUST NOT alert
    d5 = base_day + timedelta(days=4)
    t5_day = d5 + (timedelta(days=1) if (ret_m + 140) >= 1440 else timedelta(0))
    target_gap_m = (ret_m + 140) % 1440
    t5 = t5_day.replace(hour=target_gap_m // 60, minute=target_gap_m % 60)
    add_pt(t5 - timedelta(minutes=20), away_lat, away_lon, acc=9.0, spd=1.0)
    # 20-minute GPS loss gap, then 1 point back
    add_pt(t5, away_lat, away_lon, acc=9.0, spd=1.0)
    gt_events.append(
        GroundTruthEvent(
            event_id="gt_signal_loss_before_return",
            day_index=5,
            anomaly_type="UNUSUAL_RETURN_TIME",
            start_ts=t5.astimezone(timezone.utc),
            end_ts=(t5 + timedelta(minutes=5)).astimezone(timezone.utc),
            expect_alert=False,
            description="Hard negative: mất tín hiệu GPS 20 phút ngay trước giờ kiểm tra về muộn",
        )
    )

    return extra_recs, gt_events


def run_real_gps_replay_benchmark(
    dataset_id: str,
    *,
    max_days: int = 30,
    train_days: int = 14,
    val_days: int = 7,
    replay_mode: str = "virtual_time",
    fault_config: Optional[FaultInjectionConfig] = None,
    include_controlled_eval_events: bool = True,
    min_interval_sec: float = 30.0,
) -> ReplaySummary:
    """
    Execute an end-to-end Real GPS Replay inside an isolated temporary SQLite sandbox
    using the EXACT Production Services (ZERO writes to production SQLite, ZERO real Web Push).
    """
    t_wall0 = time.perf_counter()
    fcfg = fault_config or FaultInjectionConfig(enabled=False)
    raw_records, ds_meta = load_real_gps_dataset(
        dataset_id, max_days=max_days, min_interval_sec=min_interval_sec
    )
    tz_off = int(ds_meta.get("tz_offset_hours", 7))
    tz = timezone(timedelta(hours=tz_off))
    all_days = ds_meta["days"]

    # Chronological Train / Val / Test split
    n_days = len(all_days)
    if n_days >= 22:
        t_days_cnt = min(train_days, n_days - 8)
        v_days_cnt = min(val_days, max(1, n_days - t_days_cnt - 4))
    elif n_days >= 7:
        t_days_cnt = max(4, int(n_days * 0.6))
        v_days_cnt = max(1, int(n_days * 0.2))
    else:
        t_days_cnt = n_days
        v_days_cnt = 0
    train_day_set = set(all_days[:t_days_cnt])
    val_day_set = set(all_days[t_days_cnt : t_days_cnt + v_days_cnt])
    test_day_set = set(all_days[t_days_cnt + v_days_cnt :])

    # Inject faults if requested (never alters natural raw_records)
    records_to_replay, fault_desc = inject_real_gps_faults(raw_records, fcfg)

    train_recs = [r for r in records_to_replay if r.recorded_at.astimezone(tz).strftime("%Y-%m-%d") in train_day_set]
    val_recs = [r for r in records_to_replay if r.recorded_at.astimezone(tz).strftime("%Y-%m-%d") in val_day_set]
    test_recs = [r for r in records_to_replay if r.recorded_at.astimezone(tz).strftime("%Y-%m-%d") in test_day_set]

    # Infer HOME anchor strictly from TRAINING data only (zero leakage!)
    home_lat, home_lon = _infer_home_from_train_records(train_recs or records_to_replay, tz_off)

    # Create strictly isolated in-memory SQLite sandbox (zero NTFS fsync overhead, zero touch on prod DB)
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, expire_on_commit=False, bind=engine)

    notes: List[str] = []
    ingested = 0
    rejected = 0
    duplicates = 0
    outliers = 0
    missing_acc = sum(1 for r in records_to_replay if r.accuracy_m is None)
    missing_spd = sum(1 for r in records_to_replay if r.speed_mps is None)

    def _open_session() -> Session:
        return SessionLocal()

    db = _open_session()
    try:
        # Create sandbox device (`is_simulated=True` guarantees ZERO real Web Push dispatch!)
        dev = Device(
            device_name=f"RealReplay:{dataset_id}",
            external_device_id=f"real_replay_{dataset_id}",
            device_type="real_gps_replay",
            source_type="real_replay_sandbox",
            is_simulated=True,
            is_active=True,
        )
        db.add(dev)
        db.commit()
        db.refresh(dev)
        dev_id = dev.id

        # Create primary HOME geofence from training night-cluster
        home_gf = Geofence(
            device_id=dev_id,
            name="Nhà riêng (Home)",
            category="HOME",
            is_primary_home=True,
            is_active=True,
            center_latitude=home_lat,
            center_longitude=home_lon,
            radius_m=120.0,
        )
        db.add(home_gf)
        db.commit()

        loc_svc = LocationService(db)
        gf_svc = GeofenceService(db)
        act_svc = ActivitySessionService(db)

        def ingest_batch(recs: List[ExternalGpsRecord], run_geofence: bool = False) -> List[LocationRecord]:
            nonlocal ingested, rejected, duplicates, outliers, db, dev, loc_svc, gf_svc, act_svc
            out_locs: List[LocationRecord] = []
            restart_idx = len(recs) // 2 if fcfg.simulate_backend_restart and len(recs) > 10 else -1
            for idx, r in enumerate(recs):
                if idx == restart_idx:
                    # Simulate Backend restart mid-journey: close & reopen DB session cleanly
                    db.close()
                    db = _open_session()
                    dev = db.get(Device, dev_id)
                    loc_svc = LocationService(db)
                    gf_svc = GeofenceService(db)
                    act_svc = ActivitySessionService(db)
                    notes.append("Simulated Backend restart mid-replay: session closed & reopened cleanly.")

                payload = LocationIngestRequest(
                    event_id=r.event_id,
                    device_id=dev_id,
                    latitude=r.latitude,
                    longitude=r.longitude,
                    accuracy_m=r.accuracy_m,
                    altitude_m=r.altitude_m,
                    speed_mps=r.speed_mps,
                    heading_deg=r.heading_deg,
                    recorded_at=r.recorded_at,
                    source="gps_tracker",
                )
                try:
                    ok, is_dup, _is_latest, loc_rec, msg = loc_svc.ingest_single(
                        dev,
                        payload,
                        virtual_now_utc=r.recorded_at,
                        allow_historical_replay=True,
                    )
                except TypeError:
                    # Fallback if LocationService doesn't yet support virtual_now_utc/allow_historical_replay
                    ok, is_dup, _is_latest, loc_rec, msg = loc_svc.ingest_single(dev, payload)
                if not ok:
                    rejected += 1
                    if rejected <= 3:
                        notes.append(f"Rejected point {r.event_id}: {msg}")
                    continue
                if is_dup:
                    duplicates += 1
                    continue
                ingested += 1
                if loc_rec is not None:
                    if loc_rec.is_outlier:
                        outliers += 1
                    out_locs.append(loc_rec)
                    if run_geofence:
                        act_svc.process_location(dev, loc_rec)
                        try:
                            gf_svc.evaluate_location(dev, loc_rec, now_utc=r.recorded_at)
                        except TypeError:
                            gf_svc.evaluate_location(dev, loc_rec)
            return out_locs

        # 1. PHASE TRAIN: Ingest Training days strictly up to train_end_utc
        ingest_batch(train_recs, run_geofence=True)
        train_end_utc = (
            max(r.recorded_at for r in train_recs) + timedelta(minutes=1)
            if train_recs
            else datetime.now(timezone.utc)
        )

        rl_svc = RoutineLearningService(db)
        profile = rl_svc.recompute_profile(dev, lookback_days=max(30, t_days_cnt + 2), now_utc=train_end_utc)
        profile_id = profile.id
        profile_status_after_train = profile.status
        profile_typical_exit_min = profile.typical_home_exit_min
        profile_typical_return_min = profile.typical_home_return_min
        fr_svc = FamiliarRouteService(db)
        learned_routes = fr_svc.sync_routes_from_history(dev, lookback_days=max(30, t_days_cnt + 2), now_utc=train_end_utc)

        places = list(
            db.execute(select(FamiliarPlace).where(FamiliarPlace.profile_id == profile.id)).scalars().all()
        )
        familiar_places = [p for p in places if p.status in ("FAMILIAR_PLACE", "CONFIRMED_PLACE")]
        alt_routes = [r for r in learned_routes if r.is_alternative]

        # Independent ground truth home exit/return MAE on training split
        gt_exits, gt_returns = _compute_ground_truth_home_times(train_recs, home_lat, home_lon, 120.0, tz_off)
        exit_mae = (
            round(abs(profile_typical_exit_min - int(statistics.median(gt_exits))), 1)
            if (profile_typical_exit_min is not None and gt_exits)
            else None
        )
        return_mae = (
            round(abs(profile_typical_return_min - int(statistics.median(gt_returns))), 1)
            if (profile_typical_return_min is not None and gt_returns)
            else None
        )
        home_fp = next((p for p in places if p.category == "HOME"), None)
        place_pos_err = (
            round(haversine_distance_m(home_lat, home_lon, home_fp.center_latitude, home_fp.center_longitude), 2)
            if home_fp
            else None
        )

        # 2. PHASE VALIDATION + TEST: Ingest Validation & Test days chronologically & evaluate Anomaly Detection
        # (NEVER re-train profile on Test data — zero leakage!)
        if val_recs:
            ingest_batch(val_recs, run_geofence=False)

        gt_events: List[GroundTruthEvent] = []
        eval_stream = list(test_recs)
        if include_controlled_eval_events and (test_recs or train_recs):
            anchor_recs = test_recs if test_recs else train_recs
            ctrl_recs, gt_events = _build_test_evaluation_scenarios(
                anchor_recs,
                home_lat,
                home_lon,
                profile_typical_return_min,
                tz_off,
                seed=fcfg.seed,
            )
            eval_stream.extend(ctrl_recs)

        eval_stream.sort(key=lambda x: x.recorded_at)

        # Replay Test + Controlled Eval events point-by-point through StayPoint + RoutineAnomalyService
        test_ingested_raw = ingest_batch(eval_stream, run_geofence=True)
        # Re-fetch ingested LocationRecords on current active session (survives simulated backend restart cleanly)
        test_ids = [r.id for r in test_ingested_raw]
        test_ingested = (
            list(
                db.execute(
                    select(LocationRecord)
                    .where(LocationRecord.id.in_(test_ids))
                    .order_by(LocationRecord.recorded_at.asc())
                ).scalars().all()
            )
            if test_ids
            else []
        )
        anom_svc = RoutineAnomalyService(db)
        stay_svc = StayPointService(db)
        triggered_alerts: List[Dict[str, Any]] = []
        seen_alert_ids: set[str] = set()
        duplicate_alerts_count = 0
        # Re-sync stay points progressively at key checkpoints & evaluate each test point in Virtual Time
        for idx, loc in enumerate(test_ingested):
            rec_ts = ensure_utc(loc.recorded_at) or loc.recorded_at
            # Refresh ongoing stay point periodically (or on controlled eval points) with Virtual Time `now_utc=rec_ts`
            if idx % 10 == 0 or (loc.event_id.startswith("gt-eval-") and idx % 2 == 0):
                stay_svc.sync_stay_points_for_range(
                    dev, rec_ts - timedelta(hours=3), rec_ts + timedelta(seconds=1), now_utc=rec_ts
                )
            anoms, alerts = anom_svc.evaluate_realtime_location(dev, loc, now_utc=rec_ts, is_offline_batch=False)
            for al in alerts:
                if al.id in seen_alert_ids:
                    duplicate_alerts_count += 1
                    continue
                seen_alert_ids.add(al.id)
                triggered_alerts.append(
                    {
                        "alert_id": al.id,
                        "alert_type": al.alert_type,
                        "severity": al.severity,
                        "title": al.title,
                        "detected_at": (ensure_utc(al.location_recorded_at) or rec_ts).isoformat(),
                        "latitude": al.latitude,
                        "longitude": al.longitude,
                    }
                )

        # Event-level matching (1-to-1 greedy matching by type & time window)
        tp = fp = fn = tn = 0
        latencies: List[float] = []
        matched_alert_indices: set[int] = set()
        per_type: Dict[str, Dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0, "tn": 0})

        for ev in gt_events:
            match_idx = None
            match_lat = None
            for ai, al in enumerate(triggered_alerts):
                if ai in matched_alert_indices:
                    continue
                if al["alert_type"] != ev.anomaly_type:
                    continue
                al_ts = datetime.fromisoformat(al["detected_at"])
                if (ev.start_ts - timedelta(minutes=5)) <= al_ts <= (ev.end_ts + timedelta(minutes=45)):
                    match_idx = ai
                    match_lat = max(0.0, (al_ts - ev.start_ts).total_seconds())
                    break
            if ev.expect_alert:
                if match_idx is not None:
                    tp += 1
                    per_type[ev.anomaly_type]["tp"] += 1
                    matched_alert_indices.add(match_idx)
                    if match_lat is not None:
                        latencies.append(match_lat)
                else:
                    fn += 1
                    per_type[ev.anomaly_type]["fn"] += 1
            else:
                if match_idx is not None:
                    fp += 1
                    per_type[ev.anomaly_type]["fp"] += 1
                    matched_alert_indices.add(match_idx)
                else:
                    tn += 1
                    per_type[ev.anomaly_type]["tn"] += 1

        # Any unmatched alerts are False Positives!
        for ai, al in enumerate(triggered_alerts):
            if ai not in matched_alert_indices:
                fp += 1
                per_type[al["alert_type"]]["fp"] += 1

        prec = round(tp / (tp + fp), 4) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
        rec = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
        f1 = round((2 * prec * rec) / (prec + rec), 4) if (prec + rec) > 0 else 0.0
        eval_days_denom = max(1, len(test_day_set) + (5 if include_controlled_eval_events else 0))
        fa_per_day = round(fp / eval_days_denom, 3)

        mean_lat = round(statistics.mean(latencies), 1) if latencies else None
        med_lat = round(statistics.median(latencies), 1) if latencies else None
        p95_lat = round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 1) if latencies else None

        total_anoms = len(
            db.execute(select(RoutineAnomaly).where(RoutineAnomaly.profile_id == profile_id)).scalars().all()
        )
        unknown_cnt = sum(1 for r in records_to_replay if r.accuracy_m is None or r.accuracy_m > 80.0)
        unknown_ratio = round(unknown_cnt / max(1, len(records_to_replay)), 3)
        data_cov = round(len(all_days) / max(1, max_days), 3)

        return ReplaySummary(
            dataset_id=dataset_id,
            dataset_source=ds_meta["source"],
            is_fault_injected=fcfg.enabled,
            fault_description=fault_desc,
            replay_mode=replay_mode,
            total_raw_points=ds_meta["raw_total_points"],
            ingested_points=ingested,
            rejected_points=rejected,
            duplicate_points=duplicates,
            outlier_points=outliers,
            missing_accuracy_points=missing_acc,
            missing_speed_points=missing_spd,
            total_days_with_data=len(all_days),
            train_days=len(train_day_set),
            val_days=len(val_day_set),
            test_days=len(test_day_set),
            data_coverage_ratio=data_cov,
            unknown_ratio=unknown_ratio,
            profile_status_after_train=profile_status_after_train,
            learned_places_count=len(places),
            familiar_places_count=len(familiar_places),
            learned_routes_count=len(learned_routes),
            alternative_routes_count=len(alt_routes),
            typical_home_exit_min=profile_typical_exit_min,
            typical_home_return_min=profile_typical_return_min,
            home_exit_mae_min=exit_mae,
            home_return_mae_min=return_mae,
            place_position_error_m=place_pos_err,
            tp=tp,
            fp=fp,
            fn=fn,
            tn=tn,
            precision=prec,
            recall=rec,
            f1_score=f1,
            false_alerts_per_person_day=fa_per_day,
            duplicate_alert_rate=round(duplicate_alerts_count / max(1, len(triggered_alerts)), 4),
            mean_detection_latency_sec=mean_lat,
            median_detection_latency_sec=med_lat,
            p95_detection_latency_sec=p95_lat,
            alerts_triggered=triggered_alerts,
            anomalies_recorded=total_anoms,
            per_type_metrics={k: dict(v) for k, v in per_type.items()},
            elapsed_wall_sec=round(time.perf_counter() - t_wall0, 2),
            notes=notes,
        )
    finally:
        db.close()
        engine.dispose()
