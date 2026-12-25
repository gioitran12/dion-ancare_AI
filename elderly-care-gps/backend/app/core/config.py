from functools import lru_cache
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Elderly Care GPS Tracking Module"
    APP_ENV: str = "development"
    DEBUG: bool = False
    SECRET_KEY: str = "dev-only-insecure-secret-key-change-in-production-32chars"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    WS_TICKET_EXPIRE_SECONDS: int = 30

    DATABASE_URL: str = "sqlite:///./elderly_care_gps.db"

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,https://localhost:5173"

    # Configurable GPS quality thresholds (meters)
    GPS_ACCURACY_EXCELLENT_M: float = 10.0
    GPS_ACCURACY_GOOD_M: float = 30.0
    GPS_ACCURACY_MEDIUM_M: float = 50.0
    GPS_ACCURACY_POOR_M: float = 100.0

    # Configurable outlier & segmentation parameters
    GPS_OUTLIER_MAX_SPEED_MPS: float = 45.0  # ~162 km/h allows car/bus/train, flags teleports
    GPS_OUTLIER_MIN_DISTANCE_M: float = 50.0
    GPS_SEGMENT_GAP_SECONDS: int = 60
    GPS_SEGMENT_SHORT_GAP_SECONDS: int = 30
    GPS_SEGMENT_SHORT_GAP_DISTANCE_M: float = 50.0
    GPS_MAX_BATCH_SIZE: int = 200
    GPS_MAX_FUTURE_SKEW_SECONDS: int = 300

    # Configurable device status thresholds (seconds)
    DEVICE_HEARTBEAT_INTERVAL_SEC: int = 30
    DEVICE_LOCATION_STALE_SEC: int = 120
    DEVICE_OFFLINE_TIMEOUT_SEC: int = 180

    # Rate limit
    RATE_LIMIT_PER_MINUTE: int = 600
    RATE_LIMIT_ENABLED: bool = True

    # Demo user seeding
    SEED_DEMO_USERS: bool = True
    DEMO_ADMIN_PASSWORD: str = "Admin123!"
    DEMO_CAREGIVER_PASSWORD: str = "Caregiver123!"
    DEMO_ELDERLY_PASSWORD: str = "Elderly123!"

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
