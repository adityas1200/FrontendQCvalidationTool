from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import create_engine, text

from rtb_backend.dashboard.combo import distinct_latest_per_combo, scenario_overall_status
from rtb_backend.runs.sanitize import (
    SUMMARY_ALLOWLIST,
    allowlist_summary,
    mask_secrets_in_text,
    sanitize_payload,
    sanitize_text,
    screenshot_view,
)
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
FIXTURE = Path(__file__).parent / "fixtures" / "dashboard_parity.json"
FORBIDDEN_SNIPPETS = ("password", "password_hash", "supabase.co", "arn:secret", "screenshotb64")


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="view@example.com"):
    insert_user(database_url, email=email, password="CorrectHorseBattery!", role="user")
    assert login(client, email, "CorrectHorseBattery!").status_code == 200


def _seed(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'View WS') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        r1 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'View Report', 'https://example.invalid/v', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r1"] = str(r1)
        r2 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Other Report', 'https://example.invalid/o', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r2"] = str(r2)

        s_pass = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'View Pass', 'high', false)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s_fail = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'View Fail', 'medium', false)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s_pend = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'View Pending', 'low', false)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s_other = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Other Scope', 'low', false)
                RETURNING id
                """
            ),
            {"rid": str(r2)},
        ).scalar_one()
        ids.update(
            {
                "s_pass": str(s_pass),
                "s_fail": str(s_fail),
                "s_pend": str(s_pend),
                "s_other": str(s_other),
            }
        )

        # No filter-matrix rows for simple cases: empty combos → overall from result rows
        # (same path as dashboard fixture s-pass / s-fail).

        run_done = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, status, trigger_source, started_at, finished_at, summary)
                VALUES (
                  gen_random_uuid(), 'report', :rid, 'completed', 'manual', now(), now(),
                  CAST(:sum AS jsonb)
                )
                RETURNING id
                """
            ),
            {
                "rid": str(r1),
                "sum": json.dumps(
                    {
                        "pass": 1,
                        "fail": 1,
                        "pending": 0,
                        "total": 2,
                        "password": "leak",
                        "extra_secret": "nope",
                    }
                ),
            },
        ).scalar_one()
        ids["run_done"] = str(run_done)

        run_running = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, status, trigger_source, started_at)
                VALUES (gen_random_uuid(), 'scenario', :sid, 'running', 'manual', now())
                RETURNING id
                """
            ),
            {"sid": str(s_pass)},
        ).scalar_one()
        ids["run_running"] = str(run_running)

        run_other = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, status, trigger_source, started_at, finished_at)
                VALUES (gen_random_uuid(), 'report', :rid, 'completed', 'manual', now(), now())
                RETURNING id
                """
            ),
            {"rid": str(r2)},
        ).scalar_one()
        ids["run_other"] = str(run_other)

        tr_pass = conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, diff, analysis,
                   screenshot_url, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'pass',
                  '{"kpi": 1, "password": "x"}'::jsonb,
                  '{"kpi": 1, "api_key": "y"}'::jsonb,
                  '{"kpi": 0}'::jsonb,
                  'all good',
                  '/screenshot/local-demo.png',
                  now()
                )
                RETURNING id
                """
            ),
            {"run": str(run_done), "sid": str(s_pass)},
        ).scalar_one()
        ids["tr_pass"] = str(tr_pass)

        tr_fail = conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, analysis,
                   screenshot_url, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'fail',
                  '{"kpi": 2}'::jsonb,
                  '{"kpi": 9}'::jsonb,
                  'mismatch',
                  'https://xyz.supabase.co/storage/v1/object/sign/bucket/x?token=abc',
                  now()
                )
                RETURNING id
                """
            ),
            {"run": str(run_done), "sid": str(s_fail)},
        ).scalar_one()
        ids["tr_fail"] = str(tr_fail)

        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'pass',
                  '{}'::jsonb, '{}'::jsonb, now()
                )
                """
            ),
            {"run": str(run_other), "sid": str(s_other)},
        )
    eng.dispose()
    return ids


def _assert_no_secrets(payload) -> None:
    blob = json.dumps(payload, default=str).lower()
    for snip in FORBIDDEN_SNIPPETS:
        assert snip not in blob, f"forbidden snippet {snip!r} in response"


def test_auth_matrix_runs_and_status(app_client, database_url):
    r = app_client.get("/api/v1/runs")
    assert r.status_code == 401
    r = app_client.get("/api/v1/tests/status")
    assert r.status_code == 401
    r = app_client.get("/api/v1/execution-locks")
    assert r.status_code == 401

    insert_user(
        database_url,
        email="mcp@example.com",
        password="CorrectHorseBattery!",
        role="user",
        must_change_password=True,
    )
    assert login(app_client, "mcp@example.com", "CorrectHorseBattery!").status_code == 200
    assert app_client.get("/api/v1/runs").status_code == 403

    _login(app_client, database_url, email="ok@example.com")
    assert app_client.get("/api/v1/runs").status_code == 200
    assert app_client.get("/api/v1/tests/status").status_code == 200
    assert app_client.get("/api/v1/execution-locks").status_code == 200


def test_run_scope_scenarios_are_read_only_deno_pending_stub_source(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="scope-view@example.com")

    report = app_client.get(f"/api/v1/runs/{ids['run_done']}/scope-scenarios")
    assert report.status_code == 200
    body = report.json()
    assert body["scope_type"] == "report"
    assert {s["id"] for s in body["items"]} == {ids["s_pass"], ids["s_fail"], ids["s_pend"]}
    _assert_no_secrets(body)

    scenario = app_client.get(f"/api/v1/runs/{ids['run_running']}/scope-scenarios")
    assert scenario.status_code == 200
    assert [s["id"] for s in scenario.json()["items"]] == [ids["s_pass"]]

    # Endpoint never writes pending test_results: it is only the RunDetail UI source.
    eng = _sa(database_url)
    with eng.connect() as conn:
        before = conn.execute(text("SELECT count(*) FROM public.test_results WHERE run_id = CAST(:r AS uuid)"), {"r": ids["run_running"]}).scalar_one()
    eng.dispose()
    assert before == 0


def test_run_scope_scenarios_workstream_and_deferred_exclusion(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="scope-workstream@example.com")
    eng = _sa(database_url)
    with eng.begin() as conn:
        run = conn.execute(
            text("""
                INSERT INTO public.runs (id, scope_type, scope_id, status, trigger_source, started_at)
                VALUES (gen_random_uuid(), 'workstream', CAST(:ws AS uuid), 'running', 'manual', now())
                RETURNING id
            """),
            {"ws": ids["ws"]},
        ).scalar_one()
        conn.execute(text("UPDATE public.scenarios SET deferred = true WHERE id = CAST(:id AS uuid)"), {"id": ids["s_pend"]})
    eng.dispose()
    got = app_client.get(f"/api/v1/runs/{run}/scope-scenarios")
    assert got.status_code == 200
    assert {s["id"] for s in got.json()["items"]} == {ids["s_pass"], ids["s_fail"], ids["s_other"]}
    _assert_no_secrets(got.json())


def test_runs_scope_rules_and_counts(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url)

    only_type = app_client.get("/api/v1/runs", params={"scope_type": "report"})
    assert only_type.status_code == 400
    assert only_type.json()["error"] == "invalid_input"

    only_id = app_client.get("/api/v1/runs", params={"scope_id": ids["r1"]})
    assert only_id.status_code == 400
    assert only_id.json()["error"] == "invalid_input"

    unscoped = app_client.get("/api/v1/runs", params={"limit": 100})
    assert unscoped.status_code == 200
    body = unscoped.json()
    assert body["truncated"] in (True, False)
    assert body["limit"] == 100
    run_ids = {x["id"] for x in body["items"]}
    assert ids["run_done"] in run_ids
    assert ids["run_other"] in run_ids

    scoped = app_client.get(
        "/api/v1/runs",
        params={"scope_type": "report", "scope_id": ids["r1"]},
    )
    assert scoped.status_code == 200
    scoped_ids = {x["id"] for x in scoped.json()["items"]}
    assert ids["run_done"] in scoped_ids
    assert ids["run_other"] not in scoped_ids  # cross-scope leakage

    done = next(x for x in body["items"] if x["id"] == ids["run_done"])
    assert done["result_counts"]["pass"] == 1
    assert done["result_counts"]["fail"] == 1
    assert done["result_counts"]["total"] == 2
    # List must not embed per-result rows (counts are derived aggregates only).
    assert "results" not in done
    assert "actual" not in done
    assert set(done["summary"].keys()) <= SUMMARY_ALLOWLIST
    assert "password" not in (done["summary"] or {})


def test_result_counts_use_derived_status_and_scenario_cases(app_client, database_url):
    """Checks column: KPI-derived status + one count per scenario (not per combo row)."""
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'Counts WS') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Counts Report', 'https://example.invalid/c', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        s_stale = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Stale Fail Now Pass', 'high', false)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        s_combo = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Multi Combo Fail', 'medium', false)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        s_empty = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Empty Extraction', 'low', false)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        s_bookkeeping = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Bookkeeping Only', 'medium', false)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        s_blocked = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Login Blocked Pending', 'high', false)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        run = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, status, trigger_source, started_at, finished_at)
                VALUES (gen_random_uuid(), 'report', :rid, 'completed', 'manual', now(), now())
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        ids["run"] = str(run)
        # assertion_spec so Checks ignores expected-only diagnostics (FE Run Detail parity).
        conn.execute(
            text(
                """
                INSERT INTO public.scripts (id, scenario_id, playwright_code, assertion_spec)
                VALUES (
                  gen_random_uuid(), :sid, 'export default async () => ({})',
                  '{"kpis": ["Blink TRx"], "kpi_tolerances": {"Blink TRx": {"value": 0, "unit": "pct", "op": "eq"}}}'::jsonb
                )
                """
            ),
            {"sid": str(s_bookkeeping)},
        )
        # Stored status=fail but payloads match → derived pass (Checks must not stay fail).
        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'fail',
                  '{"values": {"TRx Total": 10}}'::jsonb,
                  '{"values": {"TRx Total": 10}}'::jsonb,
                  now()
                )
                """
            ),
            {"run": str(run), "sid": str(s_stale)},
        )
        # Two combo rows for one scenario — Checks counts the scenario once.
        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, created_at)
                VALUES
                  (
                    gen_random_uuid(), :run, :sid, 'fail',
                    '{"values": {"kpi": 1}}'::jsonb,
                    '{"values": {"kpi": 9}}'::jsonb,
                    now()
                  ),
                  (
                    gen_random_uuid(), :run, :sid, 'fail',
                    '{"values": {"kpi": 1}}'::jsonb,
                    '{"values": {"kpi": 8}}'::jsonb,
                    now() + interval '1 second'
                  )
                """
            ),
            {"run": str(run), "sid": str(s_combo)},
        )
        # Non-canonical stored status must not inflate fail.
        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'empty_extraction',
                  '{}'::jsonb, '{}'::jsonb, now()
                )
                """
            ),
            {"run": str(run), "sid": str(s_empty)},
        )
        # Matching configured KPI + expected-only bookkeeping must count as pass.
        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'fail',
                  '{"values": {"Blink TRx": 341, "kpis_read": "6/14", "script_version": "v1"}}'::jsonb,
                  '{"values": {"Blink TRx": 341}}'::jsonb,
                  now()
                )
                """
            ),
            {"run": str(run), "sid": str(s_bookkeeping)},
        )
        # Stored pending + payload error → fail (FE Run Detail parity for Checks).
        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'pending',
                  '{"values": {}}'::jsonb,
                  '{"error": "login_blocked", "values": {}}'::jsonb,
                  now()
                )
                """
            ),
            {"run": str(run), "sid": str(s_blocked)},
        )
    eng.dispose()

    _login(app_client, database_url, email="counts-derive@example.com")
    listed = app_client.get("/api/v1/runs", params={"limit": 100})
    assert listed.status_code == 200
    row = next(x for x in listed.json()["items"] if x["id"] == ids["run"])
    assert row["result_counts"] == {"pass": 2, "fail": 2, "pending": 1, "total": 5}

    # Results list status for the stale row must also be pass (same derivation).
    results = app_client.get(f"/api/v1/runs/{ids['run']}/results")
    assert results.status_code == 200
    by_title = {x["scenario_title"]: x["status"] for x in results.json()["items"]}
    assert by_title["Stale Fail Now Pass"] == "pass"
    assert by_title["Empty Extraction"] == "pending"
    assert by_title["Login Blocked Pending"] == "fail"

    # Batch assertion-specs: one round-trip for the run (FE Run Detail parity).
    specs = app_client.get(f"/api/v1/runs/{ids['run']}/assertion-specs")
    assert specs.status_code == 200
    body = specs.json()
    assert body["run_id"] == ids["run"]
    assert isinstance(body["specs"], dict)
    # Bookkeeping scenario has a coded script with kpi_tolerances.
    bookkeeping_specs = [
        v for v in body["specs"].values()
        if isinstance(v, dict) and "Blink TRx" in (v.get("kpi_tolerances") or {})
    ]
    assert bookkeeping_specs, "expected Blink TRx tolerance from seeded script"


