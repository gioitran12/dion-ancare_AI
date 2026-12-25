"""Problem #4: Daily 24-hour routine profiling and robust personal baseline (Median/IQR)."""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import json
from statistics import median
from uuid import UUID

from sqlalchemy import text

ACTIVE_LABELS = frozenset({"standing", "walking", "bending"})
SIT_TO_STAND_PAIRS = frozenset({
    ("sitting", "standing"),
    ("sitting", "walking"),
    ("resting", "standing"),
    ("resting", "walking"),
    ("lying", "standing"),
})


def format_minute_of_day(minute: int | None) -> str | None:
    if minute is None:
        return None
    m = max(0, min(1439, int(round(minute))))
    return f"{m // 60:02d}:{m % 60:02d}"


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def _iqr(vals: list[float]) -> float:
    if len(vals) < 2:
        return 0.0
    s = sorted(vals)
    return max(0.0, _quantile(s, 0.75) - _quantile(s, 0.25))


@dataclass
class DailyProfile:
    subject_id: UUID
    day: date
    tz_offset_minutes: int = 420
    active_s: float = 0.0
    walking_s: float = 0.0
    standing_s: float = 0.0
    sitting_s: float = 0.0
    bending_s: float = 0.0
    resting_s: float = 0.0
    floor_lying_s: float = 0.0
    observed_s: float = 0.0
    first_active_minute: int | None = None
    last_active_minute: int | None = None
    sit_to_stand_count: int = 0
    fall_events: int = 0
    immobility_events: int = 0
    hourly_active_s: list[float] = field(default_factory=lambda: [0.0] * 24)
    hourly_sedentary_s: list[float] = field(default_factory=lambda: [0.0] * 24)
    primary_camera_id: str | None = None

    @property
    def sedentary_s(self) -> float:
        return self.sitting_s + self.resting_s + self.floor_lying_s

    @property
    def active_ratio(self) -> float:
        return self.active_s / self.observed_s if self.observed_s > 0 else 0.0

    @property
    def sedentary_ratio(self) -> float:
        return self.sedentary_s / self.observed_s if self.observed_s > 0 else 0.0

    @property
    def night_active_s(self) -> float:
        """Total upright/active duration between 00:00 and 05:00 local time."""
        return sum(self.hourly_active_s[:5]) if len(self.hourly_active_s) >= 5 else 0.0

    def to_dict(self) -> dict:
        return {
            "subject_id": str(self.subject_id),
            "day": self.day.isoformat(),
            "tz_offset_minutes": self.tz_offset_minutes,
            "active_s": round(self.active_s, 1),
            "walking_s": round(self.walking_s, 1),
            "standing_s": round(self.standing_s, 1),
            "sitting_s": round(self.sitting_s, 1),
            "bending_s": round(self.bending_s, 1),
            "resting_s": round(self.resting_s, 1),
            "floor_lying_s": round(self.floor_lying_s, 1),
            "sedentary_s": round(self.sedentary_s, 1),
            "observed_s": round(self.observed_s, 1),
            "active_ratio": round(self.active_ratio, 3),
            "sedentary_ratio": round(self.sedentary_ratio, 3),
            "night_active_s": round(self.night_active_s, 1),
            "first_active_minute": self.first_active_minute,
            "first_active_time": format_minute_of_day(self.first_active_minute),
            "last_active_minute": self.last_active_minute,
            "last_active_time": format_minute_of_day(self.last_active_minute),
            "sit_to_stand_count": self.sit_to_stand_count,
            "fall_events": self.fall_events,
            "immobility_events": self.immobility_events,
            "hourly_active_s": [round(v, 1) for v in self.hourly_active_s],
            "hourly_sedentary_s": [round(v, 1) for v in self.hourly_sedentary_s],
        }


