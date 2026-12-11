"""Scenario editor 7a — F1 matrix + F3/F4 checks."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="sc7a-user@example.com", role="user"):
    insert_user(
        database_url, email=email, password="CorrectHorseBattery!", role=role
    )
    assert login(client, email, "CorrectHorseBattery!").status_code == 200


def _seed_two_scenarios(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS 7a') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        r = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Screen 7a', 'https://example.invalid/7a', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r"] = str(r)
        r2 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Screen 7a-b', 'https://example.invalid/7ab', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r2"] = str(r2)
        s1 = conn.execute(
            text(
                """
                INSERT INTO public.scenarios
                  (id, report_id, title, description, type, criticality, status, deferred)
                VALUES
                  (gen_random_uuid(), :rid, 'Case Alpha', 'desc-a', 'warehouse_match',
                   'high', 'active', false)
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["s1"] = str(s1)
        s2 = conn.execute(
            text(
                """
                INSERT INTO public.scenarios
                  (id, report_id, title, description, type, criticality, status, deferred)
                VALUES
                  (gen_random_uuid(), :rid, 'Case Beta', 'desc-b', 'reference_match',
                   'medium', 'active', false)
                RETURNING id
                """
            ),
            {"rid": str(r2)},
        ).scalar_one()
        ids["s2"] = str(s2)
        conn.execute(
            text(
                """
                UPDATE public.scenarios
                SET title = 'Case Alpha v2', description = 'desc-a-v2'
                WHERE id = CAST(:sid AS uuid)
                """
            ),
            {"sid": str(s1)},
        )
        ver = conn.execute(
            text(
                """
                SELECT id FROM public.scenario_versions
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY version DESC LIMIT 1
                """
            ),
            {"sid": str(s1)},
        ).scalar_one()
        ids["v1"] = str(ver)
    eng.dispose()
    return ids


# --- F1: auth / CSRF / 404 matrix ---

_GET_PATHS = [
    "/api/v1/scenarios/{s1}",
    "/api/v1/scenarios/{s1}/scenario-versions",
    "/api/v1/scenarios/{s1}/scenario-versions/{v1}",
    "/api/v1/scenarios/{s1}/delete-preview",
]

_MUTATE = [
    ("PATCH", "/api/v1/scenarios/{s1}", {"title": "X"}),
    ("POST", "/api/v1/scenarios/{s1}/duplicate", None),
    ("DELETE", "/api/v1/scenarios/{s2}", None),
]


@pytest.mark.parametrize("path_tmpl", _GET_PATHS)
def test_f1_unauth_401_get(app_client, database_url, path_tmpl):
    ids = _seed_two_scenarios(database_url)
    path = path_tmpl.format(**ids)
    r = app_client.get(path)
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized"}


@pytest.mark.parametrize("method,path_tmpl,body", _MUTATE)
def test_f1_unauth_401_mutate(app_client, database_url, method, path_tmpl, body):
    """CSRF is checked before auth; send header so unauth surfaces as 401."""
    ids = _seed_two_scenarios(database_url)
    path = path_tmpl.format(**ids)
    r = app_client.request(method, path, json=body, headers=CSRF)
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized"}


@pytest.mark.parametrize("method,path_tmpl,body", _MUTATE)
def test_f1_csrf_rejected(app_client, database_url, method, path_tmpl, body):
    ids = _seed_two_scenarios(database_url)
    _login(app_client, database_url, email=f"csrf-{method.lower()}@example.com")
    path = path_tmpl.format(**ids)
    r = app_client.request(method, path, json=body)
    assert r.status_code == 403
    assert r.json() == {"error": "csrf_required"}


def test_f1_idor_version_404(app_client, database_url):
    ids = _seed_two_scenarios(database_url)
    _login(app_client, database_url, email="sc7a-idor@example.com")
    r = app_client.get(
        f"/api/v1/scenarios/{ids['s2']}/scenario-versions/{ids['v1']}"
    )
    assert r.status_code == 404
    assert r.json() == {"error": "not_found"}