def test_run_results_omit_payloads_and_strip_secrets(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url)

    listed = app_client.get(f"/api/v1/runs/{ids['run_done']}/results")
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert items
    assert "actual" not in items[0]
    assert "expected" not in items[0]
    _assert_no_secrets(listed.json())

    detail = app_client.get(f"/api/v1/runs/{ids['run_done']}/results/{ids['tr_fail']}")
    assert detail.status_code == 200
    d = detail.json()
    assert d["actual"] == {"kpi": 9}
    assert d["expected"] == {"kpi": 2}
    assert d["has_screenshot"] is True
    assert d["screenshot_available"] is False
    assert d["screenshot_url"] is None
    _assert_no_secrets(d)

    local = app_client.get(f"/api/v1/runs/{ids['run_done']}/results/{ids['tr_pass']}")
    assert local.status_code == 200
    lp = local.json()
    # K6: never hand raw/legacy paths; non-key legacy → expired status
    assert lp["has_screenshot"] is True
    assert lp["screenshot_available"] is False
    assert lp["screenshot_url"] is None
    assert lp["screenshot_status"] == "screenshot_expired"
    # Seeded expected had password; actual had api_key — strip only, keep KPI values.
    assert lp["expected"] == {"kpi": 1}
    assert lp["actual"] == {"kpi": 1}
    assert "password" not in json.dumps(lp["expected"])
    assert "api_key" not in json.dumps(lp["actual"])


