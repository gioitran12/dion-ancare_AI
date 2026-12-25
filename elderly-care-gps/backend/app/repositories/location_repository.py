from datetime import datetime
from typing import List, Optional, Tuple

from sqlalchemy import asc, delete, desc, func, select
from sqlalchemy.orm import Session

from app.models import LocationRecord


class LocationRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_event_id(self, event_id: str) -> Optional[LocationRecord]:
        return self.db.scalar(
            select(LocationRecord).where(LocationRecord.event_id == event_id)
        )

    def get_latest_for_device(self, device_id: str) -> Optional[LocationRecord]:
        return self.db.scalar(
            select(LocationRecord)
            .where(LocationRecord.device_id == device_id)
            .order_by(desc(LocationRecord.recorded_at))
            .limit(1)
        )

    def get_previous_non_outlier_before(
        self, device_id: str, recorded_at: datetime
    ) -> Optional[LocationRecord]:
        return self.db.scalar(
            select(LocationRecord)
            .where(
                LocationRecord.device_id == device_id,
                LocationRecord.is_outlier.is_(False),
                LocationRecord.recorded_at <= recorded_at,
            )
            .order_by(desc(LocationRecord.recorded_at))
            .limit(1)
        )

    def create(self, record: LocationRecord) -> LocationRecord:
        self.db.add(record)
        self.db.flush()
        return record

    def query_history(
        self,
        device_id: str,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        filtered_only: bool = False,
        page: int = 1,
        page_size: int = 100,
    ) -> Tuple[List[LocationRecord], int]:
        stmt = select(LocationRecord).where(LocationRecord.device_id == device_id)
        count_stmt = select(func.count(LocationRecord.id)).where(
            LocationRecord.device_id == device_id
        )

        if start_time is not None:
            stmt = stmt.where(LocationRecord.recorded_at >= start_time)
            count_stmt = count_stmt.where(LocationRecord.recorded_at >= start_time)
        if end_time is not None:
            stmt = stmt.where(LocationRecord.recorded_at <= end_time)
            count_stmt = count_stmt.where(LocationRecord.recorded_at <= end_time)
        if filtered_only:
            stmt = stmt.where(LocationRecord.is_outlier.is_(False))
            count_stmt = count_stmt.where(LocationRecord.is_outlier.is_(False))

        total = int(self.db.scalar(count_stmt) or 0)
        offset = (page - 1) * page_size
        items = list(
            self.db.scalars(
                stmt.order_by(asc(LocationRecord.recorded_at))
                .offset(offset)
                .limit(page_size)
            ).all()
        )
        return items, total

    def query_all_in_range(
        self,
        device_id: str,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> List[LocationRecord]:
        stmt = select(LocationRecord).where(LocationRecord.device_id == device_id)
        if start_time is not None:
            stmt = stmt.where(LocationRecord.recorded_at >= start_time)
        if end_time is not None:
            stmt = stmt.where(LocationRecord.recorded_at <= end_time)
        return list(self.db.scalars(stmt.order_by(asc(LocationRecord.recorded_at))).all())

    def delete_all_for_device(self, device_id: str) -> int:
        result = self.db.execute(
            delete(LocationRecord).where(LocationRecord.device_id == device_id)
        )
        return result.rowcount or 0
