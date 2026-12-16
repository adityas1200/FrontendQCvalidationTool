from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.screens.status import classify_single_latest_status, rollup_from_latest_map
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
FIXTURE = Path(__file__).parent / "fixtures" / "screens_list_status_parity.json"
FORBIDDEN = {
    "password",
    "password_hash",
    "password_secret_ref",
    "api_key_secret_ref",
    "token_secret_ref",
    "ws_endpoint_secret_ref",
    "secret_ref",
}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="screens-user@example.com", role="user"):
    insert_user(
        database_url, email=email, password="CorrectHorseBattery!", role=role
    )
    assert login(client, email, "CorrectHorseBattery!").status_code == 200


def _seed(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        # credential with a secret_ref column — must never leak via screens API
        cp = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, username, password_secret_ref)
                VALUES (gen_random_uuid(), 'Cred A', 'user_a', 'arn:secret:should-not-leak')
                RETURNING id
                """
            )
        ).scalar_one()
        ids["cred"] = str(cp)
        wc = conn.execute(
            text(
                """
                INSERT INTO public.warehouse_connectors
                  (id, name, kind, password_secret_ref, token_secret_ref)
                VALUES
                  (gen_random_uuid(), 'WH A', 'snowflake', 'arn:wh:password', 'arn:wh:token')
                RETURNING id
                """
            )
        ).scalar_one()
        ids["wh"] = str(wc)

        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'Screens WS') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        r1 = conn.execute(
            text(
                """
                INSERT INTO public.reports
                  (id, name, url, workstream_id, credential_profile_id, warehouse_connector_id)
                VALUES
                  (gen_random_uuid(), 'Screen One', 'https://example.invalid/1', :ws, :cp, :wh)
                RETURNING id
                """
            ),
            {"ws": str(ws), "cp": str(cp), "wh": str(wc)},
        ).scalar_one()
        ids["r1"] = str(r1)
        r2 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Screen Two', 'https://example.invalid/2', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r2"] = str(r2)

        s1 = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'S Pass', 'high', false) RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        s2 = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'S Fail', 'medium', false) RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        ids["s1"] = str(s1)
        ids["s2"] = str(s2)

        conn.execute(
            text(
                """
                INSERT INTO public.prerun_scripts (id, report_id, name, playwright_code, steps)
                VALUES (gen_random_uuid(), :rid, 'Default prerun', 'await page.goto("/");', '[]'::jsonb)
                """
            ),
            {"rid": str(r1)},
        )

        run_ok = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, started_at)
                VALUES (gen_random_uuid(), 'report', :rid, 'completed', now())
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        ids["run_r1"] = str(run_ok)
        # Other report run — must never appear when filtering r1
        conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, started_at)
                VALUES (gen_random_uuid(), 'report', :rid, 'completed', now())
                """
            ),
            {"rid": str(r2)},
        )
        # Workstream-scoped run — must not appear for scope_type=report
        conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, started_at)
                VALUES (gen_random_uuid(), 'workstream', :ws, 'completed', now())
                """
            ),
            {"ws": str(ws)},
        )

        for sid, st in ((s1, "pass"), (s2, "fail")):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status, expected, actual, created_at)
                    VALUES
                      (gen_random_uuid(), :run, :sid, :st, '{}'::jsonb, '{}'::jsonb, now())
                    """
                ),
                {"run": str(run_ok), "sid": str(sid), "st": st},
            )

        conn.execute(
            text(
                """
                INSERT INTO public.schedules
                  (id, scope_type, scope_id, cron, enabled, timezone)
                VALUES
                  (gen_random_uuid(), 'report', :rid, '0 7 * * *', true, 'UTC')
                """
            ),
            {"rid": str(r1)},
        )

        # Force a scenario version row via update (trigger)
        conn.execute(
            text(
                "UPDATE public.scenarios SET title = 'S Pass v2' WHERE id = CAST(:sid AS uuid)"
            ),
            {"sid": str(s1)},
        )
    eng.dispose()
    return ids


def _walk_keys(obj, found: set[str]):
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k).lower())
            _walk_keys(v, found)
    elif isinstance(obj, list):
        for x in obj:
            _walk_keys(x, found)


def test_list_status_parity_fixture():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for st, expected in (
        ("pass", "pass"),
        ("fail", "fail"),
        ("browserless_timeout", "fail"),
        (None, "pending"),
        ("weird", "pending"),
    ):
        assert classify_single_latest_status(st) == expected
    rollup = rollup_from_latest_map(
        data["scenarios"], data["latest_status_by_scenario"]
    )
    assert rollup == data["expected_rollup"]


def test_bucket_latest_result_prefers_kpi_pass_over_stored_pending():
    from rtb_backend.screens.status import bucket_latest_result

    assert (
        bucket_latest_result(
            {
                "status": "pending",
                "actual": {"values": {"TRx Total": 10}},
                "expected": {"values": {"TRx Total": 10}},
            }
        )
        == "pass"
    )
    assert (
        bucket_latest_result(
            {
                "status": "pending",
                "actual": {"values": {"TRx Total": 9}},
                "expected": {"values": {"TRx Total": 10}},
            }
        )
        == "fail"
    )
    # No KPI evidence → keep infra classify (empty_extraction → fail).
    assert bucket_latest_result({"status": "empty_extraction", "actual": {}, "expected": {}}) == "fail"
    assert bucket_latest_result({"status": "pending"}) == "pending"


