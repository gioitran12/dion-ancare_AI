"""
100% Local, Privacy-Preserving Hidden Markov Model (HMM) Map Matching + Road-Graph A* Routing Engine.
- Zero external API calls during matching: NEVER transmits personal GPS coordinates to third-party servers.
- Uses cached spatial grid index + connected OSM road graph loaded from local GeoJSON files
  in backend/app/data/road_networks/*.geojson.
- Reconstructs actual road-following geometry (matched_route_polylines) between consecutive matched
  road points using A* shortest path on the local road network so routes follow road curves & intersections
  instead of cutting diagonally across buildings.
- Elderly-Care Safety & Special-Case Rules:
  1. Off-road / Park / Courtyard / Hospital: if nearest road edge > max_snap_distance_m (default 25m),
     DO NOT force-snap; preserve original/filtered coordinate and mark OFF_ROAD_FALLBACK.
  2. Poor GPS accuracy (accuracy_m > 50m): DO NOT force-snap; mark LOW_ACCURACY_FALLBACK.
  3. Implausible detour guard: if shortest road path > 2.5 * direct distance (or > 1500m), do not draw
     a misleading road route; keep gap unrouted.
  4. No local road graph covering the area: transparently preserve input coordinates with confidence = 0.0.
"""
from collections import defaultdict
from dataclasses import dataclass, field
import heapq
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.adapters.base import FilterOutputPoint, FilterParams
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m

ROAD_NETWORK_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "road_networks"

# Main street network classes (used as unified street centerline when parallel sidewalks exist)
PRIMARY_ROAD_CLASSES = {
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
    "residential",
    "unclassified",
    "living_street",
}
SIDEWALK_OR_AUX_CLASSES = {"footway", "path", "pedestrian", "cycleway", "service", "track"}

NodeKey = Tuple[int, int]  # quantized (int(lat*1e6), int(lon*1e6))


def _node_key(lat: float, lon: float) -> NodeKey:
    return (round(lat * 1_000_000), round(lon * 1_000_000))


def _grid_cell(lat: float, lon: float) -> Tuple[int, int]:
    # ~110m grid cells for fast spatial candidate lookup
    return (math.floor(lat * 1000.0), math.floor(lon * 1000.0))


@dataclass
class RoadEdge:
    edge_id: int
    way_id: str
    road_name: str
    road_class: str
    u: NodeKey
    v: NodeKey
    u_lat: float
    u_lon: float
    v_lat: float
    v_lon: float
    length_m: float


@dataclass
class RoadSegment:
    segment_id: str
    road_name: str
    road_class: str
    coords_wgs84: List[Tuple[float, float]]


