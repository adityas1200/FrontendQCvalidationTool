"""Settings 6a: llm, agents, browser, global schedules. Admin-only callers."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.errors import ApiError
from rtb_backend.settings.sanitize import has_nonempty, scrub_extra
from rtb_backend.settings.schemas import (
    AGENT_KEYS,
    EXTRA_JSON_MAX,
    LLM_KINDS,
    NAME_MAX,
    AgentModelUpsert,
    BrowserRuntimeCreate,
    GlobalScheduleCreate,
    LlmProviderCreate,
)


def _require_name(name: str) -> str:
    n = (name or "").strip()
    if not n or len(n) > NAME_MAX:
        raise ApiError(400, "invalid_input")
    return n


def _json_size_ok(obj: Any) -> None:
    raw = json.dumps(obj if obj is not None else {})
    if len(raw.encode("utf-8")) > EXTRA_JSON_MAX:
        raise ApiError(400, "invalid_input")


def _serialize_llm(row: Any) -> dict[str, Any]:
    extra_safe, extra_flags = scrub_extra(row.get("extra") or {})
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "base_url": row.get("base_url"),
        "model_default": row.get("model_default"),
        "created_at": row.get("created_at"),
        "has_api_key_secret": has_nonempty(row.get("api_key_secret_ref")),
        "has_wrapper_payload_template": has_nonempty(row.get("wrapper_payload_template")),
        "extra": extra_safe,
        **{k: v for k, v in extra_flags.items() if k.startswith("has_")},
    }


def list_llm_providers(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, name, kind, base_url, model_default, api_key_secret_ref,
                   wrapper_payload_template, extra, created_at
            FROM public.llm_providers
            ORDER BY created_at DESC NULLS LAST, name ASC
            LIMIT 500
            """
        )
    ).mappings().all()
    return [_serialize_llm(dict(r)) for r in rows]


