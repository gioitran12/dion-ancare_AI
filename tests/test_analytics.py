"""Unit tests for Routine Baseline (#4), Behavior Drift Detection (#5), and Care Suggestions (#6)."""
from datetime import date, timedelta
import unittest
from uuid import uuid4

from ancare.analytics.care import DISCLAIMER_VI, generate_care_suggestions
from ancare.analytics.drift import detect_behavior_drifts
from ancare.analytics.routine import DailyProfile, compute_baseline


def _normal_day(sid, day: date, wake_min: int = 390, active_s: float = 5400.0, sit_s: float = 12600.0,
                sts: int = 16, night_s: float = 0.0) -> DailyProfile:
    h_act = [0.0] * 24
    h_sed = [0.0] * 24
    h_act[6] = active_s * 0.35
    h_act[10] = active_s * 0.30
    h_act[16] = active_s * 0.35
    if night_s > 0:
        h_act[2] = night_s
    h_sed[9] = sit_s * 0.5
    h_sed[14] = sit_s * 0.5
    return DailyProfile(
        subject_id=sid,
        day=day,
        active_s=active_s + night_s,
        walking_s=active_s * 0.45,
        standing_s=active_s * 0.55,
        sitting_s=sit_s,
        resting_s=3600.0,
        observed_s=active_s + night_s + sit_s + 3600.0,
        first_active_minute=wake_min,
        last_active_minute=1260,
        sit_to_stand_count=sts,
        hourly_active_s=h_act,
        hourly_sedentary_s=h_sed,
    )


class AnalyticsTests(unittest.TestCase):
    def test_baseline_ignores_sparse_days_and_stable_day_emits_zero_drifts(self):
        sid = uuid4()
        base_day = date(2026, 12, 17)
        history = [
            _normal_day(sid, base_day - timedelta(days=i), wake_min=385 + (i % 3) * 5)
            for i in range(7, 0, -1)
        ]
        # Sparse 3-minute day should be filtered out from baseline median.
        history.append(DailyProfile(subject_id=sid, day=base_day - timedelta(days=8), observed_s=180.0, active_s=30.0))

        baseline = compute_baseline(history)
        self.assertEqual(baseline.days_count, 7)
        self.assertTrue(baseline.sufficient)
        self.assertIn(6, baseline.peak_active_hours)
        self.assertEqual(baseline.median_wake_minute, 390)

        today = _normal_day(sid, base_day, wake_min=400, active_s=5100.0, sit_s=12900.0, sts=15)
        drifts = detect_behavior_drifts(today, baseline, recent_days=history)
        self.assertEqual(drifts, [])

        sugs = generate_care_suggestions("Ông Hùng", today, baseline, drifts)
        self.assertEqual(len(sugs), 1)
        self.assertEqual(sugs[0].code, "routine_stable_positive")
        self.assertEqual(sugs[0].priority, "low")
        self.assertEqual(sugs[0].to_dict()["disclaimer"], DISCLAIMER_VI)

    def test_partial_morning_day_with_normal_active_ratio_does_not_false_alarm(self):
        sid = uuid4()
        base_day = date(2026, 12, 17)
        history = [_normal_day(sid, base_day - timedelta(days=i)) for i in range(5, 0, -1)]
        baseline = compute_baseline(history)

        # Only 2 hours observed so far today, with exact same 25% active ratio as baseline -> 0 false drift!
        partial_today = DailyProfile(
            subject_id=sid,
            day=base_day,
            active_s=1800.0,
            walking_s=800.0,
            standing_s=1000.0,
            sitting_s=5400.0,
            observed_s=7200.0,
            first_active_minute=395,
            sit_to_stand_count=5,
        )
        drifts = detect_behavior_drifts(partial_today, baseline, recent_days=history)
        self.assertEqual([d.metric for d in drifts], [])

    def test_detects_multi_signal_drift_and_generates_prioritized_care_suggestions(self):
        sid = uuid4()
        base_day = date(2026, 12, 17)
        history = [_normal_day(sid, base_day - timedelta(days=i)) for i in range(7, 0, -1)]
        baseline = compute_baseline(history)

        # Drift day: woke +120m late, sharp activity drop, high sedentary ratio (92%), low sit-to-stand, restless night.
        h_act = [0.0] * 24
        h_act[2] = 1200.0  # 20 min walking at 02:00
        h_act[8] = 600.0
        drift_today = DailyProfile(
            subject_id=sid,
            day=base_day,
            active_s=1800.0,
            walking_s=600.0,
            standing_s=1200.0,
            sitting_s=13000.0,
            resting_s=7200.0,
            observed_s=22000.0,
            first_active_minute=510,  # 08:30 vs 06:30 (+120 min)
            sit_to_stand_count=3,
            hourly_active_s=h_act,
        )
        drifts = detect_behavior_drifts(drift_today, baseline, recent_days=history)
        metrics = {d.metric for d in drifts}
        self.assertIn("activity_drop", metrics)
        self.assertIn("sedentary_surge", metrics)
        self.assertIn("late_wake", metrics)
        self.assertIn("mobility_drop", metrics)
        self.assertIn("night_restlessness", metrics)

        sugs = generate_care_suggestions("Ông Hùng", drift_today, baseline, drifts)
        codes = {s.code for s in sugs}
        self.assertIn("morning_checkin_call", codes)
        self.assertIn("encourage_gentle_mobility", codes)
        self.assertIn("break_prolonged_sitting", codes)
        self.assertIn("night_lighting_and_sleep", codes)
        self.assertEqual(sugs[0].priority, "high")

    def test_safety_incident_fires_even_without_baseline(self):
        sid = uuid4()
        empty_base = compute_baseline([])
        day_with_fall = DailyProfile(subject_id=sid, day=date(2026, 12, 17), observed_s=120.0, fall_events=1)
        drifts = detect_behavior_drifts(day_with_fall, empty_base)
        self.assertEqual([d.metric for d in drifts], ["safety_spike"])
        self.assertEqual(drifts[0].severity, "high")
        sugs = generate_care_suggestions("Bà Lan", day_with_fall, empty_base, drifts)
        self.assertEqual(sugs[0].priority, "urgent")
        self.assertEqual(sugs[0].code, "check_safety_incident")


if __name__ == "__main__":
    unittest.main()
