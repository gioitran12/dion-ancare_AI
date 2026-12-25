"""Problem #5: Explainable behavior drift detection against a subject's personal routine baseline."""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import json
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import text

from ancare.storage.db import save_event
from .routine import DailyProfile, RoutineBaseline, format_minute_of_day

DRIFT_MODEL_VERSION = "ancare-routine-drift-v1"


@dataclass(frozen=True)
class DriftFinding:
    metric: str
    severity: str  # "info" | "warning" | "high"
    title: str
    summary: str
    baseline_value: float | None = None
    observed_value: float | None = None
    delta_pct: float | None = None
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "metric": self.metric,
            "severity": self.severity,
            "title": self.title,
            "summary": self.summary,
            "baseline_value": round(self.baseline_value, 2) if self.baseline_value is not None else None,
            "observed_value": round(self.observed_value, 2) if self.observed_value is not None else None,
            "delta_pct": round(self.delta_pct, 1) if self.delta_pct is not None else None,
            "evidence": self.evidence,
        }


def _fmt_min(seconds: float) -> str:
    mins = round(seconds / 60.0)
    if mins < 60:
        return f"{mins} phút"
    h, m = divmod(mins, 60)
    return f"{h} giờ {m} phút" if m else f"{h} giờ"


def detect_behavior_drifts(
    today: DailyProfile,
    baseline: RoutineBaseline,
    recent_days: list[DailyProfile] | None = None,
    min_observed_s: float = 600.0,
) -> list[DriftFinding]:
    """Compare today's routine against personal Median/IQR baseline with partial-day fairness guards."""
    findings: list[DriftFinding] = []

    # 1. Safety incident spike fires immediately even before a 3-day baseline exists.
    if today.fall_events > 0 or today.immobility_events > 0 or today.floor_lying_s >= 60.0:
        sev = "high" if (today.fall_events > 0 or today.immobility_events > 0) else "warning"
        parts = []
        if today.fall_events:
            parts.append(f"{today.fall_events} cảnh báo nghi té ngã")
        if today.immobility_events:
            parts.append(f"{today.immobility_events} cảnh báo bất động kéo dài")
        if today.floor_lying_s >= 60.0:
            parts.append(f"nằm ngoài vùng nghỉ {_fmt_min(today.floor_lying_s)}")
        findings.append(DriftFinding(
            metric="safety_spike",
            severity=sev,
            title="Phát hiện sự cố an toàn trong ngày",
            summary="Ghi nhận " + ", ".join(parts) + ".",
            baseline_value=0.0,
            observed_value=float(today.fall_events + today.immobility_events),
            delta_pct=None,
            evidence={
                "fall_events": today.fall_events,
                "immobility_events": today.immobility_events,
                "floor_lying_s": round(today.floor_lying_s, 1),
            },
        ))

    if not baseline.sufficient or today.observed_s < min_observed_s:
        return findings

    # Observation completeness factor avoids false volume drops mid-morning vs a full previous day.
    obs_ratio = today.observed_s / max(baseline.median_observed_s, 1.0)
    use_ratio_norm = obs_ratio < 0.70

    # 2. Activity drop (compare active_ratio if day is still partial, or full active_s when comparable).
    if baseline.median_active_s >= 900.0 and baseline.median_active_ratio >= 0.05:
        if use_ratio_norm:
            ref_val = baseline.median_active_ratio
            obs_val = today.active_ratio
        else:
            ref_val = baseline.median_active_s
            obs_val = today.active_s
        drop_pct = (obs_val - ref_val) / max(ref_val, 1e-6) * 100.0
        # Check multi-day declining streak across recent valid days.
        streak = 1 if drop_pct <= -30.0 else 0
        if recent_days:
            for prev in reversed(recent_days[-2:]):
                if prev.observed_s >= min_observed_s and prev.active_s <= baseline.median_active_s * 0.72:
                    streak += 1
                else:
                    break
        if drop_pct <= -35.0:
            sev = "high" if (drop_pct <= -55.0 or streak >= 3) else "warning"
            findings.append(DriftFinding(
                metric="activity_drop",
                severity=sev,
                title="Mức độ vận động giảm rõ rệt",
                summary=(
                    f"Thời lượng đứng & đi lại hôm nay ({_fmt_min(today.active_s)}, "
                    f"{round(today.active_ratio * 100)}% thời gian quan sát) giảm "
                    f"{abs(round(drop_pct))}% so với thói quen nền "
                    f"({_fmt_min(baseline.median_active_s)}/ngày"
                    + (f", kéo dài {streak} ngày liên tiếp" if streak >= 2 else "")
                    + ")."
                ),
                baseline_value=baseline.median_active_s,
                observed_value=today.active_s,
                delta_pct=drop_pct,
                evidence={
                    "baseline_active_ratio": round(baseline.median_active_ratio, 3),
                    "observed_active_ratio": round(today.active_ratio, 3),
                    "normalized_for_partial_day": use_ratio_norm,
                    "consecutive_days": streak,
                },
            ))

    # 3. Sedentary surge (sitting + resting + lying occupies unusually high fraction of observed day).
    sed_delta_pp = (today.sedentary_ratio - baseline.median_sedentary_ratio) * 100.0
    if today.sedentary_ratio >= 0.82 and sed_delta_pp >= 12.0:
        sev = "high" if (today.sedentary_ratio >= 0.90 and sed_delta_pp >= 18.0) else "warning"
        findings.append(DriftFinding(
            metric="sedentary_surge",
            severity=sev,
            title="Thời gian ngồi & nằm nghỉ tăng bất thường",
            summary=(
                f"Tỷ lệ ngồi/nằm nghỉ hôm nay đạt {round(today.sedentary_ratio * 100)}% "
                f"({_fmt_min(today.sedentary_s)}), tăng +{round(sed_delta_pp)} điểm phần trăm "
                f"so với nền {round(baseline.median_sedentary_ratio * 100)}%."
            ),
            baseline_value=round(baseline.median_sedentary_ratio * 100.0, 1),
            observed_value=round(today.sedentary_ratio * 100.0, 1),
            delta_pct=sed_delta_pp,
            evidence={
                "sitting_s": today.sitting_s,
                "resting_s": today.resting_s,
                "observed_s": today.observed_s,
            },
        ))

    # 4. Late morning wake / start of activity.
    if baseline.median_wake_minute is not None and today.first_active_minute is not None:
        late_min = today.first_active_minute - baseline.median_wake_minute
        tol = max(60.0, baseline.iqr_wake_minute * 2.0)
        if late_min >= tol:
            sev = "high" if late_min >= 120 else "warning"
            findings.append(DriftFinding(
                metric="late_wake",
                severity=sev,
                title="Bắt đầu sinh hoạt sáng muộn hơn thói quen",
                summary=(
                    f"Hôm nay ghi nhận hoạt động đầu tiên lúc {format_minute_of_day(today.first_active_minute)}, "
                    f"muộn hơn {int(late_min)} phút so với giờ thói quen "
                    f"{format_minute_of_day(baseline.median_wake_minute)}."
                ),
                baseline_value=float(baseline.median_wake_minute),
                observed_value=float(today.first_active_minute),
                delta_pct=None,
                evidence={
                    "baseline_wake_time": format_minute_of_day(baseline.median_wake_minute),
                    "observed_wake_time": format_minute_of_day(today.first_active_minute),
                    "late_minutes": int(late_min),
                },
            ))

    # 5. Mobility drop (sit-to-stand transitions per observed time).
    if baseline.median_sit_to_stand >= 6.0 and obs_ratio >= 0.50:
        expected_sts = baseline.median_sit_to_stand * min(1.0, obs_ratio)
        if expected_sts >= 5.0:
            sts_delta = (today.sit_to_stand_count - expected_sts) / expected_sts * 100.0
            if sts_delta <= -45.0:
                sev = "high" if sts_delta <= -65.0 else "warning"
                findings.append(DriftFinding(
                    metric="mobility_drop",
                    severity=sev,
                    title="Giảm tần suất đứng lên – ngồi xuống",
                    summary=(
                        f"Số lần chuyển tư thế đứng dậy hôm nay là {today.sit_to_stand_count} lần, "
                        f"giảm {abs(round(sts_delta))}% so với mức thói quen ~{round(expected_sts)} lần."
                    ),
                    baseline_value=round(expected_sts, 1),
                    observed_value=float(today.sit_to_stand_count),
                    delta_pct=sts_delta,
                    evidence={
                        "baseline_full_day_sit_to_stand": round(baseline.median_sit_to_stand, 1),
                        "observed_sit_to_stand": today.sit_to_stand_count,
                    },
                ))

    # 6. Nighttime restlessness / wandering (00:00–05:00 local time).
    night_excess = today.night_active_s - baseline.median_night_active_s
    if today.night_active_s >= 900.0 and night_excess >= 600.0:
        sev = "high" if today.night_active_s >= 1800.0 else "warning"
        findings.append(DriftFinding(
            metric="night_restlessness",
            severity=sev,
            title="Hoạt động bất thường vào ban đêm (00:00–05:00)",
            summary=(
                f"Ghi nhận {_fmt_min(today.night_active_s)} đứng/đi lại trong khung 00:00–05:00, "
                f"cao hơn thói quen nền ({_fmt_min(baseline.median_night_active_s)})."
            ),
            baseline_value=baseline.median_night_active_s,
            observed_value=today.night_active_s,
            delta_pct=None,
            evidence={
                "hourly_0_to_4_s": today.hourly_active_s[:5],
            },
        ))

    severity_order = {"high": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: severity_order.get(f.severity, 9))
    return findings


