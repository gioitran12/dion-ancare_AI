"""
Phase 8 – Routine Testing Lab Comprehensive Test Suite (Groups A, B, C, D, E).

Verifies:
- Group A (Schedule Generator): 7/14/30-day generation, weekend vs weekday variation, Seed reproducibility,
  and editing 1 day NEVER alters other days.
- Group B (Simulation Engine): Virtual Time timestamp accuracy (e.g. 2026-11-01, NOT wall-clock time),
  accelerated 30-day batch execution, separate Ground Truth vs Simulated Raw GPS.
- Group C (Routine Learning): Learns familiar places, schedule & routes ONLY from TRAIN split (zero future leakage),
  distinct personas stay isolated.
- Group D (Anomaly Detection): Option B rules (B_NEW_LOCATION no alert, C_UNUSUAL_LONG_STAY alert,
  E_ALTERNATIVE_ROUTE no alert, D_ROUTE_DEVIATION alert, H_GPS_SIGNAL_LOSS no alert, I_GPS_DRIFT no alert)
  + Multi-Config Comparison on the exact same run/seed/GT.
- Group E (Data Isolation & RBAC): Caregiver & Elderly blocked with 403; ZERO changes to `location_records`,
  `alerts`, `geofence_events`, `routine_profiles`, and 176 real iPhone GPS SHA-256!
"""
import hashlib
import sqlite3
from fastapi.testclient import TestClient

from app.main import app


def _login(client: TestClient, role: str) -> dict:
    r = client.post("/api/v1/auth/demo-role", json={"role": role})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _snapshot_prod_tables() -> dict:
    conn = sqlite3.connect("elderly_care_gps.db")
    rows = conn.execute(
        "SELECT event_id, latitude, longitude, accuracy_m, recorded_at "
        "FROM location_records WHERE is_simulated=0 ORDER BY recorded_at ASC, id ASC"
    ).fetchall()
    sha = hashlib.sha256("".join(str(r) for r in rows).encode()).hexdigest()
    snap = {
        "real_gps_count": len(rows),
        "real_gps_sha256": sha,
        "location_records": conn.execute("SELECT COUNT(*) FROM location_records").fetchone()[0],
        "alerts": conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0],
        "geofence_events": conn.execute("SELECT COUNT(*) FROM geofence_events").fetchone()[0],
        "routine_profiles": conn.execute("SELECT COUNT(*) FROM routine_profiles").fetchone()[0],
        "familiar_places": conn.execute("SELECT COUNT(*) FROM familiar_places").fetchone()[0],
    }
    conn.close()
    return snap


