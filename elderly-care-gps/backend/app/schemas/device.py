from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


AllowedSourceType = Literal[
    "browser_real",
    "simulated",
    "android_native",
    "ios_native",
    "smartwatch",
    "gps_tracker",
]

AllowedDeviceType = Literal[
    "smartphone_web",
    "desktop_web",
    "simulated_tracker",
    "android_app",
    "ios_app",
    "smartwatch",
    "gps_tracker",
]


class DeviceCreate(BaseModel):
    device_name: str = Field(..., min_length=1, max_length=128)
    external_device_id: Optional[str] = Field(None, max_length=128)
    device_type: AllowedDeviceType = "smartphone_web"
    source_type: AllowedSourceType = "browser_real"
    is_simulated: bool = False


class DeviceUpdate(BaseModel):
    device_name: Optional[str] = Field(None, min_length=1, max_length=128)
    external_device_id: Optional[str] = Field(None, max_length=128)
    is_active: Optional[bool] = None


class DeviceStatusSummary(BaseModel):
    connection_status: str
    tracking_status: str
    location_status: str
    last_location_at: Optional[datetime] = None
    last_heartbeat_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class DeviceResponse(BaseModel):
    id: str
    external_device_id: Optional[str] = None
    device_name: str
    device_type: str
    source_type: str
    created_at: datetime
    updated_at: datetime
    last_seen_at: Optional[datetime] = None
    is_active: bool
    is_simulated: bool
    my_roles: List[str] = Field(default_factory=list)
    status: Optional[DeviceStatusSummary] = None


class DevicePairRequest(BaseModel):
    """
    Two modes:
    - mode='generate': Owner/manager generates a short-lived pairing code for a tracker device.
    - mode='claim': Tracker submits pairing_code to obtain a scoped device sender token.
    - mode='grant_user': Owner/manager grants a specific username an access_role ('viewer'|'sender'|'manager').
    """
    mode: Literal["generate", "claim", "grant_user"] = "generate"
    pairing_code: Optional[str] = Field(None, min_length=4, max_length=16)
    target_username: Optional[str] = Field(None, min_length=1, max_length=64)
    access_role: Literal["viewer", "sender", "manager"] = "sender"


class DevicePairResponse(BaseModel):
    device_id: str
    mode: str
    pairing_code: Optional[str] = None
    expires_at: Optional[datetime] = None
    device_token: Optional[str] = None
    granted_username: Optional[str] = None
    granted_role: Optional[str] = None
    message: str


class DeviceRevokeRequest(BaseModel):
    user_id: Optional[str] = None
    revoke_device_tokens: bool = True


class DeviceRevokeResponse(BaseModel):
    device_id: str
    revoked_access_count: int
    device_tokens_revoked: bool
    message: str


class HeartbeatRequest(BaseModel):
    tracking_status: Optional[Literal["ACTIVE", "PAUSED", "STOPPED"]] = None
    battery_level: Optional[float] = Field(None, ge=0.0, le=100.0)


class HeartbeatResponse(BaseModel):
    device_id: str
    connection_status: str
    tracking_status: str
    location_status: str
    last_heartbeat_at: datetime
