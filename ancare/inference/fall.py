"""Fall detection supporting 2-point torso fallback, COCO-17 skeletons, and rest zones."""
from dataclasses import dataclass
from math import hypot

JOINT_SCORE = 0.30
HEAD_JOINTS = (0, 1, 2, 3, 4)


@dataclass(frozen=True)
class Pose:
    shoulder: tuple[float, float]
    hip: tuple[float, float]
    height: float
    width: float
    box: tuple[float, float, float, float] | None = None
    joints: tuple[tuple[float, float, float], ...] = ()

    @property
    def center(self):
        return tuple((a + b) / 2 for a, b in zip(self.shoulder, self.hip))


def _mean_joint(joints, indices, min_score=JOINT_SCORE):
    valid = [(joints[i][0], joints[i][1], joints[i][2]) for i in indices if joints[i][2] >= min_score]
    if not valid:
        return None
    total = sum(s for _, _, s in valid)
    return (
        sum(x * s for x, _, s in valid) / total,
        sum(y * s for _, y, s in valid) / total,
    )


def _skeleton_span(joints, fallback_w, fallback_h, min_score=JOINT_SCORE):
    valid = [(x, y) for x, y, s in joints if s >= min_score]
    if len(valid) < 4:
        return fallback_w, fallback_h, len(valid)
    xs = [p[0] for p in valid]
    ys = [p[1] for p in valid]
    return max(xs) - min(xs), max(ys) - min(ys), len(valid)


def _box_iou(a, b) -> float:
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


def _is_collapsed_from_stand(pose, head, dy, skel_h, ref):
    _, _, ref_h, ref_head_y, ref_hip_y, ref_torso = ref[:6]
    if head is None:
        return False
    head_near_hip = (pose.hip[1] - head[1]) <= 0.45 * ref_torso
    torso_collapsed = dy <= 0.55 * ref_torso
    height_collapsed = pose.height <= 0.62 * ref_h and skel_h <= 0.68 * ref_h
    both_dropped = (
        (head[1] - ref_head_y) >= 0.35 * ref_h
        and (pose.hip[1] - ref_hip_y) >= 0.16 * ref_h
    )
    return head_near_hip and torso_collapsed and height_collapsed and both_dropped


def _is_collapsed_from_sit(pose, head, dy, ref):
    _, _, _, sit_head_y, sit_hip_y, sit_torso = ref
    if head is None:
        return False
    head_near_hip = (pose.hip[1] - head[1]) <= 0.35 * sit_torso
    torso_collapsed = dy <= 0.50 * sit_torso
    both_dropped = (
        (pose.hip[1] - sit_hip_y) >= 0.45 * sit_torso
        and (head[1] - sit_head_y) >= 0.60 * sit_torso
    )
    return head_near_hip and torso_collapsed and both_dropped


