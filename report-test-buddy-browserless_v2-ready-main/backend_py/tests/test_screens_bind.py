"""Part 3c — default SQL template bind / unbind on screens."""

from __future__ import annotations

from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="bind-user@example.com"):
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
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'Bind WS') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        r1 = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Bind Screen', 'https://example.invalid/bind', :ws)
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
                VALUES (gen_random_uuid(), 'Other Screen', 'https://example.invalid/other', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r2"] = str(r2)
        project = conn.execute(
            text(
                """
                INSERT INTO public.sql_templates (id, name, sql_text, scope)
                VALUES (gen_random_uuid(), 'Project KPI', 'SELECT 1', 'project')
                RETURNING id
                """
            )
        ).scalar_one()
        ids["project"] = str(project)
        own = conn.execute(
            text(
                """
                INSERT INTO public.sql_templates (id, name, sql_text, scope, report_id)
                VALUES (gen_random_uuid(), 'Own Rpt', 'SELECT 2', 'report', :rid)
                RETURNING id
                """
            ),
            {"rid": str(r1)},
        ).scalar_one()
        ids["own"] = str(own)
        other = conn.execute(
            text(
                """
                INSERT INTO public.sql_templates (id, name, sql_text, scope, report_id)
                VALUES (gen_random_uuid(), 'Other Rpt', 'SELECT 3', 'report', :rid)
                RETURNING id
                """
            ),
            {"rid": str(r2)},
        ).scalar_one()
        ids["other"] = str(other)
    eng.dispose()
    return ids


def test_bind_project_and_own_report_template(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="bind-ok@example.com")

    bound = app_client.patch(
        f"/api/v1/screens/{ids['r1']}",
        json={"default_sql_template_id": ids["project"]},
        headers=CSRF,
    )
    assert bound.status_code == 200
    assert bound.json()["default_sql_template_id"] == ids["project"]

    bound2 = app_client.patch(
        f"/api/v1/screens/{ids['r1']}",
        json={"default_sql_template_id": ids["own"]},
        headers=CSRF,
    )
    assert bound2.status_code == 200
    assert bound2.json()["default_sql_template_id"] == ids["own"]


def test_reject_other_report_scoped_template(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="bind-bad@example.com")
    bad = app_client.patch(
        f"/api/v1/screens/{ids['r1']}",
        json={"default_sql_template_id": ids["other"]},
        headers=CSRF,
    )
    assert bad.status_code == 400
    assert bad.json() == {"error": "invalid_input"}


def test_unbind_default_template(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="unbind@example.com")
    app_client.patch(
        f"/api/v1/screens/{ids['r1']}",
        json={"default_sql_template_id": ids["project"]},
        headers=CSRF,
    )
    cleared = app_client.patch(
        f"/api/v1/screens/{ids['r1']}",
        json={"clear_default_sql_template": True},
        headers=CSRF,
    )
    assert cleared.status_code == 200
    assert cleared.json()["default_sql_template_id"] is None


def test_delete_template_nulls_screen_default(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="del-tpl@example.com")
    app_client.patch(
        f"/api/v1/screens/{ids['r1']}",
        json={"default_sql_template_id": ids["project"]},
        headers=CSRF,
    )
    deleted = app_client.delete(
        f"/api/v1/sql-templates/{ids['project']}", headers=CSRF
    )
    assert deleted.status_code == 204
    eng = _sa(database_url)
    with eng.connect() as conn:
        val = conn.execute(
            text(
                "SELECT default_sql_template_id FROM public.reports WHERE id = CAST(:id AS uuid)"
            ),
            {"id": ids["r1"]},
        ).scalar_one()
        assert val is None
    eng.dispose()


def test_detail_shows_bound_template_name(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="detail-bind@example.com")
    app_client.patch(
        f"/api/v1/screens/{ids['r1']}",
        json={"default_sql_template_id": ids["project"]},
        headers=CSRF,
    )
    detail = app_client.get(f"/api/v1/screens/{ids['r1']}", headers=CSRF)
    assert detail.status_code == 200
    body = detail.json()
    assert body.get("default_sql_template_id") == ids["project"]
    assert body.get("default_sql_template_name") == "Project KPI"
