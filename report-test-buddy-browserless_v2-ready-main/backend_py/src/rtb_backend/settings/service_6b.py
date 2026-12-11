"""Settings 6b: warehouse connectors, credential profiles, api tokens."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.errors import ApiError
from rtb_backend.settings.sanitize import has_nonempty, merge_extra, scrub_extra
from rtb_backend.settings.schemas import (
    EXTRA_JSON_MAX,
    NAME_MAX,
    WH_KINDS,
    ApiTokenCreate,
    CredentialCreate,
    CredentialPatch,
    WarehouseCreate,
    WarehousePatch,
)
from rtb_backend.settings.tokens import generate_api_token, hash_api_token

WH_COLS = (
    "id, name, kind, host, port, account, database, schema, warehouse, role, "
    "http_path, auth_method, username, password_secret_ref, token_secret_ref, "
    "extra, created_at"
)
CRED_COLS = "id, name, login_url, username, password_secret_ref, extra, created_at"
TOKEN_COLS = "id, name, scopes, last_used_at, created_at"

# Audit meta must not contain the substring "password" (write_admin_audit wipes meta).
_AUDIT_FIELD_ALIAS = {
    "password_secret_ref": "pass_secret_ref",
}


def _audit_fields(changed: list[str]) -> list[str]:
    return [_AUDIT_FIELD_ALIAS.get(f, f) for f in changed]


def _require_name(name: str) -> str:
    n = (name or "").strip()
    if not n or len(n) > NAME_MAX:
        raise ApiError(400, "invalid_input")
    return n


def _json_size_ok(obj: Any) -> None:
    raw = json.dumps(obj if obj is not None else {})
    if len(raw.encode("utf-8")) > EXTRA_JSON_MAX:
        raise ApiError(400, "invalid_input")


def _serialize_warehouse(row: Any) -> dict[str, Any]:
    extra_safe, extra_flags = scrub_extra(row.get("extra") or {})
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "host": row.get("host"),
        "port": row.get("port"),
        "account": row.get("account"),
        "database": row.get("database"),
        "schema": row.get("schema"),
        "warehouse": row.get("warehouse"),
        "role": row.get("role"),
        "http_path": row.get("http_path"),
        "auth_method": row.get("auth_method"),
        "username": row.get("username"),
        "created_at": row.get("created_at"),
        "has_password_secret": has_nonempty(row.get("password_secret_ref")),
        "has_token_secret": has_nonempty(row.get("token_secret_ref")),
        "extra": extra_safe,
        **{k: v for k, v in extra_flags.items() if k.startswith("has_")},
    }


def list_warehouses(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"""
            SELECT {WH_COLS}
            FROM public.warehouse_connectors
            ORDER BY created_at DESC NULLS LAST, name ASC
            LIMIT 500
            """
        )
    ).mappings().all()
    return [_serialize_warehouse(dict(r)) for r in rows]


def create_warehouse(
    db: Session,
    body: WarehouseCreate,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    name = _require_name(body.name)
    kind = (body.kind or "").strip()
    if kind not in WH_KINDS:
        raise ApiError(400, "invalid_input")
    extra = body.extra or {}
    if not isinstance(extra, dict):
        raise ApiError(400, "invalid_input")
    _json_size_ok(extra)
    schema = body.schema_name
    row = db.execute(
        text(
            f"""
            INSERT INTO public.warehouse_connectors (
              id, name, kind, host, port, account, database, schema, warehouse, role,
              http_path, auth_method, username, password_secret_ref, token_secret_ref, extra
            ) VALUES (
              gen_random_uuid(), :name, :kind, :host, :port, :account, :database, :schema,
              :warehouse, :role, :http_path, :auth_method, :username, :pass_ref, :token_ref,
              CAST(:extra AS jsonb)
            )
            RETURNING {WH_COLS}
            """
        ),
        {
            "name": name,
            "kind": kind,
            "host": (body.host or "").strip() or None,
            "port": body.port,
            "account": (body.account or "").strip() or None,
            "database": (body.database or "").strip() or None,
            "schema": (schema or "").strip() or None if schema is not None else None,
            "warehouse": (body.warehouse or "").strip() or None,
            "role": (body.role or "").strip() or None,
            "http_path": (body.http_path or "").strip() or None,
            "auth_method": (body.auth_method or "").strip() or None,
            "username": (body.username or "").strip() or None,
            "pass_ref": (body.password_secret_ref or "").strip() or None,
            "token_ref": (body.token_secret_ref or "").strip() or None,
            "extra": json.dumps(extra),
        },
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.warehouse.create",
        target_type="warehouse_connectors",
        target_id=row["id"],
        ip=ip,
        meta={
            "name": name,
            "kind": kind,
            "changed_fields": ["name", "kind"],
            "secret_changed": bool(body.password_secret_ref or body.token_secret_ref),
            "secret_cleared": False,
        },
    )
    return _serialize_warehouse(dict(row))


def _get_warehouse(db: Session, wid: UUID) -> Any:
    row = db.execute(
        text(f"SELECT {WH_COLS} FROM public.warehouse_connectors WHERE id = CAST(:id AS uuid)"),
        {"id": str(wid)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return row


def patch_warehouse(
    db: Session,
    wid: UUID,
    body: WarehousePatch,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    existing = _get_warehouse(db, wid)
    changed: list[str] = []
    secret_changed = False
    secret_cleared = False
    patch = body.model_dump(exclude_unset=True, by_alias=True)

    name = existing["name"]
    kind = existing["kind"]
    host = existing["host"]
    port = existing["port"]
    account = existing["account"]
    database = existing["database"]
    schema = existing["schema"]
    warehouse = existing["warehouse"]
    role = existing["role"]
    http_path = existing["http_path"]
    auth_method = existing["auth_method"]
    username = existing["username"]
    pass_ref = existing["password_secret_ref"]
    token_ref = existing["token_secret_ref"]
    extra = dict(existing["extra"] or {})

    if "name" in patch:
        name = _require_name(patch["name"])
        changed.append("name")
    if "kind" in patch:
        kind = (patch["kind"] or "").strip()
        if kind not in WH_KINDS:
            raise ApiError(400, "invalid_input")
        changed.append("kind")

    def _opt_str(key: str, current: Any) -> Any:
        if key not in patch:
            return current
        changed.append(key)
        val = patch[key]
        if isinstance(val, str):
            return val.strip() or None
        return val

    host = _opt_str("host", host)
    account = _opt_str("account", account)
    database = _opt_str("database", database)
    warehouse = _opt_str("warehouse", warehouse)
    role = _opt_str("role", role)
    http_path = _opt_str("http_path", http_path)
    auth_method = _opt_str("auth_method", auth_method)
    username = _opt_str("username", username)
    if "schema" in patch:
        schema = (patch["schema"] or "").strip() or None if isinstance(patch["schema"], str) else patch["schema"]
        changed.append("schema")
    if "port" in patch:
        port = patch["port"]
        changed.append("port")

    if patch.get("clear_password_secret"):
        if pass_ref:
            secret_cleared = True
        pass_ref = None
        changed.append("password_secret_ref")
    elif "password_secret_ref" in patch:
        pass_ref = (patch["password_secret_ref"] or "").strip() or None
        secret_changed = True
        changed.append("password_secret_ref")

    if patch.get("clear_token_secret"):
        if token_ref:
            secret_cleared = True
        token_ref = None
        changed.append("token_secret_ref")
    elif "token_secret_ref" in patch:
        token_ref = (patch["token_secret_ref"] or "").strip() or None
        secret_changed = True
        changed.append("token_secret_ref")

    if "extra" in patch or "clear_extra_keys" in patch:
        before = json.dumps(extra, sort_keys=True)
        extra = merge_extra(
            extra,
            patch.get("extra"),
            clear_keys=patch.get("clear_extra_keys"),
        )
        _json_size_ok(extra)
        if json.dumps(extra, sort_keys=True) != before:
            changed.append("extra")
            if patch.get("clear_extra_keys"):
                secret_cleared = True
            if patch.get("extra"):
                secret_changed = True

    row = db.execute(
        text(
            f"""
            UPDATE public.warehouse_connectors SET
              name = :name, kind = :kind, host = :host, port = :port, account = :account,
              database = :database, schema = :schema, warehouse = :warehouse, role = :role,
              http_path = :http_path, auth_method = :auth_method, username = :username,
              password_secret_ref = :pass_ref, token_secret_ref = :token_ref,
              extra = CAST(:extra AS jsonb)
            WHERE id = CAST(:id AS uuid)
            RETURNING {WH_COLS}
            """
        ),
        {
            "id": str(wid),
            "name": name,
            "kind": kind,
            "host": host,
            "port": port,
            "account": account,
            "database": database,
            "schema": schema,
            "warehouse": warehouse,
            "role": role,
            "http_path": http_path,
            "auth_method": auth_method,
            "username": username,
            "pass_ref": pass_ref,
            "token_ref": token_ref,
            "extra": json.dumps(extra),
        },
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.warehouse.patch",
        target_type="warehouse_connectors",
        target_id=wid,
        ip=ip,
        meta={
            "changed_fields": _audit_fields(changed) or ["noop"],
            "secret_changed": secret_changed,
            "secret_cleared": secret_cleared,
        },
    )
    return _serialize_warehouse(dict(row))

def preview_delete_warehouse(db: Session, wid: UUID) -> dict[str, Any]:
    row = _get_warehouse(db, wid)
    screens = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.reports
                WHERE warehouse_connector_id = CAST(:id AS uuid)
                """
            ),
            {"id": str(wid)},
        ).scalar_one()
    )
    return {
        "kind": "warehouse_connector",
        "id": str(row["id"]),
        "name": row["name"],
        "on_delete": "SET NULL",
        "counts": {
            "screens": screens,
            "reports.warehouse_connector_id": screens,
        },
        "warning": (
            "Screens will lose their warehouse; warehouse-backed runs will fail until re-bound."
        ),
    }


