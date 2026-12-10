"""Admin audit logging — never store passwords or hashes."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

_log = logging.getLogger("rtb.audit")

FORBIDDEN_META_KEYS = frozenset(
    {
        "password",
        "temporary_password",
        "current_password",
        "new_password",
        "password_hash",
        "token",
        "session_token",
    }
)


def _scrub_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    if not meta:
        return {}
    out: dict[str, Any] = {}
    for k, v in meta.items():
        kl = str(k).lower()
        if kl in FORBIDDEN_META_KEYS or "password" in kl or kl.endswith("_token"):
            continue
        if isinstance(v, str) and any(
            s in v.lower() for s in ("password=", "bearer ", "postgresql://")
        ):
            continue
        out[str(k)] = v
    return out


def write_admin_audit(
    db: Session,
    *,
    actor_user_id: UUID | str | None,
    action: str,
    target_user_id: UUID | str | None = None,
    target_email: str | None = None,
    target_type: str | None = None,
    target_id: UUID | str | None = None,
    ip: str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    scrubbed = _scrub_meta(meta)
    # Defense: refuse if scrubbed somehow still contains password-like values.
    blob = str(scrubbed).lower()
    if "password" in blob or "bearer " in blob:
        scrubbed = {k: v for k, v in scrubbed.items() if "password" not in str(k).lower()}
        blob = str(scrubbed).lower()
        if "password" in blob:
            scrubbed = {}

    import json

    ip_param = None
    if ip:
        import ipaddress

        try:
            ipaddress.ip_address(ip.strip())
            ip_param = ip.strip()
        except ValueError:
            ip_param = None

    params: dict[str, Any] = {
        "actor": str(actor_user_id) if actor_user_id else None,
        "action": action,
        "target_user": str(target_user_id) if target_user_id else None,
        "email": (target_email or None),
        "target_type": target_type,
        "target_id": str(target_id) if target_id else None,
        "meta": json.dumps(scrubbed),
    }
    cols = (
        "actor_user_id, action, target_user_id, target_email, "
        "target_type, target_id, ip, meta"
    )
    vals = (
        "CAST(:actor AS uuid), :action, CAST(:target_user AS uuid), :email, "
        ":target_type, CAST(:target_id AS uuid), "
    )
    if ip_param is None:
        db.execute(
            text(
                f"""
                INSERT INTO public.admin_audit_log ({cols})
                VALUES ({vals} NULL, CAST(:meta AS jsonb))
                """
            ),
            params,
        )
    else:
        params["ip"] = ip_param
        db.execute(
            text(
                f"""
                INSERT INTO public.admin_audit_log ({cols})
                VALUES ({vals} CAST(:ip AS inet), CAST(:meta AS jsonb))
                """
            ),
            params,
        )
    _log.info(
        "admin_audit action=%s actor=%s target_type=%s target_id=%s",
        action,
        actor_user_id,
        target_type,
        target_id or target_user_id,
    )
