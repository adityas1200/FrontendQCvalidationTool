"""Secret resolution for warehouse connectivity tests.

Unsaved-form tests: only names on the SNOWFLAKE_SECRET_REFS allowlist
(plus SNOWFLAKE_PASSWORD / SNOWFLAKE_TOKEN) are read from the environment.
Any other env-looking name is treated as a **literal** and never looked up
in ``os.environ`` (blocks exfil of e.g. ANTHROPIC_API_KEY).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import Literal

_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _approved_refs(lookup: Callable[[str], str | None]) -> set[str]:
    extra = (lookup("SNOWFLAKE_SECRET_REFS") or "").split(",")
    return {"SNOWFLAKE_PASSWORD", "SNOWFLAKE_TOKEN"} | {
        n.strip() for n in extra if n.strip()
    }


def resolve_secret_for_warehouse_test(
    reference: str | None,
    kind: Literal["password", "token"],
    lookup: Callable[[str], str | None] | None = None,
) -> str | None:
    """Resolve password/token for the Settings connectivity probe only."""
    if not reference:
        return None
    get = lookup or (lambda name: os.environ.get(name))
    approved = _approved_refs(get)
    if reference in approved:
        value = get(reference)
        if not value:
            raise RuntimeError("secret_unavailable")
        return value
    # Env-looking but not allowlisted → literal (never os.environ).
    if _ENV_NAME.match(reference):
        return reference
    # Non-env-looking password/token → literal (legacy Deno password path).
    if kind in ("password", "token"):
        return reference
    return reference
