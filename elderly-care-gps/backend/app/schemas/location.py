from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class TrackingStartRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=64)


class TrackingStopRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=64)
    session_id: Optional[str] = None


class TrackingSessionResponse(BaseModel):
    id: str
    device_id: str
    started_at: datetime
    stopped_at: Optional[datetime] = None
    status: str

    model_config = {"from_attributes": True}


class TrackingStatusResponse(BaseModel):
    device_id: str
    connection_status: str
    tracking_status: str
    location_status: str
    active_session: Optional[TrackingSessionResponse] = None
    last_location_at: Optional[datetime] = None
    last_heartbeat_at: Optional[datetime] = None
    thresholds: dict


class LocationIngestRequest(BaseModel):
    schema_version: int = Field(1, ge=1, le=10)
    event_id: str = Field(..., min_length=1, max_length=64)
    device_id: str = Field(..., min_length=1, max_length=64)
    session_id: Optional[str] = Field(None, max_length=64)
    source: Literal[
        "browser_real",
        "simulated",
        "android_native",
        "ios_native",
        "smartwatch",
        "gps_tracker",
    ] = "browser_real"
    latitude: float
    longitude: float
    accuracy_m: Optional[float] = None
    altitude_m: Optional[float] = None
    speed_mps: Optional[float] = None
    heading_deg: Optional[float] = None
    recorded_at: datetime


class LocationRecordResponse(BaseModel):
    id: str
    event_id: str
    device_id: str
    session_id: Optional[str] = None
    schema_version: int
    source: str
    latitude: float
    longitude: float
    accuracy_m: Optional[float] = None
    altitude_m: Optional[float] = None
    speed_mps: Optional[float] = None
    heading_deg: Optional[float] = None
    recorded_at: datetime
    received_at: datetime
    quality_status: str
    is_outlier: bool
    rejection_reason: Optional[str] = None
    is_simulated: bool

    model_config = {"from_attributes": True}


class LocationIngestResponse(BaseModel):
    accepted: bool
    duplicate: bool = False
    is_latest: bool = False
    record: Optional[LocationRecordResponse] = None
    message: str


class LocationBatchRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=64)
    records: List[LocationIngestRequest]


class LocationBatchItemResult(BaseModel):
    event_id: str
    status: Literal["accepted", "duplicate", "rejected"]
    is_outlier: bool = False
    quality_status: Optional[str] = None
    error: Optional[str] = None


class LocationBatchResponse(BaseModel):
    total: int
    accepted_count: int
    duplicate_count: int
    rejected_count: int
    results: List[LocationBatchItemResult]


class HistoryGapItem(BaseModel):
    from_event_id: str
    to_event_id: str
    from_lat: float
    from_lon: float
    to_lat: float
    to_lon: float
    gap_seconds: float
    straight_line_m: float


class LocationHistoryResponse(BaseModel):
    device_id: str
    mode: Literal["raw", "filtered"]
    page: int
    page_size: int
    total: int
    total_pages: int
    segment_gap_seconds: int
    items: List[LocationRecordResponse]
    segments: List[List[str]]  # lists of event_ids grouped by continuous observation
    gaps: List[HistoryGapItem] = Field(default_factory=list)


class LocationSummaryResponse(BaseModel):
    device_id: str
    is_simulated: bool
    total_records: int
    valid_records: int
    outlier_count: int
    low_quality_count: int
    estimated_distance_m: float
    mean_accuracy_m: Optional[float] = None
    median_accuracy_m: Optional[float] = None
    first_recorded_at: Optional[datetime] = None
    last_recorded_at: Optional[datetime] = None
    segment_count: int
    distance_disclaimer: str = (
        "Quãng đường là giá trị ước tính từ các mẫu GPS đã lọc nhiễu cơ bản, "
        "không phải quãng đường thực tế đã được xác minh."
    )
