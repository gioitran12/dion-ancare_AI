from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import Scenario, ScenarioRun
from app.schemas.scenario import (
    GenerateRunRequest,
    RouteSnapRequest,
    RouteSnapResponse,
    SandboxSafetyResponse,
    SandboxSafetyRunRequest,
    ScenarioCompareRequest,
    ScenarioCompareResponse,
    ScenarioCreateRequest,
    ScenarioResponse,
    ScenarioRunListItem,
    ScenarioRunResponse,
    ScenarioUpdateRequest,
)
from app.services.auth_service import AuthContext, get_auth_context
from app.services.routing_provider import resolve_route
from app.services.scenario_service import ScenarioService
from app.utils.time_utils import ensure_utc

router = APIRouter(prefix="/api/v1/scenarios", tags=["GPS Scenario Builder (Admin/Dev)"])


def _require_admin(auth: AuthContext) -> str:
    if auth.token_type == "device_sender" or auth.user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chỉ tài khoản Admin/Developer mới có quyền truy cập GPS Scenario Builder.",
        )
    if auth.user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chức năng GPS Scenario Builder chỉ dành cho Admin/Developer.",
        )
    return auth.user.id


@router.post("/route", response_model=RouteSnapResponse)
def snap_route(
    payload: RouteSnapRequest,
    auth: AuthContext = Depends(get_auth_context),
):
    _require_admin(auth)
    return resolve_route(
        waypoints=payload.waypoints,
        movement_profile=payload.movement_profile,
        provider=payload.provider,
        freehand=payload.freehand,
        request_alternatives=payload.request_alternatives,
    )


