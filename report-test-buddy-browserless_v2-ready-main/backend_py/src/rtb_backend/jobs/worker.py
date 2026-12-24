"""Worker process loop — `python -m rtb_backend worker`."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid
from typing import Callable, Mapping
from urllib.parse import urlparse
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
    heartbeat_job_detached,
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


HEARTBEAT_STALLED_SECONDS = 60.0


class HeartbeatThread:
    """Independent bounded heartbeat so a blocking handler cannot starve the lease."""

    def __init__(
        self,
        *,
        job_id: UUID | str,
        worker_id: str,
        interval_s: float,
        clock: Callable[[], float] = time.monotonic,
        beat: Callable[..., bool] = heartbeat_job_detached,
    ) -> None:
        self.job_id = job_id
        self.worker_id = worker_id
        self.interval_s = max(0.05, float(interval_s))
        self._clock = clock
        self._beat = beat
        self._last_success_at = clock()
        self._stalled = False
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

    def _attempt(self) -> None:
        now = self._clock()
        try:
            owned = self._beat(self.job_id, worker_id=self.worker_id)
            if not owned:
                _log.warning(
                    "heartbeat_ownership_lost job_id=%s worker_id=%s",
                    self.job_id,
                    self.worker_id,
                )
                self._log_stalled_if_needed(now)
                return
            age = now - self._last_success_at
            self._last_success_at = now
            if self._stalled:
                _log.info(
                    "heartbeat_recovered job_id=%s worker_id=%s age_s=%.1f",
                    self.job_id,
                    self.worker_id,
                    age,
                )
                self._stalled = False
        except Exception:
            _log.exception("heartbeat_failed job_id=%s", self.job_id)
            self._log_stalled_if_needed(now)

    def _log_stalled_if_needed(self, now: float) -> None:
        age = now - self._last_success_at
        if age >= HEARTBEAT_STALLED_SECONDS and not self._stalled:
            _log.warning(
                "heartbeat_stalled job_id=%s worker_id=%s age_s=%.1f",
                self.job_id,
                self.worker_id,
                age,
            )
            self._stalled = True

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            self._attempt()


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


_STOP_REASON: dict[str, str] = {}


def _install_signal_handlers() -> None:
    def _handler(signum: int, _frame: object) -> None:
        _log.info("worker_signal signum=%s", signum)
        _STOP_REASON.setdefault("reason", f"signal:{signum}")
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


DEFAULT_BROWSERLESS_HOST = "http://127.0.0.1:3000"  # same default as browserless/runner.py


def worker_config_problems(database_url: str | None, environ: Mapping[str, str]) -> list[str]:
    """Names (never values) of required worker settings that are missing."""
    missing: list[str] = []
    if not (database_url or "").strip():
        missing.append("DATABASE_URL")
    if not (environ.get("BROWSERLESS_TOKEN") or "").strip():
        missing.append("BROWSERLESS_TOKEN")
    return missing


def _safe_host(url: str | None) -> str:
    """scheme://host:port only — drops user, password, path and query (tokens)."""
    p = urlparse((url or "").strip())
    if not p.hostname:
        return "-"
    port = f":{p.port}" if p.port else ""
    scheme = f"{p.scheme}://" if p.scheme and not p.scheme.startswith("postgres") else ""
    return f"{scheme}{p.hostname}{port}"


def describe_worker_startup(database_url: str | None, environ: Mapping[str, str]) -> dict[str, str]:
    from rtb_backend import __version__
    from rtb_backend.jobs.schedule_tick import scheduler_enabled

    db = urlparse((database_url or "").strip())
    return {
        "version": __version__,
        "db_host": _safe_host(database_url),
        "db_name": (db.path or "/").lstrip("/") or "-",
        "browserless_host": _safe_host(
            environ.get("BROWSERLESS_HOST") or DEFAULT_BROWSERLESS_HOST
        ),
        "scheduler": "on" if scheduler_enabled() else "off",
        "concurrency": str(worker_concurrency()),
    }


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
        _STOP_REASON.clear()
    reason = "unknown"
    try:
        _run_worker_loop_inner(
            stop=stop,
            own_signals=stop_event is None,
            poll_idle_s=poll_idle_s,
            lease_seconds_arg=lease_seconds_arg,
            shutdown_grace_s=shutdown_grace_s,
        )
        reason = _STOP_REASON.get("reason") or (
            "stop_requested" if stop.is_set() else "threads_exited"
        )
    except BaseException as e:
        reason = f"error:{type(e).__name__}"
        _log.exception("worker_failed")
        raise
    finally:
        _log.info("worker_stop reason=%s", reason)


def _run_worker_loop_inner(
    *,
    stop: threading.Event,
    own_signals: bool,
    poll_idle_s: float | None,
    lease_seconds_arg: int | None,
    shutdown_grace_s: float | None,
) -> None:
    settings = get_settings()
    from rtb_backend.artifacts.store import validate_artifact_store_config

    validate_artifact_store_config()  # fail fast (e.g. s3 without bucket)
    n_workers = worker_concurrency()
    init_engine(settings, min_pool_size=worker_pool_min_size(n_workers))
    base_wid = _worker_id()
    lease = lease_seconds_arg if lease_seconds_arg is not None else lease_seconds()
    idle = poll_idle_s if poll_idle_s is not None else poll_idle_seconds()
    hb = heartbeat_interval_seconds()
    grace = shutdown_grace_s if shutdown_grace_s is not None else worker_shutdown_grace_s(lease)
    if own_signals:
        _install_signal_handlers()
    info = describe_worker_startup(settings.database_url, os.environ)
    _log.info(
        "worker_start version=%s db_host=%s db_name=%s browserless_host=%s scheduler=%s "
        "concurrency=%s id=%s lease_s=%s heartbeat_interval_s=%s poll_idle_s=%s",
        info["version"],
        info["db_host"],
        info["db_name"],
        info["browserless_host"],
        info["scheduler"],
        info["concurrency"],
        base_wid,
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
