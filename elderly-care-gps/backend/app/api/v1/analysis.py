import csv
import io
import json

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.adapters.base import FilterInputPoint, FilterParams
from app.database.session import get_db
from app.schemas.analysis import (
    AnalysisCompareRequest,
    AnalysisCompareResponse,
    AnalysisExportRequest,
    ExternalDatasetCompareRequest,
    ExternalDatasetExportRequest,
    ExternalDatasetParseResponse,
    ExternalGpsRecordSchema,
)
from app.services.analysis_service import AnalysisService
from app.services.auth_service import AuthContext, check_device_permission, get_auth_context
from app.services.external_dataset_service import parse_external_gps_dataset
from app.utils.time_utils import ensure_utc

router = APIRouter(prefix="/api/v1/gps/analysis", tags=["GPS Analysis Lab (Phase 2)"])


def _render_export_response(comparison: AnalysisCompareResponse, fmt: str, base_name: str) -> StreamingResponse:
    if fmt == "json":
        content = json.dumps(comparison.model_dump(mode="json"), indent=2, ensure_ascii=False)
        filename = f"{base_name}.json"
        return StreamingResponse(
            iter([content]),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "algorithm",
            "event_id",
            "recorded_at_utc",
            "raw_latitude",
            "raw_longitude",
            "filtered_latitude",
            "filtered_longitude",
            "displacement_from_raw_m",
            "accuracy_m",
            "dt_sec",
            "derived_speed_mps",
            "quality_status",
            "is_outlier",
            "was_modified",
            "was_dropped",
            "segment_index",
            "note",
        ]
    )
    for algo_key, algo_res in comparison.results.items():
        for p in algo_res.points:
            writer.writerow(
                [
                    algo_key,
                    p.event_id,
                    p.recorded_at.isoformat(),
                    p.raw_latitude,
                    p.raw_longitude,
                    p.latitude,
                    p.longitude,
                    p.displacement_from_raw_m,
                    "" if p.accuracy_m is None else p.accuracy_m,
                    "" if p.dt_sec is None else p.dt_sec,
                    "" if p.derived_speed_mps is None else p.derived_speed_mps,
                    p.quality_status,
                    p.is_outlier,
                    p.was_modified,
                    p.was_dropped,
                    p.segment_index,
                    p.note or "",
                ]
            )
    buf.seek(0)
    filename = f"{base_name}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/compare", response_model=AnalysisCompareResponse)
