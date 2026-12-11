from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
FAKE_SECRET = "FAKE-SECRET-12345"
FAKE_PEM = "-----BEGIN PRIVATE KEY-----\nFAKEPEMDATA\n-----END PRIVATE KEY-----"

GETS_6B = [
    "/api/v1/settings/warehouse-connectors",
    "/api/v1/settings/credential-profiles",
]


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _admin(client, database_url: str):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    assert login(client, "admin@example.com", "AdminPassword!!!!").status_code == 200


def _insert_screen(database_url: str, *, warehouse_id=None, cred_id=None):
    eng = _sa(database_url)
    ws_id, report_id = uuid4(), uuid4()
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, :n)"),
            {"id": str(ws_id), "n": "WS"},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.reports
                  (id, name, url, workstream_id, warehouse_connector_id, credential_profile_id)
                VALUES (:id, :n, :url, :ws, CAST(:wh AS uuid), CAST(:cred AS uuid))
                """
            ),
            {
                "id": str(report_id),
                "n": "Screen",
                "url": "https://example.test",
                "ws": str(ws_id),
                "wh": str(warehouse_id) if warehouse_id else None,
                "cred": str(cred_id) if cred_id else None,
            },
        )
    eng.dispose()
    return ws_id, report_id


@pytest.mark.parametrize("path", GETS_6B)
def test_6b_get_unauth_401(app_client, path):
    assert app_client.get(path).status_code == 401


@pytest.mark.parametrize("path", GETS_6B)
def test_6b_get_non_admin_403(app_client, database_url, path):
    insert_user(database_url, email="user@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "user@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.get(path)
    assert r.status_code == 403
    assert r.json()["error"] == "admin_required"


def test_warehouse_create_patch_merge_clear_and_preview(app_client, database_url):
    _admin(app_client, database_url)
    created = app_client.post(
        "/api/v1/settings/warehouse-connectors",
        headers=CSRF,
        json={
            "name": "SF",
            "kind": "snowflake",
            "account": "acct",
            "database": "DB",
            "schema": "PUBLIC",
            "warehouse": "WH",
            "role": "ROLE",
            "username": "u",
            "password_secret_ref": FAKE_SECRET,
            "auth_method": "keypair",
            "extra": {
                "authenticator": "SNOWFLAKE_JWT",
                "private_key_pem": FAKE_PEM,
                "private_key_passphrase": FAKE_SECRET,
                "account": "acct",
            },
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    blob = json.dumps(body)
    assert FAKE_SECRET not in blob
    assert FAKE_PEM not in blob
    assert "password_secret_ref" not in blob
    assert body["has_password_secret"] is True
    assert body["extra"].get("authenticator") == "SNOWFLAKE_JWT"
    assert "private_key_pem" not in body["extra"]
    assert body.get("has_private_key_pem") is True
    wid = body["id"]

    # PATCH omit password → leave stored
    patched = app_client.patch(
        f"/api/v1/settings/warehouse-connectors/{wid}",
        headers=CSRF,
        json={"name": "SF2", "extra": {"authenticator": "SNOWFLAKE_JWT", "region": "us"}},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "SF2"
    assert patched.json()["has_password_secret"] is True
    assert patched.json().get("has_private_key_pem") is True  # merge kept PEM
    assert patched.json()["extra"].get("region") == "us"

    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT password_secret_ref, extra->>'private_key_pem' AS pem "
                "FROM public.warehouse_connectors WHERE id = CAST(:id AS uuid)"
            ),
            {"id": wid},
        ).mappings().one()
    eng.dispose()
    assert row["password_secret_ref"] == FAKE_SECRET
    assert row["pem"] == FAKE_PEM

    # Explicit clear
    cleared = app_client.patch(
        f"/api/v1/settings/warehouse-connectors/{wid}",
        headers=CSRF,
        json={
            "clear_password_secret": True,
            "clear_extra_keys": ["private_key_pem", "private_key_passphrase"],
        },
    )
    assert cleared.status_code == 200
    assert cleared.json()["has_password_secret"] is False
    assert cleared.json().get("has_private_key_pem") in (None, False)

    eng = _sa(database_url)
    with eng.connect() as conn:
        meta = conn.execute(
            text(
                "SELECT meta::text FROM public.admin_audit_log "
                "WHERE action = 'settings.warehouse.patch' ORDER BY created_at DESC LIMIT 1"
            )
        ).scalar()
    eng.dispose()
    m = json.loads(meta)
    assert "changed_fields" in m
    assert m.get("secret_cleared") is True
    assert FAKE_SECRET not in meta

    # Bind screen then delete-preview shows SET NULL counts + warning
    _, report_id = _insert_screen(database_url, warehouse_id=wid)
    prev = app_client.get(f"/api/v1/settings/warehouse-connectors/{wid}/delete-preview")
    assert prev.status_code == 200
    body_prev = prev.json()
    assert body_prev["on_delete"] == "SET NULL"
    assert body_prev["counts"]["screens"] == 1
    assert body_prev["counts"]["reports.warehouse_connector_id"] == 1
    assert "lose their warehouse" in body_prev["warning"]
    assert "fail until re-bound" in body_prev["warning"]

    deleted = app_client.delete(f"/api/v1/settings/warehouse-connectors/{wid}", headers=CSRF)
    assert deleted.status_code == 204
    eng = _sa(database_url)
    with eng.connect() as conn:
        unbound = conn.execute(
            text(
                "SELECT warehouse_connector_id FROM public.reports WHERE id = CAST(:id AS uuid)"
            ),
            {"id": str(report_id)},
        ).scalar()
    eng.dispose()
    assert unbound is None


def _bind_all_credential_refs(database_url: str, cred_id: str):
    """Bind cred to all four FK columns (one screen main, one screen ref, two scripts)."""
    eng = _sa(database_url)
    ws_id, r_main, r_ref = uuid4(), uuid4(), uuid4()
    scen_main, scen_ref = uuid4(), uuid4()
    script_main, script_ref = uuid4(), uuid4()
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, :n)"),
            {"id": str(ws_id), "n": "WS-cred"},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, credential_profile_id)
                VALUES (:id, :n, :url, :ws, CAST(:cred AS uuid))
                """
            ),
            {
                "id": str(r_main),
                "n": "Screen-main",
                "url": "https://example.test/main",
                "ws": str(ws_id),
                "cred": cred_id,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO public.reports
                  (id, name, url, workstream_id, reference_credential_profile_id)
                VALUES (:id, :n, :url, :ws, CAST(:cred AS uuid))
                """
            ),
            {
                "id": str(r_ref),
                "n": "Screen-ref",
                "url": "https://example.test/ref",
                "ws": str(ws_id),
                "cred": cred_id,
            },
        )
        for sid, rid, title in (
            (scen_main, r_main, "S-main"),
            (scen_ref, r_ref, "S-ref"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO public.scenarios (id, report_id, title, criticality, status)
                    VALUES (:id, CAST(:rid AS uuid), :t, 'medium', 'active')
                    """
                ),
                {"id": str(sid), "rid": str(rid), "t": title},
            )
        conn.execute(
            text(
                """
                INSERT INTO public.scripts
                  (id, scenario_id, playwright_code, credential_profile_id)
                VALUES (:id, CAST(:sid AS uuid), :code, CAST(:cred AS uuid))
                """
            ),
            {
                "id": str(script_main),
                "sid": str(scen_main),
                "code": "// main",
                "cred": cred_id,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO public.scripts
                  (id, scenario_id, playwright_code, reference_credential_profile_id)
                VALUES (:id, CAST(:sid AS uuid), :code, CAST(:cred AS uuid))
                """
            ),
            {
                "id": str(script_ref),
                "sid": str(scen_ref),
                "code": "// ref",
                "cred": cred_id,
            },
        )
    eng.dispose()
    return ws_id


def test_credential_flow(app_client, database_url):
    _admin(app_client, database_url)
    cred = app_client.post(
        "/api/v1/settings/credential-profiles",
        headers=CSRF,
        json={
            "name": "MSTR",
            "login_url": "https://login.example",
            "username": "u",
            "password_secret_ref": FAKE_SECRET,
        },
    )
    assert cred.status_code == 201, cred.text
    assert FAKE_SECRET not in json.dumps(cred.json())
    assert cred.json()["has_password_secret"] is True
    cid = cred.json()["id"]

    patched = app_client.patch(
        f"/api/v1/settings/credential-profiles/{cid}",
        headers=CSRF,
        json={"username": "u2"},
    )
    assert patched.status_code == 200
    assert patched.json()["has_password_secret"] is True

    _bind_all_credential_refs(database_url, cid)
    prev = app_client.get(f"/api/v1/settings/credential-profiles/{cid}/delete-preview").json()
    assert prev["on_delete"] == "SET NULL"
    assert prev["counts"]["reports.credential_profile_id"] == 1
    assert prev["counts"]["reports.reference_credential_profile_id"] == 1
    assert prev["counts"]["scripts.credential_profile_id"] == 1
    assert prev["counts"]["scripts.reference_credential_profile_id"] == 1
    assert prev["counts"]["screens"] == 2
    assert prev["counts"]["scripts"] == 2
    assert "Screens and scripts" in prev["warning"]
    assert "lose their credential" in prev["warning"]
    assert "fail until re-bound" in prev["warning"]


def test_screens_options_still_secret_free(app_client, database_url):
    _admin(app_client, database_url)
    app_client.post(
        "/api/v1/settings/credential-profiles",
        headers=CSRF,
        json={"name": "C", "username": "u", "password_secret_ref": FAKE_SECRET},
    )
    app_client.post(
        "/api/v1/settings/warehouse-connectors",
        headers=CSRF,
        json={"name": "W", "kind": "snowflake", "password_secret_ref": FAKE_SECRET},
    )
    # any authenticated user can read options
    app_client.post("/api/v1/auth/logout", headers=CSRF)
    insert_user(database_url, email="user@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "user@example.com", "UserPassword!!!!!").status_code == 200
    opts = app_client.get("/api/v1/screens/options")
    assert opts.status_code == 200
    blob = json.dumps(opts.json())
    assert FAKE_SECRET not in blob
    assert "password_secret_ref" not in blob
    assert "token_secret_ref" not in blob
    assert "private_key" not in blob.lower()
    for c in opts.json()["credentials"]:
        assert set(c.keys()) <= {"id", "name", "username"}
    for w in opts.json()["warehouses"]:
        assert set(w.keys()) <= {"id", "name", "kind"}
