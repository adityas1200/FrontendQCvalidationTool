"""§7 #4 warehouse connectivity — fakes only (no real Snowflake)."""

from __future__ import annotations

import json
import threading
import time

from sqlalchemy import create_engine, text

from rtb_backend.errors import ApiError
from rtb_backend.warehouse import probe as probe_mod
from rtb_backend.warehouse.host import resolve_allowed_snowflake_host
from rtb_backend.warehouse.probe import (
    classify_snowflake_error,
    set_snowflake_probe_override,
    soft,
)
from rtb_backend.warehouse.secrets import resolve_secret_for_warehouse_test
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def test_classify_snowflake_error_safe_codes():
    class Boom(Exception):
        pass

    assert classify_snowflake_error(Boom("Name or service not known")) == "network_failed"
    assert classify_snowflake_error(Boom("250001: Incorrect username or password was specified")) == "auth_failed"
    assert classify_snowflake_error(Boom("JWT token is invalid")) == "auth_failed"
    assert classify_snowflake_error(Boom("connection timed out")) == "timeout"
    # IP allowlist / network policy — must not look like bad credentials.
    assert (
        classify_snowflake_error(
            Boom(
                "250001: IP [52.1.2.3] is not allowed to access Snowflake. "
                "Contact your local security administrator."
            )
        )
        == "ip_not_allowed"
    )
    # Ambiguous 250001 connect failure → network, not auth.
    assert (
        classify_snowflake_error(
            Boom("250001: Could not connect to Snowflake backend after 2 attempt(s)")
        )
        == "network_failed"
    )


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _admin(client, database_url):
    insert_user(
        database_url,
        email="whadmin@example.com",
        password="UserPassword!!!!!",
        role="admin",
    )
    assert login(client, "whadmin@example.com", "UserPassword!!!!!").status_code == 200


