import json
import os
from uuid import uuid4

from sqlalchemy import create_engine, text

engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
EVENT_FIELDS = "event_id, camera_id, event_type, occurred_at, detected_at, model_version, subject_id, subject_name"


def save_event(
    conn,
    camera_id,
    event_type,
    occurred_at,
    model_version,
    event_id=None,
    subject_id=None,
    subject_name=None,
):
    # Serialize sequence allocation through commit so cursor readers cannot skip a late commit.
    conn.execute(text("SELECT pg_advisory_xact_lock(19071226)"))
    event_id = event_id or uuid4()
    inserted = conn.execute(text("""
        INSERT INTO events(event_id,camera_id,event_type,occurred_at,detected_at,model_version,subject_id,subject_name)
        VALUES (:id,:camera,:kind,:ts,clock_timestamp(),:model,:subject_id,:subject_name) ON CONFLICT(event_id) DO NOTHING
    """), dict(
        id=event_id,
        camera=camera_id,
        kind=event_type,
        ts=occurred_at,
        model=model_version,
        subject_id=subject_id,
        subject_name=subject_name,
    ))
    if not inserted.rowcount:
        return event_id
    conn.execute(text("INSERT INTO webhook_deliveries(event_id) VALUES (:id)"), {"id": event_id})
    return event_id


def upsert_activity_segment(
    conn,
    segment_id,
    camera_id,
    track_number,
    activity,
    in_rest_zone,
    started_at,
    ended_at,
    transition_from,
    model_version,
    coalesce_gap_s: float = 3.0,
    subject_id=None,
):
    """Upsert an activity segment, coalescing adjacent same-activity fragments from brief occlusions."""
    duration_s = max(0.0, (ended_at - started_at).total_seconds())
    # If this segment_id is already stored, extend it in place and attach subject_id if newly identified.
    updated = conn.execute(text("""
        UPDATE activity_segments
        SET ended_at = GREATEST(ended_at, :ended),
            duration_s = ROUND(EXTRACT(EPOCH FROM (GREATEST(ended_at, :ended) - started_at))::numeric, 3)::double precision,
            subject_id = COALESCE(:subject_id, subject_id)
        WHERE segment_id = :id
    """), dict(id=segment_id, ended=ended_at, subject_id=subject_id))
    if updated.rowcount:
        return

    # Otherwise check if the immediately preceding segment for this (camera, track) has the
    # same (activity, in_rest_zone, compatible subject) and ended within coalesce_gap_s.
    if coalesce_gap_s > 0:
        prev = conn.execute(text("""
            SELECT segment_id, started_at, ended_at, activity, in_rest_zone, subject_id
            FROM activity_segments
            WHERE camera_id = :camera AND track_number = :track
            ORDER BY ended_at DESC
            LIMIT 1
        """), dict(camera=camera_id, track=track_number)).mappings().first()
        same_subject = (
            prev is not None
            and (
                prev["subject_id"] == subject_id
                or prev["subject_id"] is None
                or subject_id is None
            )
        )
        if (
            prev is not None
            and same_subject
            and prev["activity"] == activity
            and bool(prev["in_rest_zone"]) == bool(in_rest_zone)
            and -1.0 <= (started_at - prev["ended_at"]).total_seconds() <= coalesce_gap_s
        ):
            conn.execute(text("""
                UPDATE activity_segments
                SET ended_at = GREATEST(ended_at, :ended),
                    duration_s = ROUND(EXTRACT(EPOCH FROM (GREATEST(ended_at, :ended) - started_at))::numeric, 3)::double precision,
                    subject_id = COALESCE(:subject_id, subject_id)
                WHERE segment_id = :prev_id
            """), dict(prev_id=prev["segment_id"], ended=ended_at, subject_id=subject_id))
            return

    conn.execute(text("""
        INSERT INTO activity_segments(
            segment_id, camera_id, track_number, activity, in_rest_zone,
            started_at, ended_at, duration_s, transition_from, model_version, subject_id
        )
        VALUES (
            :id, :camera, :track, :activity, :rest,
            :started, :ended, :duration, :trans, :model, :subject_id
        )
        ON CONFLICT(segment_id) DO UPDATE SET
            ended_at = GREATEST(activity_segments.ended_at, excluded.ended_at),
            duration_s = GREATEST(activity_segments.duration_s, excluded.duration_s),
            subject_id = COALESCE(excluded.subject_id, activity_segments.subject_id)
    """), dict(
        id=segment_id,
        camera=camera_id,
        track=track_number,
        activity=activity,
        rest=bool(in_rest_zone),
        started=started_at,
        ended=ended_at,
        duration=round(duration_s, 3),
        trans=transition_from,
        model=model_version,
        subject_id=subject_id,
    ))


def load_active_subjects(conn):
    """Load active subjects with face embeddings, daily body embedding, and GPS/Wi-Fi presence context."""
    subjects = conn.execute(text("""
        SELECT subject_id, name, role, color, daily_body_embedding, daily_body_updated_at,
               presence_state, presence_source, presence_confidence, presence_updated_at, presence_expires_at
        FROM subjects
        WHERE active
        ORDER BY created_at ASC
    """)).mappings().all()
    if not subjects:
        return []
    samples = conn.execute(text("""
        SELECT subject_id, embedding
        FROM subject_face_samples
        WHERE embedding IS NOT NULL
        ORDER BY created_at DESC
    """)).mappings().all()
    by_subject = {}
    for row in samples:
        emb = row["embedding"]
        if isinstance(emb, list) and len(emb) >= 64:
            by_subject.setdefault(row["subject_id"], []).append(emb)
    out = []
    for s in subjects:
        out.append({
            "subject_id": s["subject_id"],
            "name": s["name"],
            "role": s["role"],
            "color": s["color"],
            "face_embeddings": by_subject.get(s["subject_id"], []),
            "daily_body_embedding": s["daily_body_embedding"],
            "daily_body_updated_at": s["daily_body_updated_at"],
            "presence_state": s["presence_state"],
            "presence_source": s["presence_source"],
            "presence_confidence": s["presence_confidence"],
            "presence_updated_at": s["presence_updated_at"],
            "presence_expires_at": s["presence_expires_at"],
        })
    return out


def update_subject_presence(
    conn,
    subject_id,
    state: str,
    source: str | None = None,
    confidence: float | None = None,
    ttl_seconds: int = 1800,
):
    """Persist GPS/Wi-Fi presence context pushed by Module 02 / Backend."""
    return conn.execute(text("""
        UPDATE subjects
        SET presence_state = :state,
            presence_source = :source,
            presence_confidence = :conf,
            presence_updated_at = now(),
            presence_expires_at = CASE
                WHEN :state = 'unknown' THEN NULL
                ELSE now() + make_interval(secs => :ttl)
            END,
            updated_at = now()
        WHERE subject_id = :id
    """), dict(id=subject_id, state=state, source=source, conf=confidence, ttl=ttl_seconds)).rowcount


def update_subject_daily_body(conn, subject_id, embedding: list[float]):
    """Persist today's appearance signature for cross-camera same-day Re-ID."""
    conn.execute(text("""
        UPDATE subjects
        SET daily_body_embedding = CAST(:emb AS jsonb),
            daily_body_updated_at = now(),
            updated_at = now()
        WHERE subject_id = :id
    """), {"id": subject_id, "emb": json.dumps([round(float(x), 5) for x in embedding])})
