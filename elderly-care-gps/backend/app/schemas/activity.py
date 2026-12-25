from datetime import datetime
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

ActivityType = Literal["STATIONARY", "WALKING", "FAST_MOVING", "UNKNOWN", "SIGNAL_LOST"]
PlaceType = Literal["HOME", "PARK", "MARKET", "HOSPITAL", "PHARMACY", "RELATIVE_HOME", "CUSTOM", "UNKNOWN"]


class ActivityConfigSchema(BaseModel):
    """Configurable thresholds for Activity Recognition & Stay Point Detection (never scattered magic numbers)."""
    stationary_max_kmh: float = Field(0.5, ge=0.1, le=2.0)
    walking_max_kmh: float = Field(7.0, ge=3.0, le=15.0)
    hysteresis_margin_kmh: float = Field(0.25, ge=0.0, le=2.0)
    max_accuracy_m: float = Field(50.0, ge=10.0, le=150.0)
    window_size: int = Field(5, ge=2, le=15)
    confirm_samples: int = Field(2, ge=1, le=6)
    signal_lost_timeout_sec: float = Field(300.0, ge=30.0, le=3600.0)
    stay_base_radius_m: float = Field(40.0, ge=15.0, le=150.0)
    stay_max_radius_m: float = Field(80.0, ge=30.0, le=200.0)
    stay_min_duration_sec: float = Field(180.0, ge=60.0, le=1800.0)  # 3 minutes default


class CurrentActivityResponse(BaseModel):
    device_id: str
    elderly_id: Optional[str] = None
    device_name: str
    activity_type: ActivityType
    activity_label_vi: str
    last_known_activity: Optional[ActivityType] = None
    is_signal_lost: bool = False
    speed_kmh: Optional[float] = None
    speed_source: Literal["reported", "derived", "none"] = "none"
    duration_sec: float = 0.0
    distance_m: float = 0.0
    started_at: Optional[datetime] = None
    last_recorded_at: Optional[datetime] = None
    seconds_since_last_update: Optional[float] = None
    location_label: str = "Chưa xác định"
    geofence_status_label: str = "Chưa thiết lập vùng an toàn"
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    data_quality_score: float = 0.0
    data_source: str = "real"
    session_id: Optional[str] = None


class ActivitySessionResponse(BaseModel):
    id: str
    elderly_id: Optional[str] = None
    device_id: str
    activity_type: ActivityType
    activity_label_vi: str
    started_at: datetime
    ended_at: Optional[datetime] = None
    is_ongoing: bool
    duration_sec: float
    distance_m: float
    average_speed_kmh: float
    data_quality_score: float
    start_latitude: Optional[float] = None
    start_longitude: Optional[float] = None
    end_latitude: Optional[float] = None
    end_longitude: Optional[float] = None
    sample_count: int
    data_source: str


class SavedPlaceCreateRequest(BaseModel):
    device_id: str
    name: str = Field(..., min_length=1, max_length=160)
    location_type: PlaceType = "CUSTOM"
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    radius_m: float = Field(50.0, ge=15.0, le=500.0)
    notes: Optional[str] = Field(None, max_length=500)


class SavedPlaceUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=160)
    location_type: Optional[PlaceType] = None
    radius_m: Optional[float] = Field(None, ge=15.0, le=500.0)
    notes: Optional[str] = Field(None, max_length=500)


class SavedPlaceResponse(BaseModel):
    id: str
    elderly_id: Optional[str] = None
    device_id: str
    name: str
    location_type: PlaceType
    latitude: float
    longitude: float
    radius_m: float
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class StayPointUpdateRequest(BaseModel):
    location_name: str = Field(..., min_length=1, max_length=160)
    location_type: PlaceType = "CUSTOM"
    save_as_familiar_place: bool = False
    place_radius_m: float = Field(50.0, ge=15.0, le=500.0)


