"""Unit tests for G.711 codec, Hikvision ISAPI, ONVIF SOAP, and unified CameraControlManager."""
import asyncio
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from ancare.devices.audio_codec import (
    ULAW_SILENCE_BYTE,
    alaw_to_ulaw,
    linear_to_ulaw_sample,
    pcm16_to_ulaw,
    ulaw_rms_level,
    ulaw_to_alaw,
    ulaw_to_pcm16,
)
from ancare.devices.control import CameraControlManager
from ancare.devices.isapi import (
    CameraEndpoint,
    DeviceCapabilities,
    DeviceControlError,
    HikvisionISAPIClient,
    build_digest_header,
    parse_camera_endpoint,
    parse_www_authenticate,
)
from ancare.devices.locks import (
    DEFAULT_HARDWARE_LOCKS,
    allowed_fall_actions,
    assert_feature_unlocked,
    merge_locks,
    normalize_locks,
)
from ancare.devices.onvif import ONVIFClient, build_wsse_header


class AudioCodecTest(unittest.TestCase):
    def test_ulaw_silence_and_roundtrip(self):
        self.assertEqual(linear_to_ulaw_sample(0), ULAW_SILENCE_BYTE)
        self.assertLess(ulaw_rms_level(bytes([ULAW_SILENCE_BYTE]) * 160), 0.01)

        samples = [0, 500, -500, 4000, -4000, 16000, -16000, 30000, -30000]
        raw_pcm = struct.pack(f"<{len(samples)}h", *samples)
        encoded = pcm16_to_ulaw(raw_pcm)
        self.assertEqual(len(encoded), len(samples))
        decoded = struct.unpack(f"<{len(samples)}h", ulaw_to_pcm16(encoded))
        for orig, rec in zip(samples, decoded):
            tol = max(128, abs(orig) * 0.08)
            self.assertAlmostEqual(orig, rec, delta=tol)
        self.assertGreater(ulaw_rms_level(encoded), 0.3)

    def test_ulaw_alaw_transcode_preserves_sign_and_magnitude(self):
        samples = [1000, -1000, 12000, -12000]
        u_orig = pcm16_to_ulaw(struct.pack(f"<{len(samples)}h", *samples))
        u_round = alaw_to_ulaw(ulaw_to_alaw(u_orig))
        dec_orig = struct.unpack(f"<{len(samples)}h", ulaw_to_pcm16(u_orig))
        dec_round = struct.unpack(f"<{len(samples)}h", ulaw_to_pcm16(u_round))
        for a, b in zip(dec_orig, dec_round):
            self.assertEqual(a > 0, b > 0)
            self.assertAlmostEqual(a, b, delta=max(256, abs(a) * 0.12))


class EndpointAndAuthTest(unittest.TestCase):
    def test_parse_camera_endpoint_decodes_rtsp_uri(self):
        ep = parse_camera_endpoint("rtsp://admin:P%40ss%3A1@192.168.1.37:554/Streaming/Channels/101")
        self.assertIsNotNone(ep)
        self.assertEqual(ep.host, "192.168.1.37")
        self.assertEqual(ep.http_port, 80)
        self.assertEqual(ep.username, "admin")
        self.assertEqual(ep.password, "P@ss:1")
        self.assertEqual(ep.base_url, "http://192.168.1.37")

        ep2 = parse_camera_endpoint("rtsp://admin:pw@10.0.0.5:554/h264", http_port_override=8081)
        self.assertEqual(ep2.base_url, "http://10.0.0.5:8081")
        self.assertIsNone(parse_camera_endpoint("/media/clip.mp4"))
        self.assertIsNone(parse_camera_endpoint("device://0"))

    def test_digest_and_wsse_headers(self):
        chal = parse_www_authenticate('Digest qop="auth", realm="IP Camera(G084)", nonce="abc123", algorithm=MD5')
        self.assertEqual(chal["realm"], "IP Camera(G084)")
        self.assertEqual(chal["nonce"], "abc123")
        hdr = build_digest_header("PUT", "/ISAPI/System/TwoWayAudio/channels/1/open", "admin", "secret", chal, nc=1)
        self.assertIn('username="admin"', hdr)
        self.assertIn('qop=auth', hdr)
        self.assertIn('response="', hdr)

        wsse = build_wsse_header("admin", "secret")
        self.assertIn("PasswordDigest", wsse)
        self.assertIn("<Username>admin</Username>", wsse)
        self.assertNotIn("secret", wsse)


