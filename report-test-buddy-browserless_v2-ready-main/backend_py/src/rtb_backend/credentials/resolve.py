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
    """MSTR credential_profiles.password_secret_ref — exact Deno parity.

    Deno ``playwright-runtime/index.ts:509-510``::

        const ref = cred.password_secret_ref || "";
        const password = ref ? (Deno.env.get(ref) ?? ref) : "";

    Any non-empty ref is looked up as an env var name; if that env var is not set the
    ref itself is the password (literal). A set-but-empty env var yields "" (``??``
    only falls back on undefined). Empty/None ref → None (callers use ``or ""``).
    """
    if not reference:
        return None
    get = lookup or (lambda name: os.environ.get(name))
    value = get(reference)
    return reference if value is None else value
