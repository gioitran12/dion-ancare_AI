"""Two-tier subject identification: YuNet+SFace face lock + pose-aligned daily body Re-ID."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any
from uuid import UUID

import cv2
import numpy as np

from .face_weights import face_model_path


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-8:
        return arr
    return arr / norm


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    na = _l2_normalize(a)
    nb = _l2_normalize(b)
    if na.shape != nb.shape or na.size == 0:
        return 0.0
    return float(np.dot(na, nb))


@dataclass(frozen=True)
class FaceSampleResult:
    embedding: list[float]
    score: float
    bbox: tuple[int, int, int, int]
    face_jpg: bytes


@dataclass
class SubjectProfile:
    subject_id: UUID
    name: str
    role: str
    color: str
    face_embeddings: list[np.ndarray] = field(default_factory=list)
    daily_body: np.ndarray | None = None
    daily_body_updated_at: datetime | None = None
    presence_state: str = "unknown"  # "at_home" | "just_arrived" | "away" | "unknown"
    presence_source: str | None = None
    presence_confidence: float = 0.0
    presence_updated_at: datetime | None = None
    presence_expires_at: datetime | None = None

    def has_fresh_body(self, now: datetime | None = None, max_age_hours: float = 12.0) -> bool:
        if self.daily_body is None or self.daily_body_updated_at is None:
            return False
        ref = now or datetime.now(timezone.utc)
        age = ref - self.daily_body_updated_at
        return timedelta(seconds=-60) <= age <= timedelta(hours=max_age_hours)

    def effective_presence(self, now: datetime | None = None) -> str:
        """Return active presence state unless expired or low-confidence."""
        state = self.presence_state or "unknown"
        if state == "unknown":
            return "unknown"
        ref = now or datetime.now(timezone.utc)
        if self.presence_expires_at is not None and ref > self.presence_expires_at:
            return "unknown"
        if self.presence_confidence is not None and self.presence_confidence < 0.50:
            return "unknown"
        return state

    def is_confirmed_away(self, now: datetime | None = None) -> bool:
        return self.effective_presence(now) == "away" and (self.presence_confidence or 0.0) >= 0.70


@dataclass
class TrackIdentity:
    subject_id: UUID
    name: str
    role: str
    color: str
    source: str  # "face" | "body" | "fallback"
    confidence: float
    locked_at: float
    face_verified_at: float | None = None


def head_anchor_in_raw(pose, frame_w: int, frame_h: int, raw_w: int, raw_h: int) -> tuple[float, float, float] | None:
    """Return (head_cx, head_cy, torso_len) in raw_frame coordinates, rejecting stray outlier head keypoints."""
    if frame_w <= 0 or frame_h <= 0 or raw_w <= 0 or raw_h <= 0:
        return None
    sx = raw_w / frame_w
    sy = raw_h / frame_h
    sh_x, sh_y = pose.shoulder[0] * sx, pose.shoulder[1] * sy
    hp_x, hp_y = pose.hip[0] * sx, pose.hip[1] * sy
    torso_len = max(24.0, float(np.hypot(hp_x - sh_x, hp_y - sh_y)))

    head_pts: list[tuple[float, float]] = []
    if len(pose.joints) >= 7:
        for idx in (0, 1, 2, 3, 4):
            x, y, s = pose.joints[idx]
            if s >= 0.25:
                head_pts.append((x * sx, y * sy))

    if head_pts:
        med_x = float(np.median([p[0] for p in head_pts]))
        med_y = float(np.median([p[1] for p in head_pts]))
        # Drop stray keypoints that snapped onto an adjacent person's head.
        max_head_dev = max(36.0, torso_len * 0.55)
        inliers = [p for p in head_pts if float(np.hypot(p[0] - med_x, p[1] - med_y)) <= max_head_dev]
        pts = inliers or head_pts
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        return cx, cy, torso_len
    if pose.box:
        x1, y1, x2, y2 = pose.box
        bh = max(24.0, (y2 - y1) * sy)
        cx = (x1 + x2) * 0.5 * sx
        cy = y1 * sy + min(bh * 0.22, torso_len * 0.45)
        return cx, cy, torso_len
    return sh_x, sh_y - torso_len * 0.35, torso_len


def head_roi_for_pose(pose, frame_w: int, frame_h: int, raw_w: int, raw_h: int) -> tuple[int, int, int, int] | None:
    """Compute a tight, bounded head ROI in raw_frame coordinates from COCO-17 pose keypoints."""
    anchor = head_anchor_in_raw(pose, frame_w, frame_h, raw_w, raw_h)
    if anchor is None:
        return None
    cx, cy, torso_len = anchor
    sx = raw_w / frame_w
    sy = raw_h / frame_h
    head_pts: list[tuple[float, float]] = []
    if len(pose.joints) >= 7:
        max_head_dev = max(36.0, torso_len * 0.55)
        for idx in (0, 1, 2, 3, 4):
            x, y, s = pose.joints[idx]
            if s >= 0.25:
                px, py = x * sx, y * sy
                if float(np.hypot(px - cx, py - cy)) <= max_head_dev:
                    head_pts.append((px, py))

    if head_pts:
        spread = max(
            max(p[0] for p in head_pts) - min(p[0] for p in head_pts),
            max(p[1] for p in head_pts) - min(p[1] for p in head_pts),
        )
        capped_spread = min(spread, torso_len * 0.50)
        half = max(84.0, capped_spread * 1.70, torso_len * 0.46)
    elif pose.box:
        x1, y1, x2, y2 = pose.box
        bw = max(24.0, (x2 - x1) * sx)
        half = max(84.0, min(bw * 0.38, torso_len * 0.55), torso_len * 0.46)
    else:
        half = max(84.0, torso_len * 0.48)

    # Hard upper cap so a noisy skeleton never sweeps across two adjacent desks.
    half = min(half, max(150.0, torso_len * 0.65))

    rx1 = max(0, int(round(cx - half)))
    ry1 = max(0, int(round(cy - half * 1.05)))
    rx2 = min(raw_w, int(round(cx + half)))
    ry2 = min(raw_h, int(round(cy + half * 0.95)))
    if (rx2 - rx1) < 48 or (ry2 - ry1) < 48:
        return None
    return rx1, ry1, rx2, ry2


def extract_body_descriptor(frame: np.ndarray, pose) -> np.ndarray | None:
    """Fast (<0.3ms) pose-aligned inner-torso spatial Lab+HSV descriptor for same-day Re-ID."""
    if frame is None or frame.size == 0:
        return None
    fh, fw = frame.shape[:2]
    sh_x, sh_y = pose.shoulder
    hp_x, hp_y = pose.hip
    torso_h = abs(hp_y - sh_y)

    # Anchor strictly on the inner torso between shoulders and hips to avoid desk/chair background.
    if len(pose.joints) >= 13 and pose.joints[5][2] >= 0.30 and pose.joints[6][2] >= 0.30:
        sh_w = abs(pose.joints[5][0] - pose.joints[6][0])
    elif pose.box:
        sh_w = (pose.box[2] - pose.box[0]) * 0.50
    else:
        sh_w = torso_h * 0.65

    if pose.box:
        bx1, by1, bx2, by2 = pose.box
        cx = (sh_x + hp_x) * 0.5
        half_w = max(10.0, min((bx2 - bx1) * 0.32, max(sh_w * 0.45, torso_h * 0.25)))
        top_y = min(sh_y, hp_y)
        bot_y = max(sh_y, hp_y)
        span_y = max(16.0, bot_y - top_y)
        x1 = max(0, int(round(cx - half_w)))
        x2 = min(fw, int(round(cx + half_w)))
        y1 = max(0, int(round(top_y + span_y * 0.08)))
        y2 = min(fh, int(round(min(by2, bot_y + span_y * 0.28))))
    else:
        return None

    if (x2 - x1) < 12 or (y2 - y1) < 16:
        return None

    patch = frame[y1:y2, x1:x2]
    if patch.size == 0:
        return None
    patch = cv2.resize(patch, (48, 64), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(patch, cv2.COLOR_BGR2LAB)
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)

    # Reject plain achromatic clothing (black/dark-gray/white shirts/jackets) because color
    # histograms cannot reliably distinguish two people wearing plain black shirts.
    mean_sat = float(hsv[:, :, 1].mean())
    std_val = float(hsv[:, :, 2].std())
    if mean_sat < 42.0 and std_val < 52.0:
        return None

    # Split into 3 horizontal strips (upper chest, mid torso, waist/lower) so shirt vs pants/collar separates cleanly.
    strips = ((0, 22), (22, 44), (44, 64))
    parts = []
    for sy1, sy2 in strips:
        l_strip = lab[sy1:sy2, :]
        h_strip = hsv[sy1:sy2, :]
        h_l = cv2.calcHist([l_strip], [0], None, [8], [0, 256]).reshape(-1)
        h_a = cv2.calcHist([l_strip], [1], None, [8], [64, 192]).reshape(-1)
        h_b = cv2.calcHist([l_strip], [2], None, [8], [64, 192]).reshape(-1)
        h_hue = cv2.calcHist([h_strip], [0], None, [12], [0, 180]).reshape(-1)
        h_sat = cv2.calcHist([h_strip], [1], None, [6], [0, 256]).reshape(-1)
        # Weight chrominance slightly higher than lightness for lighting stability across camera views.
        for hist, weight in ((h_l, 0.75), (h_a, 1.15), (h_b, 1.15), (h_hue, 1.0), (h_sat, 0.85)):
            total = float(hist.sum())
            if total > 0:
                hist = (hist / total) * weight
            parts.append(hist)
    return _l2_normalize(np.concatenate(parts))


def is_frontal_face_row(row, min_eye_ratio: float = 0.18) -> bool:
    """Validate YuNet 5-point landmarks to reject 90-degree side profiles while keeping 3/4 ceiling-cam views."""
    fx, fy, fw, fh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
    if fw < 16.0 or fh < 16.0:
        return False
    re_x, re_y = float(row[4]), float(row[5])
    le_x, le_y = float(row[6]), float(row[7])
    nx, ny = float(row[8]), float(row[9])
    rm_x, rm_y = float(row[10]), float(row[11])
    lm_x, lm_y = float(row[12]), float(row[13])

    eye_dx = abs(le_x - re_x)
    if eye_dx < min_eye_ratio * fw:
        return False
    # Nose must sit inside the horizontal interior of the face box (rejects 90-deg side profiles).
    nose_rel_x = (nx - fx) / fw
    if not (0.12 <= nose_rel_x <= 0.88):
        return False
    eye_y = 0.5 * (re_y + le_y)
    mouth_y = 0.5 * (rm_y + lm_y)
    # Eyes above nose above mouth with plausible vertical separation.
    if not (eye_y < ny < mouth_y + 0.08 * fh):
        return False
    if (mouth_y - eye_y) < 0.16 * fh:
        return False
    mouth_dx = abs(lm_x - rm_x)
    if mouth_dx < 0.11 * fw:
        return False
    return True


def select_best_face_row(
    faces,
    *,
    min_score: float,
    min_face_px: float,
    require_frontal: bool = True,
    target_center: tuple[float, float] | None = None,
    max_center_dist: float | None = None,
    other_centers: list[tuple[float, float]] | None = None,
):
    """Select the face row belonging to target_center while rejecting neighboring people's faces."""
    if faces is None or len(faces) == 0:
        return None
    best = None
    best_rank = -1.0
    for row in faces:
        score = float(row[14])
        fw_px, fh_px = float(row[2]), float(row[3])
        if score < min_score or min(fw_px, fh_px) < min_face_px:
            continue
        if require_frontal and not is_frontal_face_row(row):
            continue
        if target_center is not None:
            fcx = float(row[0]) + 0.5 * fw_px
            fcy = float(row[1]) + 0.5 * fh_px
            fsize = max(fw_px, fh_px, 16.0)
            d_self = float(np.hypot(fcx - target_center[0], fcy - target_center[1]))
            limit = max(max_center_dist or 48.0, fsize * 1.25)
            if d_self > limit:
                continue
            if other_centers:
                nearest_other = min(float(np.hypot(fcx - ox, fcy - oy)) for ox, oy in other_centers)
                if nearest_other < d_self * 0.90:
                    continue
            # Strongly favor faces centered on THIS track's head keypoints over edge/neighbor faces.
            rank = score / (1.0 + d_self / max(24.0, fsize))
        else:
            rank = score * (fw_px * fh_px) ** 0.35
        if rank > best_rank:
            best_rank = rank
            best = row.copy()
    return best


