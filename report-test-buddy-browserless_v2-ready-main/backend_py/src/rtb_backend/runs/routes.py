from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from rtb_backend.auth.deps import get_db, require_user
from rtb_backend.runs import service

router = APIRouter(tags=["runs"])


@router.get("/api/v1/execution-locks")
def get_execution_locks(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.execution_locks(db)


@router.get("/api/v1/runs")
def runs_list(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    scope_type: str | None = None,
    scope_id: UUID | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_runs(
        db,
        scope_type=scope_type,
        scope_id=scope_id,
        status=status,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/api/v1/runs/{run_id}")
def run_detail(
    run_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.get_run(db, run_id)


@router.get("/api/v1/runs/{run_id}/scope-scenarios")
def run_scope_scenarios(
    run_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    """Read-only source for Deno-equivalent pending UI placeholders."""
    return service.list_run_scope_scenarios(db, run_id)


@router.get("/api/v1/runs/{run_id}/progress")
def run_progress(
    run_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.run_progress(db, run_id)


@router.get("/api/v1/runs/{run_id}/assertion-specs")
def run_assertion_specs(
    run_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    """Batch assertion_spec map for all scenarios in the run (one round-trip)."""
    return service.list_run_assertion_specs(db, run_id)


@router.get("/api/v1/runs/{run_id}/results")
def run_results(
    run_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    limit: int = Query(default=500, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    include_payloads: bool = False,
) -> dict[str, Any]:
    return service.list_run_results(
        db,
        run_id,
        limit=limit,
        offset=offset,
        include_payloads=include_payloads,
    )


@router.get("/api/v1/runs/{run_id}/results/{result_id}")
def run_result_detail(
    run_id: UUID,
    result_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.get_run_result(db, run_id, result_id)
