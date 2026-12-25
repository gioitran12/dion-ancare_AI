"""
Phase 2.4 – External GPS Dataset Import (GPX / CSV / JSON) & Stateless Analysis Tests.
"""
import json
import sqlite3


SAMPLE_GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Test">
  <trk>
    <name>Sample Hanoi Trace</name>
    <trkseg>
      <trkpt lat="21.01100" lon="105.78700"><ele>12.5</ele><time>2026-12-10T01:00:00Z</time></trkpt>
      <trkpt lat="21.01120" lon="105.78720"><ele>12.8</ele><time>2026-12-10T01:00:05Z</time></trkpt>
      <trkpt lat="21.01140" lon="105.78740"><ele>13.0</ele><time>2026-12-10T01:00:10Z</time></trkpt>
      <trkpt lat="999.0" lon="105.78750"><time>2026-12-10T01:00:15Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""

SAMPLE_CSV = """recorded_at,latitude,longitude,altitude_m
2026-12-10T01:00:10Z,21.01140,105.78740,13.0
2026-12-10T01:00:00Z,21.01100,105.78700,12.5
2026-12-10T01:00:05Z,21.01120,105.78720,12.8
2026-12-10T01:00:05Z,21.01120,105.78720,12.8
"""


def _login_caregiver(client):
    res = client.post("/api/v1/auth/demo-role", json={"role": "caregiver"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _count_location_records(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM location_records").fetchone()[0]
    finally:
        conn.close()


def test_external_gpx_parse_compare_export_and_db_isolation(client, test_db_path):
    headers = _login_caregiver(client)
    before_count = _count_location_records(test_db_path)

    res_parse = client.post(
        "/api/v1/gps/analysis/external/parse",
        headers=headers,
        files={"file": ("sample_hanoi.gpx", SAMPLE_GPX.encode("utf-8"), "application/gpx+xml")},
    )
    assert res_parse.status_code == 200, res_parse.text
    parsed = res_parse.json()
    assert parsed["file_format"] == "gpx"
    assert parsed["total_raw_points"] == 4
    assert parsed["valid_points_count"] == 3
    assert parsed["rejected_points_count"] == 1
    assert parsed["missing_accuracy_count"] == 3
    assert parsed["missing_speed_count"] == 3
    assert parsed["records"][0]["accuracy_m"] is None
    assert parsed["records"][0]["speed_mps"] is None
    assert parsed["records"][1]["derived_speed_mps"] is not None

    algos = [
        "raw",
        "phase1_rules",
        "moving_average",
        "median",
        "kalman_standard",
        "kalman_adaptive",
        "kalman_adaptive_drift",
        "map_matching",
        "kalman_adaptive_map_matching",
    ]
    res_cmp = client.post(
        "/api/v1/gps/analysis/external/compare",
        headers=headers,
        json={"dataset_name": "sample_hanoi.gpx", "records": parsed["records"], "algorithms": algos},
    )
    assert res_cmp.status_code == 200, res_cmp.text
    cmp_data = res_cmp.json()
    assert cmp_data["record_count"] == 3
    assert set(cmp_data["results"].keys()) == set(algos)

    res_exp = client.post(
        "/api/v1/gps/analysis/external/export",
        headers=headers,
        json={"dataset_name": "sample_hanoi.gpx", "records": parsed["records"], "algorithms": ["raw"], "format": "csv"},
    )
    assert res_exp.status_code == 200
    assert "raw_latitude" in res_exp.text

    after_count = _count_location_records(test_db_path)
    assert after_count == before_count


def test_external_csv_and_json_sorting_and_duplicate_detection(client):
    headers = _login_caregiver(client)

    res_csv = client.post(
        "/api/v1/gps/analysis/external/parse",
        headers=headers,
        files={"file": ("trace.csv", SAMPLE_CSV.encode("utf-8"), "text/csv")},
    )
    assert res_csv.status_code == 200
    d_csv = res_csv.json()
    assert d_csv["valid_points_count"] == 4
    assert d_csv["out_of_order_count"] == 1
    assert d_csv["duplicate_timestamps_count"] == 1
    times = [r["recorded_at"] for r in d_csv["records"]]
    assert times == sorted(times)

    payload_json = json.dumps(
        {
            "records": [
                {"latitude": 21.01, "longitude": 105.78, "recorded_at": "2026-12-10T01:00:00Z"},
                {"latitude": 21.0102, "longitude": 105.7802, "recorded_at": "2026-12-10T01:00:05Z"},
            ]
        }
    )
    res_json = client.post(
        "/api/v1/gps/analysis/external/parse",
        headers=headers,
        files={"file": ("trace.json", payload_json.encode("utf-8"), "application/json")},
    )
    assert res_json.status_code == 200
    assert res_json.json()["file_format"] == "json"
    assert res_json.json()["valid_points_count"] == 2
