"""Scenario editor G1–G5 gaps + 7c latest results / sync / delete log."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="sc7c-user@example.com"):
    insert_user(
        database_url, email=email, password="CorrectHorseBattery!", role="user"
    )
    assert login(client, email, "CorrectHorseBattery!").status_code == 200


def _seed(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS 7c') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        r = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Screen 7c', 'https://example.invalid/7c', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r"] = str(r)
        # Second report in same workstream (G5 IDOR / same-report only)
        r2 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Screen 7c-b', 'https://example.invalid/7c-b', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r2"] = str(r2)
        for key, rid, title in (
            ("s", r, "Case 7c"),
            ("s2", r, "Case 7c-same-report"),
            ("s_other", r2, "Case other report"),
        ):
            sid = conn.execute(
                text(
                    """
                    INSERT INTO public.scenarios
                      (id, report_id, title, type, criticality, status, deferred)
                    VALUES
                      (gen_random_uuid(), :rid, :title, 'warehouse_match', 'medium', 'active', false)
                    RETURNING id
                    """
                ),
                {"rid": str(rid), "title": title},
            ).scalar_one()
            ids[key] = str(sid)
        cred = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, login_url, username, password_secret_ref)
                VALUES (gen_random_uuid(), 'Cred 7c', 'https://login.invalid', 'u', 'ref-fake')
                RETURNING id
                """
            )
        ).scalar_one()
        ids["cred"] = str(cred)
        wh = conn.execute(
            text(
                """
                INSERT INTO public.warehouse_connectors (id, name, kind, password_secret_ref)
                VALUES (gen_random_uuid(), 'WH 7c', 'postgres', 'wh-ref-fake')
                RETURNING id
                """
            )
        ).scalar_one()
        ids["wh"] = str(wh)
    eng.dispose()
    return ids


# --- G1 ---


def test_g1_main_script_put_preserves_reference(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="g1a@example.com")
    put0 = app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={
            "playwright_code": "await page.goto('/main');",
            "assertion_spec": {
                "kpis": ["a"],
                "__reference_playwright_code": "await page.goto('/ref');",
            },
            "update_reference_code": True,
        },
        headers=CSRF,
    )
    assert put0.status_code == 200
    put1 = app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={
            "playwright_code": "await page.goto('/main2');",
            "assertion_spec": {"kpis": ["b"], "__reference_playwright_code": "STALE"},
        },
        headers=CSRF,
    )
    assert put1.status_code == 200
    spec = put1.json()["assertion_spec"]
    assert spec["__reference_playwright_code"] == "await page.goto('/ref');"
    assert put1.json()["playwright_code"].startswith("await page.goto('/main2')")


def test_g1_tolerance_save_preserves_reference(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="g1b@example.com")
    app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={
            "playwright_code": "main()",
            "assertion_spec": {
                "kpis": ["Sales"],
                "__reference_playwright_code": "ref()",
                "kpi_tolerances": {"Sales": {"value": 1, "unit": "pct", "op": "eq"}},
            },
            "update_reference_code": True,
        },
        headers=CSRF,
    )
    r = app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={
            "assertion_spec": {
                "kpis": ["Sales"],
                "kpi_tolerances": {"Sales": {"value": 5, "unit": "pct", "op": "eq"}},
                "__reference_playwright_code": "SHOULD_NOT_WIN",
            },
        },
        headers=CSRF,
    )
    assert r.status_code == 200
    assert r.json()["assertion_spec"]["__reference_playwright_code"] == "ref()"
    assert r.json()["assertion_spec"]["kpi_tolerances"]["Sales"]["value"] == 5
    assert r.json()["playwright_code"] == "main()"


def test_g1_reference_save_preserves_main(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="g1c@example.com")
    app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={
            "playwright_code": "KEEP_MAIN",
            "assertion_spec": {"__reference_playwright_code": "old_ref"},
            "update_reference_code": True,
        },
        headers=CSRF,
    )
    r = app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={
            "assertion_spec": {"__reference_playwright_code": "new_ref"},
            "update_reference_code": True,
        },
        headers=CSRF,
    )
    assert r.status_code == 200
    assert r.json()["playwright_code"] == "KEEP_MAIN"
    assert r.json()["assertion_spec"]["__reference_playwright_code"] == "new_ref"


