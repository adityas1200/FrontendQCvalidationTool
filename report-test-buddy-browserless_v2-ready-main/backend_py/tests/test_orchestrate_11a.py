"""#11a orchestrate — O1 start, locks/409, expand, child enqueue stubs, O2/O3 gate."""

from __future__ import annotations

import json
import os
from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.jobs.service import (
    browserless_slots_for_payload,
    claim_next_job,
    enqueue_job,
)
from rtb_backend.jobs.worker import run_worker_once
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed_tree(database_url: str, *, reports: int = 2, scenarios_per_report: int = 2) -> dict:
    eng = _sa(database_url)
    ws = uuid4()
    report_ids = []
    scenario_ids = []
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'WS-Orch')"),
            {"id": str(ws)},
        )
        for i in range(reports):
            rid = uuid4()
            report_ids.append(rid)
            conn.execute(
                text(
                    """
                    INSERT INTO public.reports (id, name, url, workstream_id)
                    VALUES (:id, :n, 'https://example.invalid', :ws)
                    """
                ),
                {"id": str(rid), "n": f"R{i}", "ws": str(ws)},
            )
            for j in range(scenarios_per_report):
                sid = uuid4()
                scenario_ids.append(sid)
                conn.execute(
                    text(
                        """
                        INSERT INTO public.scenarios (id, title, report_id, type, status)
                        VALUES (:id, :t, :rid, 'warehouse_match', 'active')
                        """
                    ),
                    {"id": str(sid), "t": f"S{i}-{j}", "rid": str(rid)},
                )
    eng.dispose()
    return {
        "ws": str(ws),
        "reports": [str(r) for r in report_ids],
        "scenarios": [str(s) for s in scenario_ids],
    }


def test_orchestrate_report_expands_scenarios(app_client, database_url):
    insert_user(database_url, email="o@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=3)
    assert login(app_client, "o@example.com", "UserPassword!!!!!").status_code == 200

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={
            "scope_type": "report",
            "scope_id": tree["reports"][0],
            "concurrency": 2,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "running"
    assert body["concurrency"] == 2
    run_id = body["run_id"]

    eng = _sa(database_url)
    with eng.connect() as conn:
        summary = conn.execute(
            text("SELECT summary FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": run_id},
        ).scalar()
        if isinstance(summary, str):
            summary = json.loads(summary)
        assert summary["concurrency"] == 2
        jobs = conn.execute(
            text(
                """
                SELECT kind, payload, run_id::text
                FROM public.worker_jobs
                WHERE run_id = CAST(:rid AS uuid)
                ORDER BY created_at
                """
            ),
            {"rid": run_id},
        ).mappings().all()
    eng.dispose()
    assert len(jobs) == 3
    assert all(j["kind"] == "orchestrate_scenario" for j in jobs)
    assert all(str(j["run_id"]) == run_id for j in jobs)
    for j in jobs:
        p = j["payload"] if isinstance(j["payload"], dict) else json.loads(j["payload"])
        assert "scenario_id" in p
        assert "password" not in json.dumps(p).lower() or "password" not in p
        assert "code" not in p
        assert "screenshot_b64" not in p
        assert p.get("script_missing_policy") == "fail_row"
        assert p.get("browserless_slots") in (1, 2)


def test_orchestrate_workstream_expands_reports(app_client, database_url):
    insert_user(database_url, email="w@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=3, scenarios_per_report=2)
    assert login(app_client, "w@example.com", "UserPassword!!!!!").status_code == 200

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "workstream", "scope_id": tree["ws"], "concurrency": 3},
    )
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    eng = _sa(database_url)
    with eng.connect() as conn:
        summary = conn.execute(
            text("SELECT summary FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": run_id},
        ).scalar()
        if isinstance(summary, str):
            summary = json.loads(summary)
        assert summary["child_count"] == 3
        assert summary["concurrency"] == 3
        kinds = [
            row[0]
            for row in conn.execute(
                text(
                    "SELECT kind FROM public.worker_jobs WHERE run_id = CAST(:rid AS uuid)"
                ),
                {"rid": run_id},
            )
        ]
    eng.dispose()
    assert kinds == ["orchestrate_report"] * 3


def test_orchestrate_scenario_single_combo(app_client, database_url):
    insert_user(database_url, email="s@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=1)
    assert login(app_client, "s@example.com", "UserPassword!!!!!").status_code == 200
    combo = str(uuid4())
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={
            "scope_type": "scenario",
            "scope_id": tree["scenarios"][0],
            "single_combo_id": combo,
            "trigger_source": "scenario_status_page",
            "concurrency": 1,
        },
    )
    assert r.status_code == 200, r.text
    eng = _sa(database_url)
    with eng.connect() as conn:
        payload = conn.execute(
            text(
                """
                SELECT payload FROM public.worker_jobs
                WHERE run_id = CAST(:rid AS uuid) LIMIT 1
                """
            ),
            {"rid": r.json()["run_id"]},
        ).scalar()
    eng.dispose()
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["single_combo_id"] == combo
    assert payload["scenario_id"] == tree["scenarios"][0]


def test_orchestrate_409_overlap(app_client, database_url):
    insert_user(database_url, email="c@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=1)
    assert login(app_client, "c@example.com", "UserPassword!!!!!").status_code == 200
    r1 = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "report", "scope_id": tree["reports"][0]},
    )
    assert r1.status_code == 200
    r2 = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "report", "scope_id": tree["reports"][0]},
    )
    assert r2.status_code == 409
    body = r2.json()
    assert body["error"] == "RUN_ALREADY_ACTIVE"
    assert body["message"] == "An overlapping execution is already running."
    assert body["active_run_id"] == r1.json()["run_id"]


