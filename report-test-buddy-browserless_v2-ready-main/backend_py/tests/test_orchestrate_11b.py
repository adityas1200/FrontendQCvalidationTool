"""#11b orchestrate child execution — shapes, breaker, slots, parent 409 exemption."""

from __future__ import annotations

import json
from decimal import Decimal
from uuid import uuid4

import pytest

from sqlalchemy import create_engine, text

from rtb_backend.artifacts.store import FakeArtifactStore, set_artifact_store_override
from rtb_backend.browserless.runner import RunnerResult
from rtb_backend.db import get_session_factory
from rtb_backend.jobs.orchestrate import (
    browserless_slots_for_suite_child,
    find_active_run_conflict,
)
from rtb_backend.jobs.playwright_runtime import set_playwright_runner_override
from rtb_backend.jobs.worker import run_worker_once
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
SECRET_PW = "UnitTestMstrPassword!!"
JS_MAIN = "export default async ({ page }) => ({ ok: true, result: { kpis: { revenue: 100 } } });"
JS_REF = "export default async ({ page }) => ({ ok: true, result: { kpis: { revenue: 100 } } });"


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _j(v):
    if isinstance(v, str):
        return json.loads(v)
    return v


class _CountingRunner:
    def __init__(self, payload=None, *, login_fail: bool = False):
        self.calls = 0
        self.last_wrapped = None
        self.wrapped_list: list[str] = []
        self.login_fail = login_fail
        self.payload = payload or {
            "data": {"ok": True, "result": {"kpis": {"revenue": 100}}}
        }

    def run(self, wrapped_code, *, abort_event=None, env=None):
        self.calls += 1
        self.last_wrapped = wrapped_code
        self.wrapped_list.append(wrapped_code)
        if self.login_fail:
            return RunnerResult(
                ok=True,
                payload={
                    "ok": False,
                    "error": "login failed: invalid credentials",
                    "extracted": {"ok": False, "error": "login failed"},
                },
                provider="browserless",
            )
        return RunnerResult(ok=True, payload=self.payload, provider="browserless")


class _MatrixRunner(_CountingRunner):
    """Return per-combo KPIs via results_by_id keyed by combo id."""

    def __init__(self, by_id: dict):
        super().__init__()
        self.by_id = by_id

    def run(self, wrapped_code, *, abort_event=None, env=None):
        self.calls += 1
        self.last_wrapped = wrapped_code
        self.wrapped_list.append(wrapped_code)
        return RunnerResult(
            ok=True,
            payload={
                "extracted": {
                    "ok": True,
                    "results_by_id": {
                        cid: {"values": vals} for cid, vals in self.by_id.items()
                    },
                }
            },
            provider="browserless",
        )


