from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.config import Settings


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)  # 256-bit


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def _normalize_ip(ip: str | None) -> str | None:
    """Return value suitable for PostgreSQL inet, or None if not a real IP."""
    if not ip:
        return None
    candidate = ip.strip()
    # TestClient uses host "testclient"; reject non-IP hostnames.
    import ipaddress

    try:
        ipaddress.ip_address(candidate)
        return candidate
    except ValueError:
        return None


def create_session(
    db: Session,
    *,
    user_id: UUID,
    settings: Settings,
    ip: str | None,
    user_agent: str | None,
) -> str:
    token = generate_session_token()
    now = _utcnow()
    idle = now + timedelta(hours=settings.session_idle_hours)
    absolute = now + timedelta(hours=settings.session_absolute_hours)
    ip_norm = _normalize_ip(ip)
    params = {
        "user_id": str(user_id),
        "token_hash": hash_token(token),
        "now": now,
        "expires_at": idle,
        "absolute_expires_at": absolute,
        "user_agent": (user_agent or "")[:512] or None,
    }
    if ip_norm is None:
        db.execute(
            text(
                """
                INSERT INTO public.sessions (
                  user_id, token_hash, created_at, last_seen_at,
                  expires_at, absolute_expires_at, ip, user_agent
                ) VALUES (
                  :user_id, :token_hash, :now, :now,
                  :expires_at, :absolute_expires_at, NULL, :user_agent
                )
                """
            ),
            params,
        )
    else:
        params["ip"] = ip_norm
        db.execute(
            text(
                """
                INSERT INTO public.sessions (
                  user_id, token_hash, created_at, last_seen_at,
                  expires_at, absolute_expires_at, ip, user_agent
                ) VALUES (
                  :user_id, :token_hash, :now, :now,
                  :expires_at, :absolute_expires_at, CAST(:ip AS inet), :user_agent
                )
                """
            ),
            params,
        )
    return token


def delete_session_by_token(db: Session, token: str) -> None:
    db.execute(
        text("DELETE FROM public.sessions WHERE token_hash = :h"),
        {"h": hash_token(token)},
    )


def delete_all_sessions_for_user(db: Session, user_id: UUID, *, except_token: str | None = None) -> None:
    if except_token:
        db.execute(
            text(
                """
                DELETE FROM public.sessions
                WHERE user_id = :uid AND token_hash <> :h
                """
            ),
            {"uid": str(user_id), "h": hash_token(except_token)},
        )
    else:
        db.execute(
            text("DELETE FROM public.sessions WHERE user_id = :uid"),
            {"uid": str(user_id)},
        )


def touch_and_load_session(
    db: Session,
    token: str,
    *,
    settings: Settings,
) -> dict[str, Any] | None:
    """Validate session, slide idle expiry, return user+session row or None."""
    now = _utcnow()
    th = hash_token(token)
    row = db.execute(
        text(
            """
            SELECT
              s.id AS session_id,
              s.user_id,
              s.expires_at,
              s.absolute_expires_at,
              u.email,
              u.is_active,
              u.must_change_password,
              u.locked_until
            FROM public.sessions s
            JOIN public.users u ON u.id = s.user_id
            WHERE s.token_hash = :h
            """
        ),
        {"h": th},
    ).mappings().first()
    if not row:
        return None
    if row["expires_at"] <= now or row["absolute_expires_at"] <= now:
        db.execute(text("DELETE FROM public.sessions WHERE token_hash = :h"), {"h": th})
        return None
    if not row["is_active"]:
        delete_all_sessions_for_user(db, row["user_id"])
        return None
    new_idle = now + timedelta(hours=settings.session_idle_hours)
    # Cap idle at absolute
    if new_idle > row["absolute_expires_at"]:
        new_idle = row["absolute_expires_at"]
    db.execute(
        text(
            """
            UPDATE public.sessions
            SET last_seen_at = :now, expires_at = :expires_at
            WHERE token_hash = :h
            """
        ),
        {"now": now, "expires_at": new_idle, "h": th},
    )
    roles = [
        r[0]
        for r in db.execute(
            text("SELECT role::text FROM public.user_roles WHERE user_id = :uid"),
            {"uid": str(row["user_id"])},
        ).all()
    ]
    return {
        "session_id": row["session_id"],
        "user_id": row["user_id"],
        "email": row["email"],
        "must_change_password": bool(row["must_change_password"]),
        "roles": roles,
        "token": token,
    }


def cleanup_expired_sessions(db: Session) -> int:
    now = _utcnow()
    result = db.execute(
        text(
            """
            DELETE FROM public.sessions
            WHERE expires_at < :now OR absolute_expires_at < :now
            """
        ),
        {"now": now},
    )
    return int(result.rowcount or 0)
