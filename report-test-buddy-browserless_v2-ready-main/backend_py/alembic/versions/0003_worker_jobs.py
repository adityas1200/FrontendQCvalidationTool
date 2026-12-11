"""0003 worker_jobs durable queue + heartbeat lease.

Revision ID: 0003_worker_jobs
Revises: 0002_admin_audit_log
Create Date: 2026-12-10
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0003_worker_jobs"
down_revision = "0002_admin_audit_log"
branch_labels = None
depends_on = None

_DIR = Path(__file__).resolve().parent


def _run_sql(name: str) -> None:
    sql = (_DIR / name).read_text(encoding="utf-8")
    bind = op.get_bind()
    bind.exec_driver_sql(sql)


def upgrade() -> None:
    _run_sql("0003_worker_jobs.sql")


def downgrade() -> None:
    _run_sql("0003_worker_jobs_downgrade.sql")
