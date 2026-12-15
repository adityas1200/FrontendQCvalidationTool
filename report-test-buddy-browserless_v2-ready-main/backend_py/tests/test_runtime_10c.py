"""§7 #10c — persist runs/results + screenshots (K1–K8)."""

from __future__ import annotations

import base64
import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from rtb_backend.artifacts.store import FakeArtifactStore, set_artifact_store_override
from rtb_backend.browserless.runner import RunnerResult
from rtb_backend.jobs.code_artifact import delete_code, load_code, store_code
from rtb_backend.jobs.persist_manual_run import (
    SCREENSHOT_MAX_BYTES,
    persist_main_manual_run,
    persist_reference_expected,
    set_force_insert_fail,
    should_persist_results,
)
from rtb_backend.jobs.playwright_runtime import set_playwright_runner_override
from rtb_backend.jobs.worker import run_worker_once
from rtb_backend.runs.sanitize import screenshot_view
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed(database_url: str) -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS10c') RETURNING id"
            )
        ).scalar_one()
        cred = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, username, password_secret_ref, login_url)
                VALUES (gen_random_uuid(), 'C10c', 'mstr_user', 'pw-ref', 'https://login.example')
                RETURNING id
                """
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id, credential_profile_id)
                VALUES (gen_random_uuid(), 'R10c', 'https://report.example', :ws, :cred)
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
                VALUES (gen_random_uuid(), :rid, 'S10c', 'warehouse_match', 'medium', 'active')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        ref_code = (
            "export default async ({ page }) => "
            "({ ok: true, result: { kpis: { revenue: 50 } } });"
        )
        conn.execute(
            text(
                """
                INSERT INTO public.scripts
                  (id, scenario_id, playwright_code, credential_profile_id, assertion_spec)
                VALUES (
                  gen_random_uuid(), :sid, :code, :cred,
                  CAST(:spec AS jsonb)
                )
                """
            ),
            {
                "sid": str(sid),
                "cred": str(cred),
                "code": "export default async ({ page }) => ({ ok: true, result: { kpis: { n: 1 } } });",
                "spec": json.dumps({"__reference_playwright_code": ref_code}),
            },
        )
        ids.update({"ws": str(ws), "cred": str(cred), "rid": str(rid), "sid": str(sid)})
    eng.dispose()
    return ids


@pytest.fixture
def seeded(database_url, app_client):
    insert_user(
        database_url, email="u10c@example.com", password="UserPassword!!!!!", role="user"
    )
    assert login(app_client, "u10c@example.com", "UserPassword!!!!!").status_code == 200
    fake = FakeArtifactStore()
    set_artifact_store_override(fake)
    ids = _seed(database_url)
    ids["_store"] = fake  # type: ignore
    yield ids
    set_playwright_runner_override(None)
    set_artifact_store_override(None)
    set_force_insert_fail(False)


class _OkKpiRunner:
    def __init__(self, payload=None):
        self.payload = payload or {
            "data": {"ok": True, "result": {"kpis": {"revenue": 100}}}
        }

    def run(self, wrapped_code, *, abort_event=None, env=None):
        return RunnerResult(ok=True, payload=self.payload, provider="browserless")


class _ScrapeFailRunner:
    def run(self, wrapped_code, *, abort_event=None, env=None):
        return RunnerResult(
            ok=True,
            payload={
                "data": {
                    "ok": False,
                    "error": "extract failed",
                    "result": {"kpis": {"revenue": 1}},
                }
            },
            provider="browserless",
        )


class _TopLevelFailRunner:
    def run(self, wrapped_code, *, abort_event=None, env=None):
        return RunnerResult(
            ok=True,
            payload={"ok": False, "error": "browser crashed", "message": "browser crashed"},
            provider="browserless",
        )


def test_k2_gate_unit():
    assert should_persist_results({"extracted": {"ok": True, "result": {"kpis": {"a": 1}}}})
    assert should_persist_results(
        {"extracted": {"ok": False, "error": "scrape", "result": {"kpis": {"a": 1}}}}
    )
    assert not should_persist_results({"ok": False, "error": "boom"})
    assert not should_persist_results({"message": "login failed with invalid credentials"})


def test_k2_scrape_fail_still_succeeds_and_persists(app_client, seeded, database_url, monkeypatch):
    """Nested scrape error → job succeeded + result status fail (not job failed)."""
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_ScrapeFailRunner())
    # Shape as FE sees after normalize: extracted.ok false without top-level ok:false
    set_playwright_runner_override(
        _OkKpiRunner(
            {
                "extracted": {
                    "ok": False,
                    "error": "extract failed",
                    "result": {"kpis": {"revenue": 1}},
                }
            }
        )
    )
    r = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert r.status_code == 200
    assert run_worker_once(worker_id="w10c-k2", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        job = conn.execute(
            text(
                "SELECT status, run_id FROM public.worker_jobs WHERE kind='playwright_runtime' "
                "ORDER BY created_at DESC LIMIT 1"
            )
        ).mappings().one()
        assert job["status"] == "succeeded"
        assert job["run_id"] is not None
        st = conn.execute(
            text(
                "SELECT status FROM public.test_results WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": str(job["run_id"])},
        ).scalar()
    eng.dispose()
    assert st == "fail"


def test_k2_top_level_error_no_persist(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_TopLevelFailRunner())
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="w10c-k2b", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        job = conn.execute(
            text(
                "SELECT status, error_code, run_id FROM public.worker_jobs "
                "WHERE kind='playwright_runtime' ORDER BY created_at DESC LIMIT 1"
            )
        ).mappings().one()
        n = conn.execute(
            text(
                "SELECT count(*) FROM public.runs WHERE scope_id = CAST(:s AS uuid)"
            ),
            {"s": seeded["sid"]},
        ).scalar()
    eng.dispose()
    assert job["status"] == "failed"
    assert job["run_id"] is None
    assert n == 0


def test_k3_summary_created_by_and_runs_visible(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_OkKpiRunner())
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="w10c-k3", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT r.id, r.summary, j.created_by
                FROM public.runs r
                JOIN public.worker_jobs j ON j.run_id = r.id
                WHERE r.scope_id = CAST(:s AS uuid)
                ORDER BY r.started_at DESC LIMIT 1
                """
            ),
            {"s": seeded["sid"]},
        ).mappings().one()
        summary = row["summary"]
        if isinstance(summary, str):
            summary = json.loads(summary)
        assert summary.get("created_by") == str(row["created_by"])
        # No owner columns on runs
        cols = {
            c[0]
            for c in conn.execute(
                text(
                    """
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema='public' AND table_name='runs'
                    """
                )
            )
        }
        assert "created_by" not in cols
        assert "user_id" not in cols
        assert "triggered_by" not in cols
        run_id = str(row["id"])
    eng.dispose()
    lr = app_client.get(f"/api/v1/runs/{run_id}")
    assert lr.status_code == 200
    assert lr.json()["id"] == run_id


