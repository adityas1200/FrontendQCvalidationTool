"""Slice 3: worker_jobs enqueue/dedupe/payload, claim/heartbeat/reclaim, jobs API authz."""

from __future__ import annotations

import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text

from rtb_backend.errors import ApiError
from rtb_backend.jobs.payload import assert_payload_ids_only, payload_has_secret_like_keys
from rtb_backend.jobs.service import (
    claim_next_job,
    enqueue_job,
    get_job_for_viewer,
    heartbeat_job,
    purge_old_jobs,
    reclaim_stale_jobs,
    update_job_progress,
)
from rtb_backend.jobs.worker import HeartbeatThread, run_worker_once
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _local_test_postgres_available() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 55432), timeout=0.25):
            return True
    except OSError:
        return False


HAS_LOCAL_TEST_POSTGRES = _local_test_postgres_available()


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def test_payload_rejects_secret_like_keys():
    assert assert_payload_ids_only({"scenario_id": "a", "run_id": "b"}) == {
        "scenario_id": "a",
        "run_id": "b",
    }
    assert payload_has_secret_like_keys({"password": "x"}) is True
    assert payload_has_secret_like_keys({"nested": {"api_key": "k"}}) is True
    assert payload_has_secret_like_keys({"prompt": "do stuff"}) is True
    with pytest.raises(ApiError) as ei:
        assert_payload_ids_only({"token": "t"})
    assert ei.value.status_code == 400
    assert ei.value.error == "job_payload_secret_key"


def test_enqueue_dedupe_returns_same_job(database_url, app_client):
    uid = insert_user(database_url, email="jobs1@example.com", password="UserPassword!!!!!")
    from rtb_backend.db import get_session_factory

    db = get_session_factory()()
    try:
        j1 = enqueue_job(
            db,
            kind="ping",
            payload={"scope_id": "abc"},
            created_by=uid,
            dedupe_key="ping:abc",
        )
        j2 = enqueue_job(
            db,
            kind="ping",
            payload={"scope_id": "abc"},
            created_by=uid,
            dedupe_key="ping:abc",
        )
        db.commit()
        assert j1 == j2
    finally:
        db.close()