def test_orchestrate_409_scenario_vs_report(app_client, database_url):
    insert_user(database_url, email="x@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=1)
    assert login(app_client, "x@example.com", "UserPassword!!!!!").status_code == 200
    r1 = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["scenarios"][0]},
    )
    assert r1.status_code == 200
    r2 = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "report", "scope_id": tree["reports"][0]},
    )
    assert r2.status_code == 409
    assert r2.json()["active_run_id"] == r1.json()["run_id"]


def test_orchestrate_race_second_loses(app_client, database_url):
    """Two sequential starts under lock: second always 409 (advisory serializes)."""
    insert_user(database_url, email="race@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=1)
    assert login(app_client, "race@example.com", "UserPassword!!!!!").status_code == 200
    a = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "workstream", "scope_id": tree["ws"]},
    )
    b = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "workstream", "scope_id": tree["ws"]},
    )
    assert a.status_code == 200
    assert b.status_code == 409


def test_orchestrate_authz_csrf(app_client, database_url):
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=1)
    # Unauthenticated POST: CSRF gate or auth — either 401/403
    unauth = app_client.post(
        "/api/v1/orchestrate",
        json={"scope_type": "report", "scope_id": tree["reports"][0]},
    )
    assert unauth.status_code in (401, 403)
    insert_user(database_url, email="csrf@example.com", password="UserPassword!!!!!")
    assert login(app_client, "csrf@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate",
        json={"scope_type": "report", "scope_id": tree["reports"][0]},
    )
    assert r.status_code == 403
    assert r.json()["error"] == "csrf_required"


