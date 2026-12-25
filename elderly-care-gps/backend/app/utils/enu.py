import math
from typing import Tuple

EARTH_RADIUS_M = 6371000.0


class LocalENUProjector:
    """
    Local tangent-plane East-North-Up (ENU) projection in meters around an anchor (lat0, lon0).
    Avoids applying linear kinematic velocity models directly on spherical degrees.
    Suitable for local/city-scale elderly mobility trajectories (< 50 km radius).
    """

    def __init__(self, lat0: float, lon0: float):
        self.lat0 = lat0
        self.lon0 = lon0
        self._cos_lat0 = max(1e-6, math.cos(math.radians(lat0)))
        self._m_per_deg_lat = (math.pi / 180.0) * EARTH_RADIUS_M
        self._m_per_deg_lon = self._m_per_deg_lat * self._cos_lat0

    def to_enu(self, lat: float, lon: float) -> Tuple[float, float]:
        x_east = (lon - self.lon0) * self._m_per_deg_lon
        y_north = (lat - self.lat0) * self._m_per_deg_lat
        return x_east, y_north

    def to_wgs84(self, x_east: float, y_north: float) -> Tuple[float, float]:
        lat = self.lat0 + (y_north / self._m_per_deg_lat)
        lon = self.lon0 + (x_east / self._m_per_deg_lon)
        return lat, lon