def delete_warehouse(
    db: Session,
    wid: UUID,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    preview = preview_delete_warehouse(db, wid)
    # FKs are ON DELETE SET NULL — allow delete; screens unbound.
    db.execute(
        text("DELETE FROM public.warehouse_connectors WHERE id = CAST(:id AS uuid)"),
        {"id": str(wid)},
    )
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.warehouse.delete",
        target_type="warehouse_connectors",
        target_id=wid,
        ip=ip,
        meta={
            "changed_fields": ["deleted"],
            "secret_changed": False,
            "secret_cleared": False,
            "counts": preview["counts"],
        },
    )
    return {"deleted": True, "id": str(wid), "counts": preview["counts"]}


def _serialize_credential(row: Any) -> dict[str, Any]:
    extra_safe, extra_flags = scrub_extra(row.get("extra") or {})
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "login_url": row.get("login_url"),
        "username": row.get("username"),
        "created_at": row.get("created_at"),
        "has_password_secret": has_nonempty(row.get("password_secret_ref")),
        "extra": extra_safe,
        **{k: v for k, v in extra_flags.items() if k.startswith("has_")},
    }


def list_credentials(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"""
            SELECT {CRED_COLS}
            FROM public.credential_profiles
            ORDER BY created_at DESC NULLS LAST, name ASC
            LIMIT 500
            """
        )
    ).mappings().all()
    return [_serialize_credential(dict(r)) for r in rows]


