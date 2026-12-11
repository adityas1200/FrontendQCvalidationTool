"""Intentional size caps for heal/analyze LLM prompts (not present in Deno)."""

from __future__ import annotations

import json
from typing import Any

from rtb_backend.runs.sanitize import mask_secrets_in_text

# Intentional difference from Deno (no caps there) — see HEAL_ANALYZE_PLAN.md §4 / P5.
ANALYSIS_CAP = 8_000
FAILURE_BLOB_CAP = 16_000
ASSERTION_SPEC_CAP = 16_000
PLAYWRIGHT_CODE_CAP = 40_000


def _truncate(s: str, cap: int) -> str:
    if len(s) <= cap:
        return s
    head = cap // 2
    tail = cap - head - 20
    return f"{s[:head]}\n…[truncated]…\n{s[-tail:]}"


def cap_text(value: Any, cap: int) -> str:
    raw = "" if value is None else str(value)
    masked = mask_secrets_in_text(raw) or raw
    return _truncate(masked, cap)


def cap_json(value: Any, cap: int) -> str:
    try:
        blob = json.dumps(value, default=str, separators=(",", ":"))
    except TypeError:
        blob = str(value)
    masked = mask_secrets_in_text(blob) or blob
    return _truncate(masked, cap)


def head_tail_code(code: str | None, cap: int = PLAYWRIGHT_CODE_CAP) -> str:
    raw = code or ""
    masked = mask_secrets_in_text(raw) or raw
    return _truncate(masked, cap)
