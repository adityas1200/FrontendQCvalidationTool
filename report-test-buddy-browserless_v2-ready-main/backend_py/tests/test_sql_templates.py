from __future__ import annotations

from uuid import uuid4

from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login


CSRF = {"X-RTB-Request": "1"}


def _sa(database_url: str):
    return create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed_report(database_url: str) -> str:
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'R1', 'https://example.invalid', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
    eng.dispose()
    return str(rid)


def _login_user(
    client,
    database_url,
    *,
    email="u@example.com",
    password="CorrectHorseBattery!",
    role="user",
    must_change=False,
):
    insert_user(
        database_url,
        email=email,
        password=password,
        role=role,
        must_change_password=must_change,
    )
    assert login(client, email, password).status_code == 200


def test_list_auth_matrix_no_cookie(app_client):
    r = app_client.get("/api/v1/sql-templates")
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized"}


def test_list_auth_matrix_ok(app_client, database_url):
    _login_user(app_client, database_url)
    r = app_client.get("/api/v1/sql-templates")
    assert r.status_code == 200
    body = r.json()
    assert body["limit"] == 200
    assert body["offset"] == 0
    assert "items" in body


def test_create_csrf_required(app_client, database_url):
    _login_user(app_client, database_url, email="csrf@example.com")
    r = app_client.post(
        "/api/v1/sql-templates",
        json={"name": "t", "sql_text": "SELECT 1", "scope": "project"},
    )
    assert r.status_code == 403
    assert r.json() == {"error": "csrf_required"}


def test_create_must_change_password(app_client, database_url):
    _login_user(
        app_client,
        database_url,
        email="mcp@example.com",
        must_change=True,
    )
    r = app_client.post(
        "/api/v1/sql-templates",
        json={"name": "t", "sql_text": "SELECT 1", "scope": "project"},
        headers=CSRF,
    )
    assert r.status_code == 403
    assert r.json() == {"error": "password_change_required"}


def test_create_update_delete_ok(app_client, database_url):
    _login_user(app_client, database_url, email="crud@example.com")
    created = app_client.post(
        "/api/v1/sql-templates",
        json={"name": "kpi", "sql_text": "SELECT 1", "scope": "project"},
        headers=CSRF,
    )
    assert created.status_code == 201
    tid = created.json()["id"]
    assert created.json()["report_id"] is None
    assert created.json()["used_by"] == 0

    patched = app_client.patch(
        f"/api/v1/sql-templates/{tid}",
        json={"sql_text": "SELECT 2"},
        headers=CSRF,
    )
    assert patched.status_code == 200
    assert patched.json()["sql_text"] == "SELECT 2"

    deleted = app_client.delete(f"/api/v1/sql-templates/{tid}", headers=CSRF)
    assert deleted.status_code == 204


def test_patch_scope_validation(app_client, database_url):
    _login_user(app_client, database_url, email="scope@example.com")
    rid = _seed_report(database_url)
    created = app_client.post(
        "/api/v1/sql-templates",
        json={
            "name": "rpt",
            "sql_text": "SELECT 1",
            "scope": "report",
            "report_id": rid,
        },
        headers=CSRF,
    )
    assert created.status_code == 201
    tid = created.json()["id"]

    to_project = app_client.patch(
        f"/api/v1/sql-templates/{tid}",
        json={"scope": "project"},
        headers=CSRF,
    )
    assert to_project.status_code == 200
    assert to_project.json()["scope"] == "project"
    assert to_project.json()["report_id"] is None

    bad = app_client.patch(
        f"/api/v1/sql-templates/{tid}",
        json={"scope": "report"},
        headers=CSRF,
    )
    assert bad.status_code == 400
    assert bad.json() == {"error": "report_id_required"}

    missing = app_client.patch(
        f"/api/v1/sql-templates/{tid}",
        json={"scope": "report", "report_id": str(uuid4())},
        headers=CSRF,
    )
    assert missing.status_code == 400
    assert missing.json() == {"error": "report_not_found"}


