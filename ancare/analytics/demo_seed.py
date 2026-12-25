"""Generate or remove a realistic 10-day elderly routine + drift demo dataset for testing and reporting."""
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import text

from ancare.storage.db import engine, upsert_activity_segment
from .drift import evaluate_and_persist_drifts
from .routine import load_subject_routine_window

DEMO_SUBJECT_NAME = "Ông Hùng (Demo 10 ngày)"
DEMO_MODEL_VERSION = "demo-seed-routine-v1"


def _add_block(conn, camera_id: str, subject_id: UUID, start_loc: datetime, duration_min: float,
               activity: str, in_rest: bool = False, transition_from: str | None = None):
    end_loc = start_loc + timedelta(minutes=duration_min)
    upsert_activity_segment(
        conn,
        uuid4(),
        camera_id,
        901,
        activity,
        in_rest,
        start_loc,
        end_loc,
        transition_from,
        DEMO_MODEL_VERSION,
        coalesce_gap_s=0.0,
        subject_id=subject_id,
    )


def seed_demo_routine(conn, tz_offset_minutes: int = 420, target_day: date | None = None) -> dict:
    """Create a 10-day demo subject (9 normal baseline days + 1 behavior-drift today) idempotently."""
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    today = target_day or datetime.now(tz).date()

    # Pick an existing camera (or register a virtual demo camera if DB is completely empty).
    cam_row = conn.execute(
        text("SELECT camera_id FROM cameras WHERE enabled ORDER BY camera_id LIMIT 1")
    ).first()
    if cam_row is None:
        camera_id = "demo-room-01"
        conn.execute(text("""
            INSERT INTO cameras(camera_id, source_ref, enabled, device_mode, protocol, vendor, display_name)
            VALUES (:id, 'CAM_SOURCE_DEMO', true, 'edge_push', 'edge_webhook', 'ancare-demo', 'Phòng khách (Demo)')
            ON CONFLICT(camera_id) DO NOTHING
        """), {"id": camera_id})
    else:
        camera_id = cam_row[0]

    # Replace any previous demo subject cleanly so re-running stays idempotent.
    old = conn.execute(text("SELECT subject_id FROM subjects WHERE name = :n"), {"n": DEMO_SUBJECT_NAME}).first()
    if old is not None:
        conn.execute(text("DELETE FROM activity_segments WHERE subject_id = :sid"), {"sid": old[0]})
        conn.execute(text("DELETE FROM subjects WHERE subject_id = :sid"), {"sid": old[0]})

    sid = uuid4()
    conn.execute(text("""
        INSERT INTO subjects(subject_id, name, role, color, active, presence_state, presence_source, presence_confidence, presence_updated_at)
        VALUES (:id, :name, 'monitored', '#fbbf24', true, 'at_home', 'gps+wifi', 0.92, now())
    """), {"id": sid, "name": DEMO_SUBJECT_NAME})

    # Days D-9 .. D-1: Healthy, consistent elderly daily routine.
    for offset in range(9, 0, -1):
        d = today - timedelta(days=offset)
        base = datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=tz)
        jitter = (offset % 3) * 5 - 5  # -5, 0, +5 min natural variation

        # Wake up ~06:25-06:35, morning stretch & walk, breakfast, mid-morning sit/walk cycles.
        _add_block(conn, camera_id, sid, base + timedelta(hours=6, minutes=30 + jitter), 18, "walking", False, "resting")
        _add_block(conn, camera_id, sid, base + timedelta(hours=6, minutes=50 + jitter), 22, "standing", False, "walking")
        _add_block(conn, camera_id, sid, base + timedelta(hours=7, minutes=15), 55, "sitting", False, "standing")

        # 5 morning/afternoon mobility bouts (realistic sit -> standing -> walking transitions).
        for idx, start_h in enumerate((8, 9, 10, 15, 16, 17, 19)):
            _add_block(conn, camera_id, sid, base + timedelta(hours=start_h, minutes=10), 8 + (idx % 3) * 2, "standing", False, "sitting")
            _add_block(conn, camera_id, sid, base + timedelta(hours=start_h, minutes=20), 6 + (idx % 2) * 3, "walking", False, "standing")
            _add_block(conn, camera_id, sid, base + timedelta(hours=start_h, minutes=30), 30, "sitting", False, "walking")

        # Midday nap in rest zone (12:30 - 14:00).
        _add_block(conn, camera_id, sid, base + timedelta(hours=12, minutes=30), 85, "resting", True, "sitting")
        _add_block(conn, camera_id, sid, base + timedelta(hours=14, minutes=0), 10, "standing", False, "resting")
        # Evening unwind before 21:15.
        _add_block(conn, camera_id, sid, base + timedelta(hours=20, minutes=15), 45, "sitting", False, "standing")
        _add_block(conn, camera_id, sid, base + timedelta(hours=21, minutes=5), 6, "walking", False, "sitting")

    # Day D (Today): Realistic drift — restless night at 02:00, woke late 08:20, sharp activity drop & high sedentary ratio.
    tbase = datetime(today.year, today.month, today.day, 0, 0, 0, tzinfo=tz)
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=2, minutes=10), 12, "walking", False, "resting")
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=2, minutes=25), 10, "standing", False, "walking")
    # Late morning wake (08:20 vs baseline 06:30 -> +110 min late).
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=8, minutes=20), 6, "standing", False, "resting")
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=8, minutes=28), 5, "walking", False, "standing")
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=8, minutes=35), 165, "sitting", False, "walking")
    # Long midday rest + prolonged sitting (very few sit-to-stand transitions).
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=11, minutes=30), 150, "resting", True, "sitting")
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=14, minutes=5), 6, "standing", False, "resting")
    _add_block(conn, camera_id, sid, tbase + timedelta(hours=14, minutes=12), 180, "sitting", False, "standing")

    prof, history, baseline = load_subject_routine_window(
        conn, sid, today, window_days=14, tz_offset_minutes=tz_offset_minutes, persist=True
    )
    drifts = evaluate_and_persist_drifts(
        conn, sid, DEMO_SUBJECT_NAME, prof, baseline, recent_days=history, emit_webhook=False
    )
    return {
        "subject_id": str(sid),
        "name": DEMO_SUBJECT_NAME,
        "day": today.isoformat(),
        "baseline_days": baseline.days_count,
        "drift_count": len(drifts),
    }


def clear_demo_routine(conn) -> bool:
    row = conn.execute(text("SELECT subject_id FROM subjects WHERE name = :n"), {"n": DEMO_SUBJECT_NAME}).first()
    if row is None:
        return False
    conn.execute(text("DELETE FROM activity_segments WHERE subject_id = :sid"), {"sid": row[0]})
    conn.execute(text("DELETE FROM subjects WHERE subject_id = :sid"), {"sid": row[0]})
    return True


if __name__ == "__main__":
    with engine.begin() as c:
        res = seed_demo_routine(c)
    print(res)
