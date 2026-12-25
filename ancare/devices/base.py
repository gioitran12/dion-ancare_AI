"""Common contracts and helpers for video device adapters."""
from dataclasses import dataclass
from datetime import datetime
from threading import Event
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

SAFE_ERRORS = frozenset({
    "source_unavailable",
    "invalid_file_fps",
    "read_failed",
    "missing_recording_timezone",
    "unsupported_protocol",
})


class SourceError(ValueError):
    """Sanitized device error whose code is safe to store in DB and expose via API."""

    def __init__(self, code: str):
        safe = code if code in SAFE_ERRORS else "invalid_input"
        super().__init__(safe)
        self.code = safe


@dataclass(frozen=True)
class FramePacket:
    frame: Any
    timestamp_s: float
    captured_at: datetime
    raw_frame: Any = None


class VideoSource(Protocol):
    is_live: bool
    protocol: str

    def read(self, stop_event: Event | None = None) -> FramePacket | None: ...

    def close(self) -> None: ...


def detect_protocol(uri: str) -> str:
    text = (uri or "").strip()
    lower = text.lower()
    if lower.startswith("rtsp://"):
        return "rtsp"
    if lower.startswith("rtsps://"):
        return "rtsps"
    if lower.startswith("http://"):
        return "http"
    if lower.startswith("https://"):
        return "https"
    if lower.startswith(("device://", "webcam://")):
        return "webcam"
    if "://" in text:
        return "unsupported"
    return "file"


def redact_source(uri: str) -> str:
    """Mask embedded credentials so logs never leak RTSP/HTTP usernames or passwords."""
    text = (uri or "").strip()
    if "://" not in text:
        return text
    parts = urlsplit(text)
    if parts.username is None and parts.password is None:
        return text
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"***@{host}" + (f":{parts.port}" if parts.port is not None else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def backoff_delay(attempt: int, base: float = 2.0, cap: float = 30.0) -> float:
    """Bounded exponential reconnect delay for offline/degraded network cameras."""
    power = max(0, min(attempt - 1, 8))
    return min(cap, base * (2 ** power))
