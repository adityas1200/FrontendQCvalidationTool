"""0002 admin audit log for user-management actions.

Revision ID: 0002_admin_audit_log
Revises: 0001_auth_sessions
Create Date: 2026-12-09
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0002_admin_audit_log"
down_revision = "0001_auth_sessions"
branch_labels = None
depends_on = None

_DIR = Path(__file__).resolve().parent


def _run_sql(name: str) -> None:
    sql = (_DIR / name).read_text(encoding="utf-8")
    bind = op.get_bind()
    bind.exec_driver_sql(sql)


def upgrade() -> None:
    _run_sql("0002_admin_audit_log.sql")


def downgrade() -> None:
    _run_sql("0002_admin_audit_log_downgrade.sql")
