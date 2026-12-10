"""0000 baseline — empty stamp for existing RDS schema.

Revision ID: 0000_baseline
Revises:
Create Date: 2026-12-09
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0000_baseline"
down_revision = None
branch_labels = None
depends_on = None

_DIR = Path(__file__).resolve().parent


def _run_sql(name: str) -> None:
    sql = (_DIR / name).read_text(encoding="utf-8")
    # Multi-statement script; driver executes as one batch where supported.
    bind = op.get_bind()
    bind.exec_driver_sql(sql)


def upgrade() -> None:
    _run_sql("0000_baseline.sql")


def downgrade() -> None:
    _run_sql("0000_baseline_downgrade.sql")