@dataclass
class RoutineBaseline:
    days_count: int
    sufficient: bool
    median_observed_s: float = 0.0
    median_active_s: float = 0.0
    iqr_active_s: float = 0.0
    median_active_ratio: float = 0.0
    median_walking_s: float = 0.0
    median_sedentary_ratio: float = 0.0
    median_sit_to_stand: float = 0.0
    median_wake_minute: int | None = None
    iqr_wake_minute: float = 0.0
    median_last_active_minute: int | None = None
    median_night_active_s: float = 0.0
    hourly_typical_active_s: list[float] = field(default_factory=lambda: [0.0] * 24)
    peak_active_hours: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "days_count": self.days_count,
            "sufficient": self.sufficient,
            "median_observed_s": round(self.median_observed_s, 1),
            "median_active_s": round(self.median_active_s, 1),
            "iqr_active_s": round(self.iqr_active_s, 1),
            "median_active_ratio": round(self.median_active_ratio, 3),
            "median_walking_s": round(self.median_walking_s, 1),
            "median_sedentary_ratio": round(self.median_sedentary_ratio, 3),
            "median_sit_to_stand": round(self.median_sit_to_stand, 1),
            "median_wake_minute": self.median_wake_minute,
            "median_wake_time": format_minute_of_day(self.median_wake_minute),
            "iqr_wake_minute": round(self.iqr_wake_minute, 1),
            "median_last_active_minute": self.median_last_active_minute,
            "median_last_active_time": format_minute_of_day(self.median_last_active_minute),
            "median_night_active_s": round(self.median_night_active_s, 1),
            "hourly_typical_active_s": [round(v, 1) for v in self.hourly_typical_active_s],
            "peak_active_hours": self.peak_active_hours,
        }


def _accumulate_hourly(buckets: list[float], start_local: datetime, end_local: datetime) -> None:
    """Distribute a local-day clipped [start_local, end_local) span accurately across 0..23 hour buckets."""
    cur = start_local
    while cur < end_local:
        hr = cur.hour
        next_hr = cur.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        seg_end = min(end_local, next_hr)
        buckets[hr] += max(0.0, (seg_end - cur).total_seconds())
        cur = seg_end


