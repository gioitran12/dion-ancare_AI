"""
Extensible interface for Smart Safe Zone Suggestions (Section 11).

Stay Point Detection (DBSCAN / temporal clustering) is scheduled for a later phase.
Per Phase 4.1 requirements, we define a clean, explicit interface so caregivers can
review and approve suggested familiar places once Stay Point Detection is validated,
without fabricating unverified suggestions from single GPS points.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional

from app.schemas.geofence import GeofenceCategory


@dataclass(frozen=True)
class SafeZoneSuggestion:
    suggested_name: str
    category: GeofenceCategory
    center_latitude: float
    center_longitude: float
    suggested_radius_m: float
    visit_count: int
    total_dwell_minutes: float
    confidence: float
    rationale: str


class SafeZoneSuggestionInterface(ABC):
    """Abstract provider for familiar-place safe-zone recommendations."""

    @abstractmethod
    def suggest_zones(
        self,
        device_id: str,
        min_visits: int = 3,
        min_dwell_minutes: float = 15.0,
    ) -> List[SafeZoneSuggestion]:
        """Return candidate zones requiring explicit caregiver confirmation."""


class StayPointSafeZoneSuggester(SafeZoneSuggestionInterface):
    """
    Placeholder implementation until Stay Point Detection is deployed.
    Always returns an empty list rather than guessing from single GPS points.
    """

    def suggest_zones(
        self,
        device_id: str,
        min_visits: int = 3,
        min_dwell_minutes: float = 15.0,
    ) -> List[SafeZoneSuggestion]:
        return []
