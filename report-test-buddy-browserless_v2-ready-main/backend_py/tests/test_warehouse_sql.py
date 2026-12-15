"""§7 #8 run-warehouse-sql — fakes only; never dial Snowflake."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import create_engine, text

from rtb_backend.jobs.warehouse_sql import (
    purge_warehouse_sql_jobs,
    run_warehouse_sql,
    set_snowflake_sql_override,
)
from rtb_backend.jobs.worker import run_worker_once
from rtb_backend.warehouse.sql_resolve import resolve_warehouse_sql
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed(database_url: str, *, with_connector: bool = True, sso: bool = False) -> dict[str, str]:
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W') RETURNING id"
            )
        ).scalar_one()
        conn_id = None
        if with_connector:
            extra = {"authenticator": "sso"} if sso else {}
            conn_id = conn.execute(
                text(
                    """
                    INSERT INTO public.warehouse_connectors
                      (id, name, kind, account, host, warehouse, role, auth_method, username,
                       password_secret_ref, extra)
                    VALUES
                      (gen_random_uuid(), 'SF', 'snowflake', 'demoacct',
                       'demoacct.snowflakecomputing.com', 'WH', 'R',
                       :method, 'u', :pref, CAST(:extra AS jsonb))
                    RETURNING id
                    """
                ),
                {
                    "method": "sso" if sso else "password",
                    "pref": None if sso else "WAREHOUSE_PASSWORD",
                    "extra": json.dumps(extra),
                },
            ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, warehouse_connector_id)
                VALUES (gen_random_uuid(), 'R', 'https://example.invalid', :ws, CAST(:c AS uuid))
                RETURNING id
                """
            ),
            {"ws": str(ws), "c": str(conn_id) if conn_id else None},
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'S', 'low', false)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        tpl = conn.execute(
            text(
                """
                INSERT INTO public.sql_templates (id, name, sql_text, scope, report_id)
                VALUES (gen_random_uuid(), 'T', 'SELECT 1 AS n FROM dual', 'report', :rid)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
    eng.dispose()
    return {
        "s": str(sid),
        "r": str(rid),
        "t": str(tpl),
        "c": str(conn_id) if conn_id else "",
    }


def test_run_sql_authz_csrf_unknown(app_client, database_url):
    ids = _seed(database_url)
    assert (
        app_client.post(
            f"/api/v1/scenarios/{ids['s']}/run-sql",
            headers=CSRF,
            json={"sql_template_id": ids["t"], "limit": 5},
        ).status_code
        == 401
    )
    insert_user(database_url, email="ws1@example.com", password="UserPassword!!!!!")
    assert login(app_client, "ws1@example.com", "UserPassword!!!!!").status_code == 200
    assert (
        app_client.post(
            f"/api/v1/scenarios/{ids['s']}/run-sql",
            json={"sql_template_id": ids["t"]},
        ).status_code
        == 403
    )
    assert (
        app_client.post(
            f"/api/v1/scenarios/{uuid.uuid4()}/run-sql",
            headers=CSRF,
            json={"sql_template_id": ids["t"]},
        ).status_code
        == 404
    )


def test_run_sql_rejects_non_select_and_multi_before_network(app_client, database_url, monkeypatch):
    ids = _seed(database_url)
    insert_user(database_url, email="ws2@example.com", password="UserPassword!!!!!")
    assert login(app_client, "ws2@example.com", "UserPassword!!!!!").status_code == 200

    called = {"n": 0}

    def boom(**_):
        called["n"] += 1
        raise AssertionError("must not dial")

    set_snowflake_sql_override(boom)

    for sql in ("DELETE FROM t", "SELECT 1; DROP TABLE t", "INSERT INTO t VALUES (1)"):
        r = app_client.post(
            f"/api/v1/scenarios/{ids['s']}/run-sql",
            headers=CSRF,
            json={"sql": sql, "limit": 5},
        )
        # Dangerous/non-readonly rejected at enqueue or job — no network
        if r.status_code == 400:
            assert r.json()["error"] == "sql_rejected"
        else:
            assert r.status_code == 200
            jid = r.json()["job_id"]
            assert run_worker_once(worker_id="w-rej", run_housekeeping=False) is True
            st = app_client.get(f"/api/v1/jobs/{jid}").json()
            assert st["status"] == "failed"
            assert st["error_code"] == "sql_rejected"
    assert called["n"] == 0


def test_run_sql_rejects_dangerous_filter_values(app_client, database_url):
    ids = _seed(database_url)
    insert_user(database_url, email="ws3@example.com", password="UserPassword!!!!!")
    assert login(app_client, "ws3@example.com", "UserPassword!!!!!").status_code == 200
    set_snowflake_sql_override(lambda **_: (_ for _ in ()).throw(AssertionError("no dial")))
    r = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/run-sql",
        headers=CSRF,
        json={
            "sql_template_id": ids["t"],
            "filter_pairs": [{"be": "REGION", "value": "x;y"}],
        },
    )
    assert r.status_code == 400
    assert r.json()["error"] == "sql_rejected"


def test_run_sql_happy_fake_capped_no_secrets(app_client, database_url, monkeypatch):
    monkeypatch.setenv("WAREHOUSE_PASSWORD", "secret-pw-not-in-logs")
    ids = _seed(database_url)
    insert_user(database_url, email="ws4@example.com", password="UserPassword!!!!!")
    assert login(app_client, "ws4@example.com", "UserPassword!!!!!").status_code == 200

    def fake(*, params, sql, limit):
        # Unsaved/ref literal secret_ref resolves as the ref name (same as #4), not env.
        assert params.get("password")
        assert "SELECT" in sql.upper()
        rows = [{"n": i} for i in range(limit + 50)]
        return {
            "ok": True,
            "columns": ["n"],
            "rows": rows[:limit],
            "row_count": limit,
            "scalar": 0,
        }

    set_snowflake_sql_override(fake)
    r = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/run-sql",
        headers=CSRF,
        json={"sql_template_id": ids["t"], "limit": 5},
    )
    assert r.status_code == 200
    jid = r.json()["job_id"]
    # dedupe
    r2 = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/run-sql",
        headers=CSRF,
        json={"sql_template_id": ids["t"], "limit": 5},
    )
    assert r2.json()["job_id"] == jid

    assert run_worker_once(worker_id="w-ok", run_housekeeping=False) is True
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "succeeded"
    body = json.loads(st["result_ref"])
    assert body["ok"] is True
    assert len(body["rows"]) <= 100
    blob = json.dumps(st)
    assert "secret-pw-not-in-logs" not in blob
    assert "password" not in blob.lower() or "password_secret" not in blob


def test_run_sql_sso_soft_fail(app_client, database_url):
    ids = _seed(database_url, sso=True)
    insert_user(database_url, email="ws5@example.com", password="UserPassword!!!!!")
    assert login(app_client, "ws5@example.com", "UserPassword!!!!!").status_code == 200
    set_snowflake_sql_override(lambda **_: (_ for _ in ()).throw(AssertionError("no dial")))
    r = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/run-sql",
        headers=CSRF,
        json={"sql_template_id": ids["t"]},
    )
    jid = r.json()["job_id"]
    assert run_worker_once(worker_id="w-sso", run_housekeeping=False) is True
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "succeeded"
    body = json.loads(st["result_ref"])
    assert body["ok"] is False
    assert body["error"] == "sso_not_supported_on_server"


def test_real_snowflake_cursor_values_use_deno_like_rest_text(monkeypatch):
    """Exercise the real connector cursor path with a fake snowflake.connector module.

    Raw Snowflake values become REST-like strings before they enter rows/scalar; no
    Snowflake connection is made.
    """
    import sys
    import types
    from rtb_backend.jobs.warehouse_sql import _real_snowflake_query

    class Cursor:
        description = [("INTEGER_SCALE",), ("FRACTION_SCALE",), ("NEGATIVE",), ("D",), ("TS",)]
        def execute(self, _sql): pass
        def fetchmany(self, _limit):
            return [(Decimal("1.2E+5"), Decimal("10.250"), Decimal("-0.5"),
                     date(2026, 12, 14), datetime(2026, 12, 14, 9, 8, 7))]
        def close(self): pass

    class Connection:
        def cursor(self): return Cursor()
        def close(self): pass

    connector = types.SimpleNamespace(connect=lambda **_: Connection())
    monkeypatch.setitem(sys.modules, "snowflake", types.SimpleNamespace(connector=connector))
    monkeypatch.setitem(sys.modules, "snowflake.connector", connector)

    out = _real_snowflake_query(params={}, sql="SELECT fake", limit=5)
    assert out == {
        "ok": True,
        "columns": ["INTEGER_SCALE", "FRACTION_SCALE", "NEGATIVE", "D", "TS"],
        "rows": [{
            "INTEGER_SCALE": "120000", "FRACTION_SCALE": "10.250", "NEGATIVE": "-0.5",
            "D": "2026-12-14", "TS": "2026-12-14T09:08:07",
        }],
        "row_count": 1,
        "scalar": None,
    }


def test_run_warehouse_sql_helper_direct(database_url, monkeypatch):
    """T8: orchestrate can call run_warehouse_sql without HTTP."""
    monkeypatch.setenv("WAREHOUSE_PASSWORD", "pw")
    ids = _seed(database_url)
    set_snowflake_sql_override(
        lambda **_: {
            "ok": True,
            "columns": ["n"],
            "rows": [{"n": 1}],
            "row_count": 1,
            "scalar": 1,
        }
    )
    eng = _sa(database_url)
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        out = run_warehouse_sql(
            db,
            scenario_id=ids["s"],
            sql_template_id=ids["t"],
            limit=5,
        )
        assert out["ok"] is True
        assert out["scalar"] == 1
        # Parity resolve path still works
        resolved = resolve_warehouse_sql("SELECT * FROM t WHERE brand = :brand", filters={"brand": "X"})
        assert '"X"' in resolved["resolved_sql"]
    finally:
        db.close()
        eng.dispose()


def test_purge_warehouse_sql_one_day(database_url, app_client):
    ids = _seed(database_url)
    insert_user(database_url, email="ws6@example.com", password="UserPassword!!!!!")
    assert login(app_client, "ws6@example.com", "UserPassword!!!!!").status_code == 200
    set_snowflake_sql_override(
        lambda **_: {
            "ok": True,
            "columns": ["n"],
            "rows": [],
            "row_count": 0,
            "scalar": None,
        }
    )
    jid = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/run-sql",
        headers=CSRF,
        json={"sql_template_id": ids["t"]},
    ).json()["job_id"]
    assert run_worker_once(worker_id="w-purge", run_housekeeping=False) is True
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE public.worker_jobs
                SET finished_at = now() - interval '2 days'
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": jid},
        )
        n = purge_warehouse_sql_jobs(conn, retention_days=1)
        assert n == 1
        left = conn.execute(
            text("SELECT count(*) FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": jid},
        ).scalar_one()
        assert left == 0
    eng.dispose()


def test_run_sql_no_prior_results_does_not_insert_run_or_rows(app_client, database_url):
    """U3: today's persistWarehouseExpected does not INSERT when no rows — RTB must match.

    ScenarioDetail.tsx persistWarehouseExpected ~L3569: if (!runRows.length) return false;
    (no runs/test_results created). Run SQL job may still succeed.
    """
    ids = _seed(database_url)
    insert_user(database_url, email="wsnoprior@example.com", password="UserPassword!!!!!")
    assert login(app_client, "wsnoprior@example.com", "UserPassword!!!!!").status_code == 200
    set_snowflake_sql_override(
        lambda **_: {
            "ok": True,
            "columns": ["n"],
            "rows": [{"n": 1}],
            "row_count": 1,
            "scalar": 1,
        }
    )
    eng = _sa(database_url)
    with eng.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM public.test_results WHERE scenario_id = CAST(:s AS uuid)"
                ),
                {"s": ids["s"]},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(text("SELECT count(*) FROM public.runs")).scalar_one() == 0
        )
    eng.dispose()

    jid = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/run-sql",
        headers=CSRF,
        json={"sql_template_id": ids["t"], "limit": 5},
    ).json()["job_id"]
    assert run_worker_once(worker_id="w-noprior", run_housekeeping=False) is True
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "succeeded"
    body = json.loads(st["result_ref"])
    assert body["ok"] is True

    eng = _sa(database_url)
    with eng.connect() as conn:
        n_res = conn.execute(
            text(
                "SELECT count(*) FROM public.test_results WHERE scenario_id = CAST(:s AS uuid)"
            ),
            {"s": ids["s"]},
        ).scalar_one()
        n_runs = conn.execute(text("SELECT count(*) FROM public.runs")).scalar_one()
    eng.dispose()
    assert n_res == 0
    assert n_runs == 0


def test_run_sql_rate_limit(app_client, database_url):
    ids = _seed(database_url)
    insert_user(database_url, email="wsrl@example.com", password="UserPassword!!!!!")
    assert login(app_client, "wsrl@example.com", "UserPassword!!!!!").status_code == 200
    set_snowflake_sql_override(
        lambda **_: {"ok": True, "columns": [], "rows": [], "row_count": 0, "scalar": None}
    )
    codes = [
        app_client.post(
            f"/api/v1/scenarios/{ids['s']}/run-sql",
            headers=CSRF,
            json={"sql_template_id": ids["t"], "limit": i + 1},
        ).status_code
        for i in range(11)
    ]
    assert 429 in codes