def _seed_report(
    database_url: str,
    *,
    scenarios: int = 1,
    with_script: bool = True,
    scen_type: str = "warehouse_match",
    with_ref_code: bool = False,
    sql_template: bool = False,
    combos: list[dict] | None = None,
    shared_cred: bool = True,
) -> dict:
    eng = _sa(database_url)
    out: dict = {}
    with eng.begin() as conn:
        ws = uuid4()
        cred = uuid4()
        rid = uuid4()
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'WS11b')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles
                  (id, name, username, password_secret_ref, login_url)
                VALUES (:id, 'C11b', 'mstr_user', :pw, 'https://login.example')
                """
            ),
            {"id": str(cred), "pw": SECRET_PW},
        )
        tpl = None
        conn.execute(
            text(
                """
                INSERT INTO public.reports
                  (id, name, url, workstream_id, credential_profile_id)
                VALUES (:id, 'R11b', 'https://report.example', :ws, :cred)
                """
            ),
            {"id": str(rid), "ws": str(ws), "cred": str(cred)},
        )
        if sql_template:
            tpl = uuid4()
            conn.execute(
                text(
                    """
                    INSERT INTO public.sql_templates (id, name, sql_text, report_id)
                    VALUES (:id, 'T11b', 'SELECT 1 AS revenue', :rid)
                    """
                ),
                {"id": str(tpl), "rid": str(rid)},
            )
            conn.execute(
                text(
                    """
                    UPDATE public.reports
                    SET default_sql_template_id = CAST(:tpl AS uuid)
                    WHERE id = CAST(:rid AS uuid)
                    """
                ),
                {"tpl": str(tpl), "rid": str(rid)},
            )
        sids = []
        for i in range(scenarios):
            sid = uuid4()
            sids.append(sid)
            conn.execute(
                text(
                    """
                    INSERT INTO public.scenarios
                      (id, title, report_id, type, status, criticality)
                    VALUES (:id, :t, :rid, :ty, 'active', 'high')
                    """
                ),
                {"id": str(sid), "t": f"S{i}", "rid": str(rid), "ty": scen_type},
            )
            if with_script:
                spec = {}
                if with_ref_code:
                    spec = {"__reference_playwright_code": JS_REF}
                conn.execute(
                    text(
                        """
                        INSERT INTO public.scripts
                          (id, scenario_id, playwright_code, assertion_spec,
                           credential_profile_id, sql_template_id)
                        VALUES
                          (gen_random_uuid(), :sid, :code, CAST(:spec AS jsonb), :cred, :tpl)
                        """
                    ),
                    {
                        "sid": str(sid),
                        "code": JS_MAIN,
                        "spec": json.dumps(spec),
                        "cred": str(cred) if shared_cred else None,
                        "tpl": str(tpl) if tpl else None,
                    },
                )
            if combos:
                for c in combos:
                    conn.execute(
                        text(
                            """
                            INSERT INTO public.scenario_filter_matrix
                              (id, scenario_id, label, filters)
                            VALUES (:id, :sid, :label, CAST(:filters AS jsonb))
                            """
                        ),
                        {
                            "id": str(c["id"]),
                            "sid": str(sid),
                            "label": c.get("label") or str(c["id"]),
                            "filters": json.dumps(c.get("filters") or {}),
                        },
                    )
        out = {
            "ws": str(ws),
            "cred": str(cred),
            "rid": str(rid),
            "sids": [str(s) for s in sids],
            "tpl": str(tpl) if tpl else None,
        }
    eng.dispose()
    return out


def test_parent_run_id_409_exemption(database_url, app_client):
    insert_user(database_url, email="p409@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=1, with_script=False)
    assert login(app_client, "p409@example.com", "UserPassword!!!!!").status_code == 200

    # Parent workstream run
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "workstream", "scope_id": tree["ws"]},
    )
    assert r.status_code == 200
    parent = r.json()["run_id"]

    db = get_session_factory()()
    try:
        # Without exemption → conflict against parent workstream
        assert find_active_run_conflict(db, "report", tree["rid"]) is not None
        # With parent_run_id exemption → ok
        assert (
            find_active_run_conflict(
                db, "report", tree["rid"], parent_run_id=parent, exclude_run_id=parent
            )
            is None
        )
        # Unrelated overlapping report run still 409 even with a parent id
        other = uuid4()
        db.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, summary, started_at)
                VALUES
                  (:id, 'report', CAST(:sid AS uuid), 'manual', 'running', '{}'::jsonb, now())
                """
            ),
            {"id": str(other), "sid": tree["rid"]},
        )
        db.commit()
        conflict = find_active_run_conflict(
            db, "report", tree["rid"], parent_run_id=parent, exclude_run_id=parent
        )
        assert conflict is not None
        assert conflict["id"] == str(other)
    finally:
        db.close()


