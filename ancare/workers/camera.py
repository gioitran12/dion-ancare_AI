import asyncio
from collections import deque
import json
import logging
import os
from pathlib import Path
import signal
from datetime import timedelta
from threading import Event, Lock, Thread
import time
import unicodedata
from uuid import NAMESPACE_URL, UUID, uuid5

import cv2
import numpy as np
from sqlalchemy import text

from ancare.devices import (
    SAFE_ERRORS,
    AlarmDecision,
    DeviceControlError,
    FallAlarmCoordinator,
    SourceError,
    TrackSnapshot,
    backoff_delay,
    control_manager,
    normalize_locks,
    read_alarm_cancel_ts,
    redact_source,
)
from ancare.devices.sources import open_source
from ancare.inference.face_id import (
    SubjectMatcher,
    TrackIdentity,
    _l2_normalize,
    extract_body_descriptor,
    head_anchor_in_raw,
)
from ancare.inference.fall import JOINT_SCORE
from ancare.inference.tracking import PersonTracker
from ancare.inference.zones import CameraZones
from ancare.storage.db import (
    engine,
    load_active_subjects,
    save_event,
    update_subject_daily_body,
    upsert_activity_segment,
)
from ancare.workers.live import publish, publish_meta, save_snapshot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ancare.worker")

COCO_SKELETON = (
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 11), (6, 12), (11, 12),
    (5, 7), (7, 9), (6, 8), (8, 10),
    (11, 13), (13, 15), (12, 14), (14, 16),
)

ACTIVITY_TAGS = {
    "standing": "STAND",
    "walking": "WALK",
    "sitting": "SIT",
    "bending": "BEND",
    "lying": "LIE",
    "resting": "REST",
}


def _env_float(name: str, default: float, minimum: float = 0.5) -> float:
    try:
        return max(minimum, float(os.environ.get(name, str(default))))
    except ValueError:
        return default


def _draw_zones(annotated, zones: CameraZones):
    if not zones.zones:
        return
    h, w = annotated.shape[:2]
    for z in zones.zones:
        pts = np.array([[round(x * w), round(y * h)] for x, y in z.points], dtype=np.int32)
        color = (60, 190, 235) if z.kind == "rest" else (140, 150, 160)
        cv2.polylines(annotated, [pts], True, color, 2, cv2.LINE_AA)
        x0, y0 = int(pts[0][0]), max(18, int(pts[0][1]) - 6)
        cv2.putText(annotated, f"{z.kind.upper()}:{z.name}", (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 1, cv2.LINE_AA)


def _ascii_label(value: str) -> str:
    """OpenCV Hershey fonts only support ASCII; strip Vietnamese diacritics cleanly for snapshots."""
    replaced = value.replace("Đ", "D").replace("đ", "d")
    norm = unicodedata.normalize("NFKD", replaced)
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).encode("ascii", "ignore").decode("ascii").strip()


def _hex_to_bgr(color: str | None, default=(36, 191, 251)) -> tuple[int, int, int]:
    if not color or not color.startswith("#") or len(color) != 7:
        return default
    try:
        r = int(color[1:3], 16)
        g = int(color[3:5], 16)
        b = int(color[5:7], 16)
        return (b, g, r)
    except ValueError:
        return default


