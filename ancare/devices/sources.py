"""Concrete VideoSource adapters for IP streams (RTSP/HTTP), local webcams, and files."""
from datetime import datetime, timedelta, timezone
import math
import os
from pathlib import Path
from threading import Event
import time

import cv2

from ancare.workers.live import LatestFrame
from .base import FramePacket, SourceError, detect_protocol


class StreamSource:
    """Pulls live frames from network cameras (RTSP/RTSPS/HTTP/HTTPS MJPEG or HLS)."""

    is_live = True

    def __init__(self, uri: str, camera_id: str, protocol: str, open_timeout_ms: int = 15000, read_timeout_ms: int = 15000):
        self.protocol = protocol
        self.read_timeout_s = max(2.0, read_timeout_ms / 1000.0)
        self.capture = cv2.VideoCapture(uri, cv2.CAP_FFMPEG, [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, open_timeout_ms,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC, read_timeout_ms,
        ])
        if not self.capture.isOpened():
            self.capture.release()
            raise SourceError("source_unavailable")
        self.reader = LatestFrame(self.capture, camera_id)

    def read(self, stop_event: Event | None = None) -> FramePacket | None:
        ok, frame, raw = self.reader.read_with_raw(stop_event=stop_event, timeout=self.read_timeout_s)
        if stop_event is not None and stop_event.is_set():
            return None
        if not ok or frame is None:
            raise SourceError("read_failed")
        return FramePacket(
            frame=frame, timestamp_s=time.monotonic(), captured_at=datetime.now(timezone.utc), raw_frame=raw
        )

    def close(self) -> None:
        self.reader.close()
        self.capture.release()


class WebcamSource:
    """Pulls live frames from a locally attached USB/V4L2 camera (`device://0`)."""

    is_live = True
    protocol = "webcam"

    def __init__(self, uri: str, camera_id: str):
        raw_index = uri.split("://", 1)[1].strip()
        if not raw_index.isdigit():
            raise SourceError("source_unavailable")
        self.capture = cv2.VideoCapture(int(raw_index))
        if not self.capture.isOpened():
            self.capture.release()
            raise SourceError("source_unavailable")
        self.reader = LatestFrame(self.capture, camera_id)

    def read(self, stop_event: Event | None = None) -> FramePacket | None:
        ok, frame, raw = self.reader.read_with_raw(stop_event=stop_event, timeout=10.0)
        if stop_event is not None and stop_event.is_set():
            return None
        if not ok or frame is None:
            raise SourceError("read_failed")
        return FramePacket(
            frame=frame, timestamp_s=time.monotonic(), captured_at=datetime.now(timezone.utc), raw_frame=raw
        )

    def close(self) -> None:
        self.reader.close()
        self.capture.release()


class FileSource:
    """Reads recorded video clips with fixed FPS for testing and deterministic replay."""

    is_live = False
    protocol = "file"

    def __init__(self, uri: str, recording_started_at: str | None = None):
        if not uri or not Path(uri).is_file():
            raise SourceError("source_unavailable")
        started_raw = recording_started_at if recording_started_at is not None else os.environ.get("RECORDING_STARTED_AT")
        if not started_raw:
            raise SourceError("missing_recording_timezone")
        try:
            self.start = datetime.fromisoformat(started_raw)
        except ValueError as exc:
            raise SourceError("missing_recording_timezone") from exc
        if self.start.utcoffset() is None:
            raise SourceError("missing_recording_timezone")
        self.capture = cv2.VideoCapture(uri)
        if not self.capture.isOpened():
            self.capture.release()
            raise SourceError("source_unavailable")
        self.fps = self.capture.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(self.fps) or self.fps <= 0:
            self.capture.release()
            raise SourceError("invalid_file_fps")
        self.index = 0

    def read(self, stop_event: Event | None = None) -> FramePacket | None:
        if stop_event is not None and stop_event.is_set():
            return None
        ok, frame = self.capture.read()
        if not ok:
            if self.index == 0:
                raise SourceError("read_failed")
            return None
        t = self.index / self.fps
        self.index += 1
        return FramePacket(frame=frame, timestamp_s=t, captured_at=self.start + timedelta(seconds=t), raw_frame=frame)

    def close(self) -> None:
        self.capture.release()


def open_source(uri: str, camera_id: str, recording_started_at: str | None = None):
    """Instantiate the appropriate VideoSource adapter for a camera URI."""
    protocol = detect_protocol(uri)
    if protocol in {"rtsp", "rtsps", "http", "https"}:
        return StreamSource(uri, camera_id, protocol)
    if protocol == "webcam":
        return WebcamSource(uri, camera_id)
    if protocol == "file":
        return FileSource(uri, recording_started_at=recording_started_at)
    raise SourceError("unsupported_protocol")
