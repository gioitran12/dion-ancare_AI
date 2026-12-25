import unittest
from pathlib import Path
import tempfile

from ancare.devices import SAFE_ERRORS, SourceError, backoff_delay, detect_protocol, redact_source


class DeviceBaseTests(unittest.TestCase):
    def test_detect_protocol(self):
        self.assertEqual(detect_protocol("rtsp://192.168.1.37/Streaming/Channels/101"), "rtsp")
        self.assertEqual(detect_protocol("RTSPS://cam.local:322/live"), "rtsps")
        self.assertEqual(detect_protocol("http://192.168.1.50/mjpeg"), "http")
        self.assertEqual(detect_protocol("https://gateway.local/stream.m3u8"), "https")
        self.assertEqual(detect_protocol("device://0"), "webcam")
        self.assertEqual(detect_protocol("webcam://1"), "webcam")
        self.assertEqual(detect_protocol("/media/demo.mp4"), "file")
        self.assertEqual(detect_protocol("ftp://invalid.local/cam"), "unsupported")

    def test_redact_source_masks_credentials(self):
        self.assertEqual(
            redact_source("rtsp://admin:s3cr%40t@192.168.1.37:554/Streaming/Channels/101"),
            "rtsp://***@192.168.1.37:554/Streaming/Channels/101",
        )
        self.assertEqual(
            redact_source("rtsp://192.168.1.37/live"),
            "rtsp://192.168.1.37/live",
        )
        self.assertEqual(redact_source("/media/demo.mp4"), "/media/demo.mp4")

    def test_backoff_delay_exponential_and_capped(self):
        self.assertEqual([backoff_delay(i) for i in range(1, 7)], [2.0, 4.0, 8.0, 16.0, 30.0, 30.0])

    def test_source_error_sanitizes_unknown_messages(self):
        self.assertIn("source_unavailable", SAFE_ERRORS)
        self.assertEqual(SourceError("source_unavailable").code, "source_unavailable")
        self.assertEqual(SourceError("rtsp://admin:secret@host failed").code, "invalid_input")


class DeviceSourceAdapterTests(unittest.TestCase):
    def test_file_source_reads_and_validates(self):
        try:
            import cv2
            import numpy as np
            from ancare.devices.sources import open_source
        except ImportError:
            self.skipTest("OpenCV not installed in API-only environment")

        with self.assertRaises(SourceError) as missing:
            open_source("/nonexistent/clip.mp4", "test-cam", recording_started_at="2026-12-16T09:00:00+07:00")
        self.assertEqual(missing.exception.code, "source_unavailable")

        with self.assertRaises(SourceError) as unsupported:
            open_source("ftp://cam.local/stream", "test-cam")
        self.assertEqual(unsupported.exception.code, "unsupported_protocol")

        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "sample.avi"
            writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (64, 48))
            for _ in range(3):
                writer.write(np.zeros((48, 64, 3), dtype=np.uint8))
            writer.release()

            with self.assertRaises(SourceError) as no_tz:
                open_source(str(clip), "test-cam", recording_started_at="2026-12-16T09:00:00")
            self.assertEqual(no_tz.exception.code, "missing_recording_timezone")

            src = open_source(str(clip), "test-cam", recording_started_at="2026-12-16T09:00:00+07:00")
            try:
                self.assertFalse(src.is_live)
                self.assertEqual(src.protocol, "file")
                packets = []
                while (pkt := src.read()) is not None:
                    packets.append(pkt)
                self.assertEqual(len(packets), 3)
                self.assertAlmostEqual(packets[0].timestamp_s, 0.0)
                self.assertAlmostEqual(packets[2].timestamp_s, 0.2, places=2)
            finally:
                src.close()
