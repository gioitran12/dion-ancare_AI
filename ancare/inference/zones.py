"""Resolution-independent spatial zones per camera (ignore masks and rest areas)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Zone:
    name: str
    kind: str  # "ignore" | "rest"
    points: tuple[tuple[float, float], ...]


def point_in_polygon(x: float, y: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    """Ray-casting point-in-polygon test in normalized [0, 1] image coordinates."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    px1, py1 = polygon[-1]
    for px2, py2 in polygon:
        if (py1 > y) != (py2 > y):
            x_intersect = (px2 - px1) * (y - py1) / (py2 - py1) + px1
            if x < x_intersect:
                inside = not inside
        px1, py1 = px2, py2
    return inside


class CameraZones:
    def __init__(self, zones: tuple[Zone, ...] = ()):
        self.zones = zones
        self.ignore_zones = tuple(z for z in zones if z.kind == "ignore")
        self.rest_zones = tuple(z for z in zones if z.kind == "rest")

    @classmethod
    def from_dicts(cls, raw) -> "CameraZones":
        if not raw:
            return cls(())
        parsed = []
        for item in raw:
            kind = item.get("kind")
            pts = item.get("points") or ()
            if kind not in {"ignore", "rest"} or len(pts) < 3:
                continue
            norm = tuple((float(p[0]), float(p[1])) for p in pts)
            parsed.append(Zone(str(item.get("name", kind)), kind, norm))
        return cls(tuple(parsed))

    def is_ignored(self, pose, frame_w: int, frame_h: int) -> bool:
        """True when a detected person lies inside an ignore zone (e.g., TV, mirror, hallway)."""
        if not self.ignore_zones or frame_w <= 0 or frame_h <= 0:
            return False
        cx, cy = pose.center
        nx, ny = cx / frame_w, cy / frame_h
        return any(point_in_polygon(nx, ny, z.points) for z in self.ignore_zones)

    def in_rest_zone(self, pose, frame_w: int, frame_h: int) -> bool:
        """True when the person's torso center or hip rests inside a configured bed/sofa zone."""
        if not self.rest_zones or frame_w <= 0 or frame_h <= 0:
            return False
        cx, cy = pose.center
        hx, hy = pose.hip
        for z in self.rest_zones:
            if point_in_polygon(cx / frame_w, cy / frame_h, z.points) or point_in_polygon(
                hx / frame_w, hy / frame_h, z.points
            ):
                return True
        return False