@dataclass
class LocalRoadGraph:
    segments: List[RoadSegment]
    edges: List[RoadEdge] = field(default_factory=list)
    adj: Dict[NodeKey, List[Tuple[NodeKey, float, int]]] = field(default_factory=dict)
    node_coords: Dict[NodeKey, Tuple[float, float]] = field(default_factory=dict)
    grid: Dict[Tuple[int, int], List[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.segments and not self.edges:
            self._build_index()

    def _build_index(self) -> None:
        self.edges = []
        self.adj = defaultdict(list)
        self.node_coords = {}
        self.grid = defaultdict(list)

        # Penalize motorways/trunks slightly for pedestrian/elderly preference; prefer residential/tertiary/secondary/primary
        class_weight = {
            "motorway": 2.5,
            "motorway_link": 2.0,
            "trunk": 1.35,
            "primary": 1.0,
            "secondary": 1.0,
            "tertiary": 1.0,
            "unclassified": 1.0,
            "residential": 1.0,
            "living_street": 1.0,
            "service": 1.15,
            "pedestrian": 1.05,
            "footway": 1.1,
            "cycleway": 1.05,
            "path": 1.15,
        }

        eid = 0
        for seg in self.segments:
            w_mult = class_weight.get(seg.road_class, 1.1)
            pts = seg.coords_wgs84
            for i in range(len(pts) - 1):
                a_lat, a_lon = pts[i]
                b_lat, b_lon = pts[i + 1]
                length = haversine_distance_m(a_lat, a_lon, b_lat, b_lon)
                if length < 0.2:
                    continue
                u = _node_key(a_lat, a_lon)
                v = _node_key(b_lat, b_lon)
                self.node_coords[u] = (a_lat, a_lon)
                self.node_coords[v] = (b_lat, b_lon)
                edge = RoadEdge(
                    edge_id=eid,
                    way_id=seg.segment_id,
                    road_name=seg.road_name,
                    road_class=seg.road_class,
                    u=u,
                    v=v,
                    u_lat=a_lat,
                    u_lon=a_lon,
                    v_lat=b_lat,
                    v_lon=b_lon,
                    length_m=length,
                )
                self.edges.append(edge)
                cost = length * w_mult
                self.adj[u].append((v, cost, eid))
                self.adj[v].append((u, cost, eid))

                c1 = _grid_cell(min(a_lat, b_lat), min(a_lon, b_lon))
                c2 = _grid_cell(max(a_lat, b_lat), max(a_lon, b_lon))
                for gx in range(c1[0], c2[0] + 1):
                    for gy in range(c1[1], c2[1] + 1):
                        self.grid[(gx, gy)].append(eid)
                eid += 1

    def nearby_edges(self, lat: float, lon: float) -> List[RoadEdge]:
        cx, cy = _grid_cell(lat, lon)
        seen = set()
        out: List[RoadEdge] = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for eid in self.grid.get((cx + dx, cy + dy), ()):
                    if eid not in seen:
                        seen.add(eid)
                        out.append(self.edges[eid])
        return out

    def shortest_path_between_snaps(
        self,
        edge_a: RoadEdge,
        lat_a: float,
        lon_a: float,
        edge_b: RoadEdge,
        lat_b: float,
        lon_b: float,
        max_cost_m: float = 1600.0,
    ) -> Optional[Tuple[List[Tuple[float, float]], float]]:
        """A* shortest path on the local OSM road graph between two snapped points."""
        if edge_a.edge_id == edge_b.edge_id:
            d = haversine_distance_m(lat_a, lon_a, lat_b, lon_b)
            return ([(lat_a, lon_a), (lat_b, lon_b)], d)

        # Start from both endpoints of edge_a, target both endpoints of edge_b
        d_au = haversine_distance_m(lat_a, lon_a, edge_a.u_lat, edge_a.u_lon)
        d_av = haversine_distance_m(lat_a, lon_a, edge_a.v_lat, edge_a.v_lon)
        d_bu = haversine_distance_m(lat_b, lon_b, edge_b.u_lat, edge_b.u_lon)
        d_bv = haversine_distance_m(lat_b, lon_b, edge_b.v_lat, edge_b.v_lon)

        targets: Dict[NodeKey, float] = {edge_b.u: d_bu, edge_b.v: d_bv}
        g_score: Dict[NodeKey, float] = {edge_a.u: d_au, edge_a.v: d_av}
        parent: Dict[NodeKey, Optional[NodeKey]] = {edge_a.u: None, edge_a.v: None}

        pq: List[Tuple[float, float, NodeKey]] = [
            (d_au + haversine_distance_m(edge_a.u_lat, edge_a.u_lon, lat_b, lon_b), d_au, edge_a.u),
            (d_av + haversine_distance_m(edge_a.v_lat, edge_a.v_lon, lat_b, lon_b), d_av, edge_a.v),
        ]
        heapq.heapify(pq)

        best_goal_node: Optional[NodeKey] = None
        best_total = max_cost_m
        expanded = 0

        while pq and expanded < 2500:
            f_val, g_val, curr = heapq.heappop(pq)
            if f_val > best_total:
                break
            if g_val > g_score.get(curr, float("inf")) + 1e-6:
                continue
            expanded += 1

            if curr in targets:
                total = g_val + targets[curr]
                if total < best_total:
                    best_total = total
                    best_goal_node = curr
                continue

            for nxt, edge_cost, _eid in self.adj.get(curr, ()):
                ng = g_val + edge_cost
                if ng < g_score.get(nxt, float("inf")) and ng <= best_total:
                    g_score[nxt] = ng
                    parent[nxt] = curr
                    n_lat, n_lon = self.node_coords[nxt]
                    h = haversine_distance_m(n_lat, n_lon, lat_b, lon_b)
                    if ng + h <= best_total:
                        heapq.heappush(pq, (ng + h, ng, nxt))

        if best_goal_node is None:
            return None

        # Reconstruct path
        chain: List[Tuple[float, float]] = []
        node: Optional[NodeKey] = best_goal_node
        while node is not None:
            chain.append(self.node_coords[node])
            node = parent.get(node)
        chain.reverse()

        full_coords: List[Tuple[float, float]] = [(lat_a, lon_a)]
        for pt in chain:
            if haversine_distance_m(full_coords[-1][0], full_coords[-1][1], pt[0], pt[1]) > 0.5:
                full_coords.append(pt)
        if haversine_distance_m(full_coords[-1][0], full_coords[-1][1], lat_b, lon_b) > 0.5:
            full_coords.append((lat_b, lon_b))

        true_len = sum(
            haversine_distance_m(full_coords[i - 1][0], full_coords[i - 1][1], full_coords[i][0], full_coords[i][1])
            for i in range(1, len(full_coords))
        )
        return full_coords, true_len

    @classmethod
    def from_geojson_dict(cls, data: Dict[str, Any]) -> "LocalRoadGraph":
        segs: List[RoadSegment] = []
        for idx, feat in enumerate(data.get("features", [])):
            geom = feat.get("geometry") or {}
            if geom.get("type") != "LineString":
                continue
            raw_coords = geom.get("coordinates") or []
            if len(raw_coords) < 2:
                continue
            props = feat.get("properties") or {}
            pts = [(float(c[1]), float(c[0])) for c in raw_coords]
            segs.append(
                RoadSegment(
                    segment_id=str(props.get("id", f"seg-{idx}")),
                    road_name=str(props.get("name", "Đường nội bộ")),
                    road_class=str(props.get("highway", "residential")),
                    coords_wgs84=pts,
                )
            )
        return cls(segments=segs)

    @classmethod
    def load_default_local(cls) -> "LocalRoadGraph":
        global _CACHED_DEFAULT_GRAPH, _CACHED_MTIME
        if not ROAD_NETWORK_DIR.exists():
            return cls(segments=[])
        files = sorted(ROAD_NETWORK_DIR.glob("*.geojson"))
        if not files:
            return cls(segments=[])
        sig = tuple((f.name, f.stat().st_mtime) for f in files)
        if _CACHED_DEFAULT_GRAPH is not None and _CACHED_MTIME == sig:
            return _CACHED_DEFAULT_GRAPH

        all_segs: List[RoadSegment] = []
        for fp in files:
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                all_segs.extend(cls.from_geojson_dict(data).segments)
            except Exception:
                continue
        g = cls(segments=all_segs)
        _CACHED_DEFAULT_GRAPH = g
        _CACHED_MTIME = sig
        return g


_CACHED_DEFAULT_GRAPH: Optional[LocalRoadGraph] = None
_CACHED_MTIME: Optional[Tuple[Tuple[str, float], ...]] = None


def _project_to_edge_enu(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> Tuple[float, float, float]:
    vx, vy = bx - ax, by - ay
    len2 = vx * vx + vy * vy
    t = 0.0 if len2 < 1e-9 else max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / len2))
    cx, cy = ax + t * vx, ay + t * vy
    return cx, cy, math.hypot(px - cx, py - cy)


@dataclass
class MapMatchSummary:
    points: List[FilterOutputPoint]
    matched_route_polylines: List[List[Tuple[float, float]]]
    matched_route_distance_m: float
    matched_count: int
    unmatched_count: int
    mean_confidence: float
    road_graph_available: bool
    status_note: str


def apply_local_hmm_map_matching(
    points: List[FilterOutputPoint],
    params: FilterParams,
    road_graph: Optional[LocalRoadGraph] = None,
) -> MapMatchSummary:
    if not points:
        return MapMatchSummary([], [], 0.0, 0, 0, 0.0, False, "Không có điểm GPS đầu vào.")

    graph = road_graph if road_graph is not None else LocalRoadGraph.load_default_local()
    if not graph.edges:
        untouched = [
            FilterOutputPoint(
                **{
                    **p.__dict__,
                    "note": (f"{p.note} | " if p.note else "")
                    + "Map Matching: chưa nạp dữ liệu mạng lưới đường cục bộ (giữ nguyên tọa độ, tin cậy 0%)",
                }
            )
            for p in points
        ]
        return MapMatchSummary(
            points=untouched,
            matched_route_polylines=[],
            matched_route_distance_m=0.0,
            matched_count=0,
            unmatched_count=sum(1 for p in points if not p.was_dropped),
            mean_confidence=0.0,
            road_graph_available=False,
            status_note=(
                "Chưa có file mạng lưới đường OSM cục bộ tại backend/app/data/road_networks/*.geojson "
                "(không gửi tọa độ cá nhân ra bên thứ ba). Giữ nguyên tọa độ đã lọc/gốc."
            ),
        )

    first_valid = next((p for p in points if not p.was_dropped), points[0])
    proj = LocalENUProjector(first_valid.latitude, first_valid.longitude)

    max_snap = params.map_matching_max_snap_m
    min_conf = params.map_matching_min_confidence
    beta = 18.0
    switch_penalty = 1.6

    out: List[FilterOutputPoint] = []
    matched_count = 0
    unmatched_count = 0
    confidences: List[float] = []

    # Track matched edges (or None for preserved high-accuracy courtyard/walking points)
    # (edge_or_none, lat, lon, seg_idx, accuracy_m, speed_mps, derived_speed_mps, out_idx)
    matched_chain: List[Tuple[Optional[RoadEdge], float, float, int, Optional[float], Optional[float], Optional[float], int]] = []

    prev_viterbi: Optional[List[Tuple[float, str, float, float, float, RoadEdge]]] = None
    prev_enu: Optional[Tuple[float, float]] = None

    for p in points:
        if p.was_dropped:
            out.append(p)
            continue

        px, py = proj.to_enu(p.latitude, p.longitude)

        # Safety Rule 1: Poor / indoor Wi-Fi accuracy (> 30m) -> do not force-snap onto adjacent streets
        if p.accuracy_m is not None and p.accuracy_m > 30.0:
            unmatched_count += 1
            confidences.append(0.15)
            prev_viterbi = None
            prev_enu = (px, py)
            out.append(
                FilterOutputPoint(
                    **{**p.__dict__, "note": "Map Matching: giữ nguyên do sai số GPS lớn (>30m, trong nhà/Wi-Fi)"}
                )
            )
            continue

        nearby = graph.nearby_edges(p.latitude, p.longitude)
        sigma_z = max(5.0, min(25.0, (p.accuracy_m or 10.0) * 0.8))
        candidates: List[Tuple[float, str, float, float, float, RoadEdge]] = []

        for edge in nearby:
            ax, ay = proj.to_enu(edge.u_lat, edge.u_lon)
            bx, by = proj.to_enu(edge.v_lat, edge.v_lon)
            sx, sy, dist_m = _project_to_edge_enu(px, py, ax, ay, bx, by)
            if dist_m <= max_snap:
                em_logp = -0.5 * ((dist_m / sigma_z) ** 2)
                candidates.append((em_logp, edge.way_id, sx, sy, dist_m, edge))

        # Sidewalk / Roadway Consolidation:
        # When a main street centerline is within max_snap (e.g. Pham Hung, Do Duc Duc),
        # consolidate parallel sidewalks (footway/path/service) onto the unified street centerline.
        # This prevents zig-zag jumps between sidewalk & roadway and disconnected floating dashes,
        # while still preserving footway matching inside parks/courtyards where no main road is nearby.
        primary_candidates = [c for c in candidates if c[5].road_class in PRIMARY_ROAD_CLASSES]
        if primary_candidates:
            candidates = primary_candidates

        # Safety Rule 2: Off-road / park / courtyard / hospital -> do not force-snap
        if not candidates:
            unmatched_count += 1
            confidences.append(0.0)
            prev_viterbi = None
            prev_enu = (px, py)
            out.append(
                FilterOutputPoint(
                    **{
                        **p.__dict__,
                        "note": f"Map Matching: ngoài mạng lưới đường (>{max_snap:.0f}m, công viên/sân nhà) — giữ nguyên tọa độ",
                    }
                )
            )
            continue

        # Keep top 8 closest edges per point for fast Viterbi
        candidates.sort(key=lambda item: item[4])
        candidates = candidates[:8]

        scored: List[Tuple[float, str, float, float, float, RoadEdge]] = []
        for em_logp, wid, sx, sy, dist_m, edge in candidates:
            if prev_viterbi is None or prev_enu is None:
                total_score = em_logp
            else:
                d_obs = math.hypot(px - prev_enu[0], py - prev_enu[1])
                best_prev = -1e18
                for prev_score, prev_wid, psx, psy, _pd, _pedge in prev_viterbi:
                    d_snap = math.hypot(sx - psx, sy - psy)
                    trans = -abs(d_snap - d_obs) / beta
                    if prev_wid != wid:
                        trans -= switch_penalty
                    val = prev_score + trans
                    if val > best_prev:
                        best_prev = val
                total_score = best_prev + em_logp
            scored.append((total_score, wid, sx, sy, dist_m, edge))

        scored.sort(key=lambda item: item[0], reverse=True)
        best_score, _best_wid, bx, by, best_dist, best_edge = scored[0]

        prox_conf = math.exp(-0.5 * ((best_dist / max(8.0, sigma_z)) ** 2))
        if len(scored) > 1 and scored[1][1] != best_edge.way_id:
            margin = max(0.0, best_score - scored[1][0])
            ambiguity_factor = 0.65 + 0.35 * (1.0 - math.exp(-margin))
        else:
            ambiguity_factor = 1.0
        confidence = round(min(1.0, max(0.0, prox_conf * ambiguity_factor)), 3)

        if confidence < min_conf:
            unmatched_count += 1
            confidences.append(confidence)
            prev_viterbi = scored[:4]
            prev_enu = (px, py)
            out.append(
                FilterOutputPoint(
                    **{**p.__dict__, "note": f"Map Matching: độ tin cậy thấp ({confidence:.2f}) — giữ nguyên tọa độ đo được"}
                )
            )
            continue

        m_lat, m_lon = proj.to_wgs84(bx, by)
        disp_from_raw = haversine_distance_m(p.raw_latitude, p.raw_longitude, m_lat, m_lon)
        matched_count += 1
        confidences.append(confidence)
        prev_viterbi = scored[:4]
        prev_enu = (px, py)
        matched_chain.append(
            (best_edge, m_lat, m_lon, p.segment_index, p.accuracy_m, p.speed_mps, p.derived_speed_mps, len(out))
        )

        out.append(
            FilterOutputPoint(
                event_id=p.event_id,
                recorded_at=p.recorded_at,
                raw_latitude=p.raw_latitude,
                raw_longitude=p.raw_longitude,
                latitude=m_lat,
                longitude=m_lon,
                accuracy_m=p.accuracy_m,
                speed_mps=p.speed_mps,
                quality_status=p.quality_status,
                is_outlier=p.is_outlier,
                was_modified=True,
                was_dropped=False,
                displacement_from_raw_m=round(disp_from_raw, 3),
                segment_index=p.segment_index,
                dt_sec=p.dt_sec,
                derived_speed_mps=p.derived_speed_mps,
                note=f"Map Matched: {best_edge.road_name} (cách {best_dist:.1f}m, tin cậy {int(confidence*100)}%)",
            )
        )

    # Prune isolated 1-point parallel-alley / dead-end U-turn spikes:
    # - For stationary/indoor points (effective speed < 0.8 m/s, using reported speed or derived_speed_mps):
    #   prune spurious parallel-alley bounce when detour > 30m.
    # - For moving points (effective speed >= 0.8 m/s, e.g. cycling/vehicle):
    #   do NOT misclassify as indoor; only prune extreme 1-point frontage/side-road glitches (detour > 80m).
    if len(matched_chain) >= 3:
        pruned_chain = [matched_chain[0]]
        idx = 1
        while idx < len(matched_chain) - 1:
            a = pruned_chain[-1]
            b = matched_chain[idx]
            c = matched_chain[idx + 1]
            e_a, lat_a, lon_a = a[0], a[1], a[2]
            e_b, lat_b, lon_b, _, acc_b, spd_b, der_spd_b, out_idx_b = b
            e_c, lat_c, lon_c = c[0], c[1], c[2]

            eff_speed = spd_b if spd_b is not None else der_spd_b
            is_suspect_indoor = (eff_speed is None or eff_speed < 1.5) and (acc_b is None or acc_b >= 10.0)
            detour_threshold = 30.0 if is_suspect_indoor else 80.0

            if (
                e_a is not None
                and e_b is not None
                and e_c is not None
                and e_b.way_id != e_a.way_id
                and e_b.way_id != e_c.way_id
            ):
                d_ab_dir = haversine_distance_m(lat_a, lon_a, lat_b, lon_b)
                d_bc_dir = haversine_distance_m(lat_b, lon_b, lat_c, lon_c)
                d_ac_dir = haversine_distance_m(lat_a, lon_a, lat_c, lon_c)
                sp_ab = graph.shortest_path_between_snaps(
                    e_a, lat_a, lon_a, e_b, lat_b, lon_b, max_cost_m=max(200.0, d_ab_dir * 3.0)
                )
                sp_bc = graph.shortest_path_between_snaps(
                    e_b, lat_b, lon_b, e_c, lat_c, lon_c, max_cost_m=max(200.0, d_bc_dir * 3.0)
                )
                sp_ac = graph.shortest_path_between_snaps(
                    e_a, lat_a, lon_a, e_c, lat_c, lon_c, max_cost_m=max(200.0, d_ac_dir * 3.0)
                )
                if sp_ab is not None and sp_bc is not None and sp_ac is not None:
                    detour_m = (sp_ab[1] + sp_bc[1]) - sp_ac[1]
                    if detour_m > detour_threshold:
                        reason_ctx = "do trôi GPS đứng yên/trong nhà" if is_suspect_indoor else "do nhảy đường song song khi đang di chuyển"
                        orig_p = out[out_idx_b]
                        out[out_idx_b] = FilterOutputPoint(
                            **{
                                **orig_p.__dict__,
                                "latitude": orig_p.raw_latitude,
                                "longitude": orig_p.raw_longitude,
                                "was_modified": False,
                                "displacement_from_raw_m": 0.0,
                                "note": (
                                    f"Map Matching: bỏ qua nhảy ngách song song ({e_b.road_name}, "
                                    f"độ lệch vòng +{detour_m:.0f}m {reason_ctx})"
                                ),
                            }
                        )
                        idx += 1
                        continue
            pruned_chain.append(b)
            idx += 1
        pruned_chain.append(matched_chain[-1])
        matched_chain = pruned_chain

    # Reconstruct road-following polylines via A* on local OSM road graph
    route_polylines: List[List[Tuple[float, float]]] = []
    route_dist_m = 0.0
    if len(matched_chain) >= 2:
        current_poly: List[Tuple[float, float]] = [(matched_chain[0][1], matched_chain[0][2])]
        for i in range(1, len(matched_chain)):
            e_prev, lat_a, lon_a = matched_chain[i - 1][0], matched_chain[i - 1][1], matched_chain[i - 1][2]
            e_curr, lat_b, lon_b = matched_chain[i][0], matched_chain[i][1], matched_chain[i][2]
            direct_d = haversine_distance_m(lat_a, lon_a, lat_b, lon_b)
            if direct_d < 3.0:
                continue
            # If either endpoint is a preserved high-accuracy courtyard/walk point (edge is None),
            # connect smoothly if within walking step distance (<= 85m)
            if e_prev is None or e_curr is None:
                if direct_d <= 85.0:
                    current_poly.append((lat_b, lon_b))
                    route_dist_m += direct_d
                    continue
            elif direct_d <= 900.0:
                # Allow A* to bridge across intersections cleanly while avoiding stationary U-turn loops
                max_cost = min(1500.0, max(120.0, direct_d * 2.4)) if direct_d >= 10.0 else (direct_d * 2.5 + 25.0)
                sp = graph.shortest_path_between_snaps(
                    e_prev, lat_a, lon_a, e_curr, lat_b, lon_b, max_cost_m=max_cost
                )
                if sp is not None:
                    seg_coords, seg_len = sp
                    for pt in seg_coords[1:]:
                        current_poly.append(pt)
                    route_dist_m += seg_len
                    continue
            # If no plausible road path exists, close current polyline and start new
            if len(current_poly) >= 2:
                route_polylines.append(current_poly)
            current_poly = [(lat_b, lon_b)]
        if len(current_poly) >= 2:
            route_polylines.append(current_poly)

    # Drop tiny disconnected orphan micro-fragments (< 20m) when a longer main route exists
    if len(route_polylines) > 1:
        def _poly_len(poly: List[Tuple[float, float]]) -> float:
            return sum(
                haversine_distance_m(poly[k - 1][0], poly[k - 1][1], poly[k][0], poly[k][1])
                for k in range(1, len(poly))
            )

        cleaned = [poly for poly in route_polylines if _poly_len(poly) >= 20.0]
        if cleaned:
            route_polylines = cleaned
            route_dist_m = sum(_poly_len(poly) for poly in route_polylines)

    mean_conf = round(sum(confidences) / len(confidences), 3) if confidences else 0.0
    return MapMatchSummary(
        points=out,
        matched_route_polylines=route_polylines,
        matched_route_distance_m=round(route_dist_m, 2),
        matched_count=matched_count,
        unmatched_count=unmatched_count,
        mean_confidence=mean_conf,
        road_graph_available=True,
        status_note=(
            f"Local HMM + A* Map Matching: khớp {matched_count}/{matched_count + unmatched_count} điểm "
            f"(tin cậy TB {int(mean_conf*100)}%, quãng đường theo đường bộ ~{route_dist_m:.0f}m)."
        ),
    )
