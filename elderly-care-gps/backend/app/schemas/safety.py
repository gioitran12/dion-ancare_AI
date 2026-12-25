from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

AlertSourceType = Literal["GEOFENCE", "ABSENCE", "GPS_SIGNAL", "SOS", "SYSTEM", "ROUTINE_INTELLIGENCE"]
AlertType = Literal[
    "GEOFENCE_EXIT",
    "GEOFENCE_ENTER",
    "PROLONGED_ABSENCE",
    "GPS_SIGNAL_LOST",
    "GPS_SIGNAL_RECOVERED",
    "EMERGENCY_SOS",
    "UNUSUAL_ACTIVITY",
    "ROUTE_DEVIATION",
    "FAMILIAR_ROUTE_DEVIATION",
    "UNUSUAL_LONG_STAY",
    "UNUSUAL_RETURN_TIME",
]
AlertSeverity = Literal["INFO", "WARNING", "CRITICAL"]
AlertStatus = Literal["NEW", "ACKNOWLEDGED", "RESOLVED", "CANCELLED"]
AbsenceStatus = Literal["ACTIVE", "OVERDUE_ALERTED", "PENDING_VERIFICATION", "RETURNED", "CANCELLED"]


class AbsenceConfigUpdateRequest(BaseModel):
    home_geofence_id: Optional[str] = None
    prolonged_absence_enabled: Optional[bool] = None
    max_absence_minutes: Optional[int] = Field(None, ge=5, le=1440)
    alert_on_exit: Optional[bool] = None
    alert_on_enter: Optional[bool] = None
    signal_lost_alert_enabled: Optional[bool] = None


class AbsenceSessionResponse(BaseModel):
    id: str
    elderly_id: Optional[str] = None
    device_id: str
    device_name: Optional[str] = None
    home_geofence_id: Optional[str] = None
    home_geofence_name: Optional[str] = None
    started_at: datetime
    due_at: datetime
    returned_at: Optional[datetime] = None
    status: AbsenceStatus
    last_valid_location_at: Optional[datetime] = None
    alert_created_at: Optional[datetime] = None
    actual_absence_minutes: Optional[float] = None
    elapsed_minutes: float
    remaining_minutes: Optional[float] = None
    notes: Optional[str] = None
    created_at: datetime


class AbsenceStatusResponse(BaseModel):
    device_id: str
    elderly_id: Optional[str] = None
    device_name: str
    home_geofence_id: Optional[str] = None
    home_geofence_name: Optional[str] = None
    home_radius_m: Optional[float] = None
    prolonged_absence_enabled: bool
    max_absence_minutes: int
    alert_on_exit: bool
    alert_on_enter: bool
    signal_lost_alert_enabled: bool
    presence_status: Literal["AT_HOME", "AWAY_FROM_HOME", "UNKNOWN"]
    gps_signal_status: Literal["UPDATING", "STALE", "NO_DATA"]
    last_valid_location_at: Optional[datetime] = None
    signal_age_minutes: Optional[float] = None
    active_session: Optional[AbsenceSessionResponse] = None


class AlertRecipientResponse(BaseModel):
    user_id: str
    username: Optional[str] = None
    delivery_status: str
    read_at: Optional[datetime] = None
    acknowledged_at: Optional[datetime] = None


class AlertResponse(BaseModel):
    id: str
    event_id: str
    elderly_id: Optional[str] = None
    device_id: str
    device_name: Optional[str] = None
    geofence_id: Optional[str] = None
    geofence_name: Optional[str] = None
    absence_session_id: Optional[str] = None
    source_type: AlertSourceType
    alert_type: AlertType
    severity: AlertSeverity
    title: str
    message: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    accuracy_m: Optional[float] = None
    location_recorded_at: Optional[datetime] = None
    status: AlertStatus
    created_by: Optional[str] = None
    acknowledged_by_user_id: Optional[str] = None
    acknowledged_by_username: Optional[str] = None
    resolved_by_user_id: Optional[str] = None
    resolved_by_username: Optional[str] = None
    resolution_note: Optional[str] = None
    created_at: datetime
    acknowledged_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None
    is_read_by_me: bool = False
    my_delivery_status: Optional[str] = None
    recipients: List[AlertRecipientResponse] = Field(default_factory=list)


class AlertStatsResponse(BaseModel):
    total: int
    new_count: int
    unacknowledged_count: int
    acknowledged_count: int
    resolved_count: int
    unread_count: int


class AlertResolveRequest(BaseModel):
    resolution_note: Optional[str] = Field(None, max_length=1000)


class PushSubscribeRequest(BaseModel):
    endpoint: str = Field(..., min_length=10, max_length=1024)
    p256dh: str = Field(..., min_length=10, max_length=256)
    auth: str = Field(..., min_length=8, max_length=128)
    user_agent: Optional[str] = Field(None, max_length=255)


class PushToggleRequest(BaseModel):
    is_active: bool


class PushSubscriptionResponse(BaseModel):
    id: str
    user_id: str
    endpoint: str
    is_active: bool
    last_status: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class PushConfigResponse(BaseModel):
    vapid_public_key: Optional[str] = None
    web_push_supported_by_server: bool
    active_subscriptions_count: int
    subscriptions: List[PushSubscriptionResponse] = Field(default_factory=list)
    ios_safari_note: str
