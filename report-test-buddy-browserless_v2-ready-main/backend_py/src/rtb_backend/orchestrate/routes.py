"""POST /api/v1/orchestrate — sync suite start (O1)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import DbSession, SettingsDep, require_user
from rtb_backend.errors import ApiError
from rtb_backend.jobs.orchestrate import enqueue_orchestrate
from rtb_backend.orchestrate.schemas import (
    HTTP_INTERNAL_ONLY_KEYS,
    OrchestrateBody,
    OrchestrateStartResponse,
)

router = APIRouter(prefix="/api/v1", tags=["orchestrate"])


@router.post("/orchestrate", response_model=OrchestrateStartResponse)
async def post_orchestrate(
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> OrchestrateStartResponse:
    raw = await request.json()
    if not isinstance(raw, dict):
        raise ApiError(400, "invalid_input")
    # Security: FE never sends existing_run_id (Reports/ReportDetail/ScenarioResultCard).
    # parent_run_id / exclude_run_id are server-internal only.
    for key in HTTP_INTERNAL_ONLY_KEYS:
        if key in raw and raw[key] is not None:
            raise ApiError(400, "invalid_input")

    body = OrchestrateBody.model_validate(raw)
    uid = sess["user_id"]
    result = enqueue_orchestrate(
        db,
        scope_type=body.scope_type,
        scope_id=body.scope_id,
        created_by=uid,
        trigger_source=body.trigger_source,
        concurrency=body.concurrency,
        single_combo_id=body.single_combo_id,
        schedule_id=body.schedule_id,
        existing_run_id=None,
        comparator_override=body.comparator_override,
    )
    # schedule_manual: Deno agent-orchestrate does NOT touch schedules.last_run_at
    # (only schedule-tick L77–82 does). Mirror that — no schedule row update here.
    write_admin_audit(
        db,
        actor_user_id=uid,
        action="orchestrate_enqueued",
        target_type=body.scope_type,
        target_id=body.scope_id,
        ip=client_ip(request, settings),
        meta={
            "run_id": result["run_id"],
            "concurrency": result["concurrency"],
            "child_count": len(result.get("child_job_ids") or []),
        },
    )
    return OrchestrateStartResponse(
        run_id=result["run_id"],
        status=result["status"],
        concurrency=result["concurrency"],
    )
