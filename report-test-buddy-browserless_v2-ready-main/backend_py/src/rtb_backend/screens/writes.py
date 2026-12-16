"""Screens write paths — one DB transaction per request (via get_db).

Concurrency: last-write-wins. Hosted shape has no updated_at / If-Match on
reports/scenarios; concurrent PATCH/PUT simply overwrite. Documented in
docs/SCREENS_POC_PLAN.md Part 3b.
"""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.errors import ApiError
from rtb_backend.screens.schemas import (
    NAME_MAX,
    PRERUN_CODE_MAX_BYTES,
    TITLE_MAX,
    URL_MAX,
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
from rtb_backend.screens.service import get_report_or_404

_COPY_RE = re.compile(r"\(copy\)\s*$", re.IGNORECASE)
MATRIX_ITEMS_MAX = 500
FILTER_LABEL_MAX = 200


def copy_title(title: str) -> str:
    t = (title or "Untitled").strip() or "Untitled"
    if _COPY_RE.search(t):
        return _COPY_RE.sub("", t).strip() + " (copy)"
    return f"{t} (copy)"


def _require_name(name: str, *, max_len: int = NAME_MAX) -> str:
    n = (name or "").strip()
    if len(n) < 1 or len(n) > max_len:
        raise ApiError(400, "invalid_input")
    return n


def _as_uuid(val: UUID | str | None) -> str | None:
    if val is None:
        return None
    return str(val)


def _jsonb(val: Any) -> str:
    return json.dumps(val if val is not None else {})


# ---------------------------------------------------------------------------
# Delete preview counts (for confirm dialogs)
# ---------------------------------------------------------------------------


def preview_delete_scenario(db: Session, report_id: UUID, scenario_id: UUID) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    row = db.execute(
        text(
            """
            SELECT id, title FROM public.scenarios
            WHERE id = CAST(:sid AS uuid) AND report_id = CAST(:rid AS uuid)
            """
        ),
        {"sid": str(scenario_id), "rid": str(report_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    counts = _scenario_child_counts(db, [str(scenario_id)])
    return {
        "kind": "scenario",
        "id": str(row["id"]),
        "title": row["title"],
        "counts": counts,
    }


def preview_delete_screen(db: Session, report_id: UUID) -> dict[str, Any]:
    report = get_report_or_404(db, report_id)
    sids = _scenario_ids_for_report(db, str(report_id))
    child = _scenario_child_counts(db, sids)
    extra = _screen_extra_counts(db, str(report_id))
    return {
        "kind": "screen",
        "id": str(report["id"]),
        "name": report["name"],
        "counts": {
            "scenarios": len(sids),
            **child,
            **extra,
        },
    }


def preview_delete_workstream(db: Session, workstream_id: UUID) -> dict[str, Any]:
    ws = db.execute(
        text("SELECT id, name FROM public.workstreams WHERE id = CAST(:id AS uuid)"),
        {"id": str(workstream_id)},
    ).mappings().first()
    if not ws:
        raise ApiError(404, "not_found")
    screens = db.execute(
        text("SELECT id FROM public.reports WHERE workstream_id = CAST(:id AS uuid)"),
        {"id": str(workstream_id)},
    ).scalars().all()
    sids: list[str] = []
    for rid in screens:
        sids.extend(_scenario_ids_for_report(db, str(rid)))
    child = _scenario_child_counts(db, sids)
    screen_extra = {
        "filter_key_maps": 0,
        "prerun_scripts": 0,
        "sql_templates": 0,
        "report_runs": 0,
        "report_schedules": 0,
    }
    for rid in screens:
        e = _screen_extra_counts(db, str(rid))
        for k, v in e.items():
            screen_extra[k] = screen_extra.get(k, 0) + v
    ws_runs = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.runs
                WHERE scope_type = 'workstream' AND scope_id = CAST(:id AS uuid)
                """
            ),
            {"id": str(workstream_id)},
        ).scalar_one()
    )
    ws_sched = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.schedules
                WHERE scope_type = 'workstream' AND scope_id = CAST(:id AS uuid)
                """
            ),
            {"id": str(workstream_id)},
        ).scalar_one()
    )
    brands = int(
        db.execute(
            text(
                "SELECT count(*)::int FROM public.brands WHERE workstream_id = CAST(:id AS uuid)"
            ),
            {"id": str(workstream_id)},
        ).scalar_one()
    )
    return {
        "kind": "workstream",
        "id": str(ws["id"]),
        "name": ws["name"],
        "counts": {
            "screens": len(screens),
            "scenarios": len(sids),
            **child,
            **screen_extra,
            "workstream_runs": ws_runs,
            "workstream_schedules": ws_sched,
            "brands": brands,
        },
    }


def _scenario_ids_for_report(db: Session, report_id: str) -> list[str]:
    return [
        str(x)
        for x in db.execute(
            text("SELECT id FROM public.scenarios WHERE report_id = CAST(:id AS uuid)"),
            {"id": report_id},
        ).scalars().all()
    ]


def _scenario_child_counts(db: Session, scenario_ids: list[str]) -> dict[str, int]:
    if not scenario_ids:
        return {
            "scripts": 0,
            "script_versions": 0,
            "scenario_versions": 0,
            "filter_matrix": 0,
            "test_results": 0,
            "playwright_jobs": 0,
        }
    # Use ANY(uuid[]) via cast of text array.
    params = {"ids": scenario_ids}
    scripts = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.scripts
                WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            params,
        ).scalar_one()
    )
    script_versions = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.script_versions sv
                JOIN public.scripts s ON s.id = sv.script_id
                WHERE s.scenario_id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            params,
        ).scalar_one()
    )
    scenario_versions = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.scenario_versions
                WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            params,
        ).scalar_one()
    )
    filter_matrix = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.scenario_filter_matrix
                WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            params,
        ).scalar_one()
    )
    test_results = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.test_results
                WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            params,
        ).scalar_one()
    )
    playwright_jobs = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.playwright_jobs
                WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            params,
        ).scalar_one()
    )
    return {
        "scripts": scripts,
        "script_versions": script_versions,
        "scenario_versions": scenario_versions,
        "filter_matrix": filter_matrix,
        "test_results": test_results,
        "playwright_jobs": playwright_jobs,
    }