def test_screenshot_view_helper_never_returns_supabase():
    out = screenshot_view("https://abc.supabase.co/storage/v1/object/sign/x?token=1")
    assert out["has_screenshot"] is True
    assert out["screenshot_available"] is False
    assert out["screenshot_url"] is None
    assert out["screenshot_status"] == "screenshot_expired"
    signed = screenshot_view(
        "https://cdn.example.invalid/shot.png?X-Amz-Signature=deadbeef&X-Amz-Credential=x"
    )
    assert signed["has_screenshot"] is True
    assert signed["screenshot_available"] is False
    assert signed["screenshot_url"] is None
    assert signed["screenshot_status"] == "screenshot_expired"


def test_summary_allowlist_exact_keys():
    assert SUMMARY_ALLOWLIST == frozenset(
        {
            "pass",
            "fail",
            "pending",
            "total",
            "error",
            "errors",
            "failed_reports",
            "reports",
            "child_count",
            "cancelled",
            "cancelled_from",
            "in_progress",
            "source",
            "created_by",
            "parent_run_id",
            "concurrency",
            "schedule_id",
            "comparator",
        }
    )
    cleaned = allowlist_summary(
        {
            "pass": 1,
            "fail": 0,
            "password": "leak",
            "extra": "drop-me",
            "parent_run_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "reports": {
                "r1": {"status": "pass", "name": "A", "password": "no", "secret": "no"}
            },
        }
    )
    assert cleaned == {
        "pass": 1,
        "fail": 0,
        "parent_run_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "reports": {"r1": {"status": "pass", "name": "A"}},
    }