def create_llm_provider(
    db: Session,
    body: LlmProviderCreate,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    name = _require_name(body.name)
    kind = (body.kind or "").strip()
    if kind not in LLM_KINDS:
        raise ApiError(400, "invalid_input")
    extra = body.extra or {}
    if not isinstance(extra, dict):
        raise ApiError(400, "invalid_input")
    _json_size_ok(extra)
    ref = (body.api_key_secret_ref or "").strip() or None
    tpl = body.wrapper_payload_template
    if tpl is not None and len(tpl) > 64 * 1024:
        raise ApiError(400, "invalid_input")
    row = db.execute(
        text(
            """
            INSERT INTO public.llm_providers (
              id, name, kind, base_url, model_default, api_key_secret_ref,
              wrapper_payload_template, extra
            ) VALUES (
              gen_random_uuid(), :name, :kind, :base_url, :model_default, :ref,
              :tpl, CAST(:extra AS jsonb)
            )
            RETURNING id, name, kind, base_url, model_default, api_key_secret_ref,
                      wrapper_payload_template, extra, created_at
            """
        ),
        {
            "name": name,
            "kind": kind,
            "base_url": (body.base_url or "").strip() or None,
            "model_default": (body.model_default or "").strip() or None,
            "ref": ref,
            "tpl": tpl,
            "extra": json.dumps(extra),
        },
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.llm.create",
        target_type="llm_providers",
        target_id=row["id"],
        ip=ip,
        meta={
            "name": name,
            "kind": kind,
            "secret_changed": bool(ref),
            "changed_fields": ["name", "kind", "base_url", "model_default"],
        },
    )
    return _serialize_llm(dict(row))


def _serialize_agent(row: Any | None, agent_key: str) -> dict[str, Any]:
    if not row:
        return {
            "agent_key": agent_key,
            "id": None,
            "llm_provider_id": None,
            "model": None,
            "temperature": None,
            "system_instruction": None,
        }
    return {
        "agent_key": row["agent_key"],
        "id": str(row["id"]),
        "llm_provider_id": str(row["llm_provider_id"]) if row.get("llm_provider_id") else None,
        "model": row.get("model"),
        "temperature": float(row["temperature"]) if row.get("temperature") is not None else None,
        "system_instruction": row.get("system_instruction"),
    }


def list_agent_models(db: Session) -> list[dict[str, Any]]:
    rows = {
        r["agent_key"]: dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, agent_key, llm_provider_id, model, temperature, system_instruction
                FROM public.agent_model_config
                WHERE agent_key = ANY(CAST(:keys AS text[]))
                """
            ),
            {"keys": sorted(AGENT_KEYS)},
        ).mappings().all()
    }
    return [_serialize_agent(rows.get(k), k) for k in sorted(AGENT_KEYS)]


def upsert_agent_model(
    db: Session,
    body: AgentModelUpsert,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    """Upsert by agent_key. UNIQUE(agent_key) exists in db/rds 05 — ON CONFLICT used."""
    key = (body.agent_key or "").strip()
    if key not in AGENT_KEYS:
        raise ApiError(400, "invalid_input")

    changed: list[str] = []
    existing = db.execute(
        text(
            """
            SELECT id, agent_key, llm_provider_id, model, temperature, system_instruction
            FROM public.agent_model_config
            WHERE agent_key = :key
            FOR UPDATE
            """
        ),
        {"key": key},
    ).mappings().first()

    provider_id = existing["llm_provider_id"] if existing else None
    model = existing["model"] if existing else None
    temperature = existing["temperature"] if existing else None
    instruction = existing["system_instruction"] if existing else None

    if body.clear_llm_provider:
        if provider_id is not None:
            changed.append("llm_provider_id")
        provider_id = None
    elif body.llm_provider_id is not None:
        exists = db.execute(
            text("SELECT 1 FROM public.llm_providers WHERE id = CAST(:id AS uuid)"),
            {"id": str(body.llm_provider_id)},
        ).first()
        if not exists:
            raise ApiError(400, "invalid_input")
        provider_id = body.llm_provider_id
        changed.append("llm_provider_id")

    if body.model is not None:
        model = body.model.strip() or None
        changed.append("model")
    if body.temperature is not None:
        temperature = body.temperature
        changed.append("temperature")
    if body.clear_system_instruction:
        instruction = None
        changed.append("system_instruction")
    elif body.system_instruction is not None:
        instruction = body.system_instruction
        changed.append("system_instruction")

    row = db.execute(
        text(
            """
            INSERT INTO public.agent_model_config (
              id, agent_key, llm_provider_id, model, temperature, system_instruction
            ) VALUES (
              gen_random_uuid(), :key, CAST(:pid AS uuid), :model, :temp, :instr
            )
            ON CONFLICT (agent_key) DO UPDATE SET
              llm_provider_id = EXCLUDED.llm_provider_id,
              model = EXCLUDED.model,
              temperature = EXCLUDED.temperature,
              system_instruction = EXCLUDED.system_instruction
            RETURNING id, agent_key, llm_provider_id, model, temperature, system_instruction
            """
        ),
        {
            "key": key,
            "pid": str(provider_id) if provider_id else None,
            "model": model,
            "temp": temperature,
            "instr": instruction,
        },
    ).mappings().one()

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.agent_model.upsert",
        target_type="agent_model_config",
        target_id=row["id"],
        ip=ip,
        meta={
            "agent_key": key,
            "changed_fields": changed or ["upsert"],
            "secret_changed": False,
            "secret_cleared": False,
        },
    )
    return _serialize_agent(dict(row), key)


def _serialize_browser(row: Any) -> dict[str, Any]:
    extra_safe, extra_flags = scrub_extra(row.get("extra") or {})
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "provider": row.get("provider"),
        "created_at": row.get("created_at"),
        "has_ws_secret": has_nonempty(row.get("ws_endpoint_secret_ref")),
        "extra": extra_safe,
        **{k: v for k, v in extra_flags.items() if k.startswith("has_")},
    }


def list_browser_runtimes(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, name, provider, ws_endpoint_secret_ref, extra, created_at
            FROM public.browser_runtime
            ORDER BY created_at DESC NULLS LAST, name ASC
            LIMIT 200
            """
        )
    ).mappings().all()
    return [_serialize_browser(dict(r)) for r in rows]


