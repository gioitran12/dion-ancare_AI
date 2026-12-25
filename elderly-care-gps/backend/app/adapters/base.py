from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass
class FilteredCoordinate:
    latitude: float
    longitude: float
    accuracy_m: Optional[float]
    is_filtered: bool = False
    filter_name: str = "noop"


@dataclass
class FilterInputPoint:
    event_id: str
    latitude: float
    longitude: float
    recorded_at: datetime
    accuracy_m: Optional[float] = None
    speed_mps: Optional[float] = None
    heading_deg: Optional[float] = None
    quality_status: str = "UNKNOWN"
    is_outlier: bool = False


@dataclass
class FilterOutputPoint:
    event_id: str
    recorded_at: datetime
    raw_latitude: float
    raw_longitude: float
    latitude: float
    longitude: float
    accuracy_m: Optional[float]
    speed_mps: Optional[float]
    quality_status: str
    is_outlier: bool
    was_modified: bool = False
    was_dropped: bool = False
    displacement_from_raw_m: float = 0.0
    segment_index: int = 0
    dt_sec: Optional[float] = None
    derived_speed_mps: Optional[float] = None
    note: Optional[str] = None


@dataclass
class FilterParams:
    ma_window: int = 3
    ma_weighted: bool = True
    median_window: int = 3
    max_window_sec: float = 20.0  # Time-bounded causal window to prevent stale-sample lag when dt is irregular
    process_noise_a: float = 0.6  # m/s^2 acceleration std dev for CV Kalman
    standard_r_m: float = 10.0  # fixed 1D measurement noise std dev (m)
    adaptive_r_scale: float = 0.7071  # 1/sqrt(2) heuristic converting 2D radial accuracy_m -> 1D axis std
    min_r_m: float = 3.0
    max_r_m: float = 100.0
    default_r_m: float = 20.0
    gap_reset_sec: float = 60.0
    short_gap_sec: float = 30.0
    short_gap_dist_m: float = 50.0
    stationary_drift_suppression: bool = False
    drift_radius_m: float = 6.0
    drift_speed_threshold_mps: float = 0.4
    map_matching_max_snap_m: float = 25.0
    map_matching_min_confidence: float = 0.45


class LocationFilterInterface(ABC):
    """Service boundary for Phase 1 & Phase 2 GPS filtering algorithms."""

    name: str = "base"
    is_causal: bool = True

    @abstractmethod
    def filter_point(
        self,
        latitude: float,
        longitude: float,
        accuracy_m: Optional[float],
        timestamp_s: float,
    ) -> FilteredCoordinate:
        raise NotImplementedError

    def filter_sequence(
        self,
        points: List[FilterInputPoint],
        params: Optional[FilterParams] = None,
    ) -> List[FilterOutputPoint]:
        """Default sequence runner using filter_point; overridden by ENU trajectory filters."""
        out: List[FilterOutputPoint] = []
        for p in points:
            fc = self.filter_point(p.latitude, p.longitude, p.accuracy_m, p.recorded_at.timestamp())
            out.append(
                FilterOutputPoint(
                    event_id=p.event_id,
                    recorded_at=p.recorded_at,
                    raw_latitude=p.latitude,
                    raw_longitude=p.longitude,
                    latitude=fc.latitude,
                    longitude=fc.longitude,
                    accuracy_m=p.accuracy_m,
                    speed_mps=p.speed_mps,
                    quality_status=p.quality_status,
                    is_outlier=p.is_outlier,
                    was_modified=fc.is_filtered,
                )
            )
        return out


class NoOpLocationFilter(LocationFilterInterface):
    """Phase 1 pass-through filter preserving raw WGS84 coordinates."""

    name: str = "raw"
    is_causal: bool = True

    def filter_point(
        self,
        latitude: float,
        longitude: float,
        accuracy_m: Optional[float],
        timestamp_s: float,
    ) -> FilteredCoordinate:
        return FilteredCoordinate(
            latitude=latitude,
            longitude=longitude,
            accuracy_m=accuracy_m,
            is_filtered=False,
            filter_name="raw",
        )
