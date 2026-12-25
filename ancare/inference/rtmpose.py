"""YOLOX-Tiny person detector and RTMPose-s COCO-17 via ONNX Runtime."""
import os

import cv2
import numpy as np
import onnxruntime as ort

from .fall import Pose
from .rtm_weights import model_path


def _pair_midpoint(xs, ys, scores, left, right, min_both=0.25, min_single=0.35):
    sl, sr = float(scores[left]), float(scores[right])
    if sl >= min_both and sr >= min_both:
        total = sl + sr
        return (
            float((xs[left] * sl + xs[right] * sr) / total),
            float((ys[left] * sl + ys[right] * sr) / total),
        )
    if sl >= min_single:
        return float(xs[left]), float(ys[left])
    if sr >= min_single:
        return float(xs[right]), float(ys[right])
    return None


def _unrotate_point(rotation, x, y, width, height):
    if rotation == cv2.ROTATE_90_COUNTERCLOCKWISE:
        return width - 1 - y, x
    if rotation == cv2.ROTATE_90_CLOCKWISE:
        return y, height - 1 - x
    return width - 1 - x, height - 1 - y


class RTMPoseEstimator:
    version = "yolox-tiny+rtmpose-s-body7+track17-v4"

    def __init__(self):
        cv2.setNumThreads(1)
        options = ort.SessionOptions()
        try:
            threads = max(1, int(os.environ.get("ONNX_INTRA_THREADS", "2")))
        except ValueError:
            threads = 2
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.det, self.pose = [
            ort.InferenceSession(model_path(name), options, providers=["CPUExecutionProvider"])
            for name in ("det", "pose")
        ]
        self._empty_scans = 0
        self._frame_seq = 0

    def _detect_scored(self, frame, min_conf=0.40):
        height, width = frame.shape[:2]
        ratio = 416 / max(width, height)
        resized = cv2.resize(frame, (max(1, int(width * ratio)), max(1, int(height * ratio))))
        padded = np.full((416, 416, 3), 114, dtype=np.uint8)
        padded[:resized.shape[0], :resized.shape[1]] = resized
        tensor = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32)
        boxes, labels = self.det.run(None, {"input": tensor})
        result = []
        for box, label in zip(boxes[0], labels[0]):
            conf = float(box[4])
            if label != 0 or conf < min_conf:
                continue
            x1, y1, x2, y2 = (box[:4] / ratio).tolist()
            w, h = x2 - x1, y2 - y1
            if min(w, h) < 12 or max(w, h) < 24:
                continue
            result.append(((x1, y1, x2, y2), conf))
        return result

    def _detect(self, frame, min_conf=0.40):
        return [box for box, _ in self._detect_scored(frame, min_conf=min_conf)]

    def _pose_for_box(self, frame, box, rotated=False, strict_rotated=False, det_conf: float = 1.0):
        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        scale = 192 / (1.25 * max(w, h * 192 / 256))
        matrix = np.float32([[scale, 0, 96 - cx * scale], [0, scale, 128 - cy * scale]])
        crop = cv2.warpAffine(frame, matrix, (192, 256))
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        normalized = (rgb.astype(np.float32) - [123.675, 116.28, 103.53]) / [58.395, 57.12, 57.375]
        tensor = np.ascontiguousarray(normalized.transpose(2, 0, 1)[None], dtype=np.float32)
        sx, sy = self.pose.run(None, {"input": tensor})
        scores = (sx[0].max(axis=1) + sy[0].max(axis=1)) / 2
        xs = (sx[0].argmax(axis=1) / 2 - 96) / scale + cx
        ys = (sy[0].argmax(axis=1) / 2 - 128) / scale + cy
        shoulder = _pair_midpoint(xs, ys, scores, 5, 6)
        hip = _pair_midpoint(xs, ys, scores, 11, 12)
        if shoulder is None or hip is None:
            return None
        valid_scores = scores[scores >= 0.30]
        if len(valid_scores) < 5:
            return None
        sh_max = float(max(scores[5], scores[6]))
        hp_max = float(max(scores[11], scores[12]))
        top3 = float(np.sort(scores)[-3:].mean())
        if not rotated and det_conf < 0.50:
            # Reject low-confidence empty chairs / draped jackets (e.g. det=0.40, sh=0.41, top3=0.47).
            if len(valid_scores) < 6 or sh_max < 0.45 or top3 < 0.53:
                return None
        if rotated:
            # Rotated YOLOX scans can hallucinate desk rows / monitor bezels (det=0.27, sh=0.41, hp=0.39).
            if strict_rotated:
                top5 = float(np.sort(scores)[-5:].mean())
                if len(valid_scores) < 8 or sh_max < 0.50 or hp_max < 0.50 or top5 < 0.58:
                    return None
            else:
                if (
                    len(valid_scores) < 6
                    or sh_max < 0.42
                    or hp_max < 0.41
                    or (top3 < 0.52 and not (len(valid_scores) >= 12 and float(valid_scores.mean()) >= 0.42))
                ):
                    return None
        joints = tuple(zip(xs.tolist(), ys.tolist(), scores.tolist()))
        return Pose(shoulder, hip, h, w, (x1, y1, x2, y2), joints)

    @staticmethod
    def _iou(a, b):
        ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
        ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
        inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        if inter <= 0.0:
            return 0.0
        area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
        area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
        union = area_a + area_b - inter
        return inter / union if union > 0.0 else 0.0

    def estimate(self, frame, reusable_poses=None):
        """Detect all persons and run RTMPose-s, reusing alternating frames for motionless seated boxes."""
        self._frame_seq += 1
        result = []
        scored_boxes = self._detect_scored(frame, min_conf=0.41)
        used_reuse = set()
        for box, det_conf in scored_boxes:
            reused = None
            if reusable_poses:
                for idx, (track_num, prev_pose) in enumerate(reusable_poses):
                    if idx in used_reuse or prev_pose.box is None:
                        continue
                    # Alternate refresh per track parity so motionless seated workers refresh at ~3 Hz
                    # while any movement/box change (IoU < 0.88) triggers immediate full RTMPose.
                    if ((self._frame_seq + track_num) % 2 == 0) and self._iou(box, prev_pose.box) >= 0.88:
                        reused = prev_pose
                        used_reuse.add(idx)
                        break
            if reused is not None:
                result.append(reused)
                continue
            pose = self._pose_for_box(frame, box, det_conf=det_conf)
            if pose is not None:
                result.append(pose)
        return result

    def predict_many(self, frame, previous, reusable_poses=None):
        result = self.estimate(frame, reusable_poses=reusable_poses)

        def near_center(cx, cy, size, other):
            return np.hypot(cx - other.center[0], cy - other.center[1]) < 0.35 * max(size, other.width, other.height)

        def near(a, b):
            return near_center(a.center[0], a.center[1], max(a.width, a.height), b)

        missing = [old for old in previous if not any(near(old, p) for p in result)]
        if result and not missing:
            self._empty_scans = 0
            return result
        if not result and not previous:
            # In a completely empty room, probe rotated views infrequently to keep idle CPU low.
            self._empty_scans += 1
            if self._empty_scans % 6 != 1:
                return result

        h, w = frame.shape[:2]

        def scan_region(region, ox_off, oy_off, rotation, targets, min_conf=0.35):
            rh, rw = region.shape[:2]
            if rw < 24 or rh < 24:
                return
            rotated = cv2.rotate(region, rotation)
            swapped = rotation != cv2.ROTATE_180
            for box in self._detect(rotated, min_conf=min_conf):
                ax, ay = _unrotate_point(rotation, box[0], box[1], rw, rh)
                bx, by = _unrotate_point(rotation, box[2], box[3], rw, rh)
                ox1 = min(ax, bx) + ox_off
                oy1 = min(ay, by) + oy_off
                ox2 = max(ax, bx) + ox_off
                oy2 = max(ay, by) + oy_off
                ocx, ocy = (ox1 + ox2) / 2, (oy1 + oy2) / 2
                ow, oh = max(ox2 - ox1, 1.0), max(oy2 - oy1, 1.0)
                osize = max(ow, oh)
                oarea = ow * oh
                if any(near_center(ocx, ocy, osize, seen) for seen in result):
                    continue
                if targets:
                    if not any(
                        0.30 <= osize / max(old.width, old.height, 1.0) <= 1.80
                        and oarea <= 3.5 * max(old.width * old.height, 1.0)
                        and ocy >= old.center[1] - 0.25 * max(old.width, old.height, 1.0)
                        and np.hypot(ocx - old.center[0], ocy - old.center[1])
                        < (1.65 if ocy > old.center[1] else 1.35) * max(old.width, old.height, 1.0)
                        for old in targets
                    ):
                        continue
                elif osize > 0.45 * max(w, h):
                    continue
                p = self._pose_for_box(rotated, box, rotated=True, strict_rotated=not bool(targets))
                if p is None:
                    continue
                sx, sy = _unrotate_point(rotation, *p.shoulder, rw, rh)
                hx, hy = _unrotate_point(rotation, *p.hip, rw, rh)
                candidate = Pose(
                    (sx + ox_off, sy + oy_off),
                    (hx + ox_off, hy + oy_off),
                    p.width if swapped else p.height,
                    p.height if swapped else p.width,
                    (ox1, oy1, ox2, oy2),
                    tuple(
                        (ux + ox_off, uy + oy_off, s)
                        for x, y, s in p.joints
                        for ux, uy in (_unrotate_point(rotation, x, y, rw, rh),)
                    ),
                )
                if not any(near(candidate, seen) for seen in result):
                    result.append(candidate)

        if not missing:
            for rotation in (cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_90_CLOCKWISE):
                scan_region(frame, 0, 0, rotation, [], min_conf=0.38)
            return result

        # Localized ROI rotated fallback: crop around vanished tracks instead of rotating the full room.
        # Merge into one union ROI if multiple nearby tracks disappeared, capped to avoid CPU spikes.
        rois = []
        for old in missing[:3]:
            r = max(old.width, old.height, 48.0)
            rx1 = max(0, int(old.center[0] - 1.9 * r))
            ry1 = max(0, int(old.center[1] - 1.3 * r))
            rx2 = min(w, int(old.center[0] + 1.9 * r))
            ry2 = min(h, int(old.center[1] + 2.3 * r))
            # If the localized crop already spans most of the image (e.g. close-range 320x240 clip), scan full frame once.
            if (rx2 - rx1) * (ry2 - ry1) >= 0.55 * w * h:
                rois = [(0, 0, w, h, missing)]
                break
            merged = False
            for idx, (ex1, ey1, ex2, ey2, group) in enumerate(rois):
                if rx1 <= ex2 and rx2 >= ex1 and ry1 <= ey2 and ry2 >= ey1:
                    rois[idx] = (min(ex1, rx1), min(ey1, ry1), max(ex2, rx2), max(ey2, ry2), group + [old])
                    merged = True
                    break
            if not merged:
                rois.append((rx1, ry1, rx2, ry2, [old]))

        for rx1, ry1, rx2, ry2, group in rois[:1]:
            region = frame[ry1:ry2, rx1:rx2]
            for rotation in (cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_90_CLOCKWISE):
                scan_region(region, rx1, ry1, rotation, group, min_conf=0.31)
            still_missing = [old for old in group if not any(near(old, p) for p in result)]
            if still_missing:
                scan_region(region, rx1, ry1, cv2.ROTATE_180, still_missing, min_conf=0.32)
        return result