class FaceEngine:
    """Thread-safe OpenCV YuNet + SFace wrapper for face enrollment and CCTV head-crop recognition."""

    def __init__(self, score_threshold: float = 0.55):
        cv2.setNumThreads(1)
        self.score_threshold = score_threshold
        self._det = cv2.FaceDetectorYN.create(
            face_model_path("yunet"), "", (320, 320), score_threshold, 0.3, 10
        )
        self._rec = cv2.FaceRecognizerSF.create(face_model_path("sface"), "")
        self._lock = Lock()

    def _detect_best_face(
        self,
        bgr: np.ndarray,
        min_score: float,
        min_face_px: int,
        require_frontal: bool = True,
        target_center: tuple[float, float] | None = None,
        max_center_dist: float | None = None,
        other_centers: list[tuple[float, float]] | None = None,
    ):
        h, w = bgr.shape[:2]
        if w < 32 or h < 32:
            return None
        # Cap huge uploads so YuNet runs fast while preserving clear detail.
        scale = 1.0
        work = bgr
        max_side = max(w, h)
        if max_side > 960:
            scale = 960.0 / max_side
            work = cv2.resize(bgr, (max(32, round(w * scale)), max(32, round(h * scale))), interpolation=cv2.INTER_AREA)
        wh, ww = work.shape[:2]
        with self._lock:
            self._det.setInputSize((ww, wh))
            self._det.setScoreThreshold(min_score)
            _, faces = self._det.detect(work)
        scaled_target = (target_center[0] * scale, target_center[1] * scale) if target_center is not None else None
        scaled_limit = (max_center_dist * scale) if max_center_dist is not None else None
        scaled_others = [(ox * scale, oy * scale) for ox, oy in other_centers] if other_centers else None
        best = select_best_face_row(
            faces,
            min_score=min_score,
            min_face_px=min_face_px * scale,
            require_frontal=require_frontal,
            target_center=scaled_target,
            max_center_dist=scaled_limit,
            other_centers=scaled_others,
        )
        if best is None:
            return None
        if scale != 1.0:
            best[:14] = best[:14] / scale
        return best

    def _encode_face(self, bgr: np.ndarray, face_row: np.ndarray) -> FaceSampleResult | None:
        with self._lock:
            aligned = self._rec.alignCrop(bgr, face_row)
            feat = self._rec.feature(aligned)
        if feat is None or feat.size == 0:
            return None
        emb = _l2_normalize(feat).tolist()
        h, w = bgr.shape[:2]
        fx, fy, fw, fh = face_row[:4]
        pad_x, pad_y = fw * 0.35, fh * 0.40
        x1 = max(0, int(round(fx - pad_x)))
        y1 = max(0, int(round(fy - pad_y)))
        x2 = min(w, int(round(fx + fw + pad_x)))
        y2 = min(h, int(round(fy + fh + pad_y)))
        crop = bgr[y1:y2, x1:x2] if (x2 > x1 + 8 and y2 > y1 + 8) else aligned
        crop = cv2.resize(crop, (160, 160), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 86])
        if not ok:
            return None
        return FaceSampleResult(
            embedding=[round(float(v), 6) for v in emb],
            score=round(float(face_row[14]), 4),
            bbox=(int(round(fx)), int(round(fy)), int(round(fx + fw)), int(round(fy + fh))),
            face_jpg=buf.tobytes(),
        )

    def extract_from_image(
        self,
        bgr: np.ndarray,
        min_score: float = 0.65,
        min_face_px: int = 28,
        require_frontal: bool = True,
    ) -> FaceSampleResult | None:
        if bgr is None or bgr.size == 0:
            return None
        face = self._detect_best_face(bgr, min_score=min_score, min_face_px=min_face_px, require_frontal=require_frontal)
        if face is None:
            return None
        return self._encode_face(bgr, face)

    def extract_from_jpeg(self, jpeg_bytes: bytes, min_score: float = 0.65) -> FaceSampleResult | None:
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None:
            return None
        return self.extract_from_image(bgr, min_score=min_score, min_face_px=32, require_frontal=True)

    def extract_from_head_roi(
        self,
        raw_frame: np.ndarray,
        pose,
        frame_w: int,
        frame_h: int,
        min_score: float = 0.68,
        min_face_px: int = 28,
        other_head_centers: list[tuple[float, float]] | None = None,
    ) -> FaceSampleResult | None:
        if raw_frame is None or raw_frame.size == 0:
            return None
        rh, rw = raw_frame.shape[:2]
        roi = head_roi_for_pose(pose, frame_w, frame_h, rw, rh)
        anchor = head_anchor_in_raw(pose, frame_w, frame_h, rw, rh)
        if roi is None or anchor is None:
            return None
        x1, y1, x2, y2 = roi
        crop = raw_frame[y1:y2, x1:x2]
        ch, cw = crop.shape[:2]
        hcx, hcy, torso_len = anchor
        target_in_crop = (hcx - x1, hcy - y1)
        max_dist = max(46.0, min(cw, ch) * 0.34, torso_len * 0.32)
        others_in_crop = [
            (ox - x1, oy - y1)
            for ox, oy in (other_head_centers or ())
            if (x1 - 40 <= ox <= x2 + 40) and (y1 - 40 <= oy <= y2 + 40)
        ]
        face = self._detect_best_face(
            crop,
            min_score=min_score,
            min_face_px=min_face_px,
            require_frontal=True,
            target_center=target_in_crop,
            max_center_dist=max_dist,
            other_centers=others_in_crop or None,
        )
        if face is None:
            return None
        return self._encode_face(crop, face)