def _draw_track(annotated, track, timestamp: float | None = None):
    pose = track.display_pose or track.pose
    ident = getattr(track, "identity", None)
    prefix = f"{_ascii_label(ident.name) or f'#{track.number}'}" if ident is not None else f"#{track.number}"
    thickness = 3 if (ident is not None and ident.role == "monitored") else 2
    if track.detector.latched:
        color, tag = (60, 60, 245), f"{prefix} FALL"
        thickness = 3
    elif track.immobility.latched:
        secs = round(track.immobility.elapsed(timestamp)) if timestamp is not None else 0
        color, tag = (230, 110, 235), f"{prefix} STILL {secs}s"
        thickness = 3
    elif track.detector.pending is not None:
        color, tag = (20, 180, 245), f"{prefix} ..."
    else:
        act = ACTIVITY_TAGS.get(track.current_activity or "", "")
        if ident is not None and ident.role == "monitored":
            color = _hex_to_bgr(ident.color)
        elif ident is not None:
            color = (245, 175, 96)
        else:
            color = (110, 225, 110)
        tag = f"{prefix} {act}".strip()

    if len(pose.joints) >= 17:
        for i, j in COCO_SKELETON:
            x1, y1, s1 = pose.joints[i]
            x2, y2, s2 = pose.joints[j]
            if s1 >= JOINT_SCORE and s2 >= JOINT_SCORE:
                cv2.line(annotated, (round(x1), round(y1)), (round(x2), round(y2)), color, 2, cv2.LINE_AA)
        for x, y, s in pose.joints:
            if s >= JOINT_SCORE:
                cv2.circle(annotated, (round(x), round(y)), 4, color, -1, cv2.LINE_AA)
    else:
        a, b = (tuple(map(round, point)) for point in (pose.shoulder, pose.hip))
        cv2.line(annotated, a, b, color, 4)
        for point in (a, b):
            cv2.circle(annotated, point, 7, color, -1)

    if pose.box:
        x1, y1, x2, y2 = map(round, pose.box)
        cv2.putText(annotated, tag, (x1, max(25, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.80, color, 2, cv2.LINE_AA)
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, thickness)


def _compose_evidence(main_annotated, ring, now_t: float):
    """Compose a 960px annotated main frame plus 2 pre-event thumbnails (Before / During) when buffered."""
    mh, mw = main_annotated.shape[:2]
    if mw > 960:
        main_img = cv2.resize(main_annotated, (960, max(2, round(mh * 960 / mw))), interpolation=cv2.INTER_AREA)
    else:
        main_img = main_annotated
    if len(ring) < 2:
        return main_img

    # Select a frame ~2.5-4.0s before alert ("TRUOC") and a frame ~0.8-1.8s before alert ("LUC NGA").
    before_item = min(ring, key=lambda item: abs((now_t - item[0]) - 3.0))
    during_item = min(ring, key=lambda item: abs((now_t - item[0]) - 1.0))
    if (now_t - before_item[0]) < 1.2:
        return main_img

    pw = main_img.shape[1] // 2
    ph = max(2, round(main_img.shape[0] * pw / main_img.shape[1]))
    strip_panels = []
    for label, (ts, small_frame) in (("TRUOC", before_item), ("TRONG", during_item)):
        panel = cv2.resize(small_frame, (pw, ph), interpolation=cv2.INTER_AREA)
        dt_s = max(0.0, now_t - ts)
        cv2.rectangle(panel, (0, 0), (155, 26), (15, 22, 24), -1)
        cv2.putText(
            panel, f"{label} (-{dt_s:.1f}s)", (8, 19),
            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (190, 245, 225), 1, cv2.LINE_AA,
        )
        strip_panels.append(panel)
    strip = np.hstack(strip_panels)
    if strip.shape[1] != main_img.shape[1]:
        strip = cv2.resize(strip, (main_img.shape[1], ph))
    return np.vstack([main_img, strip])


def _serialize_meta(
    tracks,
    zones: CameraZones,
    fw: int,
    fh: int,
    ai_fps: float,
    idle: bool,
    timestamp: float,
    has_monitored: bool = False,
    alarm_status: dict | None = None,
):
    out_tracks = []
    for tr in tracks:
        if not (tr.visible or tr.onset is not None):
            continue
        p = tr.display_pose or tr.pose
        if tr.detector.latched:
            state = "fall"
        elif tr.immobility.latched:
            state = "still"
        elif tr.detector.pending is not None:
            state = "pending"
        else:
            state = "ok"
        ident = getattr(tr, "identity", None)
        item = {
            "id": tr.number,
            "state": state,
            "activity": tr.current_activity or "",
            "still_s": round(tr.immobility.elapsed(timestamp)) if tr.immobility.latched else 0,
            "box": [round(v, 1) for v in p.box] if p.box else None,
            "joints": [[round(x, 1), round(y, 1), round(s, 2)] for x, y, s in p.joints] if len(p.joints) >= 17 else [],
        }
        if ident is not None:
            item.update({
                "subject_id": str(ident.subject_id),
                "subject_name": ident.name,
                "subject_role": ident.role,
                "subject_color": ident.color,
                "id_source": ident.source,
                "id_conf": round(float(ident.confidence), 2),
            })
        out_tracks.append(item)
    return {
        "w": fw,
        "h": fh,
        "ai_fps": round(ai_fps, 1),
        "idle": idle,
        "has_monitored": has_monitored,
        "alarm": alarm_status,
        "zones": [{"name": z.name, "kind": z.kind, "points": z.points} for z in zones.zones],
        "tracks": out_tracks,
    }


def _process_pending_samples(conn, face_engine) -> bool:
    """Compute embeddings for any face sample images uploaded through the pure-Python API."""
    rows = conn.execute(text("""
        SELECT sample_id, subject_id, image_jpg
        FROM subject_face_samples
        WHERE embedding IS NULL AND image_jpg IS NOT NULL
        ORDER BY created_at ASC
        LIMIT 4
    """)).mappings().all()
    if not rows:
        return False
    import json as _json
    updated = False
    for r in rows:
        res = face_engine.extract_from_jpeg(bytes(r["image_jpg"]))
        if res is None:
            # Mark unusable image as empty JSON array so we don't spin forever retrying it.
            conn.execute(
                text("UPDATE subject_face_samples SET embedding = '[]'::jsonb, quality_score = 0 WHERE sample_id = :id"),
                {"id": r["sample_id"]},
            )
            continue
        conn.execute(text("""
            UPDATE subject_face_samples
            SET embedding = CAST(:emb AS jsonb),
                image_jpg = :jpg,
                quality_score = :score
            WHERE sample_id = :id
        """), {
            "id": r["sample_id"],
            "emb": _json.dumps(res.embedding),
            "jpg": res.face_jpg,
            "score": res.score,
        })
        conn.execute(text("""
            UPDATE subjects
            SET avatar_jpg = COALESCE(avatar_jpg, :jpg), updated_at = now()
            WHERE subject_id = :sid
        """), {"sid": r["subject_id"], "jpg": res.face_jpg})
        updated = True
    return updated


def _update_identities(
    tracks,
    frame,
    raw_frame,
    t: float,
    captured,
    matcher: SubjectMatcher,
    face_engine,
    primary_subject_id: UUID | None,
    single_resident_fallback: bool,
) -> list[tuple[UUID, list[float]]]:
    """Rate-limited two-tier identification: 2K face recognition + fast daily body Re-ID."""
    if not matcher.has_subjects:
        for tr in tracks:
            tr.identity = None
        return []

    fh, fw = frame.shape[:2]
    hi_frame = raw_frame if raw_frame is not None else frame
    body_updates: list[tuple[UUID, list[float]]] = []
    visible_tracks = [tr for tr in tracks if tr.visible]

    # Prioritize unidentified tracks first, then body/gps-locked tracks, then periodic face re-checks.
    def _face_due(tr) -> tuple[int, float] | None:
        ident = tr.identity
        if ident is None:
            if (t - tr.last_face_probe_t) >= 0.45:
                return (0, tr.last_face_probe_t)
            return None
        if ident.source not in ("face", "pin"):
            if (t - tr.last_face_probe_t) >= 1.5:
                return (1, tr.last_face_probe_t)
            return None
        if (t - tr.last_face_probe_t) >= 7.0:
            return (2, tr.last_face_probe_t)
        return None

    face_candidates = []
    for tr in visible_tracks:
        prio = _face_due(tr)
        if prio is not None:
            face_candidates.append((prio, tr))
    face_candidates.sort(key=lambda item: item[0])

    if face_engine is not None and face_candidates:
        rh, rw = hi_frame.shape[:2]
        head_centers: dict[int, tuple[float, float]] = {}
        for tr in visible_tracks:
            anc = head_anchor_in_raw(tr.pose, fw, fh, rw, rh)
            if anc is not None:
                head_centers[tr.number] = (anc[0], anc[1])

        # Probe up to 5 tracks per AI frame (~2 ms/crop on 2K) so multiple enrolled subjects lock simultaneously.
        for _, tr in face_candidates[:5]:
            tr.last_face_probe_t = t
            others = [pt for num, pt in head_centers.items() if num != tr.number]
            sample = face_engine.extract_from_head_roi(
                hi_frame, tr.pose, fw, fh, other_head_centers=others or None
            )
            if sample is None:
                continue
            matched = matcher.observe_face(tr.number, t, sample.embedding, now=captured)
            if matched is None:
                continue
            # Do not let a weak/borderline match hijack a subject already held by another visible face/pin track.
            holder = next(
                (
                    other for other in visible_tracks
                    if other is not tr
                    and other.identity is not None
                    and other.identity.subject_id == matched.subject_id
                    and other.identity.source in ("face", "pin")
                ),
                None,
            )
            if holder is not None:
                if holder.identity.source == "pin":
                    continue
                if matched.confidence < max(0.44, holder.identity.confidence + 0.04):
                    continue
            if tr.identity is not None and tr.identity.subject_id == matched.subject_id and tr.identity.source in ("face", "pin"):
                # Self-confirmation keeps strong peak confidence rather than decaying on angled re-checks.
                matched = TrackIdentity(
                    subject_id=matched.subject_id,
                    name=matched.name,
                    role=matched.role,
                    color=matched.color,
                    source=tr.identity.source,
                    confidence=round(max(float(tr.identity.confidence) * 0.96, float(matched.confidence)), 3),
                    locked_at=tr.identity.locked_at,
                    face_verified_at=t,
                )
            tr.identity = matched
            if matched.confidence >= 0.36 and (t - tr.last_body_anchor_t) >= 6.0:
                body_vec = extract_body_descriptor(frame, tr.pose)
                if body_vec is not None:
                    prof = matcher.profiles.get(matched.subject_id)
                    if prof is not None and prof.has_fresh_body(now=captured) and prof.daily_body is not None:
                        blended = _l2_normalize(0.70 * prof.daily_body + 0.30 * body_vec)
                    else:
                        blended = body_vec
                    if prof is not None:
                        prof.daily_body = blended
                        prof.daily_body_updated_at = captured
                    tr.last_body_anchor_t = t
                    body_updates.append((matched.subject_id, blended.tolist()))

    # Color-histogram body matching is opt-in only; face lock + live track persistence avoids
    # cross-camera false highlights when multiple people wear similar dark clothes at desks.
    if os.environ.get("ENABLE_BODY_COLOR_REID", "0") == "1":
        for tr in visible_tracks:
            if tr.identity is not None and tr.identity.source in ("face", "pin"):
                continue
            if (t - tr.last_body_probe_t) < 1.2:
                continue
            tr.last_body_probe_t = t
            body_vec = extract_body_descriptor(frame, tr.pose)
            body_match = matcher.observe_body(t, body_vec, now=captured)
            if body_match is not None:
                tr.identity = body_match

    # GPS/Wi-Fi context fusion (Module 02 -> Module 01): blocks away subjects & assists sole arrival.
    matcher.apply_presence_context(
        tracks,
        t,
        now=captured,
        single_resident_fallback=single_resident_fallback,
    )

    # Optional single-resident bedroom fallback (e.g. night IR when only one person is present).
    if single_resident_fallback and primary_subject_id is not None and len(visible_tracks) == 1:
        sole = visible_tracks[0]
        prof = matcher.profiles.get(primary_subject_id)
        if sole.identity is None and prof is not None and not prof.is_confirmed_away(captured) and (t - sole.first_seen) >= 2.0:
            sole.identity = TrackIdentity(
                subject_id=prof.subject_id,
                name=prof.name,
                role=prof.role,
                color=prof.color,
                source="fallback",
                confidence=0.50,
                locked_at=t,
                face_verified_at=None,
            )

    matcher.resolve_conflicts(tracks)
    matcher.prune_votes({tr.number for tr in tracks})
    return body_updates


def _motion_ratio(prev_gray, frame) -> tuple[float, np.ndarray]:
    """Sub-millisecond 160x90 frame difference ratio used to throttle idle empty rooms."""
    small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    if prev_gray is None or prev_gray.shape != gray.shape:
        return 1.0, gray
    diff = cv2.absdiff(prev_gray, gray)
    ratio = float(np.count_nonzero(diff > 18)) / diff.size
    return ratio, gray


_FACE_ENGINE = None
_ALARM_LOCKS: dict[str, Lock] = {}
_ALARM_LOCKS_GUARD = Lock()


def _alarm_lock_for(camera_id: str) -> Lock:
    with _ALARM_LOCKS_GUARD:
        lock = _ALARM_LOCKS.get(camera_id)
        if lock is None:
            lock = Lock()
            _ALARM_LOCKS[camera_id] = lock
        return lock


def _warmup_device_capabilities(camera_id: str, source_ref: str | None) -> None:
    """Pre-warm ISAPI/ONVIF capabilities on stream open so the first fall fires without discovery delay."""
    if not source_ref:
        return

    def _run():
        try:
            caps = asyncio.run(control_manager.get_capabilities(camera_id, source_ref))
            log.info(
                "Hardware control ready camera=%s protocol=%s reachable=%s strobe=%s siren=%s",
                camera_id, caps.protocol, caps.reachable, caps.supports_strobe_light, caps.supports_siren,
            )
        except Exception:
            log.exception("Hardware capability warmup failed camera=%s", camera_id)

    Thread(target=_run, daemon=True, name=f"cap-warmup-{camera_id}").start()


def _execute_alarm_decision(camera_id: str, source_ref: str | None, decision: AlarmDecision) -> None:
    """Execute start / renew / stop on the camera hardware strictly in order without blocking AI."""
    if decision.action == "none":
        return

    def _run():
        async def _fire():
            try:
                if decision.action == "stop":
                    res = await control_manager.trigger_panic(camera_id, source_ref, action="stop")
                    log.info(
                        "FALL alarm stopped camera=%s reason=%s result=%s",
                        camera_id, decision.reason, res.get("ok"),
                    )
                elif decision.action in {"start", "renew"}:
                    res = await control_manager.trigger_panic(
                        camera_id,
                        source_ref,
                        action="start",
                        duration_s=15,
                        audio_id=None,
                        volume=None,
                        repeat=None,
                        allow_strobe=decision.allow_strobe,
                        allow_siren=decision.allow_siren,
                    )
                    log.info(
                        "FALL alarm %s camera=%s strobe=%s siren=%s fired_strobe=%s fired_siren=%s reason=%s",
                        decision.action,
                        camera_id,
                        decision.allow_strobe,
                        decision.allow_siren,
                        "strobe" in res,
                        "siren" in res,
                        decision.reason,
                    )
            except DeviceControlError as exc:
                log.warning("FALL alarm %s failed camera=%s: %s (%s)", decision.action, camera_id, exc.code, exc.detail)
            except Exception:
                log.exception("FALL alarm %s unexpected error camera=%s", decision.action, camera_id)

        with _alarm_lock_for(camera_id):
            asyncio.run(_fire())

    Thread(target=_run, daemon=True, name=f"fall-alarm-{camera_id}").start()


def _load_face_engine():
    global _FACE_ENGINE
    if _FACE_ENGINE is None:
        from ancare.inference.face_id import FaceEngine
        _FACE_ENGINE = FaceEngine()
    return _FACE_ENGINE


def process(conn, camera, estimator, stop_event: Event | None = None, face_engine=None):
    """One stream/config revision. Changes to registration retire the current reader."""
    camera_id, ref, version = camera[0], camera[1], camera[2]
    raw_zones = camera[3] if len(camera) > 3 else ()
    immobility_s = camera[4] if len(camera) > 4 and camera[4] else 30
    primary_subject_id = camera[5] if len(camera) > 5 else None
    single_resident_fallback = bool(camera[6]) if len(camera) > 6 else False
    keys = dict(id=camera_id, v=version)
    source_uri = os.environ.get(ref or "", "")
    zones = CameraZones.from_dicts(raw_zones)
    log.info(
        "Opening camera=%s ref=%s target=%s zones=%d immobility=%ss",
        camera_id, ref, redact_source(source_uri), len(zones.zones), immobility_s,
    )
    source = open_source(source_uri, camera_id)
    active_interval = (1.0 / _env_float("AI_TARGET_FPS", 8.0, minimum=1.0)) if source.is_live else 0.20
    idle_interval = 0.65
    legacy_ai_jpeg = os.environ.get("AI_JPEG_PREVIEW", "0") == "1"
    matcher = SubjectMatcher()
    subjects_sync_due = 0.0
    last_pin_ts = 0.0
    pin_file = Path(os.environ["PREVIEW_DIR"]) / f"{camera_id}-pin.json" if os.environ.get("PREVIEW_DIR") else None
    alarm_coord = FallAlarmCoordinator(
        recovery_stand_s=_env_float("FALL_RECOVERY_STAND_S", 5.0, minimum=1.0),
        renew_interval_s=_env_float("FALL_ALARM_RENEW_S", 14.0, minimum=5.0),
        max_duration_s=_env_float("FALL_ALARM_MAX_S", 300.0, minimum=15.0),
    )
    cached_hw_locks = normalize_locks(None)
    locks_sync_due = 0.0
    if source.is_live:
        _warmup_device_capabilities(camera_id, ref)
    try:
        tracker = PersonTracker(immobility_seconds=immobility_s)
        logged_lying: set[int] = set()
        ring: deque[tuple[float, np.ndarray]] = deque(maxlen=16)
        last_ring_t = -999.0
        prev_gray = None
        idle_streak = 0
        ai_times: deque[float] = deque(maxlen=12)
        due = 0.0
        while not (stop_event is not None and stop_event.is_set()):
            if source.is_live:
                wait_s = due - time.monotonic()
                if wait_s > 0.005:
                    if stop_event is not None:
                        stop_event.wait(wait_s)
                        if stop_event.is_set():
                            return "offline"
                    else:
                        time.sleep(wait_s)
            packet = source.read(stop_event=stop_event)
            if packet is None:
                return "offline" if (stop_event is not None and stop_event.is_set()) else "finished"
            t = packet.timestamp_s
            if not source.is_live and t + 1e-8 < due:
                continue

            frame = packet.frame
            fh, fw = frame.shape[:2]
            captured = packet.captured_at

            # Refresh active subjects every 3s (or immediately when user pins a live track in UI).
            now_mono = time.monotonic()
            pending_pin = None
            if pin_file is not None:
                try:
                    st_pin = pin_file.stat()
                    if st_pin.st_mtime > last_pin_ts:
                        pin_data = json.loads(pin_file.read_text(encoding="utf-8"))
                        if time.time() - float(pin_data.get("ts") or 0) <= 15.0:
                            pending_pin = pin_data
                            subjects_sync_due = 0.0
                        last_pin_ts = st_pin.st_mtime
                except (FileNotFoundError, OSError, ValueError):
                    pass
            if now_mono >= subjects_sync_due:
                subjects_sync_due = now_mono + 1.5
                try:
                    with conn.begin():
                        subject_rows = load_active_subjects(conn)
                        if subject_rows and face_engine is None:
                            face_engine = _load_face_engine()
                        if face_engine is not None and _process_pending_samples(conn, face_engine):
                            subject_rows = load_active_subjects(conn)
                    matcher.load_profiles(subject_rows)
                except Exception:
                    log.exception("Failed syncing active subjects for camera=%s", camera_id)

            # Motion gating on live streams: save CPU when room is completely static & empty.
            is_idle = False
            if source.is_live:
                m_ratio, prev_gray = _motion_ratio(prev_gray, frame)
                if not tracker.tracks and m_ratio < 0.004:
                    idle_streak += 1
                    is_idle = idle_streak >= 6
                else:
                    idle_streak = 0
                due = t + (idle_interval if is_idle else active_interval)
                if t - last_ring_t >= 0.50:
                    thumb = cv2.resize(frame, (480, max(2, round(fh * 480 / max(fw, 1)))), interpolation=cv2.INTER_AREA)
                    ring.append((t, thumb))
                    last_ring_t = t
            else:
                due = t + active_interval

            if hasattr(estimator, "predict_many"):
                try:
                    poses = estimator.predict_many(
                        frame, tracker.recent_poses, reusable_poses=tracker.reusable_seated_poses
                    )
                except TypeError:
                    poses = estimator.predict_many(frame, tracker.recent_poses)
            else:
                poses = estimator.estimate(frame)
            poses = [p for p in poses if not zones.is_ignored(p, fw, fh)]
            rest_flags = [zones.in_rest_zone(p, fw, fh) for p in poses]
            tracks = tracker.update(t, poses, rest_flags=rest_flags, captured_at=captured)
            if tracks:
                idle_streak = 0
                is_idle = False

            if pending_pin is not None:
                try:
                    matcher.apply_pin(
                        tracks,
                        UUID(pending_pin["subject_id"]),
                        pending_pin.get("track_id"),
                        pending_pin.get("box"),
                        t,
                    )
                except (KeyError, ValueError):
                    pass

            body_updates = _update_identities(
                tracks,
                frame,
                packet.raw_frame,
                t,
                captured,
                matcher,
                face_engine,
                primary_subject_id,
                single_resident_fallback,
            )

            now_wall = time.monotonic()
            ai_times.append(now_wall)
            ai_fps = (len(ai_times) - 1) / max(ai_times[-1] - ai_times[0], 1e-3) if len(ai_times) >= 2 else 0.0

            emitted_ids = []
            incident_track_id: int | None = None
            segments = tracker.drain_segments()
            track_subjects = {tr.number: tr.identity.subject_id for tr in tracks if tr.identity is not None}
            with conn.begin():
                changed = conn.execute(text("""
                    UPDATE cameras SET status='online',last_frame_at=clock_timestamp(),last_error=NULL
                    WHERE camera_id=:id AND version=:v AND enabled AND device_mode='stream_pull'
                """), keys)
                if changed.rowcount == 0:
                    return "offline"
                for sid, emb in body_updates:
                    update_subject_daily_body(conn, sid, emb)
                start_marker = getattr(source, "start", "")
                for track in tracks:
                    ident = track.identity
                    subj_id = ident.subject_id if ident is not None else None
                    subj_name = ident.name if ident is not None else None
                    if track.onset is not None:
                        occurred = captured - timedelta(seconds=t - track.onset)
                        event_id = None if source.is_live else uuid5(
                            NAMESPACE_URL, f"{camera_id}/{version}/{start_marker}/{track.onset}/{track.number}"
                        )
                        saved_id = save_event(
                            conn, camera_id, "fall.suspected", occurred, estimator.version,
                            event_id=event_id, subject_id=subj_id, subject_name=subj_name,
                        )
                        emitted_ids.append(saved_id)
                        incident_track_id = track.number
                        log.info(
                            "FALL emitted camera=%s track=#%d subject=%s event_id=%s",
                            camera_id, track.number, subj_name or "-", saved_id,
                        )
                    if track.immobility_onset is not None:
                        occurred = captured - timedelta(seconds=t - track.immobility_onset)
                        event_id = None if source.is_live else uuid5(
                            NAMESPACE_URL, f"{camera_id}/{version}/{start_marker}/imm/{track.immobility_onset}/{track.number}"
                        )
                        saved_id = save_event(
                            conn, camera_id, "immobility.detected", occurred, estimator.version,
                            event_id=event_id, subject_id=subj_id, subject_name=subj_name,
                        )
                        emitted_ids.append(saved_id)
                        if incident_track_id is None:
                            incident_track_id = track.number
                        log.info(
                            "IMMOBILITY emitted camera=%s track=#%d subject=%s event_id=%s",
                            camera_id, track.number, subj_name or "-", saved_id,
                        )
                    if (
                        track.current_activity == "lying"
                        and not track.detector.latched
                        and track.detector.pending is None
                        and track.number not in logged_lying
                    ):
                        if len(logged_lying) > 256:
                            logged_lying.clear()
                        logged_lying.add(track.number)
                        p = track.pose
                        dx = abs(p.hip[0] - p.shoulder[0])
                        dy = p.hip[1] - p.shoulder[1]
                        log.info(
                            "LYING (no fall pending) camera=%s track=#%d box=%.0fx%.0f dx=%.0f dy=%.0f has_stand=%s has_sit=%s",
                            camera_id, track.number, p.width, p.height, dx, dy,
                            bool(track.detector.upright_history), track.detector.sit_anchor is not None,
                        )
                    elif track.detector.pending is not None and track.detector.pending_frames == 1:
                        log.info(
                            "FALL pending camera=%s track=#%d kind=%s hold=%.2fs",
                            camera_id, track.number, track.detector.pending_kind, track.detector.pending_hold,
                        )
                for track_num, seg in segments:
                    if seg.started_at is not None and seg.ended_at is not None:
                        upsert_activity_segment(
                            conn, seg.segment_id, camera_id, track_num, seg.activity,
                            seg.in_rest_zone, seg.started_at, seg.ended_at,
                            seg.transition_from, estimator.version,
                            subject_id=seg.subject_id or track_subjects.get(track_num),
                        )
                need_lock_refresh = source.is_live and (
                    incident_track_id is not None
                    or (alarm_coord.active and now_wall >= locks_sync_due)
                )
                if need_lock_refresh:
                    lrow = conn.execute(
                        text("SELECT hardware_locks FROM cameras WHERE camera_id=:id"),
                        {"id": camera_id},
                    ).first()
                    cached_hw_locks = normalize_locks(lrow[0] if lrow is not None else None)
                    locks_sync_due = now_wall + 2.0

            if source.is_live:
                try:
                    if incident_track_id is not None:
                        inc_tr = next((tr for tr in tracks if tr.number == incident_track_id), None)
                        inc_dec = alarm_coord.on_incident(
                            incident_track_id,
                            t,
                            cached_hw_locks,
                            center=inc_tr.pose.center if inc_tr is not None else None,
                            size=max(inc_tr.pose.width, inc_tr.pose.height) if inc_tr is not None else 0.0,
                        )
                        if inc_dec.action != "none":
                            _execute_alarm_decision(camera_id, ref, inc_dec)
                    if alarm_coord.active:
                        snaps = [
                            TrackSnapshot(
                                track_id=tr.number,
                                visible=bool(tr.visible),
                                activity=tr.current_activity,
                                in_rest_zone=bool(getattr(tr, "in_rest_zone", False)),
                                fall_latched=bool(tr.detector.latched),
                                immobility_latched=bool(tr.immobility.latched),
                                center=tr.pose.center,
                                size=max(tr.pose.width, tr.pose.height),
                            )
                            for tr in tracks
                        ]
                        step_dec = alarm_coord.step(
                            snaps,
                            t,
                            cached_hw_locks,
                            manual_cancel_ts=read_alarm_cancel_ts(camera_id),
                        )
                        if step_dec.action != "none":
                            _execute_alarm_decision(camera_id, ref, step_dec)
                except Exception:
                    log.exception("Fall alarm step error camera=%s", camera_id)

            # Publish lightweight ~2KB overlay JSON to tmpfs (no OpenCV drawing or second JPEG encode!).
            if source.is_live and os.environ.get("PREVIEW_DIR"):
                has_monitored = any(p.role == "monitored" for p in matcher.profiles.values())
                publish_meta(
                    camera_id,
                    _serialize_meta(
                        tracks, zones, fw, fh, ai_fps, is_idle, t,
                        has_monitored=has_monitored,
                        alarm_status=alarm_coord.status_dict(t),
                    ),
                )

            want_snapshot = bool(emitted_ids) and bool(os.environ.get("SNAPSHOT_DIR"))
            want_legacy_ai = legacy_ai_jpeg and source.is_live and bool(os.environ.get("PREVIEW_DIR"))
            if want_snapshot or want_legacy_ai:
                annotated = frame.copy()
                _draw_zones(annotated, zones)
                for track in tracks:
                    if track.visible or track.onset is not None:
                        _draw_track(annotated, track, t)
                if want_legacy_ai:
                    publish(camera_id, "ai", annotated)
                if want_snapshot:
                    evidence = _compose_evidence(annotated, ring, t)
                    for saved_id in emitted_ids:
                        save_snapshot(saved_id, evidence)
        return "offline"
    finally:
        try:
            final_segments = tracker.flush_all()
            if final_segments:
                with conn.begin():
                    for track_num, seg in final_segments:
                        if seg.started_at is not None and seg.ended_at is not None:
                            upsert_activity_segment(
                                conn, seg.segment_id, camera_id, track_num, seg.activity,
                                seg.in_rest_zone, seg.started_at, seg.ended_at,
                                seg.transition_from, estimator.version,
                                subject_id=seg.subject_id,
                            )
        except Exception:
            log.exception("Failed flushing final activity segments for camera=%s", camera_id)
        if source.is_live and alarm_coord.active and stop_event is not None and stop_event.is_set():
            _execute_alarm_decision(camera_id, ref, AlarmDecision(action="stop", reason="worker_shutdown"))
        source.close()


def _load_estimator():
    if os.environ.get("POSE_MODEL") == "rtmpose-s":
        from ancare.inference.rtmpose import RTMPoseEstimator
        return RTMPoseEstimator()
    from ancare.inference.pose import PoseEstimator
    return PoseEstimator()


def main():
    camera_id = os.environ["CAMERA_ID"]
    stop_event = Event()

    def _handle_stop(signum, _frame):
        log.info("Shutdown signal %s received for camera=%s", signum, camera_id)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    estimator = None
    face_engine = None
    failures = 0
    with engine.connect() as conn:
        with conn.begin():
            owned = conn.execute(text("SELECT pg_try_advisory_lock(3801,hashtext(:id))"),
                                 {"id": camera_id}).scalar_one()
        if not owned:
            raise RuntimeError("Camera already assigned to another worker")
        while not stop_event.is_set():
            with conn.begin():
                row = conn.execute(text("""
                    SELECT camera_id,source_ref,version,zones,immobility_seconds,
                           primary_subject_id,single_resident_fallback
                    FROM cameras
                    WHERE camera_id=:id AND enabled AND device_mode='stream_pull' AND status<>'finished'
                """), {"id": camera_id}).first()
            if row is None:
                stop_event.wait(2.0)
                continue
            if estimator is None:
                estimator = _load_estimator()
            error = None
            attempt_started = time.monotonic()
            try:
                status = process(conn, row, estimator, stop_event=stop_event, face_engine=face_engine)
                failures = 0
            except (SourceError, KeyError, ValueError, cv2.error) as exc:
                status = "degraded"
                if (time.monotonic() - attempt_started) >= 10.0:
                    failures = 0
                failures += 1
                code = exc.code if isinstance(exc, SourceError) else str(exc)
                error = code if code in SAFE_ERRORS else "invalid_input"
                log.warning("Camera=%s degraded (%s), retry attempt=%d", camera_id, error, failures)
            with conn.begin():
                conn.execute(text("""
                    UPDATE cameras SET status=:status,last_error=:error
                    WHERE camera_id=:id AND version=:v
                """), dict(id=camera_id, v=row.version, status=status, error=error))
            if error and not stop_event.is_set():
                delay = 0.8 if failures == 1 else backoff_delay(failures)
                stop_event.wait(delay)
    log.info("Worker stopped cleanly for camera=%s", camera_id)


if __name__ == "__main__":
    main()
