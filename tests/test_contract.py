"""Integration test against an ephemeral PostgreSQL DB migrated to head."""
import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import text

from ancare.api.main import app
from ancare.delivery.dispatcher import dispatch_one
from ancare.storage.db import engine, save_event, upsert_activity_segment


class ContractTest(unittest.TestCase):
    def test_health_endpoint_does_not_require_auth(self):
        client = TestClient(app)
        resp = client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})

    def test_register_event_retry_sync_feedback(self):
        client = TestClient(app)
        camera = "test-" + uuid4().hex
        route = "/v1/cameras/" + camera
        config = {"source_ref": "CAM_SOURCE_ROOM1"}
        self.assertEqual(client.put(route, json=config).status_code, 401)
        client.headers["Authorization"] = "Bearer " + os.environ["API_TOKEN"]
        for _ in range(2):
            self.assertEqual(client.put(route, json=config).status_code, 200)
        status = client.get(route + "/status").json()
        self.assertEqual(status["status"], "offline")
        self.assertEqual(status["device_mode"], "stream_pull")
        # Updating display metadata only must not bump camera revision.
        self.assertEqual(
            client.put(route, json={**config, "vendor": "hikvision", "protocol": "rtsp", "display_name": "Living Room"}).status_code,
            200,
        )
        with engine.begin() as conn:
            version = conn.execute(text("SELECT version FROM cameras WHERE camera_id=:id"),
                                   {"id": camera}).scalar_one()
            self.assertEqual(version, 1)
            event_id = save_event(conn, camera, "fall.suspected", datetime.now(timezone.utc), "test-v1")
        listed = client.get("/v1/cameras", params={"device_mode": "stream_pull"}).json()
        self.assertTrue(any(c["camera_id"] == camera and c["vendor"] == "hikvision" for c in listed))

        calls = []

        def receive(body, headers):
            expected = hmac.new(b"test", headers["X-Ancare-Timestamp"].encode() + b"." + body,
                                hashlib.sha256).hexdigest()
            self.assertEqual(headers["X-Ancare-Signature"], expected)
            calls.append(json.loads(body))
            return httpx.Response(503 if len(calls) == 1 else 204)

        self.assertTrue(dispatch_one(receive, "test"))
        with engine.begin() as conn:
            result = conn.execute(text("""
                UPDATE webhook_deliveries SET due_at=now()
                WHERE event_id=:id AND sent_at IS NULL AND attempts=1
            """), {"id": event_id})
            self.assertEqual(result.rowcount, 1)
        self.assertTrue(dispatch_one(receive, "test"))
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(calls[0]["event_id"], str(event_id))
        url = "/v1/events/" + str(event_id)
        self.assertEqual(client.get(url).json()["event_type"], "fall.suspected")
        page = client.get("/v1/events", params={"camera_id": camera}).json()
        self.assertEqual([x["event_id"] for x in page["events"]], [str(event_id)])
        self.assertEqual(client.get("/v1/events", params={
            "camera_id": camera, "cursor": page["next_cursor"]}).json()["events"], [])
        for verdict in ("confirmed", "false_alarm"):
            self.assertEqual(client.put(url + "/feedback", json={"verdict": verdict}).status_code, 200)

    def test_edge_push_device_registration_heartbeat_and_ingest(self):
        client = TestClient(app)
        client.headers["Authorization"] = "Bearer " + os.environ["API_TOKEN"]
        edge_cam = "edge-" + uuid4().hex[:12]
        reg = client.put(
            f"/v1/cameras/{edge_cam}",
            json={"device_mode": "edge_push", "protocol": "edge_webhook", "vendor": "ancare-box", "display_name": "Bedroom Edge"},
        )
        self.assertEqual(reg.status_code, 200)
        hb = client.post(f"/v1/devices/{edge_cam}/heartbeat", json={"status": "online"})
        self.assertEqual(hb.status_code, 200)
        self.assertEqual(hb.json()["status"], "online")

        ev_id = str(uuid4())
        payload = {
            "event_id": ev_id,
            "event_type": "fall.suspected",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "model_version": "edge-rtmpose-v1",
        }
        r1 = client.post(f"/v1/devices/{edge_cam}/events", json=payload)
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.json()["event_id"], ev_id)
        # Idempotent retry with same event_id succeeds without duplicate rows.
        r2 = client.post(f"/v1/devices/{edge_cam}/events", json=payload)
        self.assertEqual(r2.status_code, 201)
        page = client.get("/v1/events", params={"camera_id": edge_cam}).json()
        self.assertEqual(len(page["events"]), 1)
        # Edge-pushed event enters the exact same signed webhook outbox for backend delivery.
        delivered = []
        self.assertTrue(dispatch_one(lambda body, _h: (delivered.append(json.loads(body)), httpx.Response(204))[1], "test"))
        self.assertEqual(delivered[0]["event_id"], ev_id)
        self.assertEqual(delivered[0]["camera_id"], edge_cam)

    def test_camera_zones_and_immobility_config_validation(self):
        client = TestClient(app)
        client.headers["Authorization"] = "Bearer " + os.environ["API_TOKEN"]
        cam = "zones-" + uuid4().hex[:10]
        bad = client.put(
            f"/v1/cameras/{cam}",
            json={
                "source_ref": "CAM_SOURCE_ROOM1",
                "zones": [{"name": "bad", "kind": "rest", "points": [[0.0, 0.0], [1.5, 0.0], [0.5, 0.5]]}],
            },
        )
        self.assertEqual(bad.status_code, 422)

        zones = [
            {"name": "tv", "kind": "ignore", "points": [[0.0, 0.0], [0.25, 0.0], [0.25, 0.3], [0.0, 0.3]]},
            {"name": "bed", "kind": "rest", "points": [[0.5, 0.4], [0.95, 0.4], [0.95, 0.9], [0.5, 0.9]]},
        ]
        ok = client.put(
            f"/v1/cameras/{cam}",
            json={"source_ref": "CAM_SOURCE_ROOM1", "zones": zones, "immobility_seconds": 20},
        )
        self.assertEqual(ok.status_code, 200)
        st = client.get(f"/v1/cameras/{cam}/status").json()
        self.assertEqual(st["immobility_seconds"], 20)
        self.assertEqual(len(st["zones"]), 2)
        self.assertEqual(st["zones"][0]["kind"], "ignore")
        self.assertEqual(st["zones"][1]["kind"], "rest")

    def test_activities_and_daily_summary_with_midnight_clipping(self):
        client = TestClient(app)
        client.headers["Authorization"] = "Bearer " + os.environ["API_TOKEN"]
        cam = "act-" + uuid4().hex[:10]
        self.assertEqual(client.put(f"/v1/cameras/{cam}", json={"source_ref": "CAM_SOURCE_ROOM1"}).status_code, 200)

        tz = timezone(timedelta(hours=7))
        seg_cross_midnight = uuid4()
        seg_walk = uuid4()
        seg_sit = uuid4()
        with engine.begin() as conn:
            # 23:50 on Dec 15 -> 00:20 on Dec 16 (local UTC+7): only 20 min (1200s) belongs to Dec 16!
            upsert_activity_segment(
                conn, seg_cross_midnight, cam, 1, "lying", True,
                datetime(2026, 12, 15, 23, 50, 0, tzinfo=tz),
                datetime(2026, 12, 16, 0, 20, 0, tzinfo=tz),
                None, "test-v3",
            )
            upsert_activity_segment(
                conn, seg_sit, cam, 1, "sitting", False,
                datetime(2026, 12, 16, 8, 0, 0, tzinfo=tz),
                datetime(2026, 12, 16, 8, 10, 0, tzinfo=tz),
                "lying", "test-v3",
            )
            upsert_activity_segment(
                conn, seg_walk, cam, 1, "walking", False,
                datetime(2026, 12, 16, 8, 10, 0, tzinfo=tz),
                datetime(2026, 12, 16, 8, 15, 0, tzinfo=tz),
                "sitting", "test-v3",
            )
            # Upsert same segment_id with extended end time -> updates in place instead of duplicating.
            upsert_activity_segment(
                conn, seg_walk, cam, 1, "walking", False,
                datetime(2026, 12, 16, 8, 10, 0, tzinfo=tz),
                datetime(2026, 12, 16, 8, 16, 0, tzinfo=tz),
                "sitting", "test-v3",
            )
            # Adjacent same-activity fragment within 3s gap -> coalesces into seg_walk instead of fragmenting.
            upsert_activity_segment(
                conn, uuid4(), cam, 1, "walking", False,
                datetime(2026, 12, 16, 8, 16, 2, tzinfo=tz),
                datetime(2026, 12, 16, 8, 17, 0, tzinfo=tz),
                None, "test-v4",
            )
            # Bending and resting (v2 activity labels) persist cleanly after migration 0005.
            upsert_activity_segment(
                conn, uuid4(), cam, 2, "bending", False,
                datetime(2026, 12, 16, 9, 0, 0, tzinfo=tz),
                datetime(2026, 12, 16, 9, 0, 15, tzinfo=tz),
                "standing", "test-v4",
            )
            upsert_activity_segment(
                conn, uuid4(), cam, 2, "resting", True,
                datetime(2026, 12, 16, 13, 0, 0, tzinfo=tz),
                datetime(2026, 12, 16, 13, 10, 0, tzinfo=tz),
                "sitting", "test-v4",
            )

        rows = client.get(f"/v1/cameras/{cam}/activities").json()
        self.assertEqual(len(rows), 5)
        walk_row = next(r for r in rows if r["activity"] == "walking")
        self.assertEqual(walk_row["duration_s"], 420.0)

        summary = client.get(
            f"/v1/cameras/{cam}/daily-summary",
            params={"day": "2026-12-16", "tz_offset_minutes": 420},
        ).json()
        self.assertEqual(summary["durations_s"]["lying"], 1200.0)
        self.assertEqual(summary["durations_s"]["resting"], 600.0)
        self.assertEqual(summary["durations_s"]["bending"], 15.0)
        self.assertEqual(summary["rest_lying_s"], 1800.0)
        self.assertEqual(summary["floor_lying_s"], 0.0)
        self.assertEqual(summary["durations_s"]["sitting"], 600.0)
        self.assertEqual(summary["durations_s"]["walking"], 420.0)
        self.assertEqual(
            summary["transitions"],
            {"lying->sitting": 1, "sitting->walking": 1, "standing->bending": 1, "sitting->resting": 1},
        )
        self.assertEqual(summary["segment_count"], 5)

    def test_subjects_samples_and_monitored_only_filtering(self):
        client = TestClient(app)
        client.headers["Authorization"] = "Bearer " + os.environ["API_TOKEN"]
        cam = "subj-" + uuid4().hex[:10]

        sub_mon = client.post(
            "/v1/subjects",
            json={"name": "Ông Hùng", "role": "monitored", "color": "#fbbf24"},
        )
        self.assertEqual(sub_mon.status_code, 201)
        mon_id = sub_mon.json()["subject_id"]

        sub_care = client.post(
            "/v1/subjects",
            json={"name": "Con trai", "role": "caregiver", "color": "#60a5fa"},
        )
        self.assertEqual(sub_care.status_code, 201)
        care_id = sub_care.json()["subject_id"]

        # Add ready embedding sample & pending base64 image sample.
        s1 = client.post(
            f"/v1/subjects/{mon_id}/samples",
            json={"embedding": [0.05] * 128, "source": "webcam", "quality_score": 0.94},
        )
        self.assertEqual(s1.status_code, 201)
        self.assertEqual(s1.json()["status"], "ready")

        s2 = client.post(
            f"/v1/subjects/{mon_id}/samples",
            json={"image_base64": "AQIDBA==", "source": "api"},
        )
        self.assertEqual(s2.status_code, 201)
        self.assertEqual(s2.json()["status"], "pending")

        listed = client.get("/v1/subjects", params={"role": "monitored"}).json()
        mine = next(x for x in listed if x["subject_id"] == mon_id)
        self.assertEqual(mine["sample_count"], 2)

        # Configure camera with primary_subject_id and single_resident_fallback.
        reg = client.put(
            f"/v1/cameras/{cam}",
            json={
                "source_ref": "CAM_SOURCE_ROOM1",
                "primary_subject_id": mon_id,
                "single_resident_fallback": True,
            },
        )
        self.assertEqual(reg.status_code, 200)
        st = client.get(f"/v1/cameras/{cam}/status").json()
        self.assertEqual(st["primary_subject_id"], mon_id)
        self.assertTrue(st["single_resident_fallback"])

        # Seed segments for monitored subject vs caregiver vs unknown, plus an attributed fall event.
        tz = timezone(timedelta(hours=7))
        with engine.begin() as conn:
            upsert_activity_segment(
                conn, uuid4(), cam, 1, "walking", False,
                datetime(2026, 12, 17, 9, 0, 0, tzinfo=tz),
                datetime(2026, 12, 17, 9, 5, 0, tzinfo=tz),
                None, "test-v5", subject_id=mon_id,
            )
            upsert_activity_segment(
                conn, uuid4(), cam, 2, "walking", False,
                datetime(2026, 12, 17, 9, 10, 0, tzinfo=tz),
                datetime(2026, 12, 17, 9, 25, 0, tzinfo=tz),
                None, "test-v5", subject_id=care_id,
            )
            upsert_activity_segment(
                conn, uuid4(), cam, 3, "sitting", False,
                datetime(2026, 12, 17, 9, 30, 0, tzinfo=tz),
                datetime(2026, 12, 17, 9, 40, 0, tzinfo=tz),
                None, "test-v5", subject_id=None,
            )
            ev_id = save_event(
                conn, cam, "fall.suspected",
                datetime(2026, 12, 17, 9, 6, 0, tzinfo=tz),
                "test-v5", subject_id=mon_id, subject_name="Ông Hùng",
            )

        ev = client.get(f"/v1/events/{ev_id}").json()
        self.assertEqual(ev["subject_id"], mon_id)
        self.assertEqual(ev["subject_name"], "Ông Hùng")

        # Monitored-only summary isolates Ông Hùng (300s walking) and ignores caregiver (900s) + guest (600s).
        mon_sum = client.get(
            f"/v1/cameras/{cam}/daily-summary",
            params={"day": "2026-12-17", "tz_offset_minutes": 420, "monitored_only": True},
        ).json()
        self.assertEqual(mon_sum["durations_s"]["walking"], 300.0)
        self.assertEqual(mon_sum["durations_s"]["sitting"], 0.0)
        self.assertEqual(mon_sum["fall_events"], 1)

        all_sum = client.get(
            f"/v1/cameras/{cam}/daily-summary",
            params={"day": "2026-12-17", "tz_offset_minutes": 420},
        ).json()
        self.assertEqual(all_sum["durations_s"]["walking"], 1200.0)
        self.assertEqual(all_sum["durations_s"]["sitting"], 600.0)

        # Deleting a sample & subject succeeds cleanly.
        self.assertEqual(client.delete(f"/v1/subjects/{mon_id}/samples/{s1.json()['sample_id']}").status_code, 204)
        self.assertEqual(client.delete(f"/v1/subjects/{care_id}").status_code, 204)

    def test_presence_routine_drift_webhook_and_care_report(self):
        from ancare.analytics.demo_seed import seed_demo_routine

        client = TestClient(app)
        client.headers["Authorization"] = "Bearer " + os.environ["API_TOKEN"]
        with engine.begin() as conn:
            seeded = seed_demo_routine(conn, tz_offset_minutes=420)
        sid = seeded["subject_id"]
        day = seeded["day"]

        # Update GPS presence via API contract.
        pres = client.put(
            f"/v1/subjects/{sid}/presence",
            json={"state": "just_arrived", "source": "gps+wifi", "confidence": 0.95, "ttl_seconds": 600},
        )
        self.assertEqual(pres.status_code, 200)
        self.assertEqual(pres.json()["presence_state"], "just_arrived")
        self.assertEqual(pres.json()["presence_source"], "gps+wifi")

        # Problem #4: Routine profile & 9-day baseline.
        rt = client.get(f"/v1/subjects/{sid}/routine", params={"day": day, "tz_offset_minutes": 420})
        self.assertEqual(rt.status_code, 200)
        rt_data = rt.json()
        self.assertEqual(rt_data["baseline"]["days_count"], 9)
        self.assertTrue(rt_data["baseline"]["sufficient"])
        self.assertEqual(len(rt_data["today"]["hourly_active_s"]), 24)

        # Problem #5: Drift evaluation emits signed webhook events idempotently.
        ev = client.post(
            f"/v1/subjects/{sid}/drift/evaluate",
            params={"day": day, "tz_offset_minutes": 420, "emit_webhook": True},
        )
        self.assertEqual(ev.status_code, 200)
        alerts = ev.json()["alerts"]
        metrics = {a["metric"] for a in alerts}
        self.assertIn("activity_drop", metrics)
        self.assertIn("late_wake", metrics)
        self.assertIn("night_restlessness", metrics)

        # Re-evaluating is idempotent (same alert count, no duplicate webhook deliveries).
        ev2 = client.post(
            f"/v1/subjects/{sid}/drift/evaluate",
            params={"day": day, "tz_offset_minutes": 420, "emit_webhook": True},
        )
        self.assertEqual(len(ev2.json()["alerts"]), len(alerts))

        drifts_list = client.get(f"/v1/subjects/{sid}/drifts").json()
        self.assertEqual(len(drifts_list), len(alerts))

        # Signed webhook dispatcher delivers behavior.drift.* cleanly.
        delivered = []
        while dispatch_one(lambda body, _h: (delivered.append(json.loads(body)), httpx.Response(204))[1], "test"):
            pass
        self.assertTrue(any(d["event_type"].startswith("behavior.drift.") for d in delivered))

        # Problem #6: Care report returns prioritized Vietnamese suggestions with disclaimer.
        rep = client.get(f"/v1/subjects/{sid}/care-report", params={"day": day, "tz_offset_minutes": 420})
        self.assertEqual(rep.status_code, 200)
        rep_data = rep.json()
        self.assertEqual(rep_data["presence_state"], "just_arrived")
        self.assertGreaterEqual(len(rep_data["suggestions"]), 3)
        self.assertTrue(all(s["disclaimer"] for s in rep_data["suggestions"]))
