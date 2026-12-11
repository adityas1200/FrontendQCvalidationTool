"""Canonical script GET/PUT + script_versions — port of canonicalScript.ts."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.errors import ApiError
from rtb_backend.scenarios.schemas import (
    ASSERTION_SPEC_MAX,
    PLAYWRIGHT_CODE_MAX,
    REF_CODE_KEY,
    ScriptPut,
)
from rtb_backend.scenarios.service import _as_uuid, _clamp, get_scenario_or_404

VERSIONS_DEFAULT = 50
VERSIONS_MAX = 200
CANONICAL_LIMIT = 25


def _script_has_saved_code(row: dict[str, Any] | None) -> bool:
    return bool(str((row or {}).get("playwright_code") or "").strip())


def _created_at_key(row: dict[str, Any]) -> str:
    return str(row.get("created_at") or "")


def pick_canonical_script(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Port of pickCanonicalScript: newest non-empty playwright_code, else newest stub."""
    if not rows:
        return None
    ordered = sorted(rows, key=_created_at_key, reverse=True)
    with_code = [r for r in ordered if _script_has_saved_code(r)]
    if with_code:
        return with_code[0]
    return ordered[0]


def _row_out(row: dict[str, Any], *, include_bodies: bool = True) -> dict[str, Any]:
    spec = row.get("assertion_spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = {}
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "scenario_id": str(row["scenario_id"]),
        "sql_template_id": str(row["sql_template_id"]) if row.get("sql_template_id") else None,
        "credential_profile_id": (
            str(row["credential_profile_id"]) if row.get("credential_profile_id") else None
        ),
        "reference_credential_profile_id": (
            str(row["reference_credential_profile_id"])
            if row.get("reference_credential_profile_id")
            else None
        ),
        "debug_status": row.get("debug_status"),
        "created_at": row["created_at"],
        "has_code": _script_has_saved_code(row),
        "playwright_code_len": len(str(row.get("playwright_code") or "").encode("utf-8")),
    }
    if include_bodies:
        out["playwright_code"] = row.get("playwright_code") or ""
        out["assertion_spec"] = spec if isinstance(spec, dict) else {}
        out["sql_filters"] = row.get("sql_filters") or {}
    return out


