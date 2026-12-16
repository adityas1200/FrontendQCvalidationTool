from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import SettingsDep, get_db, require_admin, require_user
from rtb_backend.errors import ApiError
from rtb_backend.jobs.schemas import JobCreateResponse
from rtb_backend.jobs.scenarios_gen import allow_scenarios_gen, enqueue_generate_scenarios
from rtb_backend.screens import service, writes
from rtb_backend.screens.schemas import (
    FilterMatrixPut,
    PrerunPut,
    ScenarioCreate,
    ScenarioPatch,
    ScheduleCreate,
    SchedulePatch,
    ScreenCreate,
    ScreenPatch,
    WorkstreamCreate,
    WorkstreamPatch,
)


class CancelRunBody(BaseModel):
    cancelled_from: str | None = Field(default=None, max_length=64)

router = APIRouter(tags=["screens"])


def _is_admin(sess: dict[str, Any]) -> bool:
    return "admin" in (sess.get("roles") or [])


@router.get("/api/v1/screens/tree")
def screens_tree(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    q: str | None = None,
    workstream_id: UUID | None = None,
    limit: int = Query(default=2000, ge=1, le=2000),
) -> dict[str, Any]:
    return service.build_tree(db, q=q, workstream_id=workstream_id, limit=limit)


@router.get("/api/v1/screens/options")
def screen_options(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    """id+name lists for screen dialog (no secrets)."""
    return writes.list_bind_options(db)


@router.get("/api/v1/screens/{report_id}")
def screen_detail(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.build_detail(db, report_id, is_admin=_is_admin(sess))


@router.post(
    "/api/v1/reports/{report_id}/generate-scenarios",
    response_model=JobCreateResponse,
)
def post_generate_scenarios(
    report_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
    body: Annotated[dict[str, Any] | None, Body()] = None,
) -> JobCreateResponse:
    """Enqueue #6 generate-scenarios job. FE Generate scenarios ungated; Run suite stays gated."""
    uid = sess["user_id"]
    if not allow_scenarios_gen(f"scenarios:{uid}"):
        raise ApiError(429, "rate_limited")
    payload = body or {}
    context = payload.get("context") if isinstance(payload.get("context"), str) else ""
    job_id = enqueue_generate_scenarios(
        db,
        report_id=report_id,
        created_by=uid,
        context=context,
    )
    write_admin_audit(
        db,
        actor_user_id=uid,
        action="generate_scenarios_enqueued",
        target_type="report",
        target_id=str(report_id),
        ip=client_ip(request, settings),
        meta={"job_id": str(job_id)},
    )
    return JobCreateResponse(job_id=job_id)


@router.get("/api/v1/screens/{report_id}/scenarios")
def screen_scenarios(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    q: str | None = None,
    include_deferred: bool = True,
    limit: int = Query(default=500, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_scenarios(
        db,
        report_id,
        q=q,
        include_deferred=include_deferred,
        limit=limit,
        offset=offset,
    )


@router.get("/api/v1/screens/{report_id}/scenarios/{scenario_id}/results")
def screen_scenario_results(
    report_id: UUID,
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.scenario_results(db, report_id, scenario_id)


@router.get("/api/v1/screens/{report_id}/prerun")
def screen_prerun(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.list_prerun(db, report_id)


@router.get("/api/v1/screens/{report_id}/runs")
def screen_runs(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    scope_type: str = Query(...),
    scope_id: UUID = Query(...),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_runs(
        db,
        report_id,
        scope_type=scope_type,
        scope_id=scope_id,
        limit=limit,
        offset=offset,
    )


@router.get("/api/v1/screens/{report_id}/schedules")
def screen_schedules(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.list_schedules(db, report_id, is_admin=_is_admin(sess))


@router.get("/api/v1/screens/{report_id}/versions")
def screen_versions(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    kind: str = Query(...),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_version_meta(
        db, report_id, kind=kind, limit=limit, offset=offset
    )


@router.get("/api/v1/screens/{report_id}/versions/scenario/{version_id}")
def screen_scenario_version_snapshot(
    report_id: UUID,
    version_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.get_scenario_version_snapshot(db, report_id, version_id)


@router.get("/api/v1/screens/{report_id}/versions/script/{version_id}")
def screen_script_version_snapshot(
    report_id: UUID,
    version_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.get_script_version_snapshot(db, report_id, version_id)


# --- Part 3b writes (one transaction per request via get_db) ---


@router.post("/api/v1/workstreams", status_code=201)
def create_workstream(
    body: WorkstreamCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.create_workstream(db, body)


@router.patch("/api/v1/workstreams/{workstream_id}")
def patch_workstream(
    workstream_id: UUID,
    body: WorkstreamPatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.patch_workstream(db, workstream_id, body)


@router.get("/api/v1/workstreams/{workstream_id}/delete-preview")
def workstream_delete_preview(
    workstream_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.preview_delete_workstream(db, workstream_id)


@router.delete("/api/v1/workstreams/{workstream_id}")
def delete_workstream(
    workstream_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.delete_workstream(db, workstream_id)


@router.post("/api/v1/workstreams/{workstream_id}/duplicate", status_code=201)
def duplicate_workstream(
    workstream_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.duplicate_workstream(db, workstream_id)


@router.get("/api/v1/workstreams/{workstream_id}/schedules")
def workstream_schedules(
    workstream_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.list_workstream_schedules(
        db, workstream_id, is_admin=_is_admin(sess)
    )


@router.post("/api/v1/workstreams/{workstream_id}/schedules", status_code=201)
def create_workstream_schedule(
    workstream_id: UUID,
    body: ScheduleCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return writes.create_workstream_schedule(db, workstream_id, body)


@router.patch("/api/v1/workstreams/{workstream_id}/schedules/{schedule_id}")
def patch_workstream_schedule(
    workstream_id: UUID,
    schedule_id: UUID,
    body: SchedulePatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return writes.patch_workstream_schedule(db, workstream_id, schedule_id, body)


@router.delete(
    "/api/v1/workstreams/{workstream_id}/schedules/{schedule_id}",
    status_code=204,
    response_class=Response,
)
def delete_workstream_schedule(
    workstream_id: UUID,
    schedule_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> Response:
    writes.delete_workstream_schedule(db, workstream_id, schedule_id)
    return Response(status_code=204)


@router.post("/api/v1/screens", status_code=201)
def create_screen(
    body: ScreenCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.create_screen(db, body)


@router.patch("/api/v1/screens/{report_id}")
def patch_screen(
    report_id: UUID,
    body: ScreenPatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.patch_screen(db, report_id, body)


@router.get("/api/v1/screens/{report_id}/delete-preview")
def screen_delete_preview(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.preview_delete_screen(db, report_id)


@router.delete("/api/v1/screens/{report_id}")
def delete_screen(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.delete_screen(db, report_id)


@router.post("/api/v1/screens/{report_id}/duplicate", status_code=201)
def duplicate_screen(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.duplicate_screen(db, report_id)


@router.post("/api/v1/screens/{report_id}/scenarios", status_code=201)
def create_scenario(
    report_id: UUID,
    body: ScenarioCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.create_scenario(db, report_id, body)


@router.patch("/api/v1/screens/{report_id}/scenarios/{scenario_id}")
def patch_scenario(
    report_id: UUID,
    scenario_id: UUID,
    body: ScenarioPatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.patch_scenario(db, report_id, scenario_id, body)


@router.get("/api/v1/screens/{report_id}/scenarios/{scenario_id}/delete-preview")
def scenario_delete_preview(
    report_id: UUID,
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.preview_delete_scenario(db, report_id, scenario_id)


@router.delete("/api/v1/screens/{report_id}/scenarios/{scenario_id}")
def delete_scenario(
    report_id: UUID,
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.delete_scenario(db, report_id, scenario_id)


@router.post(
    "/api/v1/screens/{report_id}/scenarios/{scenario_id}/duplicate",
    status_code=201,
)
def duplicate_scenario(
    report_id: UUID,
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.duplicate_scenario(db, report_id, scenario_id)


@router.put("/api/v1/screens/{report_id}/scenarios/{scenario_id}/filter-matrix")
def put_filter_matrix(
    report_id: UUID,
    scenario_id: UUID,
    body: FilterMatrixPut,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.put_filter_matrix(db, report_id, scenario_id, body)


@router.put("/api/v1/screens/{report_id}/prerun")
def put_prerun(
    report_id: UUID,
    body: PrerunPut,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return writes.put_prerun(db, report_id, body)


@router.post("/api/v1/runs/{run_id}/cancel")
def cancel_run(
    run_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
    body: CancelRunBody | None = None,
) -> dict[str, Any]:
    from rtb_backend.auth.client_ip import client_ip

    cancelled_from = (body.cancelled_from if body else None) or "runs_ui"
    return writes.cancel_run(
        db,
        run_id,
        cancelled_from=cancelled_from,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/api/v1/runs/{run_id}/delete-preview")
def run_delete_preview(
    run_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    from rtb_backend.runs import actions as run_actions

    return run_actions.delete_preview(db, run_id)


@router.delete("/api/v1/runs/{run_id}")
def delete_run(
    run_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    from rtb_backend.auth.client_ip import client_ip

    return writes.delete_run(
        db,
        run_id,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.post("/api/v1/screens/{report_id}/schedules", status_code=201)
def create_schedule(
    report_id: UUID,
    body: ScheduleCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return writes.create_schedule(db, report_id, body)


@router.patch("/api/v1/screens/{report_id}/schedules/{schedule_id}")
def patch_schedule(
    report_id: UUID,
    schedule_id: UUID,
    body: SchedulePatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return writes.patch_schedule(db, report_id, schedule_id, body)


@router.delete("/api/v1/screens/{report_id}/schedules/{schedule_id}", status_code=204, response_class=Response)
def delete_schedule(
    report_id: UUID,
    schedule_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> Response:
    writes.delete_schedule(db, report_id, schedule_id)
    return Response(status_code=204)