def test_host_rejects_attacker(app_client, database_url):
    try:
        resolve_allowed_snowflake_host(account=None, host="evil.example.com")
        assert False, "expected invalid_host"
    except ApiError as e:
        assert e.error == "invalid_host"

    _admin(app_client, database_url)
    set_snowflake_probe_override(
        lambda **_: (_ for _ in ()).throw(AssertionError("must not dial"))
    )
    r = app_client.post(
        "/api/v1/settings/warehouse-connectors/test",
        headers=CSRF,
        json={
            "connector": {
                "account": "x",
                "host": "169.254.169.254",
                "warehouse": "WH",
                "role": "R",
                "username": "u",
                "password_secret_ref": "pw",
                "auth_method": "password",
            }
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert body["error"] == "invalid_host"


def test_anthropic_api_key_ref_not_resolved_from_env(app_client, database_url, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "SHOULD_NOT_LEAK")
    # Unsaved-form rule: env-looking non-allowlisted name is literal.
    assert resolve_secret_for_warehouse_test("ANTHROPIC_API_KEY", "password") == "ANTHROPIC_API_KEY"

    seen: dict = {}

    def fake(*, params, auth_mode):
        seen["password"] = params.get("password")
        seen["auth_mode"] = auth_mode
        return soft(ok=True, auth_mode=auth_mode, version="8.0")

    set_snowflake_probe_override(fake)
    _admin(app_client, database_url)
    r = app_client.post(
        "/api/v1/settings/warehouse-connectors/test",
        headers=CSRF,
        json={
            "connector": {
                "account": "demoacct",
                "warehouse": "WH",
                "role": "R",
                "username": "u",
                "password_secret_ref": "ANTHROPIC_API_KEY",
                "auth_method": "password",
                "extra": {"authenticator": "password"},
            }
        },
    )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert seen["password"] == "ANTHROPIC_API_KEY"
    assert seen["password"] != "SHOULD_NOT_LEAK"


def test_keypair_path_rejected(app_client, database_url):
    set_snowflake_probe_override(
        lambda **_: (_ for _ in ()).throw(AssertionError("must not dial"))
    )
    _admin(app_client, database_url)
    r = app_client.post(
        "/api/v1/settings/warehouse-connectors/test",
        headers=CSRF,
        json={
            "connector": {
                "account": "demoacct",
                "warehouse": "WH",
                "role": "R",
                "username": "u",
                "auth_method": "keypair",
                "extra": {
                    "authenticator": "SNOWFLAKE_JWT",
                    "private_key_path": r"C:\secrets\key.p8",
                },
            }
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert body["error"] == "key_path_not_supported_on_server"
    assert "hints" in body


def test_sso_rejected_on_server(app_client, database_url):
    set_snowflake_probe_override(
        lambda **_: (_ for _ in ()).throw(AssertionError("must not dial"))
    )
    _admin(app_client, database_url)
    r = app_client.post(
        "/api/v1/settings/warehouse-connectors/test",
        headers=CSRF,
        json={
            "connector": {
                "account": "demoacct",
                "warehouse": "WH",
                "role": "R",
                "username": "u",
                "auth_method": "sso",
                "extra": {"authenticator": "externalbrowser"},
            }
        },
    )
    assert r.status_code == 200
    assert r.json()["error"] == "sso_not_supported_on_server"


def test_warehouse_authz_csrf_rate_audit(app_client, database_url):
    set_snowflake_probe_override(
        lambda **kw: soft(ok=True, auth_mode=kw["auth_mode"], version="1")
    )
    insert_user(database_url, email="whuser@example.com", password="UserPassword!!!!!")
    # unauth
    assert (
        app_client.post(
            "/api/v1/settings/warehouse-connectors/test",
            headers=CSRF,
            json={"connector": {"account": "a", "warehouse": "W", "role": "R"}},
        ).status_code
        == 401
    )
    # non-admin
    assert login(app_client, "whuser@example.com", "UserPassword!!!!!").status_code == 200
    assert (
        app_client.post(
            "/api/v1/settings/warehouse-connectors/test",
            headers=CSRF,
            json={
                "connector": {
                    "account": "demoacct",
                    "warehouse": "W",
                    "role": "R",
                    "username": "u",
                    "password_secret_ref": "pw",
                    "auth_method": "password",
                }
            },
        ).status_code
        == 403
    )
    app_client.cookies.clear()
    _admin(app_client, database_url)
    # CSRF
    assert (
        app_client.post(
            "/api/v1/settings/warehouse-connectors/test",
            json={
                "connector": {
                    "account": "demoacct",
                    "warehouse": "W",
                    "role": "R",
                    "username": "u",
                    "password_secret_ref": "pw",
                    "auth_method": "password",
                }
            },
        ).status_code
        == 403
    )
    # ok + audit
    r = app_client.post(
        "/api/v1/settings/warehouse-connectors/test",
        headers=CSRF,
        json={
            "connector": {
                "account": "demoacct",
                "warehouse": "W",
                "role": "R",
                "username": "u",
                "password_secret_ref": "pw",
                "auth_method": "password",
            }
        },
    )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    # unknown connector_id → 404
    import uuid

    assert (
        app_client.post(
            "/api/v1/settings/warehouse-connectors/test",
            headers=CSRF,
            json={"connector_id": str(uuid.uuid4())},
        ).status_code
        == 404
    )
    # rate limit 11th
    codes = []
    for _ in range(11):
        codes.append(
            app_client.post(
                "/api/v1/settings/warehouse-connectors/test",
                headers=CSRF,
                json={
                    "connector": {
                        "account": "demoacct",
                        "warehouse": "W",
                        "role": "R",
                        "username": "u",
                        "password_secret_ref": "pw",
                        "auth_method": "password",
                    }
                },
            ).status_code
        )
    assert 429 in codes

    eng = _sa(database_url)
    with eng.connect() as conn:
        audits = conn.execute(
            text(
                "SELECT action, meta FROM public.admin_audit_log "
                "WHERE action = 'warehouse.test' ORDER BY created_at DESC LIMIT 5"
            )
        ).mappings().all()
    eng.dispose()
    assert audits
    meta = audits[0]["meta"]
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert "ok" in meta
    assert set(meta.keys()) <= {"ok", "unsaved"}
    assert "password" not in json.dumps(meta).lower()


def test_privatelink_host_accepted_shape():
    acct, host = resolve_allowed_snowflake_host(
        account=None, host="xy.privatelink.snowflakecomputing.com"
    )
    assert acct == "xy.privatelink"
    assert host == "xy.privatelink.snowflakecomputing.com"


def test_probe_stops_at_timeout_other_requests_answered(app_client, database_url, monkeypatch):
    """S0: hard timeout (patched short) + threadpool — /healthz answers during slow fake."""
    monkeypatch.setattr(probe_mod, "PROBE_TIMEOUT_S", 0.4)
    started = threading.Event()

    def slow_fake(*, params, auth_mode):
        started.set()
        time.sleep(2.0)
        return soft(ok=True, auth_mode=auth_mode, version="should-not-win")

    set_snowflake_probe_override(slow_fake)
    _admin(app_client, database_url)

    out: dict = {}

    def _post():
        t0 = time.monotonic()
        r = app_client.post(
            "/api/v1/settings/warehouse-connectors/test",
            headers=CSRF,
            json={
                "connector": {
                    "account": "demoacct",
                    "warehouse": "WH",
                    "role": "R",
                    "username": "u",
                    "password_secret_ref": "pw",
                    "auth_method": "password",
                }
            },
        )
        out["status"] = r.status_code
        out["body"] = r.json()
        out["elapsed"] = time.monotonic() - t0

    th = threading.Thread(target=_post, daemon=True)
    th.start()
    assert started.wait(timeout=2.0), "fake probe never started"

    t_mid = time.monotonic()
    health = app_client.get("/healthz")
    mid_elapsed = time.monotonic() - t_mid
    assert health.status_code == 200
    assert mid_elapsed < 1.0, f"healthz blocked for {mid_elapsed:.2f}s during probe"

    th.join(timeout=5.0)
    assert not th.is_alive()
    assert out["status"] == 200
    assert out["body"]["ok"] is False
    assert out["body"]["error"] == "timeout"
    # Stopped by fut.result(timeout=…) — not by the 2s sleep completing.
    assert 0.3 <= out["elapsed"] < 1.5, f"elapsed={out['elapsed']:.2f}"
