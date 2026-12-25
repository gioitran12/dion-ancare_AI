from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

NoiseLevel = Literal["none", "low", "medium", "high"]
AnomalyScenarioCode = Literal[
    "A_NORMAL_ROUTINE",
    "B_NEW_LOCATION",
    "C_UNUSUAL_LONG_STAY",
    "D_ROUTE_DEVIATION",
    "E_ALTERNATIVE_ROUTE",
    "F_UNUSUAL_DEPARTURE",
    "G_UNUSUAL_RETURN",
    "H_GPS_SIGNAL_LOSS",
    "I_GPS_DRIFT",
    "J_MULTIPLE_ANOMALIES",
]


class ProfilePlaceSpec(BaseModel):
    id: str
    name: str
    category: str = "CUSTOM"
    latitude: float
    longitude: float
    stay_min: int = Field(25, ge=3, le=240)
    visit_prob: float = Field(0.6, ge=0.0, le=1.0)
    preferred_start_min: int = Field(420, ge=0, le=1439)
    alt_waypoints: List[Tuple[float, float]] = Field(default_factory=list)


class SimulationProfileCreate(BaseModel):
    code: Optional[str] = Field(None, max_length=48)
    name: str = Field(..., min_length=1, max_length=160)
    region: str = Field("Hà Nội", max_length=120)
    description: Optional[str] = None
    home_latitude: float = Field(21.0086, ge=-90, le=90)
    home_longitude: float = Field(105.7848, ge=-180, le=180)
    home_radius_m: float = Field(80.0, ge=30, le=300)
    avg_walking_speed_kmh: float = Field(3.8, ge=1.0, le=8.0)
    typical_exit_min: int = Field(390, ge=0, le=1439)
    typical_return_min: int = Field(630, ge=0, le=1439)
    schedule_stability: float = Field(0.8, ge=0.1, le=1.0)
    active_weekdays: List[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    places: List[ProfilePlaceSpec] = Field(default_factory=list)


class SimulationProfileResponse(BaseModel):
    id: str
    code: str
    name: str
    region: str
    description: Optional[str] = None
    home_latitude: float
    home_longitude: float
    home_radius_m: float
    avg_walking_speed_kmh: float
    typical_exit_min: int
    typical_return_min: int
    schedule_stability: float
    active_weekdays: List[int]
    places: List[ProfilePlaceSpec]
    created_at: datetime


class LabNoiseConfig(BaseModel):
    noise_level: NoiseLevel = "low"
    gps_drift_enabled: bool = True
    outlier_jump_enabled: bool = False
    signal_loss_enabled: bool = False
    duplicate_enabled: bool = False
    out_of_order_enabled: bool = False
    accuracy_m: float = Field(8.0, ge=2.0, le=80.0)
    sampling_interval_sec: int = Field(15, ge=1, le=60)


class DayActivitySpec(BaseModel):
    id: str
    start_min: int = Field(..., ge=0, le=1439)
    duration_min: int = Field(..., ge=1, le=720)
    activity_state: Literal["STATIONARY", "WALKING", "FAST_MOVING"] = "WALKING"
    place_name: str
    place_category: str = "CUSTOM"
    start_lat: float
    start_lon: float
    end_lat: float
    end_lon: float
    waypoints: List[Tuple[float, float]] = Field(default_factory=list)
    speed_kmh: float = 3.8
    is_alternative_route: bool = False
    anomaly_label: str = "NORMAL"


class InjectedAnomalySpec(BaseModel):
    event_id: Optional[str] = None
    scenario_code: AnomalyScenarioCode
    expected_alert: bool
    trigger_min: int = Field(480, ge=0, le=1439)
    duration_min: int = Field(75, ge=5, le=240)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    note: Optional[str] = None


class SimulationDayResponse(BaseModel):
    id: str
    schedule_id: str
    day_index: int
    virtual_date_vn: str
    weekday: int
    split_role: Literal["TRAIN", "VAL", "TEST"]
    is_rest_day: bool
    activities: List[DayActivitySpec]
    anomalies: List[InjectedAnomalySpec]


class SimulationDayUpdateRequest(BaseModel):
    is_rest_day: Optional[bool] = None
    activities: Optional[List[DayActivitySpec]] = None
    anomalies: Optional[List[InjectedAnomalySpec]] = None


class AutoScheduleGenerateRequest(BaseModel):
    profile_id: str
    name: Optional[str] = None
    total_days: int = Field(30, ge=3, le=90)
    start_date_vn: str = "2026-11-01"
    seed: int = 42
    train_days: Optional[int] = None
    val_days: Optional[int] = None
    noise_config: LabNoiseConfig = Field(default_factory=LabNoiseConfig)
    auto_inject_test_anomalies: bool = True
    selected_scenarios: Optional[List[AnomalyScenarioCode]] = None


class SimulationScheduleResponse(BaseModel):
    id: str
    profile_id: str
    name: str
    creation_mode: str
    total_days: int
    start_date_vn: str
    seed: int
    train_days: int
    val_days: int
    test_days: int
    noise_config: LabNoiseConfig
    days: List[SimulationDayResponse] = Field(default_factory=list)
    created_at: datetime


class RunSimulationRequest(BaseModel):
    speed_multiplier: int = Field(60, ge=10, le=300)
    day_start: Optional[int] = None
    day_end: Optional[int] = None
    noise_config: Optional[LabNoiseConfig] = None


class SimulationRunResponse(BaseModel):
    id: str
    profile_id: str
    schedule_id: str
    seed: int
    speed_multiplier: int
    status: str
    progress_pct: float
    current_day_index: int
    total_days: int
    total_gt_points: int
    total_raw_points: int
    runtime_ms: float
    noise_config: LabNoiseConfig
    learned_routine: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class DayStreamResponse(BaseModel):
    run_id: str
    day_index: int
    virtual_date_vn: str
    split_role: str = "TRAIN"
    ground_truth: List[Dict[str, Any]]
    simulated_raw: List[Dict[str, Any]]
    timeline: List[Dict[str, Any]] = Field(default_factory=list)


class EvaluateConfigSpec(BaseModel):
    config_name: str = "Default (Option B)"
    target_split: Literal["VAL", "TEST"] = "TEST"
    new_place_long_stay_minutes: int = Field(60, ge=15, le=240)
    route_deviation_distance_m: float = Field(180.0, ge=50.0, le=1000.0)
    route_deviation_min_samples: int = Field(4, ge=2, le=15)
    late_return_grace_minutes: int = Field(45, ge=15, le=240)
    min_anomaly_score_to_alert: int = Field(65, ge=30, le=95)
    max_accuracy_m: float = Field(50.0, ge=15.0, le=120.0)


class SimulationEvaluationResponse(BaseModel):
    id: str
    run_id: str
    config_name: str
    config: Dict[str, Any]
    tp: int
    fp: int
    tn: int
    fn: int
    precision: float
    recall: float
    f1_score: float
    fpr: float
    fnr: float
    avg_detection_latency_sec: float
    false_alerts_per_day: float
    place_recognition_accuracy: float
    route_recognition_accuracy: float
    unknown_rate: float
    runtime_ms: float
    details: Dict[str, Any]
    created_at: datetime
