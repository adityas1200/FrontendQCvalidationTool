"""Allowlist + secret scrubbing for Settings responses. Never return secret values."""

from __future__ import annotations

import re
from typing import Any

SECRET_KEY_RE = re.compile(
    r"(private_key|pem|passphrase|password|secret|token|authorization|api[-_]?key)",
    re.IGNORECASE,
)

# Non-secret keys allowed inside warehouse/browser/llm `extra` JSON.
EXTRA_ALLOWLIST = frozenset(
    {
        "account",
        "warehouse",
        "role",
        "database",
        "schema",
        "host",
        "port",
        "http_path",
        "auth_method",
        "authenticator",
        "region",
        "project",
        "dataset",
        "headers",  # presence only — values scrubbed below
    }
)

# Nested maps (e.g. extra.headers) — never return values; only has_* flags.
SECRET_MAP_KEYS = frozenset({"headers"})


def is_secret_key(key: str) -> bool:
    return bool(SECRET_KEY_RE.search(str(key or "")))


def scrub_extra(extra: Any) -> tuple[dict[str, Any], dict[str, bool]]:
    """Return (safe_extra, has_flags). Secret keys become has_* booleans only."""
    flags: dict[str, bool] = {}
    if not isinstance(extra, dict):
        return {}, flags
    out: dict[str, Any] = {}
    for k, v in extra.items():
        key = str(k)
        if key in SECRET_MAP_KEYS or is_secret_key(key):
            flags[f"has_{key}"] = v is not None and v != "" and v != {}
            continue
        if key not in EXTRA_ALLOWLIST:
            # Unknown keys treated as potentially secret — drop, flag presence.
            flags[f"has_{key}"] = v is not None and v != "" and v != {}
            continue
        if isinstance(v, dict):
            nested, nested_flags = scrub_extra(v)
            out[key] = nested
            for nk, nv in nested_flags.items():
                flags[f"{key}.{nk}"] = nv
        else:
            out[key] = v
    return out, flags


def has_nonempty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list)):
        return len(value) > 0
    return True


def merge_extra(
    stored: Any,
    incoming: Any | None,
    *,
    clear_keys: list[str] | None = None,
) -> dict[str, Any]:
    """Merge `extra` for PATCH: secret keys stay unless explicitly set or cleared."""
    out: dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
    for k in clear_keys or []:
        out.pop(str(k), None)
    if incoming is None:
        return out
    if not isinstance(incoming, dict):
        return out
    for k, v in incoming.items():
        key = str(k)
        if key in SECRET_MAP_KEYS or is_secret_key(key):
            # Explicit set (including empty string) replaces; omit leaves stored.
            out[key] = v
        elif key in EXTRA_ALLOWLIST:
            out[key] = v
        else:
            # Unknown keys treated as potentially secret — only set when provided.
            out[key] = v
    return out
