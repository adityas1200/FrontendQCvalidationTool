from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from rtb_backend.auth.deps import get_db, require_user
from rtb_backend.dashboard import service
from rtb_backend.dashboard.schemas import DashboardSummaryOut

router = APIRouter(tags=["dashboard"])


@router.get("/api/v1/dashboard/summary", response_model=DashboardSummaryOut)
def dashboard_summary(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    workstream_id: UUID | None = None,
    report_id: UUID | None = None,
    criticality: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=2000, ge=1, le=2000),
) -> dict[str, Any]:
    crit = (criticality or "").strip().lower() or None
    if crit == "all":
        crit = None
    return service.build_summary(
        db,
        workstream_id=workstream_id,
        report_id=report_id,
        criticality=crit,
        q=q,
        limit=limit,
    )
