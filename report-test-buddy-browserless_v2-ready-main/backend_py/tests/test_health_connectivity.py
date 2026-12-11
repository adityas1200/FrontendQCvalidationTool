"""Slice 5: health/db + admin/connectivity (L8 fakes, rate limit, audit)."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.admin.connectivity import (
    FakeConnectivityProbes,
    set_connectivity_probes_override,
)
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def test_health_db_ok_no_auth(app_client):
    """N3: unauthenticated; shape is status only."""
    app_client.cookies.clear()
    r = app_client.get("/api/v1/health/db")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    blob = str(r.json()).lower()
    assert "version" not in blob
    assert "host" not in blob
    assert "error" not in blob


def test_health_db_unavailable_shape(app_client, monkeypatch):
    """N3: 503 returns {"status":"unavailable"} with no details."""
    from rtb_backend.health import routes as health_routes

    class BoomSession:
        def execute(self, *_a, **_k):
            raise RuntimeError("simulated db down host=secret.example version=99")

        def commit(self):
            return None

        def rollback(self):
            return None

        def close(self):
            return None

    monkeypatch.setattr(
        health_routes,
        "get_session_factory",
        lambda: (lambda: BoomSession()),
    )
    r = app_client.get("/api/v1/health/db")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable"}
    assert "secret.example" not in r.text
    assert "version" not in r.text.lower()


def test_connectivity_admin_only_and_mstr_requires_profile(app_client, database_url):
    insert_user(
        database_url, email="u@example.com", password="UserPassword!!!!!", role="user"
    )
    insert_user(
        database_url, email="a@example.com", password="UserPassword!!!!!", role="admin"
    )

    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get("/api/v1/admin/connectivity").status_code == 403

    app_client.cookies.clear()
    assert login(app_client, "a@example.com", "UserPassword!!!!!").status_code == 200

    fake = FakeConnectivityProbes()
    set_connectivity_probes_override(fake)

    r = app_client.get("/api/v1/admin/connectivity")
    assert r.status_code == 200
    body = r.json()
    names = [c["name"] for c in body["checks"]]
    assert names == ["anthropic", "snowflake", "browserless", "mstr"]
    mstr = next(c for c in body["checks"] if c["name"] == "mstr")
    assert mstr["ok"] is False
    assert mstr["error_code"] == "credential_profile_id_required"
    # Never leak secret-like keys / bodies
    blob = str(body).lower()
    assert "password" not in blob
    assert "bearer" not in blob
    assert "sk-" not in blob

    pid = uuid4()
    r2 = app_client.get(
        f"/api/v1/admin/connectivity?credential_profile_id={pid}"
    )
    assert r2.status_code == 200
    assert fake.mstr_calls == [str(pid)]
    mstr2 = next(c for c in r2.json()["checks"] if c["name"] == "mstr")
    assert mstr2["ok"] is True

    # Audited with target_type connectivity, ok flags only
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT target_type, meta
                FROM public.admin_audit_log
                WHERE action = 'connectivity_probe'
                ORDER BY created_at DESC
                LIMIT 1
                """
            )
        ).mappings().first()
    eng.dispose()
    assert row["target_type"] == "connectivity"
    meta = row["meta"]
    assert isinstance(meta, dict) or meta is not None
    # meta checks are name+ok only
    checks = meta.get("checks") if isinstance(meta, dict) else None
    assert checks
    assert all(set(c.keys()) <= {"name", "ok"} for c in checks)


def test_connectivity_rate_limited(app_client, database_url):
    insert_user(
        database_url, email="a2@example.com", password="UserPassword!!!!!", role="admin"
    )
    assert login(app_client, "a2@example.com", "UserPassword!!!!!").status_code == 200
    set_connectivity_probes_override(FakeConnectivityProbes())
    codes = [
        app_client.get("/api/v1/admin/connectivity").status_code for _ in range(4)
    ]
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429
