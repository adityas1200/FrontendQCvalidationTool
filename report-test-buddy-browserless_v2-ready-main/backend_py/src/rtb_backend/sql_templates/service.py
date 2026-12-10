from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.errors import ApiError
from rtb_backend.sql_templates.schemas import (
    SqlTemplateCreate,
    SqlTemplatePatch,
    validate_template_fields,
)

_USAGE_SELECT = """
SELECT
  (SELECT count(*)::int FROM public.reports r
     WHERE r.default_sql_template_id = :id) AS reports,
  (SELECT count(*)::int FROM public.scripts s
     WHERE s.sql_template_id = :id) AS scripts
"""

_SELECT_ONE = """
SELECT
  t.id, t.name, t.sql_text, t.scope, t.report_id,
  t.parameters, t.tags, t.created_at,
  r.name AS report_name,
  (
    (SELECT count(*)::int FROM public.reports rr
       WHERE rr.default_sql_template_id = t.id)
    +
    (SELECT count(*)::int FROM public.scripts ss
       WHERE ss.sql_template_id = t.id)
  ) AS used_by
FROM public.sql_templates t
LEFT JOIN public.reports r ON r.id = t.report_id
WHERE t.id = :id
"""


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "sql_text": row["sql_text"],
        "scope": row["scope"],
        "report_id": row["report_id"],
        "report_name": row["report_name"],
        "parameters": row["parameters"],
        "tags": list(row["tags"]) if row["tags"] is not None else [],
        "created_at": row["created_at"],
        "used_by": int(row["used_by"] or 0),
    }


def _assert_report_exists(db: Session, report_id: UUID) -> None:
    found = db.execute(
        text("SELECT 1 FROM public.reports WHERE id = :id"),
        {"id": str(report_id)},
    ).first()
    if not found:
        raise ApiError(400, "report_not_found")


def _normalize_scope_report(scope: str, report_id: UUID | None) -> tuple[str, UUID | None]:
    if scope not in ("project", "report"):
        raise ApiError(400, "invalid_scope")
    if scope == "project":
        return scope, None
    if report_id is None:
        raise ApiError(400, "report_id_required")
    return scope, report_id


def list_templates(db: Session, *, limit: int, offset: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT
              t.id, t.name, t.sql_text, t.scope, t.report_id,
              t.parameters, t.tags, t.created_at,
              r.name AS report_name,
              (
                (SELECT count(*)::int FROM public.reports rr
                   WHERE rr.default_sql_template_id = t.id)
                +
                (SELECT count(*)::int FROM public.scripts ss
                   WHERE ss.sql_template_id = t.id)
              ) AS used_by
            FROM public.sql_templates t
            LEFT JOIN public.reports r ON r.id = t.report_id
            ORDER BY t.created_at DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {"limit": limit, "offset": offset},
    ).mappings().all()
    return [_row_to_dict(r) for r in rows]


def get_template(db: Session, template_id: UUID) -> dict[str, Any] | None:
    row = db.execute(text(_SELECT_ONE), {"id": str(template_id)}).mappings().first()
    return _row_to_dict(row) if row else None


def get_usage(db: Session, template_id: UUID) -> dict[str, Any]:
    existing = get_template(db, template_id)
    if not existing:
        raise ApiError(404, "not_found")
    row = db.execute(text(_USAGE_SELECT), {"id": str(template_id)}).mappings().one()
    reports = int(row["reports"] or 0)
    scripts = int(row["scripts"] or 0)
    return {
        "id": template_id,
        "reports": reports,
        "scripts": scripts,
        "used_by": reports + scripts,
    }


def create_template(db: Session, body: SqlTemplateCreate) -> dict[str, Any]:
    validate_template_fields(
        name=body.name,
        sql_text=body.sql_text,
        tags=body.tags,
        parameters=body.parameters,
        check_parameters=body.parameters is not None,
    )
    scope, report_id = _normalize_scope_report(body.scope, body.report_id)
    if report_id is not None:
        _assert_report_exists(db, report_id)

    parameters = body.parameters if body.parameters is not None else {}
    tags = body.tags if body.tags is not None else []
    row = db.execute(
        text(
            """
            INSERT INTO public.sql_templates
              (name, sql_text, scope, report_id, parameters, tags)
            VALUES
              (:name, :sql_text, :scope, :report_id,
               CAST(:parameters AS jsonb), :tags)
            RETURNING id
            """
        ),
        {
            "name": body.name.strip(),
            "sql_text": body.sql_text,
            "scope": scope,
            "report_id": str(report_id) if report_id else None,
            "parameters": json.dumps(parameters),
            "tags": tags,
        },
    ).mappings().one()
    created = get_template(db, row["id"])
    assert created is not None
    return created


def patch_template(db: Session, template_id: UUID, body: SqlTemplatePatch) -> dict[str, Any]:
    existing = get_template(db, template_id)
    if not existing:
        raise ApiError(404, "not_found")

    data = body.model_dump(exclude_unset=True)
    validate_template_fields(
        name=data.get("name"),
        sql_text=data.get("sql_text"),
        tags=data.get("tags"),
        parameters=data.get("parameters"),
        check_parameters="parameters" in data,
    )
    name = data["name"].strip() if "name" in data else existing["name"]
    sql_text = data["sql_text"] if "sql_text" in data else existing["sql_text"]
    scope = data["scope"] if "scope" in data else existing["scope"]
    if "report_id" in data:
        report_id = data["report_id"]
    else:
        report_id = existing["report_id"]
    parameters = data["parameters"] if "parameters" in data else existing["parameters"]
    tags = data["tags"] if "tags" in data else existing["tags"]

    scope, report_id = _normalize_scope_report(scope, report_id)
    if report_id is not None:
        _assert_report_exists(db, report_id)

    if not isinstance(parameters, dict):
        raise ApiError(400, "invalid_input")

    db.execute(
        text(
            """
            UPDATE public.sql_templates
            SET name = :name, sql_text = :sql_text, scope = :scope, report_id = :report_id,
                parameters = CAST(:parameters AS jsonb), tags = :tags
            WHERE id = :id
            """
        ),
        {
            "id": str(template_id),
            "name": name,
            "sql_text": sql_text,
            "scope": scope,
            "report_id": str(report_id) if report_id else None,
            "parameters": json.dumps(parameters or {}),
            "tags": list(tags or []),
        },
    )
    updated = get_template(db, template_id)
    assert updated is not None
    return updated


def delete_template(db: Session, template_id: UUID) -> None:
    """Delete template. FKs on reports/scripts use ON DELETE SET NULL."""
    existing = get_template(db, template_id)
    if not existing:
        raise ApiError(404, "not_found")
    db.execute(
        text("DELETE FROM public.sql_templates WHERE id = :id"),
        {"id": str(template_id)},
    )


def list_report_options(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, name
            FROM public.reports
            ORDER BY name ASC
            """
        )
    ).mappings().all()
    return [{"id": r["id"], "name": r["name"]} for r in rows]
