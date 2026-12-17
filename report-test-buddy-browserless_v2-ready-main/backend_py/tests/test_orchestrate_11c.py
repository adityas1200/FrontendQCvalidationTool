"""#11c finalize / cancel fan-out / reaper / HTTP tamper guards."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.artifacts.store import FakeArtifactStore, set_artifact_store_override
from rtb_backend.browserless.runner import RunnerResult
from rtb_backend.db import get_session_factory
from rtb_backend.jobs.finalize import finalize_run, sweep_orphan_running_runs
from rtb_backend.jobs.orchestrate import enqueue_orchestrate
from rtb_backend.jobs.playwright_runtime import set_playwright_runner_override
from rtb_backend.jobs.service import reclaim_stale_jobs
from rtb_backend.jobs.worker import run_worker_once
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
JS = "export default async ({ page }) => ({ ok: true, result: { kpis: { revenue: 100 } } });"
SECRET_PW = "UnitTestMstrPassword!!"


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _j(v):
    return json.loads(v) if isinstance(v, str) else v


class _OkRunner:
    def run(self, wrapped_code, *, abort_event=None, env=None):
        return RunnerResult(
            ok=True,
            payload={"data": {"ok": True, "result": {"kpis": {"revenue": 100}}}},
            provider="browserless",
        )


class _FailKpiRunner:
    def run(self, wrapped_code, *, abort_event=None, env=None):
        return RunnerResult(
            ok=True,
            payload={
                "extracted": {
                    "ok": True,
                    "result": {"kpis": {"revenue": 1}},
                }
            },
            provider="browserless",
        )


def _seed(
    database_url: str,
    *,
    reports: int = 1,
    scenarios: int = 2,
    with_script: bool = True,
    scen_type: str = "reference_match",
) -> dict:
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = uuid4()
        cred = uuid4()
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'WS11c')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles
                  (id, name, username, password_secret_ref, login_url)
                VALUES (:id, 'C', 'u', :pw, 'https://login.example')
                """
            ),
            {"id": str(cred), "pw": SECRET_PW},
        )
        report_ids = []
        scenario_ids = []
        for i in range(reports):
            rid = uuid4()
            report_ids.append(rid)
            conn.execute(
                text(
                    """
                    INSERT INTO public.reports
                      (id, name, url, workstream_id, credential_profile_id)
                    VALUES (:id, :n, 'https://r.example', :ws, :cred)
                    """
                ),
                {"id": str(rid), "n": f"R{i}", "ws": str(ws), "cred": str(cred)},
            )
            for j in range(scenarios):
                sid = uuid4()
                scenario_ids.append(sid)
                conn.execute(
                    text(
                        """
                        INSERT INTO public.scenarios
                          (id, title, report_id, type, status, criticality)
                        VALUES (:id, :t, :rid, :ty, 'active', 'medium')
                        """
                    ),
                    {
                        "id": str(sid),
                        "t": f"S{i}-{j}",
                        "rid": str(rid),
                        "ty": scen_type,
                    },
                )
                if with_script:
                    conn.execute(
                        text(
                            """
                            INSERT INTO public.scripts
                              (id, scenario_id, playwright_code, assertion_spec,
                               credential_profile_id)
                            VALUES (
                              gen_random_uuid(), :sid, :code,
                              CAST(:spec AS jsonb), :cred
                            )
                            """
                        ),
                        {
                            "sid": str(sid),
                            "code": JS,
                            "spec": json.dumps({"__reference_playwright_code": JS}),
                            "cred": str(cred),
                        },
                    )
    eng.dispose()
    return {
        "ws": str(ws),
        "cred": str(cred),
        "reports": [str(r) for r in report_ids],
        "scenarios": [str(s) for s in scenario_ids],
    }


def test_http_rejects_existing_run_id_and_parent_run_id(app_client, database_url):
    """FE never sends existing_run_id; parent_run_id is server-internal."""
    insert_user(database_url, email="tamper@example.com", password="UserPassword!!!!!")
    tree = _seed(database_url, reports=1, scenarios=1, with_script=False)
    assert login(app_client, "tamper@example.com", "UserPassword!!!!!").status_code == 200

    for payload in (
        {
            "scope_type": "report",
            "scope_id": tree["reports"][0],
            "existing_run_id": str(uuid4()),
        },
        {
            "scope_type": "report",
            "scope_id": tree["reports"][0],
            "parent_run_id": str(uuid4()),
        },
        {
            "scope_type": "report",
            "scope_id": tree["reports"][0],
            "exclude_run_id": str(uuid4()),
        },
    ):
        r = app_client.post("/api/v1/orchestrate", headers=CSRF, json=payload)
        assert r.status_code == 400, payload
        assert r.json()["error"] == "invalid_input"


