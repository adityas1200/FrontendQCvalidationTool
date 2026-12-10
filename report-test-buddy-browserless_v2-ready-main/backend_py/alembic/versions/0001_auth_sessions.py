"""0001 auth sessions — users lockout columns + sessions table.

Revision ID: 0001_auth_sessions
Revises: 0000_baseline
Create Date: 2026-12-09
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0001_auth_sessions"
down_revision = "0000_baseline"
branch_labels = None
depends_on = None

_DIR = Path(__file__).resolve().parent


def _run_sql(name: str) -> None:
    sql = (_DIR / name).read_text(encoding="utf-8")
    bind = op.get_bind()
    bind.exec_driver_sql(sql)


def upgrade() -> None:
    _run_sql("0001_auth_sessions.sql")


def downgrade() -> None:
    _run_sql("0001_auth_sessions_downgrade.sql")
