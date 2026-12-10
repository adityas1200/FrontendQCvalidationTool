"""Seed dashboard POC data on local postgres:18 only.

Refuses DATABASE_URL that is not localhost/127.0.0.1 or that uses port 5433
(RDS tunnel). Never run against AWS/RDS.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import create_engine, text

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
    print(f"Seeding dashboard POC at {parsed.hostname}:{parsed.port or 5432} …")

    sa = url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    with eng.begin() as conn:
        # Local-only: allow orphan reports for "(No workstream)" demos.
        conn.execute(text("ALTER TABLE public.reports ALTER COLUMN workstream_id DROP NOT NULL"))

        ws = conn.execute(
            text(
                """
                INSERT INTO public.workstreams (id, name)
                VALUES (gen_random_uuid(), 'Dashboard POC WS')
                RETURNING id
                """
            )
        ).scalar_one()
        r1 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Dashboard POC Report', 'https://example.invalid/dash', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        r_orphan = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Orphan Report', 'https://example.invalid/orphan', NULL)
                RETURNING id
                """
            )
        ).scalar_one()

        scenarios = []
        for title, crit, deferred, rid in (
            ("POC Pass", "high", False, r1),
            ("POC Fail", "medium", False, r1),
            ("POC Pending", "low", False, r1),
            ("POC Deferred", "high", True, r1),
            ("POC No Workstream", "medium", False, r_orphan),
            ("POC Multi Combo", "medium", False, r1),
        ):
            sid = conn.execute(
                text(
                    """
                    INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                    VALUES (gen_random_uuid(), :rid, :title, :crit, :def)
                    RETURNING id
                    """
                ),
                {
                    "rid": str(rid),
                    "title": title,
                    "crit": crit,
                    "def": deferred,
                },
            ).scalar_one()
            scenarios.append((str(sid), title))

        multi_id = next(s for s, t in scenarios if t == "POC Multi Combo")
        c1 = conn.execute(
            text(
                """
                INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
                VALUES (gen_random_uuid(), :sid, 'Combo A', '{}'::jsonb)
                RETURNING id
                """
            ),
            {"sid": multi_id},
        ).scalar_one()
        c2 = conn.execute(
            text(
                """
                INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
                VALUES (gen_random_uuid(), :sid, 'Combo B', '{}'::jsonb)
                RETURNING id
                """
            ),
            {"sid": multi_id},
        ).scalar_one()

        run = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, started_at)
                VALUES (gen_random_uuid(), 'report', :rid, 'completed', now())
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()

        by_title = {t: s for s, t in scenarios}
        for title, status, actual in (
            ("POC Pass", "pass", {}),
            ("POC Fail", "fail", {}),
            (
                "POC Multi Combo",
                "pass",
                {"combo_id": str(c1)},
            ),
            (
                "POC Multi Combo",
                "fail",
                {"combo_id": str(c2)},
            ),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status, expected, actual, created_at)
                    VALUES
                      (gen_random_uuid(), :run, :sid, :st, '{}'::jsonb, CAST(:actual AS jsonb), now())
                    """
                ),
                {
                    "run": str(run),
                    "sid": by_title[title],
                    "st": status,
                    "actual": json_dumps(actual),
                },
            )

        # Screens Part 3a extras: prerun + schedule on Dashboard POC Report
        conn.execute(
            text(
                """
                INSERT INTO public.prerun_scripts (id, report_id, name, playwright_code, steps)
                VALUES (
                  gen_random_uuid(), :rid, 'POC prerun',
                  '// seeded prerun\nawait page.goto("/");',
                  '[]'::jsonb
                )
                """
            ),
            {"rid": str(r1)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.schedules
                  (id, scope_type, scope_id, cron, enabled, timezone, comparator)
                VALUES
                  (gen_random_uuid(), 'report', :rid, '0 7 * * *', true, 'UTC', 'eq')
                """
            ),
            {"rid": str(r1)},
        )

    eng.dispose()
    print(
        "Seeded workstream, reports (incl. no-ws), 6 scenarios "
        "(1 deferred), filter matrix, test_results, 1 report run, "
        "prerun + schedule (Screens 3a)"
    )


def json_dumps(obj: dict) -> str:
    import json

    return json.dumps(obj)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
