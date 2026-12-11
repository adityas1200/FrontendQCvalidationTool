"""#9a generate-script — enqueue/dedupe/rate-limit/persist/stub (no FE ungate)."""

from __future__ import annotations

import json
import threading
from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.config import get_settings
from rtb_backend.db import init_engine, session_scope
from rtb_backend.jobs.generate_script import (
    DEFAULT_GENERATE_SCRIPT_HARD_CAP_S,
    RESULT_REF_MAX_BYTES,
    generate_script_hard_cap_s,
)
from rtb_backend.jobs.worker import run_worker_once
from rtb_backend.scenarios.script_service import (
    REF_CODE_KEY,
    persist_generated_script,
)
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed_scenario(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W9') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'R9', 'https://example.invalid', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, title, report_id, type, status)
                VALUES (gen_random_uuid(), 'S9', :rid, 'warehouse_match', 'active')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
    eng.dispose()
    return {"scenario": str(sid), "report": str(rid)}


def _init(database_url: str, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    init_engine(get_settings())


def test_generate_script_unauth_csrf_unknown(app_client, database_url):
    ids = _seed_scenario(database_url)
    assert (
        app_client.post(
            f"/api/v1/scenarios/{ids['scenario']}/generate-script",
            headers=CSRF,
            json={"target": "main"},
        ).status_code
        == 401
    )
    insert_user(database_url, email="g9a1@example.com", password="UserPassword!!!!!")
    assert login(app_client, "g9a1@example.com", "UserPassword!!!!!").status_code == 200
    assert (
        app_client.post(
            f"/api/v1/scenarios/{ids['scenario']}/generate-script",
            json={"target": "main"},
        ).status_code
        == 403
    )
    assert (
        app_client.post(
            f"/api/v1/scenarios/{uuid4()}/generate-script",
            headers=CSRF,
            json={"target": "main"},
        ).status_code
        == 404
    )


def test_generate_script_invalid_target(app_client, database_url):
    ids = _seed_scenario(database_url)
    insert_user(database_url, email="g9a2@example.com", password="UserPassword!!!!!")
    assert login(app_client, "g9a2@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        f"/api/v1/scenarios/{ids['scenario']}/generate-script",
        headers=CSRF,
        json={"target": "both"},
    )
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_target"


def test_generate_script_dedupe_and_stub_poll(app_client, database_url, monkeypatch):
    from rtb_backend.llm.fake import FakeLlmTransport, set_llm_transport_override

    _init(database_url, monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://llm.test.invalid/anthropic")
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    set_llm_transport_override(
        FakeLlmTransport(
            response_text=json.dumps(
                {
                    "playwright_code": (
                        "export default async ({ page }) => { return { ok: true }; };"
                    )
                }
            )
        )
    )
    ids = _seed_scenario(database_url)
    insert_user(database_url, email="g9a3@example.com", password="UserPassword!!!!!")
    assert login(app_client, "g9a3@example.com", "UserPassword!!!!!").status_code == 200

    a = app_client.post(
        f"/api/v1/scenarios/{ids['scenario']}/generate-script",
        headers=CSRF,
        json={"target": "main"},
    )
    assert a.status_code == 200, a.text
    jid = a.json()["job_id"]
    b = app_client.post(
        f"/api/v1/scenarios/{ids['scenario']}/generate-script",
        headers=CSRF,
        json={"target": "main"},
    )
    assert b.status_code == 200
    assert b.json()["job_id"] == jid

    # Different target → different dedupe key
    c = app_client.post(
        f"/api/v1/scenarios/{ids['scenario']}/generate-script",
        headers=CSRF,
        json={"target": "reference"},
    )
    assert c.status_code == 200
    assert c.json()["job_id"] != jid

    eng = _sa(database_url)
    with eng.connect() as conn:
        payload = conn.execute(
            text("SELECT payload FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": jid},
        ).scalar()
        if isinstance(payload, str):
            payload = json.loads(payload)
        assert set(payload.keys()) <= {
            "scenario_id",
            "target",
            "skip_validate",
            "validate_max_attempts",
            "browserless_slots",
        }
        assert "playwright_code" not in json.dumps(payload).lower()
        assert "prompt" not in json.dumps(payload).lower()
    eng.dispose()

    assert run_worker_once(worker_id="t-9a", run_housekeeping=False) is True
    st = app_client.get(f"/api/v1/jobs/{jid}")
    assert st.status_code == 200
    body = st.json()
    assert body["status"] == "succeeded"
    assert body["kind"] == "generate_script"
    ref = body["result_ref"]
    assert ref
    parsed = json.loads(ref)
    assert set(parsed.keys()) == {"target", "generated_by", "validation"}
    assert parsed["validation"].get("enabled") is False
    assert parsed["validation"].get("skipped_reason")
    assert "playwright_code" not in ref
    assert len(ref.encode("utf-8")) <= RESULT_REF_MAX_BYTES
    set_llm_transport_override(None)


def test_generate_script_idor_job(app_client, database_url):
    ids = _seed_scenario(database_url)
    insert_user(database_url, email="g9a4a@example.com", password="UserPassword!!!!!")
    insert_user(database_url, email="g9a4b@example.com", password="UserPassword!!!!!")
    assert login(app_client, "g9a4a@example.com", "UserPassword!!!!!").status_code == 200
    jid = app_client.post(
        f"/api/v1/scenarios/{ids['scenario']}/generate-script",
        headers=CSRF,
        json={"target": "main"},
    ).json()["job_id"]
    app_client.cookies.clear()
    assert login(app_client, "g9a4b@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get(f"/api/v1/jobs/{jid}").status_code == 404


def test_generate_script_rate_limit(app_client, database_url):
    ids = _seed_scenario(database_url)
    insert_user(database_url, email="g9a5@example.com", password="UserPassword!!!!!")
    assert login(app_client, "g9a5@example.com", "UserPassword!!!!!").status_code == 200
    # First succeeds; subsequent same target dedupe (same job) — use alternating
    # targets won't help past 10 unique? Rate limit is per actor on enqueue call.
    codes = []
    for i in range(12):
        # force new dedupe by using skip flags so each call still hits limiter
        # (dedupe key is sid:target only — so after first, same job returned without
        # counting? Rate limit runs BEFORE enqueue — every POST counts.)
        r = app_client.post(
            f"/api/v1/scenarios/{ids['scenario']}/generate-script",
            headers=CSRF,
            json={"target": "main" if i % 2 == 0 else "reference"},
        )
        codes.append(r.status_code)
    assert 429 in codes
    assert codes.count(200) >= 1
    assert codes.count(429) >= 1


def test_persist_main_vs_reference_parity(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    ids = _seed_scenario(database_url)
    db = session_scope()
    try:
        main = persist_generated_script(
            db,
            scenario_id=ids["scenario"],
            playwright_code="await page.goto('https://main.example');",
            target="main",
            generated_by="skill:kpi",
        )
        db.commit()
        assert main["playwright_code"].startswith("await page")
        assert main["assertion_spec"]["__generated_by"] == "skill:kpi"
        assert REF_CODE_KEY not in (main["assertion_spec"] or {})

        ref = persist_generated_script(
            db,
            scenario_id=ids["scenario"],
            playwright_code="await page.goto('https://ref.example');",
            target="reference",
            generated_by="skill:kpi",
        )
        db.commit()
        assert ref["playwright_code"].startswith("await page.goto('https://main")
        assert ref["assertion_spec"][REF_CODE_KEY].startswith("await page.goto('https://ref")
        assert ref["assertion_spec"]["__generated_by"] == "skill:kpi"
    finally:
        db.close()


def test_persist_concurrent_main_and_reference(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    ids = _seed_scenario(database_url)
    # Seed empty row so both update the same canonical id
    db = session_scope()
    try:
        persist_generated_script(
            db,
            scenario_id=ids["scenario"],
            playwright_code="// seed",
            target="main",
            generated_by="seed",
        )
        db.commit()
    finally:
        db.close()

    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def do_main() -> None:
        d = session_scope()
        try:
            barrier.wait(timeout=10)
            persist_generated_script(
                d,
                scenario_id=ids["scenario"],
                playwright_code="// MAIN_CODE_UNIQUE",
                target="main",
                generated_by="skill:main",
            )
            d.commit()
        except BaseException as e:
            errors.append(e)
            try:
                d.rollback()
            except Exception:
                pass
        finally:
            d.close()

    def do_ref() -> None:
        d = session_scope()
        try:
            barrier.wait(timeout=10)
            persist_generated_script(
                d,
                scenario_id=ids["scenario"],
                playwright_code="// REF_CODE_UNIQUE",
                target="reference",
                generated_by="skill:ref",
            )
            d.commit()
        except BaseException as e:
            errors.append(e)
            try:
                d.rollback()
            except Exception:
                pass
        finally:
            d.close()

    t1 = threading.Thread(target=do_main)
    t2 = threading.Thread(target=do_ref)
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)
    assert not errors, errors

    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT playwright_code, assertion_spec
                FROM public.scripts
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC LIMIT 1
                """
            ),
            {"sid": ids["scenario"]},
        ).mappings().first()
        assert row is not None
        code = row["playwright_code"] or ""
        spec = row["assertion_spec"]
        if isinstance(spec, str):
            spec = json.loads(spec)
        assert "MAIN_CODE_UNIQUE" in code
        assert "REF_CODE_UNIQUE" in str(spec.get(REF_CODE_KEY) or "")
        assert spec.get("__generated_by") == "skill:main"
        assert spec.get("__reference_generated_by") == "skill:ref"
    eng.dispose()


def test_hard_cap_default_documented(monkeypatch):
    monkeypatch.delenv("GENERATE_SCRIPT_HARD_CAP_S", raising=False)
    assert generate_script_hard_cap_s() == DEFAULT_GENERATE_SCRIPT_HARD_CAP_S
    assert DEFAULT_GENERATE_SCRIPT_HARD_CAP_S == 240 + 5 * 660
    monkeypatch.setenv("GENERATE_SCRIPT_HARD_CAP_S", "100")
    assert generate_script_hard_cap_s() == 100
