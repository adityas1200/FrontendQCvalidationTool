from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from rtb_backend.auth.deps import get_db, require_user
from rtb_backend.errors import ApiError
from rtb_backend.sql_templates import service
from rtb_backend.sql_templates.schemas import (
    ReportOptionsOut,
    SqlTemplateCreate,
    SqlTemplateListOut,
    SqlTemplateOut,
    SqlTemplatePatch,
    SqlTemplateUsageOut,
)

router = APIRouter(tags=["sql-templates"])


def _clamp_limit(limit: int) -> int:
    if limit < 1:
        raise ApiError(400, "invalid_limit")
    return min(limit, 500)


@router.get("/api/v1/sql-templates", response_model=SqlTemplateListOut)
def list_sql_templates(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    limit: int = Query(default=200, ge=1),
    offset: int = Query(default=0, ge=0),
) -> SqlTemplateListOut:
    lim = _clamp_limit(limit)
    items = service.list_templates(db, limit=lim, offset=offset)
    return SqlTemplateListOut(
        items=[SqlTemplateOut(**i) for i in items],
        limit=lim,
        offset=offset,
    )


@router.get("/api/v1/sql-templates/{template_id}/usage", response_model=SqlTemplateUsageOut)
def sql_template_usage(
    template_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> SqlTemplateUsageOut:
    return SqlTemplateUsageOut(**service.get_usage(db, template_id))


@router.post("/api/v1/sql-templates", response_model=SqlTemplateOut, status_code=201)
def create_sql_template(
    body: SqlTemplateCreate,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> SqlTemplateOut:
    created = service.create_template(db, body)
    return SqlTemplateOut(**created)


@router.patch("/api/v1/sql-templates/{template_id}", response_model=SqlTemplateOut)
def patch_sql_template(
    template_id: UUID,
    body: SqlTemplatePatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> SqlTemplateOut:
    updated = service.patch_template(db, template_id, body)
    return SqlTemplateOut(**updated)


@router.delete("/api/v1/sql-templates/{template_id}", status_code=204, response_class=Response)
def delete_sql_template(
    template_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> Response:
    service.delete_template(db, template_id)
    return Response(status_code=204)


@router.get("/api/v1/reports/options", response_model=ReportOptionsOut)
def report_options(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> ReportOptionsOut:
    items = service.list_report_options(db)
    return ReportOptionsOut(items=items)
