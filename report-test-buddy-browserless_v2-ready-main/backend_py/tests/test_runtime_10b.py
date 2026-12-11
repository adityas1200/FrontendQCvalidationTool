"""§7 #10b — playwright_runtime enqueue/cancel/runner (P1–P14)."""

from __future__ import annotations

import logging
import threading
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from rtb_backend.browserless.runner import (
    FakeAbortableTransport,
    FunctionRunner,
    validate_browserless_host,
    BrowserlessHostError,
)
from rtb_backend.browserless.timeouts import (
    browserless_http_timeout_s,
    browserless_timeout_ms,
    playwright_job_hard_cap_s,
    timeout_chain_ok,
)
from rtb_backend.jobs.code_artifact import load_code
from rtb_backend.jobs.playwright_runtime import (
    _cap_progress,
    enqueue_playwright_runtime,
    set_playwright_runner_override,
)
from rtb_backend.jobs.service import PLAYWRIGHT_JOB_KIND, reclaim_stale_jobs
from rtb_backend.jobs.worker import run_worker_once
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
SECRET_PW = "UnitTestMstrPassword!!"
SECRET_TOKEN = "bl-unit-test-token"


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS10b') RETURNING id"
            )
        ).scalar_one()
        cred = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, username, password_secret_ref, login_url)
                VALUES (gen_random_uuid(), 'C10b', 'mstr_user', :pw, 'https://login.example')
                RETURNING id
                """
            ),
            {"pw": SECRET_PW},
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, credential_profile_id)
                VALUES (gen_random_uuid(), 'R10b', 'https://report.example', :ws, :cred)
                RETURNING id
                """
            ),
            {"ws": str(ws), "cred": str(cred)},
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios
                  (id, report_id, title, type, criticality, status)
                VALUES (gen_random_uuid(), :rid, 'S10b', 'warehouse_match', 'medium', 'active')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO public.scripts (id, scenario_id, playwright_code, credential_profile_id)
                VALUES (gen_random_uuid(), :sid, :code, :cred)
                """
            ),
            {
                "sid": str(sid),
                "cred": str(cred),
                "code": "export default async ({ page }) => ({ ok: true, result: { kpis: { n: 1 } } });",
            },
        )
        ids.update({"ws": str(ws), "cred": str(cred), "rid": str(rid), "sid": str(sid)})
    eng.dispose()
    return ids


@pytest.fixture
def seeded(database_url, app_client):
    insert_user(
        database_url, email="u10b@example.com", password="UserPassword!!!!!", role="user"
    )
    assert login(app_client, "u10b@example.com", "UserPassword!!!!!").status_code == 200
    ids = _seed(database_url)
    yield ids
    set_playwright_runner_override(None)


# --- P8 timeouts ---


def test_p14_timeout_chain_order(monkeypatch):
    monkeypatch.delenv("BROWSERLESS_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("BROWSERLESS_HTTP_TIMEOUT_S", raising=False)
    monkeypatch.delenv("PLAYWRIGHT_JOB_HARD_CAP_S", raising=False)
    assert browserless_timeout_ms() == 600_000
    assert browserless_http_timeout_s() == 615.0
    assert playwright_job_hard_cap_s() == 660.0
    assert timeout_chain_ok()


# --- P9 host ---


def test_p9_disallowed_host():
    with pytest.raises(BrowserlessHostError) as ei:
        validate_browserless_host(
            "https://evil.example",
            env={"BROWSERLESS_ALLOWED_HOSTS": "127.0.0.1,localhost"},
        )
    assert ei.value.error_code == "browserless_host_not_allowed"


def test_p9_invalid_scheme():
    with pytest.raises(BrowserlessHostError) as ei:
        validate_browserless_host("ftp://127.0.0.1:3000", env={})
    assert ei.value.error_code == "browserless_host_invalid"


# --- P10 cap ---


def test_p10_progress_cap_truncates():
    huge = {"phase": "done", "extracted": {"result": {"html": "x" * 400_000, "kpis": {"a": 1}}}}
    out = _cap_progress(huge)
    assert len(__import__("json").dumps(out).encode()) <= 256 * 1024
    assert "html" not in __import__("json").dumps(out) or out.get("truncated") is True


# --- enqueue / dedupe / race ---


def test_enqueue_returns_job_id_no_run(app_client, seeded, database_url):
    r = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "target": "main"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "job_id" in body
    assert body.get("run_id") is None
    eng = _sa(database_url)
    with eng.connect() as conn:
        n_runs = conn.execute(text("SELECT count(*) FROM public.runs")).scalar()
        kind = conn.execute(
            text("SELECT kind, run_id FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": body["job_id"]},
        ).mappings().one()
    eng.dispose()
    assert n_runs == 0
    assert kind["kind"] == PLAYWRIGHT_JOB_KIND
    assert kind["run_id"] is None


def test_p3_dedupe_same_job_id(app_client, seeded):
    a = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "target": "main"},
    ).json()["job_id"]
    b = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "target": "main"},
    ).json()["job_id"]
    assert a == b


def test_p4_concurrent_post_one_job(app_client, seeded, database_url):
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine, session_scope

    get_settings.cache_clear()
    init_engine(get_settings())
    ids = []
    errors = []

    def worker():
        try:
            db = session_scope()
            try:
                # same user id from first login — use admin insert uid via enqueue directly
                uid = insert_user(
                    database_url,
                    email=f"c{uuid4().hex[:8]}@example.com",
                    password="UserPassword!!!!!",
                )
                jid = enqueue_playwright_runtime(
                    db,
                    scenario_id=seeded["sid"],
                    created_by=uid,
                    mode="headless",
                    target="main",
                )
                db.commit()
                ids.append(str(jid))
            finally:
                db.close()
        except Exception as e:
            errors.append(str(e))

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert not errors, errors
    assert len(ids) == 2
    assert ids[0] == ids[1]
    eng = _sa(database_url)
    with eng.connect() as conn:
        n = conn.execute(
            text(
                """
                SELECT count(*) FROM public.worker_jobs
                WHERE kind = 'playwright_runtime' AND status IN ('queued','running','succeeded','failed','cancelled')
                """
            )
        ).scalar()
    eng.dispose()
    assert n == 1


def test_idor_unknown_scenario(app_client, seeded):
    r = app_client.post(
        f"/api/v1/scenarios/{uuid4()}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert r.status_code == 404


# --- worker success / secrets ---


class _OkRunner:
    def run(self, wrapped_code, *, abort_event=None, env=None):
        from rtb_backend.browserless.runner import RunnerResult

        return RunnerResult(
            ok=True,
            payload={"data": {"ok": True, "result": {"kpis": {"n": 1}}}},
            provider="browserless",
        )


def test_worker_success_and_no_secrets_in_job(app_client, seeded, database_url, monkeypatch, caplog):
    monkeypatch.setenv("BROWSERLESS_TOKEN", SECRET_TOKEN)
    monkeypatch.setenv("BROWSERLESS_HOST", "http://127.0.0.1:3000")
    set_playwright_runner_override(_OkRunner())
    caplog.set_level(logging.INFO)
    r = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "target": "main"},
    )
    assert r.status_code == 200
    assert run_worker_once(worker_id="w10b", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT status, payload::text AS payload, progress::text AS progress, error_code, run_id
                FROM public.worker_jobs
                WHERE kind = 'playwright_runtime'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
    eng.dispose()
    assert row["status"] == "succeeded"
    # 10c: main success persists a run and links worker_jobs.run_id
    assert row["run_id"] is not None
    blob = (row["payload"] or "") + (row["progress"] or "") + caplog.text
    assert SECRET_PW not in blob
    assert SECRET_TOKEN not in blob
    assert "cookie-secret" not in blob
    # payload must not contain raw script body key "export default" as stored code
    assert "code_artifact_id" in (row["payload"] or "") or "script_hash" in (row["payload"] or "")
    assert '"code":' not in (row["payload"] or "")


def test_code_outside_payload(app_client, seeded, database_url):
    code = "export default async ({ page }) => ({ ok: true, result: { kpis: { x: 2 } } });"
    r = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "code": code},
    )
    assert r.status_code == 200
    jid = r.json()["job_id"]
    eng = _sa(database_url)
    with eng.connect() as conn:
        payload = conn.execute(
            text("SELECT payload FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": jid},
        ).scalar()
    eng.dispose()
    assert isinstance(payload, dict)
    assert "code" not in payload
    assert "code_artifact_id" in payload
    assert load_code(payload["code_artifact_id"]) == code


# --- P5 crash / reclaim ---


def test_p5_reclaim_worker_lost_no_run(database_url, monkeypatch):
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine, session_scope
    from rtb_backend.jobs.service import enqueue_job, claim_next_job

    get_settings.cache_clear()
    init_engine(get_settings())
    ids = _seed(database_url)
    db = session_scope()
    try:
        jid = enqueue_job(
            db,
            kind=PLAYWRIGHT_JOB_KIND,
            payload={"scenario_id": ids["sid"], "target": "main", "mode": "headless"},
            dedupe_key=f"pw-crash:{ids['sid']}",
        )
        db.commit()
        job = claim_next_job(db, worker_id="doomed")
        db.commit()
        assert job is not None
        # stale heartbeat
        db.execute(
            text(
                """
                UPDATE public.worker_jobs
                SET heartbeat_at = now() - interval '1 hour'
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": str(jid)},
        )
        db.commit()
        n = reclaim_stale_jobs(db, lease_seconds=30)
        db.commit()
        assert n >= 1
        row = db.execute(
            text(
                "SELECT status, error_code, run_id FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"
            ),
            {"id": str(jid)},
        ).mappings().one()
        assert row["status"] == "failed_interrupted"
        assert row["error_code"] == "worker_lost"
        assert row["run_id"] is None
        runs = db.execute(text("SELECT count(*) FROM public.runs")).scalar()
        assert runs == 0
    finally:
        db.close()


