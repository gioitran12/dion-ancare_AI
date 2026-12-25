"""
Phase 2.3 Unit & Integration Tests:
- Local Privacy-Preserving HMM Map Matching on synthetic road network (strictly separated from real data).
- Elderly-Care Safety Rules: off-road park/courtyard fallback, low-accuracy fallback, parallel roads, no-graph fallback.
- Unified dual-criteria gap segmentation across History API and Analysis API.
"""
from datetime import datetime, timedelta, timezone
import math

from fastapi.testclient import TestClient

from app.adapters.base import FilterInputPoint, FilterParams
from app.services.filters.algorithms import RawGPSFilter
from app.services.map_matching.hmm_matcher import LocalRoadGraph, apply_local_hmm_map_matching
from app.utils.enu import LocalENUProjector
from tests.conftest import login_as


def _build_synthetic_parallel_roads_graph():
    """
    Synthetic 2-street parallel network (Road A at y=0m, Road B at y=22m, plus a side street at x=120m).
    Strictly synthetic for unit testing HMM parallel-road & off-road fallback behavior.
    """
    proj = LocalENUProjector(21.0285, 105.8542)
    def wgs(x, y):
        lat, lon = proj.to_wgs84(x, y)
        return [lon, lat]  # GeoJSON [lon, lat]

    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"id": "road-a", "name": "Đường A (Chính)", "highway": "residential"},
                "geometry": {"type": "LineString", "coordinates": [wgs(0, 0), wgs(200, 0)]},
            },
            {
                "type": "Feature",
                "properties": {"id": "road-b", "name": "Đường B (Song song)", "highway": "residential"},
                "geometry": {"type": "LineString", "coordinates": [wgs(0, 22), wgs(200, 22)]},
            },
        ],
    }
    return LocalRoadGraph.from_geojson_dict(geojson), proj


def test_hmm_matches_road_and_respects_offroad_and_low_accuracy():
    graph, proj = _build_synthetic_parallel_roads_graph()
    t0 = datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc)

    # 3 points walking along Road A with small noise (y ~ 2..4m),
    # 1 point in a park 60m away (off-road -> MUST NOT snap!),
    # 1 point near Road A but with poor accuracy 80m (-> MUST NOT snap!)
    raw_specs = [
        (10, 2.0, 6.0),
        (30, 3.0, 6.0),
        (50, -2.5, 6.0),
        (70, -60.0, 6.0),  # Park / off-road (> 25m from any road)
        (90, 3.0, 80.0),   # Poor accuracy (> 50m)
    ]
    inputs = []
    for i, (x, y, acc) in enumerate(raw_specs):
        lat, lon = proj.to_wgs84(x, y)
        inputs.append(FilterInputPoint(f"mm-{i}", lat, lon, t0 + timedelta(seconds=5 * i), accuracy_m=acc, speed_mps=1.2))

    params = FilterParams(map_matching_max_snap_m=25.0, map_matching_min_confidence=0.45)
    base_out = RawGPSFilter().filter_sequence(inputs, params)
    res = apply_local_hmm_map_matching(base_out, params, road_graph=graph)

    assert res.road_graph_available is True
    assert res.matched_count == 3
    assert res.unmatched_count == 2
    # Points 0, 1, 2 snapped cleanly onto Road A (y ≈ 0m)
    for idx in (0, 1, 2):
        _fx, fy = proj.to_enu(res.points[idx].latitude, res.points[idx].longitude)
        assert abs(fy) < 0.1
    # Point 3 (park, y=-60m) MUST NOT be force-snapped
    _px, py = proj.to_enu(res.points[3].latitude, res.points[3].longitude)
    assert abs(py - (-60.0)) < 0.1
    # Point 4 (accuracy 80m) MUST NOT be force-snapped
    _lx, ly = proj.to_enu(res.points[4].latitude, res.points[4].longitude)
    assert abs(ly - 3.0) < 0.1


def test_hmm_no_local_road_graph_preserves_coordinates_without_external_calls():
    t0 = datetime(2026, 12, 10, 2, 0, 0, tzinfo=timezone.utc)
    inputs = [FilterInputPoint("ng-1", 21.0285, 105.8542, t0, accuracy_m=8.0)]
    base = RawGPSFilter().filter_sequence(inputs, FilterParams())
    res = apply_local_hmm_map_matching(base, FilterParams(), road_graph=LocalRoadGraph(segments=[]))
    assert res.road_graph_available is False
    assert res.mean_confidence == 0.0
    assert res.points[0].latitude == 21.0285
    assert res.points[0].longitude == 105.8542


def test_unified_gap_segmentation_and_8_modes_api(client: TestClient):
    token = login_as(client, "caregiver", "Caregiver123!")
    hdrs = {"Authorization": f"Bearer {token}"}
    dev_id = client.post(
        "/api/v1/gps/devices",
        json={"device_name": "Phase 2.3 Gap & 8-Mode Test", "is_simulated": True},
        headers=hdrs,
    ).json()["id"]

    t0 = datetime.now(timezone.utc) - timedelta(seconds=120)
    # 2 points 5s apart, then a 45s / ~110m gap (>30s & >50m -> MUST split!), then 1 point 5s later
    pts = [
        ("g1", 21.0285, 105.8542, 0),
        ("g2", 21.02855, 105.8542, 5),
        ("g3", 21.02955, 105.8542, 50),  # dt=45s, dist ~111m -> gap!
        ("g4", 21.02960, 105.8542, 55),
    ]
    for eid, lat, lon, offset in pts:
        r = client.post(
            "/api/v1/gps/locations",
            json={
                "schema_version": 1,
                "event_id": eid,
                "device_id": dev_id,
                "source": "simulated",
                "latitude": lat,
                "longitude": lon,
                "accuracy_m": 6.0,
                "recorded_at": (t0 + timedelta(seconds=offset)).isoformat(),
            },
            headers=hdrs,
        )
        assert r.status_code == 201

    # History API must split into 2 segments and return 1 gap
    hist = client.get(f"/api/v1/gps/devices/{dev_id}/locations/history?mode=filtered", headers=hdrs).json()
    assert len(hist["segments"]) == 2
    assert len(hist["gaps"]) == 1
    assert hist["gaps"][0]["gap_seconds"] == 45.0

    # Analysis API supports all 8 comparison modes
    modes_8 = [
        "raw",
        "phase1_rules",
        "kalman_standard",
        "kalman_adaptive",
        "kalman_adaptive_drift",
        "map_matching",
        "kalman_adaptive_map_matching",
        "kalman_adaptive_drift_map_matching",
    ]
    comp = client.post(
        "/api/v1/gps/analysis/compare",
        json={"device_id": dev_id, "algorithms": modes_8},
        headers=hdrs,
    )
    assert comp.status_code == 200, comp.text
    body = comp.json()
    assert set(body["results"].keys()) == set(modes_8)
    assert len(body["results"]["raw"]["segments"]) == 2
