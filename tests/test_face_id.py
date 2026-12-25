"""Unit tests for two-tier subject identification (face lock + daily body Re-ID + conflict guard)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from uuid import uuid4

try:
    import numpy as np
    from ancare.inference.face_id import (
        SubjectMatcher,
        TrackIdentity,
        extract_body_descriptor,
        head_anchor_in_raw,
        head_roi_for_pose,
        is_frontal_face_row,
        select_best_face_row,
    )
    from ancare.inference.fall import Pose
    from ancare.inference.tracking import PersonTracker
    HAS_CV = True
except ImportError:
    HAS_CV = False


def _unit_vec(seed: int, dim: int = 128):
    rng = np.random.default_rng(seed)
    v = rng.normal(size=dim).astype(np.float32)
    return (v / np.linalg.norm(v)).tolist()


def _noisy_copy(base_vec, noise_scale: float, seed: int = 99):
    rng = np.random.default_rng(seed)
    v = np.asarray(base_vec, dtype=np.float32) + rng.normal(scale=noise_scale, size=len(base_vec)).astype(np.float32)
    return (v / np.linalg.norm(v)).tolist()


def _make_pose(cx=200.0, cy=200.0, w=80.0, h=180.0):
    box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    sh = (cx, cy - h * 0.25)
    hp = (cx, cy + h * 0.08)
    joints = [(cx, cy - h * 0.40, 0.85)] * 5  # nose/eyes/ears
    joints += [
        (cx - w * 0.25, sh[1], 0.9), (cx + w * 0.25, sh[1], 0.9),  # shoulders
        (cx - w * 0.30, cy - h * 0.05, 0.7), (cx + w * 0.30, cy - h * 0.05, 0.7),
        (cx - w * 0.30, cy + h * 0.05, 0.7), (cx + w * 0.30, cy + h * 0.05, 0.7),
        (cx - w * 0.20, hp[1], 0.9), (cx + w * 0.20, hp[1], 0.9),  # hips
        (cx - w * 0.20, cy + h * 0.28, 0.8), (cx + w * 0.20, cy + h * 0.28, 0.8),
        (cx - w * 0.20, cy + h * 0.45, 0.8), (cx + w * 0.20, cy + h * 0.45, 0.8),
    ]
    return Pose(sh, hp, h, w, box, tuple(joints))


@unittest.skipUnless(HAS_CV, "OpenCV/NumPy required")
class FaceIdTest(unittest.TestCase):
    def test_instant_and_two_hit_face_matching_and_conflict_resolution(self):
        s_a, s_b = uuid4(), uuid4()
        vec_a = _unit_vec(1)
        vec_b = _unit_vec(2)
        now = datetime.now(timezone.utc)
        matcher = SubjectMatcher()
        matcher.load_profiles([
            {
                "subject_id": s_a, "name": "Ông Hùng", "role": "monitored", "color": "#fbbf24",
                "face_embeddings": [vec_a], "daily_body_embedding": _unit_vec(10, 126),
                "daily_body_updated_at": now,
            },
            {
                "subject_id": s_b, "name": "Minh", "role": "caregiver", "color": "#60a5fa",
                "face_embeddings": [vec_b], "daily_body_embedding": _unit_vec(20, 126),
                "daily_body_updated_at": now - timedelta(hours=18),  # stale -> ignored
            },
        ])

        # Strong match locks immediately.
        ident = matcher.observe_face(1, 10.0, _noisy_copy(vec_a, 0.05, seed=7))
        self.assertIsNotNone(ident)
        self.assertEqual(ident.subject_id, s_a)
        self.assertEqual(ident.name, "Ông Hùng")
        self.assertEqual(ident.source, "face")

        # Moderate tilted match (exact cosine 0.37) requires 2 hits within confirm window.
        va = np.asarray(vec_a, dtype=np.float32)
        ortho = np.asarray(_unit_vec(99), dtype=np.float32)
        ortho = ortho - float(np.dot(ortho, va)) * va
        ortho = ortho / np.linalg.norm(ortho)
        v_mod = (0.37 * va + np.sqrt(1.0 - 0.37 ** 2) * ortho).tolist()
        self.assertIsNone(matcher.observe_face(2, 12.0, v_mod))
        ident2 = matcher.observe_face(2, 14.0, v_mod)
        self.assertIsNotNone(ident2)
        self.assertEqual(ident2.subject_id, s_a)

        # Frontal 5-landmark check accepts clean frontal faces and rejects extreme side profiles.
        frontal = [100, 100, 100, 120, 130, 140, 170, 140, 150, 165, 135, 190, 165, 190, 0.92]
        side_profile = [100, 100, 100, 120, 112, 140, 125, 142, 108, 165, 115, 190, 122, 190, 0.80]
        self.assertTrue(is_frontal_face_row(frontal))
        self.assertFalse(is_frontal_face_row(side_profile))

        # Fresh body match works for s_a; stale (>12h) body for s_b does NOT match.
        body_ok = matcher.observe_body(15.0, np.asarray(_unit_vec(10, 126), dtype=np.float32), now=now)
        self.assertIsNotNone(body_ok)
        self.assertEqual(body_ok.subject_id, s_a)
        self.assertEqual(body_ok.source, "body")
        self.assertIsNone(matcher.observe_body(15.0, np.asarray(_unit_vec(20, 126), dtype=np.float32), now=now))

        # Conflict resolution: face-locked track beats body-locked track for the same subject_id.
        tr_face = SimpleNamespace(number=1, visible=True, identity=ident)
        tr_body = SimpleNamespace(number=3, visible=True, identity=body_ok)
        matcher.resolve_conflicts([tr_face, tr_body])
        self.assertIsNotNone(tr_face.identity)
        self.assertIsNone(tr_body.identity)

    def test_head_roi_maps_to_2k_raw_and_body_descriptor_separates_colors(self):
        pose = _make_pose(cx=480.0, cy=270.0, w=90.0, h=200.0)
        roi = head_roi_for_pose(pose, frame_w=960, frame_h=540, raw_w=2560, raw_h=1440)
        self.assertIsNotNone(roi)
        x1, y1, x2, y2 = roi
        self.assertGreater(x2 - x1, 150)
        self.assertGreater(y2 - y1, 150)

        red_frame = np.zeros((540, 960, 3), dtype=np.uint8)
        red_frame[:, :] = (20, 30, 210)
        blue_frame = np.zeros((540, 960, 3), dtype=np.uint8)
        blue_frame[:, :] = (210, 40, 20)
        black_frame = np.zeros((540, 960, 3), dtype=np.uint8)
        black_frame[:, :] = (28, 28, 30)
        d_red1 = extract_body_descriptor(red_frame, pose)
        d_red2 = extract_body_descriptor(red_frame, pose)
        d_blue = extract_body_descriptor(blue_frame, pose)
        d_black = extract_body_descriptor(black_frame, pose)
        self.assertIsNotNone(d_red1)
        self.assertIsNone(d_black)  # plain black clothing must not produce ambiguous body Re-ID
        self.assertAlmostEqual(float(np.dot(d_red1, d_red2)), 1.0, places=4)
        self.assertLess(float(np.dot(d_red1, d_blue)), 0.45)

        # Direct UI track pinning binds the exact clicked track immediately.
        sid = uuid4()
        matcher = SubjectMatcher()
        matcher.load_profiles([{"subject_id": sid, "name": "Minh", "role": "monitored", "color": "#fbbf24", "face_embeddings": []}])
        tr1 = SimpleNamespace(number=29, visible=True, pose=pose, identity=None)
        tr2 = SimpleNamespace(number=30, visible=True, pose=_make_pose(cx=120.0, cy=270.0), identity=None)
        self.assertTrue(matcher.apply_pin([tr1, tr2], sid, 29, list(pose.box), 5.0))
        self.assertIsNotNone(tr1.identity)
        self.assertEqual(tr1.identity.source, "pin")
        self.assertIsNone(tr2.identity)

    def test_tracker_preserves_identity_and_stamps_activity_segments(self):
        sid = uuid4()
        pt = PersonTracker(max_missed_s=1.0, reid_window_s=5.0)
        p = _make_pose(cx=300.0, cy=260.0, w=90.0, h=120.0)  # compact seated box
        t0 = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)
        tracks = pt.update(1.0, [p], captured_at=t0)
        tracks[0].identity = TrackIdentity(sid, "Ông Hùng", "monitored", "#fbbf24", "face", 0.62, 1.0, 1.0)
        for step in range(1, 14):
            pt.update(1.0 + step * 0.25, [p], captured_at=t0 + timedelta(seconds=step * 0.25))
        flushed = pt.flush_all()
        self.assertTrue(any(seg.subject_id == sid for _, seg in flushed))

    def test_gps_presence_fusion_rules(self):
        s_mon, s_care = uuid4(), uuid4()
        vec_mon, vec_care = _unit_vec(11), _unit_vec(22)
        now = datetime.now(timezone.utc)
        matcher = SubjectMatcher()

        # 1. Confirmed AWAY blocks borderline face match & clears stale GPS lock.
        matcher.load_profiles([{
            "subject_id": s_mon, "name": "Ông Hùng", "role": "monitored", "color": "#fbbf24",
            "face_embeddings": [vec_mon],
            "presence_state": "away", "presence_confidence": 0.92,
            "presence_expires_at": now + timedelta(minutes=20),
        }])
        va = np.asarray(vec_mon, dtype=np.float32)
        ortho = np.asarray(_unit_vec(33), dtype=np.float32)
        ortho = ortho - float(np.dot(ortho, va)) * va
        ortho = ortho / np.linalg.norm(ortho)
        v_border = (0.47 * va + np.sqrt(1.0 - 0.47 ** 2) * ortho).tolist()
        self.assertIsNone(matcher.observe_face(1, 5.0, v_border, now=now))
        tr_stale = SimpleNamespace(
            number=1, visible=True, first_seen=0.0,
            identity=TrackIdentity(s_mon, "Ông Hùng", "monitored", "#fbbf24", "gps", 0.8, 1.0, None),
        )
        matcher.apply_presence_context([tr_stale], 5.0, now=now)
        self.assertIsNone(tr_stale.identity)

        # 2. JUST_ARRIVED + 2 unidentified people entering together -> must NOT guess!
        matcher.load_profiles([
            {
                "subject_id": s_mon, "name": "Ông Hùng", "role": "monitored", "color": "#fbbf24",
                "face_embeddings": [vec_mon],
                "presence_state": "just_arrived", "presence_confidence": 0.90,
                "presence_expires_at": now + timedelta(minutes=3),
            },
            {
                "subject_id": s_care, "name": "Con trai", "role": "caregiver", "color": "#60a5fa",
                "face_embeddings": [vec_care],
                "presence_state": "unknown",
            },
        ])
        tr_a = SimpleNamespace(number=10, visible=True, first_seen=1.0, identity=None)
        tr_b = SimpleNamespace(number=11, visible=True, first_seen=1.0, identity=None)
        matcher.apply_presence_context([tr_a, tr_b], 3.0, now=now)
        self.assertIsNone(tr_a.identity)
        self.assertIsNone(tr_b.identity)

        # 3. Once caregiver is face-verified, the sole remaining unidentified arrival cleanly resolves via GPS!
        tr_b.identity = TrackIdentity(s_care, "Con trai", "caregiver", "#60a5fa", "face", 0.72, 3.0, 3.0)
        matcher.apply_presence_context([tr_a, tr_b], 3.5, now=now)
        self.assertIsNotNone(tr_a.identity)
        self.assertEqual(tr_a.identity.subject_id, s_mon)
        self.assertEqual(tr_a.identity.source, "gps")

        # 4. Face ALWAYS beats GPS (forgot phone at home): caregiver face overwrites GPS lock.
        care_match = matcher.observe_face(10, 4.0, vec_care, now=now)
        self.assertIsNotNone(care_match)
        self.assertEqual(care_match.subject_id, s_care)
        self.assertEqual(care_match.source, "face")

    def test_head_roi_and_face_selector_reject_neighbor_faces(self):
        # Two coworkers close together: Track A head centered at (100, 100), Neighbor B at (175, 100).
        # Even if Neighbor B has a larger/higher-score face inside Track A's crop, Track A MUST pick
        # its own face (or return None if Track A's own face is hidden), NEVER Neighbor B's face!
        own_face = np.array([86, 82, 30, 38, 94, 96, 108, 96, 101, 104, 96, 112, 107, 112, 0.80], dtype=np.float32)
        neighbor_face = np.array([150, 72, 48, 56, 164, 92, 184, 92, 174, 104, 166, 116, 183, 116, 0.96], dtype=np.float32)

        chosen = select_best_face_row(
            np.stack([neighbor_face, own_face]),
            min_score=0.65,
            min_face_px=22,
            require_frontal=True,
            target_center=(100.0, 100.0),
            max_center_dist=52.0,
            other_centers=[(174.0, 100.0)],
        )
        self.assertIsNotNone(chosen)
        self.assertAlmostEqual(float(chosen[0]), 86.0, places=1)

        # When Track A is facing away (only Neighbor B's face visible in crop), must return None!
        only_neighbor = select_best_face_row(
            np.stack([neighbor_face]),
            min_score=0.65,
            min_face_px=22,
            require_frontal=True,
            target_center=(100.0, 100.0),
            max_center_dist=52.0,
            other_centers=[(174.0, 100.0)],
        )
        self.assertIsNone(only_neighbor)

        # 3/4 ceiling-angle face (nose_rx=0.86, eye_r=0.22, mouth_r=0.16) is accepted while 90-deg profile is rejected.
        three_quarter = [100, 100, 40, 50, 120, 116, 129, 117, 134, 127, 123, 136, 130, 136, 0.88]
        self.assertTrue(is_frontal_face_row(three_quarter))

        # Stray outlier ear keypoint snapped onto a neighbor must NOT blow up head ROI across desks.
        pose = _make_pose(cx=480.0, cy=270.0, w=80.0, h=140.0)
        bad_joints = list(pose.joints)
        bad_joints[4] = (620.0, 210.0, 0.70)  # stray right ear 140px away on neighbor
        noisy_pose = Pose(pose.shoulder, pose.hip, pose.height, pose.width, pose.box, tuple(bad_joints))
        roi = head_roi_for_pose(noisy_pose, frame_w=960, frame_h=540, raw_w=2560, raw_h=1440)
        anchor = head_anchor_in_raw(noisy_pose, frame_w=960, frame_h=540, raw_w=2560, raw_h=1440)
        self.assertIsNotNone(roi)
        self.assertIsNotNone(anchor)
        self.assertLess(roi[2] - roi[0], 340)
        self.assertAlmostEqual(anchor[0], 480.0 * (2560 / 960), delta=25.0)

    def test_simultaneous_multi_subject_recognition_and_no_weak_eviction(self):
        s_gioi, s_thuy, s_quan = uuid4(), uuid4(), uuid4()
        v_g, v_t, v_q = _unit_vec(101), _unit_vec(202), _unit_vec(303)
        matcher = SubjectMatcher()
        matcher.load_profiles([
            {"subject_id": s_gioi, "name": "Giỏi", "role": "monitored", "color": "#fbbf24", "face_embeddings": [v_g]},
            {"subject_id": s_thuy, "name": "Thuý", "role": "monitored", "color": "#f472b6", "face_embeddings": [v_t]},
            {"subject_id": s_quan, "name": "Quân", "role": "monitored", "color": "#a3e635", "face_embeddings": [v_q]},
        ])

        tr1 = SimpleNamespace(number=1, visible=True, identity=matcher.observe_face(1, 10.0, _noisy_copy(v_g, 0.04, 1)))
        tr2 = SimpleNamespace(number=2, visible=True, identity=matcher.observe_face(2, 10.0, _noisy_copy(v_t, 0.04, 2)))
        tr3 = SimpleNamespace(number=3, visible=True, identity=matcher.observe_face(3, 10.0, _noisy_copy(v_q, 0.04, 3)))
        matcher.resolve_conflicts([tr1, tr2, tr3])
        self.assertEqual([tr1.identity.name, tr2.identity.name, tr3.identity.name], ["Giỏi", "Thuý", "Quân"])

        # A newer weak match on another visible track MUST NOT evict an existing stronger face lock!
        tr_strong = SimpleNamespace(
            number=10, visible=True,
            identity=TrackIdentity(s_gioi, "Giỏi", "monitored", "#fbbf24", "face", 0.68, 10.0, 10.0),
        )
        tr_weak_newer = SimpleNamespace(
            number=11, visible=True,
            identity=TrackIdentity(s_gioi, "Giỏi", "monitored", "#fbbf24", "face", 0.37, 15.0, 15.0),
        )
        matcher.resolve_conflicts([tr_strong, tr_weak_newer])
        self.assertIsNotNone(tr_strong.identity)
        self.assertIsNone(tr_weak_newer.identity)

    def test_multi_sample_consensus_blocks_noisy_cctv_outlier_false_matches(self):
        # Reproduce Quân bug: 1 crisp portrait + 1 noisy distant CCTV crop.
        # A stranger matching the noisy CCTV crop at 0.48 while disagreeing with the crisp portrait (0.00)
        # MUST NOT trigger a false identity lock!
        sid = uuid4()
        clean = np.asarray(_unit_vec(701), dtype=np.float32)
        ortho = np.asarray(_unit_vec(702), dtype=np.float32)
        ortho = ortho - float(np.dot(ortho, clean)) * clean
        ortho = ortho / np.linalg.norm(ortho)
        # Noisy CCTV sample with only 0.30 similarity to the crisp portrait.
        noisy_cctv = 0.30 * clean + np.sqrt(1.0 - 0.30 ** 2) * ortho
        noisy_cctv = noisy_cctv / np.linalg.norm(noisy_cctv)

        matcher = SubjectMatcher()
        matcher.load_profiles([{
            "subject_id": sid, "name": "Quân", "role": "monitored", "color": "#a3e635",
            "face_embeddings": [clean.tolist(), noisy_cctv.tolist()],
        }])

        # Stranger aligned with the noisy CCTV direction (0.00 sim to clean portrait, ~0.48 to noisy_cctv).
        ortho2 = np.asarray(_unit_vec(703), dtype=np.float32)
        ortho2 = ortho2 - float(np.dot(ortho2, clean)) * clean
        ortho2 = ortho2 - float(np.dot(ortho2, ortho)) * ortho
        ortho2 = ortho2 / np.linalg.norm(ortho2)
        stranger = 0.50 * ortho + np.sqrt(1.0 - 0.50 ** 2) * ortho2
        stranger = stranger / np.linalg.norm(stranger)
        self.assertIsNone(matcher.observe_face(50, 1.0, stranger))
        self.assertIsNone(matcher.observe_face(50, 2.0, stranger))

        # Meanwhile, the real person (matches both clean & noisy_cctv) still locks immediately!
        real_q = 0.55 * clean + 0.35 * noisy_cctv
        real_q = real_q / np.linalg.norm(real_q)
        ident = matcher.observe_face(51, 3.0, real_q)
        self.assertIsNotNone(ident)
        self.assertEqual(ident.name, "Quân")


if __name__ == "__main__":
    unittest.main()
