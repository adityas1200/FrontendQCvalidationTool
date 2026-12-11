"""Removed heal / analyze / heal_script / api-tokens — 404 + leftover jobs safe."""

from __future__ import annotations

import uuid

from rtb_backend.db import session_scope
from rtb_backend.jobs.service import enqueue_job
from rtb_backend.jobs.worker import run_worker_once
from rtb_backend.llm.json_parse import try_parse_json
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def test_try_parse_json_parity():
    assert try_parse_json('{"a":1}') == {"a": 1}
    assert try_parse_json('```json\n{"b":2}\n```') == {"b": 2}
    assert try_parse_json('noise {"c":3}') == {"c": 3}
    assert try_parse_json("not json") is None


def test_removed_heal_endpoint_404(app_client, database_url):
    insert_user(database_url, email="h@example.com", password="UserPassword!!!!!")
    assert login(app_client, "h@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(f"/api/v1/test-results/{uuid.uuid4()}/heal", headers=CSRF)
    assert r.status_code == 404


def test_removed_heal_script_endpoint_404(app_client, database_url):
    insert_user(database_url, email="hs@example.com", password="UserPassword!!!!!")
    assert login(app_client, "hs@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(f"/api/v1/scenarios/{uuid.uuid4()}/heal-script", headers=CSRF, json={})
    assert r.status_code == 404


def test_removed_api_tokens_endpoints_404(app_client, database_url):
    insert_user(
        database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin"
    )
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    assert app_client.get("/api/v1/settings/api-tokens").status_code == 404
    assert (
        app_client.post(
            "/api/v1/settings/api-tokens",
            headers=CSRF,
            json={"name": "x", "scope_type": "report"},
        ).status_code
        == 404
    )
    tid = uuid.uuid4()
    assert app_client.get(f"/api/v1/settings/api-tokens/{tid}/delete-preview").status_code == 404
    assert app_client.delete(f"/api/v1/settings/api-tokens/{tid}", headers=CSRF).status_code == 404


def test_leftover_removed_job_kinds_feature_removed(app_client, database_url):
    uid = insert_user(database_url, email="w@example.com", password="UserPassword!!!!!")
    assert login(app_client, "w@example.com", "UserPassword!!!!!").status_code == 200
    for kind in ("heal", "analyze", "heal_script"):
        db = session_scope()
        try:
            jid = enqueue_job(
                db,
                kind=kind,
                payload={"legacy": True},
                created_by=uid,
                dedupe_key=f"legacy:{kind}:{uuid.uuid4()}",
            )
            db.commit()
        finally:
            db.close()
        assert run_worker_once(worker_id=f"w-{kind}", run_housekeeping=False) is True
        st = app_client.get(f"/api/v1/jobs/{jid}")
        assert st.status_code == 200, st.text
        body = st.json()
        assert body["status"] == "failed"
        assert body["error_code"] == "feature_removed"