def _screen_extra_counts(db: Session, report_id: str) -> dict[str, int]:
    return {
        "filter_key_maps": int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int FROM public.scenario_filter_key_map
                    WHERE report_id = CAST(:id AS uuid)
                    """
                ),
                {"id": report_id},
            ).scalar_one()
        ),
        "prerun_scripts": int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int FROM public.prerun_scripts
                    WHERE report_id = CAST(:id AS uuid)
                    """
                ),
                {"id": report_id},
            ).scalar_one()
        ),
        "sql_templates": int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int FROM public.sql_templates
                    WHERE report_id = CAST(:id AS uuid)
                    """
                ),
                {"id": report_id},
            ).scalar_one()
        ),
        "report_runs": int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int FROM public.runs
                    WHERE scope_type = 'report' AND scope_id = CAST(:id AS uuid)
                    """
                ),
                {"id": report_id},
            ).scalar_one()
        ),
        "report_schedules": int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int FROM public.schedules
                    WHERE scope_type = 'report' AND scope_id = CAST(:id AS uuid)
                    """
                ),
                {"id": report_id},
            ).scalar_one()
        ),
    }


# ---------------------------------------------------------------------------
# Cascade deletes (explicit — RDS lacks some child FKs)
# ---------------------------------------------------------------------------


def _delete_scenario_children(db: Session, scenario_ids: list[str]) -> None:
    if not scenario_ids:
        return
    params = {"ids": scenario_ids}
    db.execute(
        text(
            """
            DELETE FROM public.script_versions
            WHERE script_id IN (
              SELECT id FROM public.scripts WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
            )
            """
        ),
        params,
    )
    db.execute(
        text("DELETE FROM public.scripts WHERE scenario_id = ANY(CAST(:ids AS uuid[]))"),
        params,
    )
    db.execute(
        text(
            "DELETE FROM public.scenario_versions WHERE scenario_id = ANY(CAST(:ids AS uuid[]))"
        ),
        params,
    )
    db.execute(
        text(
            "DELETE FROM public.scenario_filter_matrix WHERE scenario_id = ANY(CAST(:ids AS uuid[]))"
        ),
        params,
    )
    db.execute(
        text("DELETE FROM public.test_results WHERE scenario_id = ANY(CAST(:ids AS uuid[]))"),
        params,
    )
    db.execute(
        text(
            "DELETE FROM public.playwright_jobs WHERE scenario_id = ANY(CAST(:ids AS uuid[]))"
        ),
        params,
    )


def delete_scenario(db: Session, report_id: UUID, scenario_id: UUID) -> dict[str, Any]:
    preview = preview_delete_scenario(db, report_id, scenario_id)
    sid = str(scenario_id)
    _delete_scenario_children(db, [sid])
    db.execute(
        text("DELETE FROM public.scenarios WHERE id = CAST(:id AS uuid)"),
        {"id": sid},
    )
    return {"deleted": True, "id": sid, "counts": preview["counts"]}


def delete_screen(db: Session, report_id: UUID) -> dict[str, Any]:
    preview = preview_delete_screen(db, report_id)
    rid = str(report_id)
    sids = _scenario_ids_for_report(db, rid)
    _delete_scenario_children(db, sids)
    if sids:
        db.execute(
            text("DELETE FROM public.scenarios WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": sids},
        )
    db.execute(
        text(
            "DELETE FROM public.scenario_filter_key_map WHERE report_id = CAST(:id AS uuid)"
        ),
        {"id": rid},
    )
    db.execute(
        text("DELETE FROM public.prerun_scripts WHERE report_id = CAST(:id AS uuid)"),
        {"id": rid},
    )
    db.execute(
        text(
            """
            UPDATE public.reports
            SET default_sql_template_id = NULL
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": rid},
    )
    db.execute(
        text("DELETE FROM public.sql_templates WHERE report_id = CAST(:id AS uuid)"),
        {"id": rid},
    )
    db.execute(
        text(
            """
            DELETE FROM public.runs
            WHERE scope_type = 'report' AND scope_id = CAST(:id AS uuid)
            """
        ),
        {"id": rid},
    )
    db.execute(
        text(
            """
            DELETE FROM public.schedules
            WHERE scope_type = 'report' AND scope_id = CAST(:id AS uuid)
            """
        ),
        {"id": rid},
    )
    db.execute(
        text("DELETE FROM public.reports WHERE id = CAST(:id AS uuid)"),
        {"id": rid},
    )
    return {"deleted": True, "id": rid, "counts": preview["counts"]}


def delete_workstream(db: Session, workstream_id: UUID) -> dict[str, Any]:
    preview = preview_delete_workstream(db, workstream_id)
    wid = str(workstream_id)
    screen_ids = [
        str(x)
        for x in db.execute(
            text("SELECT id FROM public.reports WHERE workstream_id = CAST(:id AS uuid)"),
            {"id": wid},
        ).scalars().all()
    ]
    for rid in screen_ids:
        delete_screen(db, UUID(rid))
    db.execute(
        text(
            """
            DELETE FROM public.runs
            WHERE scope_type = 'workstream' AND scope_id = CAST(:id AS uuid)
            """
        ),
        {"id": wid},
    )
    db.execute(
        text(
            """
            DELETE FROM public.schedules
            WHERE scope_type = 'workstream' AND scope_id = CAST(:id AS uuid)
            """
        ),
        {"id": wid},
    )
    db.execute(
        text("DELETE FROM public.brands WHERE workstream_id = CAST(:id AS uuid)"),
        {"id": wid},
    )
    db.execute(
        text("DELETE FROM public.workstreams WHERE id = CAST(:id AS uuid)"),
        {"id": wid},
    )
    return {"deleted": True, "id": wid, "counts": preview["counts"]}


