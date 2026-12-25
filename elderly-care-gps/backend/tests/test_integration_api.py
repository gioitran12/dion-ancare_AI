from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from tests.conftest import login_as


def test_health_and_swagger(client: TestClient):
    res = client.get("/api/v1/gps/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"

    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    assert "/api/v1/gps/locations" in openapi.json()["paths"]


def test_full_device_tracking_location_history_summary_and_export(client: TestClient):
    token = login_as(client, "caregiver", "Caregiver123!")
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Create a real device and a simulated device
    real_dev = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "Điện thoại Ông Nội", "is_simulated": False},
        headers=headers,
    )
    assert real_dev.status_code == 201
    dev_id = real_dev.json()["id"]
    assert real_dev.json()["is_simulated"] is False

    sim_dev = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "Thiết bị mô phỏng Hà Nội", "is_simulated": True},
        headers=headers,
    )
    assert sim_dev.status_code == 201
    assert sim_dev.json()["is_simulated"] is True
    assert sim_dev.json()["source_type"] == "simulated"

    # 2. Pair device via pairing code -> get scoped device_sender token
    gen_pair = client.post(
        f"/api/v1/gps/devices/{dev_id}/pair",
        json={"mode": "generate"},
        headers=headers,
    )
    assert gen_pair.status_code == 200
    code = gen_pair.json()["pairing_code"]
    assert code is not None

    claim = client.post(
        f"/api/v1/gps/devices/{dev_id}/pair",
        json={"mode": "claim", "pairing_code": code},
    )
    assert claim.status_code == 200
    sender_token = claim.json()["device_token"]
    sender_headers = {"Authorization": f"Bearer {sender_token}"}

    # 3. Start tracking session with device sender token
    start_res = client.post(
        "/api/v1/gps/tracking/start",
        json={"device_id": dev_id},
        headers=sender_headers,
    )
    assert start_res.status_code == 200
    session_id = start_res.json()["id"]

    # 4. Ingest locations: normal, duplicate, outlier jump, and late out-of-order point
    t0 = datetime.now(timezone.utc) - timedelta(seconds=60)
    p1 = {
        "schema_version": 1,
        "event_id": "evt-1",
        "device_id": dev_id,
        "session_id": session_id,
        "source": "browser_real",
        "latitude": 21.0285,
        "longitude": 105.8542,
        "accuracy_m": 8.0,
        "altitude_m": None,
        "speed_mps": 1.2,
        "heading_deg": None,
        "recorded_at": t0.isoformat(),
    }
    r1 = client.post("/api/v1/gps/locations", json=p1, headers=sender_headers)
    assert r1.status_code == 201
    assert r1.json()["duplicate"] is False
    assert r1.json()["record"]["quality_status"] == "EXCELLENT"

    # Duplicate event_id -> idempotent
    r1_dup = client.post("/api/v1/gps/locations", json=p1, headers=sender_headers)
    assert r1_dup.status_code == 201
    assert r1_dup.json()["duplicate"] is True

    # Second valid point 15s later (~150m north)
    p2 = {
        **p1,
        "event_id": "evt-2",
        "latitude": 21.02985,
        "longitude": 105.8542,
        "accuracy_m": 15.0,
        "recorded_at": (t0 + timedelta(seconds=15)).isoformat(),
    }
    r2 = client.post("/api/v1/gps/locations", json=p2, headers=sender_headers)
    assert r2.status_code == 201
    assert r2.json()["record"]["is_outlier"] is False
    assert r2.json()["record"]["quality_status"] == "GOOD"

    # Outlier spike 3s later (5 km jump)
    p3 = {
        **p1,
        "event_id": "evt-3-outlier",
        "latitude": 21.0750,
        "longitude": 105.8542,
        "accuracy_m": 12.0,
        "recorded_at": (t0 + timedelta(seconds=18)).isoformat(),
    }
    r3 = client.post("/api/v1/gps/locations", json=p3, headers=sender_headers)
    assert r3.status_code == 201
    assert r3.json()["record"]["is_outlier"] is True

    # Late out-of-order point (earlier than evt-1) must NOT overwrite latest
    p_late = {
        **p1,
        "event_id": "evt-0-late",
        "latitude": 21.0275,
        "longitude": 105.8542,
        "accuracy_m": 9.0,
        "recorded_at": (t0 - timedelta(seconds=20)).isoformat(),
    }
    r_late = client.post("/api/v1/gps/locations", json=p_late, headers=sender_headers)
    assert r_late.status_code == 201
    assert r_late.json()["is_latest"] is False

    # Latest must still be evt-3-outlier (most recent recorded_at), not evt-0-late
    latest = client.get(f"/api/v1/gps/devices/{dev_id}/locations/latest", headers=headers)
    assert latest.status_code == 200
    assert latest.json()["event_id"] == "evt-3-outlier"

    # Batch ingestion with mixed accepted + duplicate
    batch_res = client.post(
        "/api/v1/gps/locations/batch",
        json={
            "device_id": dev_id,
            "records": [
                p1,  # duplicate
                {
                    **p1,
                    "event_id": "evt-4-batch",
                    "latitude": 21.0305,
                    "longitude": 105.8542,
                    "accuracy_m": 20.0,
                    "recorded_at": (t0 + timedelta(seconds=30)).isoformat(),
                },
            ],
        },
        headers=sender_headers,
    )
    assert batch_res.status_code == 200
    assert batch_res.json()["duplicate_count"] == 1
    assert batch_res.json()["accepted_count"] == 1

    # History raw vs filtered
    hist_raw = client.get(f"/api/v1/gps/devices/{dev_id}/locations/history?mode=raw", headers=headers)
    assert hist_raw.status_code == 200
    assert hist_raw.json()["total"] == 5

    hist_filtered = client.get(f"/api/v1/gps/devices/{dev_id}/locations/history?mode=filtered", headers=headers)
    assert hist_filtered.status_code == 200
    assert hist_filtered.json()["total"] == 4

    # Summary stats
    summary = client.get(f"/api/v1/gps/devices/{dev_id}/locations/summary", headers=headers)
    assert summary.status_code == 200
    s_body = summary.json()
    assert s_body["total_records"] == 5
    assert s_body["outlier_count"] == 1
    assert s_body["estimated_distance_m"] > 200  # ~330m excluding outlier

    # CSV export
    csv_res = client.get(f"/api/v1/gps/devices/{dev_id}/locations/export?mode=raw", headers=headers)
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "evt-1" in csv_res.text

    # Stop tracking
    stop_res = client.post(
        "/api/v1/gps/tracking/stop",
        json={"device_id": dev_id, "session_id": session_id},
        headers=sender_headers,
    )
    assert stop_res.status_code == 200
    assert stop_res.json()["status"] == "STOPPED"


def test_real_vs_simulated_isolation_and_device_status(client: TestClient):
    token = login_as(client, "caregiver", "Caregiver123!")
    headers = {"Authorization": f"Bearer {token}"}

    sim_dev = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "Sim Only Device", "is_simulated": True},
        headers=headers,
    ).json()
    sim_id = sim_dev["id"]

    # Even if client tries to send source='browser_real' to a simulated device,
    # Backend must enforce authoritative source='simulated' and is_simulated=True.
    now = datetime.now(timezone.utc)
    res = client.post(
        "/api/v1/gps/locations",
        json={
            "schema_version": 1,
            "event_id": "sim-enforce-1",
            "device_id": sim_id,
            "source": "browser_real",
            "latitude": 21.0285,
            "longitude": 105.8542,
            "accuracy_m": 120.0,  # VERY_POOR -> location_status should be POOR_ACCURACY
            "recorded_at": now.isoformat(),
        },
        headers=headers,
    )
    assert res.status_code == 201
    rec = res.json()["record"]
    assert rec["is_simulated"] is True
    assert rec["source"] == "simulated"
    assert rec["quality_status"] == "VERY_POOR"

    # Check tracking status reflects ONLINE + POOR_ACCURACY
    st = client.get(f"/api/v1/gps/tracking/status/{sim_id}", headers=headers)
    assert st.status_code == 200
    st_body = st.json()
    assert st_body["connection_status"] == "ONLINE"
    assert st_body["location_status"] == "POOR_ACCURACY"

    # Heartbeat endpoint updates status cleanly
    hb = client.post(
        f"/api/v1/gps/devices/{sim_id}/heartbeat",
        json={"tracking_status": "ACTIVE"},
        headers=headers,
    )
    assert hb.status_code == 200
    assert hb.json()["connection_status"] == "ONLINE"
    assert hb.json()["tracking_status"] == "ACTIVE"


def test_websocket_auth_and_broadcast(client: TestClient):
    token = login_as(client, "caregiver", "Caregiver123!")
    headers = {"Authorization": f"Bearer {token}"}

    dev = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "WS Test Device", "is_simulated": True},
        headers=headers,
    ).json()
    dev_id = dev["id"]

    # Obtain short-lived WS ticket
    ticket_res = client.post(
        "/api/v1/auth/ws-ticket",
        json={"device_id": dev_id},
        headers=headers,
    )
    assert ticket_res.status_code == 200
    ticket = ticket_res.json()["ticket"]

    with client.websocket_connect(f"/ws/v1/gps/{dev_id}?ticket={ticket}") as ws:
        # Ingest a location while WS is connected -> should receive LOCATION_UPDATED
        now = datetime.now(timezone.utc)
        res = client.post(
            "/api/v1/gps/locations",
            json={
                "schema_version": 1,
                "event_id": "ws-evt-1",
                "device_id": dev_id,
                "source": "simulated",
                "latitude": 21.0285,
                "longitude": 105.8542,
                "accuracy_m": 6.0,
                "recorded_at": now.isoformat(),
            },
            headers=headers,
        )
        assert res.status_code == 201
        msg = ws.receive_json()
        assert msg["event_type"] == "LOCATION_UPDATED"
        assert msg["device_id"] == dev_id
        assert msg["payload"]["location"]["event_id"] == "ws-evt-1"
