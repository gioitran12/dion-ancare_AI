import csv
import io
import math
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.models import DeviceStatus, Geofence
from app.repositories.location_repository import LocationRepository
from app.schemas.location import (
    LocationBatchItemResult,
    LocationBatchRequest,
    LocationBatchResponse,
    LocationHistoryResponse,
    LocationIngestRequest,
    LocationIngestResponse,
    LocationRecordResponse,
    LocationSummaryResponse,
)
from app.services.alert_service import AlertService
from app.services.auth_service import AuthContext, check_device_permission, get_auth_context
from app.services.device_status_service import compute_live_status
from app.services.geofence_service import GeofenceService, serialize_geofence_event
from app.services.location_service import LocationService, serialize_location
from app.services.safety_monitoring_service import SafetyMonitoringService
from app.utils.time_utils import ensure_utc
from app.websocket.manager import ws_manager

router = APIRouter(prefix="/api/v1/gps", tags=["Locations"])


@router.post("/locations", response_model=LocationIngestResponse, status_code=status.HTTP_201_CREATED)
async def ingest_location(
    payload: LocationIngestRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, payload.device_id, "send")
    service = LocationService(db)
    accepted, is_dup, is_latest, record, msg = service.ingest_single(device, payload)

    if not accepted or record is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=msg,
        )

    # Evaluate active geofences & Smart Safety Monitoring (Prolonged Absence + Central Alert System)
    if not is_dup:
        gf_events = GeofenceService(db).evaluate_location(device, record)
        for gfe in gf_events:
            gf_obj = db.get(Geofence, gfe.geofence_id)
            serialized_ev = serialize_geofence_event(
                gfe,
                geofence_name=gf_obj.name if gf_obj else None,
                geofence_category=gf_obj.category if gf_obj else None,
                device_name=device.device_name,
                elderly_id=device.external_device_id,
            )
            await ws_manager.broadcast_event(
                device_id=device.id,
                elderly_id=device.external_device_id,
                user_id=auth.user.id if auth.user else None,
                event_type=gfe.event_type,
                event_id=gfe.event_id,
                payload={"geofence_event": serialized_ev.model_dump(mode="json")},
            )

        safety_svc = SafetyMonitoringService(db)
        new_alerts = safety_svc.handle_geofence_events(device, gf_events)
        new_alerts.extend(safety_svc.on_valid_location_received(device, record))

        # Phase 6.1: Update Activity Recognition session (never interferes with Geofencing/Safety alerts)
        from app.services.activity_recognition_service import ActivitySessionService
        act_svc = ActivitySessionService(db)
        act_svc.process_location(device, record)

        # Phase 7.4/7.5: Evaluate Routine Deviation (Option B — never alerts on new place alone or offline stale points)
        if is_latest:
            from app.services.routine_anomaly_service import RoutineAnomalyService
            _, routine_alerts = RoutineAnomalyService(db).evaluate_realtime_location(device, record)
            if routine_alerts:
                new_alerts.extend(routine_alerts)

        if new_alerts:
            alert_svc = AlertService(db)
            for al in alert_svc.serialize_alerts(new_alerts):
                await ws_manager.broadcast_event(
                    device_id=device.id,
                    elderly_id=device.external_device_id,
                    user_id=auth.user.id if auth.user else None,
                    event_type="ALERT_CREATED",
                    event_id=al.event_id,
                    payload={"alert": al.model_dump(mode="json")},
                )

    # Only broadcast newly accepted, latest records (never duplicates or stale late-arriving records)
    if not is_dup and is_latest:
        status_row = db.get(DeviceStatus, device.id)
        live = compute_live_status(db, device.id, status_row)
        await ws_manager.broadcast_event(
            device_id=device.id,
            elderly_id=device.external_device_id,
            user_id=auth.user.id if auth.user else None,
            event_type="LOCATION_UPDATED",
            event_id=record.event_id,
            payload={
                "location": serialize_location(record),
                "status": {
                    "connection_status": live["connection_status"],
                    "tracking_status": live["tracking_status"],
                    "location_status": live["location_status"],
                },
            },
        )
        # Emit ACTIVITY_UPDATED after LOCATION_UPDATED to preserve backward-compatible WS ordering
        from app.services.activity_recognition_service import ActivitySessionService
        curr_act = ActivitySessionService(db).get_current_activity(device)
        await ws_manager.broadcast_event(
            device_id=device.id,
            elderly_id=device.external_device_id,
            user_id=auth.user.id if auth.user else None,
            event_type="ACTIVITY_UPDATED",
            event_id=f"act:{record.event_id}",
            payload={"activity": curr_act.model_dump(mode="json")},
        )

    return LocationIngestResponse(
        accepted=True,
        duplicate=is_dup,
        is_latest=is_latest,
        record=LocationRecordResponse.model_validate(record),
        message=msg,
    )