# --- G4 ---


def test_g4_report_binds_reuses_patch_and_audits(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="g4@example.com")
    # Missing warehouse → same FK path as screens PATCH (invalid_input)
    bad = app_client.patch(
        f"/api/v1/scenarios/{ids['s']}/report-binds",
        json={"warehouse_connector_id": str(uuid4())},
        headers=CSRF,
    )
    assert bad.status_code == 400
    assert bad.json() == {"error": "invalid_input"}

    ok = app_client.patch(
        f"/api/v1/scenarios/{ids['s']}/report-binds",
        json={"warehouse_connector_id": ids["wh"], "credential_profile_id": ids["cred"]},
        headers=CSRF,
    )
    assert ok.status_code == 200
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT warehouse_connector_id::text, credential_profile_id::text
                FROM public.reports WHERE id = CAST(:r AS uuid)
                """
            ),
            {"r": ids["r"]},
        ).mappings().one()
        assert row["warehouse_connector_id"] == ids["wh"]
        assert row["credential_profile_id"] == ids["cred"]
        audit = conn.execute(
            text(
                """
                SELECT action, target_type, meta::text AS meta
                FROM public.admin_audit_log
                WHERE action = 'report.binds'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
        assert audit["target_type"] == "reports"
        assert "ref-fake" not in audit["meta"]
        assert "password" not in audit["meta"].lower()
        assert ids["wh"] in audit["meta"]
        assert ids["cred"] in audit["meta"]
    eng.dispose()


# --- G5 ---


def test_g5_filter_apply_same_report_audit_and_idor(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="g5@example.com")
    created = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/filter-matrix",
        json={"label": "EU", "filters": {"Region": "EU"}},
        headers=CSRF,
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    # Even with scope=workstream, only same-report scenarios are targeted
    applied = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/filter-matrix/apply",
        json={"scope": "workstream", "combo_id": cid},
        headers=CSRF,
    )
    assert applied.status_code == 200
    body = applied.json()
    assert body["targets"] == 1  # s2 only, not s_other
    assert body["inserted"] == 1

    eng = _sa(database_url)
    with eng.connect() as conn:
        n_same = conn.execute(
            text(
                "SELECT count(*)::int FROM public.scenario_filter_matrix WHERE scenario_id = CAST(:s AS uuid)"
            ),
            {"s": ids["s2"]},
        ).scalar_one()
        n_other = conn.execute(
            text(
                "SELECT count(*)::int FROM public.scenario_filter_matrix WHERE scenario_id = CAST(:s AS uuid)"
            ),
            {"s": ids["s_other"]},
        ).scalar_one()
        assert n_same == 1
        assert n_other == 0
        audit = conn.execute(
            text(
                """
                SELECT action, meta->>'inserted' AS inserted, meta->>'targets' AS targets
                FROM public.admin_audit_log
                WHERE action = 'filter_matrix.apply'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
        assert audit["inserted"] == "1"
        assert audit["targets"] == "1"
    eng.dispose()

    # IDOR: combo from s under other-report scenario → 404
    idor = app_client.post(
        f"/api/v1/scenarios/{ids['s_other']}/filter-matrix/apply",
        json={"scope": "report", "combo_id": cid},
        headers=CSRF,
    )
    assert idor.status_code == 404
    assert idor.json() == {"error": "not_found"}


# --- 7c ---


def _seed_run_result(database_url: str, scenario_id: str, *, secret_in_analysis: bool = False) -> dict[str, str]:
    eng = _sa(database_url)
    out: dict[str, str] = {}
    with eng.begin() as conn:
        run = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, summary, started_at, finished_at)
                VALUES (
                  gen_random_uuid(), 'scenario', CAST(:sid AS uuid), 'completed',
                  CAST(:sum AS jsonb), now(), now()
                )
                RETURNING id
                """
            ),
            {
                "sid": scenario_id,
                "sum": json.dumps({"pass": 1, "fail": 0, "pending": 0, "total": 1}),
            },
        ).scalar_one()
        out["run"] = str(run)
        analysis = "password=supersecret ok" if secret_in_analysis else "ok"
        res = conn.execute(
            text(
                """
                INSERT INTO public.test_results (
                  id, run_id, scenario_id, status, actual, expected, diff, analysis, screenshot_url
                ) VALUES (
                  gen_random_uuid(), CAST(:run AS uuid), CAST(:sid AS uuid), 'pass',
                  CAST(:act AS jsonb), CAST(:exp AS jsonb), CAST(:diff AS jsonb),
                  :analysis, 'https://xxx.supabase.co/storage/v1/object/sign/x?token=abc'
                )
                RETURNING id
                """
            ),
            {
                "run": str(run),
                "sid": scenario_id,
                "act": json.dumps({"Revenue": 100, "password": "nope"}),
                "exp": json.dumps({"Revenue": 100}),
                "diff": json.dumps({}),
                "analysis": analysis,
            },
        ).scalar_one()
        out["result"] = str(res)
    eng.dispose()
    return out


