from __future__ import annotations

import argparse
import getpass
import os
import sys
from uuid import uuid4

from sqlalchemy import text

from rtb_backend.auth.passwords import hash_password, normalize_email, validate_password_policy
from rtb_backend.config import get_settings
from rtb_backend.db import init_engine, session_scope


def _load_bootstrap_creds(email_arg: str | None = None) -> tuple[str, str]:
    settings = get_settings()
    email = (
        (email_arg or "").strip()
        or (settings.bootstrap_admin_email or os.environ.get("RTB_BOOTSTRAP_ADMIN_EMAIL") or "")
    ).strip()
    password = (
        settings.bootstrap_admin_password or os.environ.get("RTB_BOOTSTRAP_ADMIN_PASSWORD") or ""
    )
    secret_id = (os.environ.get("RTB_BOOTSTRAP_SECRET_ID") or "").strip()
    if secret_id and (not email or not password):
        try:
            import json

            import boto3  # type: ignore

            client = boto3.client("secretsmanager")
            raw = client.get_secret_value(SecretId=secret_id)["SecretString"]
            data = json.loads(raw)
            email = email or str(data.get("email") or data.get("RTB_BOOTSTRAP_ADMIN_EMAIL") or "")
            password = password or str(
                data.get("password") or data.get("RTB_BOOTSTRAP_ADMIN_PASSWORD") or ""
            )
        except Exception as e:
            print(f"Failed to read bootstrap secret: {e}", file=sys.stderr)
            sys.exit(2)

    if not email:
        print(
            "Pass --email or set RTB_BOOTSTRAP_ADMIN_EMAIL (or RTB_BOOTSTRAP_SECRET_ID)",
            file=sys.stderr,
        )
        sys.exit(2)

    if not password:
        try:
            password = getpass.getpass(f"Password for {email}: ")
        except (EOFError, KeyboardInterrupt):
            print("\nAborted", file=sys.stderr)
            sys.exit(2)
        if not password:
            print("Password is required", file=sys.stderr)
            sys.exit(2)

    return email, password


def create_admin(email_arg: str | None = None) -> None:
    settings = get_settings()
    init_engine(settings)
    email_raw, password = _load_bootstrap_creds(email_arg)
    email = normalize_email(email_raw)
    try:
        validate_password_policy(password)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)

    db = session_scope()
    try:
        admins = db.execute(
            text("SELECT count(*) FROM public.user_roles WHERE role = 'admin'")
        ).scalar_one()
        if int(admins) > 0:
            print("Refusing: an admin already exists", file=sys.stderr)
            sys.exit(1)
        uid = uuid4()
        db.execute(
            text(
                """
                INSERT INTO public.users (id, email, password_hash, must_change_password, is_active)
                VALUES (:id, :email, :ph, false, true)
                """
            ),
            {"id": str(uid), "email": email, "ph": hash_password(password)},
        )
        db.execute(
            text(
                """
                INSERT INTO public.user_roles (id, user_id, role)
                VALUES (gen_random_uuid(), :uid, CAST('admin' AS public.app_role))
                """
            ),
            {"uid": str(uid)},
        )
        db.commit()
        print(f"Created admin {email} id={uid}")
    finally:
        db.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="rtb_backend")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create-admin", help="Bootstrap first admin (refuses if admin exists)")
    p.add_argument("--email", help="Admin email (password prompted if not in env)")
    args = parser.parse_args(argv)
    if args.cmd == "create-admin":
        create_admin(email_arg=args.email)