class ISAPIAndControlFlowTest(unittest.TestCase):
    def test_probe_and_trigger_isapi_mocked(self):
        ep = CameraEndpoint(host="192.168.1.37", http_port=80, username="admin", password="pw")
        client = HikvisionISAPIClient(ep)

        responses = {
            ("GET", "/ISAPI/System/deviceInfo"): httpx.Response(
                200,
                text=(
                    '<DeviceInfo xmlns="http://www.hikvision.com/ver20/XMLSchema">'
                    "<manufacturer>hikvision</manufacturer><model>DS-2CD1347G3H-LIU/SRB</model>"
                    "<firmwareVersion>V5.8.32</firmwareVersion></DeviceInfo>"
                ),
            ),
            ("GET", "/ISAPI/System/TwoWayAudio/channels/1"): httpx.Response(
                200,
                text=(
                    "<TwoWayAudioChannel><audioCompressionType>G.711ulaw</audioCompressionType>"
                    "<speakerVolume>60</speakerVolume><microphoneVolume>90</microphoneVolume></TwoWayAudioChannel>"
                ),
            ),
            ("GET", "/ISAPI/Event/triggers/notifications/whiteLightAlarm?format=json"): httpx.Response(
                200,
                json={"WhiteLightAlarm": {"durationTime": 15, "frequency": "medium", "lightType": "redandBlue"}},
            ),
            ("GET", "/ISAPI/Event/triggers/notifications/whiteLightAlarm/capabilities?format=json"): httpx.Response(
                200, json={"WhiteLightAlarmCap": {"lightType": {"@opt": ["redandBlue"]}}}
            ),
            ("GET", "/ISAPI/Event/triggers/notifications/AudioAlarm?format=json"): httpx.Response(
                200, json={"AudioAlarm": {"audioID": 1, "audioVolume": 80, "alarmTimes": 3}}
            ),
            ("GET", "/ISAPI/Event/triggers/notifications/AudioAlarm/capabilities?format=json"): httpx.Response(
                200,
                json={
                    "AudioAlarmCap": {
                        "audioTypeListCap": [{"audioID": 1, "audioDescription": "Siren"}, {"audioID": 12, "audioDescription": "Beep Sound"}]
                    }
                },
            ),
            ("GET", "/ISAPI/Image/channels/1/supplementLight"): httpx.Response(
                200,
                text="<SupplementLight><supplementLightMode>eventIntelligence</supplementLightMode><whiteLightBrightness>100</whiteLightBrightness></SupplementLight>",
            ),
            ("GET", "/ISAPI/System/Network/Integrate"): httpx.Response(
                200, text="<Integrate><ONVIF><enable>false</enable></ONVIF></Integrate>"
            ),
            ("PUT", "/ISAPI/System/TwoWayAudio/channels/1/close"): httpx.Response(200, text="<ResponseStatus/>"),
            ("PUT", "/ISAPI/Event/triggers/notifications/whiteLightAlarm?format=json"): httpx.Response(200, json={"statusCode": 1}),
            ("PUT", "/ISAPI/Event/triggers/notifications/whiteLightAlarm/trigger?format=json"): httpx.Response(200, json={"statusCode": 1}),
            ("PUT", "/ISAPI/Event/triggers/notifications/AudioAlarm?format=json"): httpx.Response(200, json={"statusCode": 1}),
            ("PUT", "/ISAPI/Event/triggers/notifications/AudioAlarm/trigger?format=json"): httpx.Response(200, json={"statusCode": 1}),
            ("PUT", "/ISAPI/Image/channels/1/supplementLight"): httpx.Response(200, text="<ResponseStatus/>"),
        }

        calls = []

        async def fake_request(method, path, **kwargs):
            calls.append((method, path, kwargs.get("json_body")))
            return responses[(method, path)]

        async def scenario():
            with patch.object(client, "_request", side_effect=fake_request):
                caps = await client.probe_capabilities()
                self.assertTrue(caps.reachable)
                self.assertEqual(caps.model, "DS-2CD1347G3H-LIU/SRB")
                self.assertTrue(caps.supports_two_way_audio)
                self.assertTrue(caps.supports_strobe_light)
                self.assertTrue(caps.supports_siren)
                self.assertTrue(caps.supports_white_light)
                self.assertEqual(len(caps.siren_tones), 2)

                st = await client.trigger_strobe("start", duration_s=10, frequency="high")
                self.assertTrue(st["ok"])
                sr = await client.trigger_siren("start", audio_id=12, volume=40, repeat=2)
                self.assertTrue(sr["ok"])
                lt = await client.set_white_light("on", brightness=75)
                self.assertTrue(lt["ok"])

        asyncio.run(scenario())
        self.assertTrue(
            any(
                m == "PUT"
                and p.endswith("/whiteLightAlarm/trigger?format=json")
                and body == {"whiteLightAlarmTrigger": {"triggerType": "start"}}
                for m, p, body in calls
            )
        )
        self.assertTrue(
            any(
                m == "PUT"
                and p.endswith("/AudioAlarm/trigger?format=json")
                and body == {"audioAlarmTrigger": {"triggerType": "start"}}
                for m, p, body in calls
            )
        )

    def test_control_manager_falls_back_to_onvif_relay(self):
        mgr = CameraControlManager()
        onvif_caps = DeviceCapabilities(
            protocol="onvif",
            reachable=True,
            manufacturer="Generic",
            model="ONVIF-Cam",
            supports_strobe_light=True,
            supports_siren=True,
            onvif_enabled=True,
            relay_tokens=["relay_0"],
        )

        async def scenario():
            with (
                patch.dict("os.environ", {"CAM_SOURCE_TEST1": "rtsp://u:p@10.0.0.9:554/stream"}),
                patch.object(HikvisionISAPIClient, "probe_capabilities", side_effect=DeviceControlError("unsupported")),
                patch.object(ONVIFClient, "probe_capabilities", new=AsyncMock(return_value=onvif_caps)),
                patch.object(
                    ONVIFClient,
                    "set_relay_state",
                    new=AsyncMock(return_value={"ok": True, "action": "start", "protocol": "onvif"}),
                ) as mock_relay,
            ):
                caps = await mgr.get_capabilities("cam-onvif", "CAM_SOURCE_TEST1")
                self.assertEqual(caps.protocol, "onvif")
                res = await mgr.trigger_strobe("cam-onvif", "CAM_SOURCE_TEST1", action="start")
                self.assertEqual(res["protocol"], "onvif")
                mock_relay.assert_awaited_once_with("relay_0", active=True)

        asyncio.run(scenario())