def test_7c_latest_results_view_and_detail_masking(app_client, database_url):
    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"], secret_in_analysis=True)
    _login(app_client, database_url, email="7c-view@example.com")

    lst = app_client.get(f"/api/v1/scenarios/{ids['s']}/latest-results?days=30")
    assert lst.status_code == 200
    items = lst.json()["items"]
    assert items
    assert "actual" not in items[0]
    assert "expected" not in items[0]
    assert items[0]["has_screenshot"] is True
    assert items[0]["screenshot_available"] is False
    assert items[0]["screenshot_url"] is None

    detail = app_client.get(
        f"/api/v1/scenarios/{ids['s']}/results/{seeded['result']}"
    )
    assert detail.status_code == 200
    body = detail.json()
    assert "password" not in str(body.get("actual"))
    assert body["actual"]["Revenue"] == 100
    assert "***" in (body.get("analysis") or "")
    assert "supersecret" not in (body.get("analysis") or "")

    # IDOR: other scenario → 404
    idor = app_client.get(
        f"/api/v1/scenarios/{ids['s2']}/results/{seeded['result']}"
    )
    assert idor.status_code == 404


def test_h1_push_key_map_workstream(app_client, database_url):
    """H1: DB-only push to same-workstream reports; IDOR unknown report → 404."""
    ids = _seed(database_url)
    _login(app_client, database_url, email="h1-keymap@example.com")
    created = app_client.post(
        f"/api/v1/screens/{ids['r']}/filter-key-map",
        json={"fe_label": "Region", "be_column": "region"},
        headers=CSRF,
    )
    assert created.status_code == 201

    pushed = app_client.post(
        f"/api/v1/screens/{ids['r']}/filter-key-map/push-workstream",
        headers=CSRF,
    )
    assert pushed.status_code == 200
    body = pushed.json()
    assert body["targets"] >= 1  # r2 in same workstream
    assert body["written"] >= 1

    eng = _sa(database_url)
    with eng.connect() as conn:
        n = conn.execute(
            text(
                """
                SELECT count(*)::int FROM public.scenario_filter_key_map
                WHERE report_id = CAST(:r AS uuid) AND fe_label = 'Region'
                """
            ),
            {"r": ids["r2"]},
        ).scalar_one()
        assert n == 1
        audit = conn.execute(
            text(
                """
                SELECT action, meta->>'targets' AS targets, meta->>'inserted' AS inserted
                FROM public.admin_audit_log
                WHERE action = 'filter_key_map.push_workstream'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
        assert int(audit["targets"]) >= 1
    eng.dispose()

    idor = app_client.post(
        f"/api/v1/screens/{uuid4()}/filter-key-map/push-workstream",
        headers=CSRF,
    )
    assert idor.status_code == 404
    assert idor.json() == {"error": "not_found"}


def test_h2_delete_shared_run_keeps_other_scenario(app_client, database_url):
    """H2: (a) run removed only when empty; (b) shared run keeps other scenario results; (c) preview matches."""
    ids = _seed(database_url)
    eng = _sa(database_url)
    with eng.begin() as conn:
        run = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, summary, started_at, finished_at)
                VALUES (
                  gen_random_uuid(), 'report', CAST(:rid AS uuid), 'completed',
                  CAST(:sum AS jsonb), now(), now()
                ) RETURNING id
                """
            ),
            {
                "rid": ids["r"],
                "sum": json.dumps({"pass": 2, "fail": 0, "pending": 0, "total": 2}),
            },
        ).scalar_one()
        run_id = str(run)
        res_a = conn.execute(
            text(
                """
                INSERT INTO public.test_results (id, run_id, scenario_id, status, actual, expected)
                VALUES (gen_random_uuid(), CAST(:run AS uuid), CAST(:sid AS uuid), 'pass',
                        CAST(:act AS jsonb), CAST(:exp AS jsonb))
                RETURNING id
                """
            ),
            {
                "run": run_id,
                "sid": ids["s"],
                "act": json.dumps({"a": 1}),
                "exp": json.dumps({"a": 1}),
            },
        ).scalar_one()
        res_b = conn.execute(
            text(
                """
                INSERT INTO public.test_results (id, run_id, scenario_id, status, actual, expected)
                VALUES (gen_random_uuid(), CAST(:run AS uuid), CAST(:sid AS uuid), 'pass',
                        CAST(:act AS jsonb), CAST(:exp AS jsonb))
                RETURNING id
                """
            ),
            {
                "run": run_id,
                "sid": ids["s2"],
                "act": json.dumps({"b": 1}),
                "exp": json.dumps({"b": 1}),
            },
        ).scalar_one()
        res_a, res_b = str(res_a), str(res_b)
    eng.dispose()

    _login(app_client, database_url, email="h2-del@example.com")
    preview = app_client.get(
        f"/api/v1/scenarios/{ids['s']}/results/{res_a}/delete-preview"
    )
    assert preview.status_code == 200
    assert preview.json()["results_to_remove"] == 1
    assert preview.json()["runs_to_remove"] == 0
    assert preview.json()["remaining_on_run"] == 1

    deleted = app_client.delete(
        f"/api/v1/scenarios/{ids['s']}/results/{res_a}", headers=CSRF
    )
    assert deleted.status_code == 200
    assert deleted.json()["results_deleted"] == 1
    assert deleted.json()["runs_deleted"] == 0
    assert deleted.json()["results_deleted"] == preview.json()["results_to_remove"]
    assert deleted.json()["runs_deleted"] == preview.json()["runs_to_remove"]

    eng = _sa(database_url)
    with eng.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*)::int FROM public.runs WHERE id = CAST(:id AS uuid)"),
                {"id": run_id},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*)::int FROM public.test_results WHERE id = CAST(:id AS uuid)"
                ),
                {"id": res_b},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*)::int FROM public.test_results WHERE id = CAST(:id AS uuid)"
                ),
                {"id": res_a},
            ).scalar_one()
            == 0
        )
    eng.dispose()

    # Now delete the last result → run goes away
    preview2 = app_client.get(
        f"/api/v1/scenarios/{ids['s2']}/results/{res_b}/delete-preview"
    )
    assert preview2.json()["runs_to_remove"] == 1
    deleted2 = app_client.delete(
        f"/api/v1/scenarios/{ids['s2']}/results/{res_b}", headers=CSRF
    )
    assert deleted2.json()["runs_deleted"] == 1
    eng = _sa(database_url)
    with eng.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*)::int FROM public.runs WHERE id = CAST(:id AS uuid)"),
                {"id": run_id},
            ).scalar_one()
            == 0
        )
    eng.dispose()