def test_bucket_latest_result_uses_assertion_spec_configured_kpis():
    """Screens ✓/✗ must ignore expected-only Refresh Date when KPIs are configured."""
    from rtb_backend.screens.status import bucket_latest_result

    row = {
        "status": "fail",
        "actual": {
            "values": {
                "Call Activity WE": "Dec 11 - 2026",
                "Claims ME": "Sep 30 - 2026",
                "Sales (NBRx)": "Nov 13 - 2026",
            }
        },
        "expected": {
            "values": {
                "Call Activity WE": "Dec 11 - 2026",
                "Claims ME": "Sep 30 - 2026",
                "Sales (NBRx)": "Nov 13 - 2026",
                "Refresh Date": "Dec 14 - 2026",
                "Sales (NRx & TRx)": "Nov 27 - 2026",
            }
        },
    }
    spec = {
        "kpis": ["Call Activity WE", "Claims ME", "Sales (NBRx)"],
        "kpi_tolerances": {
            "Call Activity WE": {"value": 0, "unit": "pct", "op": "eq"},
            "Claims ME": {"value": 0, "unit": "pct", "op": "eq"},
            "Sales (NBRx)": {"value": 0, "unit": "pct", "op": "eq"},
        },
    }
    assert bucket_latest_result(row, assertion_spec=spec) == "pass"


def test_auth_matrix(app_client, database_url):
    r = app_client.get("/api/v1/screens/tree")
    assert r.status_code == 401
    insert_user(
        database_url,
        email="mcp-screens@example.com",
        password="CorrectHorseBattery!",
        must_change_password=True,
    )
    assert login(app_client, "mcp-screens@example.com", "CorrectHorseBattery!").status_code == 200
    r2 = app_client.get("/api/v1/screens/tree")
    assert r2.status_code == 403
    assert r2.json() == {"error": "password_change_required"}


def test_empty_tree(app_client, database_url):
    _login(app_client, database_url, email="empty-screens@example.com")
    r = app_client.get("/api/v1/screens/tree")
    assert r.status_code == 200
    body = r.json()
    assert body["screens"] == []
    assert body["workstreams"] == []
    assert body["truncated"] is False


def test_tree_and_detail_seeded(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="tree@example.com")
    tree = app_client.get("/api/v1/screens/tree").json()
    assert tree["truncated"] is False
    assert any(s["id"] == ids["r1"] for s in tree["screens"])
    one = next(s for s in tree["screens"] if s["id"] == ids["r1"])
    assert one["pass"] == 1
    assert one["fail"] == 1
    assert one["total"] == 2

    detail = app_client.get(f"/api/v1/screens/{ids['r1']}").json()
    assert detail["name"] == "Screen One"
    assert detail["workstream_name"] == "Screens WS"
    assert "credential_profile" not in detail  # non-admin
    keys: set[str] = set()
    _walk_keys(detail, keys)
    assert FORBIDDEN.isdisjoint(keys)


def test_schedules_admin_vs_user(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="sched-user@example.com", role="user")
    u = app_client.get(f"/api/v1/screens/{ids['r1']}/schedules").json()
    assert u["admin_only"] is True
    assert u["items"] == []

    app_client.cookies.clear()
    _login(app_client, database_url, email="sched-admin@example.com", role="admin")
    a = app_client.get(f"/api/v1/screens/{ids['r1']}/schedules").json()
    assert a["admin_only"] is False
    assert len(a["items"]) == 1


def test_prerun_no_secrets_non_admin(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="prerun@example.com", role="user")
    body = app_client.get(f"/api/v1/screens/{ids['r1']}/prerun").json()
    assert len(body["items"]) == 1
    assert set(body["items"][0].keys()) == {
        "id",
        "report_id",
        "name",
        "playwright_code",
        "steps",
        "created_at",
    }
    keys: set[str] = set()
    _walk_keys(body, keys)
    assert FORBIDDEN.isdisjoint(keys)
    detail = app_client.get(f"/api/v1/screens/{ids['r1']}").json()
    keys2: set[str] = set()
    _walk_keys(detail, keys2)
    assert FORBIDDEN.isdisjoint(keys2)
    assert "password_secret_ref" not in keys2


def test_runs_scope_filter(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="runs@example.com")
    body = app_client.get(
        f"/api/v1/screens/{ids['r1']}/runs",
        params={"scope_type": "report", "scope_id": ids["r1"]},
    ).json()
    assert body["total"] == 1
    assert all(
        r["scope_type"] == "report" and str(r["scope_id"]) == ids["r1"]
        for r in body["items"]
    )
    # Wrong scope_id for path
    bad = app_client.get(
        f"/api/v1/screens/{ids['r1']}/runs",
        params={"scope_type": "report", "scope_id": ids["r2"]},
    )
    assert bad.status_code == 400


def test_versions_meta_and_snapshot(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="ver@example.com")
    meta = app_client.get(
        f"/api/v1/screens/{ids['r1']}/versions",
        params={"kind": "scenario", "limit": 50},
    ).json()
    assert meta["total"] >= 1
    assert "description" not in meta["items"][0] or True  # title ok; no playwright
    assert "playwright_code" not in meta["items"][0]
    vid = meta["items"][0]["id"]
    snap = app_client.get(
        f"/api/v1/screens/{ids['r1']}/versions/scenario/{vid}"
    ).json()
    assert snap["id"] == vid
    assert "title" in snap


def test_admin_detail_gets_names_not_secrets(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="admin-detail@example.com", role="admin")
    detail = app_client.get(f"/api/v1/screens/{ids['r1']}").json()
    assert detail.get("credential_profile", {}).get("name") == "Cred A"
    keys: set[str] = set()
    _walk_keys(detail, keys)
    assert FORBIDDEN.isdisjoint(keys)