def test_stub_worker_handles_children(app_client, database_url, monkeypatch):
    """No script + autogen miss → ONE Deno-shaped script_generation_failed row (not crash)."""
    from rtb_backend.llm.fake import FakeLlmTransport, set_llm_transport_override

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    set_llm_transport_override(FakeLlmTransport(response_text="{}"))  # LLM_NO_CODE, no network
    insert_user(database_url, email="stub@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=1)
    assert login(app_client, "stub@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "report", "scope_id": tree["reports"][0]},
    )
    assert r.status_code == 200
    assert run_worker_once(worker_id="w-orch", run_housekeeping=False) is True
    eng = _sa(database_url)
    with eng.connect() as conn:
        st = conn.execute(
            text(
                """
                SELECT status, error_code FROM public.worker_jobs
                WHERE run_id = CAST(:rid AS uuid) LIMIT 1
                """
            ),
            {"rid": r.json()["run_id"]},
        ).mappings().first()
        rows = conn.execute(
            text(
                """
                SELECT status, expected FROM public.test_results
                WHERE run_id = CAST(:rid AS uuid)
                """
            ),
            {"rid": r.json()["run_id"]},
        ).mappings().all()
    eng.dispose()
    assert st["status"] == "failed"
    assert st["error_code"] == "generate_failed"
    assert len(rows) == 1
    exp = rows[0]["expected"]
    if isinstance(exp, str):
        exp = json.loads(exp)
    # Deno agent-orchestrate L1475 (FE RunScenarioCard keys its banner on this string).
    assert exp == {"error": "script_generation_failed"}


def test_o2_per_run_concurrency_gate(database_url, app_client, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_CONCURRENT", "10")
    uid = insert_user(database_url, email="gate@example.com", password="UserPassword!!!!!")
    tree = _seed_tree(database_url, reports=1, scenarios_per_report=4)
    assert login(app_client, "gate@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={
            "scope_type": "report",
            "scope_id": tree["reports"][0],
            "concurrency": 2,
        },
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]

    # Force slots=0 so only O2 (not Y6) limits claims
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE public.worker_jobs
                SET payload = payload || '{"browserless_slots": 0}'::jsonb
                WHERE run_id = CAST(:rid AS uuid)
                """
            ),
            {"rid": run_id},
        )
    eng.dispose()

    from rtb_backend.db import get_session_factory

    claimed = []
    for i in range(3):
        db = get_session_factory()()
        try:
            job = claim_next_job(db, worker_id=f"g{i}")
            db.commit()
            if job:
                claimed.append(job)
        finally:
            db.close()
    assert len(claimed) == 2  # concurrency 2


def test_o3_browserless_slots_gate(database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_CONCURRENT", "2")
    uid = insert_user(database_url, email="slot@example.com", password="UserPassword!!!!!")
    from rtb_backend.db import get_session_factory

    db = get_session_factory()()
    try:
        j1 = enqueue_job(
            db,
            kind="playwright_runtime",
            payload={"scenario_id": str(uuid4()), "browserless_slots": 2},
            created_by=uid,
            dedupe_key=f"slot-a:{uuid4()}",
        )
        j2 = enqueue_job(
            db,
            kind="playwright_runtime",
            payload={"scenario_id": str(uuid4()), "browserless_slots": 1},
            created_by=uid,
            dedupe_key=f"slot-b:{uuid4()}",
        )
        db.commit()
        c1 = claim_next_job(db, worker_id="s1")
        db.commit()
        assert c1 is not None
        assert c1["id"] == j1
        c2 = claim_next_job(db, worker_id="s2")
        db.commit()
        # 2 slots already used by j1 → j2 not claimable
        assert c2 is None
    finally:
        db.close()


def test_browserless_slots_helper():
    assert browserless_slots_for_payload("playwright_runtime", {}) == 1
    assert browserless_slots_for_payload("playwright_runtime", {"browserless_slots": 2}) == 2
    assert browserless_slots_for_payload("orchestrate_scenario", {}) == 0
    assert browserless_slots_for_payload("orchestrate_scenario", {"browserless_slots": 2}) == 2
    assert browserless_slots_for_payload("ping", {}) == 0


def test_orchestrate_unknown_scope_404(app_client, database_url):
    insert_user(database_url, email="nf@example.com", password="UserPassword!!!!!")
    assert login(app_client, "nf@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "report", "scope_id": str(uuid4())},
    )
    assert r.status_code == 404
