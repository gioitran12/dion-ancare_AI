"""
Modular Routing Provider Interface for GPS Scenario Builder (Phase 5 / 5.1).

Coordinate System Contract:
- Backend internal & API: (latitude, longitude) WGS84 degrees.
- GeoJSON / OSRM wire format: [longitude, latitude].
- Local metric projections (snap, perpendicular distance, edge split): Local ENU meters.

Providers:
1. LocalOSMAStarRoutingProvider:
   - Uses bundled local OpenStreetMap GeoJSON road graphs + pedestrian/vehicle road-class rules.
   - Snaps waypoints to exact projected points on eligible road edges (splitting edges dynamically,
     NEVER jumping to distant graph vertices or cutting across lakes/buildings).
   - 100% free, zero API keys, instant, offline-safe.
2. OSRMRoutingProvider:
   - Uses official FOSSGIS OpenStreetMap profile-specific OSRM routers (free, open-source,
     worldwide OSM coverage, zero API keys):
       * walking/stationary -> routed-foot (footway, pedestrian, path, residential, steps, parks)
       * cycling            -> routed-bike
       * motorbike/car      -> routed-car
   - Extracts exact per-leg OSM geometries & waypoint snap distances.
   - Rejects waypoints snapped > MAX_SNAP_DIST_M from valid roads (returns NO_ROUTE).
   - NEVER silently substitutes straight lines on failure!
"""
from abc import ABC, abstractmethod
import heapq
import json
import math
import urllib.request
from typing import Dict, List, Optional, Set, Tuple

from app.schemas.scenario import (
    MovementProfile,
    RouteAlternativeResponse,
    RouteSnapResponse,
    WaypointSchema,
)
from app.services.map_matching.hmm_matcher import LocalRoadGraph, RoadEdge
from app.utils.enu import LocalENUProjector
from app.utils.geo import haversine_distance_m


# Road-class weight multipliers per movement profile (None = prohibited/excluded)
PROFILE_ROAD_WEIGHTS: Dict[MovementProfile, Dict[str, Optional[float]]] = {
    "walking": {
        "residential": 1.00,
        "living_street": 1.00,
        "unclassified": 1.02,
        "tertiary": 1.02,
        "tertiary_link": 1.08,
        "secondary": 1.05,
        "secondary_link": 1.10,
        "pedestrian": 1.02,
        "path": 1.10,
        "footway": 1.15,
        "steps": 1.22,
        "service": 1.25,
        "track": 1.20,
        "cycleway": 1.18,
        "primary": 1.30,
        "primary_link": 1.35,
        "trunk": None,
        "trunk_link": None,
        "motorway": None,
        "motorway_link": None,
    },
    "stationary": {
        "residential": 1.00,
        "living_street": 1.00,
        "unclassified": 1.02,
        "tertiary": 1.02,
        "secondary": 1.05,
        "pedestrian": 1.02,
        "path": 1.10,
        "footway": 1.15,
        "steps": 1.22,
        "service": 1.25,
        "track": 1.20,
        "cycleway": 1.18,
        "primary": 1.30,
        "trunk": None,
        "motorway": None,
    },
    "cycling": {
        "cycleway": 0.90,
        "residential": 1.00,
        "living_street": 1.00,
        "unclassified": 1.05,
        "tertiary": 1.05,
        "tertiary_link": 1.10,
        "secondary": 1.15,
        "secondary_link": 1.20,
        "primary": 1.30,
        "path": 1.10,
        "service": 1.15,
        "pedestrian": 1.20,
        "footway": 1.35,
        "track": 1.20,
        "steps": None,
        "trunk": None,
        "motorway": None,
        "motorway_link": None,
    },
    "motorbike": {
        "primary": 1.00,
        "primary_link": 1.05,
        "secondary": 1.00,
        "secondary_link": 1.05,
        "tertiary": 1.00,
        "tertiary_link": 1.05,
        "residential": 1.05,
        "unclassified": 1.05,
        "living_street": 1.15,
        "service": 1.25,
        "trunk": 1.05,
        "trunk_link": 1.10,
        "motorway": None,
        "footway": None,
        "pedestrian": None,
        "path": None,
        "steps": None,
        "cycleway": None,
    },
    "car": {
        "motorway": 0.95,
        "motorway_link": 1.00,
        "trunk": 1.00,
        "trunk_link": 1.05,
        "primary": 1.00,
        "primary_link": 1.05,
        "secondary": 1.00,
        "secondary_link": 1.05,
        "tertiary": 1.05,
        "tertiary_link": 1.10,
        "residential": 1.15,
        "unclassified": 1.15,
        "living_street": 1.30,
        "service": 1.35,
        "footway": None,
        "pedestrian": None,
        "path": None,
        "steps": None,
        "cycleway": None,
    },
}