def test_k1_reference_updates_expected(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_OkKpiRunner())
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="w10c-k1a", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        run_id = conn.execute(
            text(
                "SELECT id FROM public.runs WHERE scope_id = CAST(:s AS uuid) "
                "ORDER BY started_at DESC LIMIT 1"
            ),
            {"s": seeded["sid"]},
        ).scalar()
        before = conn.execute(
            text(
                "SELECT expected FROM public.test_results WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": str(run_id)},
        ).scalar()
    eng.dispose()
    if isinstance(before, str):
        before = json.loads(before)
    assert (before or {}).get("source") == "manual_headless"

    set_playwright_runner_override(
        _OkKpiRunner({"data": {"ok": True, "result": {"kpis": {"revenue": 999}}}})
    )
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "target": "reference", "target_run_id": str(run_id)},
    )
    assert run_worker_once(worker_id="w10c-k1b", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        after = conn.execute(
            text(
                "SELECT expected FROM public.test_results WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": str(run_id)},
        ).scalar()
        n_runs = conn.execute(
            text(
                "SELECT count(*) FROM public.runs WHERE scope_id = CAST(:s AS uuid)"
            ),
            {"s": seeded["sid"]},
        ).scalar()
    eng.dispose()
    if isinstance(after, str):
        after = json.loads(after)
    assert after.get("source") == "reference_script"
    assert after.get("values", {}).get("revenue") == 999
    assert n_runs == 1  # no new run


def test_k1_reference_no_rows_noop(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    empty_run = str(uuid4())
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, trigger_source, status)
                VALUES (CAST(:id AS uuid), 'scenario', CAST(:s AS uuid), 'manual', 'completed')
                """
            ),
            {"id": empty_run, "s": seeded["sid"]},
        )
        before_tr = conn.execute(text("SELECT count(*) FROM public.test_results")).scalar()
    eng.dispose()

    set_playwright_runner_override(_OkKpiRunner())
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={
            "mode": "headless",
            "target": "reference",
            "target_run_id": empty_run,
        },
    )
    assert run_worker_once(worker_id="w10c-k1c", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        after_tr = conn.execute(text("SELECT count(*) FROM public.test_results")).scalar()
        job = conn.execute(
            text(
                "SELECT status FROM public.worker_jobs WHERE kind='playwright_runtime' "
                "ORDER BY created_at DESC LIMIT 1"
            )
        ).scalar()
    eng.dispose()
    assert after_tr == before_tr
    assert job == "succeeded"


def test_k4_forced_insert_fail_no_running_run(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_OkKpiRunner())
    set_force_insert_fail(True)
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="w10c-k4", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        job = conn.execute(
            text(
                "SELECT status, error_code FROM public.worker_jobs "
                "WHERE kind='playwright_runtime' ORDER BY created_at DESC LIMIT 1"
            )
        ).mappings().one()
        n = conn.execute(
            text(
                "SELECT count(*) FROM public.runs WHERE scope_id = CAST(:s AS uuid)"
            ),
            {"s": seeded["sid"]},
        ).scalar()
        running = conn.execute(
            text("SELECT count(*) FROM public.runs WHERE status = 'running'")
        ).scalar()
    eng.dispose()
    assert job["status"] == "failed"
    assert job["error_code"] == "persist_failed"
    assert n == 0
    assert running == 0


def test_k5_k6_screenshot_stream_and_idor(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    b64 = base64.b64encode(PNG_1X1).decode("ascii")
    set_playwright_runner_override(
        _OkKpiRunner(
            {
                "extracted": {
                    "ok": True,
                    "result": {"kpis": {"n": 1}},
                    "screenshot": b64,
                }
            }
        )
    )
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="w10c-k5", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT tr.id, tr.screenshot_url, tr.actual::text AS actual
                FROM public.test_results tr
                JOIN public.runs r ON r.id = tr.run_id
                WHERE r.scope_id = CAST(:s AS uuid)
                ORDER BY tr.created_at DESC LIMIT 1
                """
            ),
            {"s": seeded["sid"]},
        ).mappings().one()
        rid = str(row["id"])
        key = row["screenshot_url"]
        assert key and str(key).startswith("runs/")
        assert "iVBORw0KGgo" not in (row["actual"] or "")
    eng.dispose()

    runs = app_client.get(
        f"/api/v1/runs?scope_type=scenario&scope_id={seeded['sid']}"
    ).json()
    run_id = runs["items"][0]["id"]
    res = app_client.get(f"/api/v1/runs/{run_id}/results/{rid}")
    assert res.status_code == 200
    body = res.json()
    assert body["has_screenshot"] is True
    assert body["screenshot_available"] is True
    assert body["screenshot_status"] == "available"
    assert body["screenshot_url"] is None  # raw S3 key is never in API JSON
    assert str(key) not in json.dumps(body)

    shot = app_client.get(f"/api/v1/test-results/{rid}/screenshot")
    assert shot.status_code == 200
    assert shot.headers.get("content-type", "").startswith("image/png")
    cache = shot.headers.get("cache-control", "")
    assert "private" in cache and "no-store" in cache
    assert str(key) not in str(dict(shot.headers)).lower()
    assert str(key).encode() not in shot.content
    assert shot.content[:8] == b"\x89PNG\r\n\x1a\n"

    # IDOR: unknown id → 404; client never submits a storage key.
    bad = app_client.get(f"/api/v1/test-results/{uuid4()}/screenshot")
    assert bad.status_code == 404
    assert bad.json()["error"] in ("not_found", "screenshot_expired")

    # A result record pointing at a different run/scenario key is rejected before S3 read.
    other_run = str(uuid4())
    other_result = str(uuid4())
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO public.runs (id, scope_type, scope_id, trigger_source, status) VALUES (CAST(:id AS uuid), 'scenario', CAST(:sid AS uuid), 'manual', 'completed')"),
            {"id": other_run, "sid": seeded["sid"]},
        )
        conn.execute(
            text("INSERT INTO public.test_results (id, run_id, scenario_id, status, screenshot_url) VALUES (CAST(:id AS uuid), CAST(:rid AS uuid), CAST(:sid AS uuid), 'pass', :key)"),
            {"id": other_result, "rid": other_run, "sid": seeded["sid"], "key": key},
        )
    eng.dispose()
    mismatch = app_client.get(f"/api/v1/test-results/{other_result}/screenshot")
    assert mismatch.status_code == 404
    assert mismatch.json()["error"] == "screenshot_expired"

    app_client.cookies.clear()
    assert app_client.get(f"/api/v1/test-results/{rid}/screenshot").status_code == 401


