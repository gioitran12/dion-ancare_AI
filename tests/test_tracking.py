import unittest

from ancare.inference.tracking import PersonTracker
from tests.test_fall import COLLAPSED17, STAND17, make_pose


class TrackingTests(unittest.TestCase):
    def test_preserves_id_and_fall_history_across_brief_occlusion(self):
        tracker = PersonTracker(max_missed_s=1.2)
        t0 = tracker.update(0.0, [STAND17])
        self.assertEqual([tr.number for tr in t0], [1])
        # Missed detection for 2 frames (0.4s) during a fall / brief occlusion.
        self.assertEqual(tracker.update(0.2, []), [])
        self.assertEqual(tracker.update(0.4, []), [])
        # Reappears collapsed on floor: must keep ID #1 and detect the fall.
        t3 = tracker.update(0.6, [COLLAPSED17])
        self.assertEqual([tr.number for tr in t3], [1])
        self.assertIsNone(t3[0].onset)
        t4 = tracker.update(1.0, [COLLAPSED17])
        self.assertIsNone(t4[0].onset)
        t5 = tracker.update(1.4, [COLLAPSED17])
        self.assertEqual([tr.number for tr in t5], [1])
        self.assertEqual(t5[0].onset, 0.6)

    def test_expires_track_after_max_missed_window(self):
        tracker = PersonTracker(max_missed_s=1.0)
        t0 = tracker.update(0.0, [STAND17])
        self.assertEqual(t0[0].number, 1)
        tracker.update(0.5, [])
        t2 = tracker.update(1.2, [STAND17])
        self.assertEqual(t2[0].number, 2)

    def test_multi_person_tracks_independently(self):
        tracker = PersonTracker()
        p1_stand = make_pose((80, 15), (80, 35), (81, 90), 160, 52)
        p2_stand = make_pose((320, 20), (320, 40), (321, 95), 160, 52)
        p2_fall = make_pose((325, 150), (322, 142), (320, 146), 72, 76)

        first = tracker.update(0.0, [p1_stand, p2_stand])
        self.assertEqual([tr.number for tr in first], [1, 2])
        second = tracker.update(0.4, [p1_stand, p2_fall])
        self.assertEqual([tr.number for tr in second], [1, 2])
        third = tracker.update(1.2, [p1_stand, p2_fall])
        self.assertEqual([tr.number for tr in third], [1, 2])
        self.assertIsNone(third[0].onset)
        self.assertEqual(third[1].onset, 0.4)

    def test_preserves_id_across_low_fps_mid_fall_gap_and_sideways_drop(self):
        # Simulates a 3 FPS office camera where the person blurs out for ~1.5s while falling
        # sideways + downward onto the floor (~1.3x standing height displacement).
        tracker = PersonTracker()
        stand = make_pose((200, 80), (200, 100), (200, 155), 140, 48)
        fallen_side = make_pose((335, 225), (320, 222), (265, 228), 46, 130)

        t0 = tracker.update(0.0, [stand])
        self.assertEqual([tr.number for tr in t0], [1])
        for step in (0.35, 0.70, 1.05, 1.40):
            self.assertEqual(tracker.update(step, []), [])
            self.assertEqual(len(tracker.recent_poses), 1)
        t_land = tracker.update(1.75, [fallen_side])
        self.assertEqual([tr.number for tr in t_land], [1])
        self.assertIsNotNone(t_land[0].detector.pending)
        t_hold = tracker.update(2.60, [fallen_side])
        self.assertEqual([tr.number for tr in t_hold], [1])
        self.assertEqual(t_hold[0].onset, 1.75)

    def test_giant_background_ghost_cannot_hijack_track_or_trigger_fall(self):
        # Reproduces office-01 #21 false positive: user walks to desk and sits behind monitor,
        # while a giant desk-row hallucination (940x540, 2 sparse keypoints) appears nearby.
        from ancare.inference.fall import Pose

        tracker = PersonTracker()
        stand = make_pose((520, 260), (520, 290), (520, 380), 340, 130)
        sparse_joints = [(0.0, 0.0, 0.0)] * 17
        sparse_joints[5] = (920.0, 360.0, 0.40)
        sparse_joints[11] = (915.0, 490.0, 0.40)
        giant_ghost = Pose((920.0, 360.0), (915.0, 490.0), 540.0, 940.0, (440.0, 250.0, 1380.0, 790.0), tuple(sparse_joints))

        t0 = tracker.update(0.0, [stand])
        self.assertEqual([tr.number for tr in t0], [1])
        t1 = tracker.update(0.4, [giant_ghost])
        # Must NOT hijack track #1 (area ratio ~11.5x) and must NEVER emit a fall.
        self.assertEqual([tr.number for tr in t1], [2])
        self.assertIsNone(t1[0].onset)
        t2 = tracker.update(1.4, [giant_ghost])
        self.assertIsNone(t2[0].onset)

    def test_stationary_seat_reid_and_ema_smoothing(self):
        # Established seated desk worker who disappears briefly behind monitor (> max_missed_s)
        # reuses the same track ID upon reappearing at the exact same desk spot, with smoothed display_pose.
        from tests.test_fall import SEATED17

        tracker = PersonTracker(max_missed_s=1.0, reid_window_s=5.0)
        for step in range(13):
            t = step * 0.25
            res = tracker.update(t, [SEATED17])
            self.assertEqual(res[0].number, 1)
        # Disappear behind monitor for 1.5s (> max_missed_s=1.0 -> track expires into seat anchor cache).
        tracker.update(3.5, [])
        tracker.update(4.5, [])
        # Reappear at same desk spot -> reuses track #1 instead of churning IDs!
        back = tracker.update(4.75, [SEATED17])
        self.assertEqual(back[0].number, 1)
        # Micro-jitter (+4px) is smoothed strongly by EMA display_pose while raw pose stays exact.
        jittered = make_pose((104, 70), (104, 90), (105, 135), 95, 85)
        nxt = tracker.update(5.0, [jittered])
        self.assertEqual(nxt[0].pose.shoulder[0], 104)
        self.assertLess(nxt[0].display_pose.shoulder[0], 102.5)
