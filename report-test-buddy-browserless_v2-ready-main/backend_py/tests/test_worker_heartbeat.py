"""Fakes-only coverage for bounded durable-job heartbeats."""

from __future__ import annotations

import inspect
import logging

import pytest

from rtb_backend.jobs import orchestrate_exec
from rtb_backend.jobs import service
from rtb_backend.jobs.worker import HEARTBEAT_STALLED_SECONDS, HeartbeatThread


class _Result:
    def __init__(self, rowcount: int = 1) -> None:
        self.rowcount = rowcount


class _Session:
    def __init__(self, *, rowcount: int = 1, error: Exception | None = None) -> None:
        self.rowcount = rowcount
        self.error = error
        self.sql: list[str] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def execute(self, statement, _params=None):
        self.sql.append(str(statement))
        if self.error:
            raise self.error
        return _Result(self.rowcount)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def test_detached_heartbeat_sets_bounded_local_timeouts(monkeypatch):
    db = _Session()
    monkeypatch.setattr("rtb_backend.db.session_scope", lambda: db)

    assert service.heartbeat_job_detached("00000000-0000-0000-0000-000000000001", worker_id="w1")
    assert "SET LOCAL lock_timeout = '5s'" in db.sql[0]
    assert "SET LOCAL statement_timeout = '10s'" in db.sql[1]
    assert db.committed and db.closed and not db.rolled_back


def test_detached_heartbeat_rolls_back_on_lock_timeout(monkeypatch):
    db = _Session(error=RuntimeError("canceling statement due to lock timeout"))
    monkeypatch.setattr("rtb_backend.db.session_scope", lambda: db)

    with pytest.raises(RuntimeError, match="lock timeout"):
        service.heartbeat_job_detached("00000000-0000-0000-0000-000000000001", worker_id="w1")
    assert db.rolled_back and db.closed


def test_heartbeat_logs_ownership_loss(caplog):
    hb = HeartbeatThread(
        job_id="job-1",
        worker_id="w1",
        interval_s=1,
        beat=lambda *_args, **_kwargs: False,
    )
    with caplog.at_level(logging.WARNING, logger="rtb.worker"):
        hb._attempt()
    assert "heartbeat_ownership_lost job_id=job-1 worker_id=w1" in caplog.text


def test_heartbeat_logs_stalled_once_then_recovery(caplog):
    now = [0.0]
    outcomes = iter([RuntimeError("db busy"), RuntimeError("db busy"), True])

    def beat(*_args, **_kwargs):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    hb = HeartbeatThread(
        job_id="job-1",
        worker_id="w1",
        interval_s=1,
        clock=lambda: now[0],
        beat=beat,
    )
    with caplog.at_level(logging.INFO, logger="rtb.worker"):
        hb._attempt()
        now[0] = HEARTBEAT_STALLED_SECONDS + 1
        hb._attempt()
        now[0] += 1
        hb._attempt()

    assert caplog.text.count("heartbeat_stalled job_id=job-1") == 1
    assert "heartbeat_recovered job_id=job-1 worker_id=w1 age_s=62.0" in caplog.text


def test_orchestrate_handlers_use_detached_job_writes_only():
    source = inspect.getsource(orchestrate_exec)
    assert "update_job_progress(" not in source
    assert source.count("update_job_progress_detached(") >= 3
    assert source.count("heartbeat_job_detached(") >= 3


def test_playwright_handler_has_no_main_session_worker_job_update():
    from rtb_backend.jobs import playwright_runtime

    source = inspect.getsource(playwright_runtime)
    assert "UPDATE public.worker_jobs" not in source
    assert "update_job_progress_detached(" in source
    assert "update_job_run_detached(" in source


def test_update_job_progress_detached_sets_timeouts_and_commits(monkeypatch):
    db = _Session()
    monkeypatch.setattr("rtb_backend.db.session_scope", lambda: db)

    assert service.update_job_progress_detached(
        "00000000-0000-0000-0000-000000000001",
        worker_id="w1",
        progress={"phase": "compare"},
    )
    assert "SET LOCAL lock_timeout = '5s'" in db.sql[0]
    assert "SET LOCAL statement_timeout = '10s'" in db.sql[1]
    assert "UPDATE public.worker_jobs" in db.sql[2]
    assert db.committed and db.closed and not db.rolled_back


def test_update_job_progress_detached_logs_and_continues_on_failure(monkeypatch, caplog):
    db = _Session(error=RuntimeError("lock timeout"))
    monkeypatch.setattr("rtb_backend.db.session_scope", lambda: db)

    with caplog.at_level(logging.ERROR, logger="rtb.jobs"):
        assert not service.update_job_progress_detached(
            "00000000-0000-0000-0000-000000000001",
            worker_id="w1",
            progress={"phase": "compare"},
        )
    assert "progress_update_failed job_id=00000000-0000-0000-0000-000000000001 worker_id=w1" in caplog.text
    assert db.rolled_back and db.closed


def test_update_job_run_detached_sets_timeouts_and_commits(monkeypatch):
    db = _Session()
    monkeypatch.setattr("rtb_backend.db.session_scope", lambda: db)

    assert service.update_job_run_detached(
        "00000000-0000-0000-0000-000000000001",
        run_id="00000000-0000-0000-0000-000000000002",
    )
    assert "SET LOCAL lock_timeout = '5s'" in db.sql[0]
    assert "SET LOCAL statement_timeout = '10s'" in db.sql[1]
    assert "UPDATE public.worker_jobs" in db.sql[2]
    assert db.committed and db.closed and not db.rolled_back


def test_update_job_run_detached_logs_and_continues_on_failure(monkeypatch, caplog):
    db = _Session(error=RuntimeError("statement timeout"))
    monkeypatch.setattr("rtb_backend.db.session_scope", lambda: db)

    with caplog.at_level(logging.ERROR, logger="rtb.jobs"):
        assert not service.update_job_run_detached(
            "00000000-0000-0000-0000-000000000001",
            run_id="00000000-0000-0000-0000-000000000002",
        )
    assert "job_run_link_failed job_id=00000000-0000-0000-0000-000000000001 run_id=00000000-0000-0000-0000-000000000002" in caplog.text
    assert db.rolled_back and db.closed


def test_runtime_commits_run_before_detached_run_link():
    from rtb_backend.jobs import playwright_runtime

    source = inspect.getsource(playwright_runtime.handle_playwright_runtime)
    assert source.index("db.commit()\n        if run_id_out:") < source.index("update_job_run_detached(job_id, run_id=run_id_out)")


def test_reclaim_logs_job_diagnostics(monkeypatch, caplog):
    class _RowsSession:
        def execute(self, _statement, _params=None):
            class _Mappings:
                def all(self):
                    return [
                        {
                            "id": "job-1",
                            "run_id": None,
                            "kind": "orchestrate_scenario",
                            "payload": {},
                            "locked_by": "worker-old",
                            "heartbeat_at": "2026-12-23T14:28:58Z",
                            "heartbeat_age_s": 121.3,
                        }
                    ]

            class _ResultRows:
                def mappings(self):
                    return _Mappings()

            return _ResultRows()

    with caplog.at_level(logging.WARNING, logger="rtb.jobs"):
        assert service.reclaim_stale_jobs(_RowsSession(), lease_seconds=120) == 1
    assert "worker_reclaim job_id=job-1 kind=orchestrate_scenario locked_by=worker-old" in caplog.text
    assert "heartbeat_age_s=121.3" in caplog.text