@router.post("", response_model=ScenarioResponse, status_code=status.HTTP_201_CREATED)
def create_scenario(
    payload: ScenarioCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    uid = _require_admin(auth)
    svc = ScenarioService(db)
    sc = svc.create_scenario(payload, actor_user_id=uid)
    return svc.serialize_scenario(sc)


@router.get("", response_model=List[ScenarioResponse])
def list_scenarios(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    svc = ScenarioService(db)
    rows = list(db.execute(select(Scenario).order_by(Scenario.updated_at.desc())).scalars().all())
    return [svc.serialize_scenario(sc) for sc in rows]


@router.delete("/all")
def purge_all_scenarios(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """Purge all synthetic scenarios and simulation runs. Never touches real GPS tables."""
    _require_admin(auth)
    runs_del = db.query(ScenarioRun).delete()
    sc_del = db.query(Scenario).delete()
    db.commit()
    return {
        "deleted_scenarios": sc_del,
        "deleted_runs": runs_del,
        "real_gps_affected": 0,
    }


@router.get("/runs/{run_id}", response_model=ScenarioRunResponse)
def get_scenario_run(
    run_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    run = db.get(ScenarioRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Không tìm thấy lần chạy mô phỏng.")
    sc = db.get(Scenario, run.scenario_id)
    return ScenarioService(db).serialize_run(run, scenario_name=sc.name if sc else None)


@router.delete("/runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_scenario_run(
    run_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    run = db.get(ScenarioRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Không tìm thấy lần chạy mô phỏng.")
    db.delete(run)
    db.commit()
    return None


@router.post("/runs/{run_id}/compare", response_model=ScenarioCompareResponse)
def compare_scenario_run(
    run_id: str,
    payload: ScenarioCompareRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    run = db.get(ScenarioRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Không tìm thấy lần chạy mô phỏng.")
    return ScenarioService(db).compare_run_algorithms(run, payload)


@router.post("/runs/{run_id}/sandbox-safety", response_model=SandboxSafetyResponse)
def run_sandbox_safety(
    run_id: str,
    payload: SandboxSafetyRunRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    run = db.get(ScenarioRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Không tìm thấy lần chạy mô phỏng.")
    return ScenarioService(db).run_sandbox_safety(run, payload)


@router.get("/runs/{run_id}/export")
def export_scenario_run(
    run_id: str,
    format: Literal["csv", "json", "gpx"] = Query("csv"),
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    run = db.get(ScenarioRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Không tìm thấy lần chạy mô phỏng.")
    sc = db.get(Scenario, run.scenario_id)
    content, media_type, filename = ScenarioService(db).export_run(run, sc.name if sc else "Scenario", format)
    return StreamingResponse(
        iter([content]),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{scenario_id}", response_model=ScenarioResponse)
def get_scenario(
    scenario_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    sc = db.get(Scenario, scenario_id)
    if not sc:
        raise HTTPException(status_code=404, detail="Không tìm thấy kịch bản.")
    return ScenarioService(db).serialize_scenario(sc)


@router.put("/{scenario_id}", response_model=ScenarioResponse)
def update_scenario(
    scenario_id: str,
    payload: ScenarioUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    sc = db.get(Scenario, scenario_id)
    if not sc:
        raise HTTPException(status_code=404, detail="Không tìm thấy kịch bản.")
    svc = ScenarioService(db)
    updated = svc.update_scenario(sc, payload)
    return svc.serialize_scenario(updated)


@router.post("/{scenario_id}/duplicate", response_model=ScenarioResponse, status_code=status.HTTP_201_CREATED)
def duplicate_scenario(
    scenario_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    uid = _require_admin(auth)
    sc = db.get(Scenario, scenario_id)
    if not sc:
        raise HTTPException(status_code=404, detail="Không tìm thấy kịch bản.")
    svc = ScenarioService(db)
    orig = svc.serialize_scenario(sc)
    copy_req = ScenarioCreateRequest(
        name=f"{orig.name} (Bản sao)",
        description=orig.description,
        movement_profile=orig.movement_profile,
        duration_mode=orig.duration_mode,
        total_duration_sec=orig.total_duration_sec,
        sampling_interval_sec=orig.sampling_interval_sec,
        seed=orig.seed,
        waypoints=orig.waypoints,
        route_geometry=orig.route_geometry,
        segment_durations_sec=orig.segment_durations_sec,
        noise_config=orig.noise_config,
    )
    created = svc.create_scenario(copy_req, actor_user_id=uid)
    return svc.serialize_scenario(created)


@router.delete("/{scenario_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_scenario(
    scenario_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    sc = db.get(Scenario, scenario_id)
    if not sc:
        raise HTTPException(status_code=404, detail="Không tìm thấy kịch bản.")
    db.delete(sc)
    db.commit()
    return None


@router.post("/{scenario_id}/generate", response_model=ScenarioRunResponse, status_code=status.HTTP_201_CREATED)
def generate_scenario_run(
    scenario_id: str,
    payload: GenerateRunRequest,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    uid = _require_admin(auth)
    sc = db.get(Scenario, scenario_id)
    if not sc:
        raise HTTPException(status_code=404, detail="Không tìm thấy kịch bản.")
    svc = ScenarioService(db)
    try:
        run = svc.generate_run(sc, payload, actor_user_id=uid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return svc.serialize_run(run, scenario_name=sc.name)


@router.get("/{scenario_id}/runs", response_model=List[ScenarioRunListItem])
def list_scenario_runs(
    scenario_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    _require_admin(auth)
    sc = db.get(Scenario, scenario_id)
    if not sc:
        raise HTTPException(status_code=404, detail="Không tìm thấy kịch bản.")
    rows = list(
        db.execute(
            select(ScenarioRun)
            .where(ScenarioRun.scenario_id == scenario_id)
            .order_by(ScenarioRun.created_at.desc())
        ).scalars().all()
    )
    return [
        ScenarioRunListItem(
            id=r.id,
            scenario_id=r.scenario_id,
            seed=r.seed,
            sampling_interval_sec=r.sampling_interval_sec,
            point_count=r.point_count,
            total_distance_m=r.total_distance_m,
            total_duration_sec=r.total_duration_sec,
            is_simulated=True,
            sandbox_only=True,
            created_at=ensure_utc(r.created_at) or r.created_at,
        )
        for r in rows
    ]


@router.post("/runs/{run_id}/evaluate-activity")
def evaluate_run_activity(
    run_id: str,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
):
    """Phase 6: Evaluate Activity Recognition & Stay Point Detection against Scenario Ground Truth."""
    _require_admin(auth)
    run = db.get(ScenarioRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Không tìm thấy lần sinh dữ liệu mô phỏng.")
    from app.services.daily_activity_service import evaluate_scenario_run_activity

    return evaluate_scenario_run_activity(run)
