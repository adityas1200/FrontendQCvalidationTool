from __future__ import annotations

from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.auth.passwords import hash_password


def insert_user(
    database_url: str,
    *,
    email: str,
    password: str,
    role: str = "user",
    must_change_password: bool = False,
    is_active: bool = True,
):
    sa = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    uid = uuid4()
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.users
                  (id, email, password_hash, must_change_password, is_active)
                VALUES (:id, :email, :ph, :mcp, :active)
                """
            ),
            {
                "id": str(uid),
                "email": email.lower(),
                "ph": hash_password(password),
                "mcp": must_change_password,
                "active": is_active,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO public.user_roles (id, user_id, role)
                VALUES (gen_random_uuid(), :uid, CAST(:role AS public.app_role))
                """
            ),
            {"uid": str(uid), "role": role},
        )
    eng.dispose()
    return uid


def login(client, email: str, password: str):
    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"X-RTB-Request": "1"},
    )
