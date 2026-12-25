from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.conftest import login_as


def test_unauthorized_device_access_csv_delete_and_ws(client: TestClient):
    caregiver_token = login_as(client, "caregiver", "Caregiver123!")
    elderly_token = login_as(client, "elderly", "Elderly123!")

    cg_headers = {"Authorization": f"Bearer {caregiver_token}"}
    el_headers = {"Authorization": f"Bearer {elderly_token}"}

    # Caregiver creates a private device
    dev_id = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "Thiết bị riêng tư", "is_simulated": False},
        headers=cg_headers,
    ).json()["id"]

    # Elderly (not granted access) cannot view, send, export CSV, delete, or get WS ticket
    assert client.get(f"/api/v1/gps/devices/{dev_id}", headers=el_headers).status_code == 403
    assert client.get(f"/api/v1/gps/devices/{dev_id}/locations/history", headers=el_headers).status_code == 403
    assert client.get(f"/api/v1/gps/devices/{dev_id}/locations/export", headers=el_headers).status_code == 403
    assert client.delete(f"/api/v1/gps/devices/{dev_id}/locations", headers=el_headers).status_code == 403
    assert client.post("/api/v1/auth/ws-ticket", json={"device_id": dev_id}, headers=el_headers).status_code == 403

    # Sending location with invalid token fails with 401
    bad_send = client.post(
        "/api/v1/gps/locations",
        json={
            "schema_version": 1,
            "event_id": "bad-1",
            "device_id": dev_id,
            "source": "browser_real",
            "latitude": 21.02,
            "longitude": 105.85,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        },
        headers={"Authorization": "Bearer invalid-token"},
    )
    assert bad_send.status_code == 401

    # Unauthorized WebSocket without ticket or with fake ticket is closed
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/v1/gps/{dev_id}?ticket=forged-ticket") as ws:
            ws.receive_text()


def test_revoke_device_token_blocks_subsequent_sends(client: TestClient):
    cg_token = login_as(client, "caregiver", "Caregiver123!")
    cg_headers = {"Authorization": f"Bearer {cg_token}"}

    dev_id = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "Thiết bị kiểm thử thu hồi", "is_simulated": False},
        headers=cg_headers,
    ).json()["id"]

    # Pair & get device token
    code = client.post(
        f"/api/v1/gps/devices/{dev_id}/pair",
        json={"mode": "generate"},
        headers=cg_headers,
    ).json()["pairing_code"]

    sender_token = client.post(
        f"/api/v1/gps/devices/{dev_id}/pair",
        json={"mode": "claim", "pairing_code": code},
    ).json()["device_token"]
    sender_headers = {"Authorization": f"Bearer {sender_token}"}

    # Sender token cannot read history or delete data (send-only scope)
    assert client.get(f"/api/v1/gps/devices/{dev_id}/locations/history", headers=sender_headers).status_code == 403
    assert client.delete(f"/api/v1/gps/devices/{dev_id}/locations", headers=sender_headers).status_code == 403

    # Revoke device tokens
    rev = client.post(
        f"/api/v1/gps/devices/{dev_id}/revoke",
        json={"revoke_device_tokens": True},
        headers=cg_headers,
    )
    assert rev.status_code == 200
    assert rev.json()["device_tokens_revoked"] is True

    # Sending with revoked token is now rejected with 403
    send_after = client.post(
        "/api/v1/gps/locations",
        json={
            "schema_version": 1,
            "event_id": "after-revoke-1",
            "device_id": dev_id,
            "source": "browser_real",
            "latitude": 21.0285,
            "longitude": 105.8542,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        },
        headers=sender_headers,
    )
    assert send_after.status_code == 403
