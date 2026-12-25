"""Short-lived per-camera identities with adaptive EMA smoothing and stationary re-association."""
from dataclasses import dataclass, field, replace
from datetime import datetime
from math import dist, hypot
from typing import Any

from .activity import ActivitySegment, ActivityTracker
from .fall import FallDetector, Pose
from .immobility import ImmobilityDetector


def _box_iou(a, b):
    if a is None or b is None:
        return 0.0
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def _adaptive_alpha(dx: float, dy: float, scale: float) -> float:
    """Low alpha (0.35) suppresses micro-jitter when still; high alpha (0.85) eliminates lag on fast motion."""
    rel = hypot(dx, dy) / max(scale, 1.0)
    if rel <= 0.05:
        return 0.35
    if rel >= 0.22:
        return 0.85
    return 0.35 + (rel - 0.05) / 0.17 * 0.50


def smooth_pose(prev: Pose | None, curr: Pose) -> Pose:
    """Adaptive EMA smoother for display skeletons and activity stability (FallDetector keeps raw pose)."""
    if prev is None or len(prev.joints) != len(curr.joints):
        return curr
    scale = max(curr.width, curr.height, 1.0)
    a_sh = _adaptive_alpha(curr.shoulder[0] - prev.shoulder[0], curr.shoulder[1] - prev.shoulder[1], scale)
    a_hp = _adaptive_alpha(curr.hip[0] - prev.hip[0], curr.hip[1] - prev.hip[1], scale)
    sh = (prev.shoulder[0] + a_sh * (curr.shoulder[0] - prev.shoulder[0]),
          prev.shoulder[1] + a_sh * (curr.shoulder[1] - prev.shoulder[1]))
    hp = (prev.hip[0] + a_hp * (curr.hip[0] - prev.hip[0]),
          prev.hip[1] + a_hp * (curr.hip[1] - prev.hip[1]))

    if prev.box is not None and curr.box is not None:
        a_bx = _adaptive_alpha(curr.center[0] - prev.center[0], curr.center[1] - prev.center[1], scale)
        box = tuple(prev.box[i] + a_bx * (curr.box[i] - prev.box[i]) for i in range(4))
        w = max(1.0, box[2] - box[0])
        h = max(1.0, box[3] - box[1])
    else:
        box, w, h = curr.box, curr.width, curr.height

    if curr.joints:
        joints = []
        for (px, py, ps), (cx, cy, cs) in zip(prev.joints, curr.joints):
            if ps >= 0.25 and cs >= 0.25:
                aj = _adaptive_alpha(cx - px, cy - py, scale)
                joints.append((px + aj * (cx - px), py + aj * (cy - py), ps + 0.5 * (cs - ps)))
            else:
                joints.append((cx, cy, cs))
        smoothed_joints = tuple(joints)
    else:
        smoothed_joints = ()
    return Pose(sh, hp, h, w, box, smoothed_joints)


@dataclass
class Track:
    number: int
    pose: Pose
    detector: FallDetector
    display_pose: Pose | None = None
    immobility: ImmobilityDetector = field(default_factory=ImmobilityDetector)
    activity: ActivityTracker = field(default_factory=ActivityTracker)
    onset: float | None = None
    immobility_onset: float | None = None
    first_seen: float = 0.0
    last_seen: float = 0.0
    missed: int = 0
    visible: bool = True
    in_rest_zone: bool = False
    identity: Any = None
    last_face_probe_t: float = -999.0
    last_body_probe_t: float = -999.0
    last_body_anchor_t: float = -999.0

    def __post_init__(self):
        if self.display_pose is None:
            self.display_pose = self.pose

    @property
    def current_activity(self) -> str | None:
        return self.activity.current


