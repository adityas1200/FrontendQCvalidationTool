"""Scenario editor 7b — script, filters, binds, credentials."""

from __future__ import annotations

import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from rtb_backend.scenarios.schemas import ScriptPut
from rtb_backend.scenarios.script_service import pick_canonical_script, put_canonical_script
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="sc7b-user@example.com"):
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
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS 7b') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        r = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'Screen 7b', 'https://example.invalid/7b', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["r"] = str(r)
        s = conn.execute(
            text(
                """
                INSERT INTO public.scenarios
                  (id, report_id, title, type, criticality, status, deferred)
                VALUES
                  (gen_random_uuid(), :rid, 'Case 7b', 'warehouse_match', 'medium', 'active', false)
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["s"] = str(s)
        s2 = conn.execute(
            text(
                """
                INSERT INTO public.scenarios
                  (id, report_id, title, type, criticality, status, deferred)
                VALUES
                  (gen_random_uuid(), :rid, 'Case 7b-b', 'warehouse_match', 'low', 'active', false)
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["s2"] = str(s2)
        cred = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, login_url, username, password_secret_ref)
                VALUES (gen_random_uuid(), 'Cred A', 'https://login.invalid', 'u', 'ref-fake')
                RETURNING id
                """
            )
        ).scalar_one()
        ids["cred"] = str(cred)
        tpl = conn.execute(
            text(
                """
                INSERT INTO public.sql_templates (id, name, sql_text, scope, report_id)
                VALUES (gen_random_uuid(), 'Tpl', 'SELECT 1', 'report', :rid)
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["tpl"] = str(tpl)
    eng.dispose()
    return ids


def test_pick_canonical_parity_with_fe_fixtures():
    """Same fixtures as src/lib/canonicalScript.test.ts."""
    stub = {
        "id": "stub",
        "playwright_code": "",
        "assertion_spec": {},
        "created_at": "2026-09-15T12:00:00Z",
    }
    with_code = {
        "id": "code",
        "playwright_code": "await page.goto('https://example');",
        "assertion_spec": {"kpis": ["Sales"]},
        "created_at": "2026-09-15T11:00:00Z",
    }
    assert pick_canonical_script([stub, with_code])["id"] == "code"
    older = {**with_code, "id": "old", "created_at": "2026-09-14T00:00:00Z"}
    newer = {**with_code, "id": "new", "created_at": "2026-09-15T00:00:00Z"}
    assert pick_canonical_script([older, newer])["id"] == "new"
    assert pick_canonical_script([stub])["id"] == "stub"
    assert pick_canonical_script([]) is None


def test_script_get_put_versions_and_idor(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="script@example.com")
    empty = app_client.get(f"/api/v1/scenarios/{ids['s']}/script")
    assert empty.status_code == 200
    assert empty.json()["script"] is None

    put1 = app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={
            "playwright_code": "await page.goto('/');",
            "assertion_spec": {"kpis": ["a"]},
            "sql_template_id": ids["tpl"],
        },
        headers=CSRF,
    )
    assert put1.status_code == 200
    script_id = put1.json()["id"]
    assert put1.json()["playwright_code"].startswith("await")
    assert "password" not in str(put1.json()).lower()

    put2 = app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={"playwright_code": "await page.click('#x');", "assertion_spec": {}},
        headers=CSRF,
    )
    assert put2.status_code == 200
    assert put2.json()["id"] == script_id

    vers = app_client.get(f"/api/v1/scenarios/{ids['s']}/script-versions")
    assert vers.status_code == 200
    assert vers.json()["items"]
    assert "playwright_code" not in vers.json()["items"][0]
    vid = vers.json()["items"][0]["id"]

    one = app_client.get(f"/api/v1/scenarios/{ids['s']}/script-versions/{vid}")
    assert one.status_code == 200
    assert "playwright_code" in one.json()

    # IDOR: version of s under s2
    idor = app_client.get(f"/api/v1/scenarios/{ids['s2']}/script-versions/{vid}")
    assert idor.status_code == 404
    assert idor.json() == {"error": "not_found"}


