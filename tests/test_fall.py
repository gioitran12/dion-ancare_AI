import unittest

from ancare.inference.fall import FallDetector, Pose


STAND = Pose((50, 30), (51, 85), 160, 50)
LOW = Pose((40, 135), (100, 138), 48, 158)
SIT = Pose((50, 84), (52, 120), 96, 80)


def make_pose(head, shoulder, hip, height, width, knee=None, ankle=None, score=0.8):
    """Build a synthetic COCO-17 Pose for deterministic unit tests."""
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
    cx = (shoulder[0] + hip[0]) / 2
    cy = (shoulder[1] + hip[1]) / 2
    box = (cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)
    return Pose(shoulder, hip, height, width, box, tuple(joints))


STAND17 = make_pose((100, 15), (100, 35), (101, 90), 160, 52, knee=(101, 130), ankle=(101, 165))
# Front/ceiling-angle collapsed fall: box is compact rather than wide-horizontal, head drops to hip level.
COLLAPSED17 = make_pose((104, 146), (102, 138), (100, 142), 72, 76, knee=(98, 155), ankle=(96, 168))
# Seated upright at desk (lower body occluded, torso vertical, head above hip).
SEATED17 = make_pose((100, 70), (100, 90), (101, 135), 95, 85)
# Leaning forward from chair (head drops, but hips remain at chair height ~135).
LEAN_DESK17 = make_pose((112, 118), (106, 112), (101, 136), 75, 88)
# Falling off chair to floor (both hips and head drop well below chair height, horizontal/collapsed).
CHAIR_FALL17 = make_pose((140, 175), (120, 170), (95, 172), 45, 110, knee=(70, 176))
# Deep squat/crouch (height shrinks, but head stays clearly above hip).
CROUCH17 = make_pose((100, 88), (100, 104), (101, 142), 82, 65, knee=(110, 138), ankle=(100, 168))


def emitted(sequence):
    detector = FallDetector()
    return [onset for t, pose in sequence if (onset := detector.update(t, pose)) is not None]