def test_schedule_manual_and_comparator(app_client, database_url):
    insert_user(database_url, email="sched@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=1, with_script=False)
    assert login(app_client, "sched@example.com", "UserPassword!!!!!").status_code == 200
    sched = uuid4()
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.schedules
                  (id, scope_type, scope_id, cron, enabled, comparator)
                VALUES (:id, 'report', CAST(:sid AS uuid), '0 * * * *', true, 'gte')
                """
            ),
            {"id": str(sched), "sid": tree["rid"]},
        )
    eng.dispose()

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={
            "scope_type": "report",
            "scope_id": tree["rid"],
            "trigger_source": "schedule_manual",
            "schedule_id": str(sched),
            "comparator_override": "lte",
        },
    )
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT trigger_source, summary FROM public.runs WHERE id = CAST(:id AS uuid)"
            ),
            {"id": run_id},
        ).mappings().one()
        payload = conn.execute(
            text(
                "SELECT payload FROM public.worker_jobs WHERE run_id = CAST(:id AS uuid) LIMIT 1"
            ),
            {"id": run_id},
        ).scalar()
    eng.dispose()
    assert row["trigger_source"] == "schedule_manual"
    summary = _j(row["summary"])
    assert summary.get("schedule_id") == str(sched)
    assert summary.get("comparator") == "lte"  # body override wins
    p = _j(payload)
    assert p.get("comparator") == "lte"
    assert p.get("schedule_id") == str(sched)
    assert "password" not in json.dumps(p).lower() or "password" not in p


def test_orchestrate_report_creates_child_run(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="child@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=2, with_script=True)
    assert login(app_client, "child@example.com", "UserPassword!!!!!").status_code == 200
    runner = _CountingRunner()
    set_playwright_runner_override(runner)
    set_artifact_store_override(FakeArtifactStore())

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "workstream", "scope_id": tree["ws"]},
    )
    assert r.status_code == 200
    parent = r.json()["run_id"]

    # Drain orchestrate_report then scenario children
    for _ in range(8):
        if not run_worker_once(worker_id="w-child", run_housekeeping=False):
            break

    eng = _sa(database_url)
    with eng.connect() as conn:
        child_runs = conn.execute(
            text(
                """
                SELECT id::text, scope_type, scope_id::text, summary, status
                FROM public.runs
                WHERE scope_type = 'report'
                  AND summary->>'parent_run_id' = :p
                """
            ),
            {"p": parent},
        ).mappings().all()
        parent_jobs = conn.execute(
            text(
                """
                SELECT status, error_code FROM public.worker_jobs
                WHERE run_id = CAST(:p AS uuid) AND kind = 'orchestrate_report'
                """
            ),
            {"p": parent},
        ).mappings().all()
    eng.dispose()
    assert len(child_runs) == 1
    assert child_runs[0]["scope_id"] == tree["rid"]
    summary = _j(child_runs[0]["summary"])
    assert summary.get("parent_run_id") == parent
    assert summary.get("concurrency") == 1
    assert all(j["status"] == "succeeded" for j in parent_jobs)


def test_script_missing_shape(app_client, database_url, monkeypatch):
    """No script → inline autogen miss → Deno L1471–L1479 row shape (W3)."""
    from rtb_backend.jobs.orchestrate_exec import AUTOGEN_LLM_NO_CODE_MESSAGE
    from rtb_backend.llm.fake import FakeLlmTransport, set_llm_transport_override

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    set_llm_transport_override(FakeLlmTransport(response_text="{}"))  # LLM_NO_CODE, no network
    insert_user(database_url, email="miss@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=1, with_script=False)
    assert login(app_client, "miss@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id="w-miss", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT status, expected, actual, diff, criticality, severity, rank_score
                FROM public.test_results WHERE run_id = CAST(:r AS uuid)
                """
            ),
            {"r": run_id},
        ).mappings().one()
    eng.dispose()
    assert row["status"] == "fail"
    # Deno: insert({ status:"fail", expected:{error:"script_generation_failed"},
    #   actual:{error: gen.message || gen.error || "agent-scripts returned no code"},
    #   diff:null, criticality, severity }) — one row, no rank_score / screenshot.
    assert _j(row["expected"]) == {"error": "script_generation_failed"}
    assert _j(row["actual"]) == {"error": AUTOGEN_LLM_NO_CODE_MESSAGE}
    assert row["diff"] is None
    assert row["criticality"] == "high"
    assert row["severity"] == "high"
    assert row["rank_score"] is None


def test_scrape_fail_shape(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="scrape@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=1, with_script=True)
    assert login(app_client, "scrape@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(
        _CountingRunner(
            payload={
                "extracted": {"ok": False, "error": "extract failed", "result": {"kpis": {}}}
            }
        )
    )
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id="w-scrape", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT status, expected, actual, diff, rank_score FROM public.test_results "
                "WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": run_id},
        ).mappings().one()
    eng.dispose()
    assert row["status"] == "fail"
    exp, act, diff = _j(row["expected"]), _j(row["actual"]), _j(row["diff"])
    assert exp["source"] == "scrape"
    assert act["error"]
    assert diff["failure_category"] == "scrape_failed"
    assert row["rank_score"] is None


