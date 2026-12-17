from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.dashboard.combo import distinct_latest_per_combo, scenario_overall_status
from rtb_backend.dashboard.service import NO_WORKSTREAM_ID, explain_test_results_access
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
FIXTURE = Path(__file__).parent / "fixtures" / "dashboard_parity.json"


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="dash@example.com"):
    insert_user(database_url, email=email, password="CorrectHorseBattery!", role="user")
    assert login(client, email, "CorrectHorseBattery!").status_code == 200


def _seed_dashboard(database_url: str) -> dict:
    """Seed workstreams/reports/scenarios/results for filter + empty/no-ws tests."""
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        # Allow reports without workstream for "(No workstream)" coverage (local only).
        conn.execute(text("ALTER TABLE public.reports ALTER COLUMN workstream_id DROP NOT NULL"))

        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS Alpha') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        r1 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Report One', 'https://example.invalid/1', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r1"] = str(r1)
        r_nows = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Orphan Report', 'https://example.invalid/o', NULL)
                RETURNING id
                """
            )
        ).scalar_one()
        ids["r_nows"] = str(r_nows)

        s_pass = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Pass Case', 'high', false)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s_fail = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Fail Case', 'medium', false)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s_pend = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Pending Case', 'low', false)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s_def = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Deferred Hidden', 'high', true)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s_nows = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'No WS Case', 'medium', false)
                RETURNING id
                """
            ),
            {"rid": str(r_nows)},
        ).scalar_one()
        ids.update(
            {
                "s_pass": str(s_pass),
                "s_fail": str(s_fail),
                "s_pend": str(s_pend),
                "s_def": str(s_def),
                "s_nows": str(s_nows),
            }
        )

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
        ids["run"] = str(run)

        for sid, status in ((s_pass, "pass"), (s_fail, "fail")):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status, expected, actual, created_at)
                    VALUES
                      (gen_random_uuid(), :run, :sid, :st, '{}'::jsonb, '{}'::jsonb, now())
                    """
                ),
                {"run": str(run), "sid": str(sid), "st": status},
            )
    eng.dispose()
    return ids


def test_auth_matrix(app_client, database_url):
    r = app_client.get("/api/v1/dashboard/summary")
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized"}

    insert_user(
        database_url,
        email="mcp-dash@example.com",
        password="CorrectHorseBattery!",
        must_change_password=True,
    )
    assert login(app_client, "mcp-dash@example.com", "CorrectHorseBattery!").status_code == 200
    r2 = app_client.get("/api/v1/dashboard/summary")
    assert r2.status_code == 403
    assert r2.json() == {"error": "password_change_required"}


def test_empty_db(app_client, database_url):
    _login(app_client, database_url, email="empty-dash@example.com")
    r = app_client.get("/api/v1/dashboard/summary")
    assert r.status_code == 200
    body = r.json()
    assert body["counts"] == {
        "scenarios": 0,
        "passed": 0,
        "failed": 0,
        "pending": 0,
        "ran": 0,
    }
    assert body["scenarios"] == []
    assert body["workstreams"] == []
    assert body["truncated"] is False


def test_seeded_filters_and_deferred(app_client, database_url):
    ids = _seed_dashboard(database_url)
    _login(app_client, database_url, email="seed-dash@example.com")

    all_ = app_client.get("/api/v1/dashboard/summary").json()
    titles = {s["title"] for s in all_["scenarios"]}
    assert "Deferred Hidden" not in titles
    assert "Pass Case" in titles
    assert "No WS Case" in titles
    assert any(s["workstream_name"] == "(No workstream)" for s in all_["scenarios"])
    assert all_["last_run_by_report"].get(ids["r1"]) == ids["run"]

    by_ws = app_client.get(
        f"/api/v1/dashboard/summary?workstream_id={ids['ws']}"
    ).json()
    assert all(str(s["workstream_id"]) == ids["ws"] for s in by_ws["scenarios"])

    by_nows = app_client.get(
        f"/api/v1/dashboard/summary?workstream_id={NO_WORKSTREAM_ID}"
    ).json()
    assert len(by_nows["scenarios"]) >= 1
    assert all(s["workstream_name"] == "(No workstream)" for s in by_nows["scenarios"])

    by_rep = app_client.get(
        f"/api/v1/dashboard/summary?report_id={ids['r1']}"
    ).json()
    assert all(str(s["report_id"]) == ids["r1"] for s in by_rep["scenarios"])

    by_crit = app_client.get("/api/v1/dashboard/summary?criticality=high").json()
    assert all(
        (s.get("latest_criticality") or s["criticality"]).lower() == "high"
        for s in by_crit["scenarios"]
    )

    by_q = app_client.get("/api/v1/dashboard/summary?q=Pass%20Case").json()
    assert any(s["title"] == "Pass Case" for s in by_q["scenarios"])
    # escaped wildcard should not match everything
    by_wild = app_client.get("/api/v1/dashboard/summary?q=%25").json()
    assert by_wild["counts"]["scenarios"] == 0


def test_parity_combo_logic():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    overall = {}
    for sid, results in data["results_by_scenario"].items():
        # newest first
        ordered = sorted(results, key=lambda r: (r["created_at"], r["id"]), reverse=True)
        latest = distinct_latest_per_combo(ordered).get(sid, ordered)
        # distinct_latest expects global newest-first list
        latest = distinct_latest_per_combo(ordered).get(sid, [])
        combos = data["combos_by_scenario"][sid]
        overall[sid] = scenario_overall_status(latest, combos)
    assert overall == data["expected_overall"]

    # rollup counts like dashboard
    statuses = list(overall.values())
    counts = {
        "scenarios": len(statuses),
        "passed": sum(1 for s in statuses if s == "pass"),
        "failed": sum(1 for s in statuses if s == "fail"),
        "pending": sum(1 for s in statuses if s == "pending"),
        "ran": sum(1 for s in statuses if s in ("pass", "fail")),
    }
    assert counts == data["expected_counts"]


def test_explain_note(database_url, capsys):
    ids = _seed_dashboard(database_url)
    eng = _sa(database_url)
    with eng.connect() as conn:
        plan = explain_test_results_access(
            conn, [ids["s_pass"], ids["s_fail"], ids["s_pend"]]
        )
    eng.dispose()
    assert "test_results" in plan.lower() or "Seq Scan" in plan or "Index" in plan
    # Printed for the implementation report (no indexes added).
    print("\n=== EXPLAIN test_results (seeded, no new indexes) ===\n" + plan)


def test_dashboard_uses_latest_covering_workstream_run(app_client, database_url):
    """Older report fails must not stick after a newer brand (workstream) suite."""
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'Kerendia Cover') RETURNING id"
            )
        ).scalar_one()
        report = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Screen A', 'https://example.invalid/a', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        scenarios = []
        for i in range(4):
            sid = conn.execute(
                text(
                    """
                    INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                    VALUES (gen_random_uuid(), :rid, :title, 'medium', false)
                    RETURNING id
                    """
                ),
                {"rid": str(report), "title": f"Case {i+1}"},
            ).scalar_one()
            scenarios.append(str(sid))

        old_run = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, started_at)
                VALUES (
                  gen_random_uuid(), 'report', :rid, 'completed',
                  now() - interval '2 days'
                )
                RETURNING id
                """
            ),
            {"rid": str(report)},
        ).scalar_one()
        # Historical: 1 pass / 3 fail — must NOT drive Dashboard after the brand run.
        for i, sid in enumerate(scenarios):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status, expected, actual, created_at)
                    VALUES
                      (gen_random_uuid(), :run, :sid, :st, '{}'::jsonb, '{}'::jsonb,
                       now() - interval '2 days')
                    """
                ),
                {
                    "run": str(old_run),
                    "sid": sid,
                    "st": "pass" if i == 0 else "fail",
                },
            )

        parent = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, started_at, summary)
                VALUES (
                  gen_random_uuid(), 'workstream', :ws, 'completed',
                  now() - interval '1 hour', '{}'::jsonb
                )
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        child = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, started_at, summary)
                VALUES (
                  gen_random_uuid(), 'report', :rid, 'completed',
                  now() - interval '1 hour',
                  CAST(:summary AS jsonb)
                )
                RETURNING id
                """
            ),
            {
                "rid": str(report),
                "summary": json.dumps({"parent_run_id": str(parent)}),
            },
        ).scalar_one()
        # Latest covering brand suite: 3 pass / 1 fail.
        for i, sid in enumerate(scenarios):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status, expected, actual, created_at)
                    VALUES
                      (gen_random_uuid(), :run, :sid, :st, '{}'::jsonb, '{}'::jsonb, now())
                    """
                ),
                {
                    "run": str(child),
                    "sid": sid,
                    "st": "fail" if i == 3 else "pass",
                },
            )
        ws_id = str(ws)
        report_id = str(report)
        child_id = str(child)
    eng.dispose()

    _login(app_client, database_url, email="cover-dash@example.com")
    body = app_client.get(f"/api/v1/dashboard/summary?workstream_id={ws_id}").json()
    assert body["counts"]["passed"] == 3
    assert body["counts"]["failed"] == 1
    assert body["counts"]["scenarios"] == 4
    ws_row = next(w for w in body["workstreams"] if str(w["id"]) == ws_id)
    assert ws_row["pass"] == 3
    assert ws_row["fail"] == 1
    # Screen click should open the child report run under the brand parent.
    assert body["last_run_by_report"].get(report_id) == child_id
