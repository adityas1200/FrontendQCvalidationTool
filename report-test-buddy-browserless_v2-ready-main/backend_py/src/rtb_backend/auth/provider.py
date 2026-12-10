from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.passwords import normalize_email, verify_dummy, verify_password
from rtb_backend.config import Settings
from rtb_backend.logging_audit import audit


@dataclass(frozen=True)
class AuthUser:
    id: UUID
    email: str
    roles: list[str]
    must_change_password: bool
    is_active: bool


class AuthProvider(Protocol):
    def authenticate_password(
        self,
        db: Session,
        *,
        email: str,
        password: str,
        ip: str | None,
        settings: Settings,
    ) -> AuthUser | None: ...

    def load_roles(self, db: Session, user_id: UUID) -> list[str]: ...


class PasswordAuthProvider:
    """Email/password auth against public.users + user_roles."""

    def load_roles(self, db: Session, user_id: UUID) -> list[str]:
        rows = db.execute(
            text("SELECT role::text FROM public.user_roles WHERE user_id = :uid ORDER BY role"),
            {"uid": str(user_id)},
        ).all()
        return [r[0] for r in rows]

    def authenticate_password(
        self,
        db: Session,
        *,
        email: str,
        password: str,
        ip: str | None,
        settings: Settings,
    ) -> AuthUser | None:
        from datetime import datetime, timedelta, timezone

        email_n = normalize_email(email)
        now = datetime.now(timezone.utc)
        row = db.execute(
            text(
                """
                SELECT id, email, password_hash, is_active, failed_attempts,
                       locked_until, must_change_password
                FROM public.users
                WHERE lower(email) = :email
                """
            ),
            {"email": email_n},
        ).mappings().first()

        if not row or not row["is_active"]:
            verify_dummy(password)
            audit("auth.login.failure", email=email_n, ip=ip, reason="unknown_or_inactive")
            return None

        locked_until = row["locked_until"]
        if locked_until is not None and locked_until > now:
            verify_dummy(password)
            audit("auth.login.failure", email=email_n, ip=ip, reason="locked")
            return None

        if not verify_password(password, row["password_hash"]):
            updated = db.execute(
                text(
                    """
                    UPDATE public.users
                    SET
                      failed_attempts = failed_attempts + 1,
                      locked_until = CASE
                        WHEN failed_attempts + 1 >= :max_fail
                        THEN :lock_until
                        ELSE locked_until
                      END,
                      updated_at = :now
                    WHERE id = :uid
                    RETURNING failed_attempts, locked_until
                    """
                ),
                {
                    "uid": str(row["id"]),
                    "max_fail": settings.login_max_failures,
                    "lock_until": now + timedelta(minutes=settings.login_lockout_minutes),
                    "now": now,
                },
            ).mappings().first()
            db.commit()
            if updated and updated["failed_attempts"] >= settings.login_max_failures:
                audit("auth.login.lockout", email=email_n, ip=ip)
            else:
                audit("auth.login.failure", email=email_n, ip=ip, reason="bad_password")
            return None

        db.execute(
            text(
                """
                UPDATE public.users
                SET failed_attempts = 0, locked_until = NULL, updated_at = :now
                WHERE id = :uid
                """
            ),
            {"uid": str(row["id"]), "now": now},
        )
        roles = self.load_roles(db, row["id"])
        db.commit()
        audit("auth.login.success", email=email_n, ip=ip)
        return AuthUser(
            id=row["id"],
            email=row["email"],
            roles=roles,
            must_change_password=bool(row["must_change_password"]),
            is_active=True,
        )


def get_auth_provider() -> AuthProvider:
    return PasswordAuthProvider()