def test_results_sync_keeps_json_http_values_and_rejects_inprocess_unknown_objects(app_client, database_url):
    """HTTP result sync remains JSON-compatible; direct non-JSON models become 422.

    `actual`/`expected`/`diff` originate in an HTTP JSON body, so UUIDs are strings and
    decimal/date objects cannot arrive from the browser. Test the direct model boundary too:
    an unsupported object must be rejected during validation, not fail later as a 500 JSONB
    persistence error.
    """
    from decimal import Decimal
    from pydantic import ValidationError
    from rtb_backend.scenarios.schemas import ResultsSyncRow

    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"])
    _login(app_client, database_url, email="typed-sync@example.com")
    response = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/results/sync",
        json={
            "run_id": seeded["run"],
            "rows": [{
                "id": seeded["result"],
                "status": "pass",
                "actual": {"decimal_as_json_number": 10.25, "nested": ["2026-12-14"]},
                "expected": {"id_like_string": str(uuid4())},
                "diff": {},
            }],
        },
        headers=CSRF,
    )
    assert response.status_code == 200

    # Direct/in-process callers can supply Decimal; it is accepted and serialized by the
    # shared codec as fixed-point text rather than failing inside the service write.
    row = ResultsSyncRow(status="pass", actual={"n": Decimal("10.250")})
    assert row.actual == {"n": Decimal("10.250")}
    with pytest.raises(ValidationError) as exc:
        ResultsSyncRow(status="pass", actual={"unsupported": object()})
    assert "invalid_input" in str(exc.value)


