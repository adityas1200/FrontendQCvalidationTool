"""Load generate-script context — Deno agent-scripts L196–L259 (no passwords)."""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.errors import ApiError
from rtb_backend.scenarios.script_service import pick_canonical_script


def _as_dict(spec: Any) -> dict[str, Any]:
    if isinstance(spec, dict):
        return spec
    if isinstance(spec, str):
        try:
            v = json.loads(spec)
            return v if isinstance(v, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def main_should_use_reference_source(
    *,
    scenario_type: str,
    title: str,
    description: str,
    is_reference_target: bool,
) -> bool:
    """Deno L233–L239."""
    if is_reference_target:
        return False
    if str(scenario_type or "").lower() != "warehouse_match":
        return False
    desc_blob = f"{title or ''}\n{description or ''}".lower()
    mentions = bool(
        re.search(r"\breference\b[^.\n]*\b(url|frontend|ui|screen|link)\b", desc_blob)
        or re.search(
            r"\bref(?:erence)?\s*(?:url|ui|frontend)\s*(?:vs|versus|against|→|->)\s*"
            r"(?:backend|warehouse|be\b|db|sql)",
            desc_blob,
        )
    )
    return mentions


def load_generate_context(
    db: Session,
    *,
    scenario_id: UUID | str,
    target: str,
) -> dict[str, Any]:
    """Parity with Deno L196–L259. Never selects credential passwords."""
    sid = str(scenario_id)
    is_ref = (target or "main").strip().lower() == "reference"

    row = db.execute(
        text(
            """
            SELECT s.id::text AS id,
                   s.title,
                   s.description,
                   s.type,
                   s.report_id::text AS report_id,
                   r.name AS report_name,
                   r.url AS report_url,
                   r.reference_url,
                   r.kpi_config,
                   r.credential_profile_id::text AS report_cred,
                   r.reference_credential_profile_id::text AS report_ref_cred
            FROM public.scenarios s
            JOIN public.reports r ON r.id = s.report_id
            WHERE s.id = CAST(:id AS uuid)
            """
        ),
        {"id": sid},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")

    # G7: do not load sql_templates (unused in Deno).
    combos = [
        dict(c)
        for c in db.execute(
            text(
                """
                SELECT id::text AS id, label, filters
                FROM public.scenario_filter_matrix
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at ASC
                LIMIT 200
                """
            ),
            {"sid": sid},
        ).mappings().all()
    ]
    for c in combos:
        if isinstance(c.get("filters"), str):
            try:
                c["filters"] = json.loads(c["filters"])
            except json.JSONDecodeError:
                c["filters"] = {}

    scripts = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, playwright_code, assertion_spec,
                       credential_profile_id::text AS credential_profile_id,
                       reference_credential_profile_id::text AS reference_credential_profile_id,
                       created_at
                FROM public.scripts
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC
                LIMIT 25
                """
            ),
            {"sid": sid},
        ).mappings().all()
    ]
    for s in scripts:
        s["assertion_spec"] = _as_dict(s.get("assertion_spec"))
    existing = pick_canonical_script(scripts)

    use_ref_src = main_should_use_reference_source(
        scenario_type=str(row["type"] or ""),
        title=str(row["title"] or ""),
        description=str(row["description"] or ""),
        is_reference_target=is_ref,
    )
    use_reference_source = is_ref or use_ref_src

    if use_reference_source:
        cred_id = (
            (existing or {}).get("reference_credential_profile_id")
            or row["report_ref_cred"]
            or (existing or {}).get("credential_profile_id")
            or row["report_cred"]
        )
    else:
        cred_id = (existing or {}).get("credential_profile_id") or row["report_cred"]

    cred: dict[str, Any] | None = None
    if cred_id:
        crow = db.execute(
            text(
                """
                SELECT name, username, login_url
                FROM public.credential_profiles
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": str(cred_id)},
        ).mappings().first()
        if crow:
            cred = {
                "name": crow["name"],
                "username": crow["username"],
                "login_url": crow["login_url"],
            }

    primary_url = str(row["report_url"] or "")
    reference_url = str(row["reference_url"] or "")
    target_url = (reference_url or primary_url) if use_reference_source else primary_url

    kpi_config = row["kpi_config"]
    if isinstance(kpi_config, str):
        try:
            kpi_config = json.loads(kpi_config)
        except json.JSONDecodeError:
            kpi_config = {}

    scenario_obj = {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "type": row["type"],
        "reports": {
            "id": row["report_id"],
            "name": row["report_name"],
            "url": primary_url,
            "reference_url": reference_url,
            "kpi_config": kpi_config,
            "credential_profile_id": row["report_cred"],
            "reference_credential_profile_id": row["report_ref_cred"],
        },
    }

    existing_out = None
    if existing:
        existing_out = {
            "id": str(existing["id"]),
            "playwright_code": existing.get("playwright_code") or "",
            "assertion_spec": _as_dict(existing.get("assertion_spec")),
            "credential_profile_id": existing.get("credential_profile_id"),
            "reference_credential_profile_id": existing.get("reference_credential_profile_id"),
        }

    return {
        "scenario": scenario_obj,
        "existing_script": existing_out,
        "filter_combos": [
            {"id": c["id"], "label": c.get("label"), "filters": c.get("filters") or {}}
            for c in combos
        ],
        "cred_id": str(cred_id) if cred_id else None,
        "cred": cred,
        "target_url": target_url,
        "main_should_use_reference_source": use_ref_src,
        "is_reference_target": is_ref,
    }
