from datetime import datetime
from typing import Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

AlgorithmKey = Literal[
    "raw",
    "phase1_rules",
    "moving_average",
    "median",
    "kalman_standard",
    "kalman_adaptive",
    "kalman_adaptive_drift",
    "kalman_rts_smoother",
    "map_matching",
    "kalman_adaptive_map_matching",
    "kalman_adaptive_drift_map_matching",
]


class AnalysisParamsSchema(BaseModel):
    ma_window: int = Field(3, ge=1, le=15)
    ma_weighted: bool = True
    median_window: int = Field(3, ge=1, le=15)
    max_window_sec: float = Field(20.0, ge=0.0, le=3600.0)
    process_noise_a: float = Field(0.6, ge=0.05, le=10.0)
    standard_r_m: float = Field(10.0, ge=1.0, le=100.0)
    adaptive_r_scale: float = Field(0.7071, ge=0.1, le=3.0)
    min_r_m: float = Field(3.0, ge=1.0, le=50.0)
    max_r_m: float = Field(100.0, ge=10.0, le=500.0)
    default_r_m: float = Field(20.0, ge=1.0, le=200.0)
    gap_reset_sec: float = Field(60.0, ge=10.0, le=3600.0)
    short_gap_sec: float = Field(30.0, ge=5.0, le=300.0)
    short_gap_dist_m: float = Field(50.0, ge=10.0, le=500.0)
    stationary_drift_suppression: bool = False
    drift_radius_m: float = Field(6.0, ge=1.0, le=50.0)
    drift_speed_threshold_mps: float = Field(0.4, ge=0.05, le=3.0)
    map_matching_max_snap_m: float = Field(25.0, ge=5.0, le=100.0)
    map_matching_min_confidence: float = Field(0.45, ge=0.0, le=1.0)


class AnalysisCompareRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=64)
    from_time: Optional[datetime] = Field(None, alias="from")
    to_time: Optional[datetime] = Field(None, alias="to")
    algorithms: List[AlgorithmKey] = Field(
        default_factory=lambda: [
            "raw",
            "phase1_rules",
            "moving_average",
            "median",
            "kalman_standard",
            "kalman_adaptive",
        ]
    )
    params: AnalysisParamsSchema = Field(default_factory=AnalysisParamsSchema)

    model_config = {"populate_by_name": True}


class AnalysisExportRequest(AnalysisCompareRequest):
    format: Literal["csv", "json"] = "csv"


class AnalysisPointResponse(BaseModel):
    event_id: str
    recorded_at: datetime
    raw_latitude: float
    raw_longitude: float
    latitude: float
    longitude: float
    accuracy_m: Optional[float] = None
    speed_mps: Optional[float] = None
    quality_status: str
    is_outlier: bool
    was_modified: bool
    was_dropped: bool
    displacement_from_raw_m: float
    segment_index: int
    dt_sec: Optional[float] = None
    derived_speed_mps: Optional[float] = None
    note: Optional[str] = None


class AlgorithmMetricsResponse(BaseModel):
    algorithm: AlgorithmKey
    label: str
    is_causal: bool
    stationary_drift_suppression: bool
    total_distance_m: float
    unobserved_gap_distance_m: float = 0.0
    stationary_drift_distance_m: float
    stationary_max_radius_m: float
    mean_displacement_from_raw_m: float
    max_displacement_from_raw_m: float
    p95_displacement_from_raw_m: float
    mean_turn_angle_deg: Optional[float] = None
    points_total: int
    points_retained: int
    points_modified: int
    points_dropped: int
    processing_time_ms: float
    algorithmic_lag_samples: float
    irregular_dt_note: str
    map_match_confidence: Optional[float] = None
    map_match_status: Optional[str] = None
    matched_route_distance_m: Optional[float] = None


class DataGapResponse(BaseModel):
    from_event_id: str
    to_event_id: str
    from_lat: float
    from_lon: float
    to_lat: float
    to_lon: float
    gap_seconds: float
    triggered_reset: bool


class AlgorithmResultResponse(BaseModel):
    algorithm: AlgorithmKey
    label: str
    metrics: AlgorithmMetricsResponse
    points: List[AnalysisPointResponse]
    segments: List[List[str]]
    matched_route_polylines: List[List[Tuple[float, float]]] = Field(default_factory=list)