def test_concurrent_first_save_one_row(database_url):
    ids = _seed(database_url)
    eng = _sa(database_url)
    Session = sessionmaker(bind=eng)
    errors: list[BaseException] = []
    ids_out: list[str] = []

    def worker(n: int) -> None:
        db = Session()
        try:
            out = put_canonical_script(
                db,
                __import__("uuid").UUID(ids["s"]),
                ScriptPut(
                    playwright_code=f"await page.goto('/{n}');",
                    assertion_spec={},
                ),
            )
            db.commit()
            ids_out.append(out["id"])
        except BaseException as e:  # noqa: BLE001
            db.rollback()
            errors.append(e)
        finally:
            db.close()

    t1 = threading.Thread(target=worker, args=(1,))
    t2 = threading.Thread(target=worker, args=(2,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert not errors, errors
    with eng.connect() as conn:
        n = conn.execute(
            text(
                "SELECT count(*)::int FROM public.scripts WHERE scenario_id = CAST(:sid AS uuid)"
            ),
            {"sid": ids["s"]},
        ).scalar_one()
    eng.dispose()
    assert n == 1
    assert len(set(ids_out)) == 1


def test_filter_matrix_and_key_map_idor(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="filters@example.com")
    created = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/filter-matrix",
        json={"label": "EU", "filters": {"Region": "EU"}},
        headers=CSRF,
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    # IDOR combo under other scenario
    bad = app_client.delete(
        f"/api/v1/scenarios/{ids['s2']}/filter-matrix/{cid}", headers=CSRF
    )
    assert bad.status_code == 404

    ok = app_client.delete(
        f"/api/v1/scenarios/{ids['s']}/filter-matrix/{cid}", headers=CSRF
    )
    assert ok.status_code == 200

    km = app_client.post(
        f"/api/v1/screens/{ids['r']}/filter-key-map",
        json={"fe_label": "Region", "be_column": "region"},
        headers=CSRF,
    )
    assert km.status_code == 201
    mid = km.json()["id"]

    # Wrong report → 404
    other = app_client.post(
        f"/api/v1/screens/{uuid4()}/filter-key-map",
        json={"fe_label": "X", "be_column": "x"},
        headers=CSRF,
    )
    assert other.status_code == 404

    gone = app_client.delete(
        f"/api/v1/screens/{uuid4()}/filter-key-map/{mid}", headers=CSRF
    )
    assert gone.status_code == 404

    deleted = app_client.delete(
        f"/api/v1/screens/{ids['r']}/filter-key-map/{mid}", headers=CSRF
    )
    assert deleted.status_code == 200


def test_apply_credentials_audit_no_secrets(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="creds@example.com")
    # Need a script row first
    app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={"playwright_code": "x", "assertion_spec": {}},
        headers=CSRF,
    )
    r = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/apply-credentials",
        json={"field": "credential_profile_id", "value": ids["cred"]},
        headers=CSRF,
    )
    assert r.status_code == 200
    assert r.json()["scripts_updated"] >= 1
    eng = _sa(database_url)
    with eng.connect() as conn:
        audit = conn.execute(
            text(
                """
                SELECT action, target_type, meta::text AS meta
                FROM public.admin_audit_log
                WHERE action = 'report.apply_credentials'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
        # secret ref never in audit
        assert "ref-fake" not in audit["meta"]
        assert "password" not in audit["meta"].lower()
        # report row has id only
        cred = conn.execute(
            text("SELECT credential_profile_id::text FROM public.reports WHERE id = CAST(:r AS uuid)"),
            {"r": ids["r"]},
        ).scalar_one()
    eng.dispose()
    assert cred == ids["cred"]


def test_script_put_size_limit(app_client, database_url):
    ids = _seed(database_url)
    _login(app_client, database_url, email="size@example.com")
    huge = "x" * (512 * 1024 + 1)
    r = app_client.put(
        f"/api/v1/scenarios/{ids['s']}/script",
        json={"playwright_code": huge, "assertion_spec": {}},
        headers=CSRF,
    )
    assert r.status_code == 400