def _load_script_rows(db: Session, scenario_id: UUID) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                       sql_filters, credential_profile_id, reference_credential_profile_id,
                       debug_status, created_at
                FROM public.scripts
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC
                LIMIT :lim
                """
            ),
            {"sid": _as_uuid(scenario_id), "lim": CANONICAL_LIMIT},
        ).mappings().all()
    ]


def get_canonical_script(db: Session, scenario_id: UUID) -> dict[str, Any] | None:
    get_scenario_or_404(db, scenario_id)
    rows = _load_script_rows(db, scenario_id)
    picked = pick_canonical_script(rows)
    if not picked:
        return None
    return _row_out(picked, include_bodies=True)


def _assert_optional_cred(db: Session, cred_id: str | None) -> None:
    if not cred_id:
        return
    ok = db.execute(
        text("SELECT 1 FROM public.credential_profiles WHERE id = CAST(:id AS uuid)"),
        {"id": cred_id},
    ).first()
    if not ok:
        raise ApiError(404, "not_found")


def _assert_optional_template(db: Session, tpl_id: str | None) -> None:
    if not tpl_id:
        return
    ok = db.execute(
        text("SELECT 1 FROM public.sql_templates WHERE id = CAST(:id AS uuid)"),
        {"id": tpl_id},
    ).first()
    if not ok:
        raise ApiError(404, "not_found")


def put_canonical_script(
    db: Session,
    scenario_id: UUID,
    body: ScriptPut,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """One transaction: FOR UPDATE scenario, then update-or-insert canonical row."""
    locked = db.execute(
        text(
            """
            SELECT id FROM public.scenarios
            WHERE id = CAST(:sid AS uuid)
            FOR UPDATE
            """
        ),
        {"sid": _as_uuid(scenario_id)},
    ).first()
    if not locked:
        raise ApiError(404, "not_found")

    rows = _load_script_rows(db, scenario_id)
    coded = pick_canonical_script(rows)
    coded_id = str(coded["id"]) if coded and _script_has_saved_code(coded) else None
    fallback_id = str(rows[0]["id"]) if rows else None
    preferred = str(body.preferred_id) if body.preferred_id else None

    if preferred:
        belongs = db.execute(
            text(
                """
                SELECT 1 FROM public.scripts
                WHERE id = CAST(:id AS uuid) AND scenario_id = CAST(:sid AS uuid)
                """
            ),
            {"id": preferred, "sid": _as_uuid(scenario_id)},
        ).first()
        if not belongs and not coded_id and not fallback_id:
            raise ApiError(404, "not_found")
        if not belongs:
            preferred = None

    target_id = coded_id or preferred or fallback_id

    sql_tpl_set = body.clear_sql_template or body.sql_template_id is not None
    sql_tpl = None if body.clear_sql_template else (
        str(body.sql_template_id) if body.sql_template_id is not None else None
    )
    if sql_tpl_set and sql_tpl:
        _assert_optional_template(db, sql_tpl)

    cred_set = body.clear_credential_profile or body.credential_profile_id is not None
    cred = None if body.clear_credential_profile else (
        str(body.credential_profile_id) if body.credential_profile_id is not None else None
    )
    if cred_set and cred:
        _assert_optional_cred(db, cred)

    ref_set = (
        body.clear_reference_credential_profile
        or body.reference_credential_profile_id is not None
    )
    ref_cred = None if body.clear_reference_credential_profile else (
        str(body.reference_credential_profile_id)
        if body.reference_credential_profile_id is not None
        else None
    )
    if ref_set and ref_cred:
        _assert_optional_cred(db, ref_cred)

    # When updating, preserve unspecified bodies from existing row
    existing = next((r for r in rows if str(r["id"]) == target_id), None) if target_id else None
    code = (
        body.playwright_code
        if body.playwright_code is not None
        else (str(existing.get("playwright_code") or "") if existing else "")
    )
    if len(code.encode("utf-8")) > PLAYWRIGHT_CODE_MAX:
        raise ApiError(400, "invalid_input")

    existing_spec: dict[str, Any] = {}
    if existing:
        raw = existing.get("assertion_spec") or {}
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                raw = {}
        if isinstance(raw, dict):
            existing_spec = dict(raw)

    if body.assertion_spec is not None:
        spec = dict(body.assertion_spec)
        # G1: preserve __reference_playwright_code unless reference editor opts in.
        if not body.update_reference_code:
            if REF_CODE_KEY in existing_spec:
                spec[REF_CODE_KEY] = existing_spec[REF_CODE_KEY]
            else:
                spec.pop(REF_CODE_KEY, None)
    else:
        spec = existing_spec
    if not isinstance(spec, dict):
        spec = {}
    spec_blob = json.dumps(spec, separators=(",", ":"))
    if len(spec_blob.encode("utf-8")) > ASSERTION_SPEC_MAX:
        raise ApiError(400, "invalid_input")

    params: dict[str, Any] = {
        "sid": _as_uuid(scenario_id),
        "code": code,
        "spec": spec_blob,
    }

    if target_id:
        sets = ["playwright_code = :code", "assertion_spec = CAST(:spec AS jsonb)"]
        params["id"] = target_id
        if sql_tpl_set:
            if sql_tpl:
                sets.append("sql_template_id = CAST(:tpl AS uuid)")
                params["tpl"] = sql_tpl
            else:
                sets.append("sql_template_id = NULL")
        if cred_set:
            if cred:
                sets.append("credential_profile_id = CAST(:cred AS uuid)")
                params["cred"] = cred
            else:
                sets.append("credential_profile_id = NULL")
        if ref_set:
            if ref_cred:
                sets.append("reference_credential_profile_id = CAST(:ref_cred AS uuid)")
                params["ref_cred"] = ref_cred
            else:
                sets.append("reference_credential_profile_id = NULL")
        row = db.execute(
            text(
                f"""
                UPDATE public.scripts SET {', '.join(sets)}
                WHERE id = CAST(:id AS uuid) AND scenario_id = CAST(:sid AS uuid)
                RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                          sql_filters, credential_profile_id, reference_credential_profile_id,
                          debug_status, created_at
                """
            ),
            params,
        ).mappings().first()
        if not row:
            raise ApiError(404, "not_found")
    else:
        params["tpl"] = sql_tpl if sql_tpl_set else None
        params["cred"] = cred if cred_set else None
        params["ref_cred"] = ref_cred if ref_set else None
        row = db.execute(
            text(
                """
                INSERT INTO public.scripts (
                  id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                  credential_profile_id, reference_credential_profile_id, debug_status
                ) VALUES (
                  gen_random_uuid(), CAST(:sid AS uuid), :code, CAST(:spec AS jsonb),
                  CAST(:tpl AS uuid), CAST(:cred AS uuid), CAST(:ref_cred AS uuid), 'draft'
                )
                RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                          sql_filters, credential_profile_id, reference_credential_profile_id,
                          debug_status, created_at
                """
            ),
            params,
        ).mappings().one()

    out = _row_out(dict(row), include_bodies=True)
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="script.persist",
        target_type="scripts",
        target_id=out["id"],
        ip=ip,
        meta={
            "scenario_id": str(scenario_id),
            "script_id": out["id"],
            "playwright_code_len": out["playwright_code_len"],
            "assertion_spec_len": len(spec_blob.encode("utf-8")),
            "secret_changed": False,
        },
    )
    return out


def list_script_versions(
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
                SELECT count(*)::int FROM public.script_versions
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
            SELECT id, script_id, scenario_id, version, sql_template_id, created_at,
                   length(coalesce(playwright_code, ''))::int AS playwright_code_len,
                   (coalesce(playwright_code, '') <> '') AS has_code
            FROM public.script_versions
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
                "script_id": str(r["script_id"]) if r.get("script_id") else None,
                "scenario_id": str(r["scenario_id"]),
                "version": r["version"],
                "sql_template_id": (
                    str(r["sql_template_id"]) if r.get("sql_template_id") else None
                ),
                "created_at": r["created_at"],
                "has_code": bool(r["has_code"]),
                "playwright_code_len": int(r["playwright_code_len"] or 0),
            }
        )
    return {
        "items": items,
        "limit": lim,
        "offset": off,
        "total": total,
        "truncated": total > off + lim,
    }


def get_script_version(
    db: Session, scenario_id: UUID, version_id: UUID
) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    row = db.execute(
        text(
            """
            SELECT id, script_id, scenario_id, version, playwright_code, assertion_spec,
                   sql_template_id, created_at
            FROM public.script_versions
            WHERE id = CAST(:vid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            """
        ),
        {"vid": _as_uuid(version_id), "sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    spec = row.get("assertion_spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = {}
    return {
        "id": str(row["id"]),
        "script_id": str(row["script_id"]) if row.get("script_id") else None,
        "scenario_id": str(row["scenario_id"]),
        "version": row["version"],
        "playwright_code": row.get("playwright_code") or "",
        "assertion_spec": spec if isinstance(spec, dict) else {},
        "sql_template_id": str(row["sql_template_id"]) if row.get("sql_template_id") else None,
        "created_at": row["created_at"],
    }


def patch_script_credentials(
    db: Session,
    scenario_id: UUID,
    *,
    field: str,
    value: UUID | None,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    if field not in ("credential_profile_id", "reference_credential_profile_id"):
        raise ApiError(400, "invalid_input")
    locked = db.execute(
        text(
            "SELECT id FROM public.scenarios WHERE id = CAST(:sid AS uuid) FOR UPDATE"
        ),
        {"sid": _as_uuid(scenario_id)},
    ).first()
    if not locked:
        raise ApiError(404, "not_found")
    rows = _load_script_rows(db, scenario_id)
    picked = pick_canonical_script(rows)
    if not picked:
        raise ApiError(404, "not_found")
    val = str(value) if value else None
    if val:
        _assert_optional_cred(db, val)
    if val:
        sql = f"""
            UPDATE public.scripts SET {field} = CAST(:val AS uuid)
            WHERE id = CAST(:id AS uuid) AND scenario_id = CAST(:sid AS uuid)
            RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                      sql_filters, credential_profile_id, reference_credential_profile_id,
                      debug_status, created_at
        """
    else:
        sql = f"""
            UPDATE public.scripts SET {field} = NULL
            WHERE id = CAST(:id AS uuid) AND scenario_id = CAST(:sid AS uuid)
            RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                      sql_filters, credential_profile_id, reference_credential_profile_id,
                      debug_status, created_at
        """
    row = db.execute(
        text(sql),
        {"val": val, "id": str(picked["id"]), "sid": _as_uuid(scenario_id)},
    ).mappings().one()
    out = _row_out(dict(row), include_bodies=True)
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="script.credential_override",
        target_type="scripts",
        target_id=out["id"],
        ip=ip,
        meta={
            "scenario_id": str(scenario_id),
            "script_id": out["id"],
            "field": field,
            "cleared": value is None,
            "secret_changed": False,
        },
    )
    return out


def apply_credentials_to_report(
    db: Session,
    scenario_id: UUID,
    *,
    field: str,
    value: UUID | None,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    if field not in ("credential_profile_id", "reference_credential_profile_id"):
        raise ApiError(400, "invalid_input")
    scen = get_scenario_or_404(db, scenario_id)
    report_id = str(scen["report_id"])
    locked = db.execute(
        text("SELECT id FROM public.reports WHERE id = CAST(:rid AS uuid) FOR UPDATE"),
        {"rid": report_id},
    ).first()
    if not locked:
        raise ApiError(404, "not_found")
    val = str(value) if value else None
    if val:
        _assert_optional_cred(db, val)

    if val:
        db.execute(
            text(
                f"UPDATE public.reports SET {field} = CAST(:val AS uuid) WHERE id = CAST(:rid AS uuid)"
            ),
            {"val": val, "rid": report_id},
        )
        result = db.execute(
            text(
                f"""
                UPDATE public.scripts sc SET {field} = CAST(:val AS uuid)
                FROM public.scenarios s
                WHERE sc.scenario_id = s.id AND s.report_id = CAST(:rid AS uuid)
                """
            ),
            {"val": val, "rid": report_id},
        )
    else:
        db.execute(
            text(
                f"UPDATE public.reports SET {field} = NULL WHERE id = CAST(:rid AS uuid)"
            ),
            {"rid": report_id},
        )
        result = db.execute(
            text(
                f"""
                UPDATE public.scripts sc SET {field} = NULL
                FROM public.scenarios s
                WHERE sc.scenario_id = s.id AND s.report_id = CAST(:rid AS uuid)
                """
            ),
            {"rid": report_id},
        )
    updated = int(result.rowcount or 0)
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="report.apply_credentials",
        target_type="reports",
        target_id=report_id,
        ip=ip,
        meta={
            "report_id": report_id,
            "scenario_id": str(scenario_id),
            "field": field,
            "scripts_updated": updated,
            "cleared": value is None,
            "secret_changed": False,
        },
    )
    return {
        "report_id": report_id,
        "field": field,
        "scripts_updated": updated,
        "cleared": value is None,
    }


# --- #9a persist generated script (Deno persistGeneratedScript / merge_script_spec) ---

TREND_CHECK_KPI = "Trend check"
REF_GENERATED_BY = "__reference_generated_by"
REF_GENERATED_AT = "__reference_generated_at"
MAIN_GENERATED_BY = "__generated_by"
MAIN_GENERATED_AT = "__generated_at"
MAIN_USES_REF_SOURCE = "__main_uses_reference_source"


def _utcnow_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _lock_canonical_script_row(
    db: Session, scenario_id: UUID | str
) -> dict[str, Any] | None:
    """Pick canonical row and ``FOR UPDATE`` it (G6)."""
    sid = _as_uuid(scenario_id)
    # Lock scenario first so insert races serialize.
    locked = db.execute(
        text(
            """
            SELECT id FROM public.scenarios
            WHERE id = CAST(:sid AS uuid)
            FOR UPDATE
            """
        ),
        {"sid": sid},
    ).first()
    if not locked:
        raise ApiError(404, "not_found")

    rows = _load_script_rows(db, sid)  # type: ignore[arg-type]
    picked = pick_canonical_script(rows)
    if not picked:
        return None
    row = db.execute(
        text(
            """
            SELECT id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                   sql_filters, credential_profile_id, reference_credential_profile_id,
                   debug_status, created_at
            FROM public.scripts
            WHERE id = CAST(:id AS uuid)
            FOR UPDATE
            """
        ),
        {"id": str(picked["id"])},
    ).mappings().first()
    return dict(row) if row else None


def persist_generated_script(
    db: Session,
    *,
    scenario_id: UUID | str,
    playwright_code: str,
    target: str,
    generated_by: str,
    main_uses_reference_source: bool = False,
    credential_profile_id: str | None = None,
) -> dict[str, Any]:
    """Atomic main/reference merge (G6) — parity with Deno agent-scripts L66–170.

    Reference updates only ``__reference_*`` keys via jsonb ``||`` so a concurrent
    main save cannot clobber reference (and vice versa for main ``__`` keys + code).
    """
    code = playwright_code if isinstance(playwright_code, str) else ""
    if len(code.encode("utf-8")) > PLAYWRIGHT_CODE_MAX:
        raise ApiError(400, "invalid_input")
    tgt = (target or "main").strip().lower()
    if tgt not in ("main", "reference"):
        raise ApiError(400, "invalid_target")
    gen_by = (generated_by or "").strip() or "unknown"
    now = _utcnow_iso()
    sid = _as_uuid(scenario_id)
    is_ref = tgt == "reference"
    existing = _lock_canonical_script_row(db, sid)

    if is_ref:
        patch = {
            REF_CODE_KEY: code,
            REF_GENERATED_BY: gen_by,
            REF_GENERATED_AT: now,
        }
        if existing:
            row = db.execute(
                text(
                    """
                    UPDATE public.scripts
                       SET assertion_spec = COALESCE(assertion_spec, '{}'::jsonb)
                                            || CAST(:patch AS jsonb)
                     WHERE id = CAST(:id AS uuid)
                 RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                           sql_filters, credential_profile_id, reference_credential_profile_id,
                           debug_status, created_at
                    """
                ),
                {"id": str(existing["id"]), "patch": json.dumps(patch)},
            ).mappings().first()
            if not row:
                raise ApiError(500, "persist_failed")
            return _row_out(dict(row), include_bodies=True)

        spec = dict(patch)
        row = db.execute(
            text(
                """
                INSERT INTO public.scripts
                  (id, scenario_id, playwright_code, assertion_spec, debug_status)
                VALUES
                  (gen_random_uuid(), CAST(:sid AS uuid), '', CAST(:spec AS jsonb), 'draft')
                RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                          sql_filters, credential_profile_id, reference_credential_profile_id,
                          debug_status, created_at
                """
            ),
            {"sid": sid, "spec": json.dumps(spec)},
        ).mappings().first()
        if not row:
            raise ApiError(500, "persist_failed")
        return _row_out(dict(row), include_bodies=True)

    # --- main ---
    if not code.strip():
        raise ApiError(400, "empty_playwright_code")

    patch: dict[str, Any] = {
        MAIN_GENERATED_BY: gen_by,
        MAIN_GENERATED_AT: now,
    }
    if main_uses_reference_source:
        patch[MAIN_USES_REF_SOURCE] = True
    if "trend_check" in gen_by:
        patch["kpis"] = [
            f"{TREND_CHECK_KPI} Weekly",
            f"{TREND_CHECK_KPI} Monthly",
            f"{TREND_CHECK_KPI} Quarterly",
        ]
        patch["kpi_tolerances"] = {
            f"{TREND_CHECK_KPI} Weekly": {"value": 0, "unit": "pct", "op": "eq"},
            f"{TREND_CHECK_KPI} Monthly": {"value": 0, "unit": "pct", "op": "eq"},
            f"{TREND_CHECK_KPI} Quarterly": {"value": 0, "unit": "pct", "op": "eq"},
        }

    remove_main_uses = not main_uses_reference_source
    cred_sql = ""
    params: dict[str, Any] = {
        "code": code,
        "patch": json.dumps(patch),
    }
    if main_uses_reference_source and credential_profile_id:
        cred_sql = ", credential_profile_id = CAST(:cred AS uuid)"
        params["cred"] = str(credential_profile_id)

    if existing:
        params["id"] = str(existing["id"])
        # jsonb || merge patch; optionally drop __main_uses_reference_source (G6).
        if remove_main_uses:
            spec_sql = (
                "(COALESCE(assertion_spec, '{}'::jsonb) || CAST(:patch AS jsonb))"
                f" - '{MAIN_USES_REF_SOURCE}'"
            )
        else:
            spec_sql = "(COALESCE(assertion_spec, '{}'::jsonb) || CAST(:patch AS jsonb))"
        row = db.execute(
            text(
                f"""
                UPDATE public.scripts
                   SET playwright_code = :code,
                       debug_status = 'draft',
                       assertion_spec = {spec_sql}
                       {cred_sql}
                 WHERE id = CAST(:id AS uuid)
             RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                       sql_filters, credential_profile_id, reference_credential_profile_id,
                       debug_status, created_at
                """
            ),
            params,
        ).mappings().first()
        if not row or not str(row.get("playwright_code") or "").strip():
            raise ApiError(500, "persist_failed")
        return _row_out(dict(row), include_bodies=True)

    insert_spec = dict(patch)
    if not main_uses_reference_source:
        insert_spec.pop(MAIN_USES_REF_SOURCE, None)
    insert_params: dict[str, Any] = {
        "sid": sid,
        "code": code,
        "spec": json.dumps(insert_spec),
    }
    cred_col = ""
    cred_val = ""
    if main_uses_reference_source and credential_profile_id:
        cred_col = ", credential_profile_id"
        cred_val = ", CAST(:cred AS uuid)"
        insert_params["cred"] = str(credential_profile_id)
    row = db.execute(
        text(
            f"""
            INSERT INTO public.scripts
              (id, scenario_id, playwright_code, assertion_spec, debug_status{cred_col})
            VALUES
              (gen_random_uuid(), CAST(:sid AS uuid), :code, CAST(:spec AS jsonb),
               'draft'{cred_val})
            RETURNING id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                      sql_filters, credential_profile_id, reference_credential_profile_id,
                      debug_status, created_at
            """
        ),
        insert_params,
    ).mappings().first()
    if not row or not str(row.get("playwright_code") or "").strip():
        raise ApiError(500, "persist_failed")
    return _row_out(dict(row), include_bodies=True)

