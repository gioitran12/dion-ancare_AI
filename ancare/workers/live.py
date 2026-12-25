"""Drain RTSP/HTTP decoders with low CPU and stutter-free decoupled preview encoding."""
import json
import os
from pathlib import Path
from threading import Condition, Event, Thread
import time

import cv2


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def downscale_frame(frame, max_width: int | None = None):
    """Resize high-res frames (e.g. 2K RTSP) once with fast INTER_LINEAR before inference and preview."""
    limit = max_width if max_width is not None else _env_int("AI_MAX_WIDTH", 960, minimum=320)
    height, width = frame.shape[:2]
    if width <= limit:
        return frame
    new_h = max(2, round(height * limit / width))
    return cv2.resize(frame, (limit, new_h), interpolation=cv2.INTER_LINEAR)


def has_active_viewer(directory: str | None = None, max_age_s: float = 6.0) -> bool:
    """True when monitor has touched the tmpfs viewer heartbeat within max_age_s."""
    root = directory if directory is not None else os.environ.get("PREVIEW_DIR")
    if not root:
        return False
    marker = Path(root) / ".viewer"
    try:
        return (time.time() - marker.stat().st_mtime) <= max_age_s
    except FileNotFoundError:
        return False


def has_enroll_session(directory: str | None = None, max_age_s: float = 12.0) -> bool:
    """True when a browser has the Face Scan modal open (requests 1Hz crisp hi-res frame on tmpfs)."""
    root = directory if directory is not None else os.environ.get("PREVIEW_DIR")
    if not root:
        return False
    marker = Path(root) / ".enroll"
    try:
        return (time.time() - marker.stat().st_mtime) <= max_age_s
    except FileNotFoundError:
        return False


def has_zoom_session(camera: str, directory: str | None = None, max_age_s: float = 8.0) -> bool:
    """True when a browser has active digital zoom (ePTZ) on this camera, boosting live JPEG to 1920px."""
    root = directory if directory is not None else os.environ.get("PREVIEW_DIR")
    if not root or not camera:
        return False
    marker = Path(root) / f".{camera}.zoom"
    try:
        return (time.time() - marker.stat().st_mtime) <= max_age_s
    except FileNotFoundError:
        return False


def publish(camera: str, mode: str, frame, quality: int = 70, max_width: int = 960):
    directory = os.environ.get("PREVIEW_DIR")
    if not directory:
        return
    frame = downscale_frame(frame, max_width=max_width)
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if ok:
        target = Path(directory) / f"{camera}-{mode}.jpg"
        temp = target.with_suffix(".part")
        temp.write_bytes(encoded.tobytes())
        temp.replace(target)