@router.post("/locations/batch", response_model=LocationBatchResponse)
async def ingest_location_batch(
    payload: LocationBatchRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if len(payload.records) > settings.GPS_MAX_BATCH_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Kích thước batch vượt quá giới hạn tối đa ({settings.GPS_MAX_BATCH_SIZE} bản ghi).",
        )

    device = check_device_permission(db, auth, payload.device_id, "send")
    service = LocationService(db)

    # Sort chronologically so outlier assessment compares in true recording order
    sorted_records = sorted(
        payload.records,
        key=lambda r: ensure_utc(r.recorded_at) or datetime.min,
    )

    results: list[LocationBatchItemResult] = []
    accepted_count = 0
    duplicate_count = 0
    rejected_count = 0
    newest_record = None

    for item in sorted_records:
        if item.device_id != device.id:
            rejected_count += 1
            results.append(
                LocationBatchItemResult(
                    event_id=item.event_id,
                    status="rejected",
                    error="device_id trong bản ghi không khớp với thiết bị của batch.",
                )
            )
            continue

        accepted, is_dup, is_latest, record, msg = service.ingest_single(device, item)
        if not accepted or record is None:
            rejected_count += 1
            results.append(
                LocationBatchItemResult(
                    event_id=item.event_id,
                    status="rejected",
                    error=msg,
                )
            )
        elif is_dup:
            duplicate_count += 1
            results.append(
                LocationBatchItemResult(
                    event_id=item.event_id,
                    status="duplicate",
                    is_outlier=record.is_outlier,
                    quality_status=record.quality_status,
                )
            )
        else:
            accepted_count += 1
            results.append(
                LocationBatchItemResult(
                    event_id=item.event_id,
                    status="accepted",
                    is_outlier=record.is_outlier,
                    quality_status=record.quality_status,
                )
            )
            gf_events = GeofenceService(db).evaluate_location(device, record)
            for gfe in gf_events:
                gf_obj = db.get(Geofence, gfe.geofence_id)
                serialized_ev = serialize_geofence_event(
                    gfe,
                    geofence_name=gf_obj.name if gf_obj else None,
                    geofence_category=gf_obj.category if gf_obj else None,
                    device_name=device.device_name,
                    elderly_id=device.external_device_id,
                )
                await ws_manager.broadcast_event(
                    device_id=device.id,
                    elderly_id=device.external_device_id,
                    user_id=auth.user.id if auth.user else None,
                    event_type=gfe.event_type,
                    event_id=gfe.event_id,
                    payload={"geofence_event": serialized_ev.model_dump(mode="json")},
                )
            safety_svc = SafetyMonitoringService(db)
            new_alerts = safety_svc.handle_geofence_events(device, gf_events)
            new_alerts.extend(safety_svc.on_valid_location_received(device, record))
            from app.services.activity_recognition_service import ActivitySessionService
            ActivitySessionService(db).process_location(device, record)
            if new_alerts:
                alert_svc = AlertService(db)
                for al in alert_svc.serialize_alerts(new_alerts):
                    await ws_manager.broadcast_event(
                        device_id=device.id,
                        elderly_id=device.external_device_id,
                        user_id=auth.user.id if auth.user else None,
                        event_type="ALERT_CREATED",
                        event_id=al.event_id,
                        payload={"alert": al.model_dump(mode="json")},
                    )
            if is_latest:
                newest_record = record

    if newest_record is not None:
        status_row = db.get(DeviceStatus, device.id)
        live = compute_live_status(db, device.id, status_row)
        await ws_manager.broadcast_event(
            device_id=device.id,
            elderly_id=device.external_device_id,
            user_id=auth.user.id if auth.user else None,
            event_type="LOCATION_UPDATED",
            event_id=newest_record.event_id,
            payload={
                "location": serialize_location(newest_record),
                "status": {
                    "connection_status": live["connection_status"],
                    "tracking_status": live["tracking_status"],
                    "location_status": live["location_status"],
                },
            },
        )

    return LocationBatchResponse(
        total=len(payload.records),
        accepted_count=accepted_count,
        duplicate_count=duplicate_count,
        rejected_count=rejected_count,
        results=results,
    )


