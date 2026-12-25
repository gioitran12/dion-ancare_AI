import asyncio
import base64
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Path as ApiPath, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ancare.analytics import (
    detect_behavior_drifts,
    evaluate_and_persist_drifts,
    generate_care_suggestions,
    load_subject_routine_window,
)
from ancare.analytics.demo_seed import DEMO_SUBJECT_NAME, clear_demo_routine, seed_demo_routine
from ancare.devices import (
    DeviceControlError,
    assert_feature_unlocked,
    control_manager,
    merge_locks,
    normalize_locks,
    write_alarm_cancel_marker,
)
from ancare.inference.face_id import FaceEngine, extract_body_descriptor
from ancare.inference.fall import Pose
from ancare.storage.db import engine, update_subject_daily_body, update_subject_presence

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

CAMERA_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
CameraId = Annotated[str, ApiPath(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Mode = Literal["live", "ai"]
SNAPSHOT_DIR = Path(os.environ.get("SNAPSHOT_DIR", "/snapshots"))
PREVIEW_DIR = Path(os.environ.get("PREVIEW_DIR", "/preview"))
MONITOR_FILTER = [c.strip() for c in os.environ.get("MONITOR_CAMERAS", "").split(",") if c.strip()]

_last_viewer_touch = 0.0
_last_enroll_touch = 0.0
_face_engine: FaceEngine | None = None


def _get_face_engine() -> FaceEngine:
    global _face_engine
    if _face_engine is None:
        _face_engine = FaceEngine()
    return _face_engine


def _touch_viewer():
    """Signal workers on tmpfs that at least one browser client is actively watching."""
    global _last_viewer_touch
    now = time.monotonic()
    if now - _last_viewer_touch < 2.0:
        return
    _last_viewer_touch = now
    try:
        marker = PREVIEW_DIR / ".viewer"
        marker.touch(exist_ok=True)
    except OSError:
        pass


def _touch_enroll():
    """Signal workers on tmpfs to publish crisp 1Hz raw frames while enrollment modal is open."""
    global _last_enroll_touch
    now = time.monotonic()
    if now - _last_enroll_touch < 2.0:
        return
    _last_enroll_touch = now
    try:
        marker = PREVIEW_DIR / ".enroll"
        marker.touch(exist_ok=True)
    except OSError:
        pass


class ZonePayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: Literal["ignore", "rest"]
    points: list[list[float]] = Field(min_length=3, max_length=24)


class ZonesUpdatePayload(BaseModel):
    zones: list[ZonePayload] = Field(default_factory=list, max_length=16)


class SubjectCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    role: Literal["monitored", "caregiver"] = "monitored"
    color: str = Field(default="#fbbf24", pattern=r"^#[0-9a-fA-F]{6}$")


class SubjectUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    role: Literal["monitored", "caregiver"] | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    active: bool | None = None


class FaceScanPayload(BaseModel):
    image_base64: str = Field(min_length=32, max_length=6_000_000)
    source: Literal["webcam", "upload"] = "webcam"


class EnrollTrackPayload(BaseModel):
    camera_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    track_id: int = Field(ge=1)
    box: list[float] | None = None


class PresencePayload(BaseModel):
    state: Literal["at_home", "just_arrived", "away", "unknown"]
    source: str | None = Field(default="gps+wifi", max_length=32)
    confidence: float = Field(default=0.90, ge=0.0, le=1.0)
    ttl_seconds: int = Field(default=1800, ge=30, le=86400)


class EptzBoostPayload(BaseModel):
    zoom: float = Field(default=1.0, ge=1.0, le=8.0)


class StrobePayload(BaseModel):
    action: Literal["start", "stop"]
    duration_s: int | None = Field(default=None, ge=1, le=60)
    frequency: Literal["high", "medium", "low", "normallyOn"] | None = None


class SirenPayload(BaseModel):
    action: Literal["start", "stop", "test"]
    audio_id: int | None = Field(default=None, ge=1, le=12)
    volume: int | None = Field(default=None, ge=0, le=100)
    repeat: int | None = Field(default=None, ge=1, le=50)


class WhiteLightPayload(BaseModel):
    mode: Literal["on", "auto", "ir", "off"]
    brightness: int | None = Field(default=None, ge=0, le=100)


class PanicPayload(BaseModel):
    action: Literal["start", "stop"]
    duration_s: int = Field(default=15, ge=1, le=60)
    audio_id: int = Field(default=1, ge=1, le=12)
    volume: int = Field(default=80, ge=0, le=100)
    repeat: int = Field(default=3, ge=1, le=20)


class AudioSettingsPayload(BaseModel):
    speaker_volume: int | None = Field(default=None, ge=0, le=100)
    mic_volume: int | None = Field(default=None, ge=0, le=100)
    noise_reduce: bool | None = None


class HardwareLocksPayload(BaseModel):
    audio: bool | None = None
    light: bool | None = None
    strobe: bool | None = None
    siren: bool | None = None
    auto_on_fall: bool | None = None


def _load_cameras():
    sql = """
        SELECT camera_id, display_name, device_mode, protocol, vendor, last_error,
               immobility_seconds, zones, jsonb_array_length(zones) AS zone_count,
               hardware_locks,
               CASE
                 WHEN status='online' AND device_mode='stream_pull'
                      AND last_frame_at < now()-interval '30 seconds' THEN 'degraded'
                 WHEN status='online' AND device_mode='edge_push'
                      AND last_frame_at < now()-interval '5 minutes' THEN 'degraded'
                 ELSE status
               END AS status
        FROM cameras
        WHERE enabled AND status <> 'finished'
    """
    params = {}
    if MONITOR_FILTER:
        sql += " AND camera_id = ANY(:ids)"
        params["ids"] = MONITOR_FILTER
    sql += " ORDER BY camera_id"
    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(text(sql), params).mappings().all()]
    for r in rows:
        r["hardware_locks"] = normalize_locks(r.get("hardware_locks"))
    return rows


def _camera_allowed(camera_id: str) -> bool:
    if not CAMERA_RE.match(camera_id):
        return False
    if MONITOR_FILTER and camera_id not in MONITOR_FILTER:
        return False
    with engine.connect() as conn:
        found = conn.execute(
            text("SELECT 1 FROM cameras WHERE camera_id=:id AND enabled AND status <> 'finished'"),
            {"id": camera_id},
        ).first()
    return found is not None


def _camera_source_ref(camera_id: str) -> str | None:
    """Resolve camera source_ref server-side only (credentials never leave this process)."""
    if not CAMERA_RE.match(camera_id):
        return None
    if MONITOR_FILTER and camera_id not in MONITOR_FILTER:
        return None
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT source_ref FROM cameras WHERE camera_id=:id AND enabled AND status <> 'finished'"),
            {"id": camera_id},
        ).first()
    return row[0] if row is not None else None