def test_mask_secrets_in_error_text():
    samples = {
        "conn": "db failed postgresql://rtb:s3cret@127.0.0.1:55432/rtb",
        "pwd": "login failed password=SuperSecret123!",
        "tok": "upstream token=eyJhbGciOiJIUzI1NiJ9.aaa.bbb",
        "bearer": "Authorization: Bearer abcdef.ghij.klmn",
        "aws": "creds AKIAYYYYYYYYYYYYYYYY used",  # AKIA + 16 alnum
        "jwt": "bad eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIn0.signaturehere",
        "key": "warehouse api_key=sk-live-999",
    }
    aws_id = "AKIAYYYYYYYYYYYYYYYY"
    assert len(aws_id) == 20
    for label, raw in samples.items():
        masked = mask_secrets_in_text(raw)
        assert masked is not None
        assert "s3cret" not in masked, label
        assert "SuperSecret123" not in masked, label
        assert "sk-live-999" not in masked, label
        assert aws_id not in masked, label
        assert "Bearer abcdef" not in masked, label
        assert "***" in masked, label

    asia = "ASIAABCDEFGHIJKLMNOP"  # ASIA + 16
    assert len(asia) == 20
    summary = allowlist_summary(
        {
            "error": "connect postgresql://u:p@host/db password=x",
            "errors": ["token=abc123", {"message": "Bearer deadbeef.token.here"}],
            "reports": {
                "r1": {
                    "status": "failed",
                    "error": f"api_key=leak {asia}",
                }
            },
        }
    )
    blob = json.dumps(summary)
    assert "password=x" not in blob
    assert "token=abc123" not in blob
    assert "api_key=leak" not in blob
    assert asia not in blob
    assert "postgresql://u:p@" not in blob
    assert "***" in blob

    payload = sanitize_payload(
        {"error": "password=Hidden", "kpi": 1, "password": "drop"}
    )
    assert payload == {"error": "password=***", "kpi": 1}
    assert sanitize_text("pwd=Nope") == "pwd=***"