class AnalysisCompareResponse(BaseModel):
    device_id: str
    device_name: str
    is_simulated: bool
    has_ground_truth: bool = False
    ground_truth_notice: str = (
        "Chưa có dữ liệu Ground Truth tham chiếu. Khoảng cách giữa Raw GPS và Filtered GPS "
        "chỉ phản ánh độ dịch chuyển do bộ lọc, KHÔNG phải sai số vị trí thực tế hay RMSE."
    )
    record_count: int
    data_gaps: List[DataGapResponse]
    stationary_window_count: int
    results: Dict[str, AlgorithmResultResponse]


class ExternalGpsRecordSchema(BaseModel):
    event_id: str
    index: int
    recorded_at: datetime
    latitude: float
    longitude: float
    altitude_m: Optional[float] = None
    accuracy_m: Optional[float] = None
    speed_mps: Optional[float] = None
    heading_deg: Optional[float] = None
    hdop: Optional[float] = None
    derived_speed_mps: Optional[float] = None
    quality_status: str = "UNKNOWN"
    is_outlier: bool = False
    source: str = "external_dataset"


class ExternalDatasetParseResponse(BaseModel):
    dataset_name: str
    file_format: str
    total_raw_points: int
    valid_points_count: int
    rejected_points_count: int
    rejection_reasons: List[str] = Field(default_factory=list)
    duplicate_timestamps_count: int = 0
    out_of_order_count: int = 0
    duplicate_coords_count: int = 0
    missing_accuracy_count: int = 0
    missing_speed_count: int = 0
    missing_altitude_count: int = 0
    bbox: Optional[List[float]] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    raw_distance_m: float = 0.0
    isolation_notice: str = (
        "Dữ liệu kiểm thử bên ngoài được xử lý tách biệt hoàn toàn, KHÔNG ghi vào cơ sở dữ liệu "
        "và KHÔNG đưa vào luồng giám sát người cao tuổi."
    )
    records: List[ExternalGpsRecordSchema] = Field(default_factory=list)


class ExternalDatasetCompareRequest(BaseModel):
    dataset_name: str = Field("external_dataset", min_length=1, max_length=128)
    records: List[ExternalGpsRecordSchema] = Field(..., min_length=1, max_length=5000)
    algorithms: List[AlgorithmKey] = Field(
        default_factory=lambda: [
            "raw",
            "phase1_rules",
            "moving_average",
            "median",
            "kalman_standard",
            "kalman_adaptive",
            "kalman_adaptive_drift",
            "map_matching",
            "kalman_adaptive_map_matching",
        ]
    )
    params: AnalysisParamsSchema = Field(default_factory=AnalysisParamsSchema)


class ExternalDatasetExportRequest(ExternalDatasetCompareRequest):
    format: Literal["csv", "json"] = "csv"


class ExternalParseRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)


class ExternalPointInput(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=64)
    recorded_at: datetime
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    altitude_m: Optional[float] = None
    accuracy_m: Optional[float] = Field(None, ge=0.0)
    speed_mps: Optional[float] = Field(None, ge=0.0)
    heading_deg: Optional[float] = Field(None, ge=0.0, le=360.0)


class ExternalValidationSummary(BaseModel):
    detected_format: Literal["gpx", "csv", "json"]
    total_raw_points: int
    valid_points_count: int
    rejected_points_count: int
    rejection_reasons: Dict[str, int] = Field(default_factory=dict)
    missing_timestamp_count: int = 0
    missing_accuracy_count: int = 0
    missing_speed_count: int = 0
    duplicate_timestamp_count: int = 0
    duplicate_coord_count: int = 0
    out_of_order_count: int = 0
    raw_distance_m: float = 0.0
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None


class ExternalParseResponse(BaseModel):
    dataset_name: str
    validation: ExternalValidationSummary
    points: List[ExternalPointInput]


class ExternalCompareRequest(BaseModel):
    dataset_name: str = Field("external_dataset", min_length=1, max_length=255)
    points: List[ExternalPointInput] = Field(..., min_length=1, max_length=20000)
    algorithms: List[AlgorithmKey] = Field(
        default_factory=lambda: [
            "raw",
            "phase1_rules",
            "moving_average",
            "median",
            "kalman_standard",
            "kalman_adaptive",
            "kalman_adaptive_drift",
            "map_matching",
            "kalman_adaptive_map_matching",
        ]
    )
    params: AnalysisParamsSchema = Field(default_factory=AnalysisParamsSchema)


class ExternalExportRequest(ExternalCompareRequest):
    format: Literal["csv", "json"] = "csv"