class FallDetector:
    def __init__(self):
        self.anchor = None
        self.upright_history = []
        self.sit_since = None
        self.sit_anchor = None
        self.rest_anchor = None
        self.last = None
        self.pending = None
        self.pending_hold = 0.75
        self.pending_kind = None
        self.pending_ref = None
        self.pending_frames = 0
        self.pending_misses = 0
        self.latched = False

    def _reset_motion(self):
        self.anchor = None
        self.upright_history = []
        self.sit_since = None
        self.sit_anchor = None
        self.rest_anchor = None
        self.last = None
        self.pending = None
        self.pending_hold = 0.75
        self.pending_kind = None
        self.pending_ref = None
        self.pending_frames = 0
        self.pending_misses = 0
        self.latched = False

    def _clear_pending(self):
        self.pending = None
        self.pending_kind = None
        self.pending_ref = None
        self.pending_frames = 0
        self.pending_misses = 0

    def _peak_upright(self, t, window_s=2.2):
        self.upright_history = [a for a in self.upright_history if 0.0 <= t - a[0] <= window_s]
        if not self.upright_history:
            return None
        return max(self.upright_history, key=lambda a: a[2])

    def update(self, t, pose, in_rest_zone: bool = False):
        """Return the onset time once after rapid descent and sustained fallen posture."""
        if pose is None or pose.height <= 0:
            self._reset_motion()
            return None
        has_joints = len(pose.joints) >= 17
        x, y = pose.center
        if self.last:
            prev_t, prev_x, prev_y, size = self.last
            max_gap = 2.2 if has_joints else 1.5
            max_jump = size * (1.65 if has_joints and y > prev_y else 0.95)
            if not 0 < t - prev_t <= max_gap or hypot(x - prev_x, y - prev_y) > max_jump:
                self._reset_motion()
        self.last = (t, x, y, max(pose.width, pose.height))

        dx = abs(pose.hip[0] - pose.shoulder[0])
        dy = pose.hip[1] - pose.shoulder[1]
        torso = max(hypot(dx, dy), 1.0)
        head = _mean_joint(pose.joints, HEAD_JOINTS) if has_joints else None
        skel_w, skel_h, valid_count = (
            _skeleton_span(pose.joints, pose.width, pose.height)
            if has_joints
            else (pose.width, pose.height, 0)
        )
        head_y = head[1] if head is not None else pose.shoulder[1]

        # Inside a configured rest zone (bed/sofa), lying down is expected rest, not a floor fall.
        # Record a rest anchor so rolling off the bed onto the floor outside the zone can still be caught.
        if in_rest_zone:
            self.rest_anchor = (t, y, pose.height, head_y, pose.hip[1], torso)
            self._clear_pending()
            self.latched = False
            return None

        head_above_hip = head is None or (pose.hip[1] - head[1]) > 0.20 * pose.height
        upright_torso = dy > 1.5 * dx and dy > 0.18 * pose.height and head_above_hip
        standing = upright_torso and pose.height > 1.25 * pose.width

        peak_prev = self._peak_upright(t)
        if standing:
            sample = (t, y, pose.height, head_y, pose.hip[1], torso, pose.box)
            # Only treat as full standing recovery when not mid-collapse relative to recent standing peak.
            shrinking_mid_fall = has_joints and peak_prev is not None and pose.height < 0.80 * peak_prev[2]
            if not shrinking_mid_fall:
                self.upright_history.append(sample)
                self.anchor = sample
                self.sit_since = None
                self.sit_anchor = None
                self.rest_anchor = None
                self._clear_pending()
                self.latched = False
                return None

        stand_anchor = self._peak_upright(t) if has_joints else (
            self.anchor if (self.anchor is not None and t - self.anchor[0] <= 1.5) else None
        )
        sit_anchor = self.sit_anchor if (self.sit_anchor is not None and t - self.sit_anchor[0] <= 1.2) else None
        rest_anchor = self.rest_anchor if (self.rest_anchor is not None and t - self.rest_anchor[0] <= 2.0) else None

        # Evaluate collapsed posture before seated_upright so a front-facing floor collapse
        # (small bbox height, foreshortened vertical torso) is not misclassified as seated.
        collapsed = False
        if has_joints and head is not None:
            if self.pending is not None and self.pending_ref is not None:
                if self.pending_kind == "stand":
                    collapsed = _is_collapsed_from_stand(pose, head, dy, skel_h, self.pending_ref)
                elif self.pending_kind == "sit":
                    collapsed = _is_collapsed_from_sit(pose, head, dy, self.pending_ref)
            elif stand_anchor is not None and _is_collapsed_from_stand(pose, head, dy, skel_h, stand_anchor):
                collapsed = True
            elif sit_anchor is not None and _is_collapsed_from_sit(pose, head, dy, sit_anchor):
                collapsed = True

        # Track stable seated upright posture (only with full 17 keypoints) so rapid chair falls are caught
        # without treating controlled stand -> sit -> lie transitions as falls.
        seated_upright = (
            has_joints
            and not collapsed
            and head is not None
            and dy > 1.35 * dx
            and dy > 0.18 * pose.height
            and (pose.hip[1] - head[1]) > 0.30 * pose.height
        )
        if seated_upright and not self.latched:
            if self.pending is not None and self.pending_misses == 0:
                self.pending_misses = 1
                return None
            if self.sit_since is None:
                self.sit_since = t
            if t - self.sit_since >= 2.0:
                self.anchor = None
                self.upright_history = []
                self.sit_anchor = (t, y, pose.height, head[1], pose.hip[1], torso)
            self._clear_pending()
            return None
        if not seated_upright:
            self.sit_since = None

        if has_joints and valid_count < 5:
            # Sparse background ghost (e.g. 2 random dots on furniture) must never trigger a fall.
            self._clear_pending()
            return None

        # Horizontal / inverted / diagonal-floor posture check: reject reclining office chairs
        # where legs stretch forward while the head remains well above the hips.
        narrow_or_square_flat = False
        if not has_joints:
            horizontal = dx > 1.3 * abs(dy) and pose.width > 1.05 * pose.height
        else:
            head_low = head is None or dy <= 0 or (pose.hip[1] - head[1]) <= 0.80 * torso
            horizontal_box = (dx > 1.45 * abs(dy) or dy < 0) and pose.width > 1.05 * pose.height and head_low
            head_flat = head is None or dy <= 0 or (pose.hip[1] - head[1]) <= 0.55 * torso
            horizontal_skel = (
                (dy <= 0.25 * torso or (dx > 1.55 * abs(dy) and head_flat))
                and valid_count >= 6
                and skel_w > 1.15 * max(skel_h, 1.0)
            )
            # Inverted (head below hips on screen) or diagonal corridor lie (nearly square bbox e.g. 421x439).
            inverted_flat = dy <= 0 and (head is None or (pose.hip[1] - head[1]) <= 0.35 * torso)
            diagonal_flat = (
                pose.width >= 0.78 * pose.height
                and head is not None
                and (
                    (dx > 1.15 * abs(dy) and head_flat)
                    or ((pose.hip[1] - head[1]) <= 0.40 * torso and dy <= 0.55 * torso)
                )
            )
            horizontal = horizontal_box or horizontal_skel or inverted_flat or diagonal_flat
            narrow_or_square_flat = (inverted_flat or diagonal_flat) and not (horizontal_box or horizontal_skel)

        fallen_pose = horizontal or collapsed
        if self.latched:
            self._clear_pending()
            return None
        if not fallen_pose:
            # Tolerate 1 non-upright jitter frame during confirmation hold at 8-10 FPS without cancelling.
            if self.pending is not None and self.pending_misses == 0:
                self.pending_misses = 1
                return None
            self._clear_pending()
            return None
        self.pending_misses = 0

        if self.pending is None:
            if stand_anchor is not None:
                _, upright_y, ref_h, ref_head_y, ref_hip_y, _ = stand_anchor[:6]
                ref_box = stand_anchor[6] if len(stand_anchor) > 6 else None
                # Reject in-place 180-deg skeleton flips on a person already lying motionless on a mat/floor
                # (their bounding box stays in the exact same pixels without dropping downward).
                static_box_flip = (
                    has_joints
                    and ref_box is not None
                    and pose.box is not None
                    and _box_iou(pose.box, ref_box) >= 0.58
                    and (pose.box[1] - ref_box[1]) < 0.12 * ref_h
                )
                hip_dropped = (pose.hip[1] - ref_hip_y) >= 0.12 * ref_h
                # Detect standing waist-bend (#275): ankles/knees remain planted vertically below
                # standing-height hips while torso bends horizontal.
                standing_bend = False
                if has_joints and not hip_dropped:
                    ankle = _mean_joint(pose.joints, (15, 16), min_score=0.35)
                    knee = _mean_joint(pose.joints, (13, 14), min_score=0.35)
                    if ankle is not None and (ankle[1] - pose.hip[1]) >= 0.34 * ref_h and abs(ankle[0] - pose.hip[0]) <= 0.35 * ref_h:
                        standing_bend = True
                    elif knee is not None and (knee[1] - pose.hip[1]) >= 0.20 * ref_h and abs(knee[0] - pose.hip[0]) <= 0.28 * ref_h and (pose.hip[1] - ref_hip_y) < 0.08 * ref_h:
                        standing_bend = True
                head_plunge = (
                    head is not None
                    and (head[1] - ref_head_y) >= 0.35 * ref_h
                    and (y - upright_y) >= 0.14 * ref_h
                    and (hip_dropped or not narrow_or_square_flat)
                )
                center_dropped = (y - upright_y) >= 0.22 * ref_h and (hip_dropped or not narrow_or_square_flat)
                if not static_box_flip and not standing_bend and (
                    center_dropped
                    or head_plunge
                    or (
                        collapsed
                        and head is not None
                        and (head[1] - ref_head_y) >= 0.35 * ref_h
                        and (pose.hip[1] - ref_hip_y) >= 0.16 * ref_h
                    )
                ):
                    self.pending = t
                    self.pending_hold = 0.75
                    self.pending_kind = "stand"
                    self.pending_ref = stand_anchor
                    self.pending_frames = 1
            elif sit_anchor is not None and head is not None:
                _, _, _, sit_head_y, sit_hip_y, sit_torso = sit_anchor
                if (
                    (pose.hip[1] - sit_hip_y) >= 0.45 * sit_torso
                    and (head[1] - sit_head_y) >= 0.60 * sit_torso
                ):
                    self.pending = t
                    self.pending_hold = 1.0
                    self.pending_kind = "sit"
                    self.pending_ref = sit_anchor
                    self.pending_frames = 1
            elif rest_anchor is not None:
                _, rest_y, rest_h, _, rest_hip_y, _ = rest_anchor
                ref_scale = max(rest_h, 1.0)
                if (y - rest_y) >= 0.12 * ref_scale or (pose.hip[1] - rest_hip_y) >= 0.12 * ref_scale:
                    self.pending = t
                    self.pending_hold = 0.75
                    self.pending_kind = "rest"
                    self.pending_ref = rest_anchor
                    self.pending_frames = 1
        else:
            self.pending_frames += 1

        if self.pending is not None and t - self.pending >= self.pending_hold:
            onset = self.pending
            self.latched = True
            self._clear_pending()
            self.anchor = None
            self.upright_history = []
            self.sit_anchor = None
            self.rest_anchor = None
            return onset
        return None