def create_browser_runtime(
    db: Session,
    body: BrowserRuntimeCreate,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    name = _require_name(body.name)
    extra = body.extra or {}
    if not isinstance(extra, dict):
        raise ApiError(400, "invalid_input")
    _json_size_ok(extra)
    ref = None if body.clear_ws_endpoint_secret else ((body.ws_endpoint_secret_ref or "").strip() or None)
    row = db.execute(
        text(
            """
            INSERT INTO public.browser_runtime (
              id, name, provider, ws_endpoint_secret_ref, extra
            ) VALUES (
              gen_random_uuid(), :name, :provider, :ref, CAST(:extra AS jsonb)
            )
            RETURNING id, name, provider, ws_endpoint_secret_ref, extra, created_at
            """
        ),
        {
            "name": name,
            "provider": (body.provider or "").strip() or None,
            "ref": ref,
            "extra": json.dumps(extra),
        },
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.browser.create",
        target_type="browser_runtime",
        target_id=row["id"],
        ip=ip,
        meta={
            "name": name,
            "changed_fields": ["name", "provider"],
            "secret_changed": bool(ref),
            "secret_cleared": bool(body.clear_ws_endpoint_secret),
        },
    )
    return _serialize_browser(dict(row))


def list_schedules(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, scope_type, scope_id, cron, enabled, last_run_at, next_run_at,
                   created_at, comparator, timezone
            FROM public.schedules
            ORDER BY created_at DESC
            LIMIT 500
            """
        )
    ).mappings().all()
    return [
        {
            "id": str(r["id"]),
            "scope_type": r["scope_type"],
            "scope_id": str(r["scope_id"]) if r["scope_id"] else None,
            "cron": r["cron"],
            "enabled": bool(r["enabled"]),
            "last_run_at": r.get("last_run_at"),
            "next_run_at": r.get("next_run_at"),
            "created_at": r.get("created_at"),
            "comparator": r.get("comparator"),
            "timezone": r.get("timezone"),
        }
        for r in rows
    ]


def create_global_schedule(
    db: Session,
    body: GlobalScheduleCreate,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    cron = (body.cron or "").strip()
    if not cron or len(cron) > 200:
        raise ApiError(400, "invalid_input")
    scope_type = body.scope_type
    scope_id = body.scope_id
    if scope_type == "report":
        ok = db.execute(
            text("SELECT 1 FROM public.reports WHERE id = CAST(:id AS uuid)"),
            {"id": str(scope_id)},
        ).first()
    elif scope_type == "workstream":
        ok = db.execute(
            text("SELECT 1 FROM public.workstreams WHERE id = CAST(:id AS uuid)"),
            {"id": str(scope_id)},
        ).first()
    else:
        raise ApiError(400, "invalid_input")
    if not ok:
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
            RETURNING id, scope_type, scope_id, cron, enabled, last_run_at, next_run_at,
                      created_at, comparator, timezone
            """
        ),
        {
            "stype": scope_type,
            "sid": str(scope_id),
            "cron": cron,
            "enabled": body.enabled,
            "comparator": body.comparator,
            "tz": (body.timezone or "UTC").strip() or "UTC",
        },
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.schedule.create",
        target_type="schedules",
        target_id=row["id"],
        ip=ip,
        meta={
            "scope_type": scope_type,
            "changed_fields": ["scope_type", "scope_id", "cron", "enabled"],
            "secret_changed": False,
            "secret_cleared": False,
            "note": "scheduler_not_migrated_rtb",
        },
    )
    return {
        "id": str(row["id"]),
        "scope_type": row["scope_type"],
        "scope_id": str(row["scope_id"]) if row["scope_id"] else None,
        "cron": row["cron"],
        "enabled": bool(row["enabled"]),
        "last_run_at": row.get("last_run_at"),
        "next_run_at": row.get("next_run_at"),
        "created_at": row.get("created_at"),
        "comparator": row.get("comparator"),
        "timezone": row.get("timezone"),
    }