def _camera_locks(camera_id: str) -> dict[str, bool]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT hardware_locks FROM cameras WHERE camera_id=:id"),
            {"id": camera_id},
        ).first()
    return normalize_locks(row[0] if row is not None else None)


async def _enforce_newly_locked(camera_id: str, source_ref: str | None, prev: dict[str, bool], curr: dict[str, bool]):
    """When a feature becomes hard-locked, immediately halt any active emission/session on the device."""
    if curr.get("audio") and not prev.get("audio"):
        await control_manager.force_close_audio(camera_id)
    if curr.get("strobe") and not prev.get("strobe"):
        write_alarm_cancel_marker(camera_id)
        try:
            await control_manager.trigger_strobe(camera_id, source_ref, action="stop")
        except DeviceControlError:
            pass
    if curr.get("siren") and not prev.get("siren"):
        write_alarm_cancel_marker(camera_id)
        try:
            await control_manager.trigger_siren(camera_id, source_ref, action="stop")
        except DeviceControlError:
            pass
    if not curr.get("auto_on_fall") and prev.get("auto_on_fall"):
        write_alarm_cancel_marker(camera_id)


@app.middleware("http")
async def private_response(request, call_next):
    response = await call_next(request)
    response.headers.update({
        "Cache-Control": "no-store",
        "X-Frame-Options": "DENY",
        "Cross-Origin-Resource-Policy": "same-origin",
    })
    return response


@app.get("/health")
def health():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "Database unavailable")
    return {"status": "ok"}


@app.get("/")
def index():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/cameras")
def cameras():
    return _load_cameras()