def evaluate_and_persist_drifts(
    conn,
    subject_id: UUID,
    subject_name: str,
    today: DailyProfile,
    baseline: RoutineBaseline,
    recent_days: list[DailyProfile] | None = None,
    emit_webhook: bool = True,
) -> list[dict]:
    """Detect drifts, upsert into behavior_drift_alerts, and enqueue signed webhook events idempotently."""
    findings = detect_behavior_drifts(today, baseline, recent_days=recent_days)
    active_metrics = [f.metric for f in findings]

    # Remove stale findings for this (subject, day) if recomputed metrics normalized later in the day.
    if active_metrics:
        conn.execute(text("""
            DELETE FROM behavior_drift_alerts
            WHERE subject_id = :sid AND day = :day AND metric <> ALL(:metrics)
        """), {"sid": subject_id, "day": today.day, "metrics": active_metrics})
    else:
        conn.execute(
            text("DELETE FROM behavior_drift_alerts WHERE subject_id = :sid AND day = :day"),
            {"sid": subject_id, "day": today.day},
        )

    out = []
    occurred = datetime.now(timezone.utc)
    for f in findings:
        ev_id = None
        if emit_webhook and f.severity in ("warning", "high") and f.metric != "safety_spike":
            ev_id = uuid5(NAMESPACE_URL, f"ancare/drift/{subject_id}/{today.day.isoformat()}/{f.metric}")
            save_event(
                conn,
                today.primary_camera_id,
                f"behavior.drift.{f.metric}",
                occurred,
                DRIFT_MODEL_VERSION,
                event_id=ev_id,
                subject_id=subject_id,
                subject_name=subject_name,
            )

        drift_id = uuid4()
        row = conn.execute(text("""
            INSERT INTO behavior_drift_alerts(
                drift_id, subject_id, day, metric, severity, title, summary,
                baseline_value, observed_value, delta_pct, evidence, event_id
            )
            VALUES (
                :did, :sid, :day, :metric, :sev, :title, :summary,
                :bval, :oval, :dpct, CAST(:ev AS jsonb), :ev_id
            )
            ON CONFLICT(subject_id, day, metric) DO UPDATE SET
                severity = excluded.severity,
                title = excluded.title,
                summary = excluded.summary,
                baseline_value = excluded.baseline_value,
                observed_value = excluded.observed_value,
                delta_pct = excluded.delta_pct,
                evidence = excluded.evidence,
                event_id = COALESCE(behavior_drift_alerts.event_id, excluded.event_id)
            RETURNING drift_id, event_id, created_at
        """), dict(
            did=drift_id,
            sid=subject_id,
            day=today.day,
            metric=f.metric,
            sev=f.severity,
            title=f.title,
            summary=f.summary,
            bval=f.baseline_value,
            oval=f.observed_value,
            dpct=f.delta_pct,
            ev=json.dumps(f.evidence, ensure_ascii=False),
            ev_id=ev_id,
        )).mappings().one()
        out.append({
            "drift_id": str(row["drift_id"]),
            "subject_id": str(subject_id),
            "day": today.day.isoformat(),
            "event_id": str(row["event_id"]) if row["event_id"] else None,
            "created_at": row["created_at"].isoformat(),
            **f.to_dict(),
        })
    return out
