"""Mask Browserless / runtime error text (Y4) — password, username, token."""

from __future__ import annotations

import re
from typing import Any

from rtb_backend.browserless.client import mask_browserless_url
from rtb_backend.runs.sanitize import mask_secrets_in_text

_REDACT = "***"


def mask_browserless_error(
    text: str | None,
    *,
    password: str | None = None,
    username: str | None = None,
    token: str | None = None,
) -> str | None:
    """Mask secrets in Browserless/runtime error strings before store or return."""
    if text is None:
        return None
    out = str(text)
    out = mask_secrets_in_text(out) or out
    out = mask_browserless_url(out, token=token)
    for secret in (password, username, token):
        if secret and len(secret) >= 1 and secret in out:
            out = out.replace(secret, _REDACT)
    # username=... patterns that slipped through
    out = re.sub(
        r"(?i)\b(username|user)\s*([:=])\s*([^\s,;\"']+)",
        rf"\1\2{_REDACT}",
        out,
    )
    return out


def mask_browserless_payload(
    payload: Any,
    *,
    password: str | None = None,
    username: str | None = None,
    token: str | None = None,
) -> Any:
    """Recursively mask string leaves; drop screenshot bytes from error paths."""
    if isinstance(payload, str):
        return mask_browserless_error(
            payload, password=password, username=username, token=token
        )
    if isinstance(payload, dict):
        out: dict[str, Any] = {}
        for k, v in payload.items():
            kl = str(k).lower()
            if kl in {"screenshot", "screenshot_b64", "code", "wrapped", "wrapped_code"}:
                continue
            out[str(k)] = mask_browserless_payload(
                v, password=password, username=username, token=token
            )
        return out
    if isinstance(payload, list):
        return [
            mask_browserless_payload(
                x, password=password, username=username, token=token
            )
            for x in payload
        ]
    return payload