class SubjectMatcher:
    """Matches face & daily body embeddings to enrolled subjects with anti-conflict hysteresis."""

    def __init__(
        self,
        face_instant_threshold: float = 0.44,
        face_confirm_threshold: float = 0.37,
        face_margin: float = 0.06,
        body_threshold: float = 0.93,
        body_margin: float = 0.08,
        confirm_window_s: float = 10.0,
    ):
        self.face_instant_threshold = face_instant_threshold
        self.face_confirm_threshold = face_confirm_threshold
        self.face_margin = face_margin
        self.body_threshold = body_threshold
        self.body_margin = body_margin
        self.confirm_window_s = confirm_window_s
        self.profiles: dict[UUID, SubjectProfile] = {}
        # track_number -> (candidate_subject_id, first_hit_t, hits, best_score)
        self._face_votes: dict[int, tuple[UUID, float, int, float]] = {}

    @property
    def has_subjects(self) -> bool:
        return bool(self.profiles)

    def load_profiles(self, rows: list[dict[str, Any]]) -> None:
        updated: dict[UUID, SubjectProfile] = {}
        for row in rows:
            sid = row["subject_id"]
            if not isinstance(sid, UUID):
                sid = UUID(str(sid))
            face_vecs = [_l2_normalize(np.asarray(v, dtype=np.float32)) for v in (row.get("face_embeddings") or [])]
            raw_body = row.get("daily_body_embedding")
            body_vec = _l2_normalize(np.asarray(raw_body, dtype=np.float32)) if isinstance(raw_body, list) and len(raw_body) >= 16 else None
            updated[sid] = SubjectProfile(
                subject_id=sid,
                name=str(row["name"]),
                role=str(row.get("role") or "monitored"),
                color=str(row.get("color") or "#fbbf24"),
                face_embeddings=face_vecs,
                daily_body=body_vec,
                daily_body_updated_at=row.get("daily_body_updated_at"),
                presence_state=str(row.get("presence_state") or "unknown"),
                presence_source=row.get("presence_source"),
                presence_confidence=float(row.get("presence_confidence") if row.get("presence_confidence") is not None else 0.85),
                presence_updated_at=row.get("presence_updated_at"),
                presence_expires_at=row.get("presence_expires_at"),
            )
        self.profiles = updated

    def match_face(self, embedding: list[float] | np.ndarray) -> tuple[SubjectProfile | None, float, float]:
        """Return (best_profile, best_similarity, margin_over_second) using multi-sample consensus."""
        if not self.profiles:
            return None, 0.0, 0.0
        q = _l2_normalize(np.asarray(embedding, dtype=np.float32))
        scores: list[tuple[float, SubjectProfile]] = []
        for prof in self.profiles.values():
            refs = [ref for ref in prof.face_embeddings if ref.shape == q.shape]
            if not refs:
                continue
            sims = [float(np.dot(q, ref)) for ref in refs]
            best_sim = max(sims)
            if len(sims) == 1:
                eff_sim = best_sim
            else:
                # Blend peak match with sample-centroid consensus so a single blurry/pixelated
                # CCTV template cannot false-match random strangers when clean portraits disagree.
                centroid = _l2_normalize(np.mean(np.stack(refs, axis=0), axis=0))
                centroid_sim = float(np.dot(q, centroid))
                if min(sims) < 0.15 and best_sim < 0.60:
                    mean_sim = sum(sims) / len(sims)
                    eff_sim = 0.35 * best_sim + 0.65 * mean_sim
                else:
                    eff_sim = 0.65 * best_sim + 0.35 * centroid_sim
            scores.append((eff_sim, prof))
        if not scores:
            return None, 0.0, 0.0
        scores.sort(key=lambda item: item[0], reverse=True)
        best_sim, best_prof = scores[0]
        second_sim = scores[1][0] if len(scores) > 1 else 0.0
        margin = best_sim - second_sim if len(scores) > 1 else 1.0
        return best_prof, best_sim, margin

    def match_body(
        self,
        body_vec: np.ndarray | None,
        now: datetime | None = None,
    ) -> tuple[SubjectProfile | None, float, float]:
        """Match today's clothing/torso descriptor against fresh face-anchored daily signatures."""
        if body_vec is None or not self.profiles:
            return None, 0.0, 0.0
        q = _l2_normalize(body_vec)
        scores: list[tuple[float, SubjectProfile]] = []
        for prof in self.profiles.values():
            if prof.is_confirmed_away(now):
                continue
            if not prof.has_fresh_body(now=now) or prof.daily_body is None:
                continue
            if prof.daily_body.shape != q.shape:
                continue
            scores.append((float(np.dot(q, prof.daily_body)), prof))
        if not scores:
            return None, 0.0, 0.0
        scores.sort(key=lambda item: item[0], reverse=True)
        best_sim, best_prof = scores[0]
        second_sim = scores[1][0] if len(scores) > 1 else 0.0
        margin = best_sim - second_sim if len(scores) > 1 else 1.0
        if best_sim >= self.body_threshold and margin >= self.body_margin:
            return best_prof, best_sim, margin
        return None, best_sim, margin

    def observe_face(
        self,
        track_number: int,
        timestamp: float,
        embedding: list[float] | np.ndarray,
        now: datetime | None = None,
    ) -> TrackIdentity | None:
        """Apply face match thresholds + 2-hit confirmation hysteresis, respecting GPS away guard."""
        prof, sim, margin = self.match_face(embedding)
        if prof is None or margin < self.face_margin:
            return None
        # If GPS confirms subject is away, require an ultra-strong direct face match to override stale GPS.
        if prof.is_confirmed_away(now):
            if sim < max(0.52, self.face_instant_threshold + 0.07):
                return None
            self._face_votes.pop(track_number, None)
            return TrackIdentity(
                subject_id=prof.subject_id,
                name=prof.name,
                role=prof.role,
                color=prof.color,
                source="face",
                confidence=round(sim, 3),
                locked_at=timestamp,
                face_verified_at=timestamp,
            )
        if sim < self.face_confirm_threshold:
            return None
        if sim >= self.face_instant_threshold:
            self._face_votes.pop(track_number, None)
            return TrackIdentity(
                subject_id=prof.subject_id,
                name=prof.name,
                role=prof.role,
                color=prof.color,
                source="face",
                confidence=round(sim, 3),
                locked_at=timestamp,
                face_verified_at=timestamp,
            )
        prev = self._face_votes.get(track_number)
        if prev is not None and prev[0] == prof.subject_id and 0.0 <= (timestamp - prev[1]) <= self.confirm_window_s:
            hits = prev[2] + 1
            best_sim = max(prev[3], sim)
            if hits >= 2:
                self._face_votes.pop(track_number, None)
                return TrackIdentity(
                    subject_id=prof.subject_id,
                    name=prof.name,
                    role=prof.role,
                    color=prof.color,
                    source="face",
                    confidence=round(best_sim, 3),
                    locked_at=timestamp,
                    face_verified_at=timestamp,
                )
            self._face_votes[track_number] = (prof.subject_id, prev[1], hits, best_sim)
            return None
        self._face_votes[track_number] = (prof.subject_id, timestamp, 1, sim)
        return None

    def apply_presence_context(
        self,
        tracks: list[Any],
        timestamp: float,
        now: datetime | None = None,
        single_resident_fallback: bool = False,
    ) -> None:
        """Fuse GPS/Wi-Fi presence context with vision safely (never guesses among 2+ unidentified people)."""
        ref = now or datetime.now(timezone.utc)
        visible = [tr for tr in tracks if tr.visible]

        # 1. Clear stale non-face locks if GPS now confirms the subject is away.
        for tr in tracks:
            ident = getattr(tr, "identity", None)
            if ident is None:
                continue
            prof = self.profiles.get(ident.subject_id)
            if prof is not None and prof.is_confirmed_away(ref) and ident.source in ("gps", "body", "fallback"):
                tr.identity = None

        # 2. Only auto-assign via GPS when there is exactly ONE unidentified visible person.
        unidentified = [tr for tr in visible if getattr(tr, "identity", None) is None]
        if len(unidentified) != 1:
            return
        candidate = unidentified[0]
        already_seen = {
            tr.identity.subject_id
            for tr in visible
            if getattr(tr, "identity", None) is not None
        }

        # Priority A: subject who just arrived home via GPS/Wi-Fi (works even if entering facing away).
        arriving = [
            p for p in self.profiles.values()
            if p.role == "monitored"
            and p.subject_id not in already_seen
            and p.effective_presence(ref) == "just_arrived"
        ]
        if len(arriving) == 1:
            age_s = timestamp - getattr(candidate, "first_seen", timestamp)
            if age_s >= 0.6:
                p = arriving[0]
                candidate.identity = TrackIdentity(
                    subject_id=p.subject_id,
                    name=p.name,
                    role=p.role,
                    color=p.color,
                    source="gps",
                    confidence=round(min(0.85, max(0.55, (p.presence_confidence or 0.8) * 0.9)), 2),
                    locked_at=timestamp,
                    face_verified_at=None,
                )
            return

        # Priority B: sole person in view & exactly one monitored subject confirmed at_home.
        if len(visible) == 1 or single_resident_fallback:
            at_home = [
                p for p in self.profiles.values()
                if p.role == "monitored"
                and p.subject_id not in already_seen
                and p.effective_presence(ref) == "at_home"
            ]
            if len(at_home) == 1 and (timestamp - getattr(candidate, "first_seen", timestamp)) >= 1.5:
                p = at_home[0]
                candidate.identity = TrackIdentity(
                    subject_id=p.subject_id,
                    name=p.name,
                    role=p.role,
                    color=p.color,
                    source="gps",
                    confidence=round(min(0.80, max(0.50, (p.presence_confidence or 0.8) * 0.85)), 2),
                    locked_at=timestamp,
                    face_verified_at=None,
                )

    def observe_body(
        self,
        timestamp: float,
        body_vec: np.ndarray | None,
        now: datetime | None = None,
    ) -> TrackIdentity | None:
        prof, sim, _ = self.match_body(body_vec, now=now)
        if prof is None:
            return None
        return TrackIdentity(
            subject_id=prof.subject_id,
            name=prof.name,
            role=prof.role,
            color=prof.color,
            source="body",
            confidence=round(sim, 3),
            locked_at=timestamp,
            face_verified_at=None,
        )

    def resolve_conflicts(self, tracks: list[Any]) -> None:
        """Ensure at most one visible track holds a given subject_id at any moment."""
        by_subject: dict[UUID, list[Any]] = {}
        for tr in tracks:
            ident = getattr(tr, "identity", None)
            if ident is None:
                continue
            # Clear deleted/inactive subjects immediately.
            prof = self.profiles.get(ident.subject_id)
            if prof is None:
                tr.identity = None
                continue
            # Sync live name/color/role edits immediately without dropping the lock.
            ident.name = prof.name
            ident.role = prof.role
            ident.color = prof.color
            if tr.visible:
                by_subject.setdefault(ident.subject_id, []).append(tr)

        rank_source = {"pin": 4, "face": 3, "body": 2, "gps": 1, "fallback": 0}
        for sid, contenders in by_subject.items():
            if len(contenders) <= 1:
                continue
            contenders.sort(
                key=lambda tr: (
                    rank_source.get(tr.identity.source, 0),
                    round(float(tr.identity.confidence), 2),
                    tr.identity.face_verified_at or 0.0,
                    tr.identity.locked_at,
                ),
                reverse=True,
            )
            for loser in contenders[1:]:
                loser.identity = None

    def apply_pin(
        self,
        tracks: list[Any],
        subject_id: UUID,
        track_id: int | None,
        box: list[float] | tuple[float, float, float, float] | None,
        timestamp: float,
    ) -> bool:
        """Bind a user-clicked camera track directly to the enrolled subject (no neighbor hijacking)."""
        prof = self.profiles.get(subject_id)
        if prof is None:
            return False
        target = None
        if track_id is not None:
            target = next((tr for tr in tracks if tr.visible and tr.number == track_id), None)
        if target is None and box and len(box) == 4:
            bcx, bcy = (box[0] + box[2]) * 0.5, (box[1] + box[3]) * 0.5
            bsize = max(20.0, box[2] - box[0], box[3] - box[1])
            best_d = 0.65
            for tr in tracks:
                if not tr.visible:
                    continue
                d = float(np.hypot(tr.pose.center[0] - bcx, tr.pose.center[1] - bcy)) / bsize
                if d < best_d:
                    best_d = d
                    target = tr
        if target is None:
            return False
        # Clear any stale identity for this subject on other tracks first.
        for tr in tracks:
            if tr is not target and tr.identity is not None and tr.identity.subject_id == subject_id:
                tr.identity = None
        target.identity = TrackIdentity(
            subject_id=prof.subject_id,
            name=prof.name,
            role=prof.role,
            color=prof.color,
            source="pin",
            confidence=0.95,
            locked_at=timestamp,
            face_verified_at=timestamp,
        )
        return True

    def prune_votes(self, active_track_numbers: set[int]) -> None:
        stale = [n for n in self._face_votes if n not in active_track_numbers]
        for n in stale:
            self._face_votes.pop(n, None)