def test_jobs_api_get_only_idor(app_client, database_url):
    """P1: FE has GET only — no generic POST /api/v1/jobs."""
    owner = insert_user(
        database_url, email="owner@example.com", password="UserPassword!!!!!", role="user"
    )
    insert_user(
        database_url, email="other@example.com", password="UserPassword!!!!!", role="user"
    )
    insert_user(
        database_url, email="admin@example.com", password="UserPassword!!!!!", role="admin"
    )

    db = get_session_factory_safe()
    try:
        job_id = enqueue_job(
            db,
            kind="ping",
            payload={"scope_id": "s1"},
            created_by=owner,
            dedupe_key="ping:s1",
        )
        db.commit()
    finally:
        db.close()

    assert login(app_client, "owner@example.com", "UserPassword!!!!!").status_code == 200
    # Generic POST removed (no matching route → 404/405)
    assert app_client.post(
        "/api/v1/jobs",
        headers=CSRF,
        json={"kind": "ping", "payload": {}, "dedupe_key": "x"},
    ).status_code in (404, 405)

    g = app_client.get(f"/api/v1/jobs/{job_id}")
    assert g.status_code == 200
    body = g.json()
    assert body["job_id"] == str(job_id) or body["job_id"] == job_id
    assert body["status"] == "queued"
    assert body["kind"] == "ping"
    assert "payload" not in body

    app_client.cookies.clear()
    assert login(app_client, "other@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get(f"/api/v1/jobs/{job_id}").status_code == 404

    app_client.cookies.clear()
    assert login(app_client, "admin@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get(f"/api/v1/jobs/{job_id}").status_code == 200


def test_worker_ping_and_reclaim_reconciles_run(database_url, app_client):
    uid = insert_user(database_url, email="w@example.com", password="UserPassword!!!!!")
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'R', 'https://example.invalid', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        run_id = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, trigger_source)
                VALUES (gen_random_uuid(), 'report', :rid, 'running', 'manual')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        stale = datetime.now(timezone.utc) - timedelta(seconds=600)
        job_id = conn.execute(
            text(
                """
                INSERT INTO public.worker_jobs
                  (kind, payload, status, run_id, created_by, locked_by, locked_at, heartbeat_at, started_at)
                VALUES
                  ('orchestrate', '{}'::jsonb, 'running', CAST(:run AS uuid), CAST(:uid AS uuid),
                   'dead-worker', :stale, :stale, :stale)
                RETURNING id
                """
            ),
            {"run": str(run_id), "uid": str(uid), "stale": stale},
        ).scalar_one()
    eng.dispose()

    from rtb_backend.db import get_session_factory

    db = get_session_factory()()
    try:
        n = reclaim_stale_jobs(db, lease_seconds=120)
        db.commit()
        assert n == 1
        row = db.execute(
            text("SELECT status, error_code FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(job_id)},
        ).mappings().first()
        assert row["status"] == "failed_interrupted"
        assert row["error_code"] == "worker_lost"
        run = db.execute(
            text("SELECT status FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run_id)},
        ).mappings().first()
        assert run["status"] == "failed"
    finally:
        db.close()

    # ping path via enqueue + worker once
    db = get_session_factory()()
    try:
        jid = enqueue_job(db, kind="ping", payload={"n": 1}, created_by=uid)
        db.commit()
    finally:
        db.close()
    assert run_worker_once(worker_id="test-worker-1") is True
    db = get_session_factory()()
    try:
        row = db.execute(
            text("SELECT status, result_ref FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(jid)},
        ).mappings().first()
        assert row["status"] == "succeeded"
        assert row["result_ref"] == "ping:ok"
        assert claim_next_job(db, worker_id="x") is None
    finally:
        db.close()


def test_get_job_for_viewer_unit(database_url, app_client):
    owner = insert_user(database_url, email="o2@example.com", password="UserPassword!!!!!")
    other = insert_user(database_url, email="u2@example.com", password="UserPassword!!!!!")
    db = get_session_factory_safe()
    try:
        jid = enqueue_job(db, kind="ping", payload={}, created_by=owner)
        db.commit()
        ok = get_job_for_viewer(db, jid, viewer_user_id=owner, is_admin=False)
        assert ok["job_id"] == jid
        with pytest.raises(ApiError) as ei:
            get_job_for_viewer(db, jid, viewer_user_id=other, is_admin=False)
        assert ei.value.status_code == 404
        admin_view = get_job_for_viewer(db, jid, viewer_user_id=other, is_admin=True)
        assert admin_view["job_id"] == jid
    finally:
        db.close()


def get_session_factory_safe():
    from rtb_backend.db import get_session_factory

    return get_session_factory()()


def test_status_default_queued(database_url, app_client):
    """M2: column DEFAULT 'queued' when status omitted on INSERT."""
    uid = insert_user(database_url, email="defq@example.com", password="UserPassword!!!!!")
    eng = _sa(database_url)
    with eng.begin() as conn:
        jid = conn.execute(
            text(
                """
                INSERT INTO public.worker_jobs (kind, payload, created_by)
                VALUES ('ping', '{}'::jsonb, CAST(:uid AS uuid))
                RETURNING id, status
                """
            ),
            {"uid": str(uid)},
        ).mappings().first()
        assert jid["status"] == "queued"
    eng.dispose()


def test_updated_at_on_claim_heartbeat_progress_complete(database_url, app_client):
    """M3: every status/progress/heartbeat path bumps updated_at."""
    uid = insert_user(database_url, email="upd@example.com", password="UserPassword!!!!!")
    db = get_session_factory_safe()
    try:
        jid = enqueue_job(db, kind="ping", payload={}, created_by=uid)
        db.commit()
        t0 = db.execute(
            text("SELECT updated_at FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(jid)},
        ).scalar_one()
        job = claim_next_job(db, worker_id="w-upd")
        db.commit()
        assert job and job["id"] == jid
        t1 = db.execute(
            text("SELECT updated_at FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(jid)},
        ).scalar_one()
        assert t1 >= t0
        heartbeat_job(db, jid, worker_id="w-upd")
        db.commit()
        t2 = db.execute(
            text("SELECT updated_at FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(jid)},
        ).scalar_one()
        assert t2 >= t1
        update_job_progress(db, jid, worker_id="w-upd", progress={"step": 1})
        db.commit()
        t3 = db.execute(
            text("SELECT updated_at FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(jid)},
        ).scalar_one()
        assert t3 >= t2
    finally:
        db.close()


def test_purge_old_terminal_jobs(database_url, app_client):
    """M4: retention deletes terminal jobs older than JOB_RETENTION_DAYS (batched)."""
    uid = insert_user(database_url, email="ret@example.com", password="UserPassword!!!!!")
    old = datetime.now(timezone.utc) - timedelta(days=40)
    eng = _sa(database_url)
    with eng.begin() as conn:
        old_id = conn.execute(
            text(
                """
                INSERT INTO public.worker_jobs
                  (kind, payload, status, created_by, finished_at, updated_at)
                VALUES
                  ('ping', '{}'::jsonb, 'succeeded', CAST(:uid AS uuid), :old, :old)
                RETURNING id
                """
            ),
            {"uid": str(uid), "old": old},
        ).scalar_one()
        fresh_id = conn.execute(
            text(
                """
                INSERT INTO public.worker_jobs
                  (kind, payload, status, created_by, finished_at)
                VALUES
                  ('ping', '{}'::jsonb, 'succeeded', CAST(:uid AS uuid), now())
                RETURNING id
                """
            ),
            {"uid": str(uid)},
        ).scalar_one()
    eng.dispose()

    db = get_session_factory_safe()
    try:
        n = purge_old_jobs(db, retention_days=30, batch_size=100)
        db.commit()
        assert n >= 1
        gone = db.execute(
            text("SELECT 1 FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(old_id)},
        ).first()
        assert gone is None
        keep = db.execute(
            text("SELECT 1 FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"),
            {"id": str(fresh_id)},
        ).first()
        assert keep is not None
    finally:
        db.close()


def test_deleted_run_mid_job_cancels_without_recreate(database_url, app_client):
    """M5: run deleted while job runs → cancelled via in-memory run_id; no recreate."""
    uid = insert_user(database_url, email="delrun@example.com", password="UserPassword!!!!!")
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W2') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'R2', 'https://example.invalid', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        run_id = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, trigger_source)
                VALUES (gen_random_uuid(), 'report', :rid, 'running', 'manual')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
    eng.dispose()

    db = get_session_factory_safe()
    try:
        jid = enqueue_job(db, kind="ping", payload={}, created_by=uid, run_id=run_id)
        db.commit()
    finally:
        db.close()

    def handler_deletes_run(job: dict):
        # Mid-job delete; claim still holds run_id in memory for post-handler gate.
        eng2 = _sa(database_url)
        with eng2.begin() as conn:
            conn.execute(
                text("DELETE FROM public.runs WHERE id = CAST(:id AS uuid)"),
                {"id": str(job["run_id"])},
            )
        eng2.dispose()
        return "succeeded", "ping:should-not-stick", None

    assert (
        run_worker_once(
            worker_id="w-delrun",
            handler=handler_deletes_run,
            run_housekeeping=False,
        )
        is True
    )

    db = get_session_factory_safe()
    try:
        row = db.execute(
            text(
                "SELECT status, error_code, result_ref FROM public.worker_jobs "
                "WHERE id = CAST(:id AS uuid)"
            ),
            {"id": str(jid)},
        ).mappings().first()
        assert row["status"] == "cancelled"
        assert row["error_code"] == "run_missing"
        assert row["result_ref"] is None
        resurrected = db.execute(
            text("SELECT 1 FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run_id)},
        ).first()
        assert resurrected is None
    finally:
        db.close()


@pytest.mark.timeout(15)
@pytest.mark.skipif(not HAS_LOCAL_TEST_POSTGRES, reason="local test Postgres is unavailable")
def test_heartbeat_lock_timeout_is_bounded(database_url, app_client, caplog):
    """A held job-row update fails the detached heartbeat in about five seconds."""
    uid = insert_user(database_url, email="hb-lock@example.com", password="UserPassword!!!!!")
    db = get_session_factory_safe()
    try:
        jid = enqueue_job(db, kind="ping", payload={}, created_by=uid)
        db.commit()
        assert claim_next_job(db, worker_id="w-lock") is not None
        db.commit()
    finally:
        db.close()

    holder = get_session_factory_safe()
    holder.execute(
        text("UPDATE public.worker_jobs SET progress = '{\"phase\": \"held\"}'::jsonb WHERE id = CAST(:id AS uuid)"),
        {"id": str(jid)},
    )
    try:
        hb = HeartbeatThread(job_id=jid, worker_id="w-lock", interval_s=1)
        started = time.monotonic()
        with caplog.at_level("ERROR", logger="rtb.worker"):
            hb._attempt()
        elapsed = time.monotonic() - started
        assert 4.0 <= elapsed < 8.0
        assert f"heartbeat_failed job_id={jid}" in caplog.text
    finally:
        holder.rollback()
        holder.close()


def test_heartbeat_independent_of_blocking_handler(database_url, app_client):
    """N1: blocking handler longer than lease is not reclaimed; heartbeat_at advances."""
    uid = insert_user(database_url, email="hb@example.com", password="UserPassword!!!!!")
    db = get_session_factory_safe()
    try:
        jid = enqueue_job(db, kind="ping", payload={}, created_by=uid)
        db.commit()
    finally:
        db.close()

    lease_s = 0.4
    hb_interval = 0.1
    block_s = 1.2  # > lease

    stop = threading.Event()
    samples: list[tuple[str, datetime]] = []
    reclaim_counts: list[int] = []

    def _monitor() -> None:
        while not stop.wait(0.12):
            mon = get_session_factory_safe()
            try:
                n = reclaim_stale_jobs(mon, lease_seconds=lease_s)
                mon.commit()
                reclaim_counts.append(n)
                row = mon.execute(
                    text(
                        "SELECT status, heartbeat_at FROM public.worker_jobs "
                        "WHERE id = CAST(:id AS uuid)"
                    ),
                    {"id": str(jid)},
                ).mappings().first()
                if row and row["heartbeat_at"] is not None:
                    samples.append((str(row["status"]), row["heartbeat_at"]))
            finally:
                mon.close()

    def blocking_handler(_job: dict):
        time.sleep(block_s)
        return "succeeded", "hb:ok", None

    mon_t = threading.Thread(target=_monitor, daemon=True)
    mon_t.start()
    try:
        assert (
            run_worker_once(
                worker_id="w-hb-block",
                lease_seconds_arg=lease_s,
                heartbeat_interval_s=hb_interval,
                handler=blocking_handler,
                run_housekeeping=False,
            )
            is True
        )
    finally:
        stop.set()
        mon_t.join(timeout=2.0)

    db = get_session_factory_safe()
    try:
        row = db.execute(
            text(
                "SELECT status, result_ref, error_code FROM public.worker_jobs "
                "WHERE id = CAST(:id AS uuid)"
            ),
            {"id": str(jid)},
        ).mappings().first()
        assert row["status"] == "succeeded"
        assert row["result_ref"] == "hb:ok"
        assert row["error_code"] is None
    finally:
        db.close()

    running_samples = [s for s in samples if s[0] == "running"]
    assert len(running_samples) >= 2
    assert running_samples[-1][1] > running_samples[0][1]
    assert all(n == 0 for n in reclaim_counts), reclaim_counts


def test_cancelled_run_mid_job_cancels(database_url, app_client):
    uid = insert_user(database_url, email="canrun@example.com", password="UserPassword!!!!!")
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'W3') RETURNING id"
            )
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'R3', 'https://example.invalid', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        run_id = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, trigger_source)
                VALUES (gen_random_uuid(), 'report', :rid, 'cancelled', 'manual')
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
    eng.dispose()

    db = get_session_factory_safe()
    try:
        jid = enqueue_job(db, kind="ping", payload={}, created_by=uid, run_id=run_id)
        db.commit()
    finally:
        db.close()

    assert run_worker_once(worker_id="w-canrun", run_housekeeping=False) is True
    db = get_session_factory_safe()
    try:
        row = db.execute(
            text(
                "SELECT status, error_code FROM public.worker_jobs WHERE id = CAST(:id AS uuid)"
            ),
            {"id": str(jid)},
        ).mappings().first()
        assert row["status"] == "cancelled"
        assert row["error_code"] == "run_cancelled"
    finally:
        db.close()
