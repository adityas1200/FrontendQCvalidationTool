from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _login(client, database_url, email="writes-user@example.com", role="user"):
    insert_user(
        database_url, email=email, password="CorrectHorseBattery!", role=role
    )
    assert login(client, email, "CorrectHorseBattery!").status_code == 200


def _seed_tree(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS Write') RETURNING id"
            )
        ).scalar_one()
        ids["ws"] = str(ws)
        brand = conn.execute(
            text(
                """
                INSERT INTO public.brands (id, name, workstream_id)
                VALUES (gen_random_uuid(), 'Brand A', :ws) RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        ids["brand"] = str(brand)
        r = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, brand_id)
                VALUES (gen_random_uuid(), 'Screen A', 'https://example.invalid/a', :ws, :brand)
                RETURNING id
                """
            ),
            {"ws": str(ws), "brand": str(brand)},
        ).scalar_one()
        ids["r"] = str(r)
        tpl = conn.execute(
            text(
                """
                INSERT INTO public.sql_templates (id, name, sql_text, scope, report_id)
                VALUES (gen_random_uuid(), 'Rpt Tpl', 'SELECT 1', 'report', :rid)
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["tpl"] = str(tpl)
        conn.execute(
            text(
                "UPDATE public.reports SET default_sql_template_id = :tpl WHERE id = :rid"
            ),
            {"tpl": str(tpl), "rid": str(r)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.scenario_filter_key_map (id, report_id, fe_label, be_column)
                VALUES (gen_random_uuid(), :rid, 'Region', 'region')
                """
            ),
            {"rid": str(r)},
        )
        prerun = conn.execute(
            text(
                """
                INSERT INTO public.prerun_scripts (id, report_id, name, playwright_code, steps)
                VALUES (gen_random_uuid(), :rid, 'Pre', 'await page.goto("/");', '[]'::jsonb)
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["prerun"] = str(prerun)
        s = conn.execute(
            text(
                """
                INSERT INTO public.scenarios
                  (id, report_id, title, type, criticality, deferred, prerun_id)
                VALUES
                  (gen_random_uuid(), :rid, 'Case One', 'warehouse_match', 'high', false, :prerun)
                RETURNING id
                """
            ),
            {"rid": str(r), "prerun": str(prerun)},
        ).scalar_one()
        ids["s"] = str(s)
        script = conn.execute(
            text(
                """
                INSERT INTO public.scripts (id, scenario_id, playwright_code, assertion_spec, sql_template_id)
                VALUES (gen_random_uuid(), :sid, 'await expect(page).toHaveTitle(/x/);', '{}'::jsonb, :tpl)
                RETURNING id
                """
            ),
            {"sid": str(s), "tpl": str(tpl)},
        ).scalar_one()
        ids["script"] = str(script)
        conn.execute(
            text(
                """
                INSERT INTO public.scenario_filter_matrix (id, scenario_id, label, filters)
                VALUES (gen_random_uuid(), :sid, 'combo_1', '{"Region":"EU"}'::jsonb)
                """
            ),
            {"sid": str(s)},
        )
        run = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, trigger_source)
                VALUES (gen_random_uuid(), 'report', :rid, 'running', 'manual')
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["run"] = str(run)
        conn.execute(
            text(
                """
                INSERT INTO public.test_results (id, run_id, scenario_id, status)
                VALUES (gen_random_uuid(), :run, :sid, 'pass')
                """
            ),
            {"run": str(run), "sid": str(s)},
        )
        sched = conn.execute(
            text(
                """
                INSERT INTO public.schedules
                  (id, scope_type, scope_id, cron, enabled, comparator, timezone)
                VALUES
                  (gen_random_uuid(), 'report', :rid, '0 * * * *', true, 'eq', 'UTC')
                RETURNING id
                """
            ),
            {"rid": str(r)},
        ).scalar_one()
        ids["sched"] = str(sched)
    eng.dispose()
    return ids


def test_csrf_required_on_write(app_client, database_url):
    _login(app_client, database_url, email="csrf-w@example.com")
    r = app_client.post("/api/v1/workstreams", json={"name": "X"})
    assert r.status_code == 403
    assert r.json() == {"error": "csrf_required"}


def test_workstream_screen_scenario_crud_and_snapshot(app_client, database_url):
    _login(app_client, database_url, email="crud-w@example.com")
    ws = app_client.post(
        "/api/v1/workstreams", json={"name": "New WS"}, headers=CSRF
    )
    assert ws.status_code == 201
    wid = ws.json()["id"]

    renamed = app_client.patch(
        f"/api/v1/workstreams/{wid}", json={"name": "Renamed WS"}, headers=CSRF
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Renamed WS"

    screen = app_client.post(
        "/api/v1/screens",
        json={
            "name": "Scr",
            "url": "https://example.invalid/s",
            "workstream_id": wid,
        },
        headers=CSRF,
    )
    assert screen.status_code == 201
    rid = screen.json()["id"]

    patched = app_client.patch(
        f"/api/v1/screens/{rid}",
        json={"name": "Scr2", "url": "https://example.invalid/s2"},
        headers=CSRF,
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Scr2"

    sc = app_client.post(
        f"/api/v1/screens/{rid}/scenarios",
        json={"title": "T1", "type": "warehouse_match", "criticality": "medium"},
        headers=CSRF,
    )
    assert sc.status_code == 201
    sid = sc.json()["id"]

    # Snapshot trigger bumped version on INSERT
    eng = _sa(database_url)
    with eng.connect() as conn:
        vcount = conn.execute(
            text(
                "SELECT count(*)::int FROM public.scenario_versions WHERE scenario_id = CAST(:id AS uuid)"
            ),
            {"id": sid},
        ).scalar_one()
        assert vcount >= 1
        vmax = conn.execute(
            text(
                "SELECT max(version)::int FROM public.scenario_versions WHERE scenario_id = CAST(:id AS uuid)"
            ),
            {"id": sid},
        ).scalar_one()
    eng.dispose()

    sc2 = app_client.patch(
        f"/api/v1/screens/{rid}/scenarios/{sid}",
        json={"criticality": "high", "deferred": True},
        headers=CSRF,
    )
    assert sc2.status_code == 200
    assert sc2.json()["criticality"] == "high"
    assert sc2.json()["deferred"] is True

    eng = _sa(database_url)
    with eng.connect() as conn:
        vmax2 = conn.execute(
            text(
                "SELECT max(version)::int FROM public.scenario_versions WHERE scenario_id = CAST(:id AS uuid)"
            ),
            {"id": sid},
        ).scalar_one()
        assert vmax2 == vmax + 1
    eng.dispose()

    mx = app_client.put(
        f"/api/v1/screens/{rid}/scenarios/{sid}/filter-matrix",
        json={"items": [{"label": "c1", "filters": {"A": "1"}}]},
        headers=CSRF,
    )
    assert mx.status_code == 200
    assert mx.json()["count"] == 1

    prerun = app_client.put(
        f"/api/v1/screens/{rid}/prerun",
        json={"name": "P", "playwright_code": "await page.goto('/');"},
        headers=CSRF,
    )
    assert prerun.status_code == 200
    assert prerun.json()["name"] == "P"


def test_delete_preview_and_cascade_counts(app_client, database_url):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="del-w@example.com")

    prev = app_client.get(
        f"/api/v1/screens/{ids['r']}/scenarios/{ids['s']}/delete-preview",
        headers=CSRF,
    )
    assert prev.status_code == 200
    counts = prev.json()["counts"]
    assert counts["scripts"] >= 1
    assert counts["filter_matrix"] >= 1
    assert counts["test_results"] >= 1
    assert counts["scenario_versions"] >= 1  # insert trigger

    screen_prev = app_client.get(
        f"/api/v1/screens/{ids['r']}/delete-preview", headers=CSRF
    )
    assert screen_prev.status_code == 200
    sc = screen_prev.json()["counts"]
    assert sc["scenarios"] >= 1
    assert sc["sql_templates"] >= 1
    assert sc["report_schedules"] >= 1
    assert sc["report_runs"] >= 1

    deleted = app_client.delete(
        f"/api/v1/screens/{ids['r']}/scenarios/{ids['s']}", headers=CSRF
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    eng = _sa(database_url)
    with eng.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM public.scenarios WHERE id = CAST(:id AS uuid)"),
                {"id": ids["s"]},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM public.scripts WHERE scenario_id = CAST(:id AS uuid)"
                ),
                {"id": ids["s"]},
            ).scalar_one()
            == 0
        )
    eng.dispose()


def test_duplicate_screen_and_workstream(app_client, database_url):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="dup-w@example.com")

    dup = app_client.post(
        f"/api/v1/screens/{ids['r']}/duplicate", headers=CSRF
    )
    assert dup.status_code == 201
    new_rid = dup.json()["id"]
    assert "(copy)" in dup.json()["name"]

    eng = _sa(database_url)
    with eng.connect() as conn:
        # schedules / runs / results not copied
        assert (
            conn.execute(
                text(
                    """
                    SELECT count(*) FROM public.schedules
                    WHERE scope_type='report' AND scope_id = CAST(:id AS uuid)
                    """
                ),
                {"id": new_rid},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    """
                    SELECT count(*) FROM public.runs
                    WHERE scope_type='report' AND scope_id = CAST(:id AS uuid)
                    """
                ),
                {"id": new_rid},
            ).scalar_one()
            == 0
        )
        new_sids = [
            str(x)
            for x in conn.execute(
                text(
                    "SELECT id FROM public.scenarios WHERE report_id = CAST(:id AS uuid)"
                ),
                {"id": new_rid},
            ).scalars()
        ]
        assert len(new_sids) == 1
        assert (
            conn.execute(
                text(
                    """
                    SELECT count(*) FROM public.test_results
                    WHERE scenario_id = CAST(:id AS uuid)
                    """
                ),
                {"id": new_sids[0]},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    """
                    SELECT count(*) FROM public.scripts
                    WHERE scenario_id = CAST(:id AS uuid)
                    """
                ),
                {"id": new_sids[0]},
            ).scalar_one()
            == 1
        )
        # script insert fires scripts_snapshot
        assert (
            conn.execute(
                text(
                    """
                    SELECT count(*) FROM public.script_versions sv
                    JOIN public.scripts s ON s.id = sv.script_id
                    WHERE s.scenario_id = CAST(:id AS uuid)
                    """
                ),
                {"id": new_sids[0]},
            ).scalar_one()
            >= 1
        )
        # report-scoped template remapped
        new_tpl = conn.execute(
            text(
                "SELECT default_sql_template_id FROM public.reports WHERE id = CAST(:id AS uuid)"
            ),
            {"id": new_rid},
        ).scalar_one()
        assert new_tpl is not None
        assert str(new_tpl) != ids["tpl"]
    eng.dispose()

    dup_sc = app_client.post(
        f"/api/v1/screens/{new_rid}/scenarios/{new_sids[0]}/duplicate",
        headers=CSRF,
    )
    assert dup_sc.status_code == 201
    assert "(copy)" in dup_sc.json()["title"]

    ws_dup = app_client.post(
        f"/api/v1/workstreams/{ids['ws']}/duplicate", headers=CSRF
    )
    assert ws_dup.status_code == 201
    assert "(copy)" in ws_dup.json()["name"]


def test_schedule_admin_matrix(app_client, database_url):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="sched-user-w@example.com", role="user")
    r = app_client.post(
        f"/api/v1/screens/{ids['r']}/schedules",
        json={"cron": "0 1 * * *", "comparator": "eq", "timezone": "UTC"},
        headers=CSRF,
    )
    assert r.status_code == 403
    assert r.json() == {"error": "admin_required"}

    app_client.cookies.clear()
    _login(app_client, database_url, email="sched-admin-w@example.com", role="admin")
    created = app_client.post(
        f"/api/v1/screens/{ids['r']}/schedules",
        json={"cron": "0 1 * * *", "comparator": "eq", "timezone": "UTC"},
        headers=CSRF,
    )
    assert created.status_code == 201
    sid = created.json()["id"]
    patched = app_client.patch(
        f"/api/v1/screens/{ids['r']}/schedules/{sid}",
        json={"enabled": False},
        headers=CSRF,
    )
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False
    deleted = app_client.delete(
        f"/api/v1/screens/{ids['r']}/schedules/{sid}", headers=CSRF
    )
    assert deleted.status_code == 204


def test_workstream_schedule_admin_matrix(app_client, database_url):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="ws-sched-user@example.com", role="user")
    r = app_client.post(
        f"/api/v1/workstreams/{ids['ws']}/schedules",
        json={"cron": "0 7 * * 1-5", "comparator": "eq", "timezone": "UTC"},
        headers=CSRF,
    )
    assert r.status_code == 403
    assert r.json() == {"error": "admin_required"}

    app_client.cookies.clear()
    _login(app_client, database_url, email="ws-sched-admin@example.com", role="admin")
    listed_empty = app_client.get(f"/api/v1/workstreams/{ids['ws']}/schedules")
    assert listed_empty.status_code == 200
    assert listed_empty.json()["admin_only"] is False
    assert listed_empty.json()["items"] == []

    created = app_client.post(
        f"/api/v1/workstreams/{ids['ws']}/schedules",
        json={"cron": "0 7 * * 1-5", "comparator": "eq", "timezone": "UTC"},
        headers=CSRF,
    )
    assert created.status_code == 201
    sid = created.json()["id"]
    listed = app_client.get(f"/api/v1/workstreams/{ids['ws']}/schedules")
    assert listed.status_code == 200
    assert any(i["id"] == sid for i in listed.json()["items"])
    patched = app_client.patch(
        f"/api/v1/workstreams/{ids['ws']}/schedules/{sid}",
        json={"enabled": False},
        headers=CSRF,
    )
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False
    deleted = app_client.delete(
        f"/api/v1/workstreams/{ids['ws']}/schedules/{sid}", headers=CSRF
    )
    assert deleted.status_code == 204


def test_cancel_and_delete_run(app_client, database_url):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="run-w@example.com")
    cancelled = app_client.post(
        f"/api/v1/runs/{ids['run']}/cancel", headers=CSRF
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    again = app_client.post(
        f"/api/v1/runs/{ids['run']}/cancel", headers=CSRF
    )
    assert again.status_code == 409

    deleted = app_client.delete(f"/api/v1/runs/{ids['run']}", headers=CSRF)
    assert deleted.status_code == 200


def test_validation_limits(app_client, database_url):
    _login(app_client, database_url, email="val-w@example.com")
    ws = app_client.post(
        "/api/v1/workstreams", json={"name": "V"}, headers=CSRF
    ).json()["id"]
    bad = app_client.post(
        "/api/v1/screens",
        json={"name": "", "url": "https://x", "workstream_id": ws},
        headers=CSRF,
    )
    assert bad.status_code in (400, 422)

    long_code = "x" * (500 * 1024 + 1)
    screen = app_client.post(
        "/api/v1/screens",
        json={"name": "S", "url": "https://example.invalid/v", "workstream_id": ws},
        headers=CSRF,
    ).json()["id"]
    prerun = app_client.put(
        f"/api/v1/screens/{screen}/prerun",
        json={"name": "P", "playwright_code": long_code},
        headers=CSRF,
    )
    assert prerun.status_code == 400
    assert prerun.json() == {"error": "invalid_input"}


def test_workstream_delete_cascade(app_client, database_url):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="wsdel@example.com")
    prev = app_client.get(
        f"/api/v1/workstreams/{ids['ws']}/delete-preview", headers=CSRF
    )
    assert prev.status_code == 200
    assert prev.json()["counts"]["screens"] >= 1
    assert prev.json()["counts"]["brands"] >= 1

    deleted = app_client.delete(
        f"/api/v1/workstreams/{ids['ws']}", headers=CSRF
    )
    assert deleted.status_code == 200
    eng = _sa(database_url)
    with eng.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM public.workstreams WHERE id = CAST(:id AS uuid)"
                ),
                {"id": ids["ws"]},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM public.reports WHERE id = CAST(:id AS uuid)"
                ),
                {"id": ids["r"]},
            ).scalar_one()
            == 0
        )
    eng.dispose()


def test_options_no_secrets(app_client, database_url):
    _seed_tree(database_url)
    _login(app_client, database_url, email="opts-w@example.com")
    # seed a credential with secret
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, username, password_secret_ref)
                VALUES (gen_random_uuid(), 'C', 'u', 'arn:secret:nope')
                """
            )
        )
    eng.dispose()
    r = app_client.get("/api/v1/screens/options", headers=CSRF)
    assert r.status_code == 200
    body = r.json()
    blob = str(body)
    assert "arn:secret" not in blob
    assert "password_secret_ref" not in blob


