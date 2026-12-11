"""#9b generate-script — templates, LLM, persist, G5 (no validate)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import pytest
from sqlalchemy import create_engine, text

from rtb_backend.config import get_settings
from rtb_backend.db import init_engine, session_scope
from rtb_backend.jobs.generate_script import run_generate_script_core
from rtb_backend.jobs.worker import run_worker_once
from rtb_backend.llm.fake import FakeLlmTransport, set_llm_transport_override
from rtb_backend.scenarios.script_service import REF_CODE_KEY, persist_generated_script
from rtb_backend.script_gen.assemble import try_working_templates
from rtb_backend.script_gen.context import load_generate_context, main_should_use_reference_source
from rtb_backend.script_gen.llm import (
    build_scripts_user_prompt,
    inject_auth_preamble,
    scripts_system_prompt,
)
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
FIXTURE = Path(__file__).parent / "fixtures" / "mstr_template_parity.json"
MIN_CODE = "export default async ({ page }) => { return { ok: true }; };"


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _init(database_url: str, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://llm.test.invalid/anthropic")
    get_settings.cache_clear()
    init_engine(get_settings())


def _seed(
    database_url: str,
    *,
    title: str = "S9b",
    description: str = "SQL-only warehouse row count — no UI scrape steps.",
    stype: str = "warehouse_match",
    url: str = "https://example.invalid/report",
    reference_url: str | None = None,
    with_cred: bool = False,
    kpi_config: list | None = None,
) -> dict[str, str]:
    """Default description/kpi avoid template detectors so LLM path is exercised."""
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W9b') RETURNING id"
            )
        ).scalar_one()
        cred_id = None
        if with_cred:
            cred_id = conn.execute(
                text(
                    """
                    INSERT INTO public.credential_profiles
                      (id, name, username, password_secret_ref, login_url)
                    VALUES
                      (gen_random_uuid(), 'Prof', 'alice', 'secret/ref/ENCRYPTED_SECRET_NEVER_IN_PROMPT',
                       'https://login.example/auth')
                    RETURNING id
                    """
                )
            ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports
                  (id, name, url, reference_url, workstream_id, credential_profile_id, kpi_config)
                VALUES
                  (gen_random_uuid(), 'R9b', :url, :ref, :ws, :cred,
                   CAST(:kpi AS jsonb))
                RETURNING id
                """
            ),
            {
                "url": url,
                "ref": reference_url,
                "ws": str(ws),
                "cred": str(cred_id) if cred_id else None,
                "kpi": json.dumps(kpi_config if kpi_config is not None else {}),
            },
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, title, description, report_id, type, status)
                VALUES (gen_random_uuid(), :t, :d, :rid, :ty, 'active')
                RETURNING id
                """
            ),
            {"t": title, "d": description, "rid": str(rid), "ty": stype},
        ).scalar_one()
    eng.dispose()
    out = {"scenario": str(sid), "report": str(rid)}
    if cred_id:
        out["cred"] = str(cred_id)
    return out


@pytest.fixture(autouse=True)
def _clear_llm():
    set_llm_transport_override(None)
    yield
    set_llm_transport_override(None)


def test_main_should_use_reference_source_heuristic():
    assert main_should_use_reference_source(
        scenario_type="warehouse_match",
        title="FE vs BE",
        description="Compare reference URL frontend vs warehouse SQL",
        is_reference_target=False,
    )
    assert not main_should_use_reference_source(
        scenario_type="warehouse_match",
        title="plain",
        description="no mention",
        is_reference_target=False,
    )
    assert not main_should_use_reference_source(
        scenario_type="warehouse_match",
        title="x",
        description="reference URL frontend vs warehouse",
        is_reference_target=True,
    )


def test_load_context_never_selects_password(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    ids = _seed(
        database_url,
        with_cred=True,
        description="reference URL frontend vs backend warehouse",
        reference_url="https://ref.example/ui",
    )
    db = session_scope()
    try:
        ctx = load_generate_context(db, scenario_id=ids["scenario"], target="main")
        assert ctx["main_should_use_reference_source"] is True
        assert ctx["target_url"] == "https://ref.example/ui"
        assert ctx["cred"] is not None
        assert set(ctx["cred"].keys()) == {"name", "username", "login_url"}
        assert "password" not in json.dumps(ctx).lower()
        assert "ENCRYPTED" not in json.dumps(ctx)
    finally:
        db.close()


def test_template_parity_goldens_byte_identical():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    cases = data["cases"]
    counts: dict[str, int] = {}
    for case in cases:
        kind = case.get("kind")
        key = kind if kind else "no_match"
        counts[key] = counts.get(key, 0) + 1
        hit = try_working_templates(
            scenario=case["scenario"],
            existing_script=case.get("existing_script"),
            target=case.get("target") or "main",
            report_url=case["report_url"],
        )
        if kind is None:
            assert hit is None or hit.get("code") is None
            continue
        assert hit is not None, case["name"]
        assert hit["kind"] == kind, case["name"]
        assert hit["generated_by"] == case["expected_generated_by"], case["name"]
        expected = (case["expected_code"] or "").replace("\r\n", "\n").replace("\r", "\n")
        assert hit["code"] == expected, case["name"]
    # ≥5 per template that currently goldens; trend_check=0 (Deno assemble throws — documented)
    for k in ("chart_show_data", "record_count", "geography_grid", "kpi", "date_refresh", "no_match"):
        assert counts.get(k, 0) >= 5, (k, counts)
    assert counts.get("trend_check", 0) == 0
    assert any("assembleTrendCheckScript" in str(w) for w in (data.get("warnings") or []))


def test_template_order_trend_before_chart():
    """Trend detector runs first; when assemble throws, chart may win (Deno fall-through)."""
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    case = next(c for c in data["cases"] if c["name"] == "trend_consecutive_months_falls_through_to_chart")
    hit = try_working_templates(
        scenario=case["scenario"],
        existing_script=case.get("existing_script"),
        target="main",
        report_url=case["report_url"],
    )
    assert hit is not None
    assert hit["kind"] == "chart_show_data"


def test_llm_happy_path_persist_and_g5(app_client, database_url, monkeypatch, caplog):
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    ids = _seed(
        database_url,
        with_cred=True,
        description="SQL-only custom extractor — warehouse parity, no UI tiles.",
    )
    fake = FakeLlmTransport(
        response_text=json.dumps({"playwright_code": MIN_CODE}),
    )
    set_llm_transport_override(fake)
    insert_user(database_url, email="g9b1@example.com", password="UserPassword!!!!!")
    assert login(app_client, "g9b1@example.com", "UserPassword!!!!!").status_code == 200

    with caplog.at_level(logging.INFO):
        r = app_client.post(
            f"/api/v1/scenarios/{ids['scenario']}/generate-script",
            headers=CSRF,
            json={"target": "main"},
        )
        assert r.status_code == 200, r.text
        jid = r.json()["job_id"]
        assert run_worker_once(worker_id="t-9b-llm", run_housekeeping=False) is True

    st = app_client.get(f"/api/v1/jobs/{jid}")
    body = st.json()
    assert body["status"] == "succeeded"
    ref = json.loads(body["result_ref"])
    assert ref["generated_by"] == "skill:llm"
    assert ref["validation"]["enabled"] is False
    assert ref["validation"].get("skipped_reason")
    assert "playwright_code" not in body["result_ref"]
    assert "prompt" not in body["result_ref"].lower()

    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT playwright_code, assertion_spec, debug_status
                FROM public.scripts WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC LIMIT 1
                """
            ),
            {"sid": ids["scenario"]},
        ).mappings().first()
        job = conn.execute(
            text(
                "SELECT payload, result_ref, error_code FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"
            ),
            {"id": jid},
        ).mappings().first()
    eng.dispose()
    assert row["debug_status"] == "draft"
    assert "AUTO-INJECTED SESSION-AWARE AUTH CHECK" in row["playwright_code"]
    assert row["assertion_spec"]["__generated_by"] == "skill:llm"
    assert "__generated_at" in row["assertion_spec"]
    blob = json.dumps(dict(job)).lower()
    assert "playwright_code" not in blob or "playwright_code" not in json.dumps(job["payload"] or {}).lower()
    assert "encrypted_secret" not in blob
    assert MIN_CODE not in blob
    assert scripts_system_prompt()[:80].lower() not in " ".join(caplog.messages).lower()
    assert fake.calls and fake.calls[0]["has_api_key"]


