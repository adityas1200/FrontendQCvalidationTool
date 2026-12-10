from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.auth.passwords import hash_password, normalize_email, validate_password_policy
from rtb_backend.auth.sessions import delete_all_sessions_for_user
from rtb_backend.errors import ApiError

# Tables that reference a user and are removed with the user (CASCADE / owned).
OWNED_REF_TABLES = (
    ("public.sessions", "user_id"),
    ("public.user_roles", "user_id"),
)

# Tables that may block delete if rows exist (no CASCADE or business ownership).
BLOCKING_REF_TABLES = (
    ("public.script_agent_conversations", "user_id"),
)


def _admin_count(db: Session) -> int:
    return int(
        db.execute(
            text("SELECT count(*) FROM public.user_roles WHERE role = 'admin'")
        ).scalar_one()
    )


def _active_admin_count(db: Session) -> int:
    return int(
        db.execute(
            text(
                """
                SELECT count(*)
                FROM public.user_roles ur
                JOIN public.users u ON u.id = ur.user_id
                WHERE ur.role = 'admin' AND u.is_active = true
                """
            )
        ).scalar_one()
    )


def _roles_for(db: Session, user_id: UUID | str) -> list[str]:
    return [
        r[0]
        for r in db.execute(
            text("SELECT role::text FROM public.user_roles WHERE user_id = :uid ORDER BY role"),
            {"uid": str(user_id)},
        ).all()
    ]


def _table_exists(db: Session, qualified: str) -> bool:
    schema, _, name = qualified.partition(".")
    if not name:
        schema, name = "public", schema
    row = db.execute(
        text(
            """
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = :s AND table_name = :n
            """
        ),
        {"s": schema, "n": name},
    ).first()
    return bool(row)


def _count_ref(db: Session, table: str, column: str, user_id: str) -> int:
    if not _table_exists(db, table):
        return 0
    # table/column from allowlists only
    return int(
        db.execute(
            text(f"SELECT count(*)::int FROM {table} WHERE {column} = CAST(:uid AS uuid)"),
            {"uid": user_id},
        ).scalar_one()
    )


def list_users(db: Session) -> list[dict]:
    rows = db.execute(
        text(
            """
            SELECT
              u.id,
              u.email,
              u.is_active,
              u.must_change_password,
              coalesce(
                (
                  SELECT array_agg(ur.role::text ORDER BY ur.role)
                  FROM public.user_roles ur
                  WHERE ur.user_id = u.id
                ),
                ARRAY[]::text[]
              ) AS roles
            FROM public.users u
            ORDER BY u.email
            """
        )
    ).mappings().all()
    return [
        {
            "id": r["id"],
            "email": r["email"],
            "is_active": r["is_active"],
            "must_change_password": r["must_change_password"],
            "roles": list(r["roles"] or []),
        }
        for r in rows
    ]


def create_user(
    db: Session,
    *,
    email: str,
    temporary_password: str,
    role: str = "user",
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict:
    email_n = normalize_email(email)
    if role not in ("admin", "user"):
        raise ApiError(400, "invalid_input")
    try:
        validate_password_policy(temporary_password)
    except ValueError as e:
        raise ApiError(400, "invalid_password") from e
    existing = db.execute(
        text("SELECT 1 FROM public.users WHERE lower(email) = :e"),
        {"e": email_n},
    ).first()
    if existing:
        raise ApiError(409, "email_exists")
    uid = uuid4()
    pw_hash = hash_password(temporary_password)
    del temporary_password  # avoid lingering in locals for audit mistakes
    db.execute(
        text(
            """
            INSERT INTO public.users (id, email, password_hash, must_change_password, is_active)
            VALUES (:id, :email, :ph, true, true)
            """
        ),
        {"id": str(uid), "email": email_n, "ph": pw_hash},
    )
    db.execute(
        text(
            """
            INSERT INTO public.user_roles (id, user_id, role)
            VALUES (gen_random_uuid(), :uid, CAST(:role AS public.app_role))
            """
        ),
        {"uid": str(uid), "role": role},
    )
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="user.create",
        target_user_id=uid,
        target_email=email_n,
        target_type="user",
        target_id=uid,
        ip=ip,
        meta={"role": role},
    )
    return {
        "id": uid,
        "email": email_n,
        "roles": [role],
        "is_active": True,
        "must_change_password": True,
    }


