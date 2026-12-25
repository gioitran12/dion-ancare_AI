from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from app.schemas.analysis import AlgorithmKey, AnalysisParamsSchema

MovementProfile = Literal["walking", "cycling", "motorbike", "car", "stationary"]
DurationMode = Literal["per_segment", "total"]
NoiseLevel = Literal["low", "medium", "high", "custom"]
RoutingProviderPreference = Literal["auto", "local_osm", "osrm"]


class WaypointSchema(BaseModel):
    order: int = Field(..., ge=0)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    name: Optional[str] = Field(None, max_length=120)
    stop_duration_sec: float = Field(0.0, ge=0.0, le=86400.0)


class NoiseConfigSchema(BaseModel):
    noise_level: NoiseLevel = "medium"
    custom_sigma_m: Optional[float] = Field(None, ge=0.0, le=100.0)
    custom_accuracy_m: Optional[float] = Field(None, ge=1.0, le=200.0)
    signal_loss_enabled: bool = False
    signal_loss_start_pct: float = Field(0.4, ge=0.05, le=0.9)
    signal_loss_duration_sec: float = Field(60.0, ge=10.0, le=3600.0)
    enable_drift: bool = True
    enable_jump_outlier: bool = False
    outlier_count: int = Field(1, ge=0, le=20)
    outlier_magnitude_m: float = Field(120.0, ge=25.0, le=2000.0)
    inject_duplicate_event: bool = False
    inject_out_of_order: bool = False
    altitude_base_m: float = Field(12.0, ge=-100.0, le=5000.0)


class RouteSnapRequest(BaseModel):
    waypoints: List[WaypointSchema] = Field(..., min_length=2, max_length=200)
    movement_profile: MovementProfile = "walking"
    provider: RoutingProviderPreference = "auto"
    freehand: bool = False
    request_alternatives: bool = True


class RouteAlternativeResponse(BaseModel):
    route_index: int
    label: str
    geometry: List[Tuple[float, float]]
    total_distance_m: float
    segment_distances_m: List[float]
    segment_geometries: List[List[Tuple[float, float]]]


class RouteSnapResponse(BaseModel):
    status: Literal["ROUTED", "NO_ROUTE", "PROVIDER_UNAVAILABLE"]
    provider_used: str
    message: str
    geometry: List[Tuple[float, float]] = Field(default_factory=list)
    total_distance_m: float = 0.0
    segment_distances_m: List[float] = Field(default_factory=list)
    segment_geometries: List[List[Tuple[float, float]]] = Field(default_factory=list)
    waypoint_snap_distances_m: List[float] = Field(default_factory=list)
    snapped_waypoints: List[Tuple[float, float]] = Field(default_factory=list)
    alternatives: List[RouteAlternativeResponse] = Field(default_factory=list)


class ScenarioCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    description: Optional[str] = Field(None, max_length=1000)
    movement_profile: MovementProfile = "walking"
    duration_mode: DurationMode = "per_segment"
    total_duration_sec: float = Field(600.0, ge=10.0, le=86400.0)
    sampling_interval_sec: float = Field(5.0, ge=1.0, le=120.0)
    seed: int = Field(42, ge=0, le=2147483647)
    waypoints: List[WaypointSchema] = Field(..., min_length=1, max_length=200)
    route_geometry: List[Tuple[float, float]] = Field(default_factory=list)
    segment_durations_sec: List[float] = Field(default_factory=list)
    noise_config: NoiseConfigSchema = Field(default_factory=NoiseConfigSchema)


class ScenarioUpdateRequest(ScenarioCreateRequest):
    pass


class ScenarioResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    movement_profile: MovementProfile
    duration_mode: DurationMode
    total_duration_sec: float
    sampling_interval_sec: float
    seed: int
    waypoints: List[WaypointSchema]
    route_geometry: List[Tuple[float, float]]
    segment_durations_sec: List[float]
    noise_config: NoiseConfigSchema
    speed_warnings: List[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class GenerateRunRequest(BaseModel):
    seed: Optional[int] = Field(None, ge=0, le=2147483647)
    sampling_interval_sec: Optional[float] = Field(None, ge=1.0, le=120.0)
    noise_config: Optional[NoiseConfigSchema] = None
    start_time_utc: Optional[datetime] = None


class GroundTruthPoint(BaseModel):
    index: int
    timestamp: datetime
    latitude: float
    longitude: float
    segment_index: int
    speed_mps: float
    heading_deg: float
    is_stop: bool = False


class SimulatedGpsPoint(BaseModel):
    event_id: str
    scenario_id: str
    simulation_run_id: str
    source: Literal["simulated"] = "simulated"
    is_simulated: bool = True
    timestamp: datetime
    latitude: float
    longitude: float
    accuracy_m: float
    speed_mps: Optional[float] = None
    heading_deg: Optional[float] = None
    altitude_m: Optional[float] = None
    gt_index: int
    anomaly_tag: Optional[str] = None


class ScenarioRunResponse(BaseModel):
    id: str
    scenario_id: str
    scenario_name: Optional[str] = None
    seed: int
    sampling_interval_sec: float
    is_simulated: bool = True
    sandbox_only: bool = True
    point_count: int
    total_distance_m: float
    total_duration_sec: float
    speed_warnings: List[str] = Field(default_factory=list)
    ground_truth: List[GroundTruthPoint] = Field(default_factory=list)
    simulated_raw: List[SimulatedGpsPoint] = Field(default_factory=list)
    summary: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ScenarioRunListItem(BaseModel):
    id: str
    scenario_id: str
    seed: int
    sampling_interval_sec: float
    point_count: int
    total_distance_m: float
    total_duration_sec: float
    is_simulated: bool = True
    sandbox_only: bool = True
    created_at: datetime


class ScenarioCompareRequest(BaseModel):
    algorithms: List[AlgorithmKey] = Field(
        default_factory=lambda: [
            "raw",
            "phase1_rules",
            "moving_average",
            "median",
            "kalman_standard",
            "kalman_adaptive",
            "kalman_adaptive_drift",
            "kalman_rts_smoother",
            "map_matching",
        ]
    )
    params: AnalysisParamsSchema = Field(default_factory=AnalysisParamsSchema)


class GroundTruthAlgorithmMetric(BaseModel):
    algorithm: AlgorithmKey
    label: str
    rmse_m: float
    mae_m: float
    p95_error_m: float
    max_error_m: float
    gt_distance_m: float
    estimated_distance_m: float
    distance_error_m: float
    mean_turn_angle_deg: Optional[float] = None
    processing_time_ms: float
    points_retained: int
    points_dropped: int


class ScenarioCompareResponse(BaseModel):
    run_id: str
    scenario_id: str
    is_simulated: bool = True
    has_ground_truth: bool = True
    gt_distance_m: float
    metrics: List[GroundTruthAlgorithmMetric]
    trajectories: Dict[str, List[Tuple[float, float]]]


class SandboxZoneConfig(BaseModel):
    name: str = "Nhà riêng (Sandbox)"
    category: Literal["HOME", "HOSPITAL", "PARK", "FAMILY", "CUSTOM"] = "HOME"
    center_latitude: float = Field(..., ge=-90.0, le=90.0)
    center_longitude: float = Field(..., ge=-180.0, le=180.0)
    radius_m: float = Field(100.0, ge=20.0, le=50000.0)
    is_primary_home: bool = True
    prolonged_absence_enabled: bool = True
    max_absence_minutes: int = Field(10, ge=1, le=1440)
    enter_confirm_samples: int = Field(2, ge=1, le=10)
    exit_confirm_samples: int = Field(2, ge=1, le=10)
    confirm_duration_sec: float = Field(5.0, ge=0.0, le=600.0)
    max_accuracy_m: float = Field(50.0, ge=5.0, le=500.0)
    stale_timeout_sec: float = Field(60.0, ge=15.0, le=3600.0)


class SandboxSafetyRunRequest(BaseModel):
    zones: List[SandboxZoneConfig] = Field(..., min_length=1, max_length=10)
    stationary_dwell_alert_minutes: Optional[float] = Field(None, ge=1.0, le=600.0)


class SandboxSafetyEventItem(BaseModel):
    timestamp: datetime
    event_type: str
    zone_name: Optional[str] = None
    latitude: float
    longitude: float
    accuracy_m: Optional[float] = None
    geofence_state: str
    alert_status: str
    confirmation_sec: float = 0.0
    reason: str


class SandboxSafetyResponse(BaseModel):
    run_id: str
    sandbox_only: bool = True
    real_notifications_sent: bool = False
    events: List[SandboxSafetyEventItem]
    summary: Dict[str, Any]
