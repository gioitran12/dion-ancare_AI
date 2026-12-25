from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

ProfileStatus = Literal["COLLECTING", "LEARNING", "ACTIVE", "INSUFFICIENT_DATA"]
FamiliarPlaceStatus = Literal[
    "NEW_PLACE",
    "CANDIDATE_PLACE",
    "LEARNING_PLACE",
    "FAMILIAR_PLACE",
    "CONFIRMED_PLACE",
    "IGNORED_PLACE",
]
AnomalyType = Literal[
    "NEW_LOCATION_RECORDED",
    "UNUSUAL_LONG_STAY",
    "ROUTINE_DEVIATION",
    "FAMILIAR_ROUTE_DEVIATION",
    "UNUSUAL_RETURN_TIME",
]
AnomalyStatus = Literal["OPEN", "NORMAL_CONFIRMED", "FALSE_ALARM", "MONITORING", "RESOLVED"]
FeedbackAction = Literal["CONFIRM_NORMAL", "MARK_FAMILIAR", "FALSE_ALARM", "KEEP_MONITORING"]


class RoutinePatternResponse(BaseModel):
    id: str
    weekday: int
    weekday_vi: str
    start_minute: int
    end_minute: int
    time_range_vi: str
    pattern_type: str
    familiar_place_id: Optional[str] = None
    label_vi: str
    occurrence_count: int
    avg_duration_min: float
    stability_score: float


class RoutineProfileResponse(BaseModel):
    id: str
    profile_key: str
    elderly_id: Optional[str] = None
    device_id: str
    is_simulated: bool
    status: ProfileStatus
    status_label_vi: str
    days_with_data: int
    valid_trips_count: int
    valid_visits_count: int
    gps_completeness_ratio: float
    schedule_stability_score: float
    avg_daily_distance_m: float
    typical_home_exit_min: Optional[int] = None
    typical_home_exit_str: Optional[str] = None
    typical_home_exit_std_min: Optional[float] = None
    typical_home_return_min: Optional[int] = None
    typical_home_return_str: Optional[str] = None
    typical_home_return_std_min: Optional[float] = None
    typical_walking_hours: List[int] = Field(default_factory=list)
    min_days_learning: int
    min_days_active: int
    stability_window_days: int
    last_learned_at: Optional[datetime] = None
    patterns: List[RoutinePatternResponse] = Field(default_factory=list)


class FamiliarPlaceResponse(BaseModel):
    id: str
    profile_id: str
    elderly_id: Optional[str] = None
    device_id: str
    name: str
    category: str
    status: FamiliarPlaceStatus
    status_label_vi: str
    center_latitude: float
    center_longitude: float
    radius_m: float
    visit_count: int
    distinct_days_count: int
    avg_duration_sec: float
    typical_arrival_min: Optional[int] = None
    typical_arrival_str: Optional[str] = None
    confidence_score: float
    geofence_id: Optional[str] = None
    saved_place_id: Optional[str] = None
    osm_label: Optional[str] = None
    first_seen_at: datetime
    last_seen_at: datetime
    is_simulated: bool


class FamiliarPlaceUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=160)
    category: Optional[str] = Field(None, max_length=32)
    status: Optional[Literal["CONFIRMED_PLACE", "IGNORED_PLACE", "FAMILIAR_PLACE", "LEARNING_PLACE"]] = None
    radius_m: Optional[float] = Field(None, ge=25.0, le=300.0)


class PlaceVisitResponse(BaseModel):
    id: str
    familiar_place_id: str
    place_name: str
    stay_point_id: Optional[str] = None
    device_id: str
    arrival_time: datetime
    departure_time: Optional[datetime] = None
    observed_duration_sec: float
    signal_gap_sec: float
    weekday: int
    data_quality_score: float


class FamiliarRouteResponse(BaseModel):
    id: str
    profile_id: str
    elderly_id: Optional[str] = None
    device_id: str
    name: str
    origin_place_id: Optional[str] = None
    destination_place_id: Optional[str] = None
    origin_name: str
    destination_name: str
    polyline: List[Tuple[float, float]] = Field(default_factory=list)
    corridor_width_m: float
    usage_count: int
    distinct_days_count: int
    avg_distance_m: float
    avg_duration_sec: float
    typical_start_min: Optional[int] = None
    typical_start_str: Optional[str] = None
    is_alternative: bool
    is_familiar: bool
    is_simulated: bool
    last_used_at: datetime


class RoutineAnomalyResponse(BaseModel):
    id: str
    dedup_key: str
    profile_id: str
    elderly_id: Optional[str] = None
    device_id: str
    anomaly_type: AnomalyType
    severity: str
    score: int
    alert_triggered: bool
    alert_id: Optional[str] = None
    familiar_place_id: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    accuracy_m: Optional[float] = None
    title_vi: str
    explanation_vi: str
    signals: Dict[str, Any] = Field(default_factory=dict)
    status: AnomalyStatus
    detected_at: datetime
    is_simulated: bool


class AnomalyFeedbackRequest(BaseModel):
    action: FeedbackAction
    note: Optional[str] = Field(None, max_length=500)
    place_name: Optional[str] = Field(None, max_length=160)
    place_category: Optional[str] = Field(None, max_length=32)


class RoutineAlertSettingResponse(BaseModel):
    profile_id: str
    new_place_long_stay_minutes: int
    route_deviation_distance_m: float
    route_deviation_min_samples: int
    late_return_grace_minutes: int
    familiar_min_visits: int
    familiar_min_days: int
    min_anomaly_score_to_alert: int
    cooldown_minutes: int
    max_accuracy_m: float
    alert_unusual_long_stay: bool
    alert_routine_deviation: bool
    alert_route_deviation: bool
    alert_unusual_return: bool


class RoutineAlertSettingUpdateRequest(BaseModel):
    new_place_long_stay_minutes: Optional[int] = Field(None, ge=15, le=480)
    route_deviation_distance_m: Optional[float] = Field(None, ge=50.0, le=2000.0)
    route_deviation_min_samples: Optional[int] = Field(None, ge=2, le=20)
    late_return_grace_minutes: Optional[int] = Field(None, ge=15, le=360)
    familiar_min_visits: Optional[int] = Field(None, ge=2, le=20)
    familiar_min_days: Optional[int] = Field(None, ge=1, le=14)
    min_anomaly_score_to_alert: Optional[int] = Field(None, ge=30, le=95)
    cooldown_minutes: Optional[int] = Field(None, ge=5, le=720)
    max_accuracy_m: Optional[float] = Field(None, ge=15.0, le=150.0)
    alert_unusual_long_stay: Optional[bool] = None
    alert_routine_deviation: Optional[bool] = None
    alert_route_deviation: Optional[bool] = None
    alert_unusual_return: Optional[bool] = None


class RoutineOverviewResponse(BaseModel):
    profile: RoutineProfileResponse
    settings: RoutineAlertSettingResponse
    familiar_places: List[FamiliarPlaceResponse]
    new_places: List[FamiliarPlaceResponse]
    familiar_routes: List[FamiliarRouteResponse]
    recent_anomalies: List[RoutineAnomalyResponse]
    recent_visits: List[PlaceVisitResponse]
