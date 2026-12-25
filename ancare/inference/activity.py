"""Activity recognition v2 (standing, walking, sitting, bending, lying, resting) from COCO-17 poses.

Uses perspective-resilient joint angles, in-box joint validation, dead-band hysteresis between
adjacent postures (eliminating SIT <-> STAND flicker behind desks), stride-aware walking detection,
and frame-rate-independent temporal confirmation.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import acos, degrees, hypot
from uuid import UUID, uuid4

from .fall import HEAD_JOINTS, _mean_joint

ACTIVITIES = frozenset({"standing", "walking", "sitting", "bending", "lying", "resting"})
KNEE_JOINTS = (13, 14)
ANKLE_JOINTS = (15, 16)
LEG_SIDES = ((5, 11, 13, 15), (6, 12, 14, 16))


@dataclass(frozen=True)
class ActivitySegment:
    segment_id: UUID
    activity: str
    in_rest_zone: bool
    started_t: float
    ended_t: float
    started_at: datetime | None
    ended_at: datetime | None
    transition_from: str | None = None
    subject_id: UUID | None = None

    @property
    def duration_s(self) -> float:
        return max(0.0, self.ended_t - self.started_t)


def _joint_angle_deg(a, b, c) -> float | None:
    """Interior angle ABC in degrees (180 = straight, 90 = right-angle fold)."""
    ba_x, ba_y = a[0] - b[0], a[1] - b[1]
    bc_x, bc_y = c[0] - b[0], c[1] - b[1]
    n1 = hypot(ba_x, ba_y)
    n2 = hypot(bc_x, bc_y)
    if n1 < 1e-3 or n2 < 1e-3:
        return None
    cos_val = max(-1.0, min(1.0, (ba_x * bc_x + ba_y * bc_y) / (n1 * n2)))
    return degrees(acos(cos_val))


def _visible_joint(joints, indices, max_y: float | None, min_score: float = 0.30):
    """Confidence-weighted midpoint for lower-body joints inside the person bounding box."""
    pts = [
        joints[i]
        for i in indices
        if i < len(joints) and joints[i][2] >= min_score and (max_y is None or joints[i][1] <= max_y)
    ]
    if not pts:
        return None
    total = sum(p[2] for p in pts)
    return (sum(p[0] * p[2] for p in pts) / total, sum(p[1] * p[2] for p in pts) / total)


def classify_posture(
    pose,
    speed_per_torso: float = 0.0,
    prev_activity: str | None = None,
    in_rest_zone: bool = False,
    stride_speed: float = 0.0,
) -> str:
    """Classify one pose sample into standing, walking, sitting, bending, lying, or resting."""
    dx = abs(pose.hip[0] - pose.shoulder[0])
    dy = pose.hip[1] - pose.shoulder[1]
    torso = max(hypot(dx, dy), 1.0)
    has_joints = len(pose.joints) >= 17
    head = _mean_joint(pose.joints, HEAD_JOINTS) if has_joints else None

    box_y2 = pose.box[3] if pose.box is not None else None
    max_joint_y = (box_y2 + 0.18 * torso) if box_y2 is not None else None
    below_hip = ((box_y2 - pose.hip[1]) / torso) if box_y2 is not None else None

    knees = _visible_joint(pose.joints, KNEE_JOINTS, max_joint_y) if has_joints else None
    ankles = _visible_joint(pose.joints, ANKLE_JOINTS, max_joint_y) if has_joints else None

    hip_angles: list[float] = []
    knee_angles: list[float] = []
    if has_joints:
        for s_i, h_i, k_i, a_i in LEG_SIDES:
            s, h_, k, a = pose.joints[s_i], pose.joints[h_i], pose.joints[k_i], pose.joints[a_i]
            k_ok = k[2] >= 0.30 and (max_joint_y is None or k[1] <= max_joint_y)
            a_ok = a[2] >= 0.30 and (max_joint_y is None or a[1] <= max_joint_y)
            if s[2] >= 0.30 and h_[2] >= 0.30 and k_ok:
                ang = _joint_angle_deg(s, h_, k)
                if ang is not None:
                    hip_angles.append(ang)
            if h_[2] >= 0.30 and k_ok and a_ok:
                ang = _joint_angle_deg(h_, k, a)
                if ang is not None:
                    knee_angles.append(ang)

    # 1. Standing waist bend (picking up an object from floor): legs stay vertical/extended
    # while torso pitches deeply forward (dx >= 0.70*dy or dy <= 0.35*torso). Evaluate BEFORE lying
    # so leaning over with straight standing legs classifies cleanly as bending instead of lying.
    if has_joints and knees is not None and ankles is not None:
        full_leg_dy = ankles[1] - pose.hip[1]
        shin_dy = ankles[1] - knees[1]
        legs_standing = (
            full_leg_dy >= 0.92 * torso
            and shin_dy >= 0.38 * torso
            and (not knee_angles or max(knee_angles) >= 132.0)
        )
        steep_bend = (
            dy <= 0.50 * torso
            or dx >= 0.72 * max(dy, 1.0)
            or (head is not None and (pose.hip[1] - head[1]) <= 0.78 * torso)
        )
        if legs_standing and steep_bend and pose.height >= 0.90 * pose.width:
            return "bending"

    # 2. Lying / Resting: inverted or horizontal torso, or head collapsed to hip height on flat body.
    is_lying = False
    if dy <= 0 and (
        pose.width >= 0.85 * pose.height
        or (head is not None and (pose.hip[1] - head[1]) <= 0.35 * torso)
    ):
        is_lying = True
    elif dx > 1.35 * max(dy, 0.0) and pose.width > 1.02 * pose.height:
        if head is None or (pose.hip[1] - head[1]) <= 0.80 * torso:
            is_lying = True
    elif (
        head is not None
        and (pose.hip[1] - head[1]) <= 0.30 * torso
        and dy <= 0.45 * torso
        and pose.width >= 0.90 * pose.height
    ):
        is_lying = True

    if is_lying:
        return "resting" if in_rest_zone else "lying"

    # Walking hysteresis thresholds: easier to stay walking than to enter walking from sitting/standing.
    walk_enter = 0.28 if prev_activity != "sitting" else 0.36
    walk_thresh = 0.16 if prev_activity == "walking" else walk_enter
    effective_walk = max(speed_per_torso, stride_speed * 0.85 if speed_per_torso >= 0.14 else 0.0)

    # 3. Sitting vs Standing/Walking with dead-band hysteresis to stop SIT <-> STAND flicker.
    was_sitting = prev_activity == "sitting"
    if has_joints:
        if knees is not None:
            thigh_dx = abs(knees[0] - pose.hip[0])
            thigh_dy = knees[1] - pose.hip[1]
            # Dead-band hysteresis on thigh vertical ratio & full leg span.
            thigh_sit_limit = 0.48 if was_sitting else 0.40
            leg_sit_limit = 0.98 if was_sitting else 0.90
            dx_ratio_limit = 0.68 if was_sitting else 0.75

            if thigh_dy < thigh_sit_limit * torso or thigh_dx > dx_ratio_limit * max(thigh_dy, 1.0):
                return "sitting"
            if hip_angles and knee_angles and max(hip_angles) < 130.0 and max(knee_angles) < 135.0:
                return "sitting"
            if ankles is not None:
                full_leg_dy = ankles[1] - pose.hip[1]
                shin_dy = ankles[1] - knees[1]
                if full_leg_dy < leg_sit_limit * torso:
                    return "sitting"
                if shin_dy < 0.25 * torso and knee_angles and max(knee_angles) < 130.0:
                    return "sitting"
            else:
                if hip_angles and max(hip_angles) < 125.0 and thigh_dy < 0.56 * torso:
                    return "sitting"
                bh_lim = 0.82 if was_sitting else 0.70
                if below_hip is not None and below_hip < bh_lim and pose.height < 1.65 * pose.width:
                    return "sitting"
        else:
            # Lower body occluded behind desk/monitor (no knees inside box):
            # Hysteresis dead-band around desk boundary (0.85 -> 1.02) kills desk SIT <-> STAND oscillation!
            bh_lim = 1.02 if was_sitting else 0.85
            ar_lim = 2.08 if was_sitting else 1.92
            # Require strong sustained traversal across the frame (not merely leaning/turning in a chair).
            desk_walk_enter = 0.58 if (below_hip is not None and below_hip < bh_lim) else walk_enter
            if effective_walk >= desk_walk_enter:
                return "walking"
            if below_hip is not None and below_hip < bh_lim and pose.height < ar_lim * pose.width:
                return "sitting"
            if pose.height <= (1.45 if was_sitting else 1.35) * pose.width:
                return "sitting"
    elif pose.height <= (1.38 if was_sitting else 1.30) * pose.width:
        return "sitting"

    # 4. Walking vs Standing
    if effective_walk >= walk_thresh:
        return "walking"
    return "standing"


class ActivityTracker:
    """Frame-rate-independent temporal debouncer & segment builder for one tracked person."""

    def __init__(
        self,
        confirm_samples: int = 3,
        confirm_s: float = 0.40,
        checkpoint_s: float = 30.0,
        min_persist_s: float = 1.0,
    ):
        self.confirm_samples = max(1, int(confirm_samples))
        self.confirm_s = float(confirm_s)
        self.checkpoint_s = float(checkpoint_s)
        self.min_persist_s = float(min_persist_s)
        self.current: str | None = None
        self.current_rest: bool = False
        self.segment_id: UUID | None = None
        self.started_t: float | None = None
        self.started_at: datetime | None = None
        self.last_t: float | None = None
        self.last_at: datetime | None = None
        self.last_persisted_t: float | None = None
        self.transition_from: str | None = None
        self._candidate: str | None = None
        self._candidate_count: int = 0
        self._candidate_since: float | None = None
        self._motion_history: list[tuple[float, float, float, float]] = []
        self._ankle_history: list[tuple[float, float]] = []

    def _speeds(self, t: float, pose) -> tuple[float, float]:
        cx, cy = pose.center
        self._motion_history.append((t, cx, cy, pose.height))
        self._motion_history = [m for m in self._motion_history if 0.0 <= t - m[0] <= 0.85]
        torso = max(hypot(pose.hip[0] - pose.shoulder[0], pose.hip[1] - pose.shoulder[1]), 1.0)

        # Ankle separation oscillation helps detect walking even at oblique camera angles.
        stride_speed = 0.0
        if len(pose.joints) >= 17 and pose.joints[15][2] >= 0.30 and pose.joints[16][2] >= 0.30:
            sep = hypot(pose.joints[15][0] - pose.joints[16][0], pose.joints[15][1] - pose.joints[16][1]) / torso
            self._ankle_history.append((t, sep))
            self._ankle_history = [a for a in self._ankle_history if 0.0 <= t - a[0] <= 0.85]
            if len(self._ankle_history) >= 3:
                seps = [a[1] for a in self._ankle_history]
                dt_a = self._ankle_history[-1][0] - self._ankle_history[0][0]
                if dt_a >= 0.25:
                    stride_speed = (max(seps) - min(seps)) / dt_a

        if len(self._motion_history) < 2:
            return 0.0, stride_speed
        t0, x0, _, h0 = self._motion_history[0]
        dt = t - t0
        if dt < 0.15:
            return 0.0, stride_speed
        net_dx = abs(cx - x0) / torso
        # Require meaningful net horizontal traversal (>= 0.22 torso) so micro-shifts/turns in a chair stay stationary.
        horiz_speed = (net_dx / dt) if net_dx >= 0.22 else 0.0
        depth_speed = 0.0
        if self.current in {"standing", "walking"} and h0 > 0:
            depth_speed = abs(pose.height - h0) / (dt * h0)
        return max(horiz_speed, depth_speed * 1.4), stride_speed

    def _snapshot(self) -> ActivitySegment | None:
        if self.current is None or self.segment_id is None or self.started_t is None or self.last_t is None:
            return None
        if (self.last_t - self.started_t) < self.min_persist_s:
            return None
        return ActivitySegment(
            segment_id=self.segment_id,
            activity=self.current,
            in_rest_zone=self.current_rest,
            started_t=self.started_t,
            ended_t=self.last_t,
            started_at=self.started_at,
            ended_at=self.last_at,
            transition_from=self.transition_from,
        )

    def _start_segment(self, activity: str, in_rest_zone: bool, t: float, captured_at: datetime | None, prev: str | None):
        self.current = activity
        self.current_rest = in_rest_zone
        self.segment_id = uuid4()
        self.started_t = t
        self.started_at = captured_at
        self.last_t = t
        self.last_at = captured_at
        self.last_persisted_t = t
        self.transition_from = prev
        self._candidate = None
        self._candidate_count = 0
        self._candidate_since = None

    def update(self, t: float, pose, captured_at: datetime | None = None, in_rest_zone: bool = False) -> list[ActivitySegment]:
        """Update with one visible observation; returns segments ready to upsert into storage."""
        if pose is None or pose.height <= 0:
            return self.flush()
        if self.last_t is not None and not 0 < t - self.last_t <= 1.8:
            flushed = self.flush()
            self._motion_history = []
            self._ankle_history = []
        else:
            flushed = []

        speed, stride_speed = self._speeds(t, pose)
        raw = classify_posture(
            pose,
            speed_per_torso=speed,
            prev_activity=self.current,
            in_rest_zone=in_rest_zone,
            stride_speed=stride_speed,
        )

        if self.current is None:
            self._start_segment(raw, in_rest_zone, t, captured_at, prev=None)
            return flushed

        if raw == self.current and in_rest_zone == self.current_rest:
            self._candidate = None
            self._candidate_count = 0
            self._candidate_since = None
            self.last_t = t
            self.last_at = captured_at
            if self.last_persisted_t is not None and (t - self.last_persisted_t) >= self.checkpoint_s:
                seg = self._snapshot()
                if seg is not None:
                    self.last_persisted_t = t
                    flushed.append(seg)
            return flushed

        # Candidate label or rest-zone change: require BOTH confirm_samples and elapsed confirm_s
        # so 8-10 FPS streams stay just as steady as 5 FPS streams.
        cand_key = f"{raw}:{int(in_rest_zone)}"
        if self._candidate == cand_key:
            self._candidate_count += 1
        else:
            self._candidate = cand_key
            self._candidate_count = 1
            self._candidate_since = t

        min_span = 0.28 if raw in {"lying", "resting"} else self.confirm_s
        elapsed_cand = (t - self._candidate_since) if self._candidate_since is not None else 0.0
        if self._candidate_count >= self.confirm_samples and elapsed_cand + 1e-6 >= min_span:
            prev_activity = self.current
            seg = self._snapshot()
            if seg is not None:
                flushed.append(seg)
            back_t = max(self.started_t or t, self._candidate_since or t)
            back_at = (
                captured_at - timedelta(seconds=max(0.0, t - back_t))
                if captured_at is not None
                else None
            )
            self._start_segment(raw, in_rest_zone, back_t, back_at, prev=prev_activity if raw != prev_activity else None)
            self.last_t = t
            self.last_at = captured_at
        else:
            self.last_t = t
            self.last_at = captured_at
        return flushed

    def flush(self) -> list[ActivitySegment]:
        """Close the current open segment (e.g., on track expiry, occlusion, EOF, or shutdown)."""
        seg = self._snapshot()
        self.current = None
        self.current_rest = False
        self.segment_id = None
        self.started_t = None
        self.started_at = None
        self.last_t = None
        self.last_at = None
        self.last_persisted_t = None
        self.transition_from = None
        self._candidate = None
        self._candidate_count = 0
        self._candidate_since = None
        self._motion_history = []
        self._ankle_history = []
        return [seg] if seg is not None else []
