"""Worker lease / heartbeat knobs (M6).

| Knob | Default | Env | Meaning |
|---|---|---|---|
| `DEFAULT_LEASE_SECONDS` | 120 | `WORKER_LEASE_SECONDS` | Reclaim running jobs whose `heartbeat_at` is older than this. |
| `DEFAULT_HEARTBEAT_INTERVAL_SECONDS` | 30 | `WORKER_HEARTBEAT_INTERVAL_SECONDS` | Handlers should refresh heartbeat at least this often during long work. |
| `DEFAULT_POLL_IDLE_SECONDS` | 1.0 | `WORKER_POLL_IDLE_SECONDS` | Sleep when the queue is empty. |

Reclaim threshold == lease seconds (stale if `heartbeat_at < now() - lease`).
Heartbeat is written on claim and by a **background HeartbeatThread** started at claim /
stopped at completion (independent of a blocking handler), plus `heartbeat_job` /
progress updates.
"""

from __future__ import annotations

import os


def _int_env(name: str, default: int, *, minimum: int = 1) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        n = int(raw)
    except ValueError:
        return default
    return max(minimum, n)


def _float_env(name: str, default: float, *, minimum: float = 0.1) -> float:
    raw = (os.environ.get(name) or "").strip()
    try:
        n = float(raw)
    except ValueError:
        return default
    return max(minimum, n)


DEFAULT_LEASE_SECONDS = 120
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 30
DEFAULT_POLL_IDLE_SECONDS = 1.0
DEFAULT_JOB_RETENTION_DAYS = 30
DEFAULT_RETENTION_BATCH_SIZE = 500


def lease_seconds() -> int:
    return _int_env("WORKER_LEASE_SECONDS", DEFAULT_LEASE_SECONDS, minimum=30)


def heartbeat_interval_seconds() -> int:
    return _int_env(
        "WORKER_HEARTBEAT_INTERVAL_SECONDS",
        DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        minimum=5,
    )


def poll_idle_seconds() -> float:
    return _float_env("WORKER_POLL_IDLE_SECONDS", DEFAULT_POLL_IDLE_SECONDS)


def job_retention_days() -> int:
    return _int_env("JOB_RETENTION_DAYS", DEFAULT_JOB_RETENTION_DAYS, minimum=1)


def retention_batch_size() -> int:
    return _int_env("JOB_RETENTION_BATCH_SIZE", DEFAULT_RETENTION_BATCH_SIZE, minimum=1)
