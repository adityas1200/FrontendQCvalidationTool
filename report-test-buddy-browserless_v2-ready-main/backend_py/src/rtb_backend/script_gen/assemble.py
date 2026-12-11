"""Pure-Python MSTR template assembly (#9b G1)."""

from __future__ import annotations

from typing import Any

from rtb_backend.script_gen.templates.orchestrate import try_working_templates as _try_order

__all__ = ["try_working_templates"]


def try_working_templates(
    *,
    scenario: dict[str, Any],
    existing_script: dict[str, Any] | None,
    target: str,
    report_url: str,
    timeout_s: float = 60.0,
) -> dict[str, Any] | None:
    """Return ``{kind, generated_by, code, meta}`` or None (LLM fallback)."""
    del timeout_s  # retained for API compatibility
    hit = _try_order(
        scenario=scenario,
        existing_script=existing_script,
        target=target,
        report_url=report_url,
    )
    if hit is None:
        return None
    code = hit.get("code")
    if isinstance(code, str):
        hit = {**hit, "code": code.replace("\r\n", "\n").replace("\r", "\n")}
    return hit