def test_llm_no_code_error(app_client, database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    ids = _seed(database_url, description="SQL-only warehouse check — no UI scrape.")
    set_llm_transport_override(FakeLlmTransport(response_text='{"ok":true}'))
    insert_user(database_url, email="g9b2@example.com", password="UserPassword!!!!!")
    assert login(app_client, "g9b2@example.com", "UserPassword!!!!!").status_code == 200
    jid = app_client.post(
        f"/api/v1/scenarios/{ids['scenario']}/generate-script",
        headers=CSRF,
        json={"target": "main"},
    ).json()["job_id"]
    assert run_worker_once(worker_id="t-9b-nocode", run_housekeeping=False) is True
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "failed"
    assert st["error_code"] == "llm_bad_output"


def test_persist_main_reference_parity(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    ids = _seed(database_url)
    db = session_scope()
    try:
        main = persist_generated_script(
            db,
            scenario_id=ids["scenario"],
            playwright_code="// MAIN_UNIQUE_9B",
            target="main",
            generated_by="skill:kpi",
        )
        assert main["playwright_code"] == "// MAIN_UNIQUE_9B"
        assert main["assertion_spec"]["__generated_by"] == "skill:kpi"
        ref = persist_generated_script(
            db,
            scenario_id=ids["scenario"],
            playwright_code="// REF_UNIQUE_9B",
            target="reference",
            generated_by="skill:llm",
        )
        assert ref["playwright_code"] == "// MAIN_UNIQUE_9B"
        assert ref["assertion_spec"][REF_CODE_KEY] == "// REF_UNIQUE_9B"
        assert ref["assertion_spec"]["__reference_generated_by"] == "skill:llm"
        db.commit()
    finally:
        db.close()


def test_user_prompt_has_username_not_password():
    user = build_scripts_user_prompt(
        scenario={"title": "T", "description": "D", "reports": {"kpi_config": ["A"]}},
        target_url="https://r.example",
        filter_combos=[],
        cred={"name": "P", "username": "u1", "login_url": "https://login"},
        is_reference_target=False,
        main_should_use_reference_source=False,
    )
    assert 'username "u1"' in user
    assert "loginUrl" in user
    assert "secret/ref" not in user
    assert "ENCRYPTED_SECRET" not in user
    injected = inject_auth_preamble(MIN_CODE, report_url="https://r.example")
    assert injected.startswith("export default")
    assert "AUTO-INJECTED SESSION-AWARE AUTH CHECK" in injected


def test_core_template_path_skips_llm(database_url, monkeypatch):
    """When CLI matches a golden KPI scenario, no LLM call."""
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    case = next(c for c in data["cases"] if c["name"] == "kpi_overview_default")
    scen = case["scenario"]
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W9bk') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, kpi_config)
                VALUES (gen_random_uuid(), :n, :u, :ws, CAST(:kpi AS jsonb))
                RETURNING id
                """
            ),
            {
                "n": scen["reports"]["name"],
                "u": case["report_url"],
                "ws": str(ws),
                "kpi": json.dumps(scen["reports"].get("kpi_config") or []),
            },
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, title, description, report_id, type, status)
                VALUES (gen_random_uuid(), :t, :d, :rid, :ty, 'active')
                RETURNING id
                """
            ),
            {
                "t": scen["title"],
                "d": scen["description"],
                "rid": str(rid),
                "ty": scen.get("type") or "warehouse_match",
            },
        ).scalar_one()
    eng.dispose()
    fake = FakeLlmTransport(response_text='{"playwright_code":"SHOULD_NOT_USE"}')
    set_llm_transport_override(fake)
    db = session_scope()
    try:
        out = run_generate_script_core(db, scenario_id=str(sid), target="main")
        db.commit()
    finally:
        db.close()
    assert out["path"] == "template"
    assert out["generated_by"] == case["expected_generated_by"]
    # Deno validate loop applies prepareReportExecution on every exit (incl. skip,
    # script-gen-validate-loop.ts L194/L221), so the persisted bytes are the golden
    # assembler output passed through the same transform (W6: not patched out).
    from rtb_backend.script_gen.report_login_safety import prepare_report_execution

    expected = prepare_report_execution(case["expected_code"] or "")
    expected = expected.replace("\r\n", "\n").replace("\r", "\n")
    got = (out["playwright_code"] or "").replace("\r\n", "\n").replace("\r", "\n")
    assert got == expected
    assert fake.calls == []