def test_k6_expired_and_legacy_supabase(app_client, seeded, database_url):
    run_id = str(uuid4())
    result_id = str(uuid4())
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, trigger_source, status)
                VALUES (CAST(:id AS uuid), 'scenario', CAST(:s AS uuid), 'manual', 'completed')
                """
            ),
            {"id": run_id, "s": seeded["sid"]},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, screenshot_url)
                VALUES
                  (CAST(:id AS uuid), CAST(:rid AS uuid), CAST(:sid AS uuid), 'pass',
                   'https://abc.supabase.co/storage/v1/object/sign/x?token=1')
                """
            ),
            {"id": result_id, "rid": run_id, "sid": seeded["sid"]},
        )
    eng.dispose()

    view = screenshot_view("https://abc.supabase.co/storage/v1/object/sign/x?token=1")
    assert view["screenshot_status"] == "screenshot_expired"

    r = app_client.get(f"/api/v1/test-results/{result_id}/screenshot")
    assert r.status_code == 404
    assert r.json()["error"] == "screenshot_expired"

    # Missing object key
    missing_key = f"runs/{run_id}/scenarios/{seeded['sid']}/{uuid4()}.png"
    result2 = str(uuid4())
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, screenshot_url)
                VALUES
                  (CAST(:id AS uuid), CAST(:rid AS uuid), CAST(:sid AS uuid), 'pass', :key)
                """
            ),
            {"id": result2, "rid": run_id, "sid": seeded["sid"], "key": missing_key},
        )
    eng.dispose()
    assert screenshot_view(missing_key)["screenshot_status"] == "screenshot_expired"
    r2 = app_client.get(f"/api/v1/test-results/{result2}/screenshot")
    assert r2.status_code == 404
    assert r2.json()["error"] == "screenshot_expired"


def test_k7_code_artifact_roundtrip_and_delete(seeded):
    store: FakeArtifactStore = seeded["_store"]  # type: ignore
    aid = store_code("export default async () => ({ ok: true });")
    assert load_code(aid) is not None
    assert any(k.startswith("job-code/") for k in store.objects)
    delete_code(aid)
    assert load_code(aid) is None
    assert not any(k.endswith(f"{aid}.js") for k in store.objects)


def test_k7_worker_deletes_code(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_OkKpiRunner())
    code = "export default async ({ page }) => ({ ok: true, result: { kpis: { z: 9 } } });"
    r = app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "code": code},
    )
    jid = r.json()["job_id"]
    eng = _sa(database_url)
    with eng.connect() as conn:
        payload = conn.execute(
            text("SELECT payload FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": jid},
        ).scalar()
    eng.dispose()
    aid = payload["code_artifact_id"]
    assert load_code(aid) == code
    assert run_worker_once(worker_id="w10c-k7", run_housekeeping=False)
    assert load_code(aid) is None


def test_matrix_oversize_screenshot_rejected(database_url, seeded):
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine, session_scope

    get_settings.cache_clear()
    init_engine(get_settings())
    huge = b"\x89PNG\r\n\x1a\n" + b"x" * (SCREENSHOT_MAX_BYTES + 10)
    db = session_scope()
    try:
        run_id, key, tids = persist_main_manual_run(
            db,
            scenario_id=seeded["sid"],
            created_by=str(uuid4()),
            payload={"extracted": {"ok": True, "result": {"kpis": {"a": 1}}}},
            screenshot_png=huge,
        )
        db.commit()
        assert run_id
        assert key is None
        assert tids
    finally:
        db.close()


def test_rd4_multi_combo_test_result_ids(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_OkKpiRunner())
    combos = [
        {"id": "c1", "label": "A", "filters": {"Region": "US"}},
        {"id": "c2", "label": "B", "filters": {"Region": "EU"}},
    ]
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless", "filter_combinations": combos},
    )
    assert run_worker_once(worker_id="w10c-combo", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        job = conn.execute(
            text(
                """
                SELECT status, run_id, progress
                FROM public.worker_jobs
                WHERE kind='playwright_runtime'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).mappings().one()
        progress = job["progress"]
        if isinstance(progress, str):
            progress = json.loads(progress)
        n = conn.execute(
            text(
                "SELECT count(*) FROM public.test_results WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": str(job["run_id"])},
        ).scalar()
    eng.dispose()
    assert job["status"] == "succeeded"
    assert job["run_id"]
    assert len(progress.get("test_result_ids") or []) == 2
    assert n == 2