def test_execution_locks(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url)
    r = app_client.get("/api/v1/execution-locks")
    assert r.status_code == 200
    body = r.json()
    active_ids = {x["id"] for x in body["activeRuns"]}
    assert ids["run_running"] in active_ids
    assert ids["run_done"] not in active_ids
    assert body["scenarioReport"].get(ids["s_pass"]) == ids["r1"]


def test_screens_runs_reuses_shared_result_counts(app_client, database_url):
    """Screens list_runs delegates to runs.service — same SQL result_counts shape."""
    ids = _seed(database_url)
    _login(app_client, database_url, email="screens-reuse@example.com")
    screen = app_client.get(
        f"/api/v1/screens/{ids['r1']}/runs",
        params={"scope_type": "report", "scope_id": ids["r1"]},
    )
    assert screen.status_code == 200
    shared = app_client.get(
        "/api/v1/runs",
        params={"scope_type": "report", "scope_id": ids["r1"]},
    )
    assert shared.status_code == 200
    s_items = {x["id"]: x for x in screen.json()["items"]}
    r_items = {x["id"]: x for x in shared.json()["items"]}
    assert ids["run_done"] in s_items
    assert s_items[ids["run_done"]]["result_counts"] == r_items[ids["run_done"]]["result_counts"]
    assert set(s_items[ids["run_done"]]["summary"].keys()) <= SUMMARY_ALLOWLIST


