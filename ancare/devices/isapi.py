"""Hikvision ISAPI hardware control: active deterrence (red/blue strobe, siren, spotlight) and 2-way audio."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import logging
import os
import re
from typing import Any
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

import httpx

from .audio_codec import ULAW_SILENCE_BYTE, alaw_to_ulaw, ulaw_to_alaw

log = logging.getLogger("ancare.devices.isapi")

XML_NS = "http://www.hikvision.com/ver20/XMLSchema"
STROBE_FREQUENCIES = frozenset({"high", "medium", "low", "normallyOn"})
LIGHT_MODE_MAP = {
    "on": "colorVuWhiteLight",
    "auto": "eventIntelligence",
    "ir": "irLight",
    "off": "close",
}
LIGHT_MODE_REVERSE = {v: k for k, v in LIGHT_MODE_MAP.items()}


class DeviceControlError(RuntimeError):
    """Sanitized hardware control error (never embeds camera credentials or URLs)."""

    def __init__(self, code: str, detail: str = "", status_code: int = 502):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code
        self.status_code = status_code


@dataclass(frozen=True)
class CameraEndpoint:
    host: str
    http_port: int
    username: str
    password: str
    scheme: str = "http"

    @property
    def base_url(self) -> str:
        default_port = 443 if self.scheme == "https" else 80
        port_part = "" if self.http_port == default_port else f":{self.http_port}"
        return f"{self.scheme}://{self.host}{port_part}"


def parse_camera_endpoint(source_uri: str, http_port_override: int | None = None) -> CameraEndpoint | None:
    """Derive an HTTP management endpoint from an RTSP/HTTP camera URI without logging credentials."""
    raw = (source_uri or "").strip()
    if "://" not in raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme.lower() not in {"rtsp", "rtsps", "http", "https"} or not parts.hostname:
        return None
    scheme = "https" if parts.scheme.lower() == "https" else "http"
    if http_port_override is not None:
        port = http_port_override
    elif parts.scheme.lower() in {"http", "https"} and parts.port:
        port = parts.port
    else:
        port = 443 if scheme == "https" else 80
    return CameraEndpoint(
        host=parts.hostname,
        http_port=port,
        username=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
        scheme=scheme,
    )


def parse_www_authenticate(header: str) -> dict[str, str]:
    """Parse HTTP Digest WWW-Authenticate challenge parameters."""
    out: dict[str, str] = {}
    for m in re.finditer(r'(\w+)=(?:"([^"]*)"|([^,\s]*))', header or ""):
        out[m.group(1).lower()] = m.group(2) if m.group(2) is not None else m.group(3)
    return out


def build_digest_header(
    method: str,
    path: str,
    username: str,
    password: str,
    challenge: dict[str, str],
    nc: int = 1,
) -> str:
    """Construct an RFC 2617/7616 HTTP Digest Authorization header for streaming sockets."""
    realm = challenge.get("realm", "")
    nonce = challenge.get("nonce", "")
    qop_opts = [q.strip() for q in challenge.get("qop", "").split(",") if q.strip()]
    algo = (challenge.get("algorithm") or "MD5").upper()
    hash_fn = hashlib.sha256 if "SHA-256" in algo else hashlib.md5

    ha1 = hash_fn(f"{username}:{realm}:{password}".encode("utf-8")).hexdigest()
    ha2 = hash_fn(f"{method.upper()}:{path}".encode("utf-8")).hexdigest()
    if "auth" in qop_opts:
        cnonce = os.urandom(8).hex()
        nc_hex = f"{nc:08x}"
        resp = hash_fn(f"{ha1}:{nonce}:{nc_hex}:{cnonce}:auth:{ha2}".encode("utf-8")).hexdigest()
        algo_part = f", algorithm={algo}" if challenge.get("algorithm") else ""
        return (
            f'Digest username="{username}", realm="{realm}", nonce="{nonce}", uri="{path}"'
            f'{algo_part}, qop=auth, nc={nc_hex}, cnonce="{cnonce}", response="{resp}"'
        )
    resp = hash_fn(f"{ha1}:{nonce}:{ha2}".encode("utf-8")).hexdigest()
    return f'Digest username="{username}", realm="{realm}", nonce="{nonce}", uri="{path}", response="{resp}"'


def _xml_text(root: ET.Element | None, tag_name: str, default: str = "") -> str:
    if root is None:
        return default
    for el in root.iter():
        if el.tag.endswith(f"}}{tag_name}") or el.tag == tag_name:
            return (el.text or "").strip()
    return default


def _parse_xml(body: str) -> ET.Element | None:
    try:
        return ET.fromstring(body)
    except ET.ParseError:
        return None


@dataclass
class DeviceCapabilities:
    protocol: str = "none"  # "isapi" | "onvif" | "none"
    reachable: bool = False
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    supports_two_way_audio: bool = False
    audio_codec: str = "G.711ulaw"
    speaker_volume: int = 50
    mic_volume: int = 100
    supports_strobe_light: bool = False
    strobe_light_type: str = ""
    strobe_duration_s: int = 15
    strobe_frequency: str = "medium"
    supports_siren: bool = False
    siren_volume: int = 100
    siren_audio_id: int = 1
    siren_repeat: int = 5
    siren_tones: list[dict[str, Any]] = field(default_factory=list)
    supports_white_light: bool = False
    white_light_mode: str = "auto"
    white_light_brightness: int = 100
    onvif_enabled: bool = False
    relay_tokens: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol,
            "reachable": self.reachable,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "firmware": self.firmware,
            "supports_two_way_audio": self.supports_two_way_audio,
            "audio_codec": self.audio_codec,
            "speaker_volume": self.speaker_volume,
            "mic_volume": self.mic_volume,
            "supports_strobe_light": self.supports_strobe_light,
            "strobe_light_type": self.strobe_light_type,
            "strobe_duration_s": self.strobe_duration_s,
            "strobe_frequency": self.strobe_frequency,
            "supports_siren": self.supports_siren,
            "siren_volume": self.siren_volume,
            "siren_audio_id": self.siren_audio_id,
            "siren_repeat": self.siren_repeat,
            "siren_tones": self.siren_tones,
            "supports_white_light": self.supports_white_light,
            "white_light_mode": self.white_light_mode,
            "white_light_brightness": self.white_light_brightness,
            "onvif_enabled": self.onvif_enabled,
            "relay_tokens": self.relay_tokens,
        }


class HikvisionISAPIClient:
    """Async Hikvision ISAPI client using HTTP Digest Auth."""

    def __init__(self, endpoint: CameraEndpoint, timeout_s: float = 5.0):
        self.endpoint = endpoint
        self.timeout_s = timeout_s

    def _auth(self) -> httpx.DigestAuth:
        return httpx.DigestAuth(self.endpoint.username, self.endpoint.password)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        content: bytes | str | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> httpx.Response:
        url = f"{self.endpoint.base_url}{path}"
        req_headers = dict(headers or {})
        eff_timeout = timeout or self.timeout_s
        for attempt in range(2):
            try:
                if client is not None:
                    return await client.request(
                        method,
                        url,
                        content=content,
                        json=json_body,
                        headers=req_headers,
                        timeout=eff_timeout,
                    )
                async with httpx.AsyncClient(
                    auth=self._auth(),
                    timeout=eff_timeout,
                    verify=False,
                ) as owned_client:
                    return await owned_client.request(
                        method,
                        url,
                        content=content,
                        json=json_body,
                        headers=req_headers,
                    )
            except UnicodeError as exc:
                # Hikvision embedded HTTP servers occasionally emit a corrupted non-ASCII byte in
                # WWW-Authenticate under concurrent load; retry once cleanly before failing.
                if attempt == 0:
                    await asyncio.sleep(0.08)
                    continue
                raise DeviceControlError("camera_auth_header_corrupt", "Header xác thực ISAPI camera bị lỗi tạm thời.", 502) from exc
            except httpx.TimeoutException as exc:
                raise DeviceControlError("camera_timeout", "Camera không phản hồi kịp thời.", 504) from exc
            except httpx.HTTPError as exc:
                raise DeviceControlError("camera_unreachable", "Không kết nối được tới camera qua mạng nội bộ.", 502) from exc
        raise DeviceControlError("camera_unreachable", "Không kết nối được tới camera qua mạng nội bộ.", 502)

    async def probe_capabilities(self) -> DeviceCapabilities:
        """Query read-only ISAPI endpoints to discover supported audio, strobe, siren, and light controls."""
        caps = DeviceCapabilities(protocol="isapi")
        sem = asyncio.Semaphore(2)
        limits = httpx.Limits(max_connections=2, max_keepalive_connections=2)
        async with httpx.AsyncClient(
            auth=self._auth(),
            timeout=3.5,
            verify=False,
            limits=limits,
        ) as client:
            info_resp = await self._request("GET", "/ISAPI/System/deviceInfo", timeout=3.5, client=client)
            if info_resp.status_code == 401:
                raise DeviceControlError("auth_failed", "Sai thông tin xác thực ISAPI của camera.", 502)
            if info_resp.status_code != 200:
                raise DeviceControlError("unsupported_device", "Camera không hỗ trợ giao thức Hikvision ISAPI.", 501)

            info_xml = _parse_xml(info_resp.text)
            caps.reachable = True
            caps.manufacturer = _xml_text(info_xml, "manufacturer", "Hikvision")
            caps.model = _xml_text(info_xml, "model")
            caps.firmware = _xml_text(info_xml, "firmwareVersion")

            async def _safe_get(path: str) -> httpx.Response | None:
                async with sem:
                    try:
                        return await self._request("GET", path, timeout=3.0, client=client)
                    except DeviceControlError:
                        return None

            r_audio, r_strobe, r_strobe_cap, r_siren, r_siren_cap, r_light, r_int = await asyncio.gather(
                _safe_get("/ISAPI/System/TwoWayAudio/channels/1"),
                _safe_get("/ISAPI/Event/triggers/notifications/whiteLightAlarm?format=json"),
                _safe_get("/ISAPI/Event/triggers/notifications/whiteLightAlarm/capabilities?format=json"),
                _safe_get("/ISAPI/Event/triggers/notifications/AudioAlarm?format=json"),
                _safe_get("/ISAPI/Event/triggers/notifications/AudioAlarm/capabilities?format=json"),
                _safe_get("/ISAPI/Image/channels/1/supplementLight"),
                _safe_get("/ISAPI/System/Network/Integrate"),
            )

        if r_audio is not None and r_audio.status_code == 200:
            ax = _parse_xml(r_audio.text)
            caps.supports_two_way_audio = True
            caps.audio_codec = _xml_text(ax, "audioCompressionType", "G.711ulaw")
            try:
                caps.speaker_volume = int(_xml_text(ax, "speakerVolume", "50"))
            except ValueError:
                pass
            try:
                caps.mic_volume = int(_xml_text(ax, "microphoneVolume", "100"))
            except ValueError:
                pass

        if r_strobe is not None and r_strobe.status_code == 200:
            try:
                data = r_strobe.json().get("WhiteLightAlarm", {})
                caps.supports_strobe_light = True
                caps.strobe_light_type = str(data.get("lightType") or "redandBlue")
                caps.strobe_duration_s = int(data.get("durationTime") or 15)
                caps.strobe_frequency = str(data.get("frequency") or "medium")
            except (ValueError, TypeError):
                pass
        elif r_strobe_cap is not None and r_strobe_cap.status_code == 200:
            caps.supports_strobe_light = True

        if r_siren is not None and r_siren.status_code == 200:
            try:
                data = r_siren.json().get("AudioAlarm", {})
                caps.supports_siren = True
                caps.siren_audio_id = int(data.get("audioID") or 1)
                caps.siren_volume = int(data.get("audioVolume") or 100)
                caps.siren_repeat = int(data.get("alarmTimes") or 5)
            except (ValueError, TypeError):
                pass

        if r_siren_cap is not None and r_siren_cap.status_code == 200:
            try:
                cap_data = r_siren_cap.json().get("AudioAlarmCap", {})
                caps.supports_siren = True
                raw_tones = cap_data.get("audioTypeListCap") or []
                caps.siren_tones = [
                    {
                        "id": int(t.get("audioID")),
                        "label": str(t.get("audioDescription") or f"Âm #{t.get('audioID')}").strip(),
                    }
                    for t in raw_tones
                    if t.get("audioID") is not None
                ]
            except (ValueError, TypeError):
                pass

        if r_light is not None and r_light.status_code == 200:
            lx = _parse_xml(r_light.text)
            raw_mode = _xml_text(lx, "supplementLightMode")
            if raw_mode:
                caps.supports_white_light = True
                caps.white_light_mode = LIGHT_MODE_REVERSE.get(raw_mode, "auto")
                try:
                    caps.white_light_brightness = int(_xml_text(lx, "whiteLightBrightness", "100"))
                except ValueError:
                    pass

        if r_int is not None and r_int.status_code == 200:
            ix = _parse_xml(r_int.text)
            if ix is not None:
                for node in ix.iter():
                    if node.tag.endswith("ONVIF"):
                        caps.onvif_enabled = _xml_text(node, "enable", "false").lower() == "true"

        return caps

    async def trigger_strobe(
        self,
        action: str,
        *,
        duration_s: int | None = None,
        frequency: str | None = None,
    ) -> dict[str, Any]:
        """Start or stop the camera's red/blue flashing warning strobe via ISAPI."""
        if action not in {"start", "stop"}:
            raise DeviceControlError("invalid_action", "Hành động đèn chớp phải là start hoặc stop.", 422)
        if action == "start" and (duration_s is not None or frequency is not None):
            cur = await self._request("GET", "/ISAPI/Event/triggers/notifications/whiteLightAlarm?format=json")
            if cur.status_code == 200:
                try:
                    cfg = cur.json()
                    wla = cfg.setdefault("WhiteLightAlarm", {})
                    if duration_s is not None:
                        wla["durationTime"] = max(1, min(60, int(duration_s)))
                    if frequency in STROBE_FREQUENCIES:
                        wla["frequency"] = frequency
                    await self._request(
                        "PUT",
                        "/ISAPI/Event/triggers/notifications/whiteLightAlarm?format=json",
                        json_body=cfg,
                    )
                except (ValueError, TypeError):
                    pass

        resp = await self._request(
            "PUT",
            "/ISAPI/Event/triggers/notifications/whiteLightAlarm/trigger?format=json",
            json_body={"whiteLightAlarmTrigger": {"triggerType": action}},
        )
        if resp.status_code != 200:
            raise DeviceControlError(
                "strobe_failed",
                f"Camera từ chối lệnh đèn chớp (HTTP {resp.status_code}).",
                502,
            )
        return {
            "ok": True,
            "action": action,
            "duration_s": duration_s,
            "frequency": frequency,
            "protocol": "isapi",
        }

    async def release_two_way_audio(self, channel: int = 1) -> None:
        """Silently close any active/orphaned TwoWayAudio channel so the camera speaker is free for AudioAlarm."""
        try:
            await self._request("PUT", f"/ISAPI/System/TwoWayAudio/channels/{channel}/close", content=b"", timeout=2.5)
        except DeviceControlError:
            pass

    async def trigger_siren(
        self,
        action: str,
        *,
        audio_id: int | None = None,
        volume: int | None = None,
        repeat: int | None = None,
    ) -> dict[str, Any]:
        """Start, stop, or run a single test burst of the camera's built-in audio siren."""
        if action not in {"start", "stop", "test"}:
            raise DeviceControlError("invalid_action", "Hành động còi phải là start, stop hoặc test.", 422)

        # Hikvision DS-2CD1347G3H-LIU/SRB locks speaker hardware while TwoWayAudio is open
        # (returns 403 twoWayAudioInProgressPleaseWait or silently drops AudioAlarm).
        # Release any orphaned TwoWayAudio channel silently before starting the siren.
        if action in {"start", "test"}:
            await self.release_two_way_audio(channel=1)

        if action in {"start", "test"} and (audio_id is not None or volume is not None or repeat is not None):
            cur = await self._request("GET", "/ISAPI/Event/triggers/notifications/AudioAlarm?format=json")
            if cur.status_code == 200:
                try:
                    cfg = cur.json()
                    aa = cfg.setdefault("AudioAlarm", {})
                    if audio_id is not None:
                        aid = max(1, min(12, int(audio_id)))
                        aa["audioID"] = aid
                        if aid <= 11:
                            aa["alertAudioID"] = aid
                            aa["audioClass"] = "alertAudio"
                        else:
                            aa["audioClass"] = "promptAudio"
                    if volume is not None:
                        aa["audioVolume"] = max(0, min(100, int(volume)))
                    if repeat is not None:
                        aa["alarmTimes"] = max(1, min(50, int(repeat)))
                    await self._request(
                        "PUT",
                        "/ISAPI/Event/triggers/notifications/AudioAlarm?format=json",
                        json_body=cfg,
                    )
                except (ValueError, TypeError):
                    pass

        if action == "test":
            aid = max(1, min(12, int(audio_id or 1)))
            resp = await self._request(
                "PUT",
                f"/ISAPI/Event/triggers/notifications/AudioAlarm/{aid}/test?format=json",
                json_body={},
            )
            if resp.status_code == 403 and "twoWayAudio" in resp.text:
                await self.release_two_way_audio(channel=1)
                await asyncio.sleep(0.15)
                resp = await self._request(
                    "PUT",
                    f"/ISAPI/Event/triggers/notifications/AudioAlarm/{aid}/test?format=json",
                    json_body={},
                )
            if resp.status_code != 200:
                # Fallback to trigger start if firmware prefers trigger endpoint.
                resp = await self._request(
                    "PUT",
                    "/ISAPI/Event/triggers/notifications/AudioAlarm/trigger?format=json",
                    json_body={"audioAlarmTrigger": {"triggerType": "start"}},
                )
        else:
            resp = await self._request(
                "PUT",
                "/ISAPI/Event/triggers/notifications/AudioAlarm/trigger?format=json",
                json_body={"audioAlarmTrigger": {"triggerType": action}},
            )
        if resp.status_code != 200:
            raise DeviceControlError(
                "siren_failed",
                f"Camera từ chối lệnh còi cảnh báo (HTTP {resp.status_code}).",
                502,
            )
        return {
            "ok": True,
            "action": action,
            "audio_id": audio_id,
            "volume": volume,
            "repeat": repeat,
            "protocol": "isapi",
        }

    async def set_white_light(self, mode: str, *, brightness: int | None = None) -> dict[str, Any]:
        """Control the ColorVu supplemental white spotlight / IR mode."""
        target = LIGHT_MODE_MAP.get(mode)
        if not target:
            raise DeviceControlError("invalid_light_mode", "Chế độ đèn phải là on, auto, ir hoặc off.", 422)

        cur = await self._request("GET", "/ISAPI/Image/channels/1/supplementLight")
        if cur.status_code != 200:
            raise DeviceControlError("light_unsupported", "Camera không hỗ trợ điều khiển đèn rọi.", 501)

        root = _parse_xml(cur.text)
        if root is None:
            raise DeviceControlError("light_parse_error", "Không đọc được cấu hình đèn từ camera.", 502)

        for el in root.iter():
            if el.tag.endswith("supplementLightMode"):
                el.text = target
            elif brightness is not None and el.tag.endswith("whiteLightBrightness"):
                el.text = str(max(0, min(100, int(brightness))))
            elif brightness is not None and el.tag.endswith("whiteLightbrightLimit"):
                el.text = str(max(0, min(100, int(brightness))))

        ET.register_namespace("", XML_NS)
        xml_payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        resp = await self._request(
            "PUT",
            "/ISAPI/Image/channels/1/supplementLight",
            content=xml_payload,
            headers={"Content-Type": "application/xml"},
        )
        if resp.status_code != 200:
            raise DeviceControlError("light_failed", f"Camera từ chối lệnh đèn rọi (HTTP {resp.status_code}).", 502)
        return {"ok": True, "mode": mode, "brightness": brightness, "protocol": "isapi"}

    async def set_audio_settings(
        self,
        *,
        speaker_volume: int | None = None,
        mic_volume: int | None = None,
        noise_reduce: bool | None = None,
    ) -> dict[str, Any]:
        """Configure built-in speaker and microphone volumes on TwoWayAudio channel 1."""
        cur = await self._request("GET", "/ISAPI/System/TwoWayAudio/channels/1")
        if cur.status_code != 200:
            raise DeviceControlError("audio_unsupported", "Camera không hỗ trợ cấu hình âm thanh 2 chiều.", 501)
        root = _parse_xml(cur.text)
        if root is None:
            raise DeviceControlError("audio_parse_error", "Không đọc được cấu hình âm thanh từ camera.", 502)

        for el in root.iter():
            if speaker_volume is not None and el.tag.endswith("speakerVolume"):
                el.text = str(max(0, min(100, int(speaker_volume))))
            elif mic_volume is not None and el.tag.endswith("microphoneVolume"):
                el.text = str(max(0, min(100, int(mic_volume))))
            elif noise_reduce is not None and el.tag.endswith("noisereduce"):
                el.text = "true" if noise_reduce else "false"

        ET.register_namespace("", XML_NS)
        xml_payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        resp = await self._request(
            "PUT",
            "/ISAPI/System/TwoWayAudio/channels/1",
            content=xml_payload,
            headers={"Content-Type": "application/xml"},
        )
        if resp.status_code != 200:
            raise DeviceControlError(
                "audio_settings_failed",
                f"Không cập nhật được âm lượng camera (HTTP {resp.status_code}).",
                502,
            )
        return {
            "ok": True,
            "speaker_volume": speaker_volume,
            "mic_volume": mic_volume,
            "noise_reduce": noise_reduce,
        }