def test_jobs_latest_endpoint(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    set_playwright_runner_override(_OkKpiRunner())
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="w10c-latest", run_housekeeping=False)
    r = app_client.get(
        f"/api/v1/scenarios/{seeded['sid']}/jobs/latest?kind=playwright_runtime"
    )
    assert r.status_code == 200
    job = r.json()["job"]
    assert job["status"] == "succeeded"
    assert job["run_id"]
    assert "test_result_ids" in (job.get("progress") or {})


def test_matrix_no_secrets_in_persisted_json(app_client, seeded, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "secret-bl-token-xyz")
    set_playwright_runner_override(
        _OkKpiRunner(
            {
                "extracted": {
                    "ok": True,
                    "result": {"kpis": {"n": 1}},
                    "screenshot_b64": base64.b64encode(PNG_1X1).decode("ascii"),
                }
            }
        )
    )
    app_client.post(
        f"/api/v1/scenarios/{seeded['sid']}/run",
        headers=CSRF,
        json={"mode": "headless"},
    )
    assert run_worker_once(worker_id="w10c-mx", run_housekeeping=False)
    eng = _sa(database_url)
    with eng.connect() as conn:
        blob = conn.execute(
            text(
                """
                SELECT (payload::text || coalesce(progress::text,'') ||
                        coalesce((SELECT string_agg(actual::text || expected::text, '')
                                  FROM public.test_results tr
                                  WHERE tr.run_id = j.run_id), ''))
                FROM public.worker_jobs j
                WHERE kind='playwright_runtime'
                ORDER BY created_at DESC LIMIT 1
                """
            )
        ).scalar()
    eng.dispose()
    assert "secret-bl-token-xyz" not in (blob or "")
    assert "iVBORw0KGgo" not in (blob or "")
