"""Credential resolution — parity with Deno snowflake-auth + MSTR env-or-literal."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import Literal

_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")


def resolve_snowflake_secret(
    reference: str | None,
    kind: Literal["password", "token"],
    lookup: Callable[[str], str | None] | None = None,
) -> str | None:
    """Exact parity with `_shared/snowflake-auth.ts` resolveSnowflakeSecret."""
    if not reference:
        return None
    get = lookup or (lambda name: os.environ.get(name))
    approved_extra = (get("SNOWFLAKE_SECRET_REFS") or "").split(",")
    approved = {"SNOWFLAKE_PASSWORD", "SNOWFLAKE_TOKEN"} | {
        n.strip() for n in approved_extra if n.strip()
    }
    if reference in approved:
        value = get(reference)
        if not value:
            raise RuntimeError("Configured warehouse secret is unavailable")
        return value
    if kind == "password" and not _ENV_NAME.match(reference):
        return reference
    raise RuntimeError(
        "Warehouse secret reference is not approved. Configure SNOWFLAKE_SECRET_REFS on the server."
    )


def resolve_mstr_secret(
    reference: str | None,
    lookup: Callable[[str], str | None] | None = None,
) -> str | None:
    """MSTR credential_profiles.password_secret_ref: ENV_NAME → env, else literal.

    If the ref looks like an env var name but the env var is missing → error
    (same “configured secret unavailable” behaviour as Snowflake approved refs).
    """
    if not reference:
        return None
    get = lookup or (lambda name: os.environ.get(name))
    if _ENV_NAME.match(reference):
        value = get(reference)
        if not value:
            raise RuntimeError("Configured credential secret is unavailable")
        return value
    return reference