@router.get("/devices/{device_id}/locations/latest", response_model=Optional[LocationRecordResponse])
def get_latest_location(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    repo = LocationRepository(db)
    latest = repo.get_latest_for_device(device.id)
    if not latest:
        return None
    return LocationRecordResponse.model_validate(latest)


@router.get("/devices/{device_id}/locations/history", response_model=LocationHistoryResponse)
def get_location_history(
    device_id: str,
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    mode: Literal["raw", "filtered"] = Query("filtered"),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    service = LocationService(db)
    settings = get_settings()

    start_utc = ensure_utc(from_time)
    end_utc = ensure_utc(to_time)
    items, total = service.repo.query_history(
        device_id=device.id,
        start_time=start_utc,
        end_time=end_utc,
        filtered_only=(mode == "filtered"),
        page=page,
        page_size=page_size,
    )
    segments = service.build_segments(items)
    gaps = service.build_gaps(items)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    return LocationHistoryResponse(
        device_id=device.id,
        mode=mode,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        segment_gap_seconds=settings.GPS_SEGMENT_GAP_SECONDS,
        items=[LocationRecordResponse.model_validate(r) for r in items],
        segments=segments,
        gaps=gaps,
    )


@router.get("/devices/{device_id}/locations/summary", response_model=LocationSummaryResponse)
def get_location_summary(
    device_id: str,
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    service = LocationService(db)
    return service.compute_summary(
        device=device,
        start_time=ensure_utc(from_time),
        end_time=ensure_utc(to_time),
    )


@router.get("/devices/{device_id}/locations/export")
def export_locations_csv(
    device_id: str,
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    mode: Literal["raw", "filtered"] = Query("raw"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "view")
    repo = LocationRepository(db)
    records = repo.query_all_in_range(
        device_id=device.id,
        start_time=ensure_utc(from_time),
        end_time=ensure_utc(to_time),
    )
    if mode == "filtered":
        records = [r for r in records if not r.is_outlier]

    buf = io.StringIO()
    # UTF-8 BOM for clean Vietnamese display in Excel
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "event_id",
            "device_id",
            "session_id",
            "source",
            "is_simulated",
            "latitude",
            "longitude",
            "accuracy_m",
            "altitude_m",
            "speed_mps",
            "heading_deg",
            "quality_status",
            "is_outlier",
            "rejection_reason",
            "recorded_at_utc",
            "received_at_utc",
        ]
    )
    for r in records:
        writer.writerow(
            [
                r.event_id,
                r.device_id,
                r.session_id or "",
                r.source,
                r.is_simulated,
                r.latitude,
                r.longitude,
                "" if r.accuracy_m is None else r.accuracy_m,
                "" if r.altitude_m is None else r.altitude_m,
                "" if r.speed_mps is None else r.speed_mps,
                "" if r.heading_deg is None else r.heading_deg,
                r.quality_status,
                r.is_outlier,
                r.rejection_reason or "",
                ensure_utc(r.recorded_at).isoformat() if r.recorded_at else "",
                ensure_utc(r.received_at).isoformat() if r.received_at else "",
            ]
        )

    buf.seek(0)
    filename = f"gps_history_{device.id[:8]}_{mode}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/devices/{device_id}/locations")
def delete_device_locations(
    device_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    device = check_device_permission(db, auth, device_id, "manage")
    repo = LocationRepository(db)
    deleted_count = repo.delete_all_for_device(device.id)

    status_row = db.get(DeviceStatus, device.id)
    if status_row:
        status_row.last_location_at = None
    db.commit()

    return {
        "deleted": True,
        "device_id": device.id,
        "deleted_count": deleted_count,
        "message": f"Đã xóa {deleted_count} bản ghi GPS của thiết bị.",
    }


@router.post("/simulation/route")
def snap_simulation_route(
    payload: dict,
    auth: AuthContext = Depends(get_auth_context),
):
    """
    Compute real OpenStreetMap road-snapped geometry for Simulation Mode (/simulation).
    Uses the same RoutingProviderInterface (Local OSM A* + FOSSGIS OSM Foot/Car).
    NEVER silently returns straight lines on failure.
    """
    if not auth.user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Vui lòng đăng nhập.")
    if auth.user.role == "elderly":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản người cao tuổi không có quyền gọi API định tuyến mô phỏng.",
        )
    from app.schemas.scenario import RouteSnapRequest
    from app.services.routing_provider import resolve_route

    req = RouteSnapRequest(**payload)
    return resolve_route(
        waypoints=req.waypoints,
        movement_profile=req.movement_profile,
        provider=req.provider,
        freehand=req.freehand,
        request_alternatives=False,
    )