def test_h3_sync_updates_runs_summary_parity(app_client, database_url):
    """H3: same txn updates runs.summary pass/fail/total (allowlisted) like resultSync.ts:63–65."""
    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"])
    _login(app_client, database_url, email="h3-sync@example.com")
    sync = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/results/sync",
        json={
            "run_id": seeded["run"],
            "expected_status": "completed",
            "expected_summary": {"pass": 1, "fail": 0, "pending": 0, "total": 1},
            "rows": [
                {
                    "id": seeded["result"],
                    "status": "fail",
                    "actual": {"Revenue": 1},
                    "expected": {"Revenue": 2},
                    "diff": {},
                    "analysis": "Updated from explicit Sync",
                }
            ],
        },
        headers=CSRF,
    )
    assert sync.status_code == 200
    assert sync.json()["summary"]["pass"] == 0
    assert sync.json()["summary"]["fail"] == 1
    assert sync.json()["summary"]["total"] == 1
    assert sync.json()["status"] == "completed"
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT status, summary::text AS summary
                FROM public.runs WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": seeded["run"]},
        ).mappings().one()
        assert row["status"] == "completed"
        summary = json.loads(row["summary"])
        assert summary["pass"] == 0
        assert summary["fail"] == 1
        assert summary["total"] == 1
        # allowlist: no non-allowlisted junk required; password never present
        assert "password" not in row["summary"].lower()
    eng.dispose()


