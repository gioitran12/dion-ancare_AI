"""Device adapter layer separating camera hardware/protocols from AI inference."""
from .base import SAFE_ERRORS, FramePacket, SourceError, VideoSource, backoff_delay, detect_protocol, redact_source
from .control import CameraControlManager, control_manager
from .fall_alarm import (
    AlarmDecision,
    FallAlarmCoordinator,
    TrackSnapshot,
    read_alarm_cancel_ts,
    write_alarm_cancel_marker,
)
from .isapi import DeviceCapabilities, DeviceControlError
from .locks import (
    DEFAULT_HARDWARE_LOCKS,
    LOCK_KEYS,
    allowed_fall_actions,
    assert_feature_unlocked,
    merge_locks,
    normalize_locks,
)

__all__ = [
    "SAFE_ERRORS",
    "FramePacket",
    "SourceError",
    "VideoSource",
    "detect_protocol",
    "redact_source",
    "backoff_delay",
    "CameraControlManager",
    "control_manager",
    "AlarmDecision",
    "FallAlarmCoordinator",
    "TrackSnapshot",
    "read_alarm_cancel_ts",
    "write_alarm_cancel_marker",
    "DeviceCapabilities",
    "DeviceControlError",
    "DEFAULT_HARDWARE_LOCKS",
    "LOCK_KEYS",
    "allowed_fall_actions",
    "assert_feature_unlocked",
    "merge_locks",
    "normalize_locks",
]