def _road_weight_for_profile(road_class: str, profile: MovementProfile) -> Optional[float]:
    table = PROFILE_ROAD_WEIGHTS.get(profile, PROFILE_ROAD_WEIGHTS["walking"])
    if road_class in table:
        return table[road_class]
    # Unknown highway class: conservative default for walking/cycling, exclude if clearly highway-only
    return 1.25


def _project_point_to_segment_enu(
    lat: float,
    lon: float,
    a_lat: float,
    a_lon: float,
    b_lat: float,
    b_lon: float,
) -> Tuple[float, float, float, float]:
    """
    Project (lat, lon) onto segment A->B using Local ENU meters.
    Returns (snap_lat, snap_lon, dist_m, frac_t in [0, 1]).
    """
    proj = LocalENUProjector(a_lat, a_lon)
    px, py = proj.to_enu(lat, lon)
    bx, by = proj.to_enu(b_lat, b_lon)
    seg_len2 = bx * bx + by * by
    if seg_len2 < 1e-9:
        return a_lat, a_lon, math.hypot(px, py), 0.0
    t = max(0.0, min(1.0, (px * bx + py * by) / seg_len2))
    cx, cy = t * bx, t * by
    dist_m = math.hypot(px - cx, py - cy)
    snap_lat, snap_lon = proj.to_wgs84(cx, cy)
    return snap_lat, snap_lon, dist_m, t


def _douglas_peucker(pts: List[Tuple[float, float]], eps_m: float) -> List[Tuple[float, float]]:
    if len(pts) <= 2:
        return pts

    max_d = -1.0
    idx = 0
    for i in range(1, len(pts) - 1):
        _, _, d, _ = _project_point_to_segment_enu(
            pts[i][0], pts[i][1], pts[0][0], pts[0][1], pts[-1][0], pts[-1][1]
        )
        if d > max_d:
            max_d = d
            idx = i
    if max_d > eps_m:
        left = _douglas_peucker(pts[: idx + 1], eps_m)
        right = _douglas_peucker(pts[idx:], eps_m)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def _polyline_length_m(pts: List[Tuple[float, float]]) -> float:
    total = 0.0
    for i in range(1, len(pts)):
        total += haversine_distance_m(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])
    return round(total, 2)


def _dedupe_consecutive(pts: List[Tuple[float, float]], min_gap_m: float = 0.25) -> List[Tuple[float, float]]:
    if not pts:
        return []
    out = [pts[0]]
    for p in pts[1:]:
        if haversine_distance_m(out[-1][0], out[-1][1], p[0], p[1]) >= min_gap_m:
            out.append(p)
    if len(out) == 1 and len(pts) > 1:
        out.append(pts[-1])
    return out


