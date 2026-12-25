import asyncio
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import inspect as sa_inspect, text

from app.api.v1 import activity, analysis, auth, devices, geofences, health, locations, routine, routine_lab, safety, scenarios, tracking, ws
from app.core.config import get_settings
from app.core.rate_limit import RateLimitMiddleware
from app.database.session import Base, SessionLocal, engine
from app.services.alert_service import AlertService
from app.services.auth_service import seed_demo_users
from app.services.safety_monitoring_service import SafetyMonitoringService
from app.websocket.manager import ws_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("elderly-care-gps")


def _ensure_phase4_2a_columns() -> None:
    """Safely add Phase 4.2A columns to existing SQLite geofences table without touching existing data."""
    insp = sa_inspect(engine)
    if "geofences" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("geofences")}
    stmts = []
    if "is_primary_home" not in cols:
        stmts.append("ALTER TABLE geofences ADD COLUMN is_primary_home BOOLEAN NOT NULL DEFAULT 0")
    if "prolonged_absence_enabled" not in cols:
        stmts.append("ALTER TABLE geofences ADD COLUMN prolonged_absence_enabled BOOLEAN NOT NULL DEFAULT 0")
    if "max_absence_minutes" not in cols:
        stmts.append("ALTER TABLE geofences ADD COLUMN max_absence_minutes INTEGER NOT NULL DEFAULT 180")
    if "signal_lost_alert_enabled" not in cols:
        stmts.append("ALTER TABLE geofences ADD COLUMN signal_lost_alert_enabled BOOLEAN NOT NULL DEFAULT 1")
    if stmts:
        with engine.begin() as conn:
            for s in stmts:
                conn.execute(text(s))


async def _safety_monitor_loop() -> None:
    """Background DB-backed due-absence checker (60s interval); never relies on RAM timers."""
    while True:
        try:
            db = SessionLocal()
            try:
                emitted = SafetyMonitoringService(db).check_due_absences()
                if emitted:
                    for al in AlertService(db).serialize_alerts(emitted):
                        await ws_manager.broadcast_event(
                            device_id=al.device_id,
                            elderly_id=al.elderly_id,
                            event_type="ALERT_CREATED",
                            event_id=al.event_id,
                            payload={"alert": al.model_dump(mode="json")},
                        )
            finally:
                db.close()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Safety monitor loop error: %s", type(exc).__name__)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Ensure tables & additive Phase 4.2A columns exist (Alembic migrations are also provided)
    Base.metadata.create_all(bind=engine)
    _ensure_phase4_2a_columns()
    db = SessionLocal()
    try:
        seed_demo_users(db)
        # Startup recovery: restore & evaluate any overdue absence sessions persisted in DB
        recovered = SafetyMonitoringService(db).check_due_absences()
        if recovered:
            logger.info("Recovered %d overdue safety alert(s) on startup.", len(recovered))
    finally:
        db.close()
    monitor_task = asyncio.create_task(_safety_monitor_loop())
    logger.info("Elderly Care GPS Tracking Backend started.")
    yield
    monitor_task.cancel()
    try:
        await monitor_task
    except asyncio.CancelledError:
        pass
    logger.info("Elderly Care GPS Tracking Backend shutting down.")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.APP_NAME,
        description=(
            "API-first Web GPS Tracking Module (Phase 1) cho hệ thống chăm sóc người cao tuổi thông minh. "
            "Hỗ trợ REST API, WebSocket thời gian thực, đánh giá chất lượng GPS và phát hiện điểm nhảy cơ bản."
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.add_middleware(RateLimitMiddleware)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception):
        # Never expose stack traces or sensitive payloads in API responses
        logger.error("Unhandled server error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "Đã xảy ra lỗi hệ thống nội bộ. Vui lòng thử lại sau.",
                }
            },
        )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(devices.router)
    app.include_router(tracking.router)
    app.include_router(locations.router)
    app.include_router(analysis.router)
    app.include_router(geofences.router)
    app.include_router(safety.router)
    app.include_router(activity.router)
    app.include_router(routine.router)
    app.include_router(routine_lab.router)
    app.include_router(scenarios.router)
    app.include_router(ws.router)

    return app


app = create_app()
