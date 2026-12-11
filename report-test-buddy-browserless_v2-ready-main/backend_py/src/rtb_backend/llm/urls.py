from __future__ import annotations

import os

DEFAULT_BASE_URL = "https://chat.int.bayer.com/anthropic"
DEFAULT_MODEL = "claude-sonnet-4.5"
DEFAULT_ANTHROPIC_FETCH_TIMEOUT_MS = 240_000
ANTHROPIC_FETCH_MAX_ATTEMPTS = 3
ANTHROPIC_FETCH_BACKOFF_MS = 2_000


def anthropic_base_url(env: dict[str, str] | None = None) -> str:
    lookup = env if env is not None else os.environ
    raw = (lookup.get("ANTHROPIC_BASE_URL") or DEFAULT_BASE_URL).strip()
    return raw.rstrip("/") or DEFAULT_BASE_URL


def anthropic_messages_url(env: dict[str, str] | None = None) -> str:
    base = anthropic_base_url(env)
    if base.lower().endswith("/v1/messages"):
        return base
    if base.lower().endswith("/v1"):
        return f"{base}/messages"
    return f"{base}/v1/messages"


def resolve_claude_model(
    configured: str | None = None,
    *,
    env: dict[str, str] | None = None,
) -> str:
    lookup = env if env is not None else os.environ
    from_env = (lookup.get("CLAUDE_MODEL") or lookup.get("ANTHROPIC_MODEL") or "").strip()
    if from_env:
        return from_env
    if configured and configured.lower().startswith("claude"):
        return configured
    return DEFAULT_MODEL


def anthropic_fetch_timeout_ms(env: dict[str, str] | None = None) -> int:
    lookup = env if env is not None else os.environ
    raw = lookup.get("ANTHROPIC_FETCH_TIMEOUT_MS") or ""
    try:
        n = int(raw)
    except ValueError:
        return DEFAULT_ANTHROPIC_FETCH_TIMEOUT_MS
    if n >= 30_000:
        return min(n, 600_000)
    return DEFAULT_ANTHROPIC_FETCH_TIMEOUT_MS
