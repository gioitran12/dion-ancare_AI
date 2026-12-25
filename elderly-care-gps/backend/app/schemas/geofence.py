from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

GeofenceCategory = Literal["HOME", "HOSPITAL", "PARK", "FAMILY", "CUSTOM"]
GeofenceZoneState = Literal["INSIDE", "OUTSIDE", "UNCERTAIN", "UNKNOWN"]
GeofenceEventType = Literal["GEOFENCE_ENTER", "GEOFENCE_EXIT"]


class GeofenceCreateRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    description: Optional[str] = Field(None, max_length=512)
    category: GeofenceCategory = "CUSTOM"
    center_latitude: float = Field(..., ge=-90.0, le=90.0)
    center_longitude: float = Field(..., ge=-180.0, le=180.0)
    radius_m: float = Field(100.0, ge=20.0, le=50000.0)
    alert_on_enter: bool = True
    alert_on_exit: bool = True
    is_active: bool = True
    is_primary_home: bool = False
    prolonged_absence_enabled: bool = False
    max_absence_minutes: int = Field(180, ge=5, le=1440)
    signal_lost_alert_enabled: bool = True
    entry_buffer_m: Optional[float] = Field(None, ge=0.0, le=500.0)
    exit_buffer_m: Optional[float] = Field(None, ge=0.0, le=500.0)
    enter_confirm_samples: int = Field(2, ge=1, le=10)
    exit_confirm_samples: int = Field(2, ge=1, le=10)
    confirm_duration_sec: float = Field(10.0, ge=0.0, le=600.0)
    max_accuracy_m: float = Field(50.0, ge=5.0, le=500.0)
    stale_timeout_sec: float = Field(300.0, ge=30.0, le=86400.0)


class GeofenceUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=128)
    description: Optional[str] = Field(None, max_length=512)
    category: Optional[GeofenceCategory] = None
    center_latitude: Optional[float] = Field(None, ge=-90.0, le=90.0)
    center_longitude: Optional[float] = Field(None, ge=-180.0, le=180.0)
    radius_m: Optional[float] = Field(None, ge=20.0, le=50000.0)
    alert_on_enter: Optional[bool] = None
    alert_on_exit: Optional[bool] = None
    is_active: Optional[bool] = None
    is_primary_home: Optional[bool] = None
    prolonged_absence_enabled: Optional[bool] = None
    max_absence_minutes: Optional[int] = Field(None, ge=5, le=1440)
    signal_lost_alert_enabled: Optional[bool] = None
    entry_buffer_m: Optional[float] = Field(None, ge=0.0, le=500.0)
    exit_buffer_m: Optional[float] = Field(None, ge=0.0, le=500.0)
    enter_confirm_samples: Optional[int] = Field(None, ge=1, le=10)
    exit_confirm_samples: Optional[int] = Field(None, ge=1, le=10)
    confirm_duration_sec: Optional[float] = Field(None, ge=0.0, le=600.0)
    max_accuracy_m: Optional[float] = Field(None, ge=5.0, le=500.0)
    stale_timeout_sec: Optional[float] = Field(None, ge=30.0, le=86400.0)


class GeofenceToggleRequest(BaseModel):
    is_active: bool


class GeofenceStateResponse(BaseModel):
    geofence_id: str
    device_id: str
    current_state: GeofenceZoneState
    effective_state: GeofenceZoneState
    is_stale: bool
    stale_reason: Optional[str] = None
    candidate_state: Optional[GeofenceZoneState] = None
    confirmation_count: int = 0
    last_distance_m: Optional[float] = None
    last_accuracy_m: Optional[float] = None
    last_location_at: Optional[datetime] = None
    last_transition_at: Optional[datetime] = None
    last_evaluated_at: Optional[datetime] = None


class GeofenceResponse(BaseModel):
    id: str
    device_id: str
    elderly_id: Optional[str] = None
    device_name: Optional[str] = None
    name: str
    description: Optional[str] = None
    category: GeofenceCategory
    center_latitude: float
    center_longitude: float
    radius_m: float
    area_m2: float
    alert_on_enter: bool
    alert_on_exit: bool
    is_active: bool
    is_primary_home: bool = False
    prolonged_absence_enabled: bool = False
    max_absence_minutes: int = 180
    signal_lost_alert_enabled: bool = True
    entry_buffer_m: Optional[float] = None
    exit_buffer_m: Optional[float] = None
    effective_entry_buffer_m: float
    effective_exit_buffer_m: float
    enter_confirm_samples: int
    exit_confirm_samples: int
    confirm_duration_sec: float
    max_accuracy_m: float
    stale_timeout_sec: float
    created_by_user_id: Optional[str] = None
    updated_by_user_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    state: Optional[GeofenceStateResponse] = None


class GeofenceEventResponse(BaseModel):
    id: str
    event_id: str
    geofence_id: str
    geofence_name: Optional[str] = None
    geofence_category: Optional[str] = None
    device_id: str
    elderly_id: Optional[str] = None
    device_name: Optional[str] = None
    location_event_id: Optional[str] = None
    event_type: GeofenceEventType
    latitude: float
    longitude: float
    accuracy_m: Optional[float] = None
    distance_to_center_m: float
    confidence_status: str
    confirmation_details: Optional[str] = None
    recorded_at: datetime
    created_at: datetime
    acknowledged: bool
    acknowledged_at: Optional[datetime] = None
    acknowledged_by_user_id: Optional[str] = None


class GeofenceSummaryResponse(BaseModel):
    device_id: str
    elderly_id: Optional[str] = None
    total_zones: int
    active_zones: int
    inside_count: int
    outside_count: int
    uncertain_count: int
    unknown_count: int
    unacknowledged_alerts: int
    last_location_at: Optional[datetime] = None
    is_signal_stale: bool
    zones: List[GeofenceResponse]