class HardwareLocksPolicyTest(unittest.TestCase):
    def test_defaults_and_hard_lock_enforcement(self):
        locks = normalize_locks(None)
        self.assertEqual(locks, DEFAULT_HARDWARE_LOCKS)
        self.assertTrue(locks["siren"])
        self.assertFalse(locks["auto_on_fall"])

        with self.assertRaises(DeviceControlError) as ctx:
            assert_feature_unlocked(locks, "siren")
        self.assertEqual(ctx.exception.status_code, 423)

        # Unlocked feature passes cleanly
        assert_feature_unlocked(locks, "strobe")

    def test_fall_auto_actions_strictly_respect_hard_locks(self):
        # Auto disabled -> nothing fires even if unlocked
        self.assertEqual(
            allowed_fall_actions({"strobe": False, "siren": False, "auto_on_fall": False}),
            (False, False),
        )
        # Auto enabled, siren locked -> ONLY strobe fires
        self.assertEqual(
            allowed_fall_actions({"strobe": False, "siren": True, "auto_on_fall": True}),
            (True, False),
        )
        # Auto enabled, BOTH strobe and siren locked -> NOTHING fires
        self.assertEqual(
            allowed_fall_actions({"strobe": True, "siren": True, "auto_on_fall": True}),
            (False, False),
        )
        # Auto enabled, both unlocked -> both fire
        merged = merge_locks(DEFAULT_HARDWARE_LOCKS, {"siren": False, "auto_on_fall": True})
        self.assertEqual(allowed_fall_actions(merged), (True, True))

    def test_panic_skips_locked_channel_and_blocks_when_all_locked(self):
        mgr = CameraControlManager()
        caps = DeviceCapabilities(
            protocol="isapi",
            reachable=True,
            supports_strobe_light=True,
            supports_siren=True,
        )

        async def scenario():
            with (
                patch.dict("os.environ", {"CAM_SOURCE_T2": "rtsp://u:p@10.0.0.10:554/s"}),
                patch.object(mgr, "get_capabilities", new=AsyncMock(return_value=caps)),
                patch.object(mgr, "trigger_strobe", new=AsyncMock(return_value={"ok": True})) as m_strobe,
                patch.object(mgr, "trigger_siren", new=AsyncMock(return_value={"ok": True})) as m_siren,
            ):
                # Siren locked -> only strobe triggers
                res = await mgr.trigger_panic("cam2", "CAM_SOURCE_T2", action="start", allow_strobe=True, allow_siren=False)
                self.assertIn("strobe", res)
                self.assertNotIn("siren", res)
                self.assertEqual(res["skipped"], ["siren_locked"])
                m_strobe.assert_awaited_once()
                m_siren.assert_not_called()

                # Both locked -> HTTP 423
                with self.assertRaises(DeviceControlError) as ctx:
                    await mgr.trigger_panic("cam2", "CAM_SOURCE_T2", action="start", allow_strobe=False, allow_siren=False)
                self.assertEqual(ctx.exception.status_code, 423)

        asyncio.run(scenario())

    def test_siren_releases_two_way_audio_before_firing_mocked(self):
        from ancare.devices.isapi import CameraEndpoint, HikvisionISAPIClient

        calls: list[tuple[str, str]] = []

        async def fake_request(self_cli, method, path, **kwargs):
            calls.append((method, path))
            resp = MagicMock()
            resp.status_code = 200
            resp.text = '{"AudioAlarm": {"audioID": 1, "audioVolume": 25, "alarmTimes": 3}}'
            resp.json.return_value = {"AudioAlarm": {"audioID": 1, "audioVolume": 25, "alarmTimes": 3}}
            return resp

        async def scenario():
            cli = HikvisionISAPIClient(CameraEndpoint("10.0.0.10", 80, "u", "p"))
            with patch.object(HikvisionISAPIClient, "_request", new=fake_request):
                out = await cli.trigger_siren("test", audio_id=1, volume=25, repeat=1)
                self.assertTrue(out["ok"])
            self.assertEqual(calls[0], ("PUT", "/ISAPI/System/TwoWayAudio/channels/1/close"))
            self.assertTrue(any("/AudioAlarm/1/test" in p for _, p in calls))

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
