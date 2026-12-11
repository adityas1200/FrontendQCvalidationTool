"""SSRF guard for Snowflake hosts.

Today Deno strips a trailing ``.snowflakecomputing.com`` then rebuilds the
account host (`supabase/functions/_shared/snowflake-auth.ts` L4–5,
`normalizeSnowflakeAccount`). Privatelink accounts keep the
``….privatelink`` label inside the account id and still resolve under
``*.snowflakecomputing.com`` (e.g. ``xy.privatelink.snowflakecomputing.com``).
There is no separate privatelink TLD in current code — only that suffix.
"""

from __future__ import annotations

import re

from rtb_backend.errors import ApiError

_SF_SUFFIX = ".snowflakecomputing.com"
# Account identifier after stripping the public suffix (may include .privatelink).
_ACCOUNT_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?)*$",
    re.IGNORECASE,
)


def normalize_account_identifier(value: str | None) -> str:
    raw = (value or "").strip()
    raw = re.sub(r"^https?://", "", raw, flags=re.IGNORECASE)
    raw = raw.rstrip("/")
    if raw.lower().endswith(_SF_SUFFIX):
        raw = raw[: -len(_SF_SUFFIX)]
    return raw.strip()


def resolve_allowed_snowflake_host(
    *,
    account: str | None,
    host: str | None,
) -> tuple[str, str]:
    """Return (account_identifier, hostname) or raise ApiError invalid_host.

    Hostname must be ``{account}.snowflakecomputing.com`` derived from the
    account field, or an explicit host that **ends with**
    ``.snowflakecomputing.com`` (covers privatelink variants used today).
    """
    host_raw = (host or "").strip()
    host_raw = re.sub(r"^https?://", "", host_raw, flags=re.IGNORECASE).rstrip("/")

    if host_raw:
        host_l = host_raw.lower()
        if not host_l.endswith(_SF_SUFFIX) or len(host_l) <= len(_SF_SUFFIX):
            raise ApiError(400, "invalid_host")
        # Reject credentials / paths / ports in host string
        if any(c in host_raw for c in ("/", "?", "#", "@", " ", "\\")):
            raise ApiError(400, "invalid_host")
        prefix = host_raw[: -len(_SF_SUFFIX)]
        if ":" in prefix:
            raise ApiError(400, "invalid_host")
        acct = normalize_account_identifier(host_raw)
        if not acct or len(acct) > 240 or not _ACCOUNT_RE.match(acct):
            raise ApiError(400, "invalid_host")
        return acct, f"{acct}{_SF_SUFFIX}"

    acct = normalize_account_identifier(account)
    if not acct or len(acct) > 240 or not _ACCOUNT_RE.match(acct):
        raise ApiError(400, "invalid_host")
    return acct, f"{acct}{_SF_SUFFIX}"
