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


def _payload_url(payload: Any) -> str | None:
    """Port extraction-outcome.ts extractPayloadUrl (only structured URL fields)."""
    if not isinstance(payload, dict):
        return None
    extracted = payload.get("extracted")
    extracted = extracted if isinstance(extracted, dict) else payload
    result = extracted.get("result") if isinstance(extracted, dict) else None
    result = result if isinstance(result, dict) else {}
    raw = (
        extracted.get("url")
        or extracted.get("final_url")
        or result.get("url")
        or result.get("final_url")
        or payload.get("url")
        or ""
    )
    return str(raw).strip() or None


def _payload_error(payload: Any) -> str | None:
    """Port extraction-outcome.ts extractPayloadError; never inspect KPI values."""
    if not isinstance(payload, dict):
        return None
    extracted = payload.get("extracted")
    extracted = extracted if isinstance(extracted, dict) else None
    result = extracted.get("result") if isinstance(extracted, dict) else None
    result = result if isinstance(result, dict) else {}
    raw = (
        payload.get("error")
        or (extracted or {}).get("error")
        or result.get("error")
        or (payload.get("message") if payload.get("ok") is False else None)
        or ((extracted or {}).get("message") if extracted and extracted.get("ok") is False else None)
    )
    return str(raw).strip() if raw is not None and str(raw).strip() else None


def classify_runtime_payload(payload: Any, *, target: str = "main") -> dict[str, Any]:
    """Deno extraction-outcome.ts:166-223 structured runtime classification.

    Timeout wins over authentication. Only recognized error/message fields and final
    URL pathname can establish auth failure; KPI values, tables, rows and diagnostics
    are excluded by ``report_login_failure``.
    """
    error = _payload_error(payload)
    url = _payload_url(payload)
    top_error = payload.get("error") if isinstance(payload, dict) else None
    if is_browserless_timeout_error(error) or is_browserless_timeout_error(top_error):
        return {
            "category": "browserless_timeout",
            "error": error or "BROWSERLESS_TIMEOUT",
            "url": url,
            "auth_failure": False,
            "browserless_timeout": True,
        }
    login_url = looks_like_login_page_url(url)
    nested_auth = report_login_failure(payload)
    auth_error = is_auth_failure_error(error) or bool(nested_auth)
    if login_url or auth_error:
        # Batch 1 needs the boolean only; reason taxonomy stays Deno-compatible enough
        # without serializing arbitrary payload text into a persisted result.
        return {
            "category": "auth_failure",
            "error": nested_auth or ("stayed_on_login_page" if login_url else "auth_failure"),
            "url": url,
            "auth_failure": True,
            "browserless_timeout": False,
        }
    if error:
        return {
            "category": "fail",
            "error": error,
            "url": url,
            "auth_failure": False,
            "browserless_timeout": False,
        }
    return {
        "category": "pass",
        "error": None,
        "url": url,
        "auth_failure": False,
        "browserless_timeout": False,
    }


def report_execution_retry_stop(payload: Any) -> str | None:
    classified = classify_runtime_payload(payload)
    if classified["auth_failure"]:
        return str(classified["error"] or "auth_failure")
    if classified["browserless_timeout"]:
        return "browserless_timeout"
    return None