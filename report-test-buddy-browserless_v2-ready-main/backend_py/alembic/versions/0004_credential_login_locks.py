"""0004 credential_login_locks — short cold-login lease (not FOR UPDATE on profiles).

Revision ID: 0004_credential_login_locks
Revises: 0003_worker_jobs
Create Date: 2026-12-10
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0004_credential_login_locks"
down_revision = "0003_worker_jobs"
branch_labels = None
depends_on = None

_DIR = Path(__file__).resolve().parent


def _run_sql(name: str) -> None:
    sql = (_DIR / name).read_text(encoding="utf-8")
    bind = op.get_bind()
    bind.exec_driver_sql(sql)


def upgrade() -> None:
    _run_sql("0004_credential_login_locks.sql")


def downgrade() -> None:
    _run_sql("0004_credential_login_locks_downgrade.sql")