def test_pass_fail_reference_expected(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="ref@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url,
        scenarios=1,
        with_script=True,
        scen_type="reference_match",
        with_ref_code=True,
    )
    assert login(app_client, "ref@example.com", "UserPassword!!!!!").status_code == 200

    class _RefRunner:
        def __init__(self):
            self.calls = 0

        def run(self, wrapped_code, *, abort_event=None, env=None):
            self.calls += 1
            # main then ref — same KPIs → pass
            return RunnerResult(
                ok=True,
                payload={"data": {"ok": True, "result": {"kpis": {"revenue": 100}}}},
                provider="browserless",
            )

    runner = _RefRunner()
    set_playwright_runner_override(runner)
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={
            "scope_type": "scenario",
            "scope_id": tree["sids"][0],
            "comparator_override": "eq",
        },
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id="w-ref", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT status, expected, actual, criticality, severity, rank_score "
                "FROM public.test_results WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": run_id},
        ).mappings().one()
    eng.dispose()
    assert runner.calls == 2  # main + ref
    assert row["status"] == "pass"
    exp = _j(row["expected"])
    assert exp["source"] == "reference_script"
    assert exp["values"].get("revenue") == 100
    assert "resolved_sql" not in json.dumps(exp)
    assert row["criticality"] is None
    assert int(row["rank_score"]) == 0


def test_fail_reference_mismatch(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="reffail@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url,
        scenarios=1,
        with_script=True,
        scen_type="reference_match",
        with_ref_code=True,
    )
    assert login(app_client, "reffail@example.com", "UserPassword!!!!!").status_code == 200

    class _Mismatch:
        def __init__(self):
            self.n = 0

        def run(self, wrapped_code, *, abort_event=None, env=None):
            self.n += 1
            val = 100 if self.n == 1 else 50
            return RunnerResult(
                ok=True,
                payload={"data": {"ok": True, "result": {"kpis": {"revenue": val}}}},
                provider="browserless",
            )

    set_playwright_runner_override(_Mismatch())
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id="w-reffail", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT status, diff, criticality FROM public.test_results "
                "WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": run_id},
        ).mappings().one()
    eng.dispose()
    assert row["status"] == "fail"
    assert "revenue" in _j(row["diff"])
    assert row["criticality"] == "high"


def test_multi_combo_one_browserless_call(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    c1, c2 = str(uuid4()), str(uuid4())
    insert_user(database_url, email="mc@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url,
        scenarios=1,
        with_script=True,
        scen_type="reference_match",
        with_ref_code=True,
        combos=[
            {"id": c1, "label": "A", "filters": {"Region": "US"}},
            {"id": c2, "label": "B", "filters": {"Region": "EU"}},
        ],
    )
    assert login(app_client, "mc@example.com", "UserPassword!!!!!").status_code == 200
    runner = _MatrixRunner({c1: {"revenue": 10}, c2: {"revenue": 20}})
    set_playwright_runner_override(runner)
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id="w-mc", run_housekeeping=False)
    # main + ref = 2 calls, each with full matrix (not per-combo)
    assert runner.calls == 2
    assert "__filterCombinations" in (runner.wrapped_list[0] or "")
    assert c1 in (runner.wrapped_list[0] or "")
    assert c2 in (runner.wrapped_list[0] or "")
    eng = _sa(database_url)
    with eng.connect() as conn:
        n = conn.execute(
            text("SELECT count(*) FROM public.test_results WHERE run_id = CAST(:r AS uuid)"),
            {"r": run_id},
        ).scalar()
    eng.dispose()
    assert n == 2