class StayPointResponse(BaseModel):
    id: str
    elderly_id: Optional[str] = None
    device_id: str
    latitude: float
    longitude: float
    radius_m: float
    arrival_time: datetime
    departure_time: Optional[datetime] = None
    is_ongoing: bool
    duration_sec: float
    observed_duration_sec: float
    signal_gap_sec: float
    location_name: str
    location_type: PlaceType
    geofence_id: Optional[str] = None
    saved_place_id: Optional[str] = None
    data_quality_score: float
    sample_count: int
    data_source: str


class TimelineEntryResponse(BaseModel):
    id: str
    entry_type: Literal["ACTIVITY", "STAY_POINT", "SIGNAL_LOST"]
    activity_type: ActivityType
    title_vi: str
    subtitle_vi: str
    started_at: datetime
    ended_at: Optional[datetime] = None
    is_ongoing: bool = False
    duration_sec: float
    observed_duration_sec: float
    distance_m: float = 0.0
    average_speed_kmh: Optional[float] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    location_name: Optional[str] = None
    location_type: Optional[PlaceType] = None
    stay_point_id: Optional[str] = None
    data_quality_score: float = 0.0


class MotionDistribution(BaseModel):
    walking_sec: float = 0.0
    fast_moving_sec: float = 0.0
    stationary_sec: float = 0.0
    unknown_sec: float = 0.0
    signal_lost_sec: float = 0.0


class LocationDistribution(BaseModel):
    at_home_sec: float = 0.0
    outside_home_sec: float = 0.0
    unknown_sec: float = 0.0


class DailyActivitySummaryResponse(BaseModel):
    date_vn: str
    timezone_name: str = "Asia/Ho_Chi_Minh (UTC+7)"
    device_id: str
    elderly_id: Optional[str] = None
    total_distance_m: float = 0.0
    motion_distribution: MotionDistribution
    location_distribution: LocationDistribution
    home_exits_count: int = 0
    home_returns_count: int = 0
    has_data: bool = False
    visited_places_count: int = 0
    stay_points_count: int = 0
    longest_stay: Optional[StayPointResponse] = None
    reliable_tracking_ratio: float = 0.0
    timeline: List[TimelineEntryResponse] = Field(default_factory=list)
    stay_points: List[StayPointResponse] = Field(default_factory=list)
    multi_device_deduplicated: bool = False
    data_source: str = "real"


class WeeklyDayMetric(BaseModel):
    date_vn: str
    weekday_vi: str
    has_data: bool = False
    total_distance_m: float
    walking_min: float
    fast_moving_min: float
    stationary_min: float
    at_home_min: float
    outside_home_min: float
    stay_points_count: int
    home_exits_count: int = 0
    reliable_tracking_ratio: float


class WeeklyActivitySummaryResponse(BaseModel):
    end_date_vn: str
    device_id: str
    elderly_id: Optional[str] = None
    days: List[WeeklyDayMetric] = Field(default_factory=list)
    active_days_count: int = 0
    total_distance_m: float = 0.0
    total_walking_min: float = 0.0
    total_active_min: float = 0.0
    total_stay_points: int = 0
    total_home_exits: int = 0
    avg_daily_distance_m: float = 0.0


class ActivityClassMetrics(BaseModel):
    label: str
    precision: float
    recall: float
    f1: float
    support: int


class ActivityGroundTruthEvalResponse(BaseModel):
    run_id: str
    total_evaluated_points: int
    point_accuracy: float
    macro_f1: float
    per_class: List[ActivityClassMetrics]
    confusion_matrix: Dict[str, Dict[str, int]]
    stationary_false_movement_rate: float
    avg_transition_latency_sec: float
    unknown_rate: float
    gt_distance_m: float
    estimated_distance_m: float
    distance_error_m: float
    gt_stay_points_count: int
    detected_stay_points_count: int
    avg_stay_duration_error_sec: Optional[float] = None
    avg_stay_position_error_m: Optional[float] = None
    disclaimer: str = (
        "Kết quả đánh giá trên Ground Truth mô phỏng của Scenario Builder; "
        "không đại diện trực tiếp cho độ chính xác tuyệt đối của GPS thực tế ngoài trời."
    )