def patch_user(
    db: Session,
    user_id: UUID,
    *,
    actor_user_id: UUID,
    email: str | None,
    role: str | None,
    is_active: bool | None,
    temporary_password: str | None,
    ip: str | None = None,
) -> dict:
    row = db.execute(
        text(
            """
            SELECT id, email, is_active, must_change_password
            FROM public.users WHERE id = :id
            """
        ),
        {"id": str(user_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")

    roles = _roles_for(db, user_id)
    is_admin = "admin" in roles
    self_target = str(user_id) == str(actor_user_id)
    audit_meta: dict[str, Any] = {}

    if role is not None:
        if role not in ("admin", "user"):
            raise ApiError(400, "invalid_input")
        if self_target and is_admin and role != "admin":
            raise ApiError(403, "cannot_modify_self")
        if is_admin and role != "admin" and _active_admin_count(db) <= 1:
            raise ApiError(403, "cannot_demote_last_admin")
        db.execute(text("DELETE FROM public.user_roles WHERE user_id = :uid"), {"uid": str(user_id)})
        db.execute(
            text(
                """
                INSERT INTO public.user_roles (id, user_id, role)
                VALUES (gen_random_uuid(), :uid, CAST(:role AS public.app_role))
                """
            ),
            {"uid": str(user_id), "role": role},
        )
        roles = [role]
        audit_meta["role"] = role
        # Role change takes effect immediately for other sessions.
        delete_all_sessions_for_user(db, user_id)

    if is_active is False:
        if self_target:
            raise ApiError(403, "cannot_modify_self")
        if is_admin and _active_admin_count(db) <= 1:
            raise ApiError(403, "cannot_deactivate_last_admin")

    if email is not None:
        email_n = normalize_email(email)
        clash = db.execute(
            text("SELECT 1 FROM public.users WHERE lower(email) = :e AND id <> :id"),
            {"e": email_n, "id": str(user_id)},
        ).first()
        if clash:
            raise ApiError(409, "email_exists")
        db.execute(
            text("UPDATE public.users SET email = :e, updated_at = now() WHERE id = :id"),
            {"e": email_n, "id": str(user_id)},
        )
        audit_meta["email"] = email_n
    else:
        email_n = row["email"]

    if is_active is not None:
        db.execute(
            text("UPDATE public.users SET is_active = :a, updated_at = now() WHERE id = :id"),
            {"a": is_active, "id": str(user_id)},
        )
        audit_meta["is_active"] = is_active
        if is_active is False:
            delete_all_sessions_for_user(db, user_id)

    must_change = bool(row["must_change_password"])
    if temporary_password is not None:
        try:
            validate_password_policy(temporary_password)
        except ValueError as e:
            raise ApiError(400, "invalid_password") from e
        db.execute(
            text(
                """
                UPDATE public.users
                SET password_hash = :ph, must_change_password = true,
                    failed_attempts = 0, locked_until = NULL, updated_at = now()
                WHERE id = :id
                """
            ),
            {"ph": hash_password(temporary_password), "id": str(user_id)},
        )
        del temporary_password
        delete_all_sessions_for_user(db, user_id)
        must_change = True
        audit_meta["password_reset"] = True

    active = row["is_active"] if is_active is None else is_active
    action = "user.patch"
    if audit_meta.get("password_reset"):
        action = "user.reset_password"
    elif "is_active" in audit_meta and len(audit_meta) == 1:
        action = "user.deactivate" if not active else "user.activate"
    elif "role" in audit_meta and len(audit_meta) == 1:
        action = "user.set_role"

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action=action,
        target_user_id=user_id,
        target_email=email_n,
        target_type="user",
        target_id=user_id,
        ip=ip,
        meta=audit_meta,
    )
    return {
        "id": user_id,
        "email": email_n,
        "roles": roles,
        "is_active": active,
        "must_change_password": must_change,
    }


def delete_preview(db: Session, user_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text("SELECT id, email FROM public.users WHERE id = :id"),
        {"id": str(user_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    uid = str(user_id)
    sessions = _count_ref(db, "public.sessions", "user_id", uid)
    roles = _roles_for(db, user_id)
    blocking = []
    for table, col in BLOCKING_REF_TABLES:
        n = _count_ref(db, table, col, uid)
        if n:
            blocking.append({"table": table.split(".")[-1], "count": n})
    return {
        "user_id": uid,
        "email": row["email"],
        "sessions": sessions,
        "roles": roles,
        "blocking": blocking,
        "can_delete": len(blocking) == 0,
    }


def delete_user(
    db: Session,
    user_id: UUID,
    *,
    actor_user_id: UUID,
    ip: str | None = None,
) -> None:
    if str(user_id) == str(actor_user_id):
        raise ApiError(403, "cannot_modify_self")

    row = db.execute(
        text("SELECT id, email, is_active FROM public.users WHERE id = :id"),
        {"id": str(user_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")

    roles = _roles_for(db, user_id)
    if "admin" in roles and row["is_active"] and _active_admin_count(db) <= 1:
        raise ApiError(403, "cannot_delete_last_admin")
    if "admin" in roles and _admin_count(db) <= 1:
        raise ApiError(403, "cannot_delete_last_admin")

    preview = delete_preview(db, user_id)
    if not preview["can_delete"]:
        raise ApiError(409, "in_use", extra={"blocking": preview["blocking"]})

    # One transaction: roles + sessions + user (CASCADE also covers owned FKs).
    uid = str(user_id)
    db.execute(text("DELETE FROM public.user_roles WHERE user_id = CAST(:uid AS uuid)"), {"uid": uid})
    db.execute(text("DELETE FROM public.sessions WHERE user_id = CAST(:uid AS uuid)"), {"uid": uid})
    result = db.execute(
        text("DELETE FROM public.users WHERE id = CAST(:uid AS uuid)"),
        {"uid": uid},
    )
    if result.rowcount == 0:
        raise ApiError(404, "not_found")

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="user.delete",
        target_user_id=user_id,
        target_email=row["email"],
        target_type="user",
        target_id=user_id,
        ip=ip,
        meta={"sessions_removed": preview["sessions"], "roles": preview["roles"]},
    )