@pytest.mark.parametrize(
    ("browser_value", "sql_value", "tolerance", "expected_status"),
    [
        (100, Decimal("100.00"), 0, "pass"),
        (110, Decimal("100.00"), 5, "fail"),
    ],
)
def test_warehouse_decimal_persists_rest_text_and_compares_like_deno(
    app_client, database_url, monkeypatch, browser_value, sql_value, tolerance, expected_status
):
    """Real orchestrate persistence path with a Snowflake-like Decimal result.

    Deno stores raw SQL values as REST text, then maps configured numeric KPIs through
    `toNum()` and compares using percentage tolerance. Python must do the same.
    """
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email=f"decimal-{browser_value}-{tolerance}@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=1, with_script=True, sql_template=True)
    assert login(app_client, f"decimal-{browser_value}-{tolerance}@example.com", "UserPassword!!!!!").status_code == 200
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text("UPDATE public.scripts SET assertion_spec = CAST(:spec AS jsonb) WHERE scenario_id = CAST(:sid AS uuid)"),
            {"sid": tree["sids"][0], "spec": json.dumps({"kpi_tolerances": {"revenue": {"value": tolerance, "unit": "pct", "op": "eq"}}})},
        )
    eng.dispose()
    set_playwright_runner_override(_CountingRunner({"data": {"ok": True, "result": {"kpis": {"revenue": browser_value}}}}))

    def _fake_wh(_db, **_kwargs):
        # This mirrors run_warehouse_sql after its connector-boundary normalizer.
        raw = format(sql_value, "f")
        return {"ok": True, "columns": ["revenue"], "rows": [{"revenue": raw}], "row_count": 1, "scalar": raw, "connector": "fake"}

    monkeypatch.setattr("rtb_backend.jobs.orchestrate_exec.run_warehouse_sql", _fake_wh)
    run_id = app_client.post(
        "/api/v1/orchestrate", headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    ).json()["run_id"]
    assert run_worker_once(worker_id="w-decimal", run_housekeeping=False)

    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(text("SELECT status, expected FROM public.test_results WHERE run_id = CAST(:r AS uuid)"), {"r": run_id}).mappings().one()
        run = conn.execute(text("SELECT status, summary FROM public.runs WHERE id = CAST(:r AS uuid)"), {"r": run_id}).mappings().one()
    eng.dispose()
    expected = _j(row["expected"])
    assert row["status"] == expected_status
    assert expected["row"]["revenue"] == format(sql_value, "f")
    assert expected["values"]["revenue"] == float(sql_value)
    # Current persisted lifecycle matches the existing Python finalizer; timing/finalization
    # parity differences are documented only in PROPOSED_FOR_MAYANK.md in this round.
    assert run["status"] == ("completed" if expected_status == "pass" else "failed")


def test_warehouse_error_one_combo_continues(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    c1, c2 = str(uuid4()), str(uuid4())
    insert_user(database_url, email="wh@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url,
        scenarios=1,
        with_script=True,
        sql_template=True,
        combos=[
            {"id": c1, "label": "OK", "filters": {"Region": "US"}},
            {"id": c2, "label": "BAD", "filters": {"Region": "EU"}},
        ],
    )
    assert login(app_client, "wh@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(
        _MatrixRunner({c1: {"revenue": 100}, c2: {"revenue": 200}})
    )

    # Deno parity (agent-orchestrate/index.ts:2277-2321): WHERE/filter_pairs come
    # from the report's FE↔BE key map; a combo with an unmapped filter fails.
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.scenario_filter_key_map (id, report_id, fe_label, be_column)
                VALUES (gen_random_uuid(), CAST(:rid AS uuid), 'Region', 'REGION')
                """
            ),
            {"rid": tree["rid"]},
        )
    eng.dispose()

    def _fake_wh(db, **kwargs):
        pairs = {p["be"]: p["value"] for p in kwargs.get("filter_pairs") or []}
        if pairs.get("REGION") == "EU":
            return {"ok": False, "error": "network_failed", "connector": "fake"}
        return {
            "ok": True,
            "columns": ["revenue"],
            "rows": [{"revenue": 100}],
            "row_count": 1,
            "connector": "fake",
        }

    monkeypatch.setattr(
        "rtb_backend.jobs.orchestrate_exec.run_warehouse_sql", _fake_wh
    )

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id="w-wh", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT status, expected FROM public.test_results
                WHERE run_id = CAST(:r AS uuid) ORDER BY expected->>'filter'
                """
            ),
            {"r": run_id},
        ).mappings().all()
    eng.dispose()
    assert len(rows) == 2
    by_filter = {_j(r["expected"]).get("filter"): r for r in rows}
    assert by_filter["OK"]["status"] == "pass"
    bad_exp = _j(by_filter["BAD"]["expected"])
    assert by_filter["BAD"]["status"] == "fail"
    assert bad_exp["source"] == "warehouse"
    assert bad_exp["sql"]["ok"] is False
    assert bad_exp["sql"]["error"] == "network_failed"
    assert "resolved_sql" not in json.dumps(bad_exp)