def test_7c_sync_and_delete_log(app_client, database_url):
    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"])
    _login(app_client, database_url, email="7c-sync@example.com")

    sync = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/results/sync",
        json={
            "run_id": seeded["run"],
            "expected_status": "completed",
            "expected_summary": {"pass": 1, "fail": 0, "pending": 0, "total": 1},
            "rows": [
                {
                    "id": seeded["result"],
                    "status": "fail",
                    "actual": {"Revenue": 50},
                    "expected": {"Revenue": 100},
                    "diff": {"Revenue": "mismatch"},
                    "analysis": "Updated from explicit Sync",
                }
            ],
        },
        headers=CSRF,
    )
    assert sync.status_code == 200
    assert sync.json()["updated"] == 1
    assert sync.json()["summary"]["fail"] >= 1

    preview = app_client.get(
        f"/api/v1/scenarios/{ids['s']}/results/{seeded['result']}/delete-preview"
    )
    assert preview.status_code == 200
    assert preview.json()["results_to_remove"] == 1
    assert preview.json()["runs_to_remove"] == 1

    deleted = app_client.delete(
        f"/api/v1/scenarios/{ids['s']}/results/{seeded['result']}",
        headers=CSRF,
    )
    assert deleted.status_code == 200
    assert deleted.json()["runs_deleted"] == 1
    assert deleted.json()["results_deleted"] == preview.json()["results_to_remove"]

    eng = _sa(database_url)
    with eng.connect() as conn:
        n_res = conn.execute(
            text("SELECT count(*)::int FROM public.test_results WHERE id = CAST(:id AS uuid)"),
            {"id": seeded["result"]},
        ).scalar_one()
        n_run = conn.execute(
            text("SELECT count(*)::int FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": seeded["run"]},
        ).scalar_one()
        assert n_res == 0
        assert n_run == 0
        audit = conn.execute(
            text(
                """
                SELECT action, meta->>'results_deleted' AS rd, meta->>'runs_deleted' AS rund
                FROM public.admin_audit_log
                WHERE action = 'results.delete_log'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
        assert audit["rd"] == "1"
        assert audit["rund"] == "1"
    eng.dispose()


@pytest.mark.parametrize(
    "method,path_tmpl,body",
    [
        ("POST", "/api/v1/scenarios/{s}/results/sync", {"run_id": None, "rows": []}),
        ("DELETE", "/api/v1/scenarios/{s}/results/{rid}", None),
    ],
)
def test_h4_unauth_401(app_client, database_url, method, path_tmpl, body):
    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"])
    path = path_tmpl.format(s=ids["s"], rid=seeded["result"])
    payload = body
    if body and body.get("run_id") is None:
        payload = {**body, "run_id": seeded["run"]}
    kwargs = {"headers": CSRF}
    if payload is not None and method != "DELETE":
        kwargs["json"] = payload
    r = app_client.request(method, path, **kwargs)
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized"}


@pytest.mark.parametrize(
    "method,path_tmpl,body",
    [
        ("POST", "/api/v1/scenarios/{s}/results/sync", {"run_id": None, "rows": []}),
        ("DELETE", "/api/v1/scenarios/{s}/results/{rid}", None),
    ],
)
def test_h4_csrf_403(app_client, database_url, method, path_tmpl, body):
    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"])
    _login(app_client, database_url, email=f"h4-csrf-{method.lower()}@example.com")
    path = path_tmpl.format(s=ids["s"], rid=seeded["result"])
    payload = body
    if body and body.get("run_id") is None:
        payload = {**body, "run_id": seeded["run"]}
    kwargs = {}
    if payload is not None and method != "DELETE":
        kwargs["json"] = payload
    r = app_client.request(method, path, **kwargs)
    assert r.status_code == 403


def test_h4_idor_and_unknown_404(app_client, database_url):
    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"])
    _login(app_client, database_url, email="h4-idor@example.com")
    # another scenario's result_id
    assert (
        app_client.get(
            f"/api/v1/scenarios/{ids['s2']}/results/{seeded['result']}"
        ).status_code
        == 404
    )
    assert (
        app_client.delete(
            f"/api/v1/scenarios/{ids['s2']}/results/{seeded['result']}",
            headers=CSRF,
        ).status_code
        == 404
    )
    # unknown ids
    missing = str(uuid4())
    assert (
        app_client.get(
            f"/api/v1/scenarios/{ids['s']}/results/{missing}"
        ).status_code
        == 404
    )
    assert (
        app_client.get(
            f"/api/v1/scenarios/{missing}/latest-results"
        ).status_code
        == 404
    )


def test_h4_sync_oversize_no_echo(app_client, database_url):
    ids = _seed(database_url)
    seeded = _seed_run_result(database_url, ids["s"])
    _login(app_client, database_url, email="h4-size@example.com")
    marker = "OVERSIZE_SECRET_MARKER_9f3a"
    huge = {"x": marker + ("y" * (2 * 1024 * 1024))}
    bad = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/results/sync",
        json={
            "run_id": seeded["run"],
            "rows": [{"status": "pass", "actual": huge}],
        },
        headers=CSRF,
    )
    assert bad.status_code == 400
    assert bad.json()["error"] in ("invalid_input", "validation_failed")
    assert marker not in bad.text
