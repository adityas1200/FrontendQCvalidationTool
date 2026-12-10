"""Seed 2 reports + 3 sql_templates for local POC only.

Refuses any DATABASE_URL that is not the local test Postgres (localhost/127.0.0.1,
port != 5433). Never run against the RDS SSM tunnel or AWS.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import create_engine, text

# Allow importing test URL guard
BACKEND_PY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_PY / "tests"))
from conftest import assert_safe_test_database_url  # noqa: E402


def main() -> None:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        print("DATABASE_URL is required", file=sys.stderr)
        sys.exit(2)
    assert_safe_test_database_url(url)
    parsed = urlparse(url)
    # Extra: require the known local test container name convention via port default 55432
    # or any localhost non-5433 — already enforced above.
    print(f"Seeding local DB at {parsed.hostname}:{parsed.port or 5432} …")

    sa = url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                """
                INSERT INTO public.workstreams (id, name)
                VALUES (gen_random_uuid(), 'POC Workstream')
                RETURNING id
                """
            )
        ).scalar_one()
        r1 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'POC Report Alpha', 'https://example.invalid/a', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        r2 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'POC Report Beta', 'https://example.invalid/b', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO public.sql_templates (name, sql_text, scope, report_id)
                VALUES
                  ('poc_global_kpi', 'SELECT 1 AS n', 'project', NULL),
                  ('poc_alpha_kpi', 'SELECT 2 AS n', 'report', :r1),
                  ('poc_beta_kpi', 'SELECT 3 AS n', 'report', :r2)
                """
            ),
            {"r1": str(r1), "r2": str(r2)},
        )
    eng.dispose()
    print("Seeded 1 workstream, 2 reports, 3 sql_templates")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