# ---------------------------------------------------------------------------
# Workstream / screen CRUD
# ---------------------------------------------------------------------------


def create_workstream(db: Session, body: WorkstreamCreate) -> dict[str, Any]:
    name = _require_name(body.name)
    row = db.execute(
        text(
            """
            INSERT INTO public.workstreams (id, name)
            VALUES (gen_random_uuid(), :name)
            RETURNING id, name, created_at
            """
        ),
        {"name": name},
    ).mappings().one()
    return {"id": str(row["id"]), "name": row["name"], "created_at": row["created_at"]}


def patch_workstream(db: Session, workstream_id: UUID, body: WorkstreamPatch) -> dict[str, Any]:
    name = _require_name(body.name)
    row = db.execute(
        text(
            """
            UPDATE public.workstreams SET name = :name
            WHERE id = CAST(:id AS uuid)
            RETURNING id, name, created_at
            """
        ),
        {"id": str(workstream_id), "name": name},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return {"id": str(row["id"]), "name": row["name"], "created_at": row["created_at"]}


def _assert_workstream(db: Session, workstream_id: str) -> None:
    exists = db.execute(
        text("SELECT 1 FROM public.workstreams WHERE id = CAST(:id AS uuid)"),
        {"id": workstream_id},
    ).first()
    if not exists:
        raise ApiError(400, "invalid_input")


def _assert_optional_fk(db: Session, table: str, fk_id: str | None) -> None:
    if not fk_id:
        return
    exists = db.execute(
        text(f"SELECT 1 FROM public.{table} WHERE id = CAST(:id AS uuid)"),  # noqa: S608
        {"id": fk_id},
    ).first()
    if not exists:
        raise ApiError(400, "invalid_input")


def validate_default_sql_template(
    db: Session, *, template_id: str | None, report_id: str | None
) -> None:
    """3c rule: project scope, or report scope matching report_id."""
    if not template_id:
        return
    row = db.execute(
        text(
            """
            SELECT id, scope, report_id
            FROM public.sql_templates
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": template_id},
    ).mappings().first()
    if not row:
        raise ApiError(400, "invalid_input")
    scope = (row["scope"] or "project").lower()
    if scope == "project":
        return
    if scope == "report" and report_id and str(row["report_id"]) == report_id:
        return
    raise ApiError(400, "invalid_input")


def create_screen(db: Session, body: ScreenCreate) -> dict[str, Any]:
    name = _require_name(body.name)
    url = (body.url or "").strip()
    if len(url) < 1 or len(url) > URL_MAX:
        raise ApiError(400, "invalid_input")
    ws_id = str(body.workstream_id)
    _assert_workstream(db, ws_id)
    cred = _as_uuid(body.credential_profile_id)
    ref_cred = _as_uuid(body.reference_credential_profile_id)
    wh = _as_uuid(body.warehouse_connector_id)
    tpl = _as_uuid(body.default_sql_template_id)
    brand = _as_uuid(body.brand_id)
    _assert_optional_fk(db, "credential_profiles", cred)
    _assert_optional_fk(db, "credential_profiles", ref_cred)
    _assert_optional_fk(db, "warehouse_connectors", wh)
    _assert_optional_fk(db, "brands", brand)
    # Template validated after insert when report_id known for report-scoped;
    # project templates OK before insert. For create, report-scoped templates
    # cannot yet match — only allow project or null on create; report-scoped
    # bind is a follow-up PATCH (3c) after the screen exists.
    if tpl:
        row = db.execute(
            text(
                "SELECT scope, report_id FROM public.sql_templates WHERE id = CAST(:id AS uuid)"
            ),
            {"id": tpl},
        ).mappings().first()
        if not row:
            raise ApiError(400, "invalid_input")
        if (row["scope"] or "project").lower() != "project":
            raise ApiError(400, "invalid_input")

    ref_url = (body.reference_url or "").strip() or None
    if ref_url and len(ref_url) > URL_MAX:
        raise ApiError(400, "invalid_input")

    row = db.execute(
        text(
            """
            INSERT INTO public.reports (
              id, name, url, reference_url, workstream_id,
              credential_profile_id, reference_credential_profile_id,
              warehouse_connector_id, default_sql_template_id, brand_id
            ) VALUES (
              gen_random_uuid(), :name, :url, :ref_url, CAST(:ws AS uuid),
              CAST(:cred AS uuid), CAST(:ref_cred AS uuid),
              CAST(:wh AS uuid), CAST(:tpl AS uuid), CAST(:brand AS uuid)
            )
            RETURNING id, name, url, workstream_id, default_sql_template_id, created_at
            """
        ),
        {
            "name": name,
            "url": url,
            "ref_url": ref_url,
            "ws": ws_id,
            "cred": cred,
            "ref_cred": ref_cred,
            "wh": wh,
            "tpl": tpl,
            "brand": brand,
        },
    ).mappings().one()
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "url": row["url"],
        "workstream_id": str(row["workstream_id"]),
        "default_sql_template_id": (
            str(row["default_sql_template_id"]) if row["default_sql_template_id"] else None
        ),
        "created_at": row["created_at"],
    }


def patch_screen(db: Session, report_id: UUID, body: ScreenPatch) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    fields: list[str] = []
    params: dict[str, Any] = {"id": str(report_id)}

    if body.name is not None:
        fields.append("name = :name")
        params["name"] = _require_name(body.name)
    if body.url is not None:
        url = body.url.strip()
        if len(url) < 1 or len(url) > URL_MAX:
            raise ApiError(400, "invalid_input")
        fields.append("url = :url")
        params["url"] = url
    if body.workstream_id is not None:
        _assert_workstream(db, str(body.workstream_id))
        fields.append("workstream_id = CAST(:ws AS uuid)")
        params["ws"] = str(body.workstream_id)
    if body.clear_reference_url:
        fields.append("reference_url = NULL")
    elif body.reference_url is not None:
        ref = body.reference_url.strip() or None
        if ref and len(ref) > URL_MAX:
            raise ApiError(400, "invalid_input")
        fields.append("reference_url = :ref_url")
        params["ref_url"] = ref

    def _fk(clear: bool, value: UUID | None, col: str, key: str, table: str) -> None:
        if clear:
            fields.append(f"{col} = NULL")
        elif value is not None:
            sid = str(value)
            _assert_optional_fk(db, table, sid)
            fields.append(f"{col} = CAST(:{key} AS uuid)")
            params[key] = sid

    _fk(body.clear_credential_profile, body.credential_profile_id, "credential_profile_id", "cred", "credential_profiles")
    _fk(
        body.clear_reference_credential_profile,
        body.reference_credential_profile_id,
        "reference_credential_profile_id",
        "ref_cred",
        "credential_profiles",
    )
    _fk(
        body.clear_warehouse_connector,
        body.warehouse_connector_id,
        "warehouse_connector_id",
        "wh",
        "warehouse_connectors",
    )
    _fk(body.clear_brand, body.brand_id, "brand_id", "brand", "brands")

    if body.clear_default_sql_template:
        fields.append("default_sql_template_id = NULL")
    elif body.default_sql_template_id is not None:
        tpl = str(body.default_sql_template_id)
        validate_default_sql_template(db, template_id=tpl, report_id=str(report_id))
        fields.append("default_sql_template_id = CAST(:tpl AS uuid)")
        params["tpl"] = tpl

    if not fields:
        raise ApiError(400, "invalid_input")

    row = db.execute(
        text(
            f"""
            UPDATE public.reports SET {', '.join(fields)}
            WHERE id = CAST(:id AS uuid)
            RETURNING id, name, url, workstream_id, default_sql_template_id, created_at
            """
        ),
        params,
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "url": row["url"],
        "workstream_id": str(row["workstream_id"]),
        "default_sql_template_id": (
            str(row["default_sql_template_id"]) if row["default_sql_template_id"] else None
        ),
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------------------
# Scenarios / filter matrix / prerun
# ---------------------------------------------------------------------------


def create_scenario(
    db: Session, report_id: UUID, body: ScenarioCreate
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    title = _require_name(body.title, max_len=TITLE_MAX)
    row = db.execute(
        text(
            """
            INSERT INTO public.scenarios (
              id, report_id, title, description, type, criticality, status, deferred
            ) VALUES (
              gen_random_uuid(), CAST(:rid AS uuid), :title, :descr, :stype, :crit,
              'active', false
            )
            RETURNING id, title, type, criticality, deferred, created_at
            """
        ),
        {
            "rid": str(report_id),
            "title": title,
            "descr": body.description,
            "stype": body.type,
            "crit": body.criticality,
        },
    ).mappings().one()
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "type": row["type"],
        "criticality": row["criticality"],
        "deferred": bool(row["deferred"]),
        "created_at": row["created_at"],
    }


def patch_scenario(
    db: Session, report_id: UUID, scenario_id: UUID, body: ScenarioPatch
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    exists = db.execute(
        text(
            """
            SELECT 1 FROM public.scenarios
            WHERE id = CAST(:sid AS uuid) AND report_id = CAST(:rid AS uuid)
            """
        ),
        {"sid": str(scenario_id), "rid": str(report_id)},
    ).first()
    if not exists:
        raise ApiError(404, "not_found")

    fields: list[str] = []
    params: dict[str, Any] = {"sid": str(scenario_id)}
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
    if not fields:
        raise ApiError(400, "invalid_input")

    row = db.execute(
        text(
            f"""
            UPDATE public.scenarios SET {', '.join(fields)}
            WHERE id = CAST(:sid AS uuid)
            RETURNING id, title, type, criticality, deferred, created_at
            """
        ),
        params,
    ).mappings().one()
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "type": row["type"],
        "criticality": row["criticality"],
        "deferred": bool(row["deferred"]),
        "created_at": row["created_at"],
    }


def put_filter_matrix(
    db: Session, report_id: UUID, scenario_id: UUID, body: FilterMatrixPut
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    exists = db.execute(
        text(
            """
            SELECT 1 FROM public.scenarios
            WHERE id = CAST(:sid AS uuid) AND report_id = CAST(:rid AS uuid)
            """
        ),
        {"sid": str(scenario_id), "rid": str(report_id)},
    ).first()
    if not exists:
        raise ApiError(404, "not_found")
    if len(body.items) > MATRIX_ITEMS_MAX:
        raise ApiError(400, "invalid_input")

    db.execute(
        text(
            "DELETE FROM public.scenario_filter_matrix WHERE scenario_id = CAST(:sid AS uuid)"
        ),
        {"sid": str(scenario_id)},
    )
    inserted = 0
    for item in body.items:
        if not isinstance(item, dict):
            raise ApiError(400, "invalid_input")
        label = str(item.get("label") or "").strip()
        if len(label) > FILTER_LABEL_MAX:
            raise ApiError(400, "invalid_input")
        filters = item.get("filters")
        if filters is None:
            filters = {}
        if not isinstance(filters, dict):
            raise ApiError(400, "invalid_input")
        db.execute(
            text(
                """
                INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
                VALUES (gen_random_uuid(), CAST(:sid AS uuid), :label, CAST(:filters AS jsonb))
                """
            ),
            {
                "sid": str(scenario_id),
                "label": label or None,
                "filters": _jsonb(filters),
            },
        )
        inserted += 1
    return {"scenario_id": str(scenario_id), "count": inserted}


def put_prerun(db: Session, report_id: UUID, body: PrerunPut) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    name = _require_name(body.name)
    code = body.playwright_code or ""
    if len(code.encode("utf-8")) > PRERUN_CODE_MAX_BYTES:
        raise ApiError(400, "invalid_input")
    steps = body.steps if body.steps is not None else []
    if not isinstance(steps, (list, dict)):
        raise ApiError(400, "invalid_input")

    existing = db.execute(
        text(
            """
            SELECT id FROM public.prerun_scripts
            WHERE report_id = CAST(:rid AS uuid)
            ORDER BY created_at ASC
            LIMIT 1
            """
        ),
        {"rid": str(report_id)},
    ).scalar()
    if existing:
        row = db.execute(
            text(
                """
                UPDATE public.prerun_scripts
                SET name = :name, playwright_code = :code, steps = CAST(:steps AS jsonb)
                WHERE id = CAST(:id AS uuid)
                RETURNING id, name, playwright_code, created_at
                """
            ),
            {
                "id": str(existing),
                "name": name,
                "code": code,
                "steps": _jsonb(steps),
            },
        ).mappings().one()
    else:
        row = db.execute(
            text(
                """
                INSERT INTO public.prerun_scripts (
                  id, report_id, name, playwright_code, steps
                ) VALUES (
                  gen_random_uuid(), CAST(:rid AS uuid), :name, :code, CAST(:steps AS jsonb)
                )
                RETURNING id, name, playwright_code, created_at
                """
            ),
            {
                "rid": str(report_id),
                "name": name,
                "code": code,
                "steps": _jsonb(steps),
            },
        ).mappings().one()
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "playwright_code": row["playwright_code"],
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------------------
# Duplicate
# ---------------------------------------------------------------------------


def _clone_filter_matrix(db: Session, source_sid: str, target_sid: str) -> None:
    rows = db.execute(
        text(
            """
            SELECT label, filters FROM public.scenario_filter_matrix
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY created_at ASC
            """
        ),
        {"sid": source_sid},
    ).mappings().all()
    for r in rows:
        db.execute(
            text(
                """
                INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
                VALUES (gen_random_uuid(), CAST(:sid AS uuid), :label, CAST(:filters AS jsonb))
                """
            ),
            {
                "sid": target_sid,
                "label": r["label"],
                "filters": _jsonb(r["filters"] if r["filters"] is not None else {}),
            },
        )


def _pick_duplicable_script(db: Session, scenario_id: str) -> dict[str, Any] | None:
    rows = db.execute(
        text(
            """
            SELECT id, playwright_code, assertion_spec, sql_template_id, sql_filters,
                   credential_profile_id, reference_credential_profile_id, debug_status,
                   created_at
            FROM public.scripts
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY created_at DESC
            """
        ),
        {"sid": scenario_id},
    ).mappings().all()
    if not rows:
        return None

    def has_code(r: dict[str, Any]) -> bool:
        return bool(str(r.get("playwright_code") or "").strip())

    def has_ref(r: dict[str, Any]) -> bool:
        spec = r.get("assertion_spec") or {}
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except Exception:
                spec = {}
        if not isinstance(spec, dict):
            return False
        return bool(str(spec.get("__reference_playwright_code") or "").strip())

    def duplicable(r: dict[str, Any]) -> bool:
        return has_code(r) or has_ref(r) or bool(r.get("sql_template_id"))

    for r in rows:
        if has_code(r):
            return dict(r)
    for r in rows:
        if duplicable(r):
            return dict(r)
    return None


def _clone_script(
    db: Session,
    source_sid: str,
    target_sid: str,
    sql_template_id_map: dict[str, str] | None = None,
) -> None:
    script = _pick_duplicable_script(db, source_sid)
    if not script:
        return
    tpl = script.get("sql_template_id")
    tpl_s = str(tpl) if tpl else None
    if tpl_s and sql_template_id_map and tpl_s in sql_template_id_map:
        tpl_s = sql_template_id_map[tpl_s]
    spec = script.get("assertion_spec")
    if spec is None:
        spec = {}
    db.execute(
        text(
            """
            INSERT INTO public.scripts (
              id, scenario_id, playwright_code, assertion_spec, sql_template_id,
              sql_filters, credential_profile_id, reference_credential_profile_id,
              debug_status
            ) VALUES (
              gen_random_uuid(), CAST(:sid AS uuid), :code, CAST(:spec AS jsonb),
              CAST(:tpl AS uuid), CAST(:filters AS jsonb),
              CAST(:cred AS uuid), CAST(:ref_cred AS uuid), :debug
            )
            """
        ),
        {
            "sid": target_sid,
            "code": script.get("playwright_code") or "",
            "spec": _jsonb(spec),
            "tpl": tpl_s,
            "filters": _jsonb(script.get("sql_filters") or {}),
            "cred": str(script["credential_profile_id"])
            if script.get("credential_profile_id")
            else None,
            "ref_cred": str(script["reference_credential_profile_id"])
            if script.get("reference_credential_profile_id")
            else None,
            "debug": script.get("debug_status"),
        },
    )


def duplicate_scenario(
    db: Session, report_id: UUID, scenario_id: UUID
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    src = db.execute(
        text(
            """
            SELECT * FROM public.scenarios
            WHERE id = CAST(:sid AS uuid) AND report_id = CAST(:rid AS uuid)
            """
        ),
        {"sid": str(scenario_id), "rid": str(report_id)},
    ).mappings().first()
    if not src:
        raise ApiError(404, "not_found")
    new_title = copy_title(str(src["title"]))
    created = db.execute(
        text(
            """
            INSERT INTO public.scenarios (
              id, report_id, title, description, type, criticality, status,
              prerun_id, reference_url, deferred
            ) VALUES (
              gen_random_uuid(), CAST(:rid AS uuid), :title, :descr, :stype, :crit,
              :status, CAST(:prerun AS uuid), :ref_url, false
            )
            RETURNING id, title
            """
        ),
        {
            "rid": str(src["report_id"]),
            "title": new_title,
            "descr": src.get("description"),
            "stype": src.get("type"),
            "crit": src.get("criticality"),
            "status": src.get("status") or "active",
            "prerun": str(src["prerun_id"]) if src.get("prerun_id") else None,
            "ref_url": src.get("reference_url"),
        },
    ).mappings().one()
    _clone_script(db, str(scenario_id), str(created["id"]))
    _clone_filter_matrix(db, str(scenario_id), str(created["id"]))
    return {"id": str(created["id"]), "title": created["title"]}


def _clone_report_sql_templates(
    db: Session, source_rid: str, target_rid: str
) -> dict[str, str]:
    id_map: dict[str, str] = {}
    rows = db.execute(
        text(
            """
            SELECT id, name, sql_text, parameters, tags, scope
            FROM public.sql_templates
            WHERE report_id = CAST(:rid AS uuid)
            ORDER BY created_at ASC
            """
        ),
        {"rid": source_rid},
    ).mappings().all()
    for t in rows:
        tags = t["tags"] if t["tags"] is not None else []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except Exception:
                tags = []
        if not isinstance(tags, list):
            tags = list(tags) if tags else []
        new_id = db.execute(
            text(
                """
                INSERT INTO public.sql_templates (
                  id, name, sql_text, parameters, tags, scope, report_id
                ) VALUES (
                  gen_random_uuid(), :name, :sql_text, CAST(:params AS jsonb),
                  CAST(:tags AS text[]), :scope, CAST(:rid AS uuid)
                )
                RETURNING id
                """
            ),
            {
                "name": t["name"],
                "sql_text": t["sql_text"],
                "params": _jsonb(t["parameters"] if t["parameters"] is not None else {}),
                "tags": [str(x) for x in tags],
                "scope": t["scope"] or "report",
                "rid": target_rid,
            },
        ).scalar_one()
        id_map[str(t["id"])] = str(new_id)
    return id_map


def _clone_filter_key_map(db: Session, source_rid: str, target_rid: str) -> None:
    rows = db.execute(
        text(
            """
            SELECT fe_label, be_column FROM public.scenario_filter_key_map
            WHERE report_id = CAST(:rid AS uuid)
            ORDER BY created_at ASC
            """
        ),
        {"rid": source_rid},
    ).mappings().all()
    for r in rows:
        db.execute(
            text(
                """
                INSERT INTO public.scenario_filter_key_map (id, report_id, fe_label, be_column)
                VALUES (gen_random_uuid(), CAST(:rid AS uuid), :fe, :be)
                """
            ),
            {"rid": target_rid, "fe": r["fe_label"], "be": r["be_column"]},
        )


def _clone_preruns(db: Session, source_rid: str, target_rid: str) -> dict[str, str]:
    id_map: dict[str, str] = {}
    rows = db.execute(
        text(
            """
            SELECT id, name, playwright_code, steps
            FROM public.prerun_scripts
            WHERE report_id = CAST(:rid AS uuid)
            ORDER BY created_at ASC
            """
        ),
        {"rid": source_rid},
    ).mappings().all()
    for p in rows:
        new_id = db.execute(
            text(
                """
                INSERT INTO public.prerun_scripts (
                  id, report_id, name, playwright_code, steps
                ) VALUES (
                  gen_random_uuid(), CAST(:rid AS uuid), :name, :code, CAST(:steps AS jsonb)
                )
                RETURNING id
                """
            ),
            {
                "rid": target_rid,
                "name": p["name"],
                "code": p["playwright_code"],
                "steps": _jsonb(p["steps"] if p["steps"] is not None else []),
            },
        ).scalar_one()
        id_map[str(p["id"])] = str(new_id)
    return id_map


def duplicate_screen(
    db: Session,
    report_id: UUID,
    *,
    workstream_id: UUID | None = None,
    brand_id: UUID | None = None,
    nest_name: bool = False,
) -> dict[str, Any]:
    src = get_report_or_404(db, report_id)
    new_name = src["name"] if nest_name else copy_title(str(src["name"]))
    ws = str(workstream_id) if workstream_id else str(src["workstream_id"])
    _assert_workstream(db, ws)
    brand = str(brand_id) if brand_id is not None else (
        str(src["brand_id"]) if src.get("brand_id") else None
    )

    created = db.execute(
        text(
            """
            INSERT INTO public.reports (
              id, name, url, reference_url, workstream_id, brand_id,
              credential_profile_id, reference_credential_profile_id,
              warehouse_connector_id, default_sql_template_id, kpi_config
            ) VALUES (
              gen_random_uuid(), :name, :url, :ref_url, CAST(:ws AS uuid), CAST(:brand AS uuid),
              CAST(:cred AS uuid), CAST(:ref_cred AS uuid),
              CAST(:wh AS uuid), CAST(:tpl AS uuid), CAST(:kpi AS jsonb)
            )
            RETURNING id, name
            """
        ),
        {
            "name": new_name,
            "url": src.get("url"),
            "ref_url": src.get("reference_url"),
            "ws": ws,
            "brand": brand,
            "cred": str(src["credential_profile_id"])
            if src.get("credential_profile_id")
            else None,
            "ref_cred": str(src["reference_credential_profile_id"])
            if src.get("reference_credential_profile_id")
            else None,
            "wh": str(src["warehouse_connector_id"])
            if src.get("warehouse_connector_id")
            else None,
            "tpl": str(src["default_sql_template_id"])
            if src.get("default_sql_template_id")
            else None,
            "kpi": _jsonb(src.get("kpi_config") or {}),
        },
    ).mappings().one()
    new_rid = str(created["id"])
    tpl_map = _clone_report_sql_templates(db, str(report_id), new_rid)
    src_default = str(src["default_sql_template_id"]) if src.get("default_sql_template_id") else None
    remapped = tpl_map.get(src_default) if src_default else None
    if remapped:
        db.execute(
            text(
                """
                UPDATE public.reports
                SET default_sql_template_id = CAST(:tpl AS uuid)
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"tpl": remapped, "id": new_rid},
        )
    elif src_default and src_default not in tpl_map:
        # Keep project-scoped default as-is (already inserted).
        pass
    else:
        db.execute(
            text(
                """
                UPDATE public.reports SET default_sql_template_id = NULL
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": new_rid},
        )

    _clone_filter_key_map(db, str(report_id), new_rid)
    prerun_map = _clone_preruns(db, str(report_id), new_rid)

    scenarios = db.execute(
        text(
            """
            SELECT * FROM public.scenarios
            WHERE report_id = CAST(:rid AS uuid)
            ORDER BY created_at ASC
            """
        ),
        {"rid": str(report_id)},
    ).mappings().all()
    for sc in scenarios:
        prerun = None
        if sc.get("prerun_id"):
            prerun = prerun_map.get(str(sc["prerun_id"]))
        new_sc = db.execute(
            text(
                """
                INSERT INTO public.scenarios (
                  id, report_id, title, description, type, criticality, status,
                  prerun_id, reference_url, deferred
                ) VALUES (
                  gen_random_uuid(), CAST(:rid AS uuid), :title, :descr, :stype, :crit,
                  :status, CAST(:prerun AS uuid), :ref_url, :deferred
                )
                RETURNING id
                """
            ),
            {
                "rid": new_rid,
                "title": sc["title"],
                "descr": sc.get("description"),
                "stype": sc.get("type"),
                "crit": sc.get("criticality"),
                "status": sc.get("status") or "active",
                "prerun": prerun,
                "ref_url": sc.get("reference_url"),
                "deferred": bool(sc.get("deferred")),
            },
        ).mappings().one()
        _clone_script(db, str(sc["id"]), str(new_sc["id"]), tpl_map)
        _clone_filter_matrix(db, str(sc["id"]), str(new_sc["id"]))

    return {"id": new_rid, "name": created["name"]}


def duplicate_workstream(db: Session, workstream_id: UUID) -> dict[str, Any]:
    src = db.execute(
        text("SELECT id, name FROM public.workstreams WHERE id = CAST(:id AS uuid)"),
        {"id": str(workstream_id)},
    ).mappings().first()
    if not src:
        raise ApiError(404, "not_found")
    created = db.execute(
        text(
            """
            INSERT INTO public.workstreams (id, name)
            VALUES (gen_random_uuid(), :name)
            RETURNING id, name
            """
        ),
        {"name": copy_title(str(src["name"]))},
    ).mappings().one()
    new_wid = str(created["id"])

    brand_map: dict[str, str] = {}
    brands = db.execute(
        text(
            """
            SELECT id, name FROM public.brands
            WHERE workstream_id = CAST(:id AS uuid)
            """
        ),
        {"id": str(workstream_id)},
    ).mappings().all()
    for b in brands:
        nid = db.execute(
            text(
                """
                INSERT INTO public.brands (id, name, workstream_id)
                VALUES (gen_random_uuid(), :name, CAST(:wid AS uuid))
                RETURNING id
                """
            ),
            {"name": b["name"], "wid": new_wid},
        ).scalar_one()
        brand_map[str(b["id"])] = str(nid)

    reports = db.execute(
        text(
            """
            SELECT id, brand_id FROM public.reports
            WHERE workstream_id = CAST(:id AS uuid)
            ORDER BY created_at ASC
            """
        ),
        {"id": str(workstream_id)},
    ).mappings().all()
    for r in reports:
        brand = brand_map.get(str(r["brand_id"])) if r.get("brand_id") else None
        duplicate_screen(
            db,
            UUID(str(r["id"])),
            workstream_id=UUID(new_wid),
            brand_id=UUID(brand) if brand else None,
            nest_name=True,
        )
    return {"id": new_wid, "name": created["name"]}


# ---------------------------------------------------------------------------
# Runs + schedules
# ---------------------------------------------------------------------------


def cancel_run(
    db: Session,
    run_id: UUID,
    *,
    cancelled_from: str = "screens_ui",
    actor_user_id: Any = None,
    ip: str | None = None,
) -> dict[str, Any]:
    from rtb_backend.runs import actions as run_actions

    return run_actions.cancel_run(
        db,
        run_id,
        cancelled_from=cancelled_from,
        actor_user_id=actor_user_id,
        ip=ip,
    )


def delete_run(
    db: Session,
    run_id: UUID,
    *,
    actor_user_id: Any = None,
    ip: str | None = None,
) -> dict[str, Any]:
    from rtb_backend.runs import actions as run_actions

    return run_actions.delete_run(
        db, run_id, actor_user_id=actor_user_id, ip=ip
    )


def create_schedule(
    db: Session, report_id: UUID, body: ScheduleCreate
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    return _create_scope_schedule(db, scope_type="report", scope_id=report_id, body=body)


def create_workstream_schedule(
    db: Session, workstream_id: UUID, body: ScheduleCreate
) -> dict[str, Any]:
    _assert_workstream(db, str(workstream_id))
    return _create_scope_schedule(
        db, scope_type="workstream", scope_id=workstream_id, body=body
    )


def _create_scope_schedule(
    db: Session, *, scope_type: str, scope_id: UUID, body: ScheduleCreate
) -> dict[str, Any]:
    cron = (body.cron or "").strip()
    if not cron or len(cron) > 200:
        raise ApiError(400, "invalid_input")
    row = db.execute(
        text(
            """
            INSERT INTO public.schedules (
              id, scope_type, scope_id, cron, enabled, comparator, timezone
            ) VALUES (
              gen_random_uuid(), :stype, CAST(:sid AS uuid), :cron, :enabled,
              :comparator, :tz
            )
            RETURNING id, cron, enabled, comparator, timezone, created_at
            """
        ),
        {
            "stype": scope_type,
            "sid": str(scope_id),
            "cron": cron,
            "enabled": body.enabled,
            "comparator": body.comparator,
            "tz": body.timezone.strip() or "UTC",
        },
    ).mappings().one()
    return {
        "id": str(row["id"]),
        "cron": row["cron"],
        "enabled": bool(row["enabled"]),
        "comparator": row["comparator"],
        "timezone": row["timezone"],
        "created_at": row["created_at"],
    }


def patch_schedule(
    db: Session, report_id: UUID, schedule_id: UUID, body: SchedulePatch
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    return _patch_scope_schedule(
        db,
        scope_type="report",
        scope_id=report_id,
        schedule_id=schedule_id,
        body=body,
    )


def patch_workstream_schedule(
    db: Session, workstream_id: UUID, schedule_id: UUID, body: SchedulePatch
) -> dict[str, Any]:
    _assert_workstream(db, str(workstream_id))
    return _patch_scope_schedule(
        db,
        scope_type="workstream",
        scope_id=workstream_id,
        schedule_id=schedule_id,
        body=body,
    )


def _patch_scope_schedule(
    db: Session,
    *,
    scope_type: str,
    scope_id: UUID,
    schedule_id: UUID,
    body: SchedulePatch,
) -> dict[str, Any]:
    exists = db.execute(
        text(
            """
            SELECT 1 FROM public.schedules
            WHERE id = CAST(:sid AS uuid)
              AND scope_type = :stype
              AND scope_id = CAST(:scope AS uuid)
            """
        ),
        {"sid": str(schedule_id), "stype": scope_type, "scope": str(scope_id)},
    ).first()
    if not exists:
        raise ApiError(404, "not_found")
    fields: list[str] = []
    params: dict[str, Any] = {"sid": str(schedule_id)}
    if body.cron is not None:
        cron = body.cron.strip()
        if not cron:
            raise ApiError(400, "invalid_input")
        fields.append("cron = :cron")
        params["cron"] = cron
    if body.enabled is not None:
        fields.append("enabled = :enabled")
        params["enabled"] = body.enabled
    if body.comparator is not None:
        fields.append("comparator = :comparator")
        params["comparator"] = body.comparator
    if body.timezone is not None:
        fields.append("timezone = :tz")
        params["tz"] = body.timezone.strip() or "UTC"
    if not fields:
        raise ApiError(400, "invalid_input")
    row = db.execute(
        text(
            f"""
            UPDATE public.schedules SET {', '.join(fields)}
            WHERE id = CAST(:sid AS uuid)
            RETURNING id, cron, enabled, comparator, timezone, created_at
            """
        ),
        params,
    ).mappings().one()
    return {
        "id": str(row["id"]),
        "cron": row["cron"],
        "enabled": bool(row["enabled"]),
        "comparator": row["comparator"],
        "timezone": row["timezone"],
        "created_at": row["created_at"],
    }


def delete_schedule(db: Session, report_id: UUID, schedule_id: UUID) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    return _delete_scope_schedule(
        db, scope_type="report", scope_id=report_id, schedule_id=schedule_id
    )


def delete_workstream_schedule(
    db: Session, workstream_id: UUID, schedule_id: UUID
) -> dict[str, Any]:
    _assert_workstream(db, str(workstream_id))
    return _delete_scope_schedule(
        db,
        scope_type="workstream",
        scope_id=workstream_id,
        schedule_id=schedule_id,
    )


def _delete_scope_schedule(
    db: Session, *, scope_type: str, scope_id: UUID, schedule_id: UUID
) -> dict[str, Any]:
    result = db.execute(
        text(
            """
            DELETE FROM public.schedules
            WHERE id = CAST(:sid AS uuid)
              AND scope_type = :stype
              AND scope_id = CAST(:scope AS uuid)
            RETURNING id
            """
        ),
        {"sid": str(schedule_id), "stype": scope_type, "scope": str(scope_id)},
    ).first()
    if not result:
        raise ApiError(404, "not_found")
    return {"deleted": True, "id": str(schedule_id)}


def list_bind_options(db: Session) -> dict[str, Any]:
    """id+name only — no secrets. Any authenticated user (needed for screen dialog)."""
    creds = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, name, username
                FROM public.credential_profiles
                ORDER BY name ASC
                LIMIT 500
                """
            )
        ).mappings().all()
    ]
    warehouses = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, name, kind
                FROM public.warehouse_connectors
                ORDER BY created_at DESC
                LIMIT 500
                """
            )
        ).mappings().all()
    ]
    templates = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, name, scope, report_id
                FROM public.sql_templates
                ORDER BY name ASC
                LIMIT 500
                """
            )
        ).mappings().all()
    ]
    for row in creds + warehouses + templates:
        if "id" in row:
            row["id"] = str(row["id"])
        if row.get("report_id"):
            row["report_id"] = str(row["report_id"])
    return {
        "credentials": creds,
        "warehouses": warehouses,
        "sql_templates": templates,
    }
