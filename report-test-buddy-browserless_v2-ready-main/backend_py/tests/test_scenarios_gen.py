"""§7 #6 generate-scenarios — fakes only; FE Generate scenarios ungated."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import create_engine, text

from rtb_backend.jobs.worker import run_worker_once
from rtb_backend.llm.fake import FakeLlmTransport, set_llm_transport_override
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed_report(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, kpi_config)
                VALUES (gen_random_uuid(), 'R', 'https://example.invalid', :ws, CAST('{"kpis":["NBRx"]}' AS jsonb))
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
    eng.dispose()
    return {"r": str(rid)}


def _good_llm(n: int = 2) -> FakeLlmTransport:
    scenarios = [
        {
            "title": f"Scenario {i}",
            "description": f"Check KPI {i}",
            "type": "warehouse_match",
            "kpis": [{"name": f"KPI{i}", "tolerance": 0, "unit": "pct", "op": "eq"}],
        }
        for i in range(1, n + 1)
    ]
    return FakeLlmTransport(response_text=json.dumps({"scenarios": scenarios}))


def test_generate_scenarios_unauth_csrf_unknown(app_client, database_url):
    ids = _seed_report(database_url)
    assert (
        app_client.post(
            f"/api/v1/reports/{ids['r']}/generate-scenarios",
            headers=CSRF,
            json={"context": "need warehouse checks"},
        ).status_code
        == 401
    )
    insert_user(database_url, email="sg1@example.com", password="UserPassword!!!!!")
    assert login(app_client, "sg1@example.com", "UserPassword!!!!!").status_code == 200
    assert (
        app_client.post(
            f"/api/v1/reports/{ids['r']}/generate-scenarios",
            json={"context": "x"},
        ).status_code
        == 403
    )
    assert (
        app_client.post(
            f"/api/v1/reports/{uuid.uuid4()}/generate-scenarios",
            headers=CSRF,
            json={"context": "need warehouse checks"},
        ).status_code
        == 404
    )


def test_generate_scenarios_empty_context(app_client, database_url):
    ids = _seed_report(database_url)
    insert_user(database_url, email="sg2@example.com", password="UserPassword!!!!!")
    assert login(app_client, "sg2@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        f"/api/v1/reports/{ids['r']}/generate-scenarios",
        headers=CSRF,
        json={"context": "   "},
    )
    assert r.status_code == 400
    assert r.json()["error"] == "context_required"


def test_generate_scenarios_happy_dedupe_llm_bad_skip_invalid(app_client, database_url):
    ids = _seed_report(database_url)
    insert_user(database_url, email="sg3@example.com", password="UserPassword!!!!!")
    assert login(app_client, "sg3@example.com", "UserPassword!!!!!").status_code == 200

    # Mixed batch: 1 valid + 1 invalid type → skip invalid, insert valid in one txn (T1)
    set_llm_transport_override(
        FakeLlmTransport(
            response_text=json.dumps(
                {
                    "scenarios": [
                        {
                            "title": "Good WM",
                            "description": "UI vs warehouse",
                            "type": "warehouse_match",
                            "kpis": [
                                {"name": "NBRx", "tolerance": 0, "unit": "pct", "op": "eq"}
                            ],
                        },
                        {
                            "title": "Bad type",
                            "description": "nope",
                            "type": "not_a_type",
                            "kpis": [],
                        },
                    ]
                }
            )
        )
    )
    r1 = app_client.post(
        f"/api/v1/reports/{ids['r']}/generate-scenarios",
        headers=CSRF,
        json={"context": "warehouse match for NBRx"},
    )
    assert r1.status_code == 200, r1.text
    jid = r1.json()["job_id"]
    r2 = app_client.post(
        f"/api/v1/reports/{ids['r']}/generate-scenarios",
        headers=CSRF,
        json={"context": "again"},
    )
    assert r2.json()["job_id"] == jid

    assert run_worker_once(worker_id="w-sg", run_housekeeping=False) is True
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "succeeded"
    result = json.loads(st["result_ref"])
    assert result["inserted"] == 1
    assert result["generated"] == 2
    assert len(result["skipped"]) == 1
    assert result["skipped"][0]["error_code"] == "invalid_type"
    assert "Good WM" in result["generated_titles"]

    eng = _sa(database_url)
    with eng.connect() as conn:
        n = conn.execute(
            text("SELECT count(*) FROM public.scenarios WHERE report_id = CAST(:r AS uuid)"),
            {"r": ids["r"]},
        ).scalar_one()
        scripts = conn.execute(
            text(
                """
                SELECT count(*) FROM public.scripts sc
                JOIN public.scenarios s ON s.id = sc.scenario_id
                WHERE s.report_id = CAST(:r AS uuid)
                """
            ),
            {"r": ids["r"]},
        ).scalar_one()
    eng.dispose()
    assert n == 1
    assert scripts == 1

    # llm_bad_output writes nothing more
    set_llm_transport_override(FakeLlmTransport(response_text="NOT JSON"))
    r3 = app_client.post(
        f"/api/v1/reports/{ids['r']}/generate-scenarios",
        headers=CSRF,
        json={"context": "more context for another job"},
    )
    jid3 = r3.json()["job_id"]
    assert jid3 != jid
    assert run_worker_once(worker_id="w-sg2", run_housekeeping=False) is True
    st3 = app_client.get(f"/api/v1/jobs/{jid3}").json()
    assert st3["status"] == "failed"
    assert st3["error_code"] == "llm_bad_output"
    eng = _sa(database_url)
    with eng.connect() as conn:
        n2 = conn.execute(
            text("SELECT count(*) FROM public.scenarios WHERE report_id = CAST(:r AS uuid)"),
            {"r": ids["r"]},
        ).scalar_one()
    eng.dispose()
    assert n2 == 1


def test_generate_scenarios_rate_limit(app_client, database_url):
    ids = _seed_report(database_url)
    insert_user(database_url, email="sgrl@example.com", password="UserPassword!!!!!")
    assert login(app_client, "sgrl@example.com", "UserPassword!!!!!").status_code == 200
    set_llm_transport_override(_good_llm(1))
    codes = [
        app_client.post(
            f"/api/v1/reports/{ids['r']}/generate-scenarios",
            headers=CSRF,
            json={"context": f"ctx {i}"},
        ).status_code
        for i in range(6)
    ]
    assert codes[:5] == [200, 200, 200, 200, 200]
    assert codes[5] == 429