def create_credential(
    db: Session,
    body: CredentialCreate,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    name = _require_name(body.name)
    extra = body.extra or {}
    if not isinstance(extra, dict):
        raise ApiError(400, "invalid_input")
    _json_size_ok(extra)
    row = db.execute(
        text(
            f"""
            INSERT INTO public.credential_profiles (
              id, name, login_url, username, password_secret_ref, extra
            ) VALUES (
              gen_random_uuid(), :name, :login_url, :username, :pass_ref, CAST(:extra AS jsonb)
            )
            RETURNING {CRED_COLS}
            """
        ),
        {
            "name": name,
            "login_url": (body.login_url or "").strip() or None,
            "username": (body.username or "").strip() or None,
            "pass_ref": (body.password_secret_ref or "").strip() or None,
            "extra": json.dumps(extra),
        },
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.credential.create",
        target_type="credential_profiles",
        target_id=row["id"],
        ip=ip,
        meta={
            "name": name,
            "changed_fields": ["name"],
            "secret_changed": bool(body.password_secret_ref),
            "secret_cleared": False,
        },
    )
    return _serialize_credential(dict(row))


def _get_credential(db: Session, cid: UUID) -> Any:
    row = db.execute(
        text(f"SELECT {CRED_COLS} FROM public.credential_profiles WHERE id = CAST(:id AS uuid)"),
        {"id": str(cid)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return row


def patch_credential(
    db: Session,
    cid: UUID,
    body: CredentialPatch,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    existing = _get_credential(db, cid)
    changed: list[str] = []
    secret_changed = False
    secret_cleared = False
    patch = body.model_dump(exclude_unset=True)

    name = existing["name"]
    login_url = existing["login_url"]
    username = existing["username"]
    pass_ref = existing["password_secret_ref"]
    extra = dict(existing["extra"] or {})

    if "name" in patch:
        name = _require_name(patch["name"])
        changed.append("name")
    if "login_url" in patch:
        login_url = (patch["login_url"] or "").strip() or None
        changed.append("login_url")
    if "username" in patch:
        username = (patch["username"] or "").strip() or None
        changed.append("username")

    if patch.get("clear_password_secret"):
        if pass_ref:
            secret_cleared = True
        pass_ref = None
        changed.append("password_secret_ref")
    elif "password_secret_ref" in patch:
        pass_ref = (patch["password_secret_ref"] or "").strip() or None
        secret_changed = True
        changed.append("password_secret_ref")

    if "extra" in patch or "clear_extra_keys" in patch:
        before = json.dumps(extra, sort_keys=True)
        extra = merge_extra(
            extra,
            patch.get("extra"),
            clear_keys=patch.get("clear_extra_keys"),
        )
        _json_size_ok(extra)
        if json.dumps(extra, sort_keys=True) != before:
            changed.append("extra")
            if patch.get("clear_extra_keys"):
                secret_cleared = True
            if patch.get("extra"):
                secret_changed = True

    row = db.execute(
        text(
            f"""
            UPDATE public.credential_profiles SET
              name = :name, login_url = :login_url, username = :username,
              password_secret_ref = :pass_ref, extra = CAST(:extra AS jsonb)
            WHERE id = CAST(:id AS uuid)
            RETURNING {CRED_COLS}
            """
        ),
        {
            "id": str(cid),
            "name": name,
            "login_url": login_url,
            "username": username,
            "pass_ref": pass_ref,
            "extra": json.dumps(extra),
        },
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.credential.patch",
        target_type="credential_profiles",
        target_id=cid,
        ip=ip,
        meta={
            "changed_fields": _audit_fields(changed) or ["noop"],
            "secret_changed": secret_changed,
            "secret_cleared": secret_cleared,
        },
    )
    return _serialize_credential(dict(row))

def preview_delete_credential(db: Session, cid: UUID) -> dict[str, Any]:
    row = _get_credential(db, cid)
    params = {"id": str(cid)}
    screens_main = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.reports
                WHERE credential_profile_id = CAST(:id AS uuid)
                """
            ),
            params,
        ).scalar_one()
    )
    screens_ref = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.reports
                WHERE reference_credential_profile_id = CAST(:id AS uuid)
                """
            ),
            params,
        ).scalar_one()
    )
    scripts_main = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.scripts
                WHERE credential_profile_id = CAST(:id AS uuid)
                """
            ),
            params,
        ).scalar_one()
    )
    scripts_ref = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.scripts
                WHERE reference_credential_profile_id = CAST(:id AS uuid)
                """
            ),
            params,
        ).scalar_one()
    )
    screens = screens_main + screens_ref
    scripts = scripts_main + scripts_ref
    return {
        "kind": "credential_profile",
        "id": str(row["id"]),
        "name": row["name"],
        "on_delete": "SET NULL",
        "counts": {
            "screens": screens,
            "scripts": scripts,
            "reports.credential_profile_id": screens_main,
            "reports.reference_credential_profile_id": screens_ref,
            "scripts.credential_profile_id": scripts_main,
            "scripts.reference_credential_profile_id": scripts_ref,
        },
        "warning": (
            "Screens and scripts will lose their credential; "
            "their runs will fail until re-bound."
        ),
    }


