"""Prolonged immobility detector on abnormal/floor posture outside rest zones.

Strictly separates visible stillness from occlusion/lost-track gaps: any detection gap
exceeding max_gap_s resets stillness so a person leaving the room never triggers an alert.
"""
from math import hypot

from .fall import HEAD_JOINTS, _mean_joint


def _abnormal_low_posture(pose) -> bool:
    """True when a coherent human pose is horizontal, inverted, or head is near/below hip level."""
    if len(pose.joints) >= 17:
        valid_count = sum(1 for _, _, s in pose.joints if s >= 0.30)
        sh_max = max(pose.joints[5][2], pose.joints[6][2])
        hp_max = max(pose.joints[11][2], pose.joints[12][2])
        if valid_count < 6 or sh_max < 0.40 or hp_max < 0.40:
            return False
    dx = abs(pose.hip[0] - pose.shoulder[0])
    dy = pose.hip[1] - pose.shoulder[1]
    torso = max(hypot(dx, dy), 1.0)
    if dy <= 0:
        return True
    if dx > 1.35 * dy and pose.width > 1.02 * pose.height:
        return True
    if len(pose.joints) >= 17:
        head = _mean_joint(pose.joints, HEAD_JOINTS)
        if head is not None and (pose.hip[1] - head[1]) <= 0.45 * torso and dy <= 0.65 * torso:
            return True
    return False


class ImmobilityDetector:
    """Emits onset timestamp once when a visible person stays still in abnormal posture outside rest zones."""

    def __init__(self, threshold_s: float = 30.0, max_gap_s: float = 1.5):
        self.threshold_s = float(threshold_s)
        self.max_gap_s = float(max_gap_s)
        self.still_since: float | None = None
        self.anchor_pos: tuple[float, float] | None = None
        self.last_t: float | None = None
        self.latched: bool = False

    def reset(self):
        self.still_since = None
        self.anchor_pos = None
        self.last_t = None
        self.latched = False

    def elapsed(self, t: float) -> float:
        if self.still_since is None:
            return 0.0
        return max(0.0, t - self.still_since)

    def update(self, t: float, pose, in_rest_zone: bool = False) -> float | None:
        if pose is None or pose.height <= 0:
            self.reset()
            return None
        if self.last_t is not None and not 0 < t - self.last_t <= self.max_gap_s:
            self.reset()
        self.last_t = t

        if in_rest_zone or not _abnormal_low_posture(pose):
            self.still_since = None
            self.anchor_pos = None
            self.latched = False
            return None

        cx, cy = pose.center
        size = max(pose.width, pose.height, 1.0)
        if self.still_since is None or self.anchor_pos is None:
            self.still_since = t
            self.anchor_pos = (cx, cy)
            return None

        # Movement beyond 15% of body span resets stillness anchor (person is actively repositioning).
        if hypot(cx - self.anchor_pos[0], cy - self.anchor_pos[1]) > 0.15 * size:
            self.still_since = t
            self.anchor_pos = (cx, cy)
            self.latched = False
            return None

        if not self.latched and (t - self.still_since) >= self.threshold_s:
            self.latched = True
            return self.still_since
        return None
