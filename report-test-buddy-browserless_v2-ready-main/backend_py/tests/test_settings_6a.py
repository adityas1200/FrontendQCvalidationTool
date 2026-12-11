from __future__ import annotations

import json
import logging
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from rtb_backend.settings.sanitize import scrub_extra
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
FAKE_SECRET = "FAKE-SECRET-12345"

SETTINGS_GETS = [
    "/api/v1/settings/llm-providers",
    "/api/v1/settings/agent-models",
    "/api/v1/settings/browser-runtimes",
    "/api/v1/settings/schedules",
]

SETTINGS_WRITES = [
    ("POST", "/api/v1/settings/llm-providers", {"name": "x", "kind": "openai"}),
    ("PUT", "/api/v1/settings/agent-models", {"agent_key": "scrape", "model": "m"}),
    ("POST", "/api/v1/settings/browser-runtimes", {"name": "br"}),
    ("POST", "/api/v1/settings/schedules", {
        "scope_type": "report",
        "scope_id": "00000000-0000-0000-0000-000000000001",
        "cron": "0 7 * * *",
    }),
]


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _admin(client, database_url: str):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    assert login(client, "admin@example.com", "AdminPassword!!!!").status_code == 200


def _insert_ws_report(database_url: str):
    eng = _sa(database_url)
    ws_id, report_id = uuid4(), uuid4()
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, :n)"),
            {"id": str(ws_id), "n": "WS-A"},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, workstream_id, url)
                VALUES (:id, :n, :ws, :url)
                """
            ),
            {"id": str(report_id), "n": "Screen-A", "ws": str(ws_id), "url": "https://example.test"},
        )
    eng.dispose()
    return ws_id, report_id


@pytest.mark.parametrize("path", SETTINGS_GETS)
def test_settings_get_unauth_401(app_client, path):
    assert app_client.get(path).status_code == 401


@pytest.mark.parametrize("path", SETTINGS_GETS)
def test_settings_get_non_admin_403(app_client, database_url, path):
    insert_user(database_url, email="user@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "user@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.get(path)
    assert r.status_code == 403
    assert r.json()["error"] == "admin_required"


@pytest.mark.parametrize("method,path,body", SETTINGS_WRITES)
def test_settings_write_non_admin_403(app_client, database_url, method, path, body):
    insert_user(database_url, email="user@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "user@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.request(method, path, headers=CSRF, json=body)
    assert r.status_code == 403
    assert r.json()["error"] == "admin_required"


@pytest.mark.parametrize("path", SETTINGS_GETS)
def test_settings_get_admin_200(app_client, database_url, path):
    _admin(app_client, database_url)
    assert app_client.get(path).status_code == 200


@pytest.mark.parametrize("method,path,body", SETTINGS_WRITES)
def test_settings_write_without_csrf_rejected(app_client, database_url, method, path, body):
    _admin(app_client, database_url)
    r = app_client.request(method, path, json=body)
    assert r.status_code == 403
    assert r.json()["error"] == "csrf_required"


def test_scrub_extra_nested_and_case_variants():
    safe, flags = scrub_extra(
        {
            "account": "acct",
            "headers": {"Authorization": "Bearer x"},
            "Private_Key": "PEM-DATA",
            "api-key": "KEY",
            "password": "pw",
            "region": "us-east-1",
        }
    )
    assert safe == {"account": "acct", "region": "us-east-1"}
    assert flags.get("has_headers") is True
    assert flags.get("has_Private_Key") is True
    assert flags.get("has_api-key") is True
    assert flags.get("has_password") is True
    blob = json.dumps({"extra": safe, **flags})
    assert "Bearer x" not in blob
    assert "PEM-DATA" not in blob
    assert "KEY" not in blob


def test_llm_create_list_no_secret_echo(app_client, database_url):
    _admin(app_client, database_url)
    created = app_client.post(
        "/api/v1/settings/llm-providers",
        headers=CSRF,
        json={
            "name": "Fake OpenAI",
            "kind": "openai",
            "base_url": "https://api.example.test",
            "model_default": "gpt-test",
            "api_key_secret_ref": FAKE_SECRET,
            "wrapper_payload_template": '{"secret":"' + FAKE_SECRET + '"}',
            "extra": {
                "account": "acct1",
                "headers": {"Authorization": FAKE_SECRET},
                "Private_Key": FAKE_SECRET,
                "api-key": FAKE_SECRET,
                "password": FAKE_SECRET,
            },
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    blob = json.dumps(body)
    assert FAKE_SECRET not in blob
    assert "api_key_secret_ref" not in blob
    assert "wrapper_payload_template" not in body or body.get("wrapper_payload_template") in (None, True, False)
    assert body["has_api_key_secret"] is True
    assert body["has_wrapper_payload_template"] is True
    assert body["extra"].get("account") == "acct1"
    assert "headers" not in body["extra"]
    assert "password" not in body["extra"]
    assert "Private_Key" not in body["extra"]
    assert "api-key" not in body["extra"]
    assert body.get("has_headers") is True
    assert body.get("has_Private_Key") is True
    assert body.get("has_api-key") is True
    assert body.get("has_password") is True

    listed = app_client.get("/api/v1/settings/llm-providers").json()
    assert FAKE_SECRET not in json.dumps(listed)
    assert listed[0]["has_api_key_secret"] is True

    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT action, target_type, meta::text FROM public.admin_audit_log "
                "WHERE action = 'settings.llm.create'"
            )
        ).mappings().one()
    eng.dispose()
    assert row["target_type"] == "llm_providers"
    assert FAKE_SECRET not in row["meta"]
    meta = json.loads(row["meta"])
    assert meta.get("secret_changed") is True
    assert "changed_fields" in meta


def test_validation_failed_never_echoes_secret(app_client, database_url, caplog):
    _admin(app_client, database_url)
    with caplog.at_level(logging.DEBUG):
        r = app_client.post(
            "/api/v1/settings/llm-providers",
            headers=CSRF,
            json={
                # name missing → validation_failed; secret must not echo
                "kind": "openai",
                "api_key_secret_ref": FAKE_SECRET,
                "extra": {"password": FAKE_SECRET},
            },
        )
    assert r.status_code == 400
    body = r.json()
    assert body["error"] == "validation_failed"
    assert "fields" in body
    assert isinstance(body["fields"], list)
    assert all(isinstance(f, str) for f in body["fields"])
    assert FAKE_SECRET not in json.dumps(body)
    assert FAKE_SECRET not in caplog.text


def test_agent_models_list_seven_and_upsert(app_client, database_url):
    _admin(app_client, database_url)
    empty = app_client.get("/api/v1/settings/agent-models").json()
    assert len(empty) == 7
    assert {a["agent_key"] for a in empty} == {
        "scrape",
        "scenarios",
        "scripts",
        "warehouse",
        "orchestrate",
        "analyze",
        "heal",
    }
    assert all(a["id"] is None for a in empty)

    # Missing provider → 400
    bad = app_client.put(
        "/api/v1/settings/agent-models",
        headers=CSRF,
        json={"agent_key": "scrape", "llm_provider_id": str(uuid4()), "model": "m1"},
    )
    assert bad.status_code == 400

    prov = app_client.post(
        "/api/v1/settings/llm-providers",
        headers=CSRF,
        json={"name": "P", "kind": "openai"},
    ).json()
    up = app_client.put(
        "/api/v1/settings/agent-models",
        headers=CSRF,
        json={
            "agent_key": "scrape",
            "llm_provider_id": prov["id"],
            "model": "claude-test",
            "system_instruction": "be brief",
        },
    )
    assert up.status_code == 200, up.text
    assert up.json()["model"] == "claude-test"
    assert up.json()["llm_provider_id"] == prov["id"]

    again = app_client.put(
        "/api/v1/settings/agent-models",
        headers=CSRF,
        json={"agent_key": "scrape", "model": "claude-2"},
    )
    assert again.status_code == 200
    assert again.json()["model"] == "claude-2"
    assert again.json()["llm_provider_id"] == prov["id"]

    listed = app_client.get("/api/v1/settings/agent-models").json()
    scrape = next(a for a in listed if a["agent_key"] == "scrape")
    assert scrape["model"] == "claude-2"
    assert scrape["id"] is not None


def test_browser_runtime_has_ws_secret_only(app_client, database_url):
    _admin(app_client, database_url)
    r = app_client.post(
        "/api/v1/settings/browser-runtimes",
        headers=CSRF,
        json={
            "name": "BL",
            "provider": "browserless",
            "ws_endpoint_secret_ref": FAKE_SECRET,
            "extra": {"password": FAKE_SECRET, "region": "us-east-1"},
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    blob = json.dumps(body)
    assert FAKE_SECRET not in blob
    assert "ws_endpoint_secret_ref" not in blob
    assert body["has_ws_secret"] is True
    assert body["extra"].get("region") == "us-east-1"
    assert "password" not in body["extra"]


def test_global_schedule_scope_and_cron(app_client, database_url):
    _admin(app_client, database_url)
    ws_id, report_id = _insert_ws_report(database_url)

    missing = app_client.post(
        "/api/v1/settings/schedules",
        headers=CSRF,
        json={
            "scope_type": "report",
            "scope_id": str(uuid4()),
            "cron": "0 7 * * 1-5",
        },
    )
    assert missing.status_code == 400

    ok = app_client.post(
        "/api/v1/settings/schedules",
        headers=CSRF,
        json={
            "scope_type": "report",
            "scope_id": str(report_id),
            "cron": "0 7 * * 1-5",
            "enabled": True,
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["scope_id"] == str(report_id)

    ws_ok = app_client.post(
        "/api/v1/settings/schedules",
        headers=CSRF,
        json={
            "scope_type": "workstream",
            "scope_id": str(ws_id),
            "cron": "0 8 * * *",
        },
    )
    assert ws_ok.status_code == 201

    listed = app_client.get("/api/v1/settings/schedules").json()
    assert len(listed) >= 2

    eng = _sa(database_url)
    with eng.connect() as conn:
        note = conn.execute(
            text(
                "SELECT meta->>'note' AS note FROM public.admin_audit_log "
                "WHERE action = 'settings.schedule.create' LIMIT 1"
            )
        ).scalar()
    eng.dispose()
    assert note == "scheduler_not_migrated_rtb"