def test_unknown_ids_404(app_client, database_url):
    _login(app_client, database_url, email="404-w@example.com")
    missing = str(uuid4())
    assert (
        app_client.delete(f"/api/v1/screens/{missing}", headers=CSRF).status_code
        == 404
    )


def test_writes_module_has_no_supabase_host():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src" / "rtb_backend" / "screens"
    blob = (root / "writes.py").read_text(encoding="utf-8") + (
        root / "routes.py"
    ).read_text(encoding="utf-8")
    assert "supabase.co" not in blob.lower()


def _fingerprint(database_url: str, report_id: str) -> dict[str, int]:
    """Row counts tied to one screen — used to prove rollback left DB unchanged."""
    eng = _sa(database_url)
    with eng.connect() as conn:
        params = {"rid": report_id}
        out = {
            "reports": int(
                conn.execute(
                    text(
                        "SELECT count(*)::int FROM public.reports WHERE id = CAST(:rid AS uuid)"
                    ),
                    params,
                ).scalar_one()
            ),
            "scenarios": int(
                conn.execute(
                    text(
                        "SELECT count(*)::int FROM public.scenarios WHERE report_id = CAST(:rid AS uuid)"
                    ),
                    params,
                ).scalar_one()
            ),
            "scripts": int(
                conn.execute(
                    text(
                        """
                        SELECT count(*)::int FROM public.scripts s
                        JOIN public.scenarios sc ON sc.id = s.scenario_id
                        WHERE sc.report_id = CAST(:rid AS uuid)
                        """
                    ),
                    params,
                ).scalar_one()
            ),
            "filter_matrix": int(
                conn.execute(
                    text(
                        """
                        SELECT count(*)::int FROM public.scenario_filter_matrix m
                        JOIN public.scenarios sc ON sc.id = m.scenario_id
                        WHERE sc.report_id = CAST(:rid AS uuid)
                        """
                    ),
                    params,
                ).scalar_one()
            ),
            "test_results": int(
                conn.execute(
                    text(
                        """
                        SELECT count(*)::int FROM public.test_results t
                        JOIN public.scenarios sc ON sc.id = t.scenario_id
                        WHERE sc.report_id = CAST(:rid AS uuid)
                        """
                    ),
                    params,
                ).scalar_one()
            ),
            "sql_templates": int(
                conn.execute(
                    text(
                        "SELECT count(*)::int FROM public.sql_templates WHERE report_id = CAST(:rid AS uuid)"
                    ),
                    params,
                ).scalar_one()
            ),
            "prerun": int(
                conn.execute(
                    text(
                        "SELECT count(*)::int FROM public.prerun_scripts WHERE report_id = CAST(:rid AS uuid)"
                    ),
                    params,
                ).scalar_one()
            ),
            "schedules": int(
                conn.execute(
                    text(
                        """
                        SELECT count(*)::int FROM public.schedules
                        WHERE scope_type = 'report' AND scope_id = CAST(:rid AS uuid)
                        """
                    ),
                    params,
                ).scalar_one()
            ),
            "all_reports": int(
                conn.execute(text("SELECT count(*)::int FROM public.reports")).scalar_one()
            ),
            "all_scenarios": int(
                conn.execute(text("SELECT count(*)::int FROM public.scenarios")).scalar_one()
            ),
        }
    eng.dispose()
    return out


