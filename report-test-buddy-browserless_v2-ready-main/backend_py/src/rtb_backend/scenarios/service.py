"""Scenario editor service — id-first routes; reuses screens.writes for mutate helpers."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.errors import ApiError
from rtb_backend.screens import writes
from rtb_backend.screens.writes import _require_name
from rtb_backend.scenarios.schemas import (
    TITLE_MAX,
    VERSIONS_DEFAULT,
    VERSIONS_MAX,
    ScenarioEditorPatch,
)


def _as_uuid(v: UUID | str) -> str:
    return str(v)


def _clamp(n: int, default: int, lo: int, hi: int) -> int:
    if n <= 0:
        return default
    return max(lo, min(hi, n))


def get_scenario_or_404(db: Session, scenario_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, report_id, title, description, type, criticality, status,
                   deferred, created_at, prerun_id, reference_url
            FROM public.scenarios
            WHERE id = CAST(:sid AS uuid)
            """
        ),
        {"sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return dict(row)


def resolve_report_id(db: Session, scenario_id: UUID) -> UUID:
    row = get_scenario_or_404(db, scenario_id)
    return UUID(str(row["report_id"]))


def get_scenario_detail(db: Session, scenario_id: UUID) -> dict[str, Any]:
    """Scenario + nested reports summary (ids/names only — no secret refs)."""
    row = db.execute(
        text(
            """
            SELECT
              s.id, s.report_id, s.title, s.description, s.type, s.criticality,
              s.status, s.deferred, s.created_at, s.prerun_id, s.reference_url,
              r.id AS report_uuid, r.name AS report_name, r.url AS report_url,
              r.reference_url AS report_reference_url,
              r.warehouse_connector_id, r.credential_profile_id,
              r.reference_credential_profile_id, r.default_sql_template_id
            FROM public.scenarios s
            JOIN public.reports r ON r.id = s.report_id
            WHERE s.id = CAST(:sid AS uuid)
            """
        ),
        {"sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return {
        "id": str(row["id"]),
        "report_id": str(row["report_id"]),
        "title": row["title"],
        "description": row["description"],
        "type": row["type"],
        "criticality": row["criticality"],
        "status": row["status"],
        "deferred": bool(row["deferred"]),
        "created_at": row["created_at"],
        "prerun_id": str(row["prerun_id"]) if row["prerun_id"] else None,
        "reference_url": row["reference_url"],
        "reports": {
            "id": str(row["report_uuid"]),
            "name": row["report_name"],
            "url": row["report_url"],
            "reference_url": row["report_reference_url"],
            "warehouse_connector_id": (
                str(row["warehouse_connector_id"])
                if row["warehouse_connector_id"]
                else None
            ),
            "credential_profile_id": (
                str(row["credential_profile_id"])
                if row["credential_profile_id"]
                else None
            ),
            "reference_credential_profile_id": (
                str(row["reference_credential_profile_id"])
                if row["reference_credential_profile_id"]
                else None
            ),
            "default_sql_template_id": (
                str(row["default_sql_template_id"])
                if row["default_sql_template_id"]
                else None
            ),
        },
    }


def patch_scenario_meta(
    db: Session, scenario_id: UUID, body: ScenarioEditorPatch
) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    fields: list[str] = []
    params: dict[str, Any] = {"sid": _as_uuid(scenario_id)}
    if body.title is not None:
        fields.append("title = :title")
        params["title"] = _require_name(body.title, max_len=TITLE_MAX)
    if body.type is not None:
        fields.append("type = :stype")
        params["stype"] = body.type
    if body.criticality is not None:
        fields.append("criticality = :crit")
        params["crit"] = body.criticality
    if body.deferred is not None:
        fields.append("deferred = :deferred")
        params["deferred"] = body.deferred
    if body.description is not None:
        fields.append("description = :descr")
        params["descr"] = body.description
    if body.status is not None:
        fields.append("status = :status")
        params["status"] = body.status.strip()
    if not fields:
        raise ApiError(400, "invalid_input")

    row = db.execute(
        text(
            f"""
            UPDATE public.scenarios SET {', '.join(fields)}
            WHERE id = CAST(:sid AS uuid)
            RETURNING id, report_id, title, description, type, criticality, status,
                      deferred, created_at
            """
        ),
        params,
    ).mappings().one()
    return {
        "id": str(row["id"]),
        "report_id": str(row["report_id"]),
        "title": row["title"],
        "description": row["description"],
        "type": row["type"],
        "criticality": row["criticality"],
        "status": row["status"],
        "deferred": bool(row["deferred"]),
        "created_at": row["created_at"],
    }


def list_scenario_versions(
    db: Session,
    scenario_id: UUID,
    *,
    limit: int = VERSIONS_DEFAULT,
    offset: int = 0,
) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    lim = _clamp(int(limit), VERSIONS_DEFAULT, 1, VERSIONS_MAX)
    off = max(0, int(offset))
    params = {"sid": _as_uuid(scenario_id), "limit": lim, "offset": off}
    total = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.scenario_versions
                WHERE scenario_id = CAST(:sid AS uuid)
                """
            ),
            params,
        ).scalar_one()
    )
    items = []
    for r in db.execute(
        text(
            """
            SELECT id, scenario_id, version, title, description, criticality,
                   type, status, deferred, created_at
            FROM public.scenario_versions
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY version DESC, created_at DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).mappings().all():
        items.append(
            {
                "id": str(r["id"]),
                "scenario_id": str(r["scenario_id"]),
                "version": r["version"],
                "title": r["title"],
                "description": r["description"],
                "criticality": r["criticality"],
                "type": r["type"],
                "status": r["status"],
                "deferred": bool(r["deferred"]) if r["deferred"] is not None else False,
                "created_at": r["created_at"],
            }
        )
    return {
        "items": items,
        "limit": lim,
        "offset": off,
        "total": total,
        "truncated": total > off + lim,
    }


def get_scenario_version(
    db: Session, scenario_id: UUID, version_id: UUID
) -> dict[str, Any]:
    """Ownership: version_id must belong to scenario_id → else 404 (E1)."""
    get_scenario_or_404(db, scenario_id)
    row = db.execute(
        text(
            """
            SELECT id, scenario_id, version, title, description, criticality,
                   type, status, deferred, created_at
            FROM public.scenario_versions
            WHERE id = CAST(:vid AS uuid)
              AND scenario_id = CAST(:sid AS uuid)
            """
        ),
        {"vid": _as_uuid(version_id), "sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return {
        "id": str(row["id"]),
        "scenario_id": str(row["scenario_id"]),
        "version": row["version"],
        "title": row["title"],
        "description": row["description"],
        "criticality": row["criticality"],
        "type": row["type"],
        "status": row["status"],
        "deferred": bool(row["deferred"]) if row["deferred"] is not None else False,
        "created_at": row["created_at"],
    }


def duplicate_scenario_by_id(
    db: Session,
    scenario_id: UUID,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    report_id = resolve_report_id(db, scenario_id)
    out = writes.duplicate_scenario(db, report_id, scenario_id)
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="scenario.duplicate",
        target_type="scenarios",
        target_id=out["id"],
        ip=ip,
        meta={
            "source_scenario_id": str(scenario_id),
            "new_scenario_id": out["id"],
            "report_id": str(report_id),
        },
    )
    return out


def delete_preview_by_id(db: Session, scenario_id: UUID) -> dict[str, Any]:
    report_id = resolve_report_id(db, scenario_id)
    return writes.preview_delete_scenario(db, report_id, scenario_id)


def delete_scenario_by_id(
    db: Session,
    scenario_id: UUID,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    report_id = resolve_report_id(db, scenario_id)
    out = writes.delete_scenario(db, report_id, scenario_id)
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="scenario.delete",
        target_type="scenarios",
        target_id=scenario_id,
        ip=ip,
        meta={
            "scenario_id": str(scenario_id),
            "report_id": str(report_id),
            "counts": out.get("counts"),
        },
    )
    return out

