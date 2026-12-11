"""Jobs status + cancel API. Enqueue via dedicated endpoints (e.g. scenarios/run)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import DbSession, SettingsDep, require_user
from rtb_backend.jobs.schemas import JobStatusResponse
from rtb_backend.jobs.service import cancel_job_for_viewer, get_job_for_viewer

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobStatusResponse)
def get_job(
    job_id: UUID,
    db: DbSession,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> JobStatusResponse:
    is_admin = "admin" in (sess.get("roles") or [])
    row = get_job_for_viewer(
        db,
        job_id,
        viewer_user_id=sess["user_id"],
        is_admin=is_admin,
    )
    return JobStatusResponse(**row)


@router.post("/{job_id}/cancel", response_model=JobStatusResponse)
def post_cancel_job(
    job_id: UUID,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> JobStatusResponse:
    """P13: cancel worker_jobs only (no early runs). CSRF via X-RTB-Request middleware."""
    is_admin = "admin" in (sess.get("roles") or [])
    row = cancel_job_for_viewer(
        db,
        job_id,
        viewer_user_id=sess["user_id"],
        is_admin=is_admin,
    )
    write_admin_audit(
        db,
        actor_user_id=sess["user_id"],
        action="job.cancel",
        target_type="worker_jobs",
        target_id=str(job_id),
        ip=client_ip(request, settings),
        meta={"kind": row.get("kind"), "status": row.get("status")},
    )
    return JobStatusResponse(**row)
