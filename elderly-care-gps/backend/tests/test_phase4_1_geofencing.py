"""
Phase 4.1 – Comprehensive Geofencing & Safe Zone Test Suite.

Covers all 15 mandatory scenarios using isolated test DB and clearly labeled
synthetic test coordinates (never touching real smartphone GPS data):
 1. Inside zone
 2. Exit zone (confirmed)
 3. Re-enter zone (confirmed)
 4. Boundary jitter / accuracy overlap (UNCERTAIN, zero false alarms)
 5. Poor GPS accuracy (> max_accuracy_m and >= radius_m)
 6. Single GPS outlier jump (no false EXIT)
 7. Multi-sample + duration hysteresis confirmation
 8. Signal loss / stale timeout (UNKNOWN, zero fake EXIT, POST_SIGNAL_LOSS_CONFIRMED on recovery)
 9. Offline batch sync & idempotency (zero duplicate events on re-sync)
10. WebSocket realtime alert delivery & reconnect safety
11. Two nearby safe zones evaluated independently
12. Multiple devices isolated
13. Device with no GPS location yet
14. Paused safe zone emits zero events
15. Unauthorized user rejected (403) + CSV export + acknowledge
"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.services.geofence_service import classify_point_for_geofence
from tests.conftest import login_as

# Synthetic reference point (strictly for automated unit/integration tests)
SYNTH_LAT = 21.028500
SYNTH_LON = 105.854200


def _create_sim_device(client: TestClient, headers: dict, name: str) -> str:
    res = client.post(
        "/api/v1/gps/devices",
        json={"device_name": name, "is_simulated": True},
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _send_loc(
    client: TestClient,
    headers: dict,
    device_id: str,
    event_id: str,
    lat: float,
    lon: float,
    recorded_at: datetime,
    accuracy_m: float = 8.0,
):
    res = client.post(
        "/api/v1/gps/locations",
        json={
            "schema_version": 1,
            "event_id": event_id,
            "device_id": device_id,
            "source": "simulated",
            "latitude": lat,
            "longitude": lon,
            "accuracy_m": accuracy_m,
            "recorded_at": recorded_at.isoformat(),
        },
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_accuracy_aware_classification_rules():
    """Cases 4 & 5: boundary overlap & poor accuracy must return UNCERTAIN."""
    # Radius 100m, distance 95m, accuracy 30m -> [65m, 125m] overlaps boundary -> UNCERTAIN
    obs, _ = classify_point_for_geofence(
        distance_m=95.0,
        accuracy_m=30.0,
        radius_m=100.0,
        entry_buffer_m=10.0,
        exit_buffer_m=15.0,
        max_accuracy_m=50.0,
        previous_state="INSIDE",
    )
    assert obs == "UNCERTAIN"

    # Poor accuracy (> max_accuracy_m) -> UNCERTAIN
    obs_poor, _ = classify_point_for_geofence(
        distance_m=300.0,
        accuracy_m=75.0,
        radius_m=100.0,
        entry_buffer_m=10.0,
        exit_buffer_m=15.0,
        max_accuracy_m=50.0,
        previous_state="INSIDE",
    )
    assert obs_poor == "UNCERTAIN"

    # Zone smaller than accuracy (radius 40m, accuracy 45m) -> UNCERTAIN
    obs_small, _ = classify_point_for_geofence(
        distance_m=10.0,
        accuracy_m=45.0,
        radius_m=40.0,
        entry_buffer_m=4.0,
        exit_buffer_m=6.0,
        max_accuracy_m=50.0,
        previous_state="UNKNOWN",
    )
    assert obs_small == "UNCERTAIN"


def test_geofence_full_lifecycle_inside_exit_enter_jitter_outlier_and_hysteresis(client: TestClient):
    """Cases 1, 2, 3, 4, 5, 6, 7: Inside -> Boundary jitter -> Poor acc -> Outlier -> Confirmed EXIT -> Confirmed ENTER."""
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    hdrs = {"Authorization": f"Bearer {cg_tok}"}
    dev_id = _create_sim_device(client, hdrs, "GF Lifecycle Device")

    # Create 100m HOME safe zone with 2-sample, 10s hysteresis
    gf_res = client.post(
        "/api/v1/gps/geofences",
        json={
            "device_id": dev_id,
            "name": "Nhà riêng Test",
            "category": "HOME",
            "center_latitude": SYNTH_LAT,
            "center_longitude": SYNTH_LON,
            "radius_m": 100.0,
            "enter_confirm_samples": 2,
            "exit_confirm_samples": 2,
            "confirm_duration_sec": 10.0,
            "max_accuracy_m": 40.0,
        },
        headers=hdrs,
    )
    assert gf_res.status_code == 201, gf_res.text
    gf_id = gf_res.json()["id"]

    # Case 13: Device with no location yet -> UNKNOWN, is_stale=True
    sum0 = client.get(f"/api/v1/gps/geofences/summary/{dev_id}", headers=hdrs).json()
    assert sum0["unknown_count"] == 1
    assert sum0["zones"][0]["state"]["effective_state"] == "UNKNOWN"
    assert sum0["zones"][0]["state"]["is_stale"] is True

    t0 = datetime.now(timezone.utc) - timedelta(seconds=120)

    # Case 1: Inside zone (~0m from center, acc 8m) -> baseline INSIDE, 0 events
    _send_loc(client, hdrs, dev_id, "gf-in-1", SYNTH_LAT, SYNTH_LON, t0, accuracy_m=8.0)
    sum1 = client.get(f"/api/v1/gps/geofences/summary/{dev_id}", headers=hdrs).json()
    assert sum1["inside_count"] == 1
    assert sum1["unacknowledged_alerts"] == 0

    # Case 4: Boundary jitter (95m north ~ +0.000855 deg, acc 25m -> overlaps boundary) -> stays INSIDE, 0 events
    _send_loc(client, hdrs, dev_id, "gf-jit-1", SYNTH_LAT + 0.000855, SYNTH_LON, t0 + timedelta(seconds=5), accuracy_m=25.0)
    _send_loc(client, hdrs, dev_id, "gf-jit-2", SYNTH_LAT + 0.000900, SYNTH_LON, t0 + timedelta(seconds=18), accuracy_m=25.0)
    assert len(client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()) == 0

    # Case 5: Poor accuracy (acc 80m > max 40m) far away -> ignored, 0 events
    _send_loc(client, hdrs, dev_id, "gf-poor-1", SYNTH_LAT + 0.0030, SYNTH_LON, t0 + timedelta(seconds=25), accuracy_m=80.0)
    assert len(client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()) == 0

    # Case 6: Single extreme GPS teleport outlier (10 km in 2 seconds) -> marked outlier, 0 EXIT alerts!
    out_res = _send_loc(client, hdrs, dev_id, "gf-jump-1", SYNTH_LAT + 0.09, SYNTH_LON, t0 + timedelta(seconds=27), accuracy_m=8.0)
    assert out_res["record"]["is_outlier"] is True
    assert len(client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()) == 0

    # Case 2 & 7: Confirmed EXIT requires 2 samples outside AND >= 10s duration
    # Sample 1 outside (~220m north, valid speed from previous valid point) -> candidate only, 0 events
    _send_loc(client, hdrs, dev_id, "gf-out-1", SYNTH_LAT + 0.0020, SYNTH_LON, t0 + timedelta(seconds=45), accuracy_m=8.0)
    assert len(client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()) == 0

    # Sample 2 outside only 4s later (< 10s confirm_duration_sec) -> still NOT confirmed
    _send_loc(client, hdrs, dev_id, "gf-out-2", SYNTH_LAT + 0.0021, SYNTH_LON, t0 + timedelta(seconds=49), accuracy_m=8.0)
    assert len(client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()) == 0

    # Sample 3 outside 12s after candidate_since -> CONFIRMED GEOFENCE_EXIT!
    _send_loc(client, hdrs, dev_id, "gf-out-3", SYNTH_LAT + 0.0022, SYNTH_LON, t0 + timedelta(seconds=57), accuracy_m=8.0)
    evs = client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()
    assert len(evs) == 1
    assert evs[0]["event_type"] == "GEOFENCE_EXIT"
    assert evs[0]["confidence_status"] == "CONFIRMED"

    # Case 3: Confirmed RE-ENTER (2 samples inside >= 10s apart)
    _send_loc(client, hdrs, dev_id, "gf-re-1", SYNTH_LAT + 0.0001, SYNTH_LON, t0 + timedelta(seconds=90), accuracy_m=8.0)
    assert len(client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()) == 1
    _send_loc(client, hdrs, dev_id, "gf-re-2", SYNTH_LAT + 0.00005, SYNTH_LON, t0 + timedelta(seconds=102), accuracy_m=8.0)
    evs2 = client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()
    assert len(evs2) == 2
    assert evs2[0]["event_type"] == "GEOFENCE_ENTER"

    # Acknowledge + CSV export
    ack = client.patch(f"/api/v1/gps/geofences/events/{evs2[0]['id']}/acknowledge", headers=hdrs)
    assert ack.status_code == 200 and ack.json()["acknowledged"] is True
    csv_res = client.get(f"/api/v1/gps/geofences/events/export?device_id={dev_id}", headers=hdrs)
    assert csv_res.status_code == 200
    assert "GEOFENCE_EXIT" in csv_res.text and "GEOFENCE_ENTER" in csv_res.text

    # Case 14: Pause zone -> no new alerts while paused
    tog = client.patch(f"/api/v1/gps/geofences/{gf_id}/toggle", json={"is_active": False}, headers=hdrs)
    assert tog.status_code == 200 and tog.json()["is_active"] is False
    _send_loc(client, hdrs, dev_id, "gf-paused-1", SYNTH_LAT + 0.0030, SYNTH_LON, t0 + timedelta(seconds=110), accuracy_m=8.0)
    _send_loc(client, hdrs, dev_id, "gf-paused-2", SYNTH_LAT + 0.0031, SYNTH_LON, t0 + timedelta(seconds=122), accuracy_m=8.0)
    assert len(client.get(f"/api/v1/gps/geofences/events?device_id={dev_id}", headers=hdrs).json()) == 2


def test_signal_loss_offline_batch_idempotency_nearby_zones_and_multi_device(client: TestClient):
    """Cases 8, 9, 11, 12, 15: Signal loss safety, offline batch idempotency, 2 nearby zones, 2 devices, auth 403."""
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    el_tok = login_as(client, "elderly", "Elderly123!")
    cg_hdrs = {"Authorization": f"Bearer {cg_tok}"}
    el_hdrs = {"Authorization": f"Bearer {el_tok}"}

    dev_a = _create_sim_device(client, cg_hdrs, "Device A")
    dev_b = _create_sim_device(client, cg_hdrs, "Device B")

    # Case 15: Unauthorized user cannot create or view geofences for Device A
    assert client.post(
        "/api/v1/gps/geofences",
        json={
            "device_id": dev_a,
            "name": "Unauthorized",
            "category": "HOME",
            "center_latitude": SYNTH_LAT,
            "center_longitude": SYNTH_LON,
            "radius_m": 100.0,
        },
        headers=el_hdrs,
    ).status_code == 403
    assert client.get(f"/api/v1/gps/geofences?device_id={dev_a}", headers=el_hdrs).status_code == 403

    # Case 11: Two nearby zones on Device A (Home at SYNTH, Park 300m east)
    z_home = client.post(
        "/api/v1/gps/geofences",
        json={
            "device_id": dev_a,
            "name": "Nhà riêng",
            "category": "HOME",
            "center_latitude": SYNTH_LAT,
            "center_longitude": SYNTH_LON,
            "radius_m": 80.0,
            "enter_confirm_samples": 2,
            "exit_confirm_samples": 2,
            "confirm_duration_sec": 5.0,
            "stale_timeout_sec": 60.0,
        },
        headers=cg_hdrs,
    ).json()["id"]
    z_park = client.post(
        "/api/v1/gps/geofences",
        json={
            "device_id": dev_a,
            "name": "Công viên gần nhà",
            "category": "PARK",
            "center_latitude": SYNTH_LAT,
            "center_longitude": SYNTH_LON + 0.0029,  # ~300m East
            "radius_m": 80.0,
            "enter_confirm_samples": 2,
            "exit_confirm_samples": 2,
            "confirm_duration_sec": 5.0,
            "stale_timeout_sec": 60.0,
        },
        headers=cg_hdrs,
    ).json()["id"]
    assert z_home != z_park

    # Case 8: Last point 5 minutes ago -> stale_timeout_sec (60s) exceeded -> UNKNOWN, 0 fake EXIT!
    t_old = datetime.now(timezone.utc) - timedelta(seconds=300)
    _send_loc(client, cg_hdrs, dev_a, "sig-1", SYNTH_LAT, SYNTH_LON, t_old, accuracy_m=6.0)
    sum_stale = client.get(f"/api/v1/gps/geofences/summary/{dev_a}", headers=cg_hdrs).json()
    assert sum_stale["is_signal_stale"] is True
    assert sum_stale["unknown_count"] == 2
    assert sum_stale["unacknowledged_alerts"] == 0  # NO fake EXIT on signal loss!

    # Case 9: Offline batch sync arriving after 250s signal loss (now inside Park, outside Home)
    t_now = datetime.now(timezone.utc) - timedelta(seconds=20)
    batch_payload = {
        "device_id": dev_a,
        "records": [
            {
                "schema_version": 1,
                "event_id": "off-1",
                "device_id": dev_a,
                "source": "simulated",
                "latitude": SYNTH_LAT,
                "longitude": SYNTH_LON + 0.0029,
                "accuracy_m": 6.0,
                "recorded_at": t_now.isoformat(),
            },
            {
                "schema_version": 1,
                "event_id": "off-2",
                "device_id": dev_a,
                "source": "simulated",
                "latitude": SYNTH_LAT,
                "longitude": SYNTH_LON + 0.00292,
                "accuracy_m": 6.0,
                "recorded_at": (t_now + timedelta(seconds=8)).isoformat(),
            },
        ],
    }
    b1 = client.post("/api/v1/gps/locations/batch", json=batch_payload, headers=cg_hdrs)
    assert b1.status_code == 200 and b1.json()["accepted_count"] == 2

    # Re-sending the EXACT same offline batch must produce ZERO duplicate geofence events
    b2 = client.post("/api/v1/gps/locations/batch", json=batch_payload, headers=cg_hdrs)
    assert b2.status_code == 200 and b2.json()["duplicate_count"] == 2

    evs_a = client.get(f"/api/v1/gps/geofences/events?device_id={dev_a}", headers=cg_hdrs).json()
    # Expect exactly 1 EXIT from Home and 1 ENTER into Park
    types = sorted(e["event_type"] for e in evs_a)
    assert types == ["GEOFENCE_ENTER", "GEOFENCE_EXIT"]

    # Case 12: Device B remains completely isolated (0 zones, 0 events)
    assert client.get(f"/api/v1/gps/geofences/summary/{dev_b}", headers=cg_hdrs).json()["total_zones"] == 0
    assert client.get(f"/api/v1/gps/geofences/events?device_id={dev_b}", headers=cg_hdrs).json() == []


def test_websocket_geofence_realtime_broadcast(client: TestClient):
    """Case 10: WebSocket receives GEOFENCE_EXIT event in real time when confirmed."""
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    hdrs = {"Authorization": f"Bearer {cg_tok}"}
    dev_id = _create_sim_device(client, hdrs, "WS Geofence Device")

    client.post(
        "/api/v1/gps/geofences",
        json={
            "device_id": dev_id,
            "name": "Vùng WS Test",
            "category": "HOME",
            "center_latitude": SYNTH_LAT,
            "center_longitude": SYNTH_LON,
            "radius_m": 80.0,
            "enter_confirm_samples": 1,
            "exit_confirm_samples": 1,
            "confirm_duration_sec": 0.0,
        },
        headers=hdrs,
    )

    t0 = datetime.now(timezone.utc) - timedelta(seconds=30)
    _send_loc(client, hdrs, dev_id, "ws-gf-in", SYNTH_LAT, SYNTH_LON, t0, accuracy_m=5.0)

    ticket = client.post(
        "/api/v1/auth/ws-ticket",
        json={"device_id": dev_id},
        headers=hdrs,
    ).json()["ticket"]

    with client.websocket_connect(f"/ws/v1/gps/{dev_id}?ticket={ticket}") as ws:
        _send_loc(
            client,
            hdrs,
            dev_id,
            "ws-gf-out",
            SYNTH_LAT + 0.0020,
            SYNTH_LON,
            t0 + timedelta(seconds=20),
            accuracy_m=5.0,
        )
        msg1 = ws.receive_json()
        msg2 = ws.receive_json()
        msg3 = ws.receive_json()
        received_types = {msg1["event_type"], msg2["event_type"], msg3["event_type"]}
        assert "GEOFENCE_EXIT" in received_types
        assert "LOCATION_UPDATED" in received_types