class PersonTracker:
    def __init__(self, max_missed_s=2.0, immobility_seconds=30.0, reid_window_s=5.0):
        self.tracks: list[Track] = []
        self.next_id = 1
        self.timestamp = None
        self.max_missed_s = max_missed_s
        self.immobility_seconds = float(immobility_seconds)
        self.reid_window_s = float(reid_window_s)
        self.ready_segments: list[tuple[int, ActivitySegment]] = []
        # Recently expired stationary tracks: (number, last_seen, center, size, identity) for clean desk re-ID.
        self._expired: list[tuple[int, float, tuple[float, float], float, Any]] = []

    def _emit_segment(self, track: Track, seg: ActivitySegment) -> None:
        ident = track.identity
        if ident is not None and seg.subject_id is None:
            seg = replace(seg, subject_id=ident.subject_id)
        self.ready_segments.append((track.number, seg))

    @property
    def recent_poses(self):
        """Poses eligible for localized rotated fall recovery.

        High-risk tracks (standing/walking/bending/lying or pending fall) stay eligible up to 4 missed
        samples; stationary seated desk workers only probe once (missed <= 1) so routine monitor
        occlusion in a busy office does not trigger continuous rotated YOLOX scans.
        """
        result = []
        for track in self.tracks:
            high_risk = track.current_activity != "sitting" or track.detector.pending is not None
            if track.missed <= (4 if high_risk else 1):
                result.append(track.pose)
        return result

    @property
    def reusable_seated_poses(self):
        """Visible, stable seated tracks eligible for alternating-frame pose reuse when box IoU >= 0.88."""
        return [
            (track.number, track.pose)
            for track in self.tracks
            if (
                track.visible
                and track.current_activity == "sitting"
                and track.detector.pending is None
                and not track.detector.latched
                and not track.immobility.latched
            )
        ]

    def drain_segments(self) -> list[tuple[int, ActivitySegment]]:
        """Return and clear activity segments ready to be upserted into storage."""
        items = self.ready_segments
        self.ready_segments = []
        return items

    def flush_all(self) -> list[tuple[int, ActivitySegment]]:
        """Flush all open activity segments (called on stream EOF or clean shutdown)."""
        for track in self.tracks:
            for seg in track.activity.flush():
                self._emit_segment(track, seg)
        return self.drain_segments()

    def _allocate_id(self, timestamp: float, pose: Pose) -> tuple[int, Any]:
        """Reuse a recently expired track ID (and identity) if a person reappears in the same desk/seat spot."""
        self._expired = [e for e in self._expired if 0 < timestamp - e[1] <= self.reid_window_s]
        p_size = max(pose.width, pose.height, 1.0)
        best_idx = None
        best_dist = 0.45
        for idx, (num, _, center, size, _ident) in enumerate(self._expired):
            ratio = p_size / max(size, 1.0)
            if not (0.60 <= ratio <= 1.65):
                continue
            d = dist(pose.center, center) / max(size, p_size, 1.0)
            if d < best_dist:
                best_dist = d
                best_idx = idx
        if best_idx is not None:
            reused_num, _, _, _, reused_ident = self._expired.pop(best_idx)
            # Only carry over face/pin identity when reappearing in almost the exact same seat
            # so a closely seated neighbor never inherits an expired track's identity.
            return reused_num, (reused_ident if best_dist <= 0.30 else None)
        num = self.next_id
        self.next_id += 1
        return num, None

    def update(self, timestamp, poses, rest_flags=None, captured_at: datetime | None = None):
        if self.timestamp is None or not 0 < timestamp - self.timestamp <= self.max_missed_s:
            for track in self.tracks:
                for seg in track.activity.flush():
                    self._emit_segment(track, seg)
            self.tracks = []
            self._expired = []
        self.timestamp = timestamp
        if rest_flags is None:
            rest_flags = [False] * len(poses)

        by_pose = [[] for _ in poses]
        by_track = [[] for _ in self.tracks]
        pairs = []
        for j, pose in enumerate(poses):
            for i, track in enumerate(self.tracks):
                dt = timestamp - track.last_seen
                if not 0 < dt <= self.max_missed_s:
                    continue
                previous = track.pose
                size = max(previous.height, previous.width, 1.0)
                size_ratio = max(pose.height, pose.width) / size
                area_ratio = (pose.height * pose.width) / max(previous.height * previous.width, 1.0)
                d = dist(previous.center, pose.center) / size
                descending_fall = (
                    pose.center[1] > previous.center[1]
                    and (pose.width > pose.height or pose.height < 0.72 * previous.height)
                )
                min_ratio = 0.30 if descending_fall else 0.40
                base_dist = 1.35 if descending_fall else 0.95
                cap_dist = 1.75 if descending_fall else 1.30
                max_dist = min(cap_dist, base_dist + 0.30 * max(0.0, dt - 0.20))
                if min_ratio <= size_ratio <= 2.0 and area_ratio <= 3.8 and d <= max_dist:
                    iou = _box_iou(previous.box, pose.box)
                    cost = d - 0.35 * iou + 0.05 * track.missed
                    by_pose[j].append((cost, i))
                    by_track[i].append((cost, j))
                    pairs.append((cost, i, j))

        def ambiguous(candidates, chosen_cost):
            options = sorted(candidates)
            return len(options) > 1 and (options[1][0] - chosen_cost) < 0.12

        matched_tracks = {}
        matched_poses = set()
        for cost, i, j in sorted(pairs):
            if i in matched_tracks or j in matched_poses:
                continue
            if ambiguous(by_pose[j], cost) and ambiguous(by_track[i], cost):
                continue
            matched_tracks[i] = j
            matched_poses.add(j)

        output = []
        retained = []
        for i, track in enumerate(self.tracks):
            if i in matched_tracks:
                j = matched_tracks[i]
                pose = poses[j]
                in_rest = bool(rest_flags[j])
                track.pose = pose
                track.display_pose = smooth_pose(track.display_pose, pose)
                track.last_seen = timestamp
                track.missed = 0
                track.visible = True
                track.in_rest_zone = in_rest
                # FallDetector & ImmobilityDetector receive raw unlagged pose; ActivityTracker uses smoothed pose.
                track.onset = track.detector.update(timestamp, pose, in_rest_zone=in_rest)
                track.immobility_onset = track.immobility.update(timestamp, pose, in_rest_zone=in_rest)
                for seg in track.activity.update(timestamp, track.display_pose, captured_at=captured_at, in_rest_zone=in_rest):
                    self._emit_segment(track, seg)
                output.append(track)
                retained.append(track)
            elif 0 < timestamp - track.last_seen <= self.max_missed_s:
                track.missed += 1
                track.visible = False
                track.onset = None
                track.immobility_onset = None
                retained.append(track)
            else:
                # Check seated stability BEFORE flush() clears track.activity.current and started_t.
                was_stable_seat = (
                    track.activity.current == "sitting"
                    and track.activity.started_t is not None
                    and (track.last_seen - track.activity.started_t) >= 2.0
                )
                for seg in track.activity.flush():
                    self._emit_segment(track, seg)
                if self.reid_window_s > 0 and was_stable_seat:
                    self._expired.append((
                        track.number,
                        track.last_seen,
                        track.pose.center,
                        max(track.pose.width, track.pose.height, 1.0),
                        track.identity,
                    ))
                    if len(self._expired) > 12:
                        self._expired = self._expired[-12:]

        for j, pose in enumerate(poses):
            if j in matched_poses:
                continue
            in_rest = bool(rest_flags[j])
            track_num, reused_ident = self._allocate_id(timestamp, pose)
            track = Track(
                track_num,
                pose,
                FallDetector(),
                display_pose=pose,
                immobility=ImmobilityDetector(threshold_s=self.immobility_seconds),
                activity=ActivityTracker(),
                first_seen=timestamp,
                last_seen=timestamp,
                missed=0,
                visible=True,
                in_rest_zone=in_rest,
                identity=reused_ident,
            )
            track.onset = track.detector.update(timestamp, pose, in_rest_zone=in_rest)
            track.immobility_onset = track.immobility.update(timestamp, pose, in_rest_zone=in_rest)
            for seg in track.activity.update(timestamp, track.display_pose, captured_at=captured_at, in_rest_zone=in_rest):
                self._emit_segment(track, seg)
            output.append(track)
            retained.append(track)

        self.tracks = retained
        return output
