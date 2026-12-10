from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import SettingsDep, get_db, require_user
from rtb_backend.runs import actions as run_actions
from rtb_backend.tests_status import service

router = APIRouter(tags=["tests-status"])


class DeferBody(BaseModel):
    write_note_memory: bool = False


class AnalysisBody(BaseModel):
    analysis: str
    write_operator_note: bool = False


@router.get("/api/v1/tests/status")
def tests_status_list(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    q: str | None = None,
    workstream_id: UUID | None = None,
    criticality: str | None = None,
    status: str | None = None,
    include_deferred: bool = True,
    limit: int = Query(default=500, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_status(
        db,
        q=q,
        workstream_id=workstream_id,
        criticality=criticality,
        status=status,
        include_deferred=include_deferred,
        limit=limit,
        offset=offset,
    )


@router.get("/api/v1/tests/status/{scenario_id}/combos")
def tests_status_combos(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.scenario_combos(db, scenario_id)


@router.get("/api/v1/tests/status/{scenario_id}/history")
def tests_status_history(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.scenario_history(db, scenario_id, limit=limit, offset=offset)


@router.get("/api/v1/tests/status/{scenario_id}/results/{result_id}")
def tests_status_result_detail(
    scenario_id: UUID,
    result_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.scenario_result_detail(db, scenario_id, result_id)


@router.post("/api/v1/scenarios/{scenario_id}/defer")
def defer_scenario(
    scenario_id: UUID,
    body: DeferBody,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return run_actions.defer_scenario(
        db,
        scenario_id,
        write_note_memory=body.write_note_memory,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.post("/api/v1/scenarios/{scenario_id}/restore")
def restore_scenario(
    scenario_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return run_actions.restore_scenario(
        db,
        scenario_id,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.patch("/api/v1/test-results/{result_id}/analysis")
def patch_analysis(
    result_id: UUID,
    body: AnalysisBody,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return run_actions.save_analysis(
        db,
        result_id,
        body.analysis,
        write_operator_note=body.write_operator_note,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )
