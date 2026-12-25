"""
Phase 4.2A – Smart Safety Monitoring Comprehensive Test Suite (20 Mandatory Scenarios).

Strictly uses isolated test database and clearly labeled SYNTHETIC coordinates
(never modifies or mixes with real iPhone GPS data).
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.database.session import get_db
from app.main import app as fastapi_app
from app.models import AbsenceSession, Alert, Device, PushSubscription
from app.services.alert_service import AlertService
from app.services.push_service import PushService
from app.services.safety_monitoring_service import SafetyMonitoringService
from tests.conftest import login_as

# Synthetic coordinates for automated safety logic tests ONLY
SYNTH_HOME_LAT = 21.028500
SYNTH_HOME_LON = 105.854200
SYNTH_OUTSIDE_LAT = 21.031500  # ~333m North of HOME
SYNTH_OUTSIDE_LON = 105.854200


def _create_device(client: TestClient, hdrs: dict, name: str, elderly_id: str | None = None) -> str:
    payload = {"device_name": name, "is_simulated": True}
    if elderly_id:
        payload["external_device_id"] = elderly_id
    res = client.post("/api/v1/gps/devices", json=payload, headers=hdrs)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _create_home(
    client: TestClient,
    hdrs: dict,
    device_id: str,
    name: str = "Nhà riêng Synthetic",
    max_absence_minutes: int = 180,
    stale_timeout_sec: float = 300.0,
) -> str:
    res = client.post(
        "/api/v1/gps/geofences",
        json={
            "device_id": device_id,
            "name": name,
            "category": "HOME",
            "center_latitude": SYNTH_HOME_LAT,
            "center_longitude": SYNTH_HOME_LON,
            "radius_m": 100.0,
            "is_primary_home": True,
            "prolonged_absence_enabled": True,
            "max_absence_minutes": max_absence_minutes,
            "signal_lost_alert_enabled": True,
            "enter_confirm_samples": 2,
            "exit_confirm_samples": 2,
            "confirm_duration_sec": 5.0,
            "stale_timeout_sec": stale_timeout_sec,
        },
        headers=hdrs,
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _send_loc(client: TestClient, hdrs: dict, dev_id: str, eid: str, lat: float, lon: float, ts: datetime, acc: float = 6.0):
    res = client.post(
        "/api/v1/gps/locations",
        json={
            "schema_version": 1,
            "event_id": eid,
            "device_id": dev_id,
            "source": "simulated",
            "latitude": lat,
            "longitude": lon,
            "accuracy_m": acc,
            "recorded_at": ts.isoformat(),
        },
        headers=hdrs,
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_scenarios_1_2_3_6_17_18_19_exit_enter_early_return_custom_config_ack_resolve_and_multiple_trips(client: TestClient):
    """
    Scenarios 1, 2, 3, 6, 17, 18, 19:
    - Exit HOME -> GEOFENCE_EXIT alert (INFO) + ACTIVE absence session
    - Return before deadline -> GEOFENCE_ENTER alert (INFO) + RETURNED, 0 PROLONGED_ABSENCE
    - Custom absence duration config (45 min)
    - Second exit -> separate session ID (no merge)
    - Caregiver acknowledges & resolves alert with audit trail
    """
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    hdrs = {"Authorization": f"Bearer {cg_tok}"}
    dev_id = _create_device(client, hdrs, "Synth Elder Device 1", elderly_id="ELDER_SYNTH_01")
    _create_home(client, hdrs, dev_id, max_absence_minutes=180)

    # Scenario 6: Update custom max_absence_minutes = 45 min
    cfg = client.patch(
        f"/api/v1/gps/absence/{dev_id}/config",
        json={"max_absence_minutes": 45, "prolonged_absence_enabled": True},
        headers=hdrs,
    )
    assert cfg.status_code == 200 and cfg.json()["max_absence_minutes"] == 45

    t0 = datetime.now(timezone.utc) - timedelta(seconds=180)
    # Baseline INSIDE
    _send_loc(client, hdrs, dev_id, "s1-in-0", SYNTH_HOME_LAT, SYNTH_HOME_LON, t0)

    # Scenario 1: Confirmed EXIT (2 samples >= 5s apart)
    _send_loc(client, hdrs, dev_id, "s1-out-1", SYNTH_OUTSIDE_LAT, SYNTH_OUTSIDE_LON, t0 + timedelta(seconds=30))
    _send_loc(client, hdrs, dev_id, "s1-out-2", SYNTH_OUTSIDE_LAT + 0.0001, SYNTH_OUTSIDE_LON, t0 + timedelta(seconds=42))

    st1 = client.get(f"/api/v1/gps/absence/{dev_id}/status", headers=hdrs).json()
    assert st1["presence_status"] == "AWAY_FROM_HOME"
    assert st1["active_session"] is not None
    assert st1["active_session"]["status"] == "ACTIVE"
    first_session_id = st1["active_session"]["id"]

    # Scenario 2 & 3: Return home BEFORE 45-min deadline (at +90s)
    _send_loc(client, hdrs, dev_id, "s1-ret-1", SYNTH_HOME_LAT, SYNTH_HOME_LON, t0 + timedelta(seconds=90))
    _send_loc(client, hdrs, dev_id, "s1-ret-2", SYNTH_HOME_LAT, SYNTH_HOME_LON, t0 + timedelta(seconds=102))

    alerts = client.get(f"/api/v1/gps/alerts?device_id={dev_id}", headers=hdrs).json()
    types = [a["alert_type"] for a in alerts]
    assert "GEOFENCE_EXIT" in types and "GEOFENCE_ENTER" in types
    assert "PROLONGED_ABSENCE" not in types  # Returned before deadline!

    # Scenario 17 & 18: Acknowledge & Resolve alert with resolution_note
    exit_alert = next(a for a in alerts if a["alert_type"] == "GEOFENCE_EXIT")
    ack = client.patch(f"/api/v1/gps/alerts/{exit_alert['id']}/acknowledge", headers=hdrs)
    assert ack.status_code == 200 and ack.json()["status"] == "ACKNOWLEDGED"
    assert ack.json()["acknowledged_by_username"] == "caregiver"

    res = client.patch(
        f"/api/v1/gps/alerts/{exit_alert['id']}/resolve",
        json={"resolution_note": "Đã gọi điện xác nhận ông đã về nhà an toàn."},
        headers=hdrs,
    )
    assert res.status_code == 200 and res.json()["status"] == "RESOLVED"
    assert res.json()["resolved_by_username"] == "caregiver"
    assert "an toàn" in res.json()["resolution_note"]

    # Scenario 19: Leave home a SECOND time -> creates a brand-new AbsenceSession with distinct ID
    _send_loc(client, hdrs, dev_id, "s1-out2-1", SYNTH_OUTSIDE_LAT, SYNTH_OUTSIDE_LON, t0 + timedelta(seconds=135))
    _send_loc(client, hdrs, dev_id, "s1-out2-2", SYNTH_OUTSIDE_LAT + 0.0001, SYNTH_OUTSIDE_LON, t0 + timedelta(seconds=148))

    sessions = client.get(f"/api/v1/gps/absence/{dev_id}/sessions", headers=hdrs).json()
    assert len(sessions) == 2
    assert sessions[0]["id"] != first_session_id
    assert sessions[1]["status"] == "RETURNED"


def test_scenarios_4_5_10_11_prolonged_absence_2h_3h_restart_recovery_and_no_duplicates(client: TestClient):
    """
    Scenarios 4, 5, 10, 11:
    - 2-hour absence threshold (120 min) & 3-hour default (180 min)
    - Persisted in DB across simulated Backend restart (new SafetyMonitoringService instance)
    - Repeated checks never create duplicate PROLONGED_ABSENCE alerts
    """
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    hdrs = {"Authorization": f"Bearer {cg_tok}"}
    dev_2h = _create_device(client, hdrs, "Synth 2h Device", elderly_id="ELDER_2H")
    dev_3h = _create_device(client, hdrs, "Synth 3h Device", elderly_id="ELDER_3H")
    _create_home(client, hdrs, dev_2h, max_absence_minutes=120, stale_timeout_sec=600.0)
    _create_home(client, hdrs, dev_3h, max_absence_minutes=180, stale_timeout_sec=600.0)

    now = datetime.now(timezone.utc)
    # Exit 2h5m ago for dev_2h, and 3h5m ago for dev_3h, with fresh GPS 1 min ago still outside
    for dev_id, hours_ago, tag in [(dev_2h, 2, "2h"), (dev_3h, 3, "3h")]:
        t_start = now - timedelta(hours=hours_ago, minutes=10)
        _send_loc(client, hdrs, dev_id, f"{tag}-in", SYNTH_HOME_LAT, SYNTH_HOME_LON, t_start)
        _send_loc(client, hdrs, dev_id, f"{tag}-out1", SYNTH_OUTSIDE_LAT, SYNTH_OUTSIDE_LON, t_start + timedelta(minutes=2))
        _send_loc(client, hdrs, dev_id, f"{tag}-out2", SYNTH_OUTSIDE_LAT + 0.0001, SYNTH_OUTSIDE_LON, t_start + timedelta(minutes=3))
        # Fresh GPS 1 minute ago confirming still outside
        _send_loc(client, hdrs, dev_id, f"{tag}-fresh", SYNTH_OUTSIDE_LAT + 0.0002, SYNTH_OUTSIDE_LON, now - timedelta(minutes=1))

    # Scenario 10: Simulate Backend restart by calling check_due_absences() on a fresh DB session
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        SafetyMonitoringService(db).check_due_absences(now_utc=now)
        # Scenario 11: Second call must emit ZERO duplicate alerts
        dup_emitted = SafetyMonitoringService(db).check_due_absences(now_utc=now + timedelta(seconds=30))
        assert len(dup_emitted) == 0
    finally:
        db.close()

    for dev_id in (dev_2h, dev_3h):
        alerts = client.get(f"/api/v1/gps/alerts?device_id={dev_id}&alert_type=PROLONGED_ABSENCE", headers=hdrs).json()
        assert len(alerts) == 1
        assert alerts[0]["severity"] == "WARNING"


def test_scenarios_7_8_9_signal_loss_before_deadline_and_recovery_outside_vs_home(client: TestClient):
    """
    Scenarios 7, 8, 9:
    - GPS lost before deadline -> PENDING_VERIFICATION + GPS_SIGNAL_LOST, ZERO false PROLONGED_ABSENCE
    - Recovery still OUTSIDE -> GPS_SIGNAL_RECOVERED + PROLONGED_ABSENCE
    - Recovery back AT HOME -> RETURNED, ZERO false PROLONGED_ABSENCE
    """
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    hdrs = {"Authorization": f"Bearer {cg_tok}"}
    dev_out = _create_device(client, hdrs, "Synth SigLoss Out", elderly_id="ELDER_SIG_OUT")
    dev_home = _create_device(client, hdrs, "Synth SigLoss Home", elderly_id="ELDER_SIG_HOME")
    _create_home(client, hdrs, dev_out, max_absence_minutes=30, stale_timeout_sec=120.0)
    _create_home(client, hdrs, dev_home, max_absence_minutes=30, stale_timeout_sec=120.0)

    now = datetime.now(timezone.utc)
    t_exit = now - timedelta(minutes=45)
    for dev_id, tag in [(dev_out, "so"), (dev_home, "sh")]:
        _send_loc(client, hdrs, dev_id, f"{tag}-in", SYNTH_HOME_LAT, SYNTH_HOME_LON, t_exit - timedelta(minutes=5))
        _send_loc(client, hdrs, dev_id, f"{tag}-o1", SYNTH_OUTSIDE_LAT, SYNTH_OUTSIDE_LON, t_exit)
        _send_loc(client, hdrs, dev_id, f"{tag}-o2", SYNTH_OUTSIDE_LAT + 0.0001, SYNTH_OUTSIDE_LON, t_exit + timedelta(seconds=10))

    # Now 45 min later (> 30m due_at, AND > 120s stale_timeout_sec) -> GPS is LOST!
    st_out = client.get(f"/api/v1/gps/absence/{dev_out}/status", headers=hdrs).json()
    assert st_out["presence_status"] == "UNKNOWN"
    assert st_out["gps_signal_status"] == "STALE"
    assert st_out["active_session"]["status"] == "PENDING_VERIFICATION"

    # Must have GPS_SIGNAL_LOST but ZERO PROLONGED_ABSENCE while signal is lost!
    al_out = client.get(f"/api/v1/gps/alerts?device_id={dev_out}", headers=hdrs).json()
    assert any(a["alert_type"] == "GPS_SIGNAL_LOST" for a in al_out)
    assert not any(a["alert_type"] == "PROLONGED_ABSENCE" for a in al_out)

    # Scenario 8: dev_out recovers GPS and is STILL OUTSIDE -> GPS_SIGNAL_RECOVERED + PROLONGED_ABSENCE
    _send_loc(client, hdrs, dev_out, "so-rec", SYNTH_OUTSIDE_LAT + 0.0002, SYNTH_OUTSIDE_LON, now - timedelta(seconds=5))
    al_out2 = client.get(f"/api/v1/gps/alerts?device_id={dev_out}", headers=hdrs).json()
    assert any(a["alert_type"] == "GPS_SIGNAL_RECOVERED" for a in al_out2)
    assert sum(1 for a in al_out2 if a["alert_type"] == "PROLONGED_ABSENCE") == 1

    # Scenario 9: dev_home recovers GPS and is ALREADY BACK AT HOME -> RETURNED, ZERO PROLONGED_ABSENCE!
    client.get(f"/api/v1/gps/absence/{dev_home}/status", headers=hdrs)  # triggers PENDING_VERIFICATION
    _send_loc(client, hdrs, dev_home, "sh-ret1", SYNTH_HOME_LAT, SYNTH_HOME_LON, now - timedelta(seconds=15))
    _send_loc(client, hdrs, dev_home, "sh-ret2", SYNTH_HOME_LAT, SYNTH_HOME_LON, now - timedelta(seconds=5))
    al_home = client.get(f"/api/v1/gps/alerts?device_id={dev_home}", headers=hdrs).json()
    assert not any(a["alert_type"] == "PROLONGED_ABSENCE" for a in al_home)
    sess_home = client.get(f"/api/v1/gps/absence/{dev_home}/sessions", headers=hdrs).json()
    assert sess_home[0]["status"] == "RETURNED"


def test_scenarios_12_13_14_15_16_20_isolation_multi_device_auth_ws_push_expired_and_home_change(client: TestClient):
    """
    Scenarios 12, 13, 14, 15, 16, 20:
    - Two different elderly users & one elderly with 2 devices (no cross-contamination)
    - Unauthorized user blocked with 403
    - WebSocket ALERT_CREATED delivery
    - Push subscription HTTP 410 expiration auto-deactivates subscription
    - Changing Primary HOME while absence session is active safely cancels old session
    """
    cg_tok = login_as(client, "caregiver", "Caregiver123!")
    el_tok = login_as(client, "elderly", "Elderly123!")
    cg_hdrs = {"Authorization": f"Bearer {cg_tok}"}
    el_hdrs = {"Authorization": f"Bearer {el_tok}"}

    dev_a1 = _create_device(client, cg_hdrs, "Elder A Phone", elderly_id="ELDER_A_1")
    dev_a2 = _create_device(client, cg_hdrs, "Elder A Watch", elderly_id="ELDER_A_2")
    dev_b = _create_device(client, cg_hdrs, "Elder B Phone", elderly_id="ELDER_B")

    # Scenario 14: Unauthorized user cannot view absence or update config
    assert client.get(f"/api/v1/gps/absence/{dev_a1}/status", headers=el_hdrs).status_code == 403
    assert client.patch(
        f"/api/v1/gps/absence/{dev_a1}/config",
        json={"max_absence_minutes": 60},
        headers=el_hdrs,
    ).status_code == 403

    # Scenario 16: Expired Push Subscription (HTTP 410) is deactivated cleanly without failing alert creation
    sub_res = client.post(
        "/api/v1/gps/push/subscribe",
        json={
            "endpoint": "https://push.example.invalid/sub/expired-410",
            "p256dh": "BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U",
            "auth": "tBHItJI5svbpez7KI4CCXg",
        },
        headers=cg_hdrs,
    )
    assert sub_res.status_code == 201

    class Fake410Error(Exception):
        response = SimpleNamespace(status_code=410)

    def fake_expired_sender(**_kwargs):
        raise Fake410Error("410 Gone")

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        dev_obj = db.get(Device, dev_a1)
        assert dev_obj is not None
        al, created = AlertService(db).create_alert(
            event_id="test-push-410-evt",
            device=dev_obj,
            source_type="SYSTEM",
            alert_type="GPS_SIGNAL_LOST",
            severity="WARNING",
            title="Test Push 410",
            message="Checking expired subscription deactivation",
            push_sender=fake_expired_sender,
        )
        assert created is True
        sub_row = db.query(PushSubscription).filter_by(endpoint="https://push.example.invalid/sub/expired-410").first()
        assert sub_row is not None and sub_row.is_active is False and sub_row.last_status == "EXPIRED_410"
    finally:
        db.close()

    # Scenario 12 & 13: dev_a2 and dev_b have ZERO alerts from dev_a1
    assert client.get(f"/api/v1/gps/alerts?device_id={dev_a2}", headers=cg_hdrs).json() == []
    assert client.get(f"/api/v1/gps/alerts?device_id={dev_b}", headers=cg_hdrs).json() == []

    # Scenario 15 & 20: WebSocket receives ALERT_CREATED on exit, then changing Primary HOME cancels old session
    _create_home(client, cg_hdrs, dev_a2, name="Nhà cũ", max_absence_minutes=60)
    t0 = datetime.now(timezone.utc) - timedelta(seconds=40)
    _send_loc(client, cg_hdrs, dev_a2, "ws2-in", SYNTH_HOME_LAT, SYNTH_HOME_LON, t0)

    ticket = client.post("/api/v1/auth/ws-ticket", json={"device_id": dev_a2}, headers=cg_hdrs).json()["ticket"]
    with client.websocket_connect(f"/ws/v1/gps/{dev_a2}?ticket={ticket}") as ws:
        _send_loc(client, cg_hdrs, dev_a2, "ws2-o1", SYNTH_OUTSIDE_LAT, SYNTH_OUTSIDE_LON, t0 + timedelta(seconds=10))
        _ = ws.receive_json()  # LOCATION_UPDATED
        _send_loc(client, cg_hdrs, dev_a2, "ws2-o2", SYNTH_OUTSIDE_LAT + 0.0001, SYNTH_OUTSIDE_LON, t0 + timedelta(seconds=20))
        msgs = [ws.receive_json(), ws.receive_json(), ws.receive_json()]
        ev_types = {m["event_type"] for m in msgs}
        assert "GEOFENCE_EXIT" in ev_types
        assert "ALERT_CREATED" in ev_types

    # Now change Primary HOME to a NEW home -> old active session MUST be safely CANCELLED!
    _create_home(client, cg_hdrs, dev_a2, name="Nhà mới", max_absence_minutes=120)
    sessions = client.get(f"/api/v1/gps/absence/{dev_a2}/sessions", headers=cg_hdrs).json()
    assert len(sessions) == 1
    assert sessions[0]["status"] == "CANCELLED"