def compute_daily_profile(
    conn,
    subject_id: UUID,
    day: date,
    tz_offset_minutes: int = 420,
    persist: bool = True,
) -> DailyProfile:
    """Aggregate all cameras' activity_segments + events for one subject on one local calendar day."""
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    day_start = datetime(day.year, day.month, day.day, 0, 0, 0, tzinfo=tz)
    day_end = day_start + timedelta(days=1)

    rows = conn.execute(text("""
        SELECT camera_id, activity, in_rest_zone, transition_from, started_at, ended_at
        FROM activity_segments
        WHERE subject_id = :sid AND ended_at > :start AND started_at < :end
        ORDER BY started_at ASC
    """), {"sid": subject_id, "start": day_start, "end": day_end}).mappings().all()

    ev_rows = conn.execute(text("""
        SELECT event_type, count(*) AS cnt
        FROM events
        WHERE subject_id = :sid AND occurred_at >= :start AND occurred_at < :end
          AND event_type IN ('fall.suspected', 'immobility.detected')
        GROUP BY event_type
    """), {"sid": subject_id, "start": day_start, "end": day_end}).mappings().all()

    walking_s = standing_s = sitting_s = bending_s = resting_s = floor_lying_s = 0.0
    hourly_active = [0.0] * 24
    hourly_sedentary = [0.0] * 24
    first_active_min: int | None = None
    last_active_min: int | None = None
    sit_to_stand = 0
    cam_dur: dict[str, float] = {}

    for r in rows:
        s_loc = max(r["started_at"].astimezone(tz), day_start)
        e_loc = min(r["ended_at"].astimezone(tz), day_end)
        dur = max(0.0, (e_loc - s_loc).total_seconds())
        if dur <= 0.0:
            continue
        cam = r["camera_id"]
        if cam:
            cam_dur[cam] = cam_dur.get(cam, 0.0) + dur
        act = r["activity"]
        in_rest = bool(r["in_rest_zone"])
        if act == "walking":
            walking_s += dur
            _accumulate_hourly(hourly_active, s_loc, e_loc)
        elif act == "standing":
            standing_s += dur
            _accumulate_hourly(hourly_active, s_loc, e_loc)
        elif act == "bending":
            bending_s += dur
            _accumulate_hourly(hourly_active, s_loc, e_loc)
        elif act == "sitting":
            sitting_s += dur
            _accumulate_hourly(hourly_sedentary, s_loc, e_loc)
        elif act == "resting" or (act == "lying" and in_rest):
            resting_s += dur
            _accumulate_hourly(hourly_sedentary, s_loc, e_loc)
        elif act == "lying":
            floor_lying_s += dur
            _accumulate_hourly(hourly_sedentary, s_loc, e_loc)

        # Wake / morning routine start: first sustained (>= 8s) upright activity between 04:00 and 14:00.
        if act in ACTIVE_LABELS and dur >= 8.0:
            start_min = s_loc.hour * 60 + s_loc.minute
            end_min = min(1439, int((e_loc - day_start).total_seconds() // 60))
            if 240 <= start_min <= 840:
                if first_active_min is None or start_min < first_active_min:
                    first_active_min = start_min
            if last_active_min is None or end_min > last_active_min:
                last_active_min = end_min

        trans = r["transition_from"]
        if trans and day_start <= r["started_at"].astimezone(tz) < day_end:
            if (trans, act) in SIT_TO_STAND_PAIRS:
                sit_to_stand += 1

    active_s = walking_s + standing_s + bending_s
    observed_s = active_s + sitting_s + resting_s + floor_lying_s
    ev_counts = {r["event_type"]: int(r["cnt"]) for r in ev_rows}
    primary_cam = max(cam_dur, key=cam_dur.get) if cam_dur else None

    profile = DailyProfile(
        subject_id=subject_id,
        day=day,
        tz_offset_minutes=tz_offset_minutes,
        active_s=round(active_s, 1),
        walking_s=round(walking_s, 1),
        standing_s=round(standing_s, 1),
        sitting_s=round(sitting_s, 1),
        bending_s=round(bending_s, 1),
        resting_s=round(resting_s, 1),
        floor_lying_s=round(floor_lying_s, 1),
        observed_s=round(observed_s, 1),
        first_active_minute=first_active_min,
        last_active_minute=last_active_min,
        sit_to_stand_count=sit_to_stand,
        fall_events=ev_counts.get("fall.suspected", 0),
        immobility_events=ev_counts.get("immobility.detected", 0),
        hourly_active_s=[round(v, 1) for v in hourly_active],
        hourly_sedentary_s=[round(v, 1) for v in hourly_sedentary],
        primary_camera_id=primary_cam,
    )

    if persist:
        conn.execute(text("""
            INSERT INTO subject_daily_profiles(
                subject_id, day, tz_offset_minutes, active_s, walking_s, standing_s,
                sitting_s, bending_s, resting_s, floor_lying_s, observed_s,
                first_active_minute, last_active_minute, sit_to_stand_count,
                fall_events, immobility_events, hourly_active_s, hourly_sedentary_s, computed_at
            )
            VALUES (
                :sid, :day, :tz, :active_s, :walking_s, :standing_s,
                :sitting_s, :bending_s, :resting_s, :floor_lying_s, :observed_s,
                :first_min, :last_min, :sts,
                :falls, :imms, CAST(:h_act AS jsonb), CAST(:h_sed AS jsonb), now()
            )
            ON CONFLICT(subject_id, day) DO UPDATE SET
                tz_offset_minutes = excluded.tz_offset_minutes,
                active_s = excluded.active_s,
                walking_s = excluded.walking_s,
                standing_s = excluded.standing_s,
                sitting_s = excluded.sitting_s,
                bending_s = excluded.bending_s,
                resting_s = excluded.resting_s,
                floor_lying_s = excluded.floor_lying_s,
                observed_s = excluded.observed_s,
                first_active_minute = excluded.first_active_minute,
                last_active_minute = excluded.last_active_minute,
                sit_to_stand_count = excluded.sit_to_stand_count,
                fall_events = excluded.fall_events,
                immobility_events = excluded.immobility_events,
                hourly_active_s = excluded.hourly_active_s,
                hourly_sedentary_s = excluded.hourly_sedentary_s,
                computed_at = now()
        """), dict(
            sid=subject_id,
            day=day,
            tz=tz_offset_minutes,
            active_s=profile.active_s,
            walking_s=profile.walking_s,
            standing_s=profile.standing_s,
            sitting_s=profile.sitting_s,
            bending_s=profile.bending_s,
            resting_s=profile.resting_s,
            floor_lying_s=profile.floor_lying_s,
            observed_s=profile.observed_s,
            first_min=profile.first_active_minute,
            last_min=profile.last_active_minute,
            sts=profile.sit_to_stand_count,
            falls=profile.fall_events,
            imms=profile.immobility_events,
            h_act=json.dumps(profile.hourly_active_s),
            h_sed=json.dumps(profile.hourly_sedentary_s),
        ))
    return profile


def compute_baseline(history: list[DailyProfile], min_observed_s: float = 600.0) -> RoutineBaseline:
    """Build a robust personal habit baseline (Median + IQR) from historical days."""
    valid = [p for p in history if p.observed_s >= min_observed_s]
    if not valid:
        return RoutineBaseline(days_count=0, sufficient=False)

    act_vals = [p.active_s for p in valid]
    obs_vals = [p.observed_s for p in valid]
    act_ratios = [p.active_ratio for p in valid]
    walk_vals = [p.walking_s for p in valid]
    sed_ratios = [p.sedentary_ratio for p in valid]
    sts_vals = [float(p.sit_to_stand_count) for p in valid]
    wake_vals = [float(p.first_active_minute) for p in valid if p.first_active_minute is not None]
    last_vals = [float(p.last_active_minute) for p in valid if p.last_active_minute is not None]
    night_vals = [p.night_active_s for p in valid]

    hourly_med = []
    for hr in range(24):
        vals = [p.hourly_active_s[hr] for p in valid if len(p.hourly_active_s) == 24]
        hourly_med.append(round(float(median(vals)), 1) if vals else 0.0)

    ranked_hours = sorted(
        [(v, hr) for hr, v in enumerate(hourly_med) if v >= 120.0],
        reverse=True,
    )
    peak_hours = sorted(hr for _, hr in ranked_hours[:3])

    return RoutineBaseline(
        days_count=len(valid),
        sufficient=len(valid) >= 3,
        median_observed_s=float(median(obs_vals)),
        median_active_s=float(median(act_vals)),
        iqr_active_s=_iqr(act_vals),
        median_active_ratio=float(median(act_ratios)),
        median_walking_s=float(median(walk_vals)),
        median_sedentary_ratio=float(median(sed_ratios)),
        median_sit_to_stand=float(median(sts_vals)),
        median_wake_minute=int(round(median(wake_vals))) if wake_vals else None,
        iqr_wake_minute=_iqr(wake_vals) if len(wake_vals) >= 2 else 0.0,
        median_last_active_minute=int(round(median(last_vals))) if last_vals else None,
        median_night_active_s=float(median(night_vals)),
        hourly_typical_active_s=hourly_med,
        peak_active_hours=peak_hours,
    )


def load_subject_routine_window(
    conn,
    subject_id: UUID,
    target_day: date,
    window_days: int = 14,
    tz_offset_minutes: int = 420,
    persist: bool = True,
) -> tuple[DailyProfile, list[DailyProfile], RoutineBaseline]:
    """Compute target_day + rolling historical window and build the personal baseline."""
    history: list[DailyProfile] = []
    for offset in range(window_days, 0, -1):
        d = target_day - timedelta(days=offset)
        prof = compute_daily_profile(conn, subject_id, d, tz_offset_minutes=tz_offset_minutes, persist=persist)
        if prof.observed_s > 0 or prof.fall_events > 0 or prof.immobility_events > 0:
            history.append(prof)
    today = compute_daily_profile(conn, subject_id, target_day, tz_offset_minutes=tz_offset_minutes, persist=persist)
    baseline = compute_baseline(history)
    return today, history, baseline