def test_delete_screen_rolls_back_when_forced_midway_error(
    app_client, database_url, monkeypatch
):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="rollback-del@example.com")
    before = _fingerprint(database_url, ids["r"])

    from rtb_backend.screens import writes

    real = writes._delete_scenario_children

    def boom(db, scenario_ids):
        real(db, scenario_ids)
        raise RuntimeError("forced mid-cascade delete failure")

    monkeypatch.setattr(writes, "_delete_scenario_children", boom)

    # TestClient re-raises unhandled errors; get_db still rolls back.
    with pytest.raises(RuntimeError, match="forced mid-cascade delete failure"):
        app_client.delete(f"/api/v1/screens/{ids['r']}", headers=CSRF)

    after = _fingerprint(database_url, ids["r"])
    assert after == before


def test_duplicate_screen_rolls_back_when_forced_midway_error(
    app_client, database_url, monkeypatch
):
    ids = _seed_tree(database_url)
    _login(app_client, database_url, email="rollback-dup@example.com")
    before = _fingerprint(database_url, ids["r"])
    before_global = {
        "all_reports": before["all_reports"],
        "all_scenarios": before["all_scenarios"],
    }

    from rtb_backend.screens import writes

    def boom(*_a, **_k):
        raise RuntimeError("forced mid-duplicate failure")

    monkeypatch.setattr(writes, "_clone_script", boom)

    with pytest.raises(RuntimeError, match="forced mid-duplicate failure"):
        app_client.post(f"/api/v1/screens/{ids['r']}/duplicate", headers=CSRF)

    after = _fingerprint(database_url, ids["r"])
    assert after == before
    # No leftover copy rows either.
    eng = _sa(database_url)
    with eng.connect() as conn:
        copies = int(
            conn.execute(
                text("SELECT count(*)::int FROM public.reports WHERE name LIKE '%(copy)%'")
            ).scalar_one()
        )
        assert copies == 0
        assert (
            int(conn.execute(text("SELECT count(*)::int FROM public.reports")).scalar_one())
            == before_global["all_reports"]
        )
        assert (
            int(
                conn.execute(text("SELECT count(*)::int FROM public.scenarios")).scalar_one()
            )
            == before_global["all_scenarios"]
        )
    eng.dispose()