def publish_meta(camera: str, payload: dict):
    """Atomically publish lightweight AI overlay metadata JSON to tmpfs for 20+ FPS canvas rendering."""
    directory = os.environ.get("PREVIEW_DIR")
    if not directory:
        return
    target = Path(directory) / f"{camera}-meta.json"
    temp = target.with_suffix(".part")
    temp.write_bytes(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    temp.replace(target)


def save_snapshot(event_id, frame):
    directory = os.environ.get("SNAPSHOT_DIR")
    if not directory:
        return
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    frame = downscale_frame(frame, max_width=960)
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if ok:
        target = root / f"{event_id}.jpg"
        temp = target.with_suffix(".part")
        temp.write_bytes(encoded.tobytes())
        temp.replace(target)


class LatestFrame:
    """Continuously drains packets via grab(); decodes only when needed and encodes preview on a separate thread."""

    def __init__(self, capture, camera: str):
        self.capture = capture
        self.camera = camera
        self.changed = Condition()
        self._enc_cond = Condition()
        self.stop = Event()
        self.frame = None
        self.raw_frame = None
        self.sequence = 0
        self.consumed = 0
        self._need_frame = True
        self._enc_frame = None
        self._enc_raw = None
        self._enc_seq = 0
        self._started_at = time.monotonic()
        self.max_width = _env_int("AI_MAX_WIDTH", 960, minimum=320)
        self.preview_fps = _env_int("LIVE_PREVIEW_FPS", 25, minimum=5)
        self.preview_interval = 1.0 / self.preview_fps
        self.enc_thread = Thread(target=self._run_encoder, daemon=True)
        self.enc_thread.start()
        self.thread = Thread(target=self.run, daemon=True)
        self.thread.start()

    def _run_encoder(self):
        """Dedicated 1-slot JPEG encoder so RTSP grab/retrieve never stalls on JPEG compression."""
        cv2.setNumThreads(1)
        seen = 0
        raw_due = 0.0
        zoom_check_due = 0.0
        zoom_active = False
        while not self.stop.is_set():
            with self._enc_cond:
                while self._enc_seq == seen and not self.stop.is_set():
                    self._enc_cond.wait(timeout=0.5)
                if self.stop.is_set():
                    break
                frame = self._enc_frame
                raw = self._enc_raw
                seen = self._enc_seq
            now = time.monotonic()
            if now >= zoom_check_due:
                zoom_active = has_zoom_session(self.camera)
                zoom_check_due = now + 0.5
            if zoom_active and raw is not None:
                publish(self.camera, "live", raw, quality=76, max_width=1920)
            elif frame is not None:
                publish(self.camera, "live", frame, quality=68)
            if raw is not None and now >= raw_due and has_enroll_session():
                publish(self.camera, "raw", raw, quality=86, max_width=1920)
                raw_due = now + 1.0

    def run(self):
        cv2.setNumThreads(1)
        live_due = 0.0
        viewer_check_due = 0.0
        viewer_active = True
        consecutive_errors = 0
        try:
            while not self.stop.is_set():
                if not self.capture.grab():
                    consecutive_errors += 1
                    if consecutive_errors >= 8:
                        break
                    self.stop.wait(0.03)
                    continue
                now = time.monotonic()
                if now >= viewer_check_due:
                    viewer_active = (now - self._started_at) < 3.0 or has_active_viewer()
                    viewer_check_due = now + 1.0

                # At >= 24 FPS target, forward every camera frame without beat-skipping jitter.
                want_preview = viewer_active and (self.preview_fps >= 24 or now >= live_due)
                want_ai = self._need_frame
                if not want_preview and not want_ai:
                    consecutive_errors = 0
                    continue

                ok, raw = self.capture.retrieve()
                if not ok or raw is None:
                    consecutive_errors += 1
                    if consecutive_errors >= 8:
                        break
                    self.stop.wait(0.02)
                    continue
                consecutive_errors = 0
                frame = downscale_frame(raw, max_width=self.max_width)
                with self.changed:
                    self.frame = frame
                    self.raw_frame = raw
                    self.sequence += 1
                    self._need_frame = False
                    self.changed.notify_all()
                if want_preview:
                    with self._enc_cond:
                        self._enc_frame = frame
                        self._enc_raw = raw
                        self._enc_seq += 1
                        self._enc_cond.notify()
                    if self.preview_fps < 24:
                        live_due = now + self.preview_interval
        finally:
            self.stop.set()
            with self.changed:
                self.changed.notify_all()
            with self._enc_cond:
                self._enc_cond.notify_all()

    def read_with_raw(self, stop_event: Event | None = None, timeout: float = 15.0):
        deadline = time.monotonic() + timeout
        with self.changed:
            if self.sequence == self.consumed:
                self._need_frame = True
            while self.sequence == self.consumed and not self.stop.is_set():
                if stop_event is not None and stop_event.is_set():
                    return False, None, None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False, None, None
                self.changed.wait(timeout=min(0.25, remaining))
            if self.stop.is_set() and self.sequence == self.consumed:
                return False, None, None
            self.consumed = self.sequence
            return True, self.frame, self.raw_frame

    def read(self, stop_event: Event | None = None, timeout: float = 15.0):
        ok, frame, _ = self.read_with_raw(stop_event=stop_event, timeout=timeout)
        return ok, frame

    def close(self):
        self.stop.set()
        with self.changed:
            self.changed.notify_all()
        with self._enc_cond:
            self._enc_cond.notify_all()
        self.thread.join(timeout=2.0)
        self.enc_thread.join(timeout=1.0)
