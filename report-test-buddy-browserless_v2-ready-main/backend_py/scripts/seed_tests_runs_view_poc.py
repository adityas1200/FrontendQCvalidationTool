"""Seed Tests execution status + Runs VIEW POC data on local postgres:18 only.

Refuses DATABASE_URL that is not localhost/127.0.0.1 or that uses port 5433
(RDS tunnel). Never run against AWS/RDS.
"""

from __future__ import annotations

import json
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
    print(f"Seeding tests/runs VIEW POC at {parsed.hostname}:{parsed.port or 5432} …")

    sa = url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                """
                INSERT INTO public.workstreams (id, name)
                VALUES (gen_random_uuid(), 'Tests/Runs VIEW POC WS')
                RETURNING id
                """
            )
        ).scalar_one()
        report = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (
                  gen_random_uuid(), 'Tests/Runs VIEW POC Report',
                  'https://example.invalid/view-poc', :ws
                )
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()

        scenarios = {}
        for title, crit, deferred in (
            ("VIEW Pass Case", "high", False),
            ("VIEW Fail Case", "medium", False),
            ("VIEW Pending Case", "low", False),
            ("VIEW Deferred Case", "high", True),
        ):
            sid = conn.execute(
                text(
                    """
                    INSERT INTO public.scenarios
                      (id, report_id, title, criticality, deferred, type)
                    VALUES
                      (gen_random_uuid(), :rid, :title, :crit, :def, 'kpi')
                    RETURNING id
                    """
                ),
                {
                    "rid": str(report),
                    "title": title,
                    "crit": crit,
                    "def": deferred,
                },
            ).scalar_one()
            scenarios[title] = str(sid)
            # No filter-matrix rows for simple seed cases (overall = result status).

        run_completed = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, status, trigger_source,
                   started_at, finished_at, summary)
                VALUES (
                  gen_random_uuid(), 'report', :rid, 'completed', 'seed',
                  now() - interval '1 hour', now() - interval '30 minutes',
                  CAST(:sum AS jsonb)
                )
                RETURNING id
                """
            ),
            {
                "rid": str(report),
                "sum": json.dumps({"pass": 1, "fail": 1, "pending": 0, "total": 2}),
            },
        ).scalar_one()

        run_running = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, status, trigger_source, started_at)
                VALUES (
                  gen_random_uuid(), 'report', :rid, 'running', 'seed', now()
                )
                RETURNING id
                """
            ),
            {"rid": str(report)},
        ).scalar_one()

        for status_name, title, shot in (
            (
                "pass",
                "VIEW Pass Case",
                "/screenshot/view-poc-pass.png",
            ),
            (
                "fail",
                "VIEW Fail Case",
                "https://example.supabase.co/storage/v1/object/sign/demo/x?token=seed",
            ),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status, criticality,
                       expected, actual, diff, analysis, screenshot_url, created_at)
                    VALUES (
                      gen_random_uuid(), :run, :sid, :st, 'medium',
                      CAST(:exp AS jsonb), CAST(:act AS jsonb), CAST(:diff AS jsonb),
                      :analysis, :shot, now()
                    )
                    """
                ),
                {
                    "run": str(run_completed),
                    "sid": scenarios[title],
                    "st": status_name,
                    "exp": json.dumps({"Revenue": 100}),
                    "act": json.dumps({"Revenue": 100 if status_name == "pass" else 50}),
                    "diff": json.dumps(
                        {} if status_name == "pass" else {"Revenue": "expected 100 got 50"}
                    ),
                    "analysis": (
                        None
                        if status_name == "pass"
                        else "VIEW POC seeded RCA: revenue mismatch"
                    ),
                    "shot": shot,
                },
            )

        # Scenario-scoped cancelled + failed runs for list variety
        conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, status, trigger_source,
                   started_at, finished_at, summary)
                VALUES
                  (gen_random_uuid(), 'scenario', :sid, 'cancelled', 'seed',
                   now() - interval '2 hours', now() - interval '2 hours',
                   CAST(:sum1 AS jsonb)),
                  (gen_random_uuid(), 'scenario', :sid2, 'failed', 'seed',
                   now() - interval '3 hours', now() - interval '3 hours',
                   CAST(:sum2 AS jsonb))
                """
            ),
            {
                "sid": scenarios["VIEW Pass Case"],
                "sid2": scenarios["VIEW Fail Case"],
                "sum1": json.dumps({"cancelled": True, "in_progress": False}),
                "sum2": json.dumps({"error": "seeded failure"}),
            },
        )

    eng.dispose()
    print("Seeded workstream, report, scenarios, runs, results (local only).")
    print(f"  workstream={ws} report={report}")
    print(f"  completed_run={run_completed} running_run={run_running}")


if __name__ == "__main__":
    main()
