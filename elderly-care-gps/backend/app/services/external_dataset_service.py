"""
External GPS Dataset Parser & Validator (Phase 2.4).
Supports GPX (XML or gzip), CSV, and JSON files strictly for offline Analysis Lab validation.
- NEVER writes external datasets into SQLite or realtime elderly monitoring tables.
- NEVER fabricates accuracy_m, speed_mps, or heading_deg when absent from source files.
- Computes derived_speed_mps explicitly labeled as a derived value from coordinates & timestamps.
"""
import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
import gzip
import io
import json
import math
from typing import Any, Dict, List, Optional
import xml.etree.ElementTree as ET

from app.adapters.base import FilterInputPoint
from app.services.gps_processing_service import ReferencePoint, assess_gps_point, classify_accuracy
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _parse_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (ValueError, TypeError):
        return None


def _parse_timestamp(val: Any) -> Optional[datetime]:
    if val is None or str(val).strip() == "":
        return None
    s = str(val).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


@dataclass
class ExternalGpsRecord:
    event_id: str
    index: int
    recorded_at: datetime
    latitude: float
    longitude: float
    altitude_m: Optional[float] = None
    accuracy_m: Optional[float] = None
    speed_mps: Optional[float] = None
    heading_deg: Optional[float] = None
    hdop: Optional[float] = None
    derived_speed_mps: Optional[float] = None
    quality_status: str = "UNKNOWN"
    is_outlier: bool = False
    source: str = "external_dataset"


@dataclass
class ExternalParseSummary:
    dataset_name: str
    file_format: str
    total_raw_points: int
    valid_points_count: int
    rejected_points_count: int
    rejection_reasons: List[str] = field(default_factory=list)
    duplicate_timestamps_count: int = 0
    out_of_order_count: int = 0
    duplicate_coords_count: int = 0
    missing_accuracy_count: int = 0
    missing_speed_count: int = 0
    missing_altitude_count: int = 0
    bbox: Optional[List[float]] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    raw_distance_m: float = 0.0
    records: List[ExternalGpsRecord] = field(default_factory=list)


def _extract_raw_rows_from_gpx(content: bytes) -> List[Dict[str, Any]]:
    if content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    root = ET.fromstring(content)
    rows: List[Dict[str, Any]] = []
    for elem in root.iter():
        if _strip_ns(elem.tag) == "trkpt":
            row: Dict[str, Any] = {
                "latitude": elem.attrib.get("lat"),
                "longitude": elem.attrib.get("lon"),
                "altitude_m": None,
                "recorded_at": None,
                "accuracy_m": None,
                "speed_mps": None,
                "heading_deg": None,
                "hdop": None,
            }
            for ch in elem:
                ctag = _strip_ns(ch.tag)
                text = ch.text.strip() if ch.text else None
                if ctag == "ele":
                    row["altitude_m"] = text
                elif ctag == "time":
                    row["recorded_at"] = text
                elif ctag == "hdop":
                    row["hdop"] = text
                elif ctag == "speed":
                    row["speed_mps"] = text
                elif ctag == "course":
                    row["heading_deg"] = text
            rows.append(row)
    return rows


def _extract_raw_rows_from_csv(content: bytes) -> List[Dict[str, Any]]:
    text = content.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    rows: List[Dict[str, Any]] = []
    for raw in reader:
        norm = {k.strip().lower(): v for k, v in raw.items() if k is not None}
        rows.append(
            {
                "latitude": norm.get("latitude", norm.get("lat")),
                "longitude": norm.get("longitude", norm.get("lon", norm.get("lng"))),
                "recorded_at": norm.get("recorded_at", norm.get("timestamp", norm.get("time"))),
                "altitude_m": norm.get("altitude_m", norm.get("altitude", norm.get("elevation", norm.get("ele")))),
                "accuracy_m": norm.get("accuracy_m", norm.get("accuracy")),
                "speed_mps": norm.get("speed_mps", norm.get("speed")),
                "heading_deg": norm.get("heading_deg", norm.get("heading")),
                "hdop": norm.get("hdop"),
            }
        )
    return rows