def compare_gps_filters(
    payload: AnalysisCompareRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """
    Read-only comparison of Phase 1 & Phase 2 GPS filtering algorithms.
    Never modifies raw location_records in the database.
    """
    device = check_device_permission(db, auth, payload.device_id, "view")
    service = AnalysisService(db)
    return service.compare_algorithms(device, payload)


@router.post("/export")
def export_analysis_comparison(
    payload: AnalysisExportRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, payload.device_id, "view")
    service = AnalysisService(db)
    comparison = service.compare_algorithms(device, payload)
    return _render_export_response(comparison, payload.format, f"gps_analysis_{device.id[:8]}")


@router.post("/external/parse", response_model=ExternalDatasetParseResponse)
async def parse_external_dataset_file(
    file: UploadFile = File(...),
    auth: AuthContext = Depends(get_auth_context),
):
    """
    Stateless parser & validator for external GPX / CSV / JSON GPS files (Phase 2.4).
    Strictly isolated from SQLite and realtime elderly monitoring.
    """
    if not auth.user:
        raise HTTPException(status_code=403, detail="Yêu cầu đăng nhập người dùng để nhập dữ liệu kiểm thử.")
    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="File tải lên bị rỗng.")
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Kích thước file vượt quá giới hạn 10 MB.")
    try:
        parsed = parse_external_gps_dataset(file.filename or "external_dataset", content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Không thể đọc file dữ liệu GPS: {exc}")

    if parsed.valid_points_count == 0:
        raise HTTPException(status_code=400, detail="Không tìm thấy bản ghi GPS hợp lệ nào trong file.")

    return ExternalDatasetParseResponse(
        dataset_name=parsed.dataset_name,
        file_format=parsed.file_format,
        total_raw_points=parsed.total_raw_points,
        valid_points_count=parsed.valid_points_count,
        rejected_points_count=parsed.rejected_points_count,
        rejection_reasons=parsed.rejection_reasons,
        duplicate_timestamps_count=parsed.duplicate_timestamps_count,
        out_of_order_count=parsed.out_of_order_count,
        duplicate_coords_count=parsed.duplicate_coords_count,
        missing_accuracy_count=parsed.missing_accuracy_count,
        missing_speed_count=parsed.missing_speed_count,
        missing_altitude_count=parsed.missing_altitude_count,
        bbox=parsed.bbox,
        start_time=parsed.start_time,
        end_time=parsed.end_time,
        raw_distance_m=parsed.raw_distance_m,
        records=[
            ExternalGpsRecordSchema(
                event_id=r.event_id,
                index=r.index,
                recorded_at=r.recorded_at,
                latitude=r.latitude,
                longitude=r.longitude,
                altitude_m=r.altitude_m,
                accuracy_m=r.accuracy_m,
                speed_mps=r.speed_mps,
                heading_deg=r.heading_deg,
                hdop=r.hdop,
                derived_speed_mps=r.derived_speed_mps,
                quality_status=r.quality_status,
                is_outlier=r.is_outlier,
                source=r.source,
            )
            for r in parsed.records
        ],
    )


@router.post("/external/compare", response_model=AnalysisCompareResponse)
def compare_external_dataset(
    payload: ExternalDatasetCompareRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """
    Runs GPS filtering & local Map Matching on imported external records without touching SQLite.
    """
    if not auth.user:
        raise HTTPException(status_code=403, detail="Yêu cầu đăng nhập người dùng để phân tích dữ liệu kiểm thử.")
    raw_inputs = [
        FilterInputPoint(
            event_id=r.event_id,
            latitude=r.latitude,
            longitude=r.longitude,
            recorded_at=ensure_utc(r.recorded_at) or r.recorded_at,
            accuracy_m=r.accuracy_m,
            speed_mps=r.speed_mps,
            heading_deg=r.heading_deg,
            quality_status=r.quality_status,
            is_outlier=r.is_outlier,
        )
        for r in payload.records
    ]
    service = AnalysisService(db)
    return service.compare_raw_inputs(
        raw_inputs=raw_inputs,
        device_id="external-dataset",
        device_name=f"[External] {payload.dataset_name}",
        is_simulated=False,
        algorithms=payload.algorithms,
        params=FilterParams(**payload.params.model_dump()),
    )


@router.post("/external/export")
def export_external_dataset_comparison(
    payload: ExternalDatasetExportRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    if not auth.user:
        raise HTTPException(status_code=403, detail="Yêu cầu đăng nhập người dùng để xuất kết quả kiểm thử.")
    raw_inputs = [
        FilterInputPoint(
            event_id=r.event_id,
            latitude=r.latitude,
            longitude=r.longitude,
            recorded_at=ensure_utc(r.recorded_at) or r.recorded_at,
            accuracy_m=r.accuracy_m,
            speed_mps=r.speed_mps,
            heading_deg=r.heading_deg,
            quality_status=r.quality_status,
            is_outlier=r.is_outlier,
        )
        for r in payload.records
    ]
    service = AnalysisService(db)
    comparison = service.compare_raw_inputs(
        raw_inputs=raw_inputs,
        device_id="external-dataset",
        device_name=f"[External] {payload.dataset_name}",
        is_simulated=False,
        algorithms=payload.algorithms,
        params=FilterParams(**payload.params.model_dump()),
    )
    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in payload.dataset_name)[:40]
    return _render_export_response(comparison, payload.format, f"external_analysis_{safe_name}")
