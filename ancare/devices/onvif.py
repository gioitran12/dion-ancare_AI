"""Pure-Python ONVIF SOAP (WS-UsernameToken Digest) client for generic IP cameras (Relay / DeviceIO / Media)."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import os
import xml.etree.ElementTree as ET

import httpx

from .isapi import CameraEndpoint, DeviceCapabilities, DeviceControlError

SOAP_ENV_NS = "http://www.w3.org/2003/05/soap-envelope"
WSSE_NS = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU_NS = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
TDS_NS = "http://www.onvif.org/ver10/device/wsdl"
TMD_NS = "http://www.onvif.org/ver10/media/wsdl"
TT_NS = "http://www.onvif.org/ver10/schema"


def build_wsse_header(username: str, password: str) -> str:
    """Build an ONVIF WS-Security UsernameToken PasswordDigest SOAP header."""
    nonce_raw = os.urandom(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest_raw = hashlib.sha1(nonce_raw + created.encode("utf-8") + password.encode("utf-8")).digest()
    nonce_b64 = base64.b64encode(nonce_raw).decode("ascii")
    digest_b64 = base64.b64encode(digest_raw).decode("ascii")
    return (
        f'<s:Header>'
        f'<Security s:mustUnderstand="1" xmlns="{WSSE_NS}">'
        f'<UsernameToken>'
        f'<Username>{_xml_escape(username)}</Username>'
        f'<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'
        f'{digest_b64}</Password>'
        f'<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">'
        f'{nonce_b64}</Nonce>'
        f'<Created xmlns="{WSU_NS}">{created}</Created>'
        f'</UsernameToken>'
        f'</Security>'
        f'</s:Header>'
    )


def _xml_escape(val: str) -> str:
    return (
        val.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _soap_envelope(body_xml: str, username: str, password: str) -> bytes:
    header = build_wsse_header(username, password) if username else ""
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<s:Envelope xmlns:s="{SOAP_ENV_NS}" xmlns:tds="{TDS_NS}" xmlns:tmd="{TMD_NS}" xmlns:tt="{TT_NS}">'
        f'{header}'
        f'<s:Body>{body_xml}</s:Body>'
        f'</s:Envelope>'
    )
    return xml.encode("utf-8")


def _find_text(root: ET.Element, local_name: str, default: str = "") -> str:
    for el in root.iter():
        if el.tag.endswith(f"}}{local_name}") or el.tag == local_name:
            return (el.text or "").strip()
    return default


class ONVIFClient:
    """Lightweight ONVIF Profile S/T SOAP client for non-Hikvision cameras or ONVIF relay alarms."""

    def __init__(self, endpoint: CameraEndpoint, service_path: str = "/onvif/device_service", timeout_s: float = 4.0):
        self.endpoint = endpoint
        self.service_path = service_path
        self.timeout_s = timeout_s

    async def _soap(self, url: str, body_xml: str, action: str | None = None) -> ET.Element:
        payload = _soap_envelope(body_xml, self.endpoint.username, self.endpoint.password)
        ctype = f'application/soap+xml; charset=utf-8; action="{action}"' if action else "application/soap+xml; charset=utf-8"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s, verify=False) as client:
                resp = await client.post(url, content=payload, headers={"Content-Type": ctype})
        except httpx.TimeoutException as exc:
            raise DeviceControlError("onvif_timeout", "Camera ONVIF không phản hồi.", 504) from exc
        except httpx.HTTPError as exc:
            raise DeviceControlError("onvif_unreachable", "Không kết nối được dịch vụ ONVIF của camera.", 502) from exc

        if resp.status_code != 200:
            raise DeviceControlError("onvif_error", f"ONVIF trả lỗi HTTP {resp.status_code}.", 502)
        try:
            return ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise DeviceControlError("onvif_parse_error", "Phản hồi ONVIF không hợp lệ.", 502) from exc

    async def probe_capabilities(self) -> DeviceCapabilities:
        """Discover ONVIF device info, relay outputs (alarm lamp/siren), and audio backchannel support."""
        device_url = f"{self.endpoint.base_url}{self.service_path}"
        info_root = await self._soap(
            device_url,
            "<tds:GetDeviceInformation/>",
            action=f"{TDS_NS}/GetDeviceInformation",
        )
        caps = DeviceCapabilities(
            protocol="onvif",
            reachable=True,
            manufacturer=_find_text(info_root, "Manufacturer"),
            model=_find_text(info_root, "Model"),
            firmware=_find_text(info_root, "FirmwareVersion"),
            onvif_enabled=True,
        )

        # Probe digital relay outputs (commonly wired to strobe lamp or siren on ONVIF devices).
        try:
            rel_root = await self._soap(
                device_url,
                "<tds:GetRelayOutputs/>",
                action=f"{TDS_NS}/GetRelayOutputs",
            )
            tokens: list[str] = []
            for el in rel_root.iter():
                if el.tag.endswith("RelayOutputs"):
                    tok = el.attrib.get("token")
                    if tok:
                        tokens.append(tok)
            caps.relay_tokens = tokens
            if tokens:
                caps.supports_strobe_light = True
                caps.supports_siren = True
        except DeviceControlError:
            pass

        # Check Media service for AudioOutputs (Profile T backchannel indicator).
        try:
            cap_root = await self._soap(
                device_url,
                "<tds:GetCapabilities><tds:Category>Media</tds:Category></tds:GetCapabilities>",
                action=f"{TDS_NS}/GetCapabilities",
            )
            media_xaddr = ""
            for el in cap_root.iter():
                if el.tag.endswith("Media"):
                    media_xaddr = _find_text(el, "XAddr")
                    break
            if media_xaddr:
                ao_root = await self._soap(
                    media_xaddr,
                    "<tmd:GetAudioOutputs/>",
                    action=f"{TMD_NS}/GetAudioOutputs",
                )
                for el in ao_root.iter():
                    if el.tag.endswith("AudioOutputs"):
                        caps.supports_two_way_audio = True
                        break
        except DeviceControlError:
            pass

        return caps

    async def set_relay_state(self, relay_token: str, active: bool) -> dict[str, object]:
        """Toggle an ONVIF relay output (active = strobe/siren ON, inactive = OFF)."""
        device_url = f"{self.endpoint.base_url}{self.service_path}"
        state = "active" if active else "inactive"
        body = (
            f"<tds:SetRelayOutputState>"
            f"<tds:RelayOutputToken>{_xml_escape(relay_token)}</tds:RelayOutputToken>"
            f"<tds:LogicalState>{state}</tds:LogicalState>"
            f"</tds:SetRelayOutputState>"
        )
        await self._soap(device_url, body, action=f"{TDS_NS}/SetRelayOutputState")
        return {"ok": True, "action": "start" if active else "stop", "relay_token": relay_token, "protocol": "onvif"}