class HikvisionTwoWayAudioSession:
    """Full-duplex async ISAPI Two-Way Audio bridge (G.711 u-law 8 kHz mono to/from camera)."""

    def __init__(self, endpoint: CameraEndpoint, channel: int = 1):
        self.endpoint = endpoint
        self.channel = channel
        self.session_id: str = ""
        self.codec: str = "G.711ulaw"
        self._challenge: dict[str, str] = {}
        self._nc: int = 1
        self._get_reader: asyncio.StreamReader | None = None
        self._get_writer: asyncio.StreamWriter | None = None
        self._put_reader: asyncio.StreamReader | None = None
        self._put_writer: asyncio.StreamWriter | None = None
        self._opened: bool = False
        self._closed: bool = False

    def _next_nc(self) -> int:
        val = self._nc
        self._nc += 1
        return val

    def _audio_path(self, suffix: str) -> str:
        base = f"/ISAPI/System/TwoWayAudio/channels/{self.channel}/{suffix}"
        if self.session_id and suffix in {"audioData", "close"}:
            return f"{base}?sessionId={self.session_id}"
        return base

    async def _simple_http(self, method: str, path: str, use_auth: bool = True) -> tuple[int, dict[str, str], str]:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.endpoint.host, self.endpoint.http_port),
            timeout=4.0,
        )
        try:
            headers = [
                f"{method} {path} HTTP/1.1",
                f"Host: {self.endpoint.host}",
                "Content-Length: 0",
                "Connection: close",
            ]
            if use_auth and self._challenge:
                auth = build_digest_header(
                    method,
                    path,
                    self.endpoint.username,
                    self.endpoint.password,
                    self._challenge,
                    nc=self._next_nc(),
                )
                headers.append(f"Authorization: {auth}")
            writer.write(("\r\n".join(headers) + "\r\n\r\n").encode("latin1"))
            await writer.drain()
            raw = await asyncio.wait_for(reader.read(16384), timeout=4.0)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        head_bytes, _, body_bytes = raw.partition(b"\r\n\r\n")
        lines = head_bytes.decode("latin1", "replace").split("\r\n")
        status = 0
        if lines:
            parts = lines[0].split()
            if len(parts) >= 2 and parts[1].isdigit():
                status = int(parts[1])
        hdr_map: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdr_map[k.strip().lower()] = v.strip()
        return status, hdr_map, body_bytes.decode("utf-8", "replace")

    async def open(self) -> None:
        """Obtain Digest challenge, clear stale session if needed, and open TwoWayAudio channel."""
        # Probe codec and get Digest challenge cleanly.
        chan_path = f"/ISAPI/System/TwoWayAudio/channels/{self.channel}"
        st, hdrs, body = await self._simple_http("GET", chan_path, use_auth=False)
        if st == 401 and "www-authenticate" in hdrs:
            self._challenge = parse_www_authenticate(hdrs["www-authenticate"])
            st, hdrs, body = await self._simple_http("GET", chan_path, use_auth=True)
        if st == 200:
            cx = _parse_xml(body)
            self.codec = _xml_text(cx, "audioCompressionType", "G.711ulaw")

        open_path = f"/ISAPI/System/TwoWayAudio/channels/{self.channel}/open"
        if not self._challenge:
            st0, hdrs0, _ = await self._simple_http("PUT", open_path, use_auth=False)
            if st0 == 401 and "www-authenticate" in hdrs0:
                self._challenge = parse_www_authenticate(hdrs0["www-authenticate"])

        st, hdrs, body = await self._simple_http("PUT", open_path, use_auth=True)
        if st != 200:
            # Clear a potentially orphaned session and retry once.
            await self._simple_http("PUT", f"/ISAPI/System/TwoWayAudio/channels/{self.channel}/close", use_auth=True)
            await asyncio.sleep(0.15)
            st, hdrs, body = await self._simple_http("PUT", open_path, use_auth=True)
        if st == 401 and "www-authenticate" in hdrs:
            self._challenge = parse_www_authenticate(hdrs["www-authenticate"])
            st, hdrs, body = await self._simple_http("PUT", open_path, use_auth=True)
        if st != 200:
            raise DeviceControlError(
                "audio_busy",
                f"Không mở được kênh đàm thoại 2 chiều (HTTP {st} — có thể thiết bị khác đang chiếm kênh).",
                503,
            )
        ox = _parse_xml(body)
        self.session_id = _xml_text(ox, "sessionId", "")
        self._opened = True

    async def start_receive(self) -> None:
        """Open the long-lived HTTP GET /audioData stream to receive camera microphone audio."""
        if self._get_writer is not None:
            return
        path = self._audio_path("audioData")
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.endpoint.host, self.endpoint.http_port),
            timeout=4.0,
        )
        auth = build_digest_header(
            "GET",
            path,
            self.endpoint.username,
            self.endpoint.password,
            self._challenge,
            nc=self._next_nc(),
        )
        req = f"GET {path} HTTP/1.1\r\nHost: {self.endpoint.host}\r\nAuthorization: {auth}\r\n\r\n"
        writer.write(req.encode("latin1"))
        await writer.drain()
        hdr = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=4.0)
        first = hdr.split(b"\r\n", 1)[0].decode("latin1", "replace")
        if " 200 " not in first:
            writer.close()
            raise DeviceControlError("audio_rx_failed", f"Không nhận được âm thanh mic camera ({first}).", 502)
        self._get_reader = reader
        self._get_writer = writer

    async def read_ulaw(self, max_bytes: int = 320) -> bytes:
        """Read the next chunk of camera microphone audio normalized to G.711 u-law."""
        if self._get_reader is None:
            return b""
        chunk = await self._get_reader.read(max_bytes)
        if not chunk:
            return b""
        if "alaw" in self.codec.lower():
            return alaw_to_ulaw(chunk)
        return chunk

    async def start_send(self) -> None:
        """Open the persistent HTTP PUT /audioData stream to send browser voice to camera speaker."""
        if self._put_writer is not None:
            return
        path = self._audio_path("audioData")
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.endpoint.host, self.endpoint.http_port),
            timeout=4.0,
        )
        auth = build_digest_header(
            "PUT",
            path,
            self.endpoint.username,
            self.endpoint.password,
            self._challenge,
            nc=self._next_nc(),
        )
        req = (
            f"PUT {path} HTTP/1.1\r\n"
            f"Host: {self.endpoint.host}\r\n"
            f"Authorization: {auth}\r\n"
            f"Content-Type: application/octet-stream\r\n"
            f"Content-Length: 2147483647\r\n\r\n"
        )
        writer.write(req.encode("latin1"))
        await writer.drain()
        # Hikvision immediately returns "HTTP/1.1 200 OK\r\n\r\n" and keeps the socket open for raw audio.
        try:
            init = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=1.5)
            first = init.split(b"\r\n", 1)[0].decode("latin1", "replace")
            if " 200 " not in first and " 100 " not in first:
                writer.close()
                raise DeviceControlError("audio_tx_failed", f"Camera từ chối luồng loa ({first}).", 502)
        except asyncio.TimeoutError:
            # Some firmware versions do not send headers until the stream ends; proceed safely.
            pass
        self._put_reader = reader
        self._put_writer = writer

    async def write_ulaw(self, ulaw_bytes: bytes) -> None:
        """Stream raw G.711 u-law bytes to the camera speaker."""
        if not ulaw_bytes:
            return
        if self._put_writer is None:
            await self.start_send()
        assert self._put_writer is not None
        payload = ulaw_to_alaw(ulaw_bytes) if "alaw" in self.codec.lower() else ulaw_bytes
        self._put_writer.write(payload)
        await self._put_writer.drain()

    async def stop_send(self) -> None:
        """Close the outbound speaker stream while keeping inbound mic listening alive if desired."""
        if self._put_writer is not None:
            try:
                # Pad a tiny trailing silence frame to prevent speaker click/pop.
                self._put_writer.write(bytes([ULAW_SILENCE_BYTE]) * 80)
                await self._put_writer.drain()
            except Exception:
                pass
            try:
                self._put_writer.close()
                await self._put_writer.wait_closed()
            except Exception:
                pass
            self._put_writer = None
            self._put_reader = None

    async def close(self) -> None:
        """Gracefully close both audio sockets and release the camera TwoWayAudio channel."""
        if self._closed:
            return
        self._closed = True
        await self.stop_send()
        if self._get_writer is not None:
            try:
                self._get_writer.close()
                await self._get_writer.wait_closed()
            except Exception:
                pass
            self._get_writer = None
            self._get_reader = None
        if self._opened:
            self._opened = False
            try:
                # Use full DigestAuth client so an expired nonce never leaves TwoWayAudio stuck open!
                cli = HikvisionISAPIClient(self.endpoint, timeout_s=3.0)
                resp = await cli._request("PUT", self._audio_path("close"), content=b"")
                if resp.status_code != 200 and self.session_id:
                    await cli._request("PUT", f"/ISAPI/System/TwoWayAudio/channels/{self.channel}/close", content=b"")
            except Exception:
                pass