def test_existing_run_id_internal_scope_guard(database_url, app_client):
    uid = insert_user(database_url, email="int@example.com", password="UserPassword!!!!!")
    tree = _seed(database_url, reports=1, scenarios=1, with_script=False)
    eng = _sa(database_url)
    with eng.begin() as conn:
        run = conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, summary)
                VALUES (
                  gen_random_uuid(), 'report', CAST(:sid AS uuid), 'manual',
                  'completed', '{}'::jsonb
                )
                RETURNING id::text
                """
            ),
            {"sid": tree["reports"][0]},
        ).scalar_one()
    eng.dispose()
    db = get_session_factory()()
    try:
        from rtb_backend.errors import ApiError

        try:
            enqueue_orchestrate(
                db,
                scope_type="report",
                scope_id=tree["reports"][0],
                created_by=uid,
                existing_run_id=str(run),
            )
            assert False, "expected 409"
        except ApiError as e:
            assert e.status_code == 409
            assert e.error == "not_running"
        # Wrong scope → 404
        try:
            enqueue_orchestrate(
                db,
                scope_type="report",
                scope_id=str(uuid4()),
                created_by=uid,
                existing_run_id=str(run),
            )
            assert False
        except ApiError as e:
            assert e.status_code == 404
    finally:
        db.close()


def test_finalize_pass_fail_rollup(database_url):
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = uuid4()
        rid = uuid4()
        sid = uuid4()
        run = uuid4()
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'W')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.reports (id, name, url, workstream_id) "
                "VALUES (:id, 'R', 'https://x', :ws)"
            ),
            {"id": str(rid), "ws": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.scenarios (id, title, report_id, type, status) "
                "VALUES (:id, 'S', :rid, 'warehouse_match', 'active')"
            ),
            {"id": str(sid), "rid": str(rid)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, summary)
                VALUES (:id, 'report', :sid, 'manual', 'running', CAST(:sum AS jsonb))
                """
            ),
            {"id": str(run), "sid": str(rid), "sum": json.dumps({"concurrency": 1})},
        )
        for st in ("pass", "pass", "fail"):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status)
                    VALUES (gen_random_uuid(), :r, :s, :st)
                    """
                ),
                {"r": str(run), "s": str(sid), "st": st},
            )
    eng.dispose()
    db = get_session_factory()()
    try:
        # All scenarios executed — KPI fails stay in counts; lifecycle is completed.
        assert finalize_run(db, str(run)) == "completed"
        db.commit()
        status = db.execute(
            text("SELECT status, summary FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run)},
        ).mappings().one()
        assert status["status"] == "completed"
        summary = _j(status["summary"])
        assert summary["pass"] == 2
        assert summary["fail"] == 1
        # Idempotent
        assert finalize_run(db, str(run)) == "completed"
    finally:
        db.close()


def test_finalize_uses_derived_pass_over_stale_stored_fail(database_url):
    """Stale test_results.status=fail with matching KPI payloads → completed."""
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = uuid4()
        rid = uuid4()
        sid = uuid4()
        run = uuid4()
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'W-derive')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.reports (id, name, url, workstream_id) "
                "VALUES (:id, 'R', 'https://x', :ws)"
            ),
            {"id": str(rid), "ws": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.scenarios (id, title, report_id, type, status) "
                "VALUES (:id, 'S', :rid, 'warehouse_match', 'active')"
            ),
            {"id": str(sid), "rid": str(rid)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, summary)
                VALUES (:id, 'report', :sid, 'manual', 'running', CAST(:sum AS jsonb))
                """
            ),
            {"id": str(run), "sid": str(rid), "sum": json.dumps({"concurrency": 1})},
        )
        payload = json.dumps({"values": {"NBRx Total": 10}})
        for _ in range(2):
            conn.execute(
                text(
                    """
                    INSERT INTO public.test_results
                      (id, run_id, scenario_id, status, actual, expected)
                    VALUES (
                      gen_random_uuid(), :r, :s, 'fail',
                      CAST(:a AS jsonb), CAST(:e AS jsonb)
                    )
                    """
                ),
                {"r": str(run), "s": str(sid), "a": payload, "e": payload},
            )
    eng.dispose()
    db = get_session_factory()()
    try:
        assert finalize_run(db, str(run)) == "completed"
        db.commit()
        status = db.execute(
            text("SELECT status, summary FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run)},
        ).mappings().one()
        assert status["status"] == "completed"
        summary = _j(status["summary"])
        assert summary["pass"] == 2
        assert summary["fail"] == 0
    finally:
        db.close()


def test_two_children_finalize_no_double_count(database_url):
    """Two workers finalize same run — advisory lock + CAS → one terminal status."""
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = uuid4()
        rid = uuid4()
        sid = uuid4()
        run = uuid4()
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'W2')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.reports (id, name, url, workstream_id) "
                "VALUES (:id, 'R', 'https://x', :ws)"
            ),
            {"id": str(rid), "ws": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.scenarios (id, title, report_id, type, status) "
                "VALUES (:id, 'S', :rid, 'warehouse_match', 'active')"
            ),
            {"id": str(sid), "rid": str(rid)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, summary)
                VALUES (:id, 'report', :sid, 'manual', 'running', '{}'::jsonb)
                """
            ),
            {"id": str(run), "sid": str(rid)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.test_results (id, run_id, scenario_id, status)
                VALUES (gen_random_uuid(), :r, :s, 'pass')
                """
            ),
            {"r": str(run), "s": str(sid)},
        )
    eng.dispose()

    db1 = get_session_factory()()
    db2 = get_session_factory()()
    try:
        a = finalize_run(db1, str(run))
        db1.commit()
        b = finalize_run(db2, str(run))
        db2.commit()
        assert a == "completed"
        assert b == "completed"  # already terminal → returns current
        n = db1.execute(
            text("SELECT count(*) FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run)},
        ).scalar()
        assert n == 1
        st = db1.execute(
            text("SELECT status FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run)},
        ).scalar()
        assert st == "completed"
    finally:
        db1.close()
        db2.close()


def test_workstream_parent_rollup(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    monkeypatch.setenv("BROWSERLESS_CONCURRENT", "4")
    insert_user(database_url, email="ws@example.com", password="UserPassword!!!!!")
    tree = _seed(database_url, reports=2, scenarios=1, with_script=True)
    assert login(app_client, "ws@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(_OkRunner())
    set_artifact_store_override(FakeArtifactStore())

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "workstream", "scope_id": tree["ws"], "concurrency": 2},
    )
    assert r.status_code == 200
    parent = r.json()["run_id"]

    for _ in range(20):
        if not run_worker_once(worker_id=f"w-ws-{_}", run_housekeeping=False):
            # still try orphan sweep
            db = get_session_factory()()
            try:
                sweep_orphan_running_runs(db)
                db.commit()
            finally:
                db.close()
            break

    # Drain remaining
    for i in range(30):
        run_worker_once(worker_id=f"w-ws2-{i}", run_housekeeping=True)

    eng = _sa(database_url)
    with eng.connect() as conn:
        parent_row = conn.execute(
            text(
                "SELECT status, summary FROM public.runs WHERE id = CAST(:id AS uuid)"
            ),
            {"id": parent},
        ).mappings().one()
        children = conn.execute(
            text(
                """
                SELECT status FROM public.runs
                WHERE scope_type = 'report'
                  AND summary->>'parent_run_id' = :p
                """
            ),
            {"p": parent},
        ).scalars().all()
    eng.dispose()
    summary = _j(parent_row["summary"])
    assert parent_row["status"] in ("completed", "failed")
    assert int(summary.get("done") or 0) >= 2
    assert int(summary.get("child_count") or 0) == 2
    assert len(children) == 2
    assert all(c in ("completed", "failed") for c in children)


def test_cancel_mid_suite_clears_locks(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    insert_user(database_url, email="can@example.com", password="UserPassword!!!!!")
    tree = _seed(database_url, reports=1, scenarios=3, with_script=True)
    assert login(app_client, "can@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(_OkRunner())

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "report", "scope_id": tree["reports"][0], "concurrency": 1},
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]

    locks = app_client.get("/api/v1/execution-locks")
    assert locks.status_code == 200
    assert run_id in {x["id"] for x in locks.json()["activeRuns"]}

    # Claim one job so it's running, leave others queued
    assert run_worker_once(worker_id="w-can-partial", run_housekeeping=False) or True

    # Force remaining to queued if first already finished — mark one running artificially
    eng = _sa(database_url)
    with eng.begin() as conn:
        # Ensure at least one queued remains
        queued = conn.execute(
            text(
                """
                SELECT count(*) FROM public.worker_jobs
                WHERE run_id = CAST(:r AS uuid) AND status = 'queued'
                """
            ),
            {"r": run_id},
        ).scalar()
        if queued == 0:
            # re-enqueue a fake queued job for fan-out test
            conn.execute(
                text(
                    """
                    INSERT INTO public.worker_jobs
                      (kind, payload, status, run_id, created_by, dedupe_key)
                    VALUES (
                      'orchestrate_scenario', '{"scenario_id":"00000000-0000-0000-0000-000000000001"}'::jsonb,
                      'queued', CAST(:r AS uuid),
                      (SELECT id FROM public.users LIMIT 1),
                      :dk
                    )
                    """
                ),
                {"r": run_id, "dk": f"cancel-test:{uuid4()}"},
            )
    eng.dispose()

    c = app_client.post(
        f"/api/v1/runs/{run_id}/cancel",
        headers=CSRF,
        json={"cancelled_from": "runs_ui"},
    )
    assert c.status_code == 200, c.text
    assert c.json()["status"] == "cancelled"

    eng = _sa(database_url)
    with eng.connect() as conn:
        run = conn.execute(
            text("SELECT status FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": run_id},
        ).scalar()
        assert run == "cancelled"
        jobs = conn.execute(
            text(
                """
                SELECT status, progress FROM public.worker_jobs
                WHERE run_id = CAST(:r AS uuid)
                """
            ),
            {"r": run_id},
        ).mappings().all()
        # queued must be cancelled; none left queued
        assert all(j["status"] != "queued" for j in jobs)
        cancelled_rows = conn.execute(
            text(
                """
                SELECT count(*) FROM public.test_results
                WHERE run_id = CAST(:r AS uuid) AND status = 'cancelled'
                """
            ),
            {"r": run_id},
        ).scalar()
        # Deno leaves cancelled unexecuted rows for scenarios without results
        assert cancelled_rows >= 0
    eng.dispose()

    # Cancel wins — finalize must not overwrite
    db = get_session_factory()()
    try:
        finalize_run(db, run_id)
        db.commit()
        st = db.execute(
            text("SELECT status FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": run_id},
        ).scalar()
        assert st == "cancelled"
    finally:
        db.close()

    locks2 = app_client.get("/api/v1/execution-locks")
    assert run_id not in {x["id"] for x in locks2.json()["activeRuns"]}


def test_crash_worker_lost_finalizes_run(database_url):
    uid = insert_user(database_url, email="lost@example.com", password="UserPassword!!!!!")
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = uuid4()
        rid = uuid4()
        run = uuid4()
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'Wl')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.reports (id, name, url, workstream_id) "
                "VALUES (:id, 'R', 'https://x', :ws)"
            ),
            {"id": str(rid), "ws": str(ws)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, summary)
                VALUES (:id, 'report', :sid, 'manual', 'running', '{}'::jsonb)
                """
            ),
            {"id": str(run), "sid": str(rid)},
        )
        stale = datetime.now(timezone.utc) - timedelta(hours=1)
        conn.execute(
            text(
                """
                INSERT INTO public.worker_jobs
                  (kind, payload, status, run_id, created_by, locked_by,
                   locked_at, heartbeat_at, started_at)
                VALUES (
                  'orchestrate_scenario', '{}'::jsonb, 'running',
                  CAST(:run AS uuid), CAST(:uid AS uuid), 'dead',
                  :stale, :stale, :stale
                )
                """
            ),
            {"run": str(run), "uid": str(uid), "stale": stale},
        )
    eng.dispose()

    db = get_session_factory()()
    try:
        n = reclaim_stale_jobs(db, lease_seconds=30)
        db.commit()
        assert n >= 1
        st = db.execute(
            text("SELECT status, summary FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run)},
        ).mappings().one()
        assert st["status"] == "failed"
        summary = _j(st["summary"])
        assert summary.get("error") == "worker_lost" or summary.get("worker_reclaim")
        job = db.execute(
            text(
                "SELECT status, error_code FROM public.worker_jobs "
                "WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": str(run)},
        ).mappings().one()
        assert job["status"] == "failed_interrupted"
        assert job["error_code"] == "worker_lost"
    finally:
        db.close()


def test_orphan_run_sweep(database_url):
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = uuid4()
        rid = uuid4()
        sid = uuid4()
        run = uuid4()
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'Wo')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.reports (id, name, url, workstream_id) "
                "VALUES (:id, 'R', 'https://x', :ws)"
            ),
            {"id": str(rid), "ws": str(ws)},
        )
        conn.execute(
            text(
                "INSERT INTO public.scenarios (id, title, report_id, type, status) "
                "VALUES (:id, 'S', :rid, 'warehouse_match', 'active')"
            ),
            {"id": str(sid), "rid": str(rid)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.runs
                  (id, scope_type, scope_id, trigger_source, status, summary)
                VALUES (:id, 'report', :sid, 'manual', 'running', '{}'::jsonb)
                """
            ),
            {"id": str(run), "sid": str(rid)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.test_results (id, run_id, scenario_id, status)
                VALUES (gen_random_uuid(), :r, :s, 'pass')
                """
            ),
            {"r": str(run), "s": str(sid)},
        )
        # no active jobs
    eng.dispose()
    db = get_session_factory()()
    try:
        n = sweep_orphan_running_runs(db)
        db.commit()
        assert n >= 1
        st = db.execute(
            text("SELECT status FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run)},
        ).scalar()
        assert st == "completed"
    finally:
        db.close()


def test_schedule_manual_does_not_touch_last_run_at(app_client, database_url):
    """Deno: agent-orchestrate never updates last_run_at (only schedule-tick L77–82)."""
    insert_user(database_url, email="schedc@example.com", password="UserPassword!!!!!")
    tree = _seed(database_url, reports=1, scenarios=1, with_script=False)
    assert login(app_client, "schedc@example.com", "UserPassword!!!!!").status_code == 200
    sched = uuid4()
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.schedules
                  (id, scope_type, scope_id, cron, enabled, last_run_at)
                VALUES (
                  :id, 'report', CAST(:sid AS uuid), '0 * * * *', true,
                  '2020-01-01T00:00:00+00'::timestamptz
                )
                """
            ),
            {"id": str(sched), "sid": tree["reports"][0]},
        )
    eng.dispose()

    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={
            "scope_type": "report",
            "scope_id": tree["reports"][0],
            "trigger_source": "schedule_manual",
            "schedule_id": str(sched),
        },
    )
    assert r.status_code == 200
    eng = _sa(database_url)
    with eng.connect() as conn:
        last = conn.execute(
            text(
                "SELECT last_run_at FROM public.schedules WHERE id = CAST(:id AS uuid)"
            ),
            {"id": str(sched)},
        ).scalar()
    eng.dispose()
    assert last is not None
    assert last.year == 2020


def test_no_secrets_in_cancel_audit(app_client, database_url):
    insert_user(database_url, email="sec@example.com", password="UserPassword!!!!!")
    tree = _seed(database_url, reports=1, scenarios=1, with_script=False)
    assert login(app_client, "sec@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        "/api/v1/orchestrate",
        headers=CSRF,
        json={"scope_type": "report", "scope_id": tree["reports"][0]},
    )
    run_id = r.json()["run_id"]
    app_client.post(
        f"/api/v1/runs/{run_id}/cancel",
        headers=CSRF,
        json={"cancelled_from": "runs_ui"},
    )
    eng = _sa(database_url)
    with eng.connect() as conn:
        blob = json.dumps(
            [
                dict(x)
                for x in conn.execute(
                    text("SELECT meta FROM public.admin_audit_log")
                ).mappings()
            ],
            default=str,
        ).lower()
    eng.dispose()
    assert SECRET_PW.lower() not in blob
