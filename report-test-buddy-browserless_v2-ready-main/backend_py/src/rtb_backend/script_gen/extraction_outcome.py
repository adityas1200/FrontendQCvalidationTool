"""Auth/login stop detection for validate loop (Deno extraction-outcome.ts)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse


def _pathname_only(url: Any) -> str | None:
    if url is None:
        return None
    raw = str(url).strip()
    if not raw:
        return None
    try:
        return urlparse(raw).path or raw
    except Exception:
        return re.sub(r"^https?://[^/]+", "", raw, flags=re.I) or raw


def looks_like_login_page_url(url: Any) -> bool:
    path = _pathname_only(url)
    if not path:
        return False
    return bool(
        re.search(
            r"(?:^|/)(?:login|signin|sign-in|logon|auth|authentication)(?:/|$)",
            path,
            re.I,
        )
    )


def is_auth_failure_error(error: Any) -> bool:
    text = str(error or "")
    return bool(
        re.search(
            r"LOGIN_FAILED|AUTH_REQUIRED|SIGNIN_TIMEOUT|signin_timeout|session[\s_]*expir|"
            r"login\s*page|auth_failure|stayed_on_login|invalid[\s_]*(credential|password|user)|"
            r"wrong[\s_]*password|account[\s_]*(locked|expired|disabled)|"
            r"account.*(lock|expir|disabl|suspend)",
            text,
            re.I,
        )
    )


def is_browserless_timeout_error(error: Any) -> bool:
    text = str(error or "")
    return bool(
        re.search(
            r"BROWSERLESS_TIMEOUT|browserless.*(timeout|timed?\s*out)|chromium/function.*timeout",
            text,
            re.I,
        )
    )


def report_login_failure(payload: Any) -> str | None:
    if not payload or not isinstance(payload, dict):
        return None
    if is_auth_failure_error(payload.get("error")) or is_auth_failure_error(payload.get("message")):
        return "auth_failure"
    if looks_like_login_page_url(payload.get("url")) or looks_like_login_page_url(payload.get("final_url")):
        return "stayed_on_login_page"
    seen: set[int] = set()

    def walk(value: Any, depth: int = 0) -> bool:
        if not value or not isinstance(value, dict) or depth > 12:
            return False
        oid = id(value)
        if oid in seen:
            return False
        seen.add(oid)
        if is_auth_failure_error(value.get("error")) or is_auth_failure_error(value.get("message")):
            return True
        if looks_like_login_page_url(value.get("url")) or looks_like_login_page_url(value.get("final_url")):
            return True
        skip = frozenset({"values", "rows", "data", "columns", "diff"})
        for key, child in value.items():
            if key in skip:
                continue
            if walk(child, depth + 1):
                return True
        return False

    return "stayed_on_login_page" if walk(payload) else None


def report_execution_retry_stop(payload: Any) -> str | None:
    login = report_login_failure(payload)
    if login:
        return login
    if isinstance(payload, dict):
        err = payload.get("error") or payload.get("message")
        if is_browserless_timeout_error(err):
            return "browserless_timeout"
    return None