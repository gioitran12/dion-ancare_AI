import base64
import json
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text

from ancare.analytics import (
    detect_behavior_drifts,
    evaluate_and_persist_drifts,
    generate_care_suggestions,
    load_subject_routine_window,
)
from ancare.devices import (
    DeviceControlError,
    assert_feature_unlocked,
    control_manager,
    merge_locks,
    normalize_locks,
)
from ancare.devices.base import SAFE_ERRORS
from ancare.storage.db import EVENT_FIELDS, engine, save_event, update_subject_presence

bearer = HTTPBearer(auto_error=False)
token = os.environ["API_TOKEN"]
if not token.strip():
    raise RuntimeError("API_TOKEN is required")


def authenticate(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if auth is None or not secrets.compare_digest(auth.credentials.encode(), token.encode()):
        raise HTTPException(401, "Invalid token", headers={"WWW-Authenticate": "Bearer"})


app = FastAPI(title="Ancare AI Camera", version="1.8")
v1 = APIRouter(prefix="/v1", dependencies=[Depends(authenticate)])

CameraId = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
DeviceMode = Literal["stream_pull", "edge_push"]
DeviceProtocol = Literal["rtsp", "rtsps", "http", "https", "webcam", "file", "edge_webhook"]
ZoneKind = Literal["ignore", "rest"]
ActivityType = Literal["standing", "walking", "sitting", "bending", "lying", "resting"]
SubjectRole = Literal["monitored", "caregiver"]
SampleSource = Literal["webcam", "upload", "camera", "api"]
PresenceState = Literal["at_home", "just_arrived", "away", "unknown"]


class ZoneConfig(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: ZoneKind
    points: list[tuple[float, float]] = Field(min_length=3, max_length=16)

    @model_validator(mode="after")
    def validate_points(self):
        for x, y in self.points:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("zone polygon coordinates must be normalized in [0.0, 1.0]")
        return self


class CameraConfig(BaseModel):
    source_ref: str | None = Field(default=None, pattern=r"^CAM_SOURCE_[A-Z0-9_]{1,48}$")
    enabled: bool = True
    device_mode: DeviceMode = "stream_pull"
    protocol: DeviceProtocol | None = None
    vendor: str | None = Field(default=None, max_length=64)
    display_name: str | None = Field(default=None, max_length=120)
    zones: list[ZoneConfig] = Field(default_factory=list, max_length=16)
    immobility_seconds: int = Field(default=30, ge=5, le=3600)
    primary_subject_id: UUID | None = None
    single_resident_fallback: bool = False

    @model_validator(mode="after")
    def validate_mode(self):
        if self.device_mode == "stream_pull" and not self.source_ref:
            raise ValueError("source_ref is required when device_mode is stream_pull")
        return self


class CameraStatus(BaseModel):
    camera_id: str
    enabled: bool
    device_mode: DeviceMode
    protocol: str | None = None
    vendor: str | None = None
    display_name: str | None = None
    zones: list[ZoneConfig] = Field(default_factory=list)
    immobility_seconds: int = 30
    hardware_locks: dict[str, bool] = Field(default_factory=dict)
    primary_subject_id: UUID | None = None
    single_resident_fallback: bool = False
    status: str
    last_frame_at: datetime | None
    last_error: str | None


class Event(BaseModel):
    schema_version: int = 1
    event_id: UUID
    camera_id: str | None = None
    event_type: str
    occurred_at: datetime
    detected_at: datetime
    model_version: str
    subject_id: UUID | None = None
    subject_name: str | None = None


class EdgeEventIn(BaseModel):
    event_id: UUID | None = None
    event_type: str = Field(default="fall.suspected", pattern=r"^[a-z0-9_.-]{1,64}$")
    occurred_at: datetime
    model_version: str = Field(min_length=1, max_length=128)
    subject_id: UUID | None = None
    subject_name: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def require_timezone(self):
        if self.occurred_at.utcoffset() is None:
            raise ValueError("occurred_at must include timezone offset")
        return self


class EdgeHeartbeat(BaseModel):
    status: Literal["online", "degraded"] = "online"
    last_error: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def sanitize_error(self):
        if self.last_error is not None and self.last_error not in SAFE_ERRORS:
            self.last_error = "invalid_input"
        return self


class Page(BaseModel):
    events: list[Event]
    next_cursor: int


class Feedback(BaseModel):
    verdict: Literal["confirmed", "false_alarm", "uncertain"]


class ActivitySegmentOut(BaseModel):
    segment_id: UUID
    camera_id: str
    track_number: int
    subject_id: UUID | None = None
    activity: ActivityType
    in_rest_zone: bool
    started_at: datetime
    ended_at: datetime
    duration_s: float
    transition_from: ActivityType | None = None
    model_version: str


class DailySummary(BaseModel):
    camera_id: str
    day: date
    tz_offset_minutes: int
    subject_id: UUID | None = None
    monitored_only: bool = False
    durations_s: dict[ActivityType, float]
    rest_lying_s: float
    floor_lying_s: float
    segment_count: int
    transitions: dict[str, int]
    fall_events: int
    immobility_events: int


class SubjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    role: SubjectRole = "monitored"
    color: str = Field(default="#fbbf24", pattern=r"^#[0-9a-fA-F]{6}$")
    active: bool = True


class SubjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    role: SubjectRole | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    active: bool | None = None


class SubjectOut(BaseModel):
    subject_id: UUID
    name: str
    role: SubjectRole
    color: str
    active: bool
    sample_count: int = 0
    has_avatar: bool = False
    has_daily_body: bool = False
    presence_state: PresenceState = "unknown"
    presence_source: str | None = None
    presence_confidence: float | None = None
    presence_updated_at: datetime | None = None
    presence_expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class PresenceUpdate(BaseModel):
    state: PresenceState
    source: str | None = Field(default="gps", max_length=32)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    ttl_seconds: int = Field(default=1800, ge=30, le=86400)


class DailyProfileOut(BaseModel):
    subject_id: str
    day: str
    tz_offset_minutes: int
    active_s: float
    walking_s: float
    standing_s: float
    sitting_s: float
    bending_s: float
    resting_s: float
    floor_lying_s: float
    sedentary_s: float
    observed_s: float
    active_ratio: float
    sedentary_ratio: float
    night_active_s: float
    first_active_minute: int | None = None
    first_active_time: str | None = None
    last_active_minute: int | None = None
    last_active_time: str | None = None
    sit_to_stand_count: int
    fall_events: int
    immobility_events: int
    hourly_active_s: list[float]
    hourly_sedentary_s: list[float]


class RoutineBaselineOut(BaseModel):
    days_count: int
    sufficient: bool
    median_observed_s: float
    median_active_s: float
    iqr_active_s: float
    median_active_ratio: float
    median_walking_s: float
    median_sedentary_ratio: float
    median_sit_to_stand: float
    median_wake_minute: int | None = None
    median_wake_time: str | None = None
    iqr_wake_minute: float
    median_last_active_minute: int | None = None
    median_last_active_time: str | None = None
    median_night_active_s: float
    hourly_typical_active_s: list[float]
    peak_active_hours: list[int]


class SubjectRoutineOut(BaseModel):
    subject_id: UUID
    subject_name: str
    day: date
    today: DailyProfileOut
    baseline: RoutineBaselineOut
    history: list[DailyProfileOut]


class DriftAlertOut(BaseModel):
    drift_id: str | None = None
    subject_id: str | None = None
    day: str | None = None
    event_id: str | None = None
    created_at: str | None = None
    metric: str
    severity: Literal["info", "warning", "high"]
    title: str
    summary: str
    baseline_value: float | None = None
    observed_value: float | None = None
    delta_pct: float | None = None
    evidence: dict = Field(default_factory=dict)


class DriftEvalOut(BaseModel):
    subject_id: UUID
    subject_name: str
    day: date
    baseline_days: int
    alerts: list[DriftAlertOut]


class CareSuggestionOut(BaseModel):
    code: str
    category: Literal["safety", "mobility", "routine", "connection", "environment"]
    priority: Literal["urgent", "high", "medium", "low"]
    title: str
    action: str
    rationale: str
    evidence: dict = Field(default_factory=dict)
    disclaimer: str


class CareReportOut(BaseModel):
    subject_id: UUID
    subject_name: str
    day: date
    presence_state: PresenceState
    today: DailyProfileOut
    baseline: RoutineBaselineOut
    drifts: list[DriftAlertOut]
    suggestions: list[CareSuggestionOut]


class SubjectSampleIn(BaseModel):
    embedding: list[float] | None = Field(default=None, min_length=64, max_length=512)
    image_base64: str | None = Field(default=None, max_length=4_000_000)
    source: SampleSource = "api"
    quality_score: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def require_payload(self):
        if self.embedding is None and not self.image_base64:
            raise ValueError("Either embedding or image_base64 is required")
        return self


class SubjectSampleOut(BaseModel):
    sample_id: UUID
    subject_id: UUID
    source: SampleSource
    quality_score: float | None = None
    status: Literal["ready", "pending"]
    created_at: datetime


class CameraCapabilitiesOut(BaseModel):
    camera_id: str
    protocol: Literal["isapi", "onvif", "none"]
    reachable: bool
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    supports_two_way_audio: bool = False
    audio_codec: str = "G.711ulaw"
    speaker_volume: int = 50
    mic_volume: int = 100
    supports_strobe_light: bool = False
    strobe_light_type: str = ""
    strobe_duration_s: int = 15
    strobe_frequency: str = "medium"
    supports_siren: bool = False
    siren_volume: int = 100
    siren_audio_id: int = 1
    siren_repeat: int = 5
    siren_tones: list[dict] = Field(default_factory=list)
    supports_white_light: bool = False
    white_light_mode: str = "auto"
    white_light_brightness: int = 100
    onvif_enabled: bool = False
    relay_tokens: list[str] = Field(default_factory=list)


class StrobeCommand(BaseModel):
    action: Literal["start", "stop"]
    duration_s: int | None = Field(default=None, ge=1, le=60)
    frequency: Literal["high", "medium", "low", "normallyOn"] | None = None


class SirenCommand(BaseModel):
    action: Literal["start", "stop", "test"]
    audio_id: int | None = Field(default=None, ge=1, le=12)
    volume: int | None = Field(default=None, ge=0, le=100)
    repeat: int | None = Field(default=None, ge=1, le=50)


class WhiteLightCommand(BaseModel):
    mode: Literal["on", "auto", "ir", "off"]
    brightness: int | None = Field(default=None, ge=0, le=100)


class PanicCommand(BaseModel):
    action: Literal["start", "stop"]
    duration_s: int = Field(default=15, ge=1, le=60)
    audio_id: int = Field(default=1, ge=1, le=12)
    volume: int = Field(default=80, ge=0, le=100)
    repeat: int = Field(default=3, ge=1, le=20)


class AudioSettingsCommand(BaseModel):
    speaker_volume: int | None = Field(default=None, ge=0, le=100)
    mic_volume: int | None = Field(default=None, ge=0, le=100)
    noise_reduce: bool | None = None


class HardwareLocksUpdate(BaseModel):
    audio: bool | None = None
    light: bool | None = None
    strobe: bool | None = None
    siren: bool | None = None
    auto_on_fall: bool | None = None


class HardwareLocksOut(BaseModel):
    camera_id: str
    hardware_locks: dict[str, bool]


CAMERA_STATUS_SELECT = """
    SELECT camera_id, enabled, device_mode, protocol, vendor, display_name,
           zones, immobility_seconds, hardware_locks, primary_subject_id, single_resident_fallback,
           last_frame_at, last_error,
           CASE
             WHEN status='online' AND device_mode='stream_pull'
                  AND last_frame_at < now()-interval '30 seconds' THEN 'degraded'
             WHEN status='online' AND device_mode='edge_push'
                  AND last_frame_at < now()-interval '5 minutes' THEN 'degraded'
             ELSE status
           END AS status
    FROM cameras
"""


@app.get("/health")
def health():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "Database unavailable")
    return {"status": "ok"}


@v1.get("/cameras", response_model=list[CameraStatus])
def list_cameras(
    enabled: bool | None = None,
    device_mode: DeviceMode | None = None,
):
    clauses = []
    params = {}
    if enabled is not None:
        clauses.append("enabled=:enabled")
        params["enabled"] = enabled
    if device_mode is not None:
        clauses.append("device_mode=:mode")
        params["mode"] = device_mode
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with engine.connect() as conn:
        return conn.execute(
            text(CAMERA_STATUS_SELECT + where + " ORDER BY camera_id"), params
        ).mappings().all()


@v1.put("/cameras/{camera_id}", response_model=CameraConfig)
def configure(camera_id: CameraId, config: CameraConfig):
    params = dict(
        id=camera_id,
        ref=config.source_ref,
        enabled=config.enabled,
        mode=config.device_mode,
        protocol=config.protocol,
        vendor=config.vendor,
        display_name=config.display_name,
        zones=json.dumps([z.model_dump() for z in config.zones]),
        immobility_seconds=config.immobility_seconds,
        primary_subject_id=config.primary_subject_id,
        single_resident_fallback=config.single_resident_fallback,
    )
    with engine.begin() as conn:
        if config.primary_subject_id is not None:
            found = conn.execute(
                text("SELECT 1 FROM subjects WHERE subject_id=:sid"),
                {"sid": config.primary_subject_id},
            ).first()
            if found is None:
                raise HTTPException(404, "Primary subject not found")
        conn.execute(text("""
            INSERT INTO cameras AS c(
                camera_id, source_ref, enabled, device_mode, protocol, vendor, display_name,
                zones, immobility_seconds, primary_subject_id, single_resident_fallback
            )
            VALUES (
                :id, :ref, :enabled, :mode, :protocol, :vendor, :display_name,
                CAST(:zones AS jsonb), :immobility_seconds, :primary_subject_id, :single_resident_fallback
            )
            ON CONFLICT(camera_id) DO UPDATE SET
                source_ref = excluded.source_ref,
                enabled = excluded.enabled,
                device_mode = excluded.device_mode,
                protocol = excluded.protocol,
                vendor = excluded.vendor,
                display_name = excluded.display_name,
                zones = excluded.zones,
                immobility_seconds = excluded.immobility_seconds,
                primary_subject_id = excluded.primary_subject_id,
                single_resident_fallback = excluded.single_resident_fallback,
                version = CASE
                    WHEN (c.source_ref, c.enabled, c.device_mode, c.zones, c.immobility_seconds,
                          c.primary_subject_id, c.single_resident_fallback)
                         IS DISTINCT FROM (excluded.source_ref, excluded.enabled, excluded.device_mode,
                                           excluded.zones, excluded.immobility_seconds,
                                           excluded.primary_subject_id, excluded.single_resident_fallback)
                    THEN c.version + 1 ELSE c.version END,
                status = CASE
                    WHEN (c.source_ref, c.enabled, c.device_mode, c.zones, c.immobility_seconds,
                          c.primary_subject_id, c.single_resident_fallback)
                         IS DISTINCT FROM (excluded.source_ref, excluded.enabled, excluded.device_mode,
                                           excluded.zones, excluded.immobility_seconds,
                                           excluded.primary_subject_id, excluded.single_resident_fallback)
                    THEN 'offline' ELSE c.status END,
                last_frame_at = CASE
                    WHEN (c.source_ref, c.enabled, c.device_mode, c.zones, c.immobility_seconds,
                          c.primary_subject_id, c.single_resident_fallback)
                         IS DISTINCT FROM (excluded.source_ref, excluded.enabled, excluded.device_mode,
                                           excluded.zones, excluded.immobility_seconds,
                                           excluded.primary_subject_id, excluded.single_resident_fallback)
                    THEN NULL ELSE c.last_frame_at END,
                last_error = CASE
                    WHEN (c.source_ref, c.enabled, c.device_mode, c.zones, c.immobility_seconds,
                          c.primary_subject_id, c.single_resident_fallback)
                         IS DISTINCT FROM (excluded.source_ref, excluded.enabled, excluded.device_mode,
                                           excluded.zones, excluded.immobility_seconds,
                                           excluded.primary_subject_id, excluded.single_resident_fallback)
                    THEN NULL ELSE c.last_error END
        """), params)
    return config


@v1.get("/cameras/{camera_id}/status", response_model=CameraStatus)
def status(camera_id: CameraId):
    with engine.connect() as conn:
        row = conn.execute(
            text(CAMERA_STATUS_SELECT + " WHERE camera_id=:id"), {"id": camera_id}
        ).mappings().first()
    if row is None:
        raise HTTPException(404, "Camera not found")
    return row


@v1.post("/devices/{camera_id}/events", response_model=Event, status_code=201)
def ingest_edge_event(camera_id: CameraId, body: EdgeEventIn):
    """Ingest normalized AI events pushed directly from an Edge AI camera/device."""
    with engine.begin() as conn:
        cam = conn.execute(
            text("SELECT enabled, device_mode FROM cameras WHERE camera_id=:id"),
            {"id": camera_id},
        ).mappings().first()
        if cam is None:
            raise HTTPException(404, "Camera not found")
        if cam["device_mode"] != "edge_push":
            raise HTTPException(409, "Camera is not configured for edge_push")
        if not cam["enabled"]:
            raise HTTPException(409, "Camera is disabled")
        conn.execute(text("""
            UPDATE cameras SET status='online', last_frame_at=clock_timestamp(), last_error=NULL
            WHERE camera_id=:id
        """), {"id": camera_id})
        saved_id = save_event(
            conn, camera_id, body.event_type, body.occurred_at, body.model_version, body.event_id,
            subject_id=body.subject_id, subject_name=body.subject_name,
        )
        row = conn.execute(
            text(f"SELECT {EVENT_FIELDS} FROM events WHERE event_id=:id"),
            {"id": saved_id},
        ).mappings().one()
        if row["camera_id"] != camera_id:
            raise HTTPException(409, "event_id already belongs to another camera")
    return row


@v1.post("/devices/{camera_id}/heartbeat", response_model=CameraStatus)
def edge_heartbeat(camera_id: CameraId, body: EdgeHeartbeat):
    """Update online/degraded health state for an Edge AI camera."""
    with engine.begin() as conn:
        cam = conn.execute(
            text("SELECT enabled, device_mode FROM cameras WHERE camera_id=:id"),
            {"id": camera_id},
        ).mappings().first()
        if cam is None:
            raise HTTPException(404, "Camera not found")
        if cam["device_mode"] != "edge_push":
            raise HTTPException(409, "Camera is not configured for edge_push")
        if not cam["enabled"]:
            raise HTTPException(409, "Camera is disabled")
        conn.execute(text("""
            UPDATE cameras
            SET status=:status, last_frame_at=clock_timestamp(),
                last_error=CASE WHEN :status='online' THEN NULL ELSE :error END
            WHERE camera_id=:id
        """), dict(id=camera_id, status=body.status, error=body.last_error))
        row = conn.execute(
            text(CAMERA_STATUS_SELECT + " WHERE camera_id=:id"), {"id": camera_id}
        ).mappings().first()
    return row


@v1.get("/events", response_model=Page)
def events(cursor: Annotated[int, Query(ge=0)] = 0,
           limit: Annotated[int, Query(ge=1, le=200)] = 50, camera_id: str | None = None):
    where = "seq>:cursor" + (" AND camera_id=:camera" if camera_id is not None else "")
    with engine.connect() as conn:
        rows = conn.execute(text(f"SELECT seq,{EVENT_FIELDS} FROM events WHERE {where} ORDER BY seq LIMIT :limit"),
                            dict(cursor=cursor, camera=camera_id, limit=limit)).mappings().all()
    return {"events": rows, "next_cursor": rows[-1]["seq"] if rows else cursor}


@v1.get("/events/{event_id}", response_model=Event)
def event(event_id: UUID):
    with engine.connect() as conn:
        row = conn.execute(text(f"SELECT {EVENT_FIELDS} FROM events WHERE event_id=:id"),
                           {"id": event_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Event not found")
    return row


@v1.put("/events/{event_id}/feedback", response_model=Feedback)
def feedback(event_id: UUID, body: Feedback):
    with engine.begin() as conn:
        result = conn.execute(text("""
            INSERT INTO event_feedback(event_id,verdict)
            SELECT event_id,:verdict FROM events WHERE event_id=:id
            ON CONFLICT(event_id) DO UPDATE SET verdict=excluded.verdict, updated_at=now()
        """), dict(id=event_id, verdict=body.verdict))
        if result.rowcount == 0:
            raise HTTPException(404, "Event not found")
    return body


@v1.get("/cameras/{camera_id}/activities", response_model=list[ActivitySegmentOut])
def camera_activities(
    camera_id: CameraId,
    since: datetime | None = None,
    until: datetime | None = None,
    activity: ActivityType | None = None,
    subject_id: UUID | None = None,
    monitored_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
):
    clauses = ["a.camera_id=:id"]
    params = {"id": camera_id, "limit": limit}
    if since is not None:
        clauses.append("a.ended_at>=:since")
        params["since"] = since
    if until is not None:
        clauses.append("a.started_at<=:until")
        params["until"] = until
    if activity is not None:
        clauses.append("a.activity=:activity")
        params["activity"] = activity
    if subject_id is not None:
        clauses.append("a.subject_id=:subject_id")
        params["subject_id"] = subject_id
    if monitored_only:
        clauses.append("s.role='monitored' AND s.active")
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM cameras WHERE camera_id=:id"), {"id": camera_id}).first()
        if exists is None:
            raise HTTPException(404, "Camera not found")
        return conn.execute(text(f"""
            SELECT a.segment_id, a.camera_id, a.track_number, a.subject_id, a.activity, a.in_rest_zone,
                   a.started_at, a.ended_at, a.duration_s, a.transition_from, a.model_version
            FROM activity_segments a
            LEFT JOIN subjects s ON s.subject_id = a.subject_id
            WHERE {' AND '.join(clauses)}
            ORDER BY a.started_at DESC
            LIMIT :limit
        """), params).mappings().all()


@v1.get("/cameras/{camera_id}/daily-summary", response_model=DailySummary)
def camera_daily_summary(
    camera_id: CameraId,
    day: date,
    tz_offset_minutes: Annotated[int, Query(ge=-720, le=840)] = 420,
    subject_id: UUID | None = None,
    monitored_only: bool = False,
):
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    day_start = datetime(day.year, day.month, day.day, 0, 0, 0, tzinfo=tz)
    day_end = day_start + timedelta(days=1)
    params = {"id": camera_id, "start": day_start, "end": day_end}
    seg_clauses = ["a.camera_id=:id", "a.ended_at > :start", "a.started_at < :end"]
    ev_clauses = [
        "e.camera_id=:id", "e.occurred_at >= :start", "e.occurred_at < :end",
        "e.event_type IN ('fall.suspected', 'immobility.detected')",
    ]
    if subject_id is not None:
        seg_clauses.append("a.subject_id=:subject_id")
        ev_clauses.append("e.subject_id=:subject_id")
        params["subject_id"] = subject_id
    if monitored_only:
        seg_clauses.append("s.role='monitored' AND s.active")
        ev_clauses.append("s.role='monitored' AND s.active")
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM cameras WHERE camera_id=:id"), {"id": camera_id}).first()
        if exists is None:
            raise HTTPException(404, "Camera not found")
        rows = conn.execute(text(f"""
            SELECT a.activity, a.in_rest_zone, a.transition_from, a.started_at,
                   EXTRACT(EPOCH FROM (LEAST(a.ended_at, :end) - GREATEST(a.started_at, :start))) AS clipped_s
            FROM activity_segments a
            LEFT JOIN subjects s ON s.subject_id = a.subject_id
            WHERE {' AND '.join(seg_clauses)}
        """), params).mappings().all()
        ev_rows = conn.execute(text(f"""
            SELECT e.event_type, count(*) AS cnt
            FROM events e
            LEFT JOIN subjects s ON s.subject_id = e.subject_id
            WHERE {' AND '.join(ev_clauses)}
            GROUP BY e.event_type
        """), params).mappings().all()

    durations = {
        "standing": 0.0,
        "walking": 0.0,
        "sitting": 0.0,
        "bending": 0.0,
        "lying": 0.0,
        "resting": 0.0,
    }
    rest_lying_s = 0.0
    floor_lying_s = 0.0
    transitions: dict[str, int] = {}
    for r in rows:
        sec = max(0.0, float(r["clipped_s"] or 0.0))
        act = r["activity"]
        if act in durations:
            durations[act] += sec
        if act == "resting" or (act == "lying" and r["in_rest_zone"]):
            rest_lying_s += sec
        elif act == "lying":
            floor_lying_s += sec
        if r["transition_from"] and day_start <= r["started_at"] < day_end:
            key = f"{r['transition_from']}->{act}"
            transitions[key] = transitions.get(key, 0) + 1

    ev_counts = {r["event_type"]: int(r["cnt"]) for r in ev_rows}
    return {
        "camera_id": camera_id,
        "day": day,
        "tz_offset_minutes": tz_offset_minutes,
        "subject_id": subject_id,
        "monitored_only": monitored_only,
        "durations_s": {k: round(v, 1) for k, v in durations.items()},
        "rest_lying_s": round(rest_lying_s, 1),
        "floor_lying_s": round(floor_lying_s, 1),
        "segment_count": len(rows),
        "transitions": transitions,
        "fall_events": ev_counts.get("fall.suspected", 0),
        "immobility_events": ev_counts.get("immobility.detected", 0),
    }


SUBJECT_SELECT = """
    SELECT s.subject_id, s.name, s.role, s.color, s.active,
           (s.avatar_jpg IS NOT NULL) AS has_avatar,
           (s.daily_body_embedding IS NOT NULL AND s.daily_body_updated_at >= now() - interval '12 hours') AS has_daily_body,
           s.presence_state, s.presence_source, s.presence_confidence,
           s.presence_updated_at, s.presence_expires_at,
           (SELECT count(*) FROM subject_face_samples f
            WHERE f.subject_id = s.subject_id
              AND (f.embedding IS NULL OR jsonb_array_length(f.embedding) >= 64))::int AS sample_count,
           s.created_at, s.updated_at
    FROM subjects s
"""


@v1.get("/subjects", response_model=list[SubjectOut])
def list_subjects(active: bool | None = None, role: SubjectRole | None = None):
    clauses = []
    params = {}
    if active is not None:
        clauses.append("s.active=:active")
        params["active"] = active
    if role is not None:
        clauses.append("s.role=:role")
        params["role"] = role
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with engine.connect() as conn:
        return conn.execute(text(SUBJECT_SELECT + where + " ORDER BY s.created_at ASC"), params).mappings().all()


@v1.post("/subjects", response_model=SubjectOut, status_code=201)
def create_subject(body: SubjectCreate):
    sid = uuid4()
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO subjects(subject_id, name, role, color, active)
            VALUES (:id, :name, :role, :color, :active)
        """), dict(id=sid, name=body.name.strip(), role=body.role, color=body.color, active=body.active))
        return conn.execute(text(SUBJECT_SELECT + " WHERE s.subject_id=:id"), {"id": sid}).mappings().one()


@v1.patch("/subjects/{subject_id}", response_model=SubjectOut)
def update_subject(subject_id: UUID, body: SubjectUpdate):
    updates = []
    params = {"id": subject_id}
    if body.name is not None:
        updates.append("name=:name")
        params["name"] = body.name.strip()
    if body.role is not None:
        updates.append("role=:role")
        params["role"] = body.role
    if body.color is not None:
        updates.append("color=:color")
        params["color"] = body.color
    if body.active is not None:
        updates.append("active=:active")
        params["active"] = body.active
    with engine.begin() as conn:
        if updates:
            updates.append("updated_at=now()")
            res = conn.execute(text(f"UPDATE subjects SET {', '.join(updates)} WHERE subject_id=:id"), params)
            if res.rowcount == 0:
                raise HTTPException(404, "Subject not found")
        row = conn.execute(text(SUBJECT_SELECT + " WHERE s.subject_id=:id"), {"id": subject_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Subject not found")
    return row


@v1.delete("/subjects/{subject_id}", status_code=204)
def delete_subject(subject_id: UUID):
    with engine.begin() as conn:
        res = conn.execute(text("DELETE FROM subjects WHERE subject_id=:id"), {"id": subject_id})
        if res.rowcount == 0:
            raise HTTPException(404, "Subject not found")


@v1.post("/subjects/{subject_id}/samples", response_model=SubjectSampleOut, status_code=201)
def add_subject_sample(subject_id: UUID, body: SubjectSampleIn):
    img_bytes = None
    if body.image_base64:
        raw_b64 = body.image_base64.split(",", 1)[-1]
        try:
            img_bytes = base64.b64decode(raw_b64, validate=True)
        except Exception:
            raise HTTPException(422, "Invalid base64 image")
        if len(img_bytes) > 2_500_000:
            raise HTTPException(413, "Image too large (max 2.5MB)")
    sample_id = uuid4()
    emb_json = json.dumps([round(float(x), 6) for x in body.embedding]) if body.embedding is not None else None
    with engine.begin() as conn:
        exists = conn.execute(text("SELECT 1 FROM subjects WHERE subject_id=:id"), {"id": subject_id}).first()
        if exists is None:
            raise HTTPException(404, "Subject not found")
        row = conn.execute(text("""
            INSERT INTO subject_face_samples(sample_id, subject_id, embedding, image_jpg, source, quality_score)
            VALUES (:sid, :sub, CAST(:emb AS jsonb), :img, :src, :q)
            RETURNING sample_id, subject_id, source, quality_score, created_at
        """), dict(
            sid=sample_id,
            sub=subject_id,
            emb=emb_json,
            img=img_bytes,
            src=body.source,
            q=body.quality_score,
        )).mappings().one()
    return {**row, "status": "ready" if body.embedding is not None else "pending"}


@v1.delete("/subjects/{subject_id}/samples/{sample_id}", status_code=204)
def delete_subject_sample(subject_id: UUID, sample_id: UUID):
    with engine.begin() as conn:
        res = conn.execute(
            text("DELETE FROM subject_face_samples WHERE subject_id=:sub AND sample_id=:sid"),
            {"sub": subject_id, "sid": sample_id},
        )
        if res.rowcount == 0:
            raise HTTPException(404, "Sample not found")


@v1.put("/subjects/{subject_id}/presence", response_model=SubjectOut)
def set_subject_presence(subject_id: UUID, body: PresenceUpdate):
    """Receive GPS/Wi-Fi home presence context from Module 02 / Backend."""
    with engine.begin() as conn:
        changed = update_subject_presence(
            conn,
            subject_id,
            body.state,
            source=body.source,
            confidence=body.confidence,
            ttl_seconds=body.ttl_seconds,
        )
        if changed == 0:
            raise HTTPException(404, "Subject not found")
        return conn.execute(text(SUBJECT_SELECT + " WHERE s.subject_id=:id"), {"id": subject_id}).mappings().one()


def _resolve_target_day(day: date | None, tz_offset_minutes: int) -> date:
    if day is not None:
        return day
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    return datetime.now(tz).date()


@v1.get("/subjects/{subject_id}/routine", response_model=SubjectRoutineOut)
def subject_routine(
    subject_id: UUID,
    day: date | None = None,
    window_days: Annotated[int, Query(ge=3, le=30)] = 14,
    tz_offset_minutes: Annotated[int, Query(ge=-720, le=840)] = 420,
):
    target_day = _resolve_target_day(day, tz_offset_minutes)
    with engine.begin() as conn:
        sub = conn.execute(
            text("SELECT name FROM subjects WHERE subject_id=:id"),
            {"id": subject_id},
        ).mappings().first()
        if sub is None:
            raise HTTPException(404, "Subject not found")
        today, history, baseline = load_subject_routine_window(
            conn, subject_id, target_day, window_days=window_days, tz_offset_minutes=tz_offset_minutes, persist=True
        )
    return {
        "subject_id": subject_id,
        "subject_name": sub["name"],
        "day": target_day,
        "today": today.to_dict(),
        "baseline": baseline.to_dict(),
        "history": [h.to_dict() for h in history],
    }


@v1.post("/subjects/{subject_id}/drift/evaluate", response_model=DriftEvalOut)
def evaluate_subject_drift(
    subject_id: UUID,
    day: date | None = None,
    window_days: Annotated[int, Query(ge=3, le=30)] = 14,
    tz_offset_minutes: Annotated[int, Query(ge=-720, le=840)] = 420,
    emit_webhook: bool = True,
):
    target_day = _resolve_target_day(day, tz_offset_minutes)
    with engine.begin() as conn:
        sub = conn.execute(
            text("SELECT name FROM subjects WHERE subject_id=:id"),
            {"id": subject_id},
        ).mappings().first()
        if sub is None:
            raise HTTPException(404, "Subject not found")
        today, history, baseline = load_subject_routine_window(
            conn, subject_id, target_day, window_days=window_days, tz_offset_minutes=tz_offset_minutes, persist=True
        )
        alerts = evaluate_and_persist_drifts(
            conn, subject_id, sub["name"], today, baseline, recent_days=history, emit_webhook=emit_webhook
        )
    return {
        "subject_id": subject_id,
        "subject_name": sub["name"],
        "day": target_day,
        "baseline_days": baseline.days_count,
        "alerts": alerts,
    }


@v1.get("/subjects/{subject_id}/drifts", response_model=list[DriftAlertOut])
def list_subject_drifts(
    subject_id: UUID,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
):
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM subjects WHERE subject_id=:id"), {"id": subject_id}).first()
        if exists is None:
            raise HTTPException(404, "Subject not found")
        rows = conn.execute(text("""
            SELECT drift_id, subject_id, day, metric, severity, title, summary,
                   baseline_value, observed_value, delta_pct, evidence, event_id, created_at
            FROM behavior_drift_alerts
            WHERE subject_id = :id AND day >= current_date - :days
            ORDER BY day DESC, created_at DESC
        """), {"id": subject_id, "days": days}).mappings().all()
    return [
        {
            "drift_id": str(r["drift_id"]),
            "subject_id": str(r["subject_id"]),
            "day": r["day"].isoformat(),
            "event_id": str(r["event_id"]) if r["event_id"] else None,
            "created_at": r["created_at"].isoformat(),
            "metric": r["metric"],
            "severity": r["severity"],
            "title": r["title"],
            "summary": r["summary"],
            "baseline_value": r["baseline_value"],
            "observed_value": r["observed_value"],
            "delta_pct": r["delta_pct"],
            "evidence": r["evidence"] or {},
        }
        for r in rows
    ]


@v1.get("/subjects/{subject_id}/care-report", response_model=CareReportOut)
def subject_care_report(
    subject_id: UUID,
    day: date | None = None,
    window_days: Annotated[int, Query(ge=3, le=30)] = 14,
    tz_offset_minutes: Annotated[int, Query(ge=-720, le=840)] = 420,
):
    target_day = _resolve_target_day(day, tz_offset_minutes)
    with engine.begin() as conn:
        sub = conn.execute(
            text("SELECT name, presence_state FROM subjects WHERE subject_id=:id"),
            {"id": subject_id},
        ).mappings().first()
        if sub is None:
            raise HTTPException(404, "Subject not found")
        today, history, baseline = load_subject_routine_window(
            conn, subject_id, target_day, window_days=window_days, tz_offset_minutes=tz_offset_minutes, persist=True
        )
        findings = detect_behavior_drifts(today, baseline, recent_days=history)
        persisted_drifts = evaluate_and_persist_drifts(
            conn, subject_id, sub["name"], today, baseline, recent_days=history, emit_webhook=False
        )
        suggestions = generate_care_suggestions(sub["name"], today, baseline, findings)
    return {
        "subject_id": subject_id,
        "subject_name": sub["name"],
        "day": target_day,
        "presence_state": sub["presence_state"],
        "today": today.to_dict(),
        "baseline": baseline.to_dict(),
        "drifts": persisted_drifts,
        "suggestions": [s.to_dict() for s in suggestions],
    }


def _lookup_camera_control(camera_id: str) -> tuple[str | None, dict[str, bool]]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT source_ref, hardware_locks FROM cameras WHERE camera_id=:id"),
            {"id": camera_id},
        ).first()
    if row is None:
        raise HTTPException(404, "Camera not found")
    return row[0], normalize_locks(row[1])


@v1.get("/cameras/{camera_id}/locks", response_model=HardwareLocksOut)
def get_camera_locks(camera_id: CameraId):
    _, locks = _lookup_camera_control(camera_id)
    return {"camera_id": camera_id, "hardware_locks": locks}


@v1.put("/cameras/{camera_id}/locks", response_model=HardwareLocksOut)
async def update_camera_locks(camera_id: CameraId, body: HardwareLocksUpdate):
    patch = body.model_dump(exclude_none=True)
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT source_ref, hardware_locks FROM cameras WHERE camera_id=:id"),
            {"id": camera_id},
        ).first()
        if row is None:
            raise HTTPException(404, "Camera not found")
        source_ref, raw_locks = row[0], row[1]
        prev = normalize_locks(raw_locks)
        merged = merge_locks(prev, patch)
        conn.execute(
            text("UPDATE cameras SET hardware_locks=CAST(:locks AS jsonb) WHERE camera_id=:id"),
            {"id": camera_id, "locks": json.dumps(merged)},
        )
    if merged["strobe"] and not prev["strobe"]:
        try:
            await control_manager.trigger_strobe(camera_id, source_ref, action="stop")
        except DeviceControlError:
            pass
    if merged["siren"] and not prev["siren"]:
        try:
            await control_manager.trigger_siren(camera_id, source_ref, action="stop")
        except DeviceControlError:
            pass
    return {"camera_id": camera_id, "hardware_locks": merged}


@v1.get("/cameras/{camera_id}/capabilities", response_model=CameraCapabilitiesOut)
async def get_camera_capabilities(camera_id: CameraId, refresh: bool = False):
    source_ref, _ = _lookup_camera_control(camera_id)
    caps = await control_manager.get_capabilities(camera_id, source_ref, force_refresh=refresh)
    return {"camera_id": camera_id, **caps.to_dict()}


@v1.post("/cameras/{camera_id}/deterrence/strobe")
async def trigger_camera_strobe(camera_id: CameraId, body: StrobeCommand):
    source_ref, locks = _lookup_camera_control(camera_id)
    try:
        if body.action == "start":
            assert_feature_unlocked(locks, "strobe")
        return await control_manager.trigger_strobe(
            camera_id,
            source_ref,
            action=body.action,
            duration_s=body.duration_s,
            frequency=body.frequency,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@v1.post("/cameras/{camera_id}/deterrence/siren")
async def trigger_camera_siren(camera_id: CameraId, body: SirenCommand):
    source_ref, locks = _lookup_camera_control(camera_id)
    try:
        if body.action != "stop":
            assert_feature_unlocked(locks, "siren")
        return await control_manager.trigger_siren(
            camera_id,
            source_ref,
            action=body.action,
            audio_id=body.audio_id,
            volume=body.volume,
            repeat=body.repeat,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@v1.post("/cameras/{camera_id}/deterrence/light")
async def control_camera_white_light(camera_id: CameraId, body: WhiteLightCommand):
    source_ref, locks = _lookup_camera_control(camera_id)
    try:
        if body.mode != "off":
            assert_feature_unlocked(locks, "light")
        return await control_manager.set_white_light(
            camera_id,
            source_ref,
            mode=body.mode,
            brightness=body.brightness,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@v1.post("/cameras/{camera_id}/deterrence/panic")
async def trigger_camera_panic(camera_id: CameraId, body: PanicCommand):
    source_ref, locks = _lookup_camera_control(camera_id)
    try:
        return await control_manager.trigger_panic(
            camera_id,
            source_ref,
            action=body.action,
            duration_s=body.duration_s,
            audio_id=body.audio_id,
            volume=body.volume,
            repeat=body.repeat,
            allow_strobe=(not locks["strobe"]),
            allow_siren=(not locks["siren"]),
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@v1.put("/cameras/{camera_id}/audio/settings")
async def update_camera_audio_settings(camera_id: CameraId, body: AudioSettingsCommand):
    source_ref, locks = _lookup_camera_control(camera_id)
    try:
        assert_feature_unlocked(locks, "audio")
        return await control_manager.set_audio_settings(
            camera_id,
            source_ref,
            speaker_volume=body.speaker_volume,
            mic_volume=body.mic_volume,
            noise_reduce=body.noise_reduce,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


app.include_router(v1)