def test_login_words_inside_successful_values_do_not_block_same_profile_sibling(app_client, database_url, monkeypatch):
    """Deno classifier ignores KPI/table values and non-login URL paths when deciding auth."""
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="login-kpi@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=2, with_script=True)
    assert login(app_client, "login-kpi@example.com", "UserPassword!!!!!").status_code == 200
    runner = _CountingRunner({
        "data": {
            "ok": True,
            "result": {"kpis": {"Login Conversion": 12}, "url": "https://report.example/dossier/login-performance"},
            "values": {"Login diagnostic": "sign-in complete"},
        }
    })
    set_playwright_runner_override(runner)
    run = app_client.post(
        "/api/v1/orchestrate", headers=CSRF,
        json={"scope_type": "report", "scope_id": tree["rid"], "concurrency": 1},
    )
    assert run.status_code == 200
    run_id = run.json()["run_id"]
    assert run_worker_once(worker_id="w-login-word-1", run_housekeeping=False)
    assert run_worker_once(worker_id="w-login-word-2", run_housekeeping=False)
    assert runner.calls == 2
    eng = _sa(database_url)
    with eng.connect() as conn:
        summary = _j(conn.execute(text("SELECT summary FROM public.runs WHERE id = CAST(:r AS uuid)"), {"r": run_id}).scalar())
        jobs = conn.execute(text("SELECT status, error_code FROM public.worker_jobs WHERE run_id = CAST(:r AS uuid)"), {"r": run_id}).mappings().all()
    eng.dispose()
    assert summary.get("login_blocked_profiles") == []
    assert all(job["status"] == "succeeded" and job["error_code"] is None for job in jobs)


