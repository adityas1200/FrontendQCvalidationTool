"""Recreate a local demo admin on DATABASE_URL (localhost :55432 / rtb only).

Prompts for the password via getpass — never pass passwords on the CLI or log them.
Refuses non-local hosts and port 5433 (RDS tunnel).
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from sqlalchemy import create_engine, text

BACKEND_PY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_PY / "src"))
sys.path.insert(0, str(BACKEND_PY / "tests"))

from conftest import assert_safe_test_database_url  # noqa: E402
from rtb_backend.auth.passwords import hash_password, validate_password_policy  # noqa: E402


def main() -> None:
    email = (sys.argv[1] if len(sys.argv) > 1 else "").strip().lower()
    if not email:
        print("Usage: recreate_local_admin.py <email>", file=sys.stderr)
        sys.exit(2)

    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        print("DATABASE_URL is required", file=sys.stderr)
        sys.exit(2)
    assert_safe_test_database_url(url)
    parsed = urlparse(url)
    db = (parsed.path or "/").lstrip("/")
    if db != "rtb":
        print(
            f"Refusing: recreate demo admin only on database 'rtb', got {db!r}",
            file=sys.stderr,
        )
        sys.exit(2)

    password = getpass.getpass(f"Password for {email}: ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        print("Passwords do not match", file=sys.stderr)
        sys.exit(1)
    try:
        validate_password_policy(password)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)

    sa = url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    ph = hash_password(password)
    # Drop password from locals ASAP after hashing
    del password
    del confirm

    with eng.begin() as conn:
        existing = conn.execute(
            text("SELECT id FROM public.users WHERE lower(email) = :e"),
            {"e": email},
        ).scalar_one_or_none()
        if existing:
            uid = str(existing)
            conn.execute(
                text(
                    """
                    UPDATE public.users
                    SET password_hash = :ph,
                        must_change_password = false,
                        is_active = true,
                        failed_attempts = 0,
                        locked_until = NULL
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"ph": ph, "id": uid},
            )
            conn.execute(
                text("DELETE FROM public.user_roles WHERE user_id = CAST(:id AS uuid)"),
                {"id": uid},
            )
        else:
            uid = str(uuid4())
            conn.execute(
                text(
                    """
                    INSERT INTO public.users
                      (id, email, password_hash, must_change_password, is_active)
                    VALUES (CAST(:id AS uuid), :email, :ph, false, true)
                    """
                ),
                {"id": uid, "email": email, "ph": ph},
            )
        conn.execute(
            text(
                """
                INSERT INTO public.user_roles (id, user_id, role)
                VALUES (gen_random_uuid(), CAST(:uid AS uuid), CAST('admin' AS public.app_role))
                """
            ),
            {"uid": uid},
        )
    eng.dispose()
    print(f"Admin ready: {email} (password not printed).")


if __name__ == "__main__":
    main()