def test_delete_sets_referencing_fks_null(app_client, database_url):
    _login_user(app_client, database_url, email="setnull@example.com")
    created = app_client.post(
        "/api/v1/sql-templates",
        json={"name": "shared", "sql_text": "SELECT 1", "scope": "project"},
        headers=CSRF,
    )
    assert created.status_code == 201
    tid = created.json()["id"]

    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS2') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, default_sql_template_id)
                VALUES (gen_random_uuid(), 'R-use', 'https://example.invalid/u', :ws, :tid)
                RETURNING id
                """
            ),
            {"ws": str(ws), "tid": tid},
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title)
                VALUES (gen_random_uuid(), :rid, 'S1')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO public.scripts (id, scenario_id, sql_template_id)
                VALUES (gen_random_uuid(), :sid, :tid)
                """
            ),
            {"sid": str(sid), "tid": tid},
        )
    eng.dispose()

    usage = app_client.get(f"/api/v1/sql-templates/{tid}/usage")
    assert usage.status_code == 200
    assert usage.json()["used_by"] == 2
    assert usage.json()["reports"] == 1
    assert usage.json()["scripts"] == 1

    deleted = app_client.delete(f"/api/v1/sql-templates/{tid}", headers=CSRF)
    assert deleted.status_code == 204

    eng = _sa(database_url)
    with eng.connect() as conn:
        rep = conn.execute(
            text("SELECT default_sql_template_id FROM public.reports WHERE id = :id"),
            {"id": str(rid)},
        ).scalar_one()
        scr = conn.execute(
            text("SELECT sql_template_id FROM public.scripts WHERE scenario_id = :sid"),
            {"sid": str(sid)},
        ).scalar_one()
    eng.dispose()
    assert rep is None
    assert scr is None


def test_invalid_input_limits(app_client, database_url):
    _login_user(app_client, database_url, email="limits@example.com")
    long_name = "x" * 201
    r = app_client.post(
        "/api/v1/sql-templates",
        json={"name": long_name, "sql_text": "SELECT 1", "scope": "project"},
        headers=CSRF,
    )
    assert r.status_code == 400
    assert r.json() == {"error": "invalid_input"}

    huge = "a" * (100 * 1024 + 1)
    r2 = app_client.post(
        "/api/v1/sql-templates",
        json={"name": "ok", "sql_text": huge, "scope": "project"},
        headers=CSRF,
    )
    assert r2.status_code == 400
    assert r2.json() == {"error": "invalid_input"}

    r3 = app_client.post(
        "/api/v1/sql-templates",
        json={
            "name": "ok",
            "sql_text": "SELECT 1",
            "scope": "project",
            "parameters": ["not", "an", "object"],
        },
        headers=CSRF,
    )
    assert r3.status_code == 400
    assert r3.json() == {"error": "invalid_input"}

    r4 = app_client.post(
        "/api/v1/sql-templates",
        json={
            "name": "ok",
            "sql_text": "SELECT 1",
            "scope": "project",
            "tags": [f"t{i}" for i in range(51)],
        },
        headers=CSRF,
    )
    assert r4.status_code == 400
    assert r4.json() == {"error": "invalid_input"}


def test_reports_options_auth_matrix(app_client, database_url):
    r0 = app_client.get("/api/v1/reports/options")
    assert r0.status_code == 401
    assert r0.json() == {"error": "unauthorized"}

    _login_user(app_client, database_url, email="opts@example.com")
    _seed_report(database_url)
    r = app_client.get("/api/v1/reports/options")
    assert r.status_code == 200
    assert "items" in r.json()
    assert all("id" in x and "name" in x for x in r.json()["items"])


def test_reports_options_csrf_not_required_on_get(app_client, database_url):
    _login_user(app_client, database_url, email="opts2@example.com")
    r = app_client.get("/api/v1/reports/options")
    assert r.status_code == 200


def test_mutate_endpoints_csrf_and_must_change(app_client, database_url):
    _login_user(app_client, database_url, email="matrix@example.com")
    created = app_client.post(
        "/api/v1/sql-templates",
        json={"name": "m", "sql_text": "SELECT 1", "scope": "project"},
        headers=CSRF,
    )
    tid = created.json()["id"]

    assert app_client.patch(
        f"/api/v1/sql-templates/{tid}",
        json={"name": "m2"},
    ).status_code == 403
    assert app_client.delete(f"/api/v1/sql-templates/{tid}").status_code == 403

    app_client.post("/api/v1/auth/logout", headers=CSRF)
    _login_user(
        app_client,
        database_url,
        email="matrix-mcp@example.com",
        must_change=True,
    )
    assert (
        app_client.patch(
            f"/api/v1/sql-templates/{tid}",
            json={"name": "x"},
            headers=CSRF,
        ).json()["error"]
        == "password_change_required"
    )