@pytest.mark.parametrize(
    "method,path_suffix,body",
    [
        ("GET", "", None),
        ("PATCH", "", {"title": "x"}),
        ("GET", "/scenario-versions", None),
        ("GET", f"/scenario-versions/{uuid4()}", None),
        ("POST", "/duplicate", None),
        ("GET", "/delete-preview", None),
        ("DELETE", "", None),
    ],
)
def test_f1_unknown_scenario_404(app_client, database_url, method, path_suffix, body):
    _login(app_client, database_url, email=f"404-{method.lower()}{path_suffix[:4] or 'root'}@example.com")
    missing = str(uuid4())
    path = f"/api/v1/scenarios/{missing}{path_suffix}"
    kwargs = {"headers": CSRF} if method != "GET" else {}
    if body is not None:
        kwargs["json"] = body
    r = app_client.request(method, path, **kwargs)
    assert r.status_code == 404
    assert r.json() == {"error": "not_found"}


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "x" * 501},
        {"description": "d" * (32 * 1024 + 1)},
        {"type": "not_a_type"},
        {"criticality": "ultra"},
        {"status": ""},
        {"status": "x" * 101},
    ],
)
def test_f1_validation_limits(app_client, database_url, payload):
    ids = _seed_two_scenarios(database_url)
    _login(app_client, database_url, email=f"val-{list(payload)[0]}@example.com")
    r = app_client.patch(
        f"/api/v1/scenarios/{ids['s1']}", json=payload, headers=CSRF
    )
    assert r.status_code == 400
    assert r.json()["error"] in ("invalid_input", "validation_failed")


def test_g2_legacy_status_restore_ok(app_client, database_url):
    """G2: free-text status (no CHECK); legacy values must not 400 on restore."""
    ids = _seed_two_scenarios(database_url)
    _login(app_client, database_url, email="legacy-status@example.com")
    r = app_client.patch(
        f"/api/v1/scenarios/{ids['s1']}",
        json={"status": "legacy_custom"},
        headers=CSRF,
    )
    assert r.status_code == 200
    assert r.json()["status"] == "legacy_custom"


def test_f1_title_500_ok(app_client, database_url):
    ids = _seed_two_scenarios(database_url)
    _login(app_client, database_url, email="title500@example.com")
    r = app_client.patch(
        f"/api/v1/scenarios/{ids['s1']}",
        json={"title": "t" * 500},
        headers=CSRF,
    )
    assert r.status_code == 200
    assert len(r.json()["title"]) == 500


def test_f3_history_restore_status_deferred(app_client, database_url):
    """Restore writes the same six fields as ScenarioMeta onRestore today."""
    ids = _seed_two_scenarios(database_url)
    _login(app_client, database_url, email="restore@example.com")
    # Defer + change title
    app_client.patch(
        f"/api/v1/scenarios/{ids['s1']}",
        json={"title": "Changed", "deferred": True, "status": "active"},
        headers=CSRF,
    )
    snap = app_client.get(
        f"/api/v1/scenarios/{ids['s1']}/scenario-versions/{ids['v1']}"
    ).json()
    restore = app_client.patch(
        f"/api/v1/scenarios/{ids['s1']}",
        json={
            "title": snap["title"],
            "description": snap["description"],
            "criticality": snap["criticality"],
            "type": snap["type"],
            "status": snap["status"],
            "deferred": snap["deferred"],
        },
        headers=CSRF,
    )
    assert restore.status_code == 200
    body = restore.json()
    assert body["title"] == snap["title"]
    assert body["description"] == snap["description"]
    assert body["criticality"] == snap["criticality"]
    assert body["type"] == snap["type"]
    assert body["status"] == "active"
    assert body["deferred"] is False


def test_f4_duplicate_audit_target_and_source(app_client, database_url):
    ids = _seed_two_scenarios(database_url)
    _login(app_client, database_url, email="dup-audit@example.com")
    dup = app_client.post(
        f"/api/v1/scenarios/{ids['s1']}/duplicate", headers=CSRF
    )
    assert dup.status_code == 201
    new_id = dup.json()["id"]
    eng = _sa(database_url)
    with eng.connect() as conn:
        audit = conn.execute(
            text(
                """
                SELECT action, target_type, target_id::text AS tid, meta
                FROM public.admin_audit_log
                WHERE action = 'scenario.duplicate'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
    eng.dispose()
    assert audit["target_type"] == "scenarios"
    assert audit["tid"] == new_id
    meta = audit["meta"]
    if isinstance(meta, str):
        import json

        meta = json.loads(meta)
    assert meta["source_scenario_id"] == ids["s1"]
    assert "playwright" not in str(meta).lower()
