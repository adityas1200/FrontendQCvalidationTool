"""P14 — Deno-parity Browserless timeout chain (env-overridable).

Deno today: ``timeout`` query = 600_000 ms; ``AbortSignal.timeout(budget + 15_000)``.
Job hard cap sits above HTTP so the worker can mark failed cleanly.
"""

from __future__ import annotations

import os


def _int_env(name: str, default: int, *, lo: int, hi: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        n = int(raw)
    except ValueError:
        return default
    return max(lo, min(hi, n))


def browserless_timeout_ms() -> int:
    """Browserless session ``timeout`` query param (default 600000)."""
    return _int_env("BROWSERLESS_TIMEOUT_MS", 600_000, lo=1_000, hi=1_800_000)


def browserless_http_timeout_s() -> float:
    """HTTP client abort = BL budget + 15s (default 615)."""
    raw = (os.environ.get("BROWSERLESS_HTTP_TIMEOUT_S") or "").strip()
    if raw:
        try:
            return max(2.0, float(raw))
        except ValueError:
            pass
    return (browserless_timeout_ms() / 1000.0) + 15.0


def playwright_job_hard_cap_s() -> float:
    """Worker hard wall clock (default 660)."""
    return float(_int_env("PLAYWRIGHT_JOB_HARD_CAP_S", 660, lo=30, hi=3600))


def timeout_chain_ok() -> bool:
    """Invariant: BL_ms/1000 < HTTP_s < hard_cap_s (script budget == BL for Deno)."""
    bl = browserless_timeout_ms() / 1000.0
    http = browserless_http_timeout_s()
    hard = playwright_job_hard_cap_s()
    return bl < http < hard
