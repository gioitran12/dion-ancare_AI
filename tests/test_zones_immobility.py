import unittest

from ancare.inference.fall import FallDetector
from ancare.inference.immobility import ImmobilityDetector
from ancare.inference.tracking import PersonTracker
from ancare.inference.zones import CameraZones
from tests.test_fall import COLLAPSED17, SEATED17, STAND17, make_pose


class CameraZonesAndSafetyNetTests(unittest.TestCase):
    def test_ignore_and_rest_zone_geometry(self):
        zones = CameraZones.from_dicts([
            {"name": "tv", "kind": "ignore", "points": [[0.0, 0.0], [0.3, 0.0], [0.3, 0.4], [0.0, 0.4]]},
            {"name": "bed", "kind": "rest", "points": [[0.5, 0.4], [0.95, 0.4], [0.95, 0.9], [0.5, 0.9]]},
        ])
        tv_person = make_pose((120, 120), (120, 140), (120, 190), 120, 50)
        bed_person = make_pose((700, 340), (720, 350), (780, 355), 50, 140)
        floor_person = make_pose((360, 420), (380, 425), (440, 430), 50, 140)

        self.assertTrue(zones.is_ignored(tv_person, 1000, 600))
        self.assertFalse(zones.is_ignored(floor_person, 1000, 600))
        self.assertTrue(zones.in_rest_zone(bed_person, 1000, 600))
        self.assertFalse(zones.in_rest_zone(floor_person, 1000, 600))

    def test_intentional_lying_in_rest_zone_suppresses_fall_and_immobility(self):
        det = FallDetector()
        imm = ImmobilityDetector(threshold_s=10.0)
        bed_lying = make_pose((40, 135), (45, 136), (105, 138), 48, 158)
        self.assertIsNone(det.update(0.0, STAND17, in_rest_zone=False))
        for step in range(1, 60):
            t = step * 0.25
            self.assertIsNone(det.update(t, bed_lying, in_rest_zone=True))
            self.assertIsNone(imm.update(t, bed_lying, in_rest_zone=True))

    def test_bed_to_floor_roll_fall_detected_while_normal_exit_is_ignored(self):
        bed_lying = make_pose((120, 120), (125, 122), (185, 124), 48, 150)
        floor_fallen = make_pose((115, 175), (120, 176), (180, 178), 48, 155)
        standing_exit = make_pose((150, 40), (150, 60), (152, 118), 165, 54)

        det = FallDetector()
        self.assertIsNone(det.update(0.0, bed_lying, in_rest_zone=True))
        self.assertIsNone(det.update(0.4, bed_lying, in_rest_zone=True))
        # Rolls off bed onto floor outside rest zone and stays horizontal >= 0.75s.
        self.assertIsNone(det.update(0.8, floor_fallen, in_rest_zone=False))
        self.assertIsNone(det.update(1.2, floor_fallen, in_rest_zone=False))
        self.assertEqual(det.update(1.6, floor_fallen, in_rest_zone=False), 0.8)

        # Getting out of bed standing upright must not alarm.
        det2 = FallDetector()
        det2.update(0.0, bed_lying, in_rest_zone=True)
        self.assertIsNone(det2.update(0.6, standing_exit, in_rest_zone=False))
        self.assertIsNone(det2.update(1.2, standing_exit, in_rest_zone=False))

    def test_vanishing_during_pending_does_not_fabricate_false_fall(self):
        # Prevents dim-room bending + stand-up occlusion (like adl-17) from emitting a false fall while unseen.
        tracker = PersonTracker(max_missed_s=1.2)
        tracker.update(0.0, [STAND17])
        self.assertIsNone(tracker.update(0.4, [COLLAPSED17])[0].onset)
        self.assertIsNone(tracker.update(0.6, [COLLAPSED17])[0].onset)
        self.assertEqual(tracker.update(0.8, []), [])
        self.assertEqual(tracker.update(1.3, []), [])
        # Reappearing upright cancels pending cleanly without emitting a fall.
        res = tracker.update(1.5, [STAND17])
        self.assertIsNone(res[0].onset)

    def test_slow_fall_caught_by_immobility_detector_outside_rest_zone(self):
        imm = ImmobilityDetector(threshold_s=10.0)
        floor_pose = make_pose((40, 145), (45, 146), (105, 148), 48, 158)
        emitted = []
        for step in range(60):
            t = step * 0.25
            onset = imm.update(t, floor_pose, in_rest_zone=False)
            if onset is not None:
                emitted.append(onset)
        self.assertEqual(emitted, [0.0])

    def test_immobility_ignores_upright_sitting_and_resets_on_occlusion_gap(self):
        imm = ImmobilityDetector(threshold_s=5.0)
        for step in range(40):
            self.assertIsNone(imm.update(step * 0.25, SEATED17, in_rest_zone=False))

        floor_pose = make_pose((40, 145), (45, 146), (105, 148), 48, 158)
        for step in range(15):
            self.assertIsNone(imm.update(step * 0.25, floor_pose, in_rest_zone=False))
        # Lost track / occlusion gap of 2.0s (> max_gap_s=1.5s) must reset immobility timer.
        self.assertIsNone(imm.update(5.6, floor_pose, in_rest_zone=False))
        self.assertIsNone(imm.update(8.0, floor_pose, in_rest_zone=False))

    def test_immobility_ignores_low_confidence_furniture_ghost_in_empty_room(self):
        # Empty-room rotated desk-row ghost with weak torso confidence must never trigger immobility.
        ghost = make_pose((400, 300), (450, 305), (720, 340), 520, 1028, score=0.35)
        imm = ImmobilityDetector(threshold_s=5.0)
        for step in range(40):
            self.assertIsNone(imm.update(step * 0.25, ghost, in_rest_zone=False))
