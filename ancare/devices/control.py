"""Unified camera hardware control manager (ISAPI + ONVIF) resolving credentials safely via source_ref."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from .isapi import (
    CameraEndpoint,
    DeviceCapabilities,
    DeviceControlError,
    HikvisionISAPIClient,
    HikvisionTwoWayAudioSession,
    parse_camera_endpoint,
)
from .onvif import ONVIFClient

log = logging.getLogger("ancare.devices.control")

CAP_CACHE_TTL_S = 45.0
UNREACHABLE_CACHE_TTL_S = 3.0


class CameraControlManager:
    """Resolves camera source_ref env URIs to ISAPI/ONVIF controllers with capability caching and audio locks."""

    def __init__(self):
        self._cap_cache: dict[str, tuple[float, DeviceCapabilities]] = {}
        self._audio_locks: dict[str, asyncio.Lock] = {}
        self._active_audio: dict[str, HikvisionTwoWayAudioSession] = {}

    def register_audio_session(self, camera_id: str, session: HikvisionTwoWayAudioSession) -> None:
        self._active_audio[camera_id] = session

    def unregister_audio_session(self, camera_id: str, session: HikvisionTwoWayAudioSession) -> None:
        if self._active_audio.get(camera_id) is session:
            self._active_audio.pop(camera_id, None)

    async def force_close_audio(self, camera_id: str) -> None:
        session = self._active_audio.pop(camera_id, None)
        if session is not None:
            await session.close()

    def audio_lock(self, camera_id: str) -> asyncio.Lock:
        lock = self._audio_locks.get(camera_id)
        if lock is None:
            lock = asyncio.Lock()
            self._audio_locks[camera_id] = lock
        return lock

    def resolve_endpoint(self, source_ref: str | None) -> CameraEndpoint | None:
        if not source_ref:
            return None
        uri = os.environ.get(source_ref, "").strip()
        if not uri:
            return None
        port_override: int | None = None
        raw_port = os.environ.get(f"{source_ref}_HTTP_PORT", "").strip()
        if raw_port.isdigit():
            port_override = int(raw_port)
        return parse_camera_endpoint(uri, http_port_override=port_override)

    async def get_capabilities(
        self,
        camera_id: str,
        source_ref: str | None,
        *,
        force_refresh: bool = False,
    ) -> DeviceCapabilities:
        now = time.monotonic()
        cached = self._cap_cache.get(camera_id)
        if not force_refresh and cached is not None:
            ttl = CAP_CACHE_TTL_S if cached[1].reachable else UNREACHABLE_CACHE_TTL_S
            if (now - cached[0]) < ttl:
                return cached[1]

        endpoint = self.resolve_endpoint(source_ref)
        if endpoint is None:
            caps = DeviceCapabilities(protocol="none", reachable=False)
            self._cap_cache[camera_id] = (now, caps)
            return caps

        # Try Hikvision ISAPI first (fastest & richest active deterrence + full-duplex 2-way audio).
        isapi = HikvisionISAPIClient(endpoint)
        try:
            caps = await isapi.probe_capabilities()
            self._cap_cache[camera_id] = (now, caps)
            return caps
        except DeviceControlError:
            pass

        # Fallback to ONVIF SOAP if ISAPI is not supported on this device.
        onvif = ONVIFClient(endpoint)
        try:
            caps = await onvif.probe_capabilities()
            self._cap_cache[camera_id] = (now, caps)
            return caps
        except DeviceControlError:
            caps = DeviceCapabilities(protocol="none", reachable=False)
            self._cap_cache[camera_id] = (now, caps)
            return caps

    def invalidate_cache(self, camera_id: str) -> None:
        self._cap_cache.pop(camera_id, None)

    async def _require_endpoint_and_caps(
        self, camera_id: str, source_ref: str | None
    ) -> tuple[CameraEndpoint, DeviceCapabilities]:
        endpoint = self.resolve_endpoint(source_ref)
        if endpoint is None:
            raise DeviceControlError(
                "control_not_configured",
                "Camera này không có địa chỉ mạng ISAPI/ONVIF để điều khiển phần cứng.",
                501,
            )
        caps = await self.get_capabilities(camera_id, source_ref)
        if not caps.reachable or caps.protocol == "none":
            caps = await self.get_capabilities(camera_id, source_ref, force_refresh=True)
        if not caps.reachable or caps.protocol == "none":
            raise DeviceControlError(
                "device_unreachable",
                "Không kết nối được ISAPI/ONVIF của camera.",
                502,
            )
        return endpoint, caps

    async def trigger_strobe(
        self,
        camera_id: str,
        source_ref: str | None,
        *,
        action: str,
        duration_s: int | None = None,
        frequency: str | None = None,
    ) -> dict[str, Any]:
        endpoint, caps = await self._require_endpoint_and_caps(camera_id, source_ref)
        if caps.protocol == "isapi":
            if not caps.supports_strobe_light:
                raise DeviceControlError("strobe_unsupported", "Camera không có đèn chớp cảnh báo.", 501)
            res = await HikvisionISAPIClient(endpoint).trigger_strobe(
                action, duration_s=duration_s, frequency=frequency
            )
            if duration_s is not None:
                caps.strobe_duration_s = duration_s
            if frequency is not None:
                caps.strobe_frequency = frequency
            return res
        if caps.protocol == "onvif" and caps.relay_tokens:
            return await ONVIFClient(endpoint).set_relay_state(caps.relay_tokens[0], active=(action == "start"))
        raise DeviceControlError("strobe_unsupported", "Camera không hỗ trợ đèn chớp cảnh báo.", 501)

    async def trigger_siren(
        self,
        camera_id: str,
        source_ref: str | None,
        *,
        action: str,
        audio_id: int | None = None,
        volume: int | None = None,
        repeat: int | None = None,
    ) -> dict[str, Any]:
        endpoint, caps = await self._require_endpoint_and_caps(camera_id, source_ref)
        if caps.protocol == "isapi":
            if not caps.supports_siren:
                raise DeviceControlError("siren_unsupported", "Camera không có còi báo động tích hợp.", 501)
            if action in {"start", "test"}:
                # Release any live browser two-way audio session so the camera speaker isn't busy.
                await self.force_close_audio(camera_id)
            res = await HikvisionISAPIClient(endpoint).trigger_siren(
                action, audio_id=audio_id, volume=volume, repeat=repeat
            )
            if audio_id is not None:
                caps.siren_audio_id = audio_id
            if volume is not None:
                caps.siren_volume = volume
            if repeat is not None:
                caps.siren_repeat = repeat
            return res
        if caps.protocol == "onvif" and caps.relay_tokens:
            token = caps.relay_tokens[1] if len(caps.relay_tokens) > 1 else caps.relay_tokens[0]
            return await ONVIFClient(endpoint).set_relay_state(token, active=(action != "stop"))
        raise DeviceControlError("siren_unsupported", "Camera không hỗ trợ còi báo động.", 501)

    async def set_white_light(
        self,
        camera_id: str,
        source_ref: str | None,
        *,
        mode: str,
        brightness: int | None = None,
    ) -> dict[str, Any]:
        endpoint, caps = await self._require_endpoint_and_caps(camera_id, source_ref)
        if caps.protocol == "isapi":
            if not caps.supports_white_light:
                raise DeviceControlError("light_unsupported", "Camera không hỗ trợ điều khiển đèn rọi.", 501)
            res = await HikvisionISAPIClient(endpoint).set_white_light(mode, brightness=brightness)
            self.invalidate_cache(camera_id)
            return res
        raise DeviceControlError("light_unsupported", "Chỉ hỗ trợ đèn rọi trắng qua ISAPI.", 501)

    async def trigger_panic(
        self,
        camera_id: str,
        source_ref: str | None,
        *,
        action: str,
        duration_s: int = 15,
        audio_id: int | None = 1,
        volume: int | None = 80,
        repeat: int | None = 3,
        allow_strobe: bool = True,
        allow_siren: bool = True,
    ) -> dict[str, Any]:
        """Trigger or stop strobe light and siren simultaneously while strictly honoring feature locks."""
        endpoint, caps = await self._require_endpoint_and_caps(camera_id, source_ref)
        if action == "start" and not allow_strobe and not allow_siren:
            raise DeviceControlError(
                "alarm_locked",
                "Cả Đèn chớp Xanh-Đỏ và Còi hú đều đang bị KHÓA CỨNG.",
                423,
            )
        results: dict[str, Any] = {"ok": True, "action": action, "protocol": caps.protocol}
        errors: list[str] = []
        skipped: list[str] = []
        do_strobe = caps.supports_strobe_light and (action == "stop" or allow_strobe)
        do_siren = caps.supports_siren and (action == "stop" or allow_siren)
        if action == "start" and caps.supports_strobe_light and not allow_strobe:
            skipped.append("strobe_locked")
        if action == "start" and caps.supports_siren and not allow_siren:
            skipped.append("siren_locked")
        if do_strobe:
            try:
                results["strobe"] = await self.trigger_strobe(
                    camera_id, source_ref, action=action, duration_s=duration_s, frequency="high"
                )
            except DeviceControlError as exc:
                errors.append(exc.detail)
        if do_siren:
            try:
                results["siren"] = await self.trigger_siren(
                    camera_id,
                    source_ref,
                    action=action,
                    audio_id=audio_id,
                    volume=volume,
                    repeat=repeat,
                )
            except DeviceControlError as exc:
                errors.append(exc.detail)
        if errors and "strobe" not in results and "siren" not in results:
            raise DeviceControlError("panic_failed", "; ".join(errors), 502)
        if errors:
            results["warnings"] = errors
        if skipped:
            results["skipped"] = skipped
        return results

    async def set_audio_settings(
        self,
        camera_id: str,
        source_ref: str | None,
        *,
        speaker_volume: int | None = None,
        mic_volume: int | None = None,
        noise_reduce: bool | None = None,
    ) -> dict[str, Any]:
        endpoint, caps = await self._require_endpoint_and_caps(camera_id, source_ref)
        if caps.protocol != "isapi" or not caps.supports_two_way_audio:
            raise DeviceControlError("audio_unsupported", "Camera không hỗ trợ cấu hình đàm thoại 2 chiều.", 501)
        res = await HikvisionISAPIClient(endpoint).set_audio_settings(
            speaker_volume=speaker_volume, mic_volume=mic_volume, noise_reduce=noise_reduce
        )
        self.invalidate_cache(camera_id)
        return res

    async def open_two_way_audio(
        self, camera_id: str, source_ref: str | None
    ) -> HikvisionTwoWayAudioSession:
        endpoint, caps = await self._require_endpoint_and_caps(camera_id, source_ref)
        if caps.protocol != "isapi" or not caps.supports_two_way_audio:
            raise DeviceControlError("audio_unsupported", "Camera không hỗ trợ đàm thoại 2 chiều ISAPI.", 501)
        session = HikvisionTwoWayAudioSession(endpoint, channel=1)
        await session.open()
        return session


control_manager = CameraControlManager()