def delete_credential(
    db: Session,
    cid: UUID,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    preview = preview_delete_credential(db, cid)
    db.execute(
        text("DELETE FROM public.credential_profiles WHERE id = CAST(:id AS uuid)"),
        {"id": str(cid)},
    )
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.credential.delete",
        target_type="credential_profiles",
        target_id=cid,
        ip=ip,
        meta={
            "changed_fields": ["deleted"],
            "secret_changed": False,
            "secret_cleared": False,
            "counts": preview["counts"],
        },
    )
    return {"deleted": True, "id": str(cid), "counts": preview["counts"]}


def _serialize_token(row: Any) -> dict[str, Any]:
    scopes = row.get("scopes") or {}
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "scopes": {
            "scope_type": scopes.get("scope_type"),
            "scope_id": scopes.get("scope_id"),
        },
        "last_used_at": row.get("last_used_at"),
        "created_at": row.get("created_at"),
    }


def list_api_tokens(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            f"""
            SELECT {TOKEN_COLS}
            FROM public.api_tokens
            ORDER BY created_at DESC
            LIMIT 500
            """
        )
    ).mappings().all()
    return [_serialize_token(dict(r)) for r in rows]


def create_api_token(
    db: Session,
    body: ApiTokenCreate,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    name = _require_name(body.name)
    scope_type = body.scope_type
    scope_id = body.scope_id
    if scope_id is not None:
        if scope_type == "report":
            ok = db.execute(
                text("SELECT 1 FROM public.reports WHERE id = CAST(:id AS uuid)"),
                {"id": str(scope_id)},
            ).first()
        else:
            ok = db.execute(
                text("SELECT 1 FROM public.workstreams WHERE id = CAST(:id AS uuid)"),
                {"id": str(scope_id)},
            ).first()
        if not ok:
            raise ApiError(400, "invalid_input")

    plaintext = generate_api_token()
    token_hash = hash_api_token(plaintext)
    scopes = {
        "scope_type": scope_type,
        "scope_id": str(scope_id) if scope_id else None,
    }
    row = db.execute(
        text(
            f"""
            INSERT INTO public.api_tokens (id, name, token_hash, scopes)
            VALUES (
              gen_random_uuid(), :name, :th, CAST(:scopes AS jsonb)
            )
            RETURNING {TOKEN_COLS}
            """
        ),
        {"name": name, "th": token_hash, "scopes": json.dumps(scopes)},
    ).mappings().one()
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.token.create",
        target_type="api_tokens",
        target_id=row["id"],
        ip=ip,
        meta={
            "name": name,
            "changed_fields": ["name", "scopes"],
            "secret_changed": True,
            "secret_cleared": False,
        },
    )
    out = _serialize_token(dict(row))
    out["token"] = plaintext  # shown once
    return out


def preview_delete_api_token(db: Session, tid: UUID) -> dict[str, Any]:
    row = db.execute(
        text(f"SELECT {TOKEN_COLS} FROM public.api_tokens WHERE id = CAST(:id AS uuid)"),
        {"id": str(tid)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return {
        "kind": "api_token",
        "id": str(row["id"]),
        "name": row["name"],
        "on_delete": "NONE",
        "counts": {"fk_references": 0},
        "code_references": ["supabase/functions/trigger-run"],
    }


def delete_api_token(
    db: Session,
    tid: UUID,
    *,
    actor_user_id: UUID | str,
    ip: str | None,
) -> dict[str, Any]:
    preview = preview_delete_api_token(db, tid)
    db.execute(
        text("DELETE FROM public.api_tokens WHERE id = CAST(:id AS uuid)"),
        {"id": str(tid)},
    )
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="settings.token.revoke",
        target_type="api_tokens",
        target_id=tid,
        ip=ip,
        meta={
            "changed_fields": ["deleted"],
            "secret_changed": False,
            "secret_cleared": True,
        },
    )
    return {"deleted": True, "id": str(tid), "counts": preview["counts"]}