def test_login_breaker_across_workers(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="brk@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=2, with_script=True)
    assert login(app_client, "brk@example.com", "UserPassword!!!!!").status_code == 200
    runner = _CountingRunner(login_fail=True)
    set_playwright_runner_override(runner)

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={
            "scope_type": "report",
            "scope_id": tree["rid"],
            "concurrency": 1,
        },
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]

    # Force sequential workers (two separate claims)
    assert run_worker_once(worker_id="w-brk-1", run_housekeeping=False)
    calls_after_first = runner.calls
    assert calls_after_first >= 1

    eng = _sa(database_url)
    with eng.connect() as conn:
        summary = _j(
            conn.execute(
                text("SELECT summary FROM public.runs WHERE id = CAST(:r AS uuid)"),
                {"r": run_id},
            ).scalar()
        )
    eng.dispose()
    assert tree["cred"] in (summary.get("login_blocked_profiles") or [])

    assert run_worker_once(worker_id="w-brk-2", run_housekeeping=False)
    # Second scenario skipped Browserless (breaker)
    assert runner.calls == calls_after_first

    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT status, actual, diff FROM public.test_results
                WHERE run_id = CAST(:r AS uuid)
                """
            ),
            {"r": run_id},
        ).mappings().all()
        jobs = conn.execute(
            text(
                "SELECT payload FROM public.worker_jobs WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": run_id},
        ).scalars().all()
    eng.dispose()
    assert len(rows) == 2
    assert all(row["status"] == "auth_failure" for row in rows)
    for row in rows:
        act = _j(row["actual"])
        assert "login" in str(act.get("error") or "").lower() or act.get("error") == "login_blocked"
        assert "__rtb_login_blocked" not in json.dumps(act)
    for raw in jobs:
        blob = json.dumps(_j(raw)).lower()
        assert SECRET_PW.lower() not in blob
        assert "screenshot_b64" not in blob
        assert "playwright_code" not in blob


def test_warehouse_failure_does_not_stop_distinct_sibling_scenario(app_client, database_url, monkeypatch):
    """One scenario's warehouse failure remains local; its sibling still runs and passes."""
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="isolation@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=2, with_script=True, sql_template=True)
    assert login(app_client, "isolation@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(_CountingRunner({"data": {"ok": True, "result": {"kpis": {"revenue": 100}}}}))
    first, second = tree["sids"]

    def _fake_wh(_db, *, scenario_id, **_kwargs):
        if str(scenario_id) == first:
            return {"ok": False, "error": "network_failed", "connector": "fake"}
        return {"ok": True, "columns": ["revenue"], "rows": [{"revenue": 100}], "row_count": 1, "scalar": 100, "connector": "fake"}

    monkeypatch.setattr("rtb_backend.jobs.orchestrate_exec.run_warehouse_sql", _fake_wh)
    run = app_client.post("/api/v1/orchestrate", headers=CSRF, json={"scope_type": "report", "scope_id": tree["rid"], "concurrency": 1})
    assert run.status_code == 200
    run_id = run.json()["run_id"]
    assert run_worker_once(worker_id="w-isolate-1", run_housekeeping=False)
    assert run_worker_once(worker_id="w-isolate-2", run_housekeeping=False)

    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = conn.execute(text("SELECT scenario_id::text, status FROM public.test_results WHERE run_id = CAST(:r AS uuid)"), {"r": run_id}).mappings().all()
        jobs = conn.execute(text("SELECT payload, status, error_code FROM public.worker_jobs WHERE run_id = CAST(:r AS uuid) ORDER BY created_at"), {"r": run_id}).mappings().all()
    eng.dispose()
    by_scenario = {row["scenario_id"]: row["status"] for row in rows}
    assert by_scenario[first] == "fail"
    assert by_scenario[second] == "pass"
    assert all(job["status"] == "succeeded" and job["error_code"] is None for job in jobs)


def test_suite_main_ref_parallel_slots(monkeypatch):
    monkeypatch.delenv("SUITE_MAIN_REF_PARALLEL", raising=False)
    assert browserless_slots_for_suite_child() == 1
    monkeypatch.setenv("SUITE_MAIN_REF_PARALLEL", "true")
    assert browserless_slots_for_suite_child() == 2


def test_suite_main_ref_parallel_two_calls(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    monkeypatch.setenv("BROWSERLESS_CONCURRENT", "2")
    monkeypatch.setenv("SUITE_MAIN_REF_PARALLEL", "1")
    insert_user(database_url, email="par@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url,
        scenarios=1,
        with_script=True,
        scen_type="reference_match",
        with_ref_code=True,
    )
    assert login(app_client, "par@example.com", "UserPassword!!!!!").status_code == 200
    runner = _CountingRunner()
    set_playwright_runner_override(runner)
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    )
    assert r.status_code == 200
    eng = _sa(database_url)
    with eng.connect() as conn:
        payload = _j(
            conn.execute(
                text(
                    "SELECT payload FROM public.worker_jobs WHERE run_id = CAST(:r AS uuid)"
                ),
                {"r": r.json()["run_id"]},
            ).scalar()
        )
    eng.dispose()
    assert payload.get("browserless_slots") == 2
    assert run_worker_once(worker_id="w-par", run_housekeeping=False)
    assert runner.calls == 2


def test_no_analyze_heal_enqueued(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="nah@example.com", password="UserPassword!!!!!")
    tree = _seed_report(database_url, scenarios=1, with_script=True)
    assert login(app_client, "nah@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(
        _CountingRunner(
            payload={"extracted": {"ok": False, "error": "x"}}
        )
    )
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "scenario", "scope_id": tree["sids"][0]},
    )
    assert r.status_code == 200
    assert run_worker_once(worker_id="w-nah", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        kinds = [
            k
            for k in conn.execute(text("SELECT kind FROM public.worker_jobs")).scalars()
        ]
    eng.dispose()
    assert "analyze" not in kinds
    assert "heal" not in kinds
    assert "heal_script" not in kinds


def test_finalize_run_hook_exists():
    from rtb_backend.jobs.orchestrate import finalize_run

    assert callable(finalize_run)