@app.post("/cameras/{camera}/eptz-boost")
def set_eptz_boost(camera: CameraId, body: EptzBoostPayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    marker = PREVIEW_DIR / f".{camera}.zoom"
    try:
        if body.zoom > 1.15:
            marker.touch(exist_ok=True)
        else:
            marker.unlink(missing_ok=True)
    except OSError:
        pass
    return {"camera_id": camera, "zoom_boost": body.zoom > 1.15}


@app.get("/cameras/{camera}/capabilities")
async def camera_capabilities(camera: CameraId, refresh: bool = Query(default=False)):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    source_ref = _camera_source_ref(camera)
    caps = await control_manager.get_capabilities(camera, source_ref, force_refresh=refresh)
    return {"camera_id": camera, **caps.to_dict()}


@app.get("/cameras/{camera}/locks")
def get_camera_locks(camera: CameraId):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    return {"camera_id": camera, "hardware_locks": _camera_locks(camera)}


@app.put("/cameras/{camera}/locks")
async def update_camera_locks(camera: CameraId, body: HardwareLocksPayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    patch = body.model_dump(exclude_none=True)
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT source_ref, hardware_locks FROM cameras WHERE camera_id=:id"),
            {"id": camera},
        ).first()
        if row is None:
            raise HTTPException(404, "Camera not found")
        source_ref, raw_locks = row[0], row[1]
        prev = normalize_locks(raw_locks)
        merged = merge_locks(prev, patch)
        # Deliberately do NOT increment version so locking/unlocking never restarts the live RTSP stream.
        conn.execute(
            text("UPDATE cameras SET hardware_locks=CAST(:locks AS jsonb) WHERE camera_id=:id"),
            {"id": camera, "locks": json.dumps(merged)},
        )
    await _enforce_newly_locked(camera, source_ref, prev, merged)
    return {"camera_id": camera, "hardware_locks": merged}


@app.put("/locks/all")
async def update_all_camera_locks(body: HardwareLocksPayload):
    patch = body.model_dump(exclude_none=True)
    cams = _load_cameras()
    updated = {}
    for c in cams:
        cid = c["camera_id"]
        with engine.begin() as conn:
            row = conn.execute(
                text("SELECT source_ref, hardware_locks FROM cameras WHERE camera_id=:id"),
                {"id": cid},
            ).first()
            if row is None:
                continue
            source_ref, raw_locks = row[0], row[1]
            prev = normalize_locks(raw_locks)
            merged = merge_locks(prev, patch)
            conn.execute(
                text("UPDATE cameras SET hardware_locks=CAST(:locks AS jsonb) WHERE camera_id=:id"),
                {"id": cid, "locks": json.dumps(merged)},
            )
        await _enforce_newly_locked(cid, source_ref, prev, merged)
        updated[cid] = merged
    return {"updated": updated}


@app.post("/cameras/{camera}/deterrence/strobe")
async def camera_strobe(camera: CameraId, body: StrobePayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    try:
        if body.action == "start":
            assert_feature_unlocked(_camera_locks(camera), "strobe")
        else:
            write_alarm_cancel_marker(camera)
        return await control_manager.trigger_strobe(
            camera,
            _camera_source_ref(camera),
            action=body.action,
            duration_s=body.duration_s,
            frequency=body.frequency,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@app.post("/cameras/{camera}/deterrence/siren")
async def camera_siren(camera: CameraId, body: SirenPayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    try:
        if body.action != "stop":
            assert_feature_unlocked(_camera_locks(camera), "siren")
        else:
            write_alarm_cancel_marker(camera)
        return await control_manager.trigger_siren(
            camera,
            _camera_source_ref(camera),
            action=body.action,
            audio_id=body.audio_id,
            volume=body.volume,
            repeat=body.repeat,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@app.post("/cameras/{camera}/deterrence/light")
async def camera_white_light(camera: CameraId, body: WhiteLightPayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    try:
        if body.mode != "off":
            assert_feature_unlocked(_camera_locks(camera), "light")
        return await control_manager.set_white_light(
            camera,
            _camera_source_ref(camera),
            mode=body.mode,
            brightness=body.brightness,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@app.post("/cameras/{camera}/deterrence/panic")
async def camera_panic(camera: CameraId, body: PanicPayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    locks = _camera_locks(camera)
    if body.action == "stop":
        write_alarm_cancel_marker(camera)
    try:
        return await control_manager.trigger_panic(
            camera,
            _camera_source_ref(camera),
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


@app.put("/cameras/{camera}/audio/settings")
async def camera_audio_settings(camera: CameraId, body: AudioSettingsPayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    try:
        assert_feature_unlocked(_camera_locks(camera), "audio")
        return await control_manager.set_audio_settings(
            camera,
            _camera_source_ref(camera),
            speaker_volume=body.speaker_volume,
            mic_volume=body.mic_volume,
            noise_reduce=body.noise_reduce,
        )
    except DeviceControlError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@app.put("/zones/{camera}")
def update_zones(camera: CameraId, body: ZonesUpdatePayload):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    clean = []
    for z in body.zones:
        pts = []
        for pt in z.points:
            if len(pt) != 2 or not (0.0 <= pt[0] <= 1.0 and 0.0 <= pt[1] <= 1.0):
                raise HTTPException(422, "Zone points must be normalized [0..1] pairs")
            pts.append([round(float(pt[0]), 4), round(float(pt[1]), 4)])
        clean.append({"name": z.name.strip(), "kind": z.kind, "points": pts})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE cameras SET zones=CAST(:zones AS jsonb), version=version+1 WHERE camera_id=:id"),
            {"id": camera, "zones": json.dumps(clean)},
        )
    return {"camera_id": camera, "zones": clean}


@app.get("/activity-summary/{camera}")
def activity_summary(
    camera: CameraId,
    tz_offset_minutes: int = Query(default=420, ge=-720, le=840),
    monitored_only: bool = Query(default=False),
):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    local_now = datetime.now(tz)
    day_start = datetime(local_now.year, local_now.month, local_now.day, tzinfo=tz).astimezone(timezone.utc)
    day_end = day_start + timedelta(days=1)
    durations = {"standing": 0.0, "walking": 0.0, "sitting": 0.0, "bending": 0.0, "lying": 0.0, "resting": 0.0}
    extra = " AND s.role = 'monitored' AND s.active" if monitored_only else ""
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"""
                SELECT a.activity, a.in_rest_zone,
                       GREATEST(a.started_at, :day_start) AS s,
                       LEAST(a.ended_at, :day_end) AS e
                FROM activity_segments a
                LEFT JOIN subjects s ON s.subject_id = a.subject_id
                WHERE a.camera_id = :id AND a.ended_at > :day_start AND a.started_at < :day_end{extra}
            """),
            {"id": camera, "day_start": day_start, "day_end": day_end},
        ).all()
    for act, in_rest, s, e in rows:
        dur = max(0.0, (e - s).total_seconds())
        key = "resting" if (act == "lying" and in_rest) else act
        if key in durations:
            durations[key] += dur
    return {
        "camera_id": camera,
        "day": local_now.date().isoformat(),
        "monitored_only": monitored_only,
        "durations_s": {k: round(v, 1) for k, v in durations.items()},
        "segment_count": len(rows),
    }


def _load_subjects_with_samples():
    with engine.connect() as conn:
        subjects = conn.execute(text("""
            SELECT subject_id, name, role, color, active,
                   (avatar_jpg IS NOT NULL) AS has_avatar,
                   (daily_body_embedding IS NOT NULL AND daily_body_updated_at >= now() - interval '12 hours') AS has_daily_body,
                   presence_state, presence_source, presence_confidence,
                   presence_updated_at, presence_expires_at,
                   created_at, updated_at
            FROM subjects
            ORDER BY created_at ASC
        """)).mappings().all()
        samples = conn.execute(text("""
            SELECT sample_id, subject_id, source, quality_score, created_at
            FROM subject_face_samples
            WHERE embedding IS NULL OR jsonb_array_length(embedding) >= 64
            ORDER BY created_at DESC
        """)).mappings().all()
    by_sub = {}
    for sm in samples:
        by_sub.setdefault(sm["subject_id"], []).append({
            "sample_id": str(sm["sample_id"]),
            "source": sm["source"],
            "quality_score": sm["quality_score"],
            "created_at": sm["created_at"].isoformat(),
        })
    out = []
    for s in subjects:
        s_list = by_sub.get(s["subject_id"], [])
        out.append({
            "subject_id": str(s["subject_id"]),
            "name": s["name"],
            "role": s["role"],
            "color": s["color"],
            "active": s["active"],
            "has_avatar": bool(s["has_avatar"]),
            "has_daily_body": bool(s["has_daily_body"]),
            "presence_state": s["presence_state"] or "unknown",
            "presence_source": s["presence_source"],
            "presence_confidence": s["presence_confidence"],
            "presence_updated_at": s["presence_updated_at"].isoformat() if s["presence_updated_at"] else None,
            "is_demo": s["name"] == DEMO_SUBJECT_NAME,
            "sample_count": len(s_list),
            "samples": s_list,
            "created_at": s["created_at"].isoformat(),
        })
    return out


@app.get("/subjects")
def list_subjects():
    return _load_subjects_with_samples()


@app.post("/subjects", status_code=201)
def create_subject(body: SubjectCreatePayload):
    sid = uuid4()
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO subjects(subject_id, name, role, color, active)
            VALUES (:id, :name, :role, :color, true)
        """), dict(id=sid, name=body.name.strip(), role=body.role, color=body.color))
    for item in _load_subjects_with_samples():
        if item["subject_id"] == str(sid):
            return item
    raise HTTPException(500, "Failed creating subject")


@app.patch("/subjects/{subject_id}")
def update_subject(subject_id: UUID, body: SubjectUpdatePayload):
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
    for item in _load_subjects_with_samples():
        if item["subject_id"] == str(subject_id):
            return item
    raise HTTPException(404, "Subject not found")


@app.delete("/subjects/{subject_id}", status_code=204)
def delete_subject(subject_id: UUID):
    with engine.begin() as conn:
        res = conn.execute(text("DELETE FROM subjects WHERE subject_id=:id"), {"id": subject_id})
        if res.rowcount == 0:
            raise HTTPException(404, "Subject not found")
    return Response(status_code=204)


@app.get("/subjects/{subject_id}/avatar")
def subject_avatar(subject_id: UUID):
    with engine.connect() as conn:
        row = conn.execute(text("SELECT avatar_jpg FROM subjects WHERE subject_id=:id"), {"id": subject_id}).first()
    if row is None or row[0] is None:
        raise HTTPException(404, "Avatar not found")
    return Response(bytes(row[0]), media_type="image/jpeg")


@app.get("/subjects/{subject_id}/samples/{sample_id}/image")
def sample_image(subject_id: UUID, sample_id: UUID):
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT image_jpg FROM subject_face_samples WHERE subject_id=:sub AND sample_id=:sid"),
            {"sub": subject_id, "sid": sample_id},
        ).first()
    if row is None or row[0] is None:
        raise HTTPException(404, "Sample image not found")
    return Response(bytes(row[0]), media_type="image/jpeg")


@app.delete("/subjects/{subject_id}/samples/{sample_id}", status_code=204)
def delete_sample(subject_id: UUID, sample_id: UUID):
    with engine.begin() as conn:
        res = conn.execute(
            text("DELETE FROM subject_face_samples WHERE subject_id=:sub AND sample_id=:sid"),
            {"sub": subject_id, "sid": sample_id},
        )
        if res.rowcount == 0:
            raise HTTPException(404, "Sample not found")
    return Response(status_code=204)


@app.post("/subjects/{subject_id}/scan", status_code=201)
def scan_subject_face(subject_id: UUID, body: FaceScanPayload):
    raw_b64 = body.image_base64.split(",", 1)[-1]
    try:
        img_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception:
        raise HTTPException(422, "Ảnh không hợp lệ")
    if len(img_bytes) > 4_000_000:
        raise HTTPException(413, "Ảnh quá lớn (tối đa 4MB)")
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM subjects WHERE subject_id=:id"), {"id": subject_id}).first()
    if exists is None:
        raise HTTPException(404, "Không tìm thấy hồ sơ người theo dõi")

    res = _get_face_engine().extract_from_jpeg(img_bytes, min_score=0.55)
    if res is None:
        raise HTTPException(
            422,
            "Không tìm thấy khuôn mặt rõ trong ảnh. Hãy nhìn thẳng, đủ sáng và thử lại.",
        )

    sample_id = uuid4()
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO subject_face_samples(sample_id, subject_id, embedding, image_jpg, source, quality_score)
            VALUES (:sid, :sub, CAST(:emb AS jsonb), :jpg, :src, :score)
        """), dict(
            sid=sample_id,
            sub=subject_id,
            emb=json.dumps(res.embedding),
            jpg=res.face_jpg,
            src=body.source,
            score=res.score,
        ))
        conn.execute(text("""
            UPDATE subjects
            SET avatar_jpg = COALESCE(avatar_jpg, :jpg), updated_at = now()
            WHERE subject_id = :sub
        """), dict(sub=subject_id, jpg=res.face_jpg))
        cnt = conn.execute(
            text("SELECT count(*) FROM subject_face_samples WHERE subject_id=:sub AND jsonb_array_length(embedding) >= 64"),
            {"sub": subject_id},
        ).scalar_one()
    return {
        "sample_id": str(sample_id),
        "quality_score": res.score,
        "sample_count": int(cnt),
        "message": f"Đã quét rõ khuôn mặt (độ tin cậy {round(res.score * 100)}%).",
    }


def _read_camera_frame_and_meta(camera: str):
    _touch_viewer()
    _touch_enroll()
    meta_path = PREVIEW_DIR / f"{camera}-meta.json"
    if not meta_path.exists() or time.time() - meta_path.stat().st_mtime > 10:
        raise HTTPException(503, "Camera chưa có dữ liệu AI mới")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    raw_path = PREVIEW_DIR / f"{camera}-raw.jpg"
    live_path = PREVIEW_DIR / f"{camera}-live.jpg"
    img_path = raw_path if (raw_path.exists() and time.time() - raw_path.stat().st_mtime < 6) else live_path
    if not img_path.exists() or time.time() - img_path.stat().st_mtime > 10:
        raise HTTPException(503, "Camera chưa có hình ảnh mới")
    arr = np.frombuffer(img_path.read_bytes(), dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        raise HTTPException(503, "Không đọc được khung hình camera")
    return meta, bgr


def _pose_from_meta_track(tr: dict, sx: float = 1.0, sy: float = 1.0) -> Pose | None:
    box = tr.get("box")
    if not box or len(box) != 4:
        return None
    x1, y1, x2, y2 = [float(v) for v in box]
    sbox = (x1 * sx, y1 * sy, x2 * sx, y2 * sy)
    raw_joints = tr.get("joints") or []
    joints = tuple((float(p[0]) * sx, float(p[1]) * sy, float(p[2])) for p in raw_joints) if len(raw_joints) >= 17 else ()

    def _mid(i, j, fallback):
        if len(joints) >= 17:
            a, b = joints[i], joints[j]
            if a[2] >= 0.25 and b[2] >= 0.25:
                return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)
            if a[2] >= 0.30:
                return (a[0], a[1])
            if b[2] >= 0.30:
                return (b[0], b[1])
        return fallback

    bw = max(1.0, sbox[2] - sbox[0])
    bh = max(1.0, sbox[3] - sbox[1])
    cx = (sbox[0] + sbox[2]) * 0.5
    sh = _mid(5, 6, (cx, sbox[1] + bh * 0.25))
    hp = _mid(11, 12, (cx, sbox[1] + bh * 0.58))
    return Pose(sh, hp, bh, bw, sbox, joints)


@app.get("/enroll/tracks/{camera}")
def enroll_camera_tracks(camera: CameraId):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    meta, bgr = _read_camera_frame_and_meta(camera)
    rh, rw = bgr.shape[:2]
    mw = max(1, int(meta.get("w") or rw))
    mh = max(1, int(meta.get("h") or rh))
    sx, sy = rw / mw, rh / mh
    items = []
    for tr in meta.get("tracks") or []:
        box = tr.get("box")
        if not box or len(box) != 4:
            continue
        x1 = max(0, int(round(box[0] * sx - 10)))
        y1 = max(0, int(round(box[1] * sy - 10)))
        x2 = min(rw, int(round(box[2] * sx + 10)))
        y2 = min(rh, int(round(box[3] * sy + 10)))
        if (x2 - x1) < 16 or (y2 - y1) < 16:
            continue
        crop = bgr[y1:y2, x1:x2]
        ch, cw = crop.shape[:2]
        scale = min(140 / max(cw, 1), 160 / max(ch, 1), 1.0)
        thumb = cv2.resize(crop, (max(24, round(cw * scale)), max(24, round(ch * scale))), interpolation=cv2.INTER_AREA)
        ok, enc = cv2.imencode(".jpg", thumb, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            continue
        items.append({
            "track_id": tr["id"],
            "box": box,
            "activity": tr.get("activity") or "",
            "subject_name": tr.get("subject_name"),
            "subject_role": tr.get("subject_role"),
            "thumb_b64": "data:image/jpeg;base64," + base64.b64encode(enc.tobytes()).decode("ascii"),
        })
    return {"camera_id": camera, "tracks": items}


@app.post("/subjects/{subject_id}/enroll-track")
def enroll_subject_from_track(subject_id: UUID, body: EnrollTrackPayload):
    if not _camera_allowed(body.camera_id):
        raise HTTPException(404, "Camera not found")
    with engine.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM subjects WHERE subject_id=:id"), {"id": subject_id}).first()
    if exists is None:
        raise HTTPException(404, "Không tìm thấy hồ sơ người theo dõi")

    meta, bgr = _read_camera_frame_and_meta(body.camera_id)
    tracks = meta.get("tracks") or []
    tr = next((t for t in tracks if t.get("id") == body.track_id), None)
    if tr is None and body.box and len(body.box) == 4:
        bcx = (body.box[0] + body.box[2]) * 0.5
        bcy = (body.box[1] + body.box[3]) * 0.5
        bsize = max(24.0, body.box[2] - body.box[0], body.box[3] - body.box[1])
        best_d = 0.65
        for cand in tracks:
            cbox = cand.get("box")
            if not cbox or len(cbox) != 4:
                continue
            d = float(np.hypot((cbox[0] + cbox[2]) * 0.5 - bcx, (cbox[1] + cbox[3]) * 0.5 - bcy)) / bsize
            if d < best_d:
                best_d = d
                tr = cand
    if tr is None:
        raise HTTPException(404, "Người này vừa rời khung hình, hãy bấm Quét lại khung hình.")

    rh, rw = bgr.shape[:2]
    mw = max(1, int(meta.get("w") or rw))
    mh = max(1, int(meta.get("h") or rh))
    sx, sy = rw / mw, rh / mh
    pose_meta = _pose_from_meta_track(tr, 1.0, 1.0)
    pose_hi = _pose_from_meta_track(tr, sx, sy)
    if pose_meta is None or pose_hi is None:
        raise HTTPException(422, "Không lấy được vị trí người này")

    # Only save a permanent CCTV face template when the person is close enough for a crisp crop (>=52px)
    # so tiny pixelated distant crops never cause false matches on other people; pinning still works regardless.
    face_res = _get_face_engine().extract_from_head_roi(bgr, pose_meta, mw, mh, min_score=0.80, min_face_px=52)
    if face_res is None and not pose_hi.box:
        raise HTTPException(422, "Khung hình quá mờ hoặc bị che khuất, hãy thử lại.")

    # Consistency guard: if this subject already has crisp enrolled face samples, reject saving an
    # inconsistent/noisy CCTV crop as a new template (still pins the clicked track immediately).
    sample_rejected_inconsistent = False
    if face_res is not None:
        with engine.connect() as conn:
            existing_rows = conn.execute(text("""
                SELECT embedding FROM subject_face_samples
                WHERE subject_id=:sub AND embedding IS NOT NULL AND jsonb_array_length(embedding) >= 64
            """), {"sub": subject_id}).scalars().all()
        if existing_rows:
            q_vec = np.asarray(face_res.embedding, dtype=np.float32)
            q_norm = float(np.linalg.norm(q_vec))
            if q_norm > 1e-8:
                q_vec = q_vec / q_norm
            max_sim = max(
                float(np.dot(q_vec, np.asarray(e, dtype=np.float32) / max(float(np.linalg.norm(e)), 1e-8)))
                for e in existing_rows
                if isinstance(e, list) and len(e) == len(q_vec)
            )
            if max_sim < 0.36:
                sample_rejected_inconsistent = True
                face_res = None

    # Fallback upper-body thumbnail if face wasn't frontal/crisp when clicked.
    fallback_avatar = None
    if face_res is None and pose_hi.box:
        x1, y1, x2, y2 = [int(round(v)) for v in pose_hi.box]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(rw, x2), min(rh, y1 + max(40, int((y2 - y1) * 0.55)))
        if x2 > x1 + 12 and y2 > y1 + 12:
            thumb = cv2.resize(bgr[y1:y2, x1:x2], (160, 160), interpolation=cv2.INTER_AREA)
            ok, enc = cv2.imencode(".jpg", thumb, [cv2.IMWRITE_JPEG_QUALITY, 84])
            if ok:
                fallback_avatar = enc.tobytes()

    with engine.begin() as conn:
        if face_res is not None:
            conn.execute(text("""
                INSERT INTO subject_face_samples(sample_id, subject_id, embedding, image_jpg, source, quality_score)
                VALUES (:sid, :sub, CAST(:emb AS jsonb), :jpg, 'camera', :score)
            """), dict(
                sid=uuid4(),
                sub=subject_id,
                emb=json.dumps(face_res.embedding),
                jpg=face_res.face_jpg,
                score=face_res.score,
            ))
            conn.execute(text("""
                UPDATE subjects SET avatar_jpg = COALESCE(avatar_jpg, :jpg), updated_at = now()
                WHERE subject_id = :sub
            """), dict(sub=subject_id, jpg=face_res.face_jpg))
        elif fallback_avatar is not None:
            conn.execute(text("""
                UPDATE subjects SET avatar_jpg = COALESCE(avatar_jpg, :jpg), updated_at = now()
                WHERE subject_id = :sub
            """), dict(sub=subject_id, jpg=fallback_avatar))
        cnt = conn.execute(
            text("SELECT count(*) FROM subject_face_samples WHERE subject_id=:sub AND jsonb_array_length(embedding) >= 64"),
            {"sub": subject_id},
        ).scalar_one()

    # Atomically pin this exact track on the target camera so the worker locks the exact clicked person immediately.
    try:
        pin_target = PREVIEW_DIR / f"{body.camera_id}-pin.json"
        pin_tmp = pin_target.with_suffix(".part")
        pin_tmp.write_text(json.dumps({
            "subject_id": str(subject_id),
            "track_id": tr.get("id"),
            "box": tr.get("box"),
            "ts": time.time(),
        }), encoding="utf-8")
        pin_tmp.replace(pin_target)
    except OSError:
        pass

    if face_res is not None:
        msg = f"Đã chụp mẫu khuôn mặt rõ ({round(face_res.score * 100)}%) và khóa đúng người trên camera!"
    elif sample_rejected_inconsistent:
        msg = "Đã khóa đúng người đang chọn trên camera (ảnh từ camera góc quá lệch/mờ nên không lưu đè mẫu mặt để tránh nhận nhầm người khác)."
    else:
        msg = "Đã khóa đúng người đang chọn trên camera (mặt còn nhỏ/xa nên chưa lưu làm mẫu mặt — hãy quét thêm bằng Webcam/Ảnh rõ mặt)."

    return {
        "face_captured": face_res is not None,
        "face_score": face_res.score if face_res is not None else None,
        "body_captured": False,
        "sample_count": int(cnt),
        "message": msg,
    }


@app.put("/subjects/{subject_id}/presence")
def monitor_set_presence(subject_id: UUID, body: PresencePayload):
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
    for item in _load_subjects_with_samples():
        if item["subject_id"] == str(subject_id):
            return item
    raise HTTPException(404, "Subject not found")


@app.get("/subjects/{subject_id}/care-report")
def monitor_care_report(
    subject_id: UUID,
    day: date | None = None,
    tz_offset_minutes: int = Query(default=420, ge=-720, le=840),
):
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    target_day = day or datetime.now(tz).date()
    with engine.begin() as conn:
        sub = conn.execute(
            text("SELECT name, role, color, presence_state, presence_source FROM subjects WHERE subject_id=:id"),
            {"id": subject_id},
        ).mappings().first()
        if sub is None:
            raise HTTPException(404, "Subject not found")
        today, history, baseline = load_subject_routine_window(
            conn, subject_id, target_day, window_days=14, tz_offset_minutes=tz_offset_minutes, persist=True
        )
        findings = detect_behavior_drifts(today, baseline, recent_days=history)
        persisted_drifts = evaluate_and_persist_drifts(
            conn, subject_id, sub["name"], today, baseline, recent_days=history, emit_webhook=False
        )
        suggestions = generate_care_suggestions(sub["name"], today, baseline, findings)
    return {
        "subject_id": str(subject_id),
        "subject_name": sub["name"],
        "role": sub["role"],
        "color": sub["color"],
        "presence_state": sub["presence_state"] or "unknown",
        "presence_source": sub["presence_source"],
        "day": target_day.isoformat(),
        "today": today.to_dict(),
        "baseline": baseline.to_dict(),
        "history": [h.to_dict() for h in history[-7:]],
        "drifts": persisted_drifts,
        "suggestions": [s.to_dict() for s in suggestions],
    }


@app.post("/demo/seed-routine")
def monitor_seed_demo(tz_offset_minutes: int = Query(default=420, ge=-720, le=840)):
    with engine.begin() as conn:
        return seed_demo_routine(conn, tz_offset_minutes=tz_offset_minutes)


@app.delete("/demo/seed-routine")
def monitor_clear_demo():
    with engine.begin() as conn:
        removed = clear_demo_routine(conn)
    return {"removed": removed}


@app.get("/frames/{camera}/{mode}")
def frame(camera: CameraId, mode: Mode):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    _touch_viewer()
    path = PREVIEW_DIR / f"{camera}-{mode}.jpg"
    if not path.exists() or time.time() - path.stat().st_mtime > 12:
        raise HTTPException(503, "Waiting for fresh frames")
    return Response(path.read_bytes(), media_type="image/jpeg")


@app.get("/meta/{camera}")
def meta(camera: CameraId):
    if not _camera_allowed(camera):
        raise HTTPException(404, "Camera not found")
    _touch_viewer()
    path = PREVIEW_DIR / f"{camera}-meta.json"
    if not path.exists() or time.time() - path.stat().st_mtime > 12:
        raise HTTPException(503, "Waiting for AI metadata")
    return Response(path.read_bytes(), media_type="application/json")


@app.get("/snapshots/{event_id}")
def snapshot(event_id: UUID):
    path = SNAPSHOT_DIR / f"{event_id}.jpg"
    if not path.is_file():
        raise HTTPException(404, "Snapshot not found")
    return Response(path.read_bytes(), media_type="image/jpeg")


@app.get("/events")
def events():
    sql = """
        SELECT e.camera_id, c.display_name, e.event_type, e.occurred_at, e.event_id,
               e.subject_id, e.subject_name
        FROM events e
        JOIN cameras c ON c.camera_id = e.camera_id
        WHERE e.event_type IN ('fall.suspected', 'immobility.detected')
          AND c.enabled AND c.status <> 'finished'
    """
    params = {}
    if MONITOR_FILTER:
        sql += " AND e.camera_id = ANY(:ids)"
        params["ids"] = MONITOR_FILTER
    sql += " ORDER BY e.seq DESC LIMIT 12"
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()
    return [
        {**row, "has_snapshot": (SNAPSHOT_DIR / f"{row['event_id']}.jpg").is_file()}
        for row in rows
    ]


def _ws_origin_ok(socket: WebSocket) -> bool:
    origin = urlsplit(socket.headers.get("origin", ""))
    return origin.scheme in {"http", "https"} and origin.netloc == socket.headers.get("host")


@app.websocket("/stream/{camera}/{mode}")
async def stream(socket: WebSocket, camera: str, mode: Mode):
    if not _ws_origin_ok(socket) or not _camera_allowed(camera):
        await socket.close(code=1008)
        return
    await socket.accept()
    path = PREVIEW_DIR / f"{camera}-{mode}.jpg"
    last = None
    try:
        while await socket.receive_text() == "next":
            _touch_viewer()
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                try:
                    stamp = path.stat().st_mtime_ns
                    if stamp != last and time.time_ns() - stamp < 4_000_000_000:
                        with path.open("rb") as image:
                            last = os.fstat(image.fileno()).st_mtime_ns
                            await socket.send_bytes(image.read())
                        break
                except FileNotFoundError:
                    pass
                await asyncio.sleep(0.004)
            else:
                await socket.send_text("waiting")
    except WebSocketDisconnect:
        pass


@app.websocket("/meta/{camera}")
async def meta_stream(socket: WebSocket, camera: str):
    """Push lightweight (~2 KB) AI overlay JSON updates over WebSocket for 20 FPS canvas rendering."""
    if not _ws_origin_ok(socket) or not _camera_allowed(camera):
        await socket.close(code=1008)
        return
    await socket.accept()
    path = PREVIEW_DIR / f"{camera}-meta.json"
    last = None
    try:
        while await socket.receive_text() == "next":
            _touch_viewer()
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                try:
                    stamp = path.stat().st_mtime_ns
                    if stamp != last and time.time_ns() - stamp < 6_000_000_000:
                        with path.open("rb") as handle:
                            last = os.fstat(handle.fileno()).st_mtime_ns
                            await socket.send_text(handle.read().decode("utf-8"))
                        break
                except FileNotFoundError:
                    pass
                await asyncio.sleep(0.020)
            else:
                await socket.send_text("waiting")
    except WebSocketDisconnect:
        pass


@app.websocket("/audio/{camera}")
async def two_way_audio(socket: WebSocket, camera: str):
    """Full-duplex 8 kHz G.711 u-law WebSocket bridge to the camera's ISAPI TwoWayAudio channel."""
    if not _ws_origin_ok(socket) or not _camera_allowed(camera):
        await socket.close(code=1008)
        return
    await socket.accept()
    if _camera_locks(camera)["audio"]:
        await socket.send_text(json.dumps({
            "type": "error",
            "detail": "Chức năng Đàm thoại 2 chiều (Loa/Mic) đang bị KHÓA CỨNG trên camera này.",
        }))
        await socket.close(code=1008)
        return
    source_ref = _camera_source_ref(camera)
    lock = control_manager.audio_lock(camera)
    if lock.locked():
        await socket.send_text(json.dumps({
            "type": "error",
            "detail": "Kênh âm thanh 2 chiều của camera này đang được mở ở tab khác.",
        }))
        await socket.close(code=1013)
        return

    async with lock:
        session = None
        rx_task = None
        talking = False
        try:
            session = await control_manager.open_two_way_audio(camera, source_ref)
            control_manager.register_audio_session(camera, session)
            await session.start_receive()
            await socket.send_text(json.dumps({
                "type": "ready",
                "codec": "ulaw",
                "sample_rate": 8000,
                "session_id": session.session_id,
            }))

            async def pump_mic_to_browser():
                try:
                    while True:
                        chunk = await session.read_ulaw(320)
                        if not chunk:
                            break
                        await socket.send_bytes(chunk)
                except (WebSocketDisconnect, asyncio.CancelledError):
                    pass
                except Exception:
                    pass

            rx_task = asyncio.create_task(pump_mic_to_browser())
            while True:
                msg = await socket.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    if talking:
                        await session.write_ulaw(msg["bytes"])
                elif msg.get("text") is not None:
                    try:
                        cmd = json.loads(msg["text"])
                    except ValueError:
                        continue
                    kind = cmd.get("type")
                    if kind == "talk":
                        want = bool(cmd.get("enabled"))
                        if want and not talking:
                            await session.start_send()
                            talking = True
                        elif not want and talking:
                            talking = False
                            await session.stop_send()
                        await socket.send_text(json.dumps({"type": "talk_state", "enabled": talking}))
                    elif kind == "ping":
                        await socket.send_text(json.dumps({"type": "pong"}))
        except DeviceControlError as exc:
            try:
                await socket.send_text(json.dumps({"type": "error", "detail": exc.detail}))
                await socket.close(code=1011)
            except Exception:
                pass
        except WebSocketDisconnect:
            pass
        except Exception:
            try:
                await socket.send_text(json.dumps({
                    "type": "error",
                    "detail": "Kết nối âm thanh 2 chiều tới camera bị gián đoạn.",
                }))
                await socket.close(code=1011)
            except Exception:
                pass
        finally:
            if rx_task is not None:
                rx_task.cancel()
                try:
                    await rx_task
                except Exception:
                    pass
            if session is not None:
                control_manager.unregister_audio_session(camera, session)
                await session.close()
