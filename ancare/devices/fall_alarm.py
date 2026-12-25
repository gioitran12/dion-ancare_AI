"""Post-fall local camera alarm lifecycle (auto-renew while immobile, auto-stop 5s after standing up)."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import time
from typing import Any

from .locks import allowed_fall_actions, normalize_locks

UPRIGHT_RECOVERY_ACTIVITIES = frozenset({"standing", "walking"})
NON_FALL_UPRIGHT_ACTIVITIES = frozenset({"standing", "walking", "sitting"})


@dataclass(frozen=True)
class AlarmDecision:
    """Action returned by FallAlarmCoordinator.step() for the worker to execute asynchronously."""

    action: str  # "none" | "start" | "renew" | "stop"
    allow_strobe: bool = False
    allow_siren: bool = False
    reason: str = ""
    recovery_elapsed_s: float = 0.0


@dataclass(frozen=True)
class TrackSnapshot:
    """Minimal pure-Python view of a tracked person for deterministic alarm evaluation."""

    track_id: int
    visible: bool
    activity: str | None
    in_rest_zone: bool
    fall_latched: bool
    immobility_latched: bool
    center: tuple[float, float] | None = None
    size: float = 0.0


def write_alarm_cancel_marker(camera_id: str, directory: str | None = None) -> None:
    """Signal camera worker via tmpfs that a human manually stopped the local alarm."""
    root = directory if directory is not None else os.environ.get("PREVIEW_DIR")
    if not root or not camera_id:
        return
    try:
        target = Path(root) / f"{camera_id}-alarm-cancel.json"
        tmp = target.with_suffix(".part")
        tmp.write_text(json.dumps({"ts": time.time()}), encoding="utf-8")
        tmp.replace(target)
    except OSError:
        pass


def read_alarm_cancel_ts(camera_id: str, directory: str | None = None) -> float:
    """Read last manual alarm cancellation wall-clock timestamp from tmpfs (0.0 if none)."""
    root = directory if directory is not None else os.environ.get("PREVIEW_DIR")
    if not root or not camera_id:
        return 0.0
    path = Path(root) / f"{camera_id}-alarm-cancel.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return float(data.get("ts") or 0.0)
    except (OSError, ValueError, TypeError):
        return 0.0


class FallAlarmCoordinator:
    """Tracks post-fall alarm state per camera:
    - On fall/immobility (when auto_on_fall=True): triggers ONLY unlocked strobe/siren channels.
    - While fallen person stays lying/immobile: renews alarm cyclically up to max_duration_s.
    - Once fallen person stands or walks steadily for recovery_stand_s (default 5s): auto-stops alarm.
    - Never treats track disappearance (occlusion) as standing recovery.
    - Immediately stops and halts renewal on manual cancel or when all alarm channels are hard-locked.
    """

    def __init__(
        self,
        *,
        recovery_stand_s: float = 5.0,
        renew_interval_s: float = 14.0,
        max_duration_s: float = 300.0,
        missing_renew_grace_s: float = 20.0,
        trigger_cooldown_s: float = 10.0,
    ):
        self.recovery_stand_s = max(1.0, float(recovery_stand_s))
        self.renew_interval_s = max(5.0, float(renew_interval_s))
        self.max_duration_s = max(self.renew_interval_s, float(max_duration_s))
        self.missing_renew_grace_s = max(0.0, float(missing_renew_grace_s))
        self.trigger_cooldown_s = max(0.0, float(trigger_cooldown_s))

        self.active: bool = False
        self.track_id: int | None = None
        self.started_t: float = 0.0
        self.started_wall: float = 0.0
        self.last_fire_t: float = -1e9
        self.last_seen_lying_t: float = 0.0
        self.last_fall_center: tuple[float, float] | None = None
        self.last_fall_size: float = 0.0
        self.recovery_since_t: float | None = None
        self.last_upright_t: float = -1e9
        self.upright_confirmed: bool = False
        self.active_strobe: bool = False
        self.active_siren: bool = False
        self.last_stop_reason: str = ""
        self.last_stop_t: float = -1e9
        self._last_cancel_ts: float = 0.0

    def status_dict(self, now_t: float) -> dict[str, Any]:
        """Compact JSON-safe status published to monitor meta for live UI feedback."""
        rec_s = 0.0
        if self.active and self.recovery_since_t is not None:
            rec_s = round(max(0.0, now_t - self.recovery_since_t), 1)
        return {
            "active": self.active,
            "strobe": self.active_strobe if self.active else False,
            "siren": self.active_siren if self.active else False,
            "track_id": self.track_id if self.active else None,
            "recovery_s": rec_s,
            "recovery_target_s": self.recovery_stand_s,
            "last_stop_reason": self.last_stop_reason if (now_t - self.last_stop_t) < 20.0 else "",
        }

    def _clear(self, now_t: float, reason: str) -> AlarmDecision:
        self.active = False
        self.track_id = None
        self.last_fall_center = None
        self.last_fall_size = 0.0
        self.recovery_since_t = None
        self.last_upright_t = -1e9
        self.upright_confirmed = False
        self.active_strobe = False
        self.active_siren = False
        self.last_stop_reason = reason
        self.last_stop_t = now_t
        return AlarmDecision(action="stop", reason=reason)

    def on_incident(
        self,
        track_id: int,
        now_t: float,
        hw_locks: dict[str, Any],
        *,
        now_wall: float | None = None,
        center: tuple[float, float] | None = None,
        size: float = 0.0,
    ) -> AlarmDecision:
        """Handle a new fall.suspected or immobility.detected incident on a live camera."""
        locks = normalize_locks(hw_locks)
        allow_strobe, allow_siren = allowed_fall_actions(locks)
        if not allow_strobe and not allow_siren:
            return AlarmDecision(action="none", reason="disabled_or_locked")

        if self.active:
            # Keep alarm latched on this track and cancel any partial standing recovery counter.
            self.track_id = track_id
            self.last_seen_lying_t = now_t
            if center is not None:
                self.last_fall_center = center
            if size > 0.0:
                self.last_fall_size = size
            self.recovery_since_t = None
            self.upright_confirmed = False
            return AlarmDecision(action="none", reason="already_active")

        if (now_t - self.last_fire_t) < self.trigger_cooldown_s:
            return AlarmDecision(action="none", reason="cooldown")

        self.active = True
        self.track_id = track_id
        self.started_t = now_t
        self.started_wall = now_wall if now_wall is not None else time.time()
        self.last_fire_t = now_t
        self.last_seen_lying_t = now_t
        self.last_fall_center = center
        self.last_fall_size = max(0.0, float(size))
        self.recovery_since_t = None
        self.last_upright_t = -1e9
        self.upright_confirmed = False
        self.active_strobe = allow_strobe
        self.active_siren = allow_siren
        self.last_stop_reason = ""
        return AlarmDecision(
            action="start",
            allow_strobe=allow_strobe,
            allow_siren=allow_siren,
            reason="incident_detected",
        )

    @staticmethod
    def _is_track_down(tr: TrackSnapshot) -> bool:
        if tr.activity in UPRIGHT_RECOVERY_ACTIVITIES and not tr.immobility_latched:
            return False
        return (
            (tr.activity == "lying" and not tr.in_rest_zone)
            or tr.fall_latched
            or tr.immobility_latched
        )

    def _near_fall_spot(self, tr: TrackSnapshot, radius_mult: float = 2.4) -> float | None:
        if self.last_fall_center is None or tr.center is None:
            return None
        d = math.hypot(tr.center[0] - self.last_fall_center[0], tr.center[1] - self.last_fall_center[1])
        limit = max(130.0, radius_mult * max(self.last_fall_size, tr.size, 60.0))
        return d if d <= limit else None

    def step(
        self,
        tracks: list[TrackSnapshot],
        now_t: float,
        hw_locks: dict[str, Any],
        *,
        manual_cancel_ts: float = 0.0,
    ) -> AlarmDecision:
        """Advance the post-fall alarm state on every AI frame while active."""
        if not self.active:
            return AlarmDecision(action="none")

        # 1. Manual Stop from UI/API immediately cancels the cycle.
        if manual_cancel_ts > max(self.started_wall, self._last_cancel_ts):
            self._last_cancel_ts = manual_cancel_ts
            return self._clear(now_t, "manual_stop")

        # 2. Live lock re-check: if user turned off auto_on_fall or locked all alarm channels, stop immediately.
        locks = normalize_locks(hw_locks)
        allow_strobe, allow_siren = allowed_fall_actions(locks)
        if not allow_strobe and not allow_siren:
            return self._clear(now_t, "locked_or_disabled")

        # 3. Safety duration ceiling (e.g. 5 minutes max to protect speaker & resident wellbeing).
        if (now_t - self.started_t) >= self.max_duration_s:
            return self._clear(now_t, "max_duration_reached")

        # Locate the fallen track, seamlessly re-attaching if track ID swapped during stand-up.
        target = next((tr for tr in tracks if tr.track_id == self.track_id), None)
        if target is None:
            # First preference: any visible track still fallen/immobile.
            target = next(
                (tr for tr in tracks if tr.visible and (tr.fall_latched or tr.immobility_latched)),
                None,
            )
            if target is not None:
                self.track_id = target.track_id
        if target is None and self.last_fall_center is not None:
            # If no one is lying at the fall spot anymore, re-attach to an upright person
            # standing/walking up right where the fall happened (handles ID swap on stand-up!).
            lying_near = any(
                tr.visible and self._is_track_down(tr) and self._near_fall_spot(tr, 2.0) is not None
                for tr in tracks
            )
            if not lying_near:
                upright_near = [
                    (d, tr)
                    for tr in tracks
                    if tr.visible
                    and tr.activity in UPRIGHT_RECOVERY_ACTIVITIES
                    and not tr.immobility_latched
                    for d in (self._near_fall_spot(tr, 2.4),)
                    if d is not None
                ]
                if upright_near:
                    upright_near.sort(key=lambda item: item[0])
                    target = upright_near[0][1]
                    self.track_id = target.track_id

        # 4. Evaluate recovery vs ongoing immobility.
        if target is not None and target.visible:
            is_upright = (
                target.activity in UPRIGHT_RECOVERY_ACTIVITIES
                and not target.immobility_latched
            )
            is_down = self._is_track_down(target)

            if is_down:
                # Person is still lying/immobile or dropped back down -> reset recovery timer.
                self.recovery_since_t = None
                self.upright_confirmed = False
                self.last_seen_lying_t = now_t
                if target.center is not None:
                    self.last_fall_center = target.center
                if target.size > 0.0:
                    self.last_fall_size = target.size
                if (now_t - self.last_fire_t) >= self.renew_interval_s:
                    self.last_fire_t = now_t
                    self.active_strobe = allow_strobe
                    self.active_siren = allow_siren
                    return AlarmDecision(
                        action="renew",
                        allow_strobe=allow_strobe,
                        allow_siren=allow_siren,
                        reason="still_immobile",
                    )
                return AlarmDecision(action="none", reason="monitoring")

            if is_upright:
                if self.recovery_since_t is None:
                    self.recovery_since_t = now_t
                self.last_upright_t = now_t
                elapsed = now_t - self.recovery_since_t
                if elapsed >= 1.0:
                    self.upright_confirmed = True
                if elapsed >= self.recovery_stand_s:
                    return self._clear(now_t, "recovered_standing_5s")
                return AlarmDecision(action="none", reason="recovering", recovery_elapsed_s=elapsed)

            # Non-down intermediate posture (e.g. brief bending jitter while walking, or sitting back in a chair
            # after clearly standing up): preserve countdown instead of resetting to zero or stalling forever.
            if self.recovery_since_t is not None and (
                (now_t - self.last_upright_t) <= 1.2
                or (self.upright_confirmed and target.activity in NON_FALL_UPRIGHT_ACTIVITIES)
            ):
                elapsed = now_t - self.recovery_since_t
                if elapsed >= self.recovery_stand_s:
                    return self._clear(now_t, "recovered_standing_5s")
                return AlarmDecision(action="none", reason="recovering", recovery_elapsed_s=elapsed)

            self.recovery_since_t = None
            return AlarmDecision(action="none", reason="monitoring")

        # 5. Track is missing/out of frame:
        # - If the person ALREADY stood up clearly (>=1s upright) and then walked out of view (with nobody
        #   left lying at the fall spot), finish the 5s recovery timer and auto-stop cleanly!
        # - If they NEVER stood up (occluded behind a desk right after falling), NEVER treat disappearance as recovery!
        anyone_still_down = any(tr.visible and self._is_track_down(tr) for tr in tracks)
        if self.upright_confirmed and self.recovery_since_t is not None and not anyone_still_down:
            elapsed = now_t - self.recovery_since_t
            if elapsed >= self.recovery_stand_s:
                return self._clear(now_t, "recovered_walked_away")
            return AlarmDecision(action="none", reason="recovering", recovery_elapsed_s=elapsed)

        self.recovery_since_t = None
        since_seen = now_t - self.last_seen_lying_t
        if since_seen <= self.missing_renew_grace_s:
            if (now_t - self.last_fire_t) >= self.renew_interval_s:
                self.last_fire_t = now_t
                self.active_strobe = allow_strobe
                self.active_siren = allow_siren
                return AlarmDecision(
                    action="renew",
                    allow_strobe=allow_strobe,
                    allow_siren=allow_siren,
                    reason="occluded_grace_renew",
                )
            return AlarmDecision(action="none", reason="occluded_waiting")

        # After missing past grace window + current 15s burst finishes, retire quietly without claiming recovery.
        if (now_t - self.last_fire_t) >= (self.renew_interval_s + 2.0):
            return self._clear(now_t, "track_lost_expired")
        return AlarmDecision(action="none", reason="occluded_cooldown")