class FallTests(unittest.TestCase):
    def test_fall_and_rearm(self):
        seq = [(0, STAND), (.4, LOW), (1.2, LOW), (2, LOW),
               (3, STAND), (3.4, LOW), (4.2, LOW)]
        self.assertEqual(emitted(seq), [.4, 3.4])

    def test_lying_at_start_sitting_occlusion_and_slow_descent(self):
        for seq in (
            [(0, LOW), (1, LOW)], [(0, STAND), (.5, SIT), (1.5, SIT)],
            [(0, STAND), (.3, LOW), (.5, None), (.8, LOW), (1.7, LOW)],
            [(0, STAND), (1, SIT), (2, LOW), (3, LOW)],
            [(0, STAND), (.4, LOW), (3, LOW)],
        ):
            with self.subTest(seq=seq):
                self.assertEqual(emitted(seq), [])

    def test_ceiling_angle_collapsed_fall_with_17_joints(self):
        seq = [(0.0, STAND17), (0.4, COLLAPSED17), (0.8, COLLAPSED17), (1.2, COLLAPSED17)]
        self.assertEqual(emitted(seq), [0.4])

    def test_chair_fall_after_stable_sitting_with_17_joints(self):
        seq = [
            (0.0, STAND17),
            (0.6, SEATED17),
            (1.6, SEATED17),
            (2.8, SEATED17),
            (3.4, CHAIR_FALL17),
            (4.0, CHAIR_FALL17),
            (4.5, CHAIR_FALL17),
        ]
        self.assertEqual(emitted(seq), [3.4])

    def test_desk_leaning_and_crouching_do_not_false_alarm(self):
        lean_seq = [
            (0.0, SEATED17),
            (1.2, SEATED17),
            (2.4, SEATED17),
            (2.8, LEAN_DESK17),
            (3.4, LEAN_DESK17),
            (4.0, LEAN_DESK17),
        ]
        crouch_seq = [
            (0.0, STAND17),
            (0.4, CROUCH17),
            (1.0, CROUCH17),
            (1.6, CROUCH17),
        ]
        self.assertEqual(emitted(lean_seq), [])
        self.assertEqual(emitted(crouch_seq), [])

    def test_reclining_office_chair_with_stretched_legs_does_not_false_alarm(self):
        # Reproduces real office snapshot #221: sitting/standing then leaning back ~50 deg in a chair with legs extended.
        upright_same_spot = make_pose(
            head=(655, 165), shoulder=(655, 185), hip=(650, 245),
            height=175, width=70, knee=(615, 275), ankle=(595, 315),
        )
        recline = make_pose(
            head=(680, 215), shoulder=(670, 235), hip=(622, 273),
            height=145, width=135, knee=(585, 275), ankle=(555, 295),
        )
        seq = [
            (0.0, upright_same_spot),
            (0.6, recline),
            (1.2, recline),
            (1.8, recline),
            (2.4, recline),
        ]
        self.assertEqual(emitted(seq), [])

    def test_front_fall_with_mid_fall_shrinking_frames_still_triggers(self):
        # Reproduces fall-03: person collapses toward camera over ~1.2s while torso stays nearly vertical.
        stand_big = make_pose((160, 10), (160, 40), (162, 130), 238, 115, knee=(162, 185), ankle=(162, 235))
        mid_1 = make_pose((160, 70), (160, 88), (164, 150), 185, 114, knee=(164, 195))
        mid_2 = make_pose((160, 112), (160, 128), (164, 174), 141, 98, knee=(164, 200))
        floor = make_pose((160, 170), (162, 174), (178, 204), 85, 165, knee=(195, 210))
        seq = [
            (5.0, stand_big),
            (5.4, mid_1),
            (5.6, mid_2),
            (6.2, floor),
            (6.6, floor),
            (7.0, floor),
        ]
        self.assertEqual(emitted(seq), [6.2])

    def test_diagonal_and_inverted_corridor_fall_triggers_while_waist_bend_does_not(self):
        # Reproduces office-01 #36: lying diagonally along corridor (nearly square box 421x439)
        # with head toward/at hip level after standing.
        stand = make_pose((500, 120), (500, 165), (500, 285), 480, 165, knee=(500, 390), ankle=(500, 490))
        diag_floor = make_pose((460, 470), (485, 455), (555, 435), 439, 421, knee=(615, 385), ankle=(675, 340))
        seq_fall = [(0.0, stand), (0.6, diag_floor), (1.1, diag_floor), (1.5, diag_floor)]
        self.assertEqual(emitted(seq_fall), [0.6])

        # Deep waist bend to pick up an object from floor: head dips below hips (dy <= 0),
        # but hips stay near standing height (no hip drop) -> must NOT false alarm.
        waist_bend = make_pose((535, 330), (525, 315), (500, 295), 320, 180, knee=(500, 395), ankle=(500, 490))
        seq_bend = [(0.0, stand), (0.5, waist_bend), (1.0, waist_bend), (1.5, waist_bend)]
        self.assertEqual(emitted(seq_bend), [])

    def test_pending_tolerates_single_non_upright_jitter_frame(self):
        # At 8-10 FPS, one blurry non-horizontal jitter frame during pending hold must not cancel a real fall.
        stand = make_pose((500, 120), (500, 165), (500, 285), 480, 165, knee=(500, 390), ankle=(500, 490))
        floor = make_pose((460, 470), (485, 455), (555, 435), 439, 421, knee=(615, 385), ankle=(675, 340))
        jitter = make_pose((500, 380), (505, 405), (520, 445), 210, 150, knee=(545, 455))
        seq = [
            (0.0, stand),
            (0.4, floor),
            (0.6, floor),
            (0.8, jitter),   # single noisy frame mid-hold
            (1.0, floor),
            (1.2, floor),
        ]
        self.assertEqual(emitted(seq), [0.4])

    def test_static_sleeping_person_skeleton_flip_and_standing_horizontal_bend_do_not_false_alarm(self):
        # Reproduces office-02 #317 (12:42:17): person already sleeping under a blanket aligned vertically
        # with the camera; RTMPose briefly flips head/feet inside the exact same static bounding box.
        box = (120.0, 290.0, 210.0, 440.0)
        sleep_glitch_up = make_pose((165, 315), (165, 340), (165, 405), 150, 90, knee=(165, 425))
        sleep_glitch_up = Pose(sleep_glitch_up.shoulder, sleep_glitch_up.hip, 150, 90, box, sleep_glitch_up.joints)
        sleep_inverted = make_pose((170, 420), (168, 405), (162, 355), 150, 90, knee=(155, 315))
        sleep_inverted = Pose(sleep_inverted.shoulder, sleep_inverted.hip, 150, 90, box, sleep_inverted.joints)
        seq_sleep = [
            (0.0, sleep_glitch_up),
            (0.4, sleep_inverted),
            (0.8, sleep_inverted),
            (1.3, sleep_inverted),
        ]
        self.assertEqual(emitted(seq_sleep), [])

        # Reproduces office-01 #275 (12:35:52): standing person bends 90 deg at waist (wide horizontal torso)
        # while hips stay near standing height on straight legs -> must NOT trigger fall.
        stand = make_pose((740, 290), (735, 325), (725, 415), 240, 105, knee=(720, 470), ankle=(715, 520))
        bend_wide = make_pose((855, 415), (815, 405), (730, 425), 155, 195, knee=(725, 475), ankle=(715, 520))
        seq_bend = [(0.0, stand), (0.5, bend_wide), (1.0, bend_wide), (1.5, bend_wide)]
        self.assertEqual(emitted(seq_bend), [])
