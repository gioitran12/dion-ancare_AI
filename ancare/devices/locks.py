"""Persistent per-camera hardware feature hard-locks (blocks manual UI/API AND fall auto-triggers)."""
from __future__ import annotations

from typing import Any

from .isapi import DeviceControlError

LOCK_KEYS = ("audio", "light", "strobe", "siren", "auto_on_fall")

DEFAULT_HARDWARE_LOCKS: dict[str, bool] = {
    "audio": False,
    "light": False,
    "strobe": False,
    "siren": True,       # Locked by default for safe indoor/office operation.
    "auto_on_fall": False,
}

FEATURE_LABELS_VI = {
    "audio": "Đàm thoại 2 chiều (Loa/Mic)",
    "light": "Đèn rọi trắng",
    "strobe": "Đèn chớp Xanh-Đỏ",
    "siren": "Còi hú báo động",
}


def normalize_locks(raw: Any) -> dict[str, bool]:
    """Return a normalized 5-key lock dictionary with safe defaults."""
    out = dict(DEFAULT_HARDWARE_LOCKS)
    if isinstance(raw, dict):
        for k in LOCK_KEYS:
            if k in raw and raw[k] is not None:
                out[k] = bool(raw[k])
    return out


def merge_locks(current: Any, patch: dict[str, Any]) -> dict[str, bool]:
    """Apply a partial lock update onto an existing lock dict."""
    merged = normalize_locks(current)
    for k in LOCK_KEYS:
        if k in patch and patch[k] is not None:
            merged[k] = bool(patch[k])
    return merged


def assert_feature_unlocked(locks: dict[str, bool], feature: str) -> None:
    """Raise HTTP 423 Locked if the requested hardware feature is hard-locked."""
    if locks.get(feature, False):
        label = FEATURE_LABELS_VI.get(feature, feature)
        raise DeviceControlError(
            f"{feature}_locked",
            f"Chức năng {label} đang bị KHÓA CỨNG. Hãy mở khóa trước khi sử dụng.",
            423,
        )


def allowed_fall_actions(locks: dict[str, bool]) -> tuple[bool, bool]:
    """Return (allow_strobe, allow_siren) for automatic fall deterrence strictly honoring hard locks."""
    norm = normalize_locks(locks)
    if not norm["auto_on_fall"]:
        return False, False
    return (not norm["strobe"]), (not norm["siren"])
