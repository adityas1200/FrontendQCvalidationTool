"""#9c — validate loop, worker concurrency, orchestrate inline auto-gen."""

from __future__ import annotations

import json
import logging
import threading
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from rtb_backend.browserless.runner import RunnerResult
from rtb_backend.config import get_settings
from rtb_backend.db import init_engine, session_scope
from rtb_backend.jobs.generate_script import (
    KIND,
    browserless_slots_for_validate_payload,
    enqueue_generate_script,
    run_generate_script_core,
)
from rtb_backend.jobs.playwright_runtime import set_playwright_runner_override
from rtb_backend.jobs.service import claim_next_job, enqueue_job
from rtb_backend.jobs.worker import handle_job_skeleton, run_worker_once
from rtb_backend.llm.fake import FakeLlmTransport, set_llm_transport_override
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
MIN_CODE = "export default async ({ page }) => { return { ok: true, navigation: [], NBRx: 42 }; };"
PASS_PAYLOAD = {
    "ok": True,
    "navigation": [{"step": "Overview", "clicked": True}],
    "NBRx": 42,
}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _init(database_url: str, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    get_settings.cache_clear()
    init_engine(get_settings())


def _seed(
    database_url: str,
    *,
    description: str = "SQL-only warehouse parity; no UI scrape steps.",
) -> str:
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W9c') RETURNING id")
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Report', 'https://example.invalid/report', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, title, description, report_id, type, status)
                VALUES (gen_random_uuid(), 'S9c', :d, :rid, 'warehouse_match', 'active')
                RETURNING id
                """
            ),
            {"d": description, "rid": str(rid)},
        ).scalar_one()
    eng.dispose()
    return str(sid)


class _SeqRunner:
    def __init__(self, payloads: list[dict]):
        self._payloads = list(payloads)
        self.calls = 0

    def run(self, wrapped_code: str, *, abort_event=None, env=None) -> RunnerResult:
        self.calls += 1
        p = self._payloads[min(self.calls - 1, len(self._payloads) - 1)]
        return RunnerResult(ok=True, payload=p)


def test_validate_skipped_without_browserless_token(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    sid = _seed(database_url)
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    db = session_scope()
    try:
        out = run_generate_script_core(db, scenario_id=sid, target="main")
        db.commit()
    finally:
        db.close()
    assert out["validation"]["enabled"] is False
    assert "BROWSERLESS_TOKEN" in str(out["validation"].get("skipped_reason", ""))


def test_validate_passes_with_fake_runner(app_client, database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    sid = _seed(database_url)
    set_playwright_runner_override(_SeqRunner([PASS_PAYLOAD]))
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    insert_user(database_url, email="v9c@example.com", password="UserPassword!!!!!")
    assert login(app_client, "v9c@example.com", "UserPassword!!!!!").status_code == 200
    jid = app_client.post(
        f"/api/v1/scenarios/{sid}/generate-script",
        headers=CSRF,
        json={"target": "main"},
    ).json()["job_id"]
    assert run_worker_once(worker_id="w-9c-val", run_housekeeping=False)
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "succeeded"
    ref = json.loads(st["result_ref"])
    assert ref["validation"]["enabled"] is True
    assert ref["validation"]["passed"] is True
    assert ref["validation"]["attempts"] >= 1
    set_playwright_runner_override(None)


def test_validate_soft_fail_job_still_succeeds(app_client, database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    sid = _seed(database_url)
    fail_payload = {"ok": False, "error": "RUN_FAILED", "message": "extract miss"}
    set_playwright_runner_override(_SeqRunner([fail_payload, fail_payload]))
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    insert_user(database_url, email="sf9c@example.com", password="UserPassword!!!!!")
    assert login(app_client, "sf9c@example.com", "UserPassword!!!!!").status_code == 200
    jid = app_client.post(
        f"/api/v1/scenarios/{sid}/generate-script",
        headers=CSRF,
        json={"target": "main", "validate_max_attempts": 2},
    ).json()["job_id"]
    assert run_worker_once(worker_id="w-9c-soft", run_housekeeping=False)
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "succeeded"
    ref = json.loads(st["result_ref"])
    assert ref["validation"]["enabled"] is True
    assert ref["validation"]["passed"] is False
    set_playwright_runner_override(None)


def test_validate_login_failure_stops_immediately(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    sid = _seed(database_url)
    login_payload = {"ok": False, "error": "LOGIN_FAILED", "message": "Credentials rejected"}
    runner = _SeqRunner([login_payload, PASS_PAYLOAD])
    set_playwright_runner_override(runner)
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    db = session_scope()
    try:
        out = run_generate_script_core(db, scenario_id=sid, target="main", validate_max_attempts=5)
        db.commit()
    finally:
        db.close()
    set_playwright_runner_override(None)
    assert runner.calls == 1
    assert out["validation"]["enabled"] is True
    assert out["validation"]["passed"] is False


def test_validate_passes_on_attempt_n(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    sid = _seed(database_url)
    fail_payload = {"ok": False, "error": "RUN_FAILED", "message": "nav miss"}
    runner = _SeqRunner([fail_payload, PASS_PAYLOAD])
    set_playwright_runner_override(runner)
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    db = session_scope()
    try:
        out = run_generate_script_core(db, scenario_id=sid, target="main", validate_max_attempts=5)
        db.commit()
    finally:
        db.close()
    set_playwright_runner_override(None)
    assert runner.calls == 2
    assert out["validation"]["passed"] is True
    assert out["validation"]["attempts"] == 2


def test_validate_skip_env_false(database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    monkeypatch.setenv("SCRIPT_VALIDATE_ON_GENERATE", "false")
    sid = _seed(database_url)
    runner = _SeqRunner([PASS_PAYLOAD])
    set_playwright_runner_override(runner)
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    db = session_scope()
    try:
        out = run_generate_script_core(db, scenario_id=sid, target="main")
        db.commit()
    finally:
        db.close()
    set_playwright_runner_override(None)
    assert runner.calls == 0
    assert out["validation"]["enabled"] is False
    assert "SCRIPT_VALIDATE_ON_GENERATE=false" in str(out["validation"].get("skipped_reason"))


def test_validate_skip_trend_skill(database_url, monkeypatch):
    from rtb_backend.script_gen import validate_loop as vl

    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    sid = _seed(database_url)
    runner = _SeqRunner([PASS_PAYLOAD])
    set_playwright_runner_override(runner)
    db = session_scope()
    try:
        out = vl.run_generate_validation_loop(
            db,
            scenario_id=sid,
            scenario={"title": "T", "description": "trend", "type": "trend"},
            target="main",
            report_url="https://example.invalid/r",
            initial_code=MIN_CODE,
            generated_by="skill:trend_check",
            filter_combos=[],
        )
    finally:
        db.close()
    set_playwright_runner_override(None)
    assert runner.calls == 0
    assert out["validation"]["enabled"] is False
    assert "trend_check" in str(out["validation"].get("skipped_reason"))


def test_repair_only_for_llm_not_stable_skill(database_url, monkeypatch):
    """Stable skill:* templates must not call Magentic repair on validate fail."""
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    sid = _seed(database_url)
    fail_payload = {"ok": False, "error": "RUN_FAILED", "message": "extract miss"}
    runner = _SeqRunner([fail_payload, fail_payload, fail_payload])
    set_playwright_runner_override(runner)
    fake = FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    set_llm_transport_override(fake)

    from rtb_backend.script_gen import validate_loop as vl

    db = session_scope()
    try:
        out = vl.run_generate_validation_loop(
            db,
            scenario_id=sid,
            scenario={
                "title": "Overview KPI",
                "description": "Overview screen KPI tiles: NBRx Total.",
                "type": "warehouse_match",
                "reports": {"name": "R", "kpi_config": ["NBRx Total"]},
            },
            target="main",
            report_url="https://example.invalid/r",
            initial_code=MIN_CODE,
            generated_by="skill:kpi",
            filter_combos=[],
            force_max_attempts=5,
        )
    finally:
        db.close()
    set_playwright_runner_override(None)
    assert runner.calls == 1
    assert fake.calls == []
    assert out["validation"]["passed"] is False
    assert out["generated_by"] == "skill:kpi"


def test_enqueue_sets_browserless_slots_when_validate_enabled(monkeypatch):
    monkeypatch.delenv("SCRIPT_VALIDATE_ON_GENERATE", raising=False)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "t")
    assert browserless_slots_for_validate_payload({}) == 1
    assert browserless_slots_for_validate_payload({"skip_validate": True}) == 0
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    assert browserless_slots_for_validate_payload({}) == 0


def test_generate_script_max_running_gate_across_two_workers(database_url, monkeypatch):
    """GENERATE_SCRIPT_MAX_RUNNING is DB-counted across workers (Y6-style)."""
    monkeypatch.setenv("GENERATE_SCRIPT_MAX_RUNNING", "1")
    eng = _sa(database_url)
    uid = uuid4()
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.users (id, email, password_hash)
                VALUES (:id, 'gs9c@example.com', 'x')
                """
            ),
            {"id": str(uid)},
        )
    with eng.begin() as conn:
        j1 = enqueue_job(
            conn,
            kind=KIND,
            payload={"scenario_id": str(uuid4()), "target": "main", "browserless_slots": 0},
            created_by=uid,
        )
        j2 = enqueue_job(
            conn,
            kind=KIND,
            payload={"scenario_id": str(uuid4()), "target": "main", "browserless_slots": 0},
            created_by=uid,
        )
        conn.execute(
            text(
                """
                UPDATE public.worker_jobs
                SET status = 'running', locked_by = 'worker-a', locked_at = now(), heartbeat_at = now()
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": str(j1)},
        )
    with eng.begin() as conn:
        claimed_b = claim_next_job(conn, worker_id="worker-b")
    with eng.begin() as conn:
        claimed_a_again = claim_next_job(conn, worker_id="worker-a")
    eng.dispose()
    # Cap=1 with one generate_script already running on worker-a → neither worker claims j2.
    assert claimed_b is None
    assert claimed_a_again is None
    _ = j2  # second job stays queued


def test_worker_concurrency_slow_generate_does_not_block_wh(database_url, monkeypatch):
    monkeypatch.setenv("WORKER_CONCURRENCY", "2")
    eng = _sa(database_url)
    uid = uuid4()
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO public.users (id, email, password_hash) VALUES (:id, 'wc9c@example.com', 'x')"
            ),
            {"id": str(uid)},
        )
        gen_id = enqueue_job(
            conn,
            kind=KIND,
            payload={"scenario_id": str(uuid4()), "target": "main", "browserless_slots": 0},
            created_by=uid,
        )
        wh_id = enqueue_job(
            conn,
            kind="warehouse_sql",
            payload={"scenario_id": str(uuid4())},
            created_by=uid,
        )
    done: dict[str, bool] = {"wh": False, "gen": False}
    gen_started = threading.Event()
    release_gen = threading.Event()

    def slow_handle(job: dict):
        if job.get("kind") == KIND:
            gen_started.set()
            release_gen.wait(5)
            return "succeeded", "gen:stub", None
        return handle_job_skeleton(job)

    def run_gen():
        done["gen"] = run_worker_once(worker_id="wc-gen", handler=slow_handle, run_housekeeping=False)

    def run_wh():
        done["wh"] = run_worker_once(worker_id="wc-wh", handler=slow_handle, run_housekeeping=False)

    tg = threading.Thread(target=run_gen, daemon=True)
    tw = threading.Thread(target=run_wh, daemon=True)
    try:
        tg.start()
        assert gen_started.wait(5), "generate_script never started"
        tw.start()
        tw.join(timeout=10)
        assert done["wh"] is True
    finally:
        # H2: always release + join (≤10s) so no worker thread / session leaks
        # into the next test's TRUNCATE.
        release_gen.set()
        tw.join(timeout=10)
        tg.join(timeout=10)
        eng.dispose()
    assert not tg.is_alive() and not tw.is_alive()
    assert done["gen"] is True


def test_orchestrate_inline_autogen_template_path(app_client, database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": "SHOULD_NOT_USE"}))
    )
    desc = (
        "Record count — open Show Data on the Geography Details sub-tab grid table."
    )
    sid = _seed(database_url, description=desc)

    insert_user(database_url, email="oa9c@example.com", password="UserPassword!!!!!")
    assert login(app_client, "oa9c@example.com", "UserPassword!!!!!").status_code == 200
    run = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": sid},
    )
    assert run.status_code == 200
    run_id = run.json()["run_id"]

    eng = _sa(database_url)
    with eng.begin() as conn:
        before = conn.execute(
            text("SELECT COUNT(*) FROM public.worker_jobs WHERE kind = :k"),
            {"k": KIND},
        ).scalar_one()
    eng.dispose()
    assert before == 0

    assert run_worker_once(worker_id="oa9c", run_housekeeping=False)

    eng = _sa(database_url)
    with eng.connect() as conn:
        nested = conn.execute(
            text("SELECT COUNT(*) FROM public.worker_jobs WHERE kind = :k AND run_id = CAST(:rid AS uuid)"),
            {"k": KIND, "rid": run_id},
        ).scalar_one()
        row = conn.execute(
            text(
                """
                SELECT playwright_code, assertion_spec
                FROM public.scripts WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC LIMIT 1
                """
            ),
            {"sid": sid},
        ).mappings().first()
    eng.dispose()
    assert nested == 0
    assert row and "export default" in (row["playwright_code"] or "")
    assert "SHOULD_NOT_USE" not in (row["playwright_code"] or "")
    spec = row["assertion_spec"] or {}
    if isinstance(spec, str):
        spec = json.loads(spec)
    assert str(spec.get("__generated_by") or "").startswith("skill:")
    assert spec.get("__generated_by") != "skill:llm"


def test_orchestrate_inline_autogen_llm_path(app_client, database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    sid = _seed(
        database_url,
        description="SQL-only custom extractor — warehouse parity, no UI tiles.",
    )

    insert_user(database_url, email="oa9cllm@example.com", password="UserPassword!!!!!")
    assert login(app_client, "oa9cllm@example.com", "UserPassword!!!!!").status_code == 200
    run = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": sid},
    )
    assert run.status_code == 200
    run_id = run.json()["run_id"]

    assert run_worker_once(worker_id="oa9cllm", run_housekeeping=False)

    eng = _sa(database_url)
    with eng.connect() as conn:
        nested = conn.execute(
            text("SELECT COUNT(*) FROM public.worker_jobs WHERE kind = :k AND run_id = CAST(:rid AS uuid)"),
            {"k": KIND, "rid": run_id},
        ).scalar_one()
        row = conn.execute(
            text(
                """
                SELECT playwright_code, assertion_spec
                FROM public.scripts WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC LIMIT 1
                """
            ),
            {"sid": sid},
        ).mappings().first()
    eng.dispose()
    assert nested == 0
    assert row and MIN_CODE in (row["playwright_code"] or "")
    spec = row["assertion_spec"] or {}
    if isinstance(spec, str):
        spec = json.loads(spec)
    assert spec.get("__generated_by") == "skill:llm"

# ---------------------------------------------------------------------------
# Review fixes (W2 / W3 / W5)
# ---------------------------------------------------------------------------


class _SlowLlm(FakeLlmTransport):
    """Fake LLM that takes `delay_s` and can run a probe (e.g. DB check) per call."""

    def __init__(self, *, delay_s: float = 0.0, probe=None, **kw):
        super().__init__(**kw)
        self.delay_s = delay_s
        self.probe = probe
        self.probe_results: list = []

    def post_messages(self, url, *, headers, body, timeout_s):
        if self.probe:
            self.probe_results.append(self.probe())
        time.sleep(self.delay_s)
        return super().post_messages(url, headers=headers, body=body, timeout_s=timeout_s)


def _job_slots(database_url: str, kind: str) -> list[int]:
    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT COALESCE((payload->>'browserless_slots')::int, -1) FROM public.worker_jobs "
                "WHERE kind = :k AND status = 'running'"
            ),
            {"k": kind},
        ).scalars().all()
    eng.dispose()
    return list(rows)


def test_w2_orchestrate_autogen_child_cap_covers_generate(app_client, database_url, monkeypatch):
    """Deno L1464: callFn('agent-scripts', {scenario_id}) — default validate, no timeout.

    Auto-gen longer than the P14 child cap must NOT turn the child into job_hard_cap:
    the Browserless budget restarts after generate. Validate runs with defaults.
    """
    from rtb_backend.jobs import generate_script as gs
    from rtb_backend.jobs import orchestrate_exec as oe

    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    monkeypatch.delenv("SCRIPT_VALIDATE_ON_GENERATE", raising=False)
    monkeypatch.delenv("SCRIPT_VALIDATE_MAX_ATTEMPTS", raising=False)
    monkeypatch.setattr(oe, "playwright_job_hard_cap_s", lambda: 0.3)
    set_llm_transport_override(
        _SlowLlm(delay_s=0.6, response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    runner = _SeqRunner([PASS_PAYLOAD])
    set_playwright_runner_override(runner)

    seen: dict = {}
    real_loop = gs.run_generate_validation_loop

    def spy(*a, **kw):
        seen.update(kw)
        return real_loop(*a, **kw)

    monkeypatch.setattr(gs, "run_generate_validation_loop", spy)

    sid = _seed(database_url)
    insert_user(database_url, email="w2@example.com", password="UserPassword!!!!!")
    assert login(app_client, "w2@example.com", "UserPassword!!!!!").status_code == 200
    run = app_client.post(
        "/api/v1/orchestrate", headers=CSRF, json={"scope_type": "scenario", "scope_id": sid}
    )
    assert run.status_code == 200
    run_id = run.json()["run_id"]
    try:
        assert run_worker_once(worker_id="w2", run_housekeeping=False)
    finally:
        set_playwright_runner_override(None)

    # Deno parity: no skip / no attempts override on the auto-gen call.
    assert seen.get("force_skip") is False
    assert seen.get("force_max_attempts") is None
    # 1 validate attempt (passed) + 1 scrape — scrape was NOT cut by the child cap.
    assert runner.calls == 2
    eng = _sa(database_url)
    with eng.connect() as conn:
        job = conn.execute(
            text(
                "SELECT status, error_code FROM public.worker_jobs "
                "WHERE run_id = CAST(:r AS uuid) AND kind = 'orchestrate_scenario'"
            ),
            {"r": run_id},
        ).mappings().one()
        rows = conn.execute(
            text("SELECT expected FROM public.test_results WHERE run_id = CAST(:r AS uuid)"),
            {"r": run_id},
        ).scalars().all()
    eng.dispose()
    assert job["error_code"] != "job_hard_cap"
    assert job["status"] == "succeeded"
    assert rows
    for exp in rows:
        exp = json.loads(exp) if isinstance(exp, str) else exp
        assert exp.get("error") != "script_generation_failed"


def test_w3_autogen_fail_one_row_per_scenario_not_per_combo(app_client, database_url, monkeypatch):
    """Deno L1471–L1479 inserts ONE fail row per scenario even with several combos."""
    from rtb_backend.jobs.orchestrate_exec import AUTOGEN_LLM_NO_CODE_MESSAGE

    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    set_llm_transport_override(FakeLlmTransport(response_text="{}"))
    sid = _seed(database_url)
    eng = _sa(database_url)
    with eng.begin() as conn:
        for i in range(3):
            conn.execute(
                text(
                    "INSERT INTO public.scenario_filter_matrix (scenario_id, label, filters) "
                    "VALUES (CAST(:s AS uuid), :l, CAST(:f AS jsonb))"
                ),
                {"s": sid, "l": f"c{i}", "f": json.dumps({"Brand": f"B{i}"})},
            )
    eng.dispose()
    insert_user(database_url, email="w3@example.com", password="UserPassword!!!!!")
    assert login(app_client, "w3@example.com", "UserPassword!!!!!").status_code == 200
    run_id = app_client.post(
        "/api/v1/orchestrate", headers=CSRF, json={"scope_type": "scenario", "scope_id": sid}
    ).json()["run_id"]
    assert run_worker_once(worker_id="w3", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT status, expected, actual, diff, rank_score, screenshot_url "
                "FROM public.test_results WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": run_id},
        ).mappings().all()
    eng.dispose()
    assert len(rows) == 1
    r = rows[0]
    load = lambda v: json.loads(v) if isinstance(v, str) else v  # noqa: E731
    assert r["status"] == "fail"
    assert load(r["expected"]) == {"error": "script_generation_failed"}
    assert load(r["actual"]) == {"error": AUTOGEN_LLM_NO_CODE_MESSAGE}
    assert r["diff"] is None and r["rank_score"] is None and r["screenshot_url"] is None


def test_w5_enqueue_holds_no_browserless_slot(app_client, database_url, monkeypatch):
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    sid = _seed(database_url)
    insert_user(database_url, email="w5e@example.com", password="UserPassword!!!!!")
    assert login(app_client, "w5e@example.com", "UserPassword!!!!!").status_code == 200
    jid = app_client.post(
        f"/api/v1/scenarios/{sid}/generate-script", headers=CSRF, json={"target": "main"}
    ).json()["job_id"]
    eng = _sa(database_url)
    with eng.connect() as conn:
        p = conn.execute(
            text("SELECT payload FROM public.worker_jobs WHERE id = CAST(:i AS uuid)"), {"i": jid}
        ).scalar_one()
    eng.dispose()
    p = json.loads(p) if isinstance(p, str) else p
    assert p["browserless_slots"] == 0


def test_w5_slot_held_only_during_validate_not_llm(app_client, database_url, monkeypatch):
    """BROWSERLESS_CONCURRENT=1 fully used by another job: LLM still runs; validate waits
    for the slot, holds it only for the attempt, then releases it."""
    _init(database_url, monkeypatch)
    monkeypatch.setenv("BROWSERLESS_TOKEN", "unit-test-token")
    monkeypatch.setenv("BROWSERLESS_CONCURRENT", "1")
    sid = _seed(database_url)
    insert_user(database_url, email="w5@example.com", password="UserPassword!!!!!")
    assert login(app_client, "w5@example.com", "UserPassword!!!!!").status_code == 200

    eng = _sa(database_url)
    with eng.begin() as conn:
        busy = enqueue_job(
            conn,
            kind="playwright_runtime",
            payload={"scenario_id": str(uuid4()), "browserless_slots": 1},
        )
        conn.execute(
            text(
                "UPDATE public.worker_jobs SET status='running', locked_by='other', "
                "locked_at=now(), heartbeat_at=now() WHERE id = CAST(:i AS uuid)"
            ),
            {"i": str(busy)},
        )
    eng.dispose()

    llm = _SlowLlm(
        probe=lambda: _job_slots(database_url, KIND),
        response_text=json.dumps({"playwright_code": MIN_CODE}),
    )
    set_llm_transport_override(llm)

    class _ProbeRunner(_SeqRunner):
        def __init__(self):
            super().__init__([PASS_PAYLOAD])
            self.slots_during_run: list = []

        def run(self, wrapped_code, *, abort_event=None, env=None):
            self.slots_during_run.append(_job_slots(database_url, KIND))
            return super().run(wrapped_code, abort_event=abort_event, env=env)

    runner = _ProbeRunner()
    set_playwright_runner_override(runner)

    def free_busy_slot():
        time.sleep(1.0)
        e = _sa(database_url)
        with e.begin() as c:
            c.execute(
                text(
                    "UPDATE public.worker_jobs SET status='succeeded', finished_at=now() "
                    "WHERE id = CAST(:i AS uuid)"
                ),
                {"i": str(busy)},
            )
        e.dispose()

    jid = app_client.post(
        f"/api/v1/scenarios/{sid}/generate-script", headers=CSRF, json={"target": "main"}
    ).json()["job_id"]
    freer = threading.Thread(target=free_busy_slot, daemon=True)
    freer.start()
    try:
        # Claimable despite Browserless being full (needs 0 slots at claim).
        assert run_worker_once(worker_id="w5", run_housekeeping=False)
    finally:
        freer.join(timeout=10)
        set_playwright_runner_override(None)

    assert llm.probe_results == [[0]]  # LLM phase: job running, holding 0 slots
    assert runner.slots_during_run == [[1]]  # validate attempt: holding exactly 1
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "succeeded"
    assert json.loads(st["result_ref"])["validation"]["passed"] is True
    eng = _sa(database_url)
    with eng.connect() as conn:
        p = conn.execute(
            text("SELECT payload FROM public.worker_jobs WHERE id = CAST(:i AS uuid)"), {"i": jid}
        ).scalar_one()
    eng.dispose()
    p = json.loads(p) if isinstance(p, str) else p
    assert p["browserless_slots"] == 0  # released after the attempt


# ---------------------------------------------------------------------------
# F2 — Deno agent-orchestrate L1556–L1580 reference parity
# ---------------------------------------------------------------------------

REF_PAYLOAD = {"ok": True, "data": {"ok": True, "result": {"kpis": {"NBRx": 42}}}}


def _seed_ref_match(database_url: str, *, reference_url: str | None) -> str:
    """reference_match scenario with a saved MAIN script but no reference code."""
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WF2') RETURNING id")
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, reference_url, workstream_id)
                VALUES (gen_random_uuid(), 'RF2', 'https://main.example/r', :ref, :ws)
                RETURNING id
                """
            ),
            {"ref": reference_url, "ws": str(ws)},
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, title, description, report_id, type, status, criticality)
                VALUES (gen_random_uuid(), 'SF2', 'SQL-only custom extractor — no UI tiles.',
                        :rid, 'reference_match', 'active', 'high')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO public.scripts (id, scenario_id, playwright_code, assertion_spec)
                VALUES (gen_random_uuid(), :sid,
                        'export default async ({ page }) => { await page.goto(''https://main.example/r''); return { ok: true }; };' || chr(10),
                        '{}'::jsonb)
                """
            ),
            {"sid": str(sid)},
        )
    eng.dispose()
    return str(sid)


def _run_scenario(app_client, database_url, sid: str, email: str) -> tuple[str, dict, list, dict]:
    insert_user(database_url, email=email, password="UserPassword!!!!!")
    assert login(app_client, email, "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate", headers=CSRF, json={"scope_type": "scenario", "scope_id": sid}
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id=f"f2-{email}", run_housekeeping=False)
    load = lambda v: json.loads(v) if isinstance(v, str) else v  # noqa: E731
    eng = _sa(database_url)
    with eng.connect() as conn:
        job = dict(
            conn.execute(
                text(
                    "SELECT status, error_code FROM public.worker_jobs "
                    "WHERE run_id = CAST(:r AS uuid) AND kind = 'orchestrate_scenario'"
                ),
                {"r": run_id},
            ).mappings().one()
        )
        nested = conn.execute(
            text("SELECT COUNT(*) FROM public.worker_jobs WHERE kind = :k"), {"k": KIND}
        ).scalar_one()
        rows = [
            {k: (load(v) if k in ('expected', 'actual', 'diff') else v) for k, v in dict(r).items()}
            for r in conn.execute(
                text(
                    "SELECT status, expected, actual, diff FROM public.test_results "
                    "WHERE run_id = CAST(:r AS uuid)"
                ),
                {"r": run_id},
            ).mappings().all()
        ]
        spec = load(
            conn.execute(
                text(
                    "SELECT assertion_spec FROM public.scripts WHERE scenario_id = CAST(:s AS uuid) "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"s": sid},
            ).scalar_one()
        ) or {}
    eng.dispose()
    assert nested == 0  # inline — never a child-of-child generate_script job
    job["spec"] = spec
    return run_id, job, rows, spec


def test_f2_reference_autogen_success(app_client, database_url, monkeypatch):
    """No ref code + same/absent reference_url → inline reference generate (target=reference)."""
    from rtb_backend.jobs import generate_script as gs

    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    set_llm_transport_override(
        FakeLlmTransport(response_text=json.dumps({"playwright_code": MIN_CODE}))
    )
    seen: dict = {}
    real = gs.run_generate_validation_loop

    def spy(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)

    monkeypatch.setattr(gs, "run_generate_validation_loop", spy)
    runner = _SeqRunner([REF_PAYLOAD])
    set_playwright_runner_override(runner)
    sid = _seed_ref_match(database_url, reference_url=None)
    try:
        _, job, rows, spec = _run_scenario(app_client, database_url, sid, "f2ok@example.com")
    finally:
        set_playwright_runner_override(None)
    # Deno L1574: callFn("agent-scripts", {scenario_id, target:"reference"}) — default validate.
    assert seen.get("target") == "reference"
    assert seen.get("force_skip") is False and seen.get("force_max_attempts") is None
    assert MIN_CODE in str(spec.get("__reference_playwright_code") or "")
    assert spec.get("__reference_generated_by") == "skill:llm"
    assert runner.calls == 2  # main + reference scrape
    assert job["status"] == "succeeded"
    assert rows
    for r in rows:
        assert r["expected"]["sql"]["source"] == "reference_script"
        assert r["expected"]["sql"]["ok"] is True
        assert r["expected"]["sql"]["error"] is None


def test_f2_reference_autogen_failure_rows(app_client, database_url, monkeypatch):
    """Ref gen fails → Deno refError path: main still scraped, ref scrape skipped,
    per-combo rows with sql.error = gen.error ("LLM_NO_CODE") and status fail."""
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    set_llm_transport_override(FakeLlmTransport(response_text="{}"))
    runner = _SeqRunner([REF_PAYLOAD])
    set_playwright_runner_override(runner)
    sid = _seed_ref_match(database_url, reference_url=None)
    try:
        _, job, rows, spec = _run_scenario(app_client, database_url, sid, "f2bad@example.com")
    finally:
        set_playwright_runner_override(None)
    assert not spec.get("__reference_playwright_code")
    assert runner.calls == 1  # main only — wantRef = isRef && !refError && refCode
    assert len(rows) >= 1  # never zero rows
    for r in rows:
        assert r["status"] == "fail"
        assert r["expected"]["sql"] == {
            "source": "reference_script",
            "ok": False,
            "error": "LLM_NO_CODE",
            "ran_without_filters": False,
        }
        assert r["expected"]["values"] == {}
        assert r["diff"] == {"error": "LLM_NO_CODE"}


def test_f2_reference_url_swap(app_client, database_url, monkeypatch):
    """reference_url ≠ url → swap main code URLs, save with __reference_generated_by=url_swap; no LLM."""
    _init(database_url, monkeypatch)
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    fake = FakeLlmTransport(response_text=json.dumps({"playwright_code": "SHOULD_NOT_USE"}))
    set_llm_transport_override(fake)
    runner = _SeqRunner([REF_PAYLOAD])
    set_playwright_runner_override(runner)
    sid = _seed_ref_match(database_url, reference_url="https://ref.example/r")
    try:
        _, job, rows, spec = _run_scenario(app_client, database_url, sid, "f2swap@example.com")
    finally:
        set_playwright_runner_override(None)
    assert fake.calls == []
    ref = str(spec.get("__reference_playwright_code") or "")
    assert "https://ref.example/r" in ref and "https://main.example/r" not in ref
    assert spec.get("__reference_generated_by") == "url_swap"
    # C5: Deno swaps the RAW saved code (L1567) — trailing newline preserved, not stripped.
    assert ref == (
        "export default async ({ page }) => { await page.goto('https://ref.example/r'); "
        "return { ok: true }; };\n"
    )
    assert "__reference_generated_at" not in spec  # Deno url_swap writes only these two keys
    assert runner.calls == 2
    assert job["status"] == "succeeded"


# ---------------------------------------------------------------------------
# C2 — zero-row safety net = Deno buildUnexecutedRows / pickUnexecutedStatus
# ---------------------------------------------------------------------------


def _seed_with_script(database_url: str) -> str:
    sid = _seed(database_url)
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO public.scripts (id, scenario_id, playwright_code, assertion_spec) "
                "VALUES (gen_random_uuid(), CAST(:s AS uuid), :c, '{}'::jsonb)"
            ),
            {"s": sid, "c": MIN_CODE},
        )
    eng.dispose()
    return sid


def _rows_and_run(database_url: str, run_id: str):
    load = lambda v: json.loads(v) if isinstance(v, str) else v  # noqa: E731
    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = [
            {k: (load(v) if k in ('expected', 'actual', 'diff') else v) for k, v in dict(r).items()}
            for r in conn.execute(
                text(
                    "SELECT status, expected, actual, diff, analysis FROM public.test_results "
                    "WHERE run_id = CAST(:r AS uuid)"
                ),
                {"r": run_id},
            ).mappings().all()
        ]
        run = conn.execute(
            text("SELECT status, summary FROM public.runs WHERE id = CAST(:r AS uuid)"),
            {"r": run_id},
        ).mappings().one()
    eng.dispose()
    return rows, run["status"], load(run["summary"]) or {}


def _start_run(app_client, database_url, sid: str, email: str) -> str:
    insert_user(database_url, email=email, password="UserPassword!!!!!")
    assert login(app_client, email, "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate", headers=CSRF, json={"scope_type": "scenario", "scope_id": sid}
    )
    assert r.status_code == 200
    return r.json()["run_id"]


def _assert_unexecuted(rows, *, status: str, error: str, category: str) -> None:
    assert len(rows) == 1
    r = rows[0]
    assert r["status"] == status
    assert r["expected"] == {
        "combo_id": None, "filter": None, "error": error, "reason": category, "unexecuted": True,
    }
    assert r["actual"]["execution"] == {
        "status": status, "failure_category": category, "error": error, "unexecuted": True,
    }
    assert r["diff"] == {"failure_category": category, "error": error, "unexecuted": True}
    assert r["analysis"] == f"Not executed: {category}"


def test_c2_job_hard_cap_writes_browserless_timeout_row(app_client, database_url, monkeypatch):
    from rtb_backend.jobs import orchestrate_exec as oe

    _init(database_url, monkeypatch)
    monkeypatch.setattr(oe, "playwright_job_hard_cap_s", lambda: 0.0)
    runner = _SeqRunner([REF_PAYLOAD])
    set_playwright_runner_override(runner)
    sid = _seed_with_script(database_url)
    run_id = _start_run(app_client, database_url, sid, "c2cap@example.com")
    try:
        assert run_worker_once(worker_id="c2cap", run_housekeeping=False)
    finally:
        set_playwright_runner_override(None)
    assert runner.calls == 0  # capped before Browserless
    rows, run_status, summary = _rows_and_run(database_url, run_id)
    _assert_unexecuted(rows, status="browserless_timeout", error="job_hard_cap",
                       category="browserless_timeout")
    # Scenario executed (timeout result row) — fail count preserved; lifecycle completed.
    assert summary["fail"] == 1 and run_status == "completed"


def test_c2_reaped_child_writes_row_outside_handler(app_client, database_url, monkeypatch):
    from rtb_backend.jobs.service import reclaim_stale_jobs

    _init(database_url, monkeypatch)
    sid = _seed_with_script(database_url)
    run_id = _start_run(app_client, database_url, sid, "c2reap@example.com")
    eng = _sa(database_url)
    with eng.begin() as conn:
        n = conn.execute(
            text(
                """
                UPDATE public.worker_jobs
                SET status='running', locked_by='dead-worker', locked_at=now(),
                    heartbeat_at = now() - interval '1 hour'
                WHERE run_id = CAST(:r AS uuid) AND kind='orchestrate_scenario'
                """
            ),
            {"r": run_id},
        ).rowcount
    eng.dispose()
    assert n == 1
    db = session_scope()
    try:
        assert reclaim_stale_jobs(db, lease_seconds=30) == 1
        db.commit()
    finally:
        db.close()
    rows, run_status, summary = _rows_and_run(database_url, run_id)
    _assert_unexecuted(rows, status="browserless_timeout", error="worker_lost",
                       category="browserless_timeout")
    assert run_status == "failed" and summary["fail"] == 1


def test_c2_generic_failure_pending_row_fails_run(app_client, database_url, monkeypatch):
    """Non-infra failure → Deno 'pending' unexecuted row; finalize (L336) → failed run."""
    from rtb_backend.jobs import orchestrate_exec as oe

    _init(database_url, monkeypatch)

    def boom(*_a, **_k):
        raise RuntimeError("simulated")

    monkeypatch.setattr(oe, "_load_canonical", boom)
    sid = _seed_with_script(database_url)
    run_id = _start_run(app_client, database_url, sid, "c2gen@example.com")
    assert run_worker_once(worker_id="c2gen", run_housekeeping=False)
    rows, run_status, summary = _rows_and_run(database_url, run_id)
    _assert_unexecuted(rows, status="pending", error="orchestrate_prepare_failed",
                       category="not_started")
    assert run_status == "failed"
    assert summary["pending"] == 1