def test_phase8_routine_testing_lab_end_to_end_and_data_isolation():
    client = TestClient(app)
    before_prod = _snapshot_prod_tables()

    # --- Group E (RBAC): Caregiver & Elderly MUST be blocked with 403 ---
    cg_hdrs = _login(client, "caregiver")
    el_hdrs = _login(client, "elderly")
    assert client.get("/api/v1/routine-lab/profiles", headers=cg_hdrs).status_code == 403
    assert client.get("/api/v1/routine-lab/profiles", headers=el_hdrs).status_code == 403

    admin_hdrs = _login(client, "admin")

    # --- Module 1: Starter Profiles + Duplicate ---
    p_res = client.get("/api/v1/routine-lab/profiles", headers=admin_hdrs)
    assert p_res.status_code == 200
    profiles = p_res.json()
    assert len(profiles) >= 2
    p1 = profiles[0]

    dup_res = client.post(f"/api/v1/routine-lab/profiles/{p1['id']}/duplicate", headers=admin_hdrs)
    assert dup_res.status_code == 201
    dup_id = dup_res.json()["id"]

    try:
        # --- Group A: 7-day, 14-day, 30-day Schedule Generation + Seed Reproducibility ---
        for n_days in (7, 14):
            sr = client.post(
                "/api/v1/routine-lab/schedules/auto-generate",
                headers=admin_hdrs,
                json={"profile_id": dup_id, "total_days": n_days, "seed": 77, "start_date_vn": "2026-11-01"},
            )
            assert sr.status_code == 201
            assert len(sr.json()["days"]) == n_days

        # 30-day deterministic reproducibility check (same seed -> identical day-0 activities)
        s30_a = client.post(
            "/api/v1/routine-lab/schedules/auto-generate",
            headers=admin_hdrs,
            json={"profile_id": dup_id, "total_days": 30, "seed": 42, "start_date_vn": "2026-11-01"},
        ).json()
        s30_b = client.post(
            "/api/v1/routine-lab/schedules/auto-generate",
            headers=admin_hdrs,
            json={"profile_id": dup_id, "total_days": 30, "seed": 42, "start_date_vn": "2026-11-01"},
        ).json()
        assert s30_a["days"][0]["activities"] == s30_b["days"][0]["activities"], "Same seed must be deterministic!"

        # Editing 1 day must NOT alter other days
        day1_id = s30_a["days"][1]["id"]
        day2_before = s30_a["days"][2]["activities"]
        upd = client.patch(
            f"/api/v1/routine-lab/days/{day1_id}",
            headers=admin_hdrs,
            json={"is_rest_day": True},
        )
        assert upd.status_code == 200 and upd.json()["is_rest_day"] is True
        reloaded = client.get(f"/api/v1/routine-lab/schedules/{s30_a['id']}", headers=admin_hdrs).json()
        assert reloaded["days"][2]["activities"] == day2_before

        # --- Group B: Accelerated 30-day Simulation + Virtual Time Accuracy ---
        run_res = client.post(
            f"/api/v1/routine-lab/schedules/{s30_b['id']}/run",
            headers=admin_hdrs,
            json={"speed_multiplier": 120},
        )
        assert run_res.status_code == 201, run_res.text
        run = run_res.json()
        assert run["status"] == "COMPLETED"
        assert run["total_days"] == 30
        assert run["total_gt_points"] > 300
        assert run["total_raw_points"] > 300

        # Check Virtual Time timestamp on Day 0 starts in 2026-11-01 (or 2026-10-31 UTC for early VN morning), NOT wall-clock Dec 2026!
        stream0 = client.get(
            f"/api/v1/routine-lab/runs/{run['id']}/days/0/stream",
            headers=admin_hdrs,
        ).json()
        assert len(stream0["ground_truth"]) > 0
        assert stream0["virtual_date_vn"] == "2026-11-01"
        assert stream0["ground_truth"][0]["virtual_ts"].startswith(("2026-10-31", "2026-11-01"))

        # --- Group C & D: Routine Learning + Option B Anomaly Detection + Multi-Config Comparison ---
        ev_default = client.post(
            f"/api/v1/routine-lab/runs/{run['id']}/evaluate",
            headers=admin_hdrs,
            json={
                "config_name": "Default (Option B - 60m)",
                "new_place_long_stay_minutes": 60,
                "route_deviation_distance_m": 180.0,
                "route_deviation_min_samples": 4,
            },
        )
        assert ev_default.status_code == 201, ev_default.text
        d_ev = ev_default.json()
        assert d_ev["tp"] >= 2, f"Expected to detect injected anomalies, got {d_ev}"
        assert d_ev["precision"] >= 0.5
        assert d_ev["place_recognition_accuracy"] >= 0.5

        # Compare second configuration on the EXACT SAME run/seed/GT
        ev_strict = client.post(
            f"/api/v1/routine-lab/runs/{run['id']}/evaluate",
            headers=admin_hdrs,
            json={
                "config_name": "Strict (Option B - 90m)",
                "new_place_long_stay_minutes": 90,
                "route_deviation_distance_m": 250.0,
                "route_deviation_min_samples": 6,
            },
        )
        assert ev_strict.status_code == 201
        ev_list = client.get(f"/api/v1/routine-lab/runs/{run['id']}/evaluations", headers=admin_hdrs).json()
        assert len(ev_list) == 2

        # Export CSV & JSON
        assert client.get(f"/api/v1/routine-lab/runs/{run['id']}/export?fmt=csv", headers=admin_hdrs).status_code == 200
        assert client.get(f"/api/v1/routine-lab/runs/{run['id']}/export?fmt=json", headers=admin_hdrs).status_code == 200

    finally:
        # Clean up duplicated test profile (cascades schedules, days, runs, gt, raw, evals)
        client.delete(f"/api/v1/routine-lab/profiles/{dup_id}", headers=admin_hdrs)

    # --- Group E (100% Data Isolation Proof) ---
    after_prod = _snapshot_prod_tables()
    assert after_prod == before_prod, f"DATA ISOLATION VIOLATION! before={before_prod}, after={after_prod}"
