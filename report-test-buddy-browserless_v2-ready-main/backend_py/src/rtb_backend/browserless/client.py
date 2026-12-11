"""Browserless /function client — parity with playwright-runtime token wiring.

BROWSERLESS_TOKEN is sent the same way as
`supabase/functions/playwright-runtime/index.ts` `buildBrowserlessFunctionUrl`
(lines 138–149): query `?token=…&timeout=…&launch=…`, plus `Authorization: Bearer`.
MSTR credentials belong in the JSON `context` body (not the Browserless token).
Always mask the token in logs / errors / exceptions.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Protocol
from urllib.parse import quote, urlencode

from rtb_backend.runs.sanitize import mask_secrets_in_text

_log = logging.getLogger("rtb.browserless")

_TOKEN_QUERY = re.compile(r"(?i)([?&](?:token|apiKey|key)=)([^&]*)")

DEFAULT_OSS_HOST = "http://127.0.0.1:3000"
CAPTURE_VIEWPORT = {"width": 1920, "height": 1080, "deviceScaleFactor": 1}
CAPTURE_LAUNCH_ARGS = [
    "--ignore-certificate-errors",
    "--window-size=1920,1080",
    "--force-device-scale-factor=1",
]


def mask_browserless_url(url: str, *, token: str | None = None) -> str:
    """Mask BROWSERLESS_TOKEN in URLs for logs/errors/exceptions."""
    masked = _TOKEN_QUERY.sub(r"\1***", url)
    tok = (token if token is not None else os.environ.get("BROWSERLESS_TOKEN") or "").strip()
    if tok and tok in masked:
        masked = masked.replace(tok, "***")
    # Also mask percent-encoded forms
    if tok:
        enc = quote(tok, safe="")
        if enc and enc in masked:
            masked = masked.replace(enc, "***")
    return mask_secrets_in_text(masked) or masked


class BrowserlessTransport(Protocol):
    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any] | str,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        ...


class FakeBrowserlessTransport:
    def __init__(self, *, status: int = 200, payload: dict[str, Any] | None = None) -> None:
        self.status = status
        self.payload = payload or {"ok": True}
        self.calls: list[dict[str, Any]] = []

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any] | str,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        body_keys = sorted(body.keys()) if isinstance(body, dict) else []
        self.calls.append(
            {
                "url": url,
                "url_masked": mask_browserless_url(url),
                "body_keys": body_keys,
                "has_token_in_url": "token=" in url.lower(),
                "has_auth_bearer": bool(
                    (headers.get("Authorization") or "").startswith("Bearer ")
                ),
                "timeout_s": timeout_s,
            }
        )
        if self.status >= 400:
            return self.status, "browserless_error"
        return self.status, self.payload


def _is_oss(env: dict[str, str]) -> bool:
    explicit = (env.get("BROWSERLESS_OSS") or "").strip().lower()
    if explicit in {"true", "1", "yes"}:
        return True
    if explicit in {"false", "0", "no"}:
        return False
    # Default: local / no cloud host → OSS path (parity with resolveBrowserlessConfig)
    host = (env.get("BROWSERLESS_HOST") or "").strip().lower()
    if not host or "127.0.0.1" in host or "localhost" in host:
        return True
    return False


def _function_path(env: dict[str, str]) -> str:
    return "/chromium/function" if _is_oss(env) else "/function"


def _timeout_ms(env: dict[str, str]) -> int:
    raw = (env.get("BROWSERLESS_TIMEOUT_MS") or "").strip()
    try:
        n = int(raw)
    except ValueError:
        return 600_000
    return max(1_000, min(n, 1_800_000))


def _launch_arg_list(env: dict[str, str]) -> list[str]:
    args = list(CAPTURE_LAUNCH_ARGS)
    extra = (env.get("BROWSERLESS_CHROMIUM_ARGS") or "").strip()
    if extra:
        for raw in extra.split(","):
            flag = raw.strip()
            if not flag or re.match(r"(?i)^--proxy-server(?:=|$)", flag):
                continue
            args.append(flag)
    return args


def build_browserless_function_url(
    *,
    token: str,
    env: dict[str, str] | None = None,
) -> str:
    """Parity with playwright-runtime `buildBrowserlessFunctionUrl` (index.ts:138–149)."""
    lookup = env if env is not None else dict(os.environ)
    host = (lookup.get("BROWSERLESS_HOST") or DEFAULT_OSS_HOST).strip().rstrip("/")
    # Strip accidental path/query from host; path comes from OSS/cloud choice.
    if "://" not in host:
        host = f"http://{host}"
    # If host already includes /function, use its origin only
    for suffix in ("/chromium/function", "/function"):
        if host.endswith(suffix):
            host = host[: -len(suffix)]
            break
    path = _function_path(lookup)
    params = {
        "token": token,
        "timeout": str(_timeout_ms(lookup)),
        "launch": json.dumps(
            {"args": _launch_arg_list(lookup), "defaultViewport": CAPTURE_VIEWPORT},
            separators=(",", ":"),
        ),
    }
    return f"{host}{path}?{urlencode(params)}"


def post_function(
    *,
    code: str,
    context: dict[str, Any] | None = None,
    transport: BrowserlessTransport | None = None,
    env: dict[str, str] | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """POST to Browserless /function matching playwright-runtime token placement."""
    lookup = env if env is not None else dict(os.environ)
    token = (lookup.get("BROWSERLESS_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("missing_browserless_token")

    url = build_browserless_function_url(token=token, env=lookup)
    # Body: code + context only (MSTR creds live in context when callers pass them).
    body: dict[str, Any] = {"code": code, "context": context or {}}
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    budget_s = timeout_s if timeout_s is not None else (_timeout_ms(lookup) / 1000.0) + 15.0

    # Y4: never log code / wrapped body — size only
    _log.info(
        "browserless_post url=%s code_len=%s",
        mask_browserless_url(url, token=token),
        len(code or ""),
    )
    tx = transport or _HttpxTransport()
    try:
        status, payload = tx.post_json(url, headers=headers, body=body, timeout_s=budget_s)
    except Exception as e:
        raise RuntimeError(
            f"browserless_fetch_failed:{mask_browserless_url(str(e), token=token)}"
        ) from None
    if status < 200 or status >= 300:
        err_snip = ""
        if isinstance(payload, str):
            from rtb_backend.browserless.errors import mask_browserless_error

            err_snip = (mask_browserless_error(payload, token=token) or "")[:200]
        raise RuntimeError(f"browserless_http_{status}:{err_snip}" if err_snip else f"browserless_http_{status}")
    if not isinstance(payload, dict):
        raise RuntimeError("browserless_bad_payload")
    return payload


class _HttpxTransport:
    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any] | str,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        import httpx

        with httpx.Client(timeout=timeout_s) as client:
            if isinstance(body, str):
                resp = client.post(url, headers=headers, content=body)
            else:
                resp = client.post(url, headers=headers, json=body)
            try:
                return resp.status_code, resp.json()
            except Exception:
                return resp.status_code, (resp.text or "")[:300]
