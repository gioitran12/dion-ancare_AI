import statistics
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Device, DeviceStatus, LocationRecord, TrackingSession
from app.repositories.location_repository import LocationRepository
from app.schemas.location import (
    LocationIngestRequest,
    LocationRecordResponse,
    LocationSummaryResponse,
)
from app.services.gps_processing_service import ReferencePoint, assess_gps_point
from app.services.validation_service import validate_location_payload
from app.utils.geo import haversine_distance_m
from app.utils.time_utils import ensure_utc


class LocationService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = LocationRepository(db)

    def ingest_single(
        self,
        device: Device,
        payload: LocationIngestRequest,
        *,
        virtual_now_utc: Optional[datetime] = None,
        allow_historical_replay: bool = False,
    ) -> Tuple[bool, bool, bool, Optional[LocationRecord], str]:
        """
        Returns: (accepted, is_duplicate, is_latest, record, message)
        Server enforces authoritative device_id and is_simulated/source consistency.
        """
        # 1. Idempotency check via event_id
        existing = self.repo.get_by_event_id(payload.event_id)
        if existing:
            return True, True, False, existing, "Bản ghi trùng event_id đã tồn tại (idempotent)."

        # 2. Validate coordinates, accuracy, speed, heading, timestamp
        val = validate_location_payload(
            latitude=payload.latitude,
            longitude=payload.longitude,
            accuracy_m=payload.accuracy_m,
            altitude_m=payload.altitude_m,
            speed_mps=payload.speed_mps,
            heading_deg=payload.heading_deg,
            recorded_at=payload.recorded_at,
            now_utc=virtual_now_utc,
            allow_historical_replay=allow_historical_replay,
        )
        if not val.valid:
            return False, False, False, None, val.message or "Dữ liệu GPS không hợp lệ."

        # 3. Validate session if provided
        session_id = payload.session_id
        if session_id:
            session_obj = self.db.get(TrackingSession, session_id)
            if not session_obj or session_obj.device_id != device.id:
                return False, False, False, None, "Phiên theo dõi (session_id) không hợp lệ cho thiết bị này."

        # 4. Enforce source & simulation isolation server-side
        # Reject simulated payloads sent to a REAL device instead of silently relabeling them!
        is_simulated = bool(device.is_simulated)
        if not is_simulated and payload.source == "simulated":
            return (
                False,
                False,
                False,
                None,
                "Không được phép gửi dữ liệu mô phỏng (source=simulated) vào thiết bị thật.",
            )
        authoritative_source = "simulated" if is_simulated else payload.source

        rec_utc = ensure_utc(payload.recorded_at)
        assert rec_utc is not None
        now_utc = ensure_utc(virtual_now_utc) or datetime.now(timezone.utc)

        # 5. Find previous valid point chronologically before rec_utc for outlier assessment
        prev = self.repo.get_previous_non_outlier_before(device.id, rec_utc)
        prev_ref = (
            ReferencePoint(
                latitude=prev.latitude,
                longitude=prev.longitude,
                accuracy_m=prev.accuracy_m,
                recorded_at=prev.recorded_at,
            )
            if prev
            else None
        )

        assessment = assess_gps_point(
            latitude=payload.latitude,
            longitude=payload.longitude,
            accuracy_m=payload.accuracy_m,
            speed_mps=payload.speed_mps,
            recorded_at=rec_utc,
            prev_point=prev_ref,
        )

        # 6. Check whether this record is newer than the current latest record
        current_latest = self.repo.get_latest_for_device(device.id)
        is_latest = (
            current_latest is None
            or rec_utc >= ensure_utc(current_latest.recorded_at)  # type: ignore[operator]
        )

        record = LocationRecord(
            event_id=payload.event_id,
            device_id=device.id,
            session_id=session_id,
            schema_version=payload.schema_version,
            source=authoritative_source,
            latitude=payload.latitude,
            longitude=payload.longitude,
            accuracy_m=payload.accuracy_m,
            altitude_m=payload.altitude_m,
            speed_mps=payload.speed_mps,
            heading_deg=payload.heading_deg,
            recorded_at=rec_utc,
            received_at=now_utc,
            quality_status=assessment.quality_status,
            is_outlier=assessment.is_outlier,
            rejection_reason=assessment.rejection_reason,
            is_simulated=is_simulated,
        )
        self.repo.create(record)

        # 7. Update device & device_status without letting late data overwrite a newer timestamp
        device.last_seen_at = now_utc
        status_row = self.db.get(DeviceStatus, device.id)
        if not status_row:
            status_row = DeviceStatus(
                device_id=device.id,
                connection_status="ONLINE",
                tracking_status="ACTIVE",
                last_location_at=rec_utc,
                last_heartbeat_at=now_utc,
                updated_at=now_utc,
            )
            self.db.add(status_row)
        else:
            status_row.connection_status = "ONLINE"
            status_row.last_heartbeat_at = now_utc
            status_row.updated_at = now_utc
            prev_loc_at = ensure_utc(status_row.last_location_at)
            if prev_loc_at is None or rec_utc >= prev_loc_at:
                status_row.last_location_at = rec_utc

        self.db.commit()
        self.db.refresh(record)
        return True, False, is_latest, record, "Đã tiếp nhận bản ghi vị trí."

    @staticmethod
    def _is_segment_gap(
        prev_rec: LocationRecord, curr_rec: LocationRecord
    ) -> Tuple[bool, float, float]:
        settings = get_settings()
        t1 = ensure_utc(prev_rec.recorded_at)
        t2 = ensure_utc(curr_rec.recorded_at)
        dt = (t2 - t1).total_seconds() if (t1 and t2) else 0.0
        dist = haversine_distance_m(
            prev_rec.latitude, prev_rec.longitude, curr_rec.latitude, curr_rec.longitude
        )
        is_gap = (dt > settings.GPS_SEGMENT_GAP_SECONDS) or (
            dt > settings.GPS_SEGMENT_SHORT_GAP_SECONDS
            and dist > settings.GPS_SEGMENT_SHORT_GAP_DISTANCE_M
        )
        return is_gap, dt, dist

    def build_segments(self, records: List[LocationRecord]) -> List[List[str]]:
        """Group chronologically ordered records into continuous segments, splitting on signal gaps."""
        segments: List[List[str]] = []
        current: List[str] = []
        prev_rec: Optional[LocationRecord] = None

        for rec in records:
            if prev_rec is not None:
                is_gap, _dt, _dist = self._is_segment_gap(prev_rec, rec)
                if is_gap:
                    if current:
                        segments.append(current)
                    current = []
            current.append(rec.event_id)
            prev_rec = rec

        if current:
            segments.append(current)
        return segments

    def build_gaps(self, records: List[LocationRecord]) -> List[dict]:
        """Return unobserved signal gaps so UI can optionally display dashed warnings (never solid routes)."""
        gaps: List[dict] = []
        for i in range(1, len(records)):
            prev_rec, curr_rec = records[i - 1], records[i]
            is_gap, dt, dist = self._is_segment_gap(prev_rec, curr_rec)
            if is_gap:
                gaps.append(
                    {
                        "from_event_id": prev_rec.event_id,
                        "to_event_id": curr_rec.event_id,
                        "from_lat": prev_rec.latitude,
                        "from_lon": prev_rec.longitude,
                        "to_lat": curr_rec.latitude,
                        "to_lon": curr_rec.longitude,
                        "gap_seconds": round(dt, 2),
                        "straight_line_m": round(dist, 2),
                    }
                )
        return gaps

    @staticmethod
    def compute_observed_distance_m(records: List[LocationRecord]) -> Tuple[float, int]:
        """
        Unified observed-distance calculation shared by Route History (`/history`)
        and Daily Activity Report (`/map`).
        Rules:
        - Chronologically ordered by `recorded_at`.
        - Excludes outliers (`is_outlier`) and `VERY_POOR` quality points.
        - Strictly skips unobserved signal gaps (`_is_segment_gap`) — NEVER adds straight-line
          distance across signal-loss gaps.
        - Suppresses stationary GPS micro-drift (when both points have low/zero speed and
          displacement is within stationary jitter noise floor).
        Returns `(total_distance_m, segment_count)`.
        """
        valid = sorted(
            [r for r in records if not r.is_outlier],
            key=lambda x: ensure_utc(x.recorded_at) or x.recorded_at,
        )
        if not valid:
            return 0.0, 0

        total_distance_m = 0.0
        segment_count = 1
        prev = valid[0]
        for curr in valid[1:]:
            is_gap, dt, d = LocationService._is_segment_gap(prev, curr)
            if is_gap:
                segment_count += 1
                prev = curr
                continue
            if curr.quality_status == "VERY_POOR" or prev.quality_status == "VERY_POOR":
                prev = curr
                continue
            if dt <= 0:
                prev = curr
                continue
            # Suppress stationary GPS drift: if effective speed < 0.35 m/s and displacement < jitter floor
            acc = max(prev.accuracy_m or 10.0, curr.accuracy_m or 10.0)
            implied_speed = d / dt
            reported_speed = curr.speed_mps if curr.speed_mps is not None else implied_speed
            drift_floor = min(15.0, max(3.0, 0.35 * acc))
            if d < drift_floor and implied_speed < 0.35 and reported_speed < 0.35:
                continue
            total_distance_m += d
            prev = curr

        return round(total_distance_m, 2), segment_count

    def compute_summary(
        self,
        device: Device,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> LocationSummaryResponse:
        all_records = self.repo.query_all_in_range(device.id, start_time, end_time)

        total_records = len(all_records)
        outliers = [r for r in all_records if r.is_outlier]
        low_quality = [r for r in all_records if r.quality_status in ("POOR", "VERY_POOR")]
        valid_records = [r for r in all_records if not r.is_outlier]

        accuracies = [r.accuracy_m for r in all_records if r.accuracy_m is not None]
        mean_acc = round(statistics.mean(accuracies), 2) if accuracies else None
        median_acc = round(statistics.median(accuracies), 2) if accuracies else None

        total_distance_m, segment_count = self.compute_observed_distance_m(all_records)

        return LocationSummaryResponse(
            device_id=device.id,
            is_simulated=device.is_simulated,
            total_records=total_records,
            valid_records=len(valid_records),
            outlier_count=len(outliers),
            low_quality_count=len(low_quality),
            estimated_distance_m=round(total_distance_m, 2),
            mean_accuracy_m=mean_acc,
            median_accuracy_m=median_acc,
            first_recorded_at=ensure_utc(all_records[0].recorded_at) if all_records else None,
            last_recorded_at=ensure_utc(all_records[-1].recorded_at) if all_records else None,
            segment_count=segment_count,
        )


def serialize_location(rec: LocationRecord) -> dict:
    return LocationRecordResponse.model_validate(rec).model_dump(mode="json")