def _extract_raw_rows_from_json(content: bytes) -> List[Dict[str, Any]]:
    obj = json.loads(content.decode("utf-8-sig"))
    if isinstance(obj, list):
        items = obj
    elif isinstance(obj, dict):
        items = obj.get("records") or obj.get("items") or obj.get("points") or []
    else:
        raise ValueError("Định dạng JSON không hợp lệ (cần mảng hoặc object chứa trường 'records').")

    rows: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "latitude": item.get("latitude", item.get("lat")),
                "longitude": item.get("longitude", item.get("lon", item.get("lng"))),
                "recorded_at": item.get("recorded_at", item.get("timestamp", item.get("time"))),
                "altitude_m": item.get("altitude_m", item.get("altitude", item.get("elevation", item.get("ele")))),
                "accuracy_m": item.get("accuracy_m", item.get("accuracy")),
                "speed_mps": item.get("speed_mps", item.get("speed")),
                "heading_deg": item.get("heading_deg", item.get("heading")),
                "hdop": item.get("hdop"),
            }
        )
    return rows


def _extract_raw_rows_from_plt(content: bytes) -> List[Dict[str, Any]]:
    """
    Parse Microsoft GeoLife PLT trajectory format:
    - First 6 lines are header (Geolife trajectory / WGS 84 / Altitude is in Feet / ...)
    - Data lines: lat,lon,0,altitude_feet,days_since_1899,YYYY-MM-DD,HH:MM:SS (UTC)
    - Altitude -777 means unavailable in GeoLife spec -> mapped to None.
    - Accuracy, speed, heading are NOT present in PLT -> strictly preserved as None (never fabricated).
    """
    text = content.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    data_lines = lines[6:] if len(lines) > 6 and "geolife" in lines[0].lower() else lines
    rows: List[Dict[str, Any]] = []
    for line in data_lines:
        s = line.strip()
        if not s:
            continue
        parts = [p.strip() for p in s.split(",")]
        if len(parts) < 7:
            continue
        alt_ft = _parse_float(parts[3])
        alt_m = round(alt_ft * 0.3048, 2) if (alt_ft is not None and alt_ft != -777.0) else None
        iso_ts = f"{parts[5]}T{parts[6]}Z"
        rows.append(
            {
                "latitude": parts[0],
                "longitude": parts[1],
                "recorded_at": iso_ts,
                "altitude_m": alt_m,
                "accuracy_m": None,
                "speed_mps": None,
                "heading_deg": None,
                "hdop": None,
            }
        )
    return rows


