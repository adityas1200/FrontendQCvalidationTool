"""Worker process loop — `python -m rtb_backend worker`."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid
from typing import Callable
from uuid import UUID

from rtb_backend.config import get_settings
from rtb_backend.db import init_engine, session_scope
from rtb_backend.jobs.lease import (
    heartbeat_interval_seconds,
    lease_seconds,
    poll_idle_seconds,
)
from rtb_backend.jobs.service import (
    claim_next_job,
    complete_job,
    heartbeat_job,
    purge_old_jobs,
    reclaim_stale_jobs,
    run_gate_for_job,
)

_log = logging.getLogger("rtb.worker")

_STOP_EVENT = threading.Event()


def worker_concurrency() -> int:
    raw = (os.environ.get("WORKER_CONCURRENCY") or "").strip()
    try:
        n = int(raw) if raw else 4
    except ValueError:
        n = 4
    return max(1, min(n, 32))


def request_worker_stop() -> None:
    _STOP_EVENT.set()


def _worker_id() -> str:
    return os.environ.get("RTB_WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


# Removed from RTB/Python (FEATURE_REMOVAL_PLAN). Leftover queued rows fail safely.
_REMOVED_JOB_KINDS = frozenset({"heal", "analyze", "heal_script"})


def handle_job_skeleton(job: dict) -> tuple[str, str | None, str | None]:
    """Dispatch known kinds. Returns (status, result_ref, error_code)."""
    kind = job.get("kind") or ""
    if kind in _REMOVED_JOB_KINDS:
        return "failed", None, "feature_removed"
    if kind == "ping":
        return "succeeded", "ping:ok", None
    if kind == "scenarios":
        from rtb_backend.jobs.scenarios_gen import handle_scenarios

        return handle_scenarios(job)
    if kind == "warehouse_sql":
        from rtb_backend.jobs.warehouse_sql import handle_warehouse_sql

        return handle_warehouse_sql(job)
    if kind == "playwright_runtime":
        from rtb_backend.jobs.playwright_runtime import handle_playwright_runtime

        return handle_playwright_runtime(job)
    if kind == "orchestrate_report":
        from rtb_backend.jobs.orchestrate import handle_orchestrate_report

        return handle_orchestrate_report(job)
    if kind == "orchestrate_scenario":
        from rtb_backend.jobs.orchestrate import handle_orchestrate_scenario

        return handle_orchestrate_scenario(job)
    if kind == "generate_script":
        from rtb_backend.jobs.generate_script import handle_generate_script

        return handle_generate_script(job)
    return "failed", None, "unknown_job_kind"


class HeartbeatThread:
    """Independent heartbeat so a blocking handler cannot starve the lease (N1)."""

    def __init__(
        self,
        *,
        job_id: UUID | str,
        worker_id: str,
        interval_s: float,
    ) -> None:
        self.job_id = job_id
        self.worker_id = worker_id
        self.interval_s = max(0.05, float(interval_s))
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._loop,
            name=f"rtb-hb-{job_id}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=max(2.0, self.interval_s * 3))

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            db = session_scope()
            try:
                heartbeat_job(db, self.job_id, worker_id=self.worker_id)
                db.commit()
            except Exception:
                _log.exception("heartbeat_failed job_id=%s", self.job_id)
                try:
                    db.rollback()
                except Exception:
                    pass
            finally:
                db.close()


def run_worker_once(
    *,
    worker_id: str | None = None,
    lease_seconds_arg: float | int | None = None,
    heartbeat_interval_s: float | None = None,
    handler: Callable[[dict], tuple[str, str | None, str | None]] | None = None,
    run_housekeeping: bool = True,
) -> bool:
    """Claim and process one job. Returns True if a job was claimed."""
    wid = worker_id or _worker_id()
    handle = handler or handle_job_skeleton
    lease = lease_seconds_arg if lease_seconds_arg is not None else lease_seconds()
    hb_interval = (
        heartbeat_interval_s
        if heartbeat_interval_s is not None
        else float(heartbeat_interval_seconds())
    )
    db = session_scope()
    hb: HeartbeatThread | None = None
    try:
        reclaim_stale_jobs(db, lease_seconds=lease)
        if run_housekeeping:
            purge_old_jobs(db)
            from rtb_backend.jobs.warehouse_sql import purge_warehouse_sql_jobs
            from rtb_backend.jobs.finalize import sweep_orphan_running_runs

            purge_warehouse_sql_jobs(db)
            sweep_orphan_running_runs(db)
        db.commit()
        job = claim_next_job(db, worker_id=wid)
        db.commit()
        if not job:
            return False
        job["_worker_id"] = wid
        heartbeat_job(db, job["id"], worker_id=wid)
        db.commit()

        gate = run_gate_for_job(db, job.get("run_id"))
        if gate:
            complete_job(
                db,
                job["id"],
                worker_id=wid,
                status="cancelled",
                error_code=gate,
            )
            from rtb_backend.jobs.finalize import finalize_run

            finalize_run(db, job.get("run_id"))
            db.commit()
            return True

        # W4: end the gate-check transaction so this thread does not hold a pooled
        # connection "idle in transaction" (plus AccessShare locks) for the whole
        # handler — that starves the pool at WORKER_CONCURRENCY>1 and blocks DDL/TRUNCATE.
        db.commit()

        # Start independent heartbeat BEFORE the (possibly blocking) handler.
        # Interval min(configured, 5s) so cancel watchers that share HB cadence stay ≤5s (P7).
        hb = HeartbeatThread(
            job_id=job["id"],
            worker_id=wid,
            interval_s=min(hb_interval, 5.0),
        )
        hb.start()
        try:
            try:
                status, result_ref, error_code = handle(job)
            except Exception:
                _log.exception("job_handler_failed id=%s kind=%s", job["id"], job.get("kind"))
                status, result_ref, error_code = "failed", None, "worker_handler_error"

            if status == "succeeded":
                gate2 = run_gate_for_job(db, job.get("run_id"))
                if gate2:
                    status, result_ref, error_code = "cancelled", None, gate2

            complete_job(
                db,
                job["id"],
                worker_id=wid,
                status=status,
                result_ref=result_ref,
                error_code=error_code,
            )
            # #11c: finalize after every child terminal (success/fail/cancel)
            from rtb_backend.jobs.finalize import finalize_run

            finalize_run(db, job.get("run_id"))
            db.commit()
        finally:
            hb.stop()
            hb = None
        return True
    finally:
        if hb is not None:
            hb.stop()
        db.close()


def _install_signal_handlers() -> None:
    def _handler(signum: int, _frame: object) -> None:
        _log.info("worker_signal signum=%s", signum)
        _STOP_EVENT.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            pass


def worker_shutdown_grace_s(lease: float) -> float:
    """WORKER_SHUTDOWN_GRACE_S — max wait for in-flight jobs on stop (default = lease)."""
    raw = (os.environ.get("WORKER_SHUTDOWN_GRACE_S") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else float(lease)
    except ValueError:
        return float(lease)


def worker_pool_min_size(n_workers: int) -> int:
    """W4: per worker thread = outer claim session + handler session + heartbeat
    session; +2 for the scheduler thread and housekeeping."""
    return n_workers * 3 + 2


def run_worker_loop(
    *,
    poll_idle_s: float | None = None,
    lease_seconds_arg: int | None = None,
    stop_event: threading.Event | None = None,
    shutdown_grace_s: float | None = None,
) -> None:
    stop = stop_event or _STOP_EVENT
    if stop_event is None:
        _STOP_EVENT.clear()
    settings = get_settings()
    n_workers = worker_concurrency()
    init_engine(settings, min_pool_size=worker_pool_min_size(n_workers))
    base_wid = _worker_id()
    lease = lease_seconds_arg if lease_seconds_arg is not None else lease_seconds()
    idle = poll_idle_s if poll_idle_s is not None else poll_idle_seconds()
    hb = heartbeat_interval_seconds()
    grace = shutdown_grace_s if shutdown_grace_s is not None else worker_shutdown_grace_s(lease)
    if stop_event is None:
        _install_signal_handlers()
    _log.info(
        "worker_start id=%s workers=%s lease_s=%s heartbeat_interval_s=%s poll_idle_s=%s",
        base_wid,
        n_workers,
        lease,
        hb,
        idle,
    )
    from rtb_backend.jobs.schedule_tick import start_scheduler_thread

    sched = start_scheduler_thread(stop_event=stop)

    def _thread_main(idx: int) -> None:
        wid = f"{base_wid}-t{idx}"
        while not stop.is_set():
            try:
                worked = run_worker_once(worker_id=wid, lease_seconds_arg=lease)
            except Exception:
                _log.exception("worker_iteration_failed worker_id=%s", wid)
                worked = False
            if not worked:
                if stop.wait(idle):
                    break

    threads: list[threading.Thread] = []
    for i in range(n_workers):
        t = threading.Thread(target=_thread_main, args=(i,), name=f"rtb-worker-t{i}", daemon=True)
        t.start()
        threads.append(t)

    try:
        while any(t.is_alive() for t in threads):
            for t in threads:
                t.join(timeout=0.5)
            if stop.is_set():
                break
    finally:
        stop.set()
        shutdown_deadline = time.monotonic() + grace
        for t in [*threads, *([sched] if sched is not None else [])]:
            remaining = max(0.0, shutdown_deadline - time.monotonic())
            t.join(timeout=remaining)
        alive = [t.name for t in threads if t.is_alive()]
        if alive:
            # Daemon threads: process exit abandons them; their jobs are reclaimed
            # as worker_lost once the lease expires (P5/P6).
            _log.warning("worker_shutdown_grace_exceeded grace_s=%s alive=%s", grace, alive)