def test_status_filter_parity_with_combo_helper(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url)

    # Fixture overall buckets match dashboard helper (same as FE parity test).
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for sid_key, expected in fixture["expected_overall"].items():
        ordered = sorted(
            fixture["results_by_scenario"][sid_key],
            key=lambda r: (r["created_at"], r["id"]),
            reverse=True,
        )
        latest = distinct_latest_per_combo(ordered).get(sid_key, [])
        combos = fixture["combos_by_scenario"][sid_key]
        assert scenario_overall_status(latest, combos) == expected

    pass_list = app_client.get("/api/v1/tests/status", params={"status": "pass"})
    assert pass_list.status_code == 200
    titles = {x["title"] for x in pass_list.json()["items"]}
    assert "View Pass" in titles
    assert "View Fail" not in titles
    assert "View Pending" not in titles

    fail_list = app_client.get("/api/v1/tests/status", params={"status": "fail"})
    assert {x["title"] for x in fail_list.json()["items"]} >= {"View Fail"}

    pend_list = app_client.get("/api/v1/tests/status", params={"status": "pending"})
    assert "View Pending" in {x["title"] for x in pend_list.json()["items"]}

    combos = app_client.get(f"/api/v1/tests/status/{ids['s_fail']}/combos")
    assert combos.status_code == 200
    assert combos.json()["overall_status"] == "fail"
    _assert_no_secrets(combos.json())


def test_empty_db_and_not_found(app_client, database_url):
    _login(app_client, database_url)
    assert app_client.get("/api/v1/runs").json()["items"] == []
    assert app_client.get("/api/v1/tests/status").json()["items"] == []
    assert app_client.get("/api/v1/runs/00000000-0000-0000-0000-000000000001").status_code == 404
    assert (
        app_client.get(
            "/api/v1/tests/status/00000000-0000-0000-0000-000000000001/combos"
        ).status_code
        == 404
    )


def test_progress_endpoint(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url)
    r = app_client.get(f"/api/v1/runs/{ids['run_done']}/progress")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "completed"
    assert body["result_counts_by_status"]["total"] == 2


def test_brand_parent_rolls_up_child_report_results(app_client, database_url):
    """Workstream fan-out stores results on child report runs — parent must surface them."""
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) "
                "VALUES (gen_random_uuid(), 'Brand Parent WS') RETURNING id"
            )
        ).scalar_one()
        report = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Geography Details', 'https://example.invalid/g', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        scenario = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'Geography Details Grid', 'medium', false)
                RETURNING id
                """
            ),
            {"rid": str(report)},
        ).scalar_one()
        parent = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, started_at, summary)
                VALUES (
                  gen_random_uuid(), 'workstream', :ws, 'manual', 'running', now(),
                  jsonb_build_object('child_count', 1, 'in_progress', true)
                )
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        child = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, started_at, finished_at, summary)
                VALUES (
                  gen_random_uuid(), 'report', :rid, 'manual', 'completed', now(), now(),
                  jsonb_build_object('parent_run_id', CAST(:pid AS text), 'pass', 1, 'fail', 0, 'total', 1)
                )
                RETURNING id
                """
            ),
            {"rid": str(report), "pid": str(parent)},
        ).scalar_one()
        tr = conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, created_at)
                VALUES (
                  gen_random_uuid(), :run, :sid, 'pass',
                  '{"values": {"Geography Details": {"rows": [{"Key": "A", "NBRx Total": "1"}]}}}'::jsonb,
                  '{"values": {"Geography Details": {"rows": [{"Key": "A", "NBRx Total": "1"}]}}}'::jsonb,
                  now()
                )
                RETURNING id
                """
            ),
            {"run": str(child), "sid": str(scenario)},
        ).scalar_one()
    eng.dispose()

    _login(app_client, database_url, email="brand-rollup@example.com")
    parent_id = str(parent)
    detail = app_client.get(f"/api/v1/runs/{parent_id}")
    assert detail.status_code == 200
    assert detail.json()["result_counts"] == {"pass": 1, "fail": 0, "pending": 0, "total": 1}

    results = app_client.get(f"/api/v1/runs/{parent_id}/results")
    assert results.status_code == 200
    items = results.json()["items"]
    assert len(items) == 1
    assert items[0]["scenario_title"] == "Geography Details Grid"
    assert items[0]["status"] == "pass"
    assert items[0]["run_id"] == str(child)

    one = app_client.get(f"/api/v1/runs/{parent_id}/results/{tr}")
    assert one.status_code == 200
    assert one.json()["status"] == "pass"