def parse_external_gps_dataset(
    filename: str,
    content: bytes,
    explicit_format: Optional[str] = None,
) -> ExternalParseSummary:
    lower_name = (filename or "dataset").lower()
    if explicit_format:
        fmt = explicit_format.lower()
    elif lower_name.endswith(".gpx") or lower_name.endswith(".gpx.gz") or lower_name.endswith(".xml"):
        fmt = "gpx"
    elif lower_name.endswith(".plt"):
        fmt = "plt"
    elif lower_name.endswith(".csv"):
        fmt = "csv"
    elif lower_name.endswith(".json"):
        fmt = "json"
    else:
        head = content.lstrip()[:32]
        if head.startswith(b"<") or content[:2] == b"\x1f\x8b":
            fmt = "gpx"
        elif head.lower().startswith(b"geolife"):
            fmt = "plt"
        elif head.startswith(b"{") or head.startswith(b"["):
            fmt = "json"
        else:
            fmt = "csv"

    if fmt == "gpx":
        raw_rows = _extract_raw_rows_from_gpx(content)
    elif fmt == "plt":
        raw_rows = _extract_raw_rows_from_plt(content)
    elif fmt == "csv":
        raw_rows = _extract_raw_rows_from_csv(content)
    elif fmt == "json":
        raw_rows = _extract_raw_rows_from_json(content)
    else:
        raise ValueError(f"Định dạng không được hỗ trợ: {fmt}. Chỉ hỗ trợ GPX, PLT, CSV, JSON.")

    valid_records: List[ExternalGpsRecord] = []
    rejection_reasons: List[str] = []
    rejected = 0
    dup_ts = 0
    out_of_order = 0
    dup_coords = 0

    prev_ts: Optional[datetime] = None
    prev_lat: Optional[float] = None
    prev_lon: Optional[float] = None

    for idx, row in enumerate(raw_rows):
        lat = _parse_float(row.get("latitude"))
        lon = _parse_float(row.get("longitude"))
        ts = _parse_timestamp(row.get("recorded_at"))

        if lat is None or lon is None:
            rejected += 1
            if len(rejection_reasons) < 10:
                rejection_reasons.append(f"Điểm #{idx}: thiếu hoặc sai định dạng tọa độ lat/lon.")
            continue
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
            rejected += 1
            if len(rejection_reasons) < 10:
                rejection_reasons.append(f"Điểm #{idx}: tọa độ vượt ngưỡng WGS84 ({lat}, {lon}).")
            continue
        if ts is None:
            rejected += 1
            if len(rejection_reasons) < 10:
                rejection_reasons.append(f"Điểm #{idx}: thiếu hoặc sai định dạng timestamp.")
            continue

        acc = _parse_float(row.get("accuracy_m"))
        if acc is not None and acc < 0:
            acc = None
        spd = _parse_float(row.get("speed_mps"))
        if spd is not None and spd < 0:
            spd = None
        hdg = _parse_float(row.get("heading_deg"))
        if hdg is not None and not (0.0 <= hdg <= 360.0):
            hdg = None
        alt = _parse_float(row.get("altitude_m"))
        hdop = _parse_float(row.get("hdop"))

        if prev_ts is not None:
            dt = (ts - prev_ts).total_seconds()
            if dt == 0:
                dup_ts += 1
            elif dt < 0:
                out_of_order += 1
        if prev_lat is not None and prev_lon is not None and lat == prev_lat and lon == prev_lon:
            dup_coords += 1

        prev_ts, prev_lat, prev_lon = ts, lat, lon

        valid_records.append(
            ExternalGpsRecord(
                event_id=f"ext-{idx:05d}",
                index=idx,
                recorded_at=ts,
                latitude=lat,
                longitude=lon,
                altitude_m=alt,
                accuracy_m=acc,
                speed_mps=spd,
                heading_deg=hdg,
                hdop=hdop,
                quality_status=classify_accuracy(acc),
                source=f"external_{fmt}",
            )
        )

    valid_records.sort(key=lambda r: (r.recorded_at, r.index))

    raw_dist = 0.0
    for i, rec in enumerate(valid_records):
        if i == 0:
            continue
        prev = valid_records[i - 1]
        d = haversine_distance_m(prev.latitude, prev.longitude, rec.latitude, rec.longitude)
        raw_dist += d
        dt = (rec.recorded_at - prev.recorded_at).total_seconds()
        if dt > 0:
            rec.derived_speed_mps = round(d / dt, 3)
        assessment = assess_gps_point(
            latitude=rec.latitude,
            longitude=rec.longitude,
            accuracy_m=rec.accuracy_m,
            speed_mps=rec.speed_mps,
            recorded_at=rec.recorded_at,
            prev_point=ReferencePoint(
                latitude=prev.latitude,
                longitude=prev.longitude,
                accuracy_m=prev.accuracy_m,
                recorded_at=prev.recorded_at,
            ),
        )
        rec.is_outlier = assessment.is_outlier

    bbox = None
    if valid_records:
        lats = [r.latitude for r in valid_records]
        lons = [r.longitude for r in valid_records]
        bbox = [round(min(lats), 6), round(min(lons), 6), round(max(lats), 6), round(max(lons), 6)]

    return ExternalParseSummary(
        dataset_name=filename,
        file_format=fmt,
        total_raw_points=len(raw_rows),
        valid_points_count=len(valid_records),
        rejected_points_count=rejected,
        rejection_reasons=rejection_reasons,
        duplicate_timestamps_count=dup_ts,
        out_of_order_count=out_of_order,
        duplicate_coords_count=dup_coords,
        missing_accuracy_count=sum(1 for r in valid_records if r.accuracy_m is None),
        missing_speed_count=sum(1 for r in valid_records if r.speed_mps is None),
        missing_altitude_count=sum(1 for r in valid_records if r.altitude_m is None),
        bbox=bbox,
        start_time=valid_records[0].recorded_at if valid_records else None,
        end_time=valid_records[-1].recorded_at if valid_records else None,
        raw_distance_m=round(raw_dist, 2),
        records=valid_records,
    )


def to_filter_inputs(records: List[ExternalGpsRecord]) -> List[FilterInputPoint]:
    return [
        FilterInputPoint(
            event_id=r.event_id,
            latitude=r.latitude,
            longitude=r.longitude,
            recorded_at=ensure_utc(r.recorded_at) or r.recorded_at,
            accuracy_m=r.accuracy_m,
            speed_mps=r.speed_mps,
            heading_deg=r.heading_deg,
            quality_status=r.quality_status,
            is_outlier=r.is_outlier,
        )
        for r in records
    ]