def _clean_intersection_jogs(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """
    Preserve 100% of real OSM road vertices and street corners (NEVER cut corners!),
    removing only true back-and-forth hairpin spikes (fold-back angle > ~152 deg on <= 12m stub).
    """
    cleaned = _dedupe_consecutive(pts, min_gap_m=0.4)
    if len(cleaned) <= 2:
        return cleaned

    for _ in range(2):
        if len(cleaned) <= 2:
            break
        nxt: List[Tuple[float, float]] = [cleaned[0]]
        i = 1
        while i < len(cleaned) - 1:
            a = nxt[-1]
            b = cleaned[i]
            c = cleaned[i + 1]
            proj = LocalENUProjector(b[0], b[1])
            ax, ay = proj.to_enu(a[0], a[1])
            cx, cy = proj.to_enu(c[0], c[1])
            d1 = math.hypot(ax, ay)
            d2 = math.hypot(cx, cy)
            if d1 > 0.1 and d2 > 0.1:
                cos_angle = (ax * cx + ay * cy) / (d1 * d2)
                # Strictly remove ONLY near-180° fold-back spikes (>152° on <= 12m stub); never touch 90° corners!
                if cos_angle > 0.88 and min(d1, d2) <= 12.0:
                    i += 1
                    continue
            nxt.append(b)
            i += 1
        nxt.append(cleaned[-1])
        cleaned = _dedupe_consecutive(nxt, min_gap_m=0.4)

    return cleaned


class RoutingProviderInterface(ABC):
    provider_name: str = "abstract"

    @abstractmethod
    def route(
        self,
        waypoints: List[WaypointSchema],
        movement_profile: MovementProfile,
        freehand: bool = False,
        request_alternatives: bool = True,
    ) -> RouteSnapResponse:
        """Compute road-following geometry for waypoints. Must NEVER silently return straight lines on error."""


class LocalOSMAStarRoutingProvider(RoutingProviderInterface):
    """
    Local OpenStreetMap A* Router built on LocalRoadGraph (loaded dynamically from
    backend/app/data/road_networks/*.geojson).
    Features:
    - Profile-aware road-class filtering & pedestrian prioritization.
    - Exact ENU edge-projection waypoint snapping (dynamic edge splitting).
    - Alternative routes via edge-penalty re-routing.
    """

    provider_name = "local_osm_astar"
    MAX_SNAP_DIST_M = 85.0

    def __init__(self, road_graph: Optional[LocalRoadGraph] = None):
        self.graph = road_graph or LocalRoadGraph.load_default_local()
        self._adj: Dict[int, List[Tuple[int, float, int, str]]] = {}
        self._nodes: List[Tuple[float, float]] = []
        self._edges: List[Tuple[int, int, float, str, int]] = []  # (u, v, length_m, road_class, edge_idx)
        self._edge_grid: Dict[Tuple[int, int], List[int]] = {}
        self._build_node_graph()

    def _build_node_graph(self) -> None:
        if not self.graph or not self.graph.edges:
            return
        coord_to_id: Dict[Tuple[int, int], int] = {}

        def get_node(lat: float, lon: float) -> int:
            key = (round(lat * 1e6), round(lon * 1e6))
            nid = coord_to_id.get(key)
            if nid is None:
                nid = len(self._nodes)
                coord_to_id[key] = nid
                self._nodes.append((lat, lon))
                self._adj[nid] = []
            return nid

        for edge in self.graph.edges:
            u = get_node(edge.u_lat, edge.u_lon)
            v = get_node(edge.v_lat, edge.v_lon)
            if u == v:
                continue
            d = edge.length_m if edge.length_m > 0.1 else haversine_distance_m(
                edge.u_lat, edge.u_lon, edge.v_lat, edge.v_lon
            )
            if d <= 0.1:
                continue
            eidx = len(self._edges)
            self._edges.append((u, v, d, edge.road_class, eidx))
            self._adj[u].append((v, d, eidx, edge.road_class))
            self._adj[v].append((u, d, eidx, edge.road_class))

            # Spatial grid (~110m cells) for fast edge-projection snapping
            c_min_lat = math.floor(min(edge.u_lat, edge.v_lat) * 1000.0)
            c_max_lat = math.floor(max(edge.u_lat, edge.v_lat) * 1000.0)
            c_min_lon = math.floor(min(edge.u_lon, edge.v_lon) * 1000.0)
            c_max_lon = math.floor(max(edge.u_lon, edge.v_lon) * 1000.0)
            for clat in range(c_min_lat, c_max_lat + 1):
                for clon in range(c_min_lon, c_max_lon + 1):
                    self._edge_grid.setdefault((clat, clon), []).append(eidx)

    def _snap_to_nearest_edge(
        self, lat: float, lon: float, profile: MovementProfile
    ) -> Optional[Tuple[int, float, float, float, float]]:
        """
        Find closest eligible road edge to (lat, lon) via ENU perpendicular projection.
        Returns (edge_idx, snap_lat, snap_lon, snap_dist_m, frac_t) or None.
        """
        c_lat = math.floor(lat * 1000.0)
        c_lon = math.floor(lon * 1000.0)
        candidate_edges: Set[int] = set()
        for dlat in (-1, 0, 1):
            for dlon in (-1, 0, 1):
                for eidx in self._edge_grid.get((c_lat + dlat, c_lon + dlon), ()):
                    candidate_edges.add(eidx)

        best: Optional[Tuple[int, float, float, float, float]] = None
        best_score = float("inf")
        for eidx in candidate_edges:
            u, v, _, rclass, _ = self._edges[eidx]
            w_mult = _road_weight_for_profile(rclass, profile)
            if w_mult is None:
                continue
            ulat, ulon = self._nodes[u]
            vlat, vlon = self._nodes[v]
            slat, slon, dist_m, frac_t = _project_point_to_segment_enu(lat, lon, ulat, ulon, vlat, vlon)
            if dist_m > self.MAX_SNAP_DIST_M:
                continue
            # Slight preference for pedestrian paths when distances are nearly equal
            score = dist_m * (0.95 if w_mult <= 1.0 else 1.0)
            if score < best_score:
                best_score = score
                best = (eidx, slat, slon, dist_m, frac_t)
        return best

    def _astar_edge_to_edge(
        self,
        start_snap: Tuple[int, float, float, float, float],
        goal_snap: Tuple[int, float, float, float, float],
        profile: MovementProfile,
        penalized_edges: Optional[Set[int]] = None,
    ) -> Tuple[Optional[List[Tuple[float, float]]], Set[int]]:
        """
        Run A* between two dynamically-split edge-projected points!
        Virtual node -1 = start_snap, virtual node -2 = goal_snap.
        """
        s_eidx, s_lat, s_lon, _, s_t = start_snap
        g_eidx, g_lat, g_lon, _, g_t = goal_snap

        # Same edge shortcut: direct segment along the exact OSM road edge
        if s_eidx == g_eidx:
            return _dedupe_consecutive([(s_lat, s_lon), (g_lat, g_lon)]), {s_eidx}

        su, sv, sd, s_rc, _ = self._edges[s_eidx]
        gu, gv, gd, g_rc, _ = self._edges[g_eidx]
        s_w = _road_weight_for_profile(s_rc, profile) or 1.0
        g_w = _road_weight_for_profile(g_rc, profile) or 1.0

        START_ID = -1
        GOAL_ID = -2

        # Virtual adjacency for start and goal
        extra_adj: Dict[int, List[Tuple[int, float, int, str]]] = {
            START_ID: [
                (su, max(0.05, sd * s_t), s_eidx, s_rc),
                (sv, max(0.05, sd * (1.0 - s_t)), s_eidx, s_rc),
            ],
            gu: [(GOAL_ID, max(0.05, gd * g_t), g_eidx, g_rc)],
            gv: [(GOAL_ID, max(0.05, gd * (1.0 - g_t)), g_eidx, g_rc)],
        }

        def node_coord(nid: int) -> Tuple[float, float]:
            if nid == START_ID:
                return (s_lat, s_lon)
            if nid == GOAL_ID:
                return (g_lat, g_lon)
            return self._nodes[nid]

        pen = penalized_edges or set()
        open_heap: List[Tuple[float, float, int]] = [(0.0, 0.0, START_ID)]
        g_score: Dict[int, float] = {START_ID: 0.0}
        came_from: Dict[int, Tuple[int, int]] = {}
        visited: Set[int] = set()

        while open_heap:
            _, g_curr, u = heapq.heappop(open_heap)
            if u in visited:
                continue
            visited.add(u)
            if u == GOAL_ID:
                path_nodes: List[Tuple[float, float]] = [node_coord(u)]
                used_edges: Set[int] = set()
                cur = u
                while cur in came_from:
                    prev, eidx = came_from[cur]
                    used_edges.add(eidx)
                    path_nodes.append(node_coord(prev))
                    cur = prev
                path_nodes.reverse()
                return _dedupe_consecutive(path_nodes), used_edges

            neighbors: List[Tuple[int, float, int, str]] = []
            if u in extra_adj:
                neighbors.extend(extra_adj[u])
            if u >= 0:
                neighbors.extend(self._adj.get(u, ()))

            for v, dist_m, eidx, rclass in neighbors:
                if v in visited:
                    continue
                w_mult = _road_weight_for_profile(rclass, profile)
                if w_mult is None:
                    continue
                weight = dist_m * w_mult * (2.6 if eidx in pen else 1.0)
                tentative_g = g_curr + weight
                if tentative_g < g_score.get(v, float("inf")):
                    g_score[v] = tentative_g
                    came_from[v] = (u, eidx)
                    vlat, vlon = node_coord(v)
                    # Admissible heuristic: 0.90 * straight-line distance (matches min road weight 0.90)
                    h = 0.90 * haversine_distance_m(vlat, vlon, g_lat, g_lon)
                    heapq.heappush(open_heap, (tentative_g + h, tentative_g, v))

        return None, set()

    def _route_once(
        self,
        waypoints: List[WaypointSchema],
        profile: MovementProfile,
        penalized: Optional[Set[int]] = None,
    ) -> Tuple[Optional[List[List[Tuple[float, float]]]], Set[int], List[float], List[Tuple[float, float]], Optional[str]]:
        if not self._edges:
            return None, set(), [], [], "Mạng lưới đường OSM cục bộ chưa được nạp."

        snaps: List[Tuple[int, float, float, float, float]] = []
        snap_dists: List[float] = []
        snap_coords: List[Tuple[float, float]] = []
        for idx, wp in enumerate(waypoints):
            snap = self._snap_to_nearest_edge(wp.latitude, wp.longitude, profile)
            if snap is None:
                return (
                    None,
                    set(),
                    [],
                    [],
                    f"Điểm #{idx + 1} nằm ngoài phạm vi đường hợp lệ trên mạng lưới OSM cục bộ (> {int(self.MAX_SNAP_DIST_M)}m).",
                )
            snaps.append(snap)
            snap_dists.append(round(snap[3], 2))
            snap_coords.append((round(snap[1], 7), round(snap[2], 7)))

        seg_geoms: List[List[Tuple[float, float]]] = []
        all_used: Set[int] = set()
        for i in range(len(snaps) - 1):
            path, used = self._astar_edge_to_edge(snaps[i], snaps[i + 1], profile, penalized)
            if not path or len(path) < 2:
                return (
                    None,
                    set(),
                    snap_dists,
                    snap_coords,
                    f"Không tìm thấy đường đi liên thông phù hợp ({profile}) giữa điểm #{i + 1} và điểm #{i + 2}.",
                )
            seg_geoms.append(path)
            all_used |= used
        return seg_geoms, all_used, snap_dists, snap_coords, None

    def route(
        self,
        waypoints: List[WaypointSchema],
        movement_profile: MovementProfile,
        freehand: bool = False,
        request_alternatives: bool = True,
    ) -> RouteSnapResponse:
        if len(waypoints) < 2:
            return RouteSnapResponse(
                status="NO_ROUTE",
                provider_used=self.provider_name,
                message="Cần ít nhất 2 điểm để tìm tuyến đường giao thông.",
            )

        effective_wps = waypoints
        if freehand and len(waypoints) > 10:
            raw_pts = [(w.latitude, w.longitude) for w in waypoints]
            simp = _douglas_peucker(raw_pts, eps_m=14.0)
            if len(simp) > 35:
                step = max(1, len(simp) // 30)
                simp = simp[::step] + ([simp[-1]] if simp[-1] != simp[::step][-1] else [])
            effective_wps = [
                WaypointSchema(order=i, latitude=p[0], longitude=p[1])
                for i, p in enumerate(simp)
            ]

        seg_geoms, used_edges, snap_dists, snap_coords, err = self._route_once(effective_wps, movement_profile)
        if err or not seg_geoms:
            return RouteSnapResponse(
                status="NO_ROUTE",
                provider_used=self.provider_name,
                message=err or "Không tìm được tuyến đường phù hợp trên mạng lưới OSM cục bộ.",
            )

        def build_alt(idx: int, label: str, sgeoms: List[List[Tuple[float, float]]]) -> RouteAlternativeResponse:
            merged: List[Tuple[float, float]] = []
            cleaned_sgeoms: List[List[Tuple[float, float]]] = []
            seg_dists: List[float] = []
            for sg in sgeoms:
                csg = _clean_intersection_jogs(sg)
                cleaned_sgeoms.append(csg)
                seg_dists.append(_polyline_length_m(csg))
                if not merged:
                    merged.extend(csg)
                else:
                    merged.extend(csg[1:] if len(csg) > 1 else csg)
            merged = _clean_intersection_jogs(merged)
            return RouteAlternativeResponse(
                route_index=idx,
                label=label,
                geometry=merged,
                total_distance_m=round(sum(seg_dists), 2),
                segment_distances_m=seg_dists,
                segment_geometries=cleaned_sgeoms,
            )

        primary = build_alt(0, "Tuyến chính (OSM cục bộ)", seg_geoms)
        alternatives = [primary]

        if request_alternatives and len(used_edges) >= 4:
            alt_geoms, _, _, _, alt_err = self._route_once(effective_wps, movement_profile, penalized=used_edges)
            if not alt_err and alt_geoms:
                alt = build_alt(1, "Tuyến thay thế (OSM cục bộ)", alt_geoms)
                if abs(alt.total_distance_m - primary.total_distance_m) >= 5.0 or len(alt.geometry) != len(primary.geometry):
                    alternatives.append(alt)

        max_snap = max(snap_dists) if snap_dists else 0.0
        return RouteSnapResponse(
            status="ROUTED",
            provider_used=self.provider_name,
            message=(
                f"Đã bám đường OSM cục bộ ({movement_profile}) thành công: "
                f"{primary.total_distance_m:.0f} m (sai số snap tối đa {max_snap:.1f} m)."
            ),
            geometry=primary.geometry,
            total_distance_m=primary.total_distance_m,
            segment_distances_m=primary.segment_distances_m,
            segment_geometries=primary.segment_geometries,
            waypoint_snap_distances_m=snap_dists,
            snapped_waypoints=snap_coords,
            alternatives=alternatives,
        )


class OSRMRoutingProvider(RoutingProviderInterface):
    """
    Official FOSSGIS OpenStreetMap Profile-Specific OSRM Router (free, open-source, worldwide, no API key):
      - walking / stationary -> http://routing.openstreetmap.de/routed-foot/route/v1/foot
      - cycling              -> http://routing.openstreetmap.de/routed-bike/route/v1/bike
      - motorbike / car      -> http://routing.openstreetmap.de/routed-car/route/v1/driving
    Extracts exact per-leg geometries & waypoint snap distances.
    Rejects snaps > MAX_SNAP_DIST_M (returns NO_ROUTE, NEVER silently draws straight lines).
    """

    provider_name = "osrm_fossgis_osm"
    MAX_SNAP_DIST_M = 150.0

    PROFILE_ENDPOINTS: Dict[MovementProfile, str] = {
        "walking": "http://routing.openstreetmap.de/routed-foot/route/v1/foot",
        "stationary": "http://routing.openstreetmap.de/routed-foot/route/v1/foot",
        "cycling": "http://routing.openstreetmap.de/routed-bike/route/v1/bike",
        "motorbike": "http://routing.openstreetmap.de/routed-car/route/v1/driving",
        "car": "http://routing.openstreetmap.de/routed-car/route/v1/driving",
    }

    def route(
        self,
        waypoints: List[WaypointSchema],
        movement_profile: MovementProfile,
        freehand: bool = False,
        request_alternatives: bool = True,
    ) -> RouteSnapResponse:
        if len(waypoints) < 2:
            return RouteSnapResponse(
                status="NO_ROUTE",
                provider_used=self.provider_name,
                message="Cần ít nhất 2 điểm để tìm tuyến đường giao thông.",
            )

        effective_wps = waypoints
        if freehand and len(waypoints) > 12:
            raw_pts = [(w.latitude, w.longitude) for w in waypoints]
            simp = _douglas_peucker(raw_pts, eps_m=15.0)
            if len(simp) > 35:
                step = max(1, len(simp) // 30)
                simp = simp[::step] + ([simp[-1]] if simp[-1] != simp[::step][-1] else [])
            effective_wps = [
                WaypointSchema(order=i, latitude=p[0], longitude=p[1])
                for i, p in enumerate(simp)
            ]

        base_url = self.PROFILE_ENDPOINTS.get(movement_profile, self.PROFILE_ENDPOINTS["walking"])
        # GeoJSON / OSRM wire order: lon,lat
        coords = ";".join(f"{w.longitude:.6f},{w.latitude:.6f}" for w in effective_wps)
        alt_flag = "true" if (request_alternatives and len(effective_wps) == 2) else "false"
        url = f"{base_url}/{coords}?overview=full&geometries=geojson&steps=true&alternatives={alt_flag}"

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ElderlyCareGPS-ScenarioBuilder/1.1"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            return RouteSnapResponse(
                status="PROVIDER_UNAVAILABLE",
                provider_used=self.provider_name,
                message=f"OSRM OpenStreetMap Provider không khả dụng ({type(exc).__name__}). Không tự nối đường thẳng.",
            )

        if data.get("code") != "Ok" or not data.get("routes"):
            return RouteSnapResponse(
                status="NO_ROUTE",
                provider_used=self.provider_name,
                message=f"OSRM không tìm được tuyến đường hợp lệ ({data.get('code', 'NO_ROUTE')}).",
            )

        raw_wps = data.get("waypoints", [])
        snap_dists = [round(float(w.get("distance", 0.0)), 2) for w in raw_wps]
        snap_coords = [
            (round(float(w["location"][1]), 7), round(float(w["location"][0]), 7))
            for w in raw_wps
            if isinstance(w.get("location"), list) and len(w["location"]) >= 2
        ]
        if snap_dists and max(snap_dists) > self.MAX_SNAP_DIST_M:
            bad_idx = snap_dists.index(max(snap_dists)) + 1
            return RouteSnapResponse(
                status="NO_ROUTE",
                provider_used=self.provider_name,
                message=(
                    f"Điểm #{bad_idx} cách đường hợp lệ quá xa ({max(snap_dists):.0f} m > {int(self.MAX_SNAP_DIST_M)} m). "
                    "Vui lòng đặt điểm gần đường đi bộ / giao thông."
                ),
                waypoint_snap_distances_m=snap_dists,
                snapped_waypoints=snap_coords,
            )

        alts: List[RouteAlternativeResponse] = []
        for idx, r in enumerate(data["routes"]):
            # Convert GeoJSON [lon, lat] -> Backend (lat, lon) and clean intersection micro-jogs
            full_geom = _clean_intersection_jogs([(float(c[1]), float(c[0])) for c in r["geometry"]["coordinates"]])
            legs = r.get("legs", [])
            seg_dists: List[float] = []
            seg_geoms: List[List[Tuple[float, float]]] = []
            for leg in legs:
                seg_dists.append(round(float(leg.get("distance", 0.0)), 2))
                leg_pts: List[Tuple[float, float]] = []
                for step in leg.get("steps", []):
                    sc = step.get("geometry", {}).get("coordinates", [])
                    for c in sc:
                        leg_pts.append((float(c[1]), float(c[0])))
                leg_pts = _clean_intersection_jogs(leg_pts)
                if len(leg_pts) >= 2:
                    seg_geoms.append(leg_pts)
            if not seg_geoms:
                seg_geoms = [full_geom]

            alts.append(
                RouteAlternativeResponse(
                    route_index=idx,
                    label=f"OSM Foot/Road Tuyến #{idx + 1}",
                    geometry=full_geom,
                    total_distance_m=round(float(r.get("distance", _polyline_length_m(full_geom))), 2),
                    segment_distances_m=seg_dists if seg_dists else [_polyline_length_m(full_geom)],
                    segment_geometries=seg_geoms,
                )
            )

        primary = alts[0]
        max_snap = max(snap_dists) if snap_dists else 0.0
        return RouteSnapResponse(
            status="ROUTED",
            provider_used=self.provider_name,
            message=(
                f"Đã bám đường OpenStreetMap ({movement_profile}) qua FOSSGIS OSRM: "
                f"{primary.total_distance_m:.0f} m (snap tối đa {max_snap:.1f} m)."
            ),
            geometry=primary.geometry,
            total_distance_m=primary.total_distance_m,
            segment_distances_m=primary.segment_distances_m,
            segment_geometries=primary.segment_geometries,
            waypoint_snap_distances_m=snap_dists,
            snapped_waypoints=snap_coords,
            alternatives=alts,
        )


def resolve_route(
    waypoints: List[WaypointSchema],
    movement_profile: MovementProfile,
    provider: str = "auto",
    freehand: bool = False,
    request_alternatives: bool = True,
) -> RouteSnapResponse:
    if provider == "osrm":
        return OSRMRoutingProvider().route(waypoints, movement_profile, freehand, request_alternatives)
    if provider == "local_osm":
        return LocalOSMAStarRoutingProvider().route(waypoints, movement_profile, freehand, request_alternatives)

    # auto: try instant offline-safe Local OSM A* first; if outside local coverage, use FOSSGIS OSM OSRM
    local_res = LocalOSMAStarRoutingProvider().route(waypoints, movement_profile, freehand, request_alternatives)
    if local_res.status == "ROUTED":
        return local_res
    osrm_res = OSRMRoutingProvider().route(waypoints, movement_profile, freehand, request_alternatives)
    if osrm_res.status == "ROUTED":
        return osrm_res
    return RouteSnapResponse(
        status=osrm_res.status if osrm_res.status == "PROVIDER_UNAVAILABLE" else "NO_ROUTE",
        provider_used=f"{local_res.provider_used} -> {osrm_res.provider_used}",
        message=f"{local_res.message} | Thử OSRM: {osrm_res.message}",
    )
