from datetime import datetime, timedelta, timezone
import unittest

from ancare.inference.activity import ActivityTracker, classify_posture
from ancare.inference.fall import Pose
from ancare.inference.tracking import PersonTracker
from tests.test_fall import SEATED17, STAND17, make_pose


def _pose_with_box(head, shoulder, hip, box, knee=None, ankle=None, score=0.7):
    x1, y1, x2, y2 = box
    joints = [(0.0, 0.0, 0.0)] * 17
    for idx in (0, 1, 2, 3, 4):
        joints[idx] = (head[0], head[1], score)
    joints[5] = (shoulder[0] - 8, shoulder[1], score)
    joints[6] = (shoulder[0] + 8, shoulder[1], score)
    joints[11] = (hip[0] - 7, hip[1], score)
    joints[12] = (hip[0] + 7, hip[1], score)
    if knee is not None:
        joints[13] = (knee[0] - 6, knee[1], score)
        joints[14] = (knee[0] + 6, knee[1], score)
    if ankle is not None:
        joints[15] = (ankle[0] - 6, ankle[1], score)
        joints[16] = (ankle[0] + 6, ankle[1], score)
    return Pose(shoulder, hip, y2 - y1, x2 - x1, box, tuple(joints))


class ActivityTests(unittest.TestCase):
    def test_classify_four_core_postures(self):
        lying = make_pose((40, 145), (45, 146), (105, 148), 48, 158)
        seated_knees = make_pose((100, 60), (100, 80), (102, 130), 115, 75, knee=(145, 135), ankle=(148, 178))

        self.assertEqual(classify_posture(STAND17, speed_per_torso=0.05), "standing")
        self.assertEqual(classify_posture(STAND17, speed_per_torso=0.50), "walking")
        self.assertEqual(classify_posture(SEATED17, speed_per_torso=0.0), "sitting")
        self.assertEqual(classify_posture(seated_knees, speed_per_torso=0.0), "sitting")
        self.assertEqual(classify_posture(lying, speed_per_torso=0.0), "lying")

    def test_ceiling_camera_standing_and_desk_occluded_sitting(self):
        # High ceiling camera foreshortens straight standing legs (th_dy=0.56*torso, leg_dy=1.10*torso).
        ceiling_stand = _pose_with_box(
            head=(740, 165), shoulder=(740, 184), hip=(738, 227),
            box=(720, 153, 760, 280), knee=(737, 251), ankle=(736, 274),
        )
        # Standing behind a low desk/monitor where thighs go straight down and ankles are occluded.
        behind_desk_stand = _pose_with_box(
            head=(240, 160), shoulder=(240, 185), hip=(241, 235),
            box=(205, 145, 278, 285), knee=(241, 261), ankle=None,
        )
        # Seated behind a computer monitor: taller-than-wide upper box (h/w=1.60), legs hidden below hip.
        desk_seated = _pose_with_box(
            head=(235, 158), shoulder=(235, 178), hip=(242, 222),
            box=(202, 149, 267, 253), knee=None, ankle=None,
        )
        # Seated behind desk where RTMPose hallucinates knees/ankles far below the bounding box.
        hallucinated_seated = _pose_with_box(
            head=(295, 260), shoulder=(295, 285), hip=(295, 335),
            box=(243, 253, 347, 354), knee=(298, 390), ankle=(298, 390),
        )
        # Front-facing seated in chair with compressed full leg span.
        front_seated = _pose_with_box(
            head=(300, 120), shoulder=(300, 145), hip=(300, 200),
            box=(265, 110, 335, 255), knee=(302, 218), ankle=(302, 248),
        )
        # Seated hunched forward over desk must not trigger false lying.
        hunched_desk = _pose_with_box(
            head=(305, 205), shoulder=(302, 198), hip=(300, 222),
            box=(268, 175, 332, 250), knee=None, ankle=None,
        )

        self.assertEqual(classify_posture(ceiling_stand), "standing")
        self.assertEqual(classify_posture(behind_desk_stand), "standing")
        self.assertEqual(classify_posture(desk_seated), "sitting")
        self.assertEqual(classify_posture(hallucinated_seated), "sitting")
        self.assertEqual(classify_posture(front_seated), "sitting")
        self.assertEqual(classify_posture(hunched_desk), "sitting")

    def test_debounce_ignores_single_frame_glitch_and_tracks_transitions(self):
        tracker = ActivityTracker(confirm_samples=3, checkpoint_s=30.0, min_persist_s=1.0)
        base = datetime(2026, 12, 16, 9, 0, 0, tzinfo=timezone.utc)
        lying = make_pose((40, 145), (45, 146), (105, 148), 48, 158)
        emitted = []

        # Seated steadily for 2.0s (with a 1-frame noisy standing glitch at step 5 that must be ignored).
        for step in range(11):
            t = step * 0.2
            pose = STAND17 if step == 5 else SEATED17
            emitted.extend(tracker.update(t, pose, captured_at=base + timedelta(seconds=t)))
        self.assertEqual(tracker.current, "sitting")
        self.assertEqual(emitted, [])

        # Transition to standing (3 consecutive samples -> confirms sitting -> standing).
        for step in range(11, 22):
            t = step * 0.2
            emitted.extend(tracker.update(t, STAND17, captured_at=base + timedelta(seconds=t)))
        self.assertEqual(tracker.current, "standing")
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0].activity, "sitting")
        self.assertIsNone(emitted[0].transition_from)

        # Transition to walking (horizontal movement across room).
        for step in range(22, 34):
            t = step * 0.2
            dx = (step - 21) * 14.0
            walk_pose = make_pose(
                (100 + dx, 15), (100 + dx, 35), (101 + dx, 90), 160, 52,
                knee=(101 + dx, 130), ankle=(101 + dx, 165),
            )
            emitted.extend(tracker.update(t, walk_pose, captured_at=base + timedelta(seconds=t)))
        self.assertEqual(tracker.current, "walking")
        self.assertEqual(emitted[-1].activity, "standing")
        self.assertEqual(emitted[-1].transition_from, "sitting")

        # Transition to lying inside rest zone -> labeled resting, and flush at end.
        for step in range(34, 44):
            t = step * 0.2
            emitted.extend(tracker.update(t, lying, captured_at=base + timedelta(seconds=t), in_rest_zone=True))
        emitted.extend(tracker.flush())
        self.assertEqual([s.activity for s in emitted], ["sitting", "standing", "walking", "resting"])
        self.assertTrue(emitted[-1].in_rest_zone)
        self.assertEqual(emitted[-1].transition_from, "walking")

    def test_bending_resting_and_desk_hysteresis_prevent_flicker(self):
        # Standing waist bend to pick up item from floor (straight legs, torso steeply forward).
        bending = _pose_with_box(
            head=(350, 200), shoulder=(335, 195), hip=(285, 220),
            box=(260, 175, 375, 335), knee=(288, 272), ankle=(290, 326),
        )
        lying = make_pose((40, 145), (45, 146), (105, 148), 48, 158)
        self.assertEqual(classify_posture(bending), "bending")
        self.assertEqual(classify_posture(lying, in_rest_zone=False), "lying")
        self.assertEqual(classify_posture(lying, in_rest_zone=True), "resting")

        # Desk-boundary seated pose (below_hip ~0.92, h/w ~1.85) must stay sitting via hysteresis!
        borderline_desk = _pose_with_box(
            head=(235, 150), shoulder=(235, 172), hip=(238, 222),
            box=(202, 142, 267, 268), knee=None, ankle=None,
        )
        self.assertEqual(classify_posture(borderline_desk, prev_activity="sitting"), "sitting")
        # Turning/shifting slightly in a desk chair must not falsely flip to walking.
        self.assertEqual(classify_posture(borderline_desk, speed_per_torso=0.42, prev_activity="sitting"), "sitting")

    def test_person_tracker_flushes_activity_on_expiry_and_shutdown(self):
        pt = PersonTracker(max_missed_s=1.0)
        base = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)
        for step in range(10):
            t = step * 0.2
            pt.update(t, [SEATED17], captured_at=base + timedelta(seconds=t))
        # Person leaves camera view (> 1.0s gap) -> open sitting segment must flush without inflating duration.
        pt.update(3.5, [], captured_at=base + timedelta(seconds=3.5))
        drained = pt.drain_segments()
        self.assertEqual(len(drained), 1)
        track_num, seg = drained[0]
        self.assertEqual(track_num, 1)
        self.assertEqual(seg.activity, "sitting")
        self.assertAlmostEqual(seg.duration_s, 1.8, places=1)
