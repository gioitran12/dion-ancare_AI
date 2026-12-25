"""Unit tests for FallAlarmCoordinator (5s standing recovery auto-stop, immobile renewal, hard locks)."""
import tempfile
import unittest

from ancare.devices.fall_alarm import (
    FallAlarmCoordinator,
    TrackSnapshot,
    read_alarm_cancel_ts,
    write_alarm_cancel_marker,
)


def _snap(
    track_id: int = 1,
    *,
    visible: bool = True,
    activity: str = "lying",
    in_rest_zone: bool = False,
    fall_latched: bool = False,
    immobility_latched: bool = False,
) -> TrackSnapshot:
    return TrackSnapshot(
        track_id=track_id,
        visible=visible,
        activity=activity,
        in_rest_zone=in_rest_zone,
        fall_latched=fall_latched,
        immobility_latched=immobility_latched,
    )


class FallAlarmLifecycleTest(unittest.TestCase):
    def test_auto_stops_after_5s_continuous_standing_recovery(self):
        coord = FallAlarmCoordinator(recovery_stand_s=5.0, renew_interval_s=14.0, max_duration_s=300.0)
        locks = {"audio": False, "light": False, "strobe": False, "siren": False, "auto_on_fall": True}

        # Fall triggers strobe + siren
        d0 = coord.on_incident(track_id=7, now_t=100.0, hw_locks=locks, now_wall=1000.0)
        self.assertEqual(d0.action, "start")
        self.assertTrue(d0.allow_strobe and d0.allow_siren)
        self.assertTrue(coord.active)

        # Still lying for 3s -> remains active, no stop
        d1 = coord.step([_snap(7, activity="lying", fall_latched=True)], 103.0, locks)
        self.assertEqual(d1.action, "none")

        # Stands up at t=105.0 -> recovering, NOT stopped yet at 4.5s
        self.assertEqual(coord.step([_snap(7, activity="standing")], 105.0, locks).action, "none")
        d_mid = coord.step([_snap(7, activity="walking")], 109.5, locks)
        self.assertEqual(d_mid.action, "none")
        self.assertAlmostEqual(d_mid.recovery_elapsed_s, 4.5, places=2)
        self.assertTrue(coord.active)

        # Reaches 5.0s continuous standing/walking -> auto-STOPS!
        d_stop = coord.step([_snap(7, activity="standing")], 110.0, locks)
        self.assertEqual(d_stop.action, "stop")
        self.assertEqual(d_stop.reason, "recovered_standing_5s")
        self.assertFalse(coord.active)

    def test_brief_stand_then_drop_resets_timer_and_renews_while_immobile(self):
        coord = FallAlarmCoordinator(recovery_stand_s=5.0, renew_interval_s=14.0, max_duration_s=60.0)
        # Siren hard-locked -> ONLY strobe may ever fire!
        locks = {"audio": False, "light": False, "strobe": False, "siren": True, "auto_on_fall": True}

        d0 = coord.on_incident(3, 10.0, locks, now_wall=1000.0)
        self.assertEqual(d0.action, "start")
        self.assertTrue(d0.allow_strobe)
        self.assertFalse(d0.allow_siren)

        # Stands for 3s then falls back down -> recovery timer MUST reset
        coord.step([_snap(3, activity="standing")], 12.0, locks)
        coord.step([_snap(3, activity="standing")], 15.0, locks)
        coord.step([_snap(3, activity="lying", immobility_latched=True)], 16.0, locks)
        self.assertIsNone(coord.recovery_since_t)

        # At t=24.0 (14s since start) still lying immobile -> renews ONLY strobe (siren still locked!)
        d_ren = coord.step([_snap(3, activity="lying", immobility_latched=True)], 24.0, locks)
        self.assertEqual(d_ren.action, "renew")
        self.assertTrue(d_ren.allow_strobe)
        self.assertFalse(d_ren.allow_siren)

        # Continues renewing while immobile until safety max_duration_s=60s (t=70.0)
        d_ren2 = coord.step([_snap(3, activity="lying", immobility_latched=True)], 38.0, locks)
        self.assertEqual(d_ren2.action, "renew")
        d_cap = coord.step([_snap(3, activity="lying", immobility_latched=True)], 70.0, locks)
        self.assertEqual(d_cap.action, "stop")
        self.assertEqual(d_cap.reason, "max_duration_reached")
        self.assertFalse(coord.active)

    def test_occlusion_never_cancels_as_recovery(self):
        coord = FallAlarmCoordinator(recovery_stand_s=5.0, renew_interval_s=14.0, missing_renew_grace_s=20.0)
        locks = {"strobe": False, "siren": True, "auto_on_fall": True}

        coord.on_incident(9, 50.0, locks, now_wall=1000.0)
        # Track vanishes behind desk right after falling -> must NOT stop at +6s!
        d6 = coord.step([], 56.0, locks)
        self.assertEqual(d6.action, "none")
        self.assertTrue(coord.active)

        # At +14s (within 20s occlusion grace) -> renews once safely
        d14 = coord.step([], 64.0, locks)
        self.assertEqual(d14.action, "renew")
        self.assertTrue(coord.active)

        # If person reappears standing for 5s -> stops cleanly as recovered
        coord.step([_snap(9, activity="standing")], 66.0, locks)
        d_rec = coord.step([_snap(9, activity="standing")], 71.0, locks)
        self.assertEqual(d_rec.action, "stop")
        self.assertEqual(d_rec.reason, "recovered_standing_5s")

    def test_manual_stop_and_hard_lock_override_immediately_cancel_loop(self):
        coord = FallAlarmCoordinator(recovery_stand_s=5.0, renew_interval_s=14.0)
        locks = {"strobe": False, "siren": False, "auto_on_fall": True}

        coord.on_incident(2, 100.0, locks, now_wall=2000.0)
        self.assertTrue(coord.active)

        # Manual cancel timestamp > started_wall stops alarm immediately
        d_man = coord.step([_snap(2, activity="lying")], 102.0, locks, manual_cancel_ts=2001.5)
        self.assertEqual(d_man.action, "stop")
        self.assertEqual(d_man.reason, "manual_stop")
        self.assertFalse(coord.active)

        # Start again later, then hard-lock both strobe and siren mid-alarm -> stops immediately
        coord.on_incident(2, 120.0, locks, now_wall=2020.0)
        self.assertTrue(coord.active)
        locked_all = {"strobe": True, "siren": True, "auto_on_fall": True}
        d_lk = coord.step([_snap(2, activity="lying")], 122.0, locked_all)
        self.assertEqual(d_lk.action, "stop")
        self.assertEqual(d_lk.reason, "locked_or_disabled")
        self.assertFalse(coord.active)

    def test_cancel_marker_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(read_alarm_cancel_ts("office-01", tmp), 0.0)
            write_alarm_cancel_marker("office-01", tmp)
            self.assertGreater(read_alarm_cancel_ts("office-01", tmp), 0.0)

    def test_tracker_track_exposes_in_rest_zone_for_snapshot_integration(self):
        """Regression test for AttributeError: 'Track' object has no attribute 'in_rest_zone'."""
        from ancare.inference.tracking import PersonTracker
        from tests.test_fall import COLLAPSED17, STAND17

        tracker = PersonTracker()
        coord = FallAlarmCoordinator(recovery_stand_s=5.0, renew_interval_s=14.0)
        locks = {"audio": False, "light": False, "strobe": False, "siren": True, "auto_on_fall": True}

        t0 = tracker.update(0.0, [STAND17], rest_flags=[False])
        self.assertFalse(t0[0].in_rest_zone)
        t1 = tracker.update(0.6, [COLLAPSED17], rest_flags=[False])
        t2 = tracker.update(1.4, [COLLAPSED17], rest_flags=[False])
        self.assertEqual(t2[0].onset, 0.6)

        inc = coord.on_incident(t2[0].number, 1.4, locks, now_wall=1000.0)
        self.assertEqual(inc.action, "start")
        self.assertTrue(inc.allow_strobe)
        self.assertFalse(inc.allow_siren)

        # Build TrackSnapshot directly from live Track objects exactly like camera.py does.
        snaps = [
            TrackSnapshot(
                track_id=tr.number,
                visible=bool(tr.visible),
                activity=tr.current_activity,
                in_rest_zone=bool(tr.in_rest_zone),
                fall_latched=bool(tr.detector.latched),
                immobility_latched=bool(tr.immobility.latched),
            )
            for tr in t2
        ]
        self.assertEqual(coord.step(snaps, 1.4, locks).action, "none")
        self.assertTrue(coord.active)

        # Rest zone flag updates dynamically on subsequent frames.
        t_rest = tracker.update(2.0, [COLLAPSED17], rest_flags=[True])
        self.assertTrue(t_rest[0].in_rest_zone)

    def test_track_id_swap_on_standup_and_walk_away_or_sit_auto_stops_alarm(self):
        """Reproduces office-01 real test: person falls near bottom edge (#50), stands up (#55), walks away."""
        coord = FallAlarmCoordinator(recovery_stand_s=5.0, renew_interval_s=14.0)
        locks = {"strobe": False, "siren": True, "auto_on_fall": True}

        coord.on_incident(50, 100.0, locks, now_wall=1000.0, center=(550.0, 480.0), size=140.0)
        self.assertTrue(coord.active)

        # Still lying at t=102.0
        coord.step([TrackSnapshot(50, True, "lying", False, True, False, (550.0, 480.0), 140.0)], 102.0, locks)

        # At t=104.0 person gets up and tracker assigns a NEW track ID #55 near the fall spot!
        d1 = coord.step([TrackSnapshot(55, True, "standing", False, False, False, (540.0, 430.0), 150.0)], 104.0, locks)
        self.assertEqual(coord.track_id, 55)
        self.assertEqual(d1.reason, "recovering")

        # Brief 0.5s bending jitter while walking does NOT reset recovery countdown.
        coord.step([TrackSnapshot(55, True, "walking", False, False, False, (520.0, 420.0), 150.0)], 105.2, locks)
        self.assertTrue(coord.upright_confirmed)
        d_jit = coord.step([TrackSnapshot(55, True, "bending", False, False, False, (510.0, 425.0), 145.0)], 105.7, locks)
        self.assertEqual(d_jit.reason, "recovering")

        # Person walks out of the bottom edge of frame at t=106.5 (no one left lying) -> stops cleanly at t=109.0!
        d_out = coord.step([], 107.0, locks)
        self.assertEqual(d_out.action, "none")
        d_stop = coord.step([], 109.1, locks)
        self.assertEqual(d_stop.action, "stop")
        self.assertEqual(d_stop.reason, "recovered_walked_away")
        self.assertFalse(coord.active)

        # Second case: person falls, stands up for 1.5s, then sits down safely in a chair -> stops cleanly at 5s!
        coord2 = FallAlarmCoordinator(recovery_stand_s=5.0, renew_interval_s=14.0)
        coord2.on_incident(60, 200.0, locks, now_wall=2000.0, center=(400.0, 350.0), size=130.0)
        coord2.step([TrackSnapshot(60, True, "standing", False, False, False, (400.0, 320.0), 140.0)], 203.0, locks)
        coord2.step([TrackSnapshot(60, True, "walking", False, False, False, (360.0, 310.0), 140.0)], 204.2, locks)
        self.assertEqual(
            coord2.step([TrackSnapshot(60, True, "sitting", False, False, False, (330.0, 310.0), 120.0)], 206.0, locks).action,
            "none",
        )
        d_sit_stop = coord2.step(
            [TrackSnapshot(60, True, "sitting", False, False, False, (330.0, 310.0), 120.0)], 208.1, locks
        )
        self.assertEqual(d_sit_stop.action, "stop")
        self.assertEqual(d_sit_stop.reason, "recovered_standing_5s")


if __name__ == "__main__":
    unittest.main()