# --- P6 no retry after login fail ---


class _LoginFailRunner:
    calls = 0

    def run(self, wrapped_code, *, abort_event=None, env=None):
        from rtb_backend.browserless.runner import RunnerResult

        _LoginFailRunner.calls += 1
        return RunnerResult(
            ok=True,
            payload={"data": {"ok": False, "error": "MSTR login failed: invalid credentials"}},
        )


def test_p6_login_fail_no_second_runner_call(app_client, seeded, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", SECRET_TOKEN)
    _LoginFailRunner.calls = 0
    set_playwright_runner_override(_LoginFailRunner())
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="wlogin", run_housekeeping=False)
    assert _LoginFailRunner.calls == 1
    # job not re-queued
    assert run_worker_once(worker_id="wlogin2", run_housekeeping=False) is False


def test_p14_raw_js_retry_on_415(monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", SECRET_TOKEN)
    monkeypatch.setenv("BROWSERLESS_HOST", "http://127.0.0.1:3000")
    tx = FakeAbortableTransport(
        status_sequence=[415, 200],
        payload={"data": {"ok": True}},
    )
    runner = FunctionRunner(transport=tx)
    res = runner.run(
        "export default async () => ({ ok: true });",
        env={
            "BROWSERLESS_TOKEN": SECRET_TOKEN,
            "BROWSERLESS_HOST": "http://127.0.0.1:3000",
            "BROWSERLESS_OSS": "true",
        },
    )
    assert res.ok
    assert res.raw_js_retried
    assert len(tx.calls) == 2
    assert tx.calls[1]["content_type"] == "application/javascript"


# --- P7 cancel ---


class _SlowRunner:
    def run(self, wrapped_code, *, abort_event=None, env=None):
        from rtb_backend.browserless.runner import BrowserlessAborted, RunnerResult

        end = time.monotonic() + 30
        while time.monotonic() < end:
            if abort_event is not None and abort_event.is_set():
                return RunnerResult(ok=False, payload=None, error_code="browserless_aborted")
            time.sleep(0.1)
        return RunnerResult(ok=True, payload={"data": {"ok": True}})


def test_p7_cancel_aborts_within_5s(app_client, seeded, monkeypatch, database_url):
    monkeypatch.setenv("BROWSERLESS_TOKEN", SECRET_TOKEN)
    set_playwright_runner_override(_SlowRunner())
    jid = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    ).json()["job_id"]

    # Ensure job is running before cancel (avoid queued-cancel race under load).
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine, session_scope
    from rtb_backend.jobs.service import claim_next_job

    get_settings.cache_clear()
    init_engine(get_settings())
    db = session_scope()
    try:
        claimed = claim_next_job(db, worker_id="wcancel")
        db.commit()
        assert claimed is not None
        assert str(claimed["id"]) == jid
    finally:
        db.close()

    done = threading.Event()

    def run_handler():
        from rtb_backend.jobs.playwright_runtime import handle_playwright_runtime
        from rtb_backend.jobs.service import complete_job

        job = {
            "id": claimed["id"],
            "kind": PLAYWRIGHT_JOB_KIND,
            "payload": claimed["payload"],
            "run_id": None,
            "_worker_id": "wcancel",
        }
        status, ref, err = handle_playwright_runtime(job)
        d = session_scope()
        try:
            complete_job(
                d, job["id"], worker_id="wcancel", status=status, result_ref=ref, error_code=err
            )
            d.commit()
        finally:
            d.close()
        done.set()

    t = threading.Thread(target=run_handler)
    t.start()
    time.sleep(0.2)
    t0 = time.monotonic()
    cr = app_client.post(f"/api/v1/jobs/{jid}/cancel", headers=CSRF)
    assert cr.status_code == 200, cr.text
    assert done.wait(timeout=8), "handler did not finish after cancel"
    elapsed = time.monotonic() - t0
    assert elapsed < 5.5, elapsed
    t.join(timeout=2)
    st = app_client.get(f"/api/v1/jobs/{jid}").json()
    assert st["status"] == "cancelled"


def test_cancel_idor(app_client, seeded, database_url):
    jid = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    ).json()["job_id"]
    app_client.cookies.clear()
    insert_user(
        database_url, email="other10b@example.com", password="UserPassword!!!!!", role="user"
    )
    assert login(app_client, "other10b@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(f"/api/v1/jobs/{jid}/cancel", headers=CSRF)
    assert r.status_code == 404
