"""P11 ScriptRunner seam — FunctionRunner uses /function (CDP plugs in later)."""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

from rtb_backend.browserless.client import (
    build_browserless_function_url,
    mask_browserless_url,
)
from rtb_backend.browserless.errors import mask_browserless_error
from rtb_backend.browserless.timeouts import (
    browserless_http_timeout_s,
    browserless_timeout_ms,
)

_log = logging.getLogger("rtb.browserless.runner")


class BrowserlessAborted(Exception):
    error_code = "browserless_aborted"


class BrowserlessHostError(Exception):
    def __init__(self, error_code: str) -> None:
        self.error_code = error_code
        super().__init__(error_code)


@dataclass
class RunnerResult:
    ok: bool
    payload: dict[str, Any] | None
    error_code: str | None = None
    provider: str = "browserless"
    raw_js_retried: bool = False


class ScriptRunner(Protocol):
    def run(
        self,
        wrapped_code: str,
        *,
        abort_event: threading.Event | None = None,
        env: dict[str, str] | None = None,
    ) -> RunnerResult: ...


def validate_browserless_host(host: str, *, env: dict[str, str] | None = None) -> str:
    """P9: http/https only; optional BROWSERLESS_ALLOWED_HOSTS allowlist."""
    lookup = env if env is not None else dict(os.environ)
    raw = (host or "").strip() or (lookup.get("BROWSERLESS_HOST") or "").strip()
    if not raw:
        raw = "http://127.0.0.1:3000"
    if "://" not in raw:
        raw = f"http://{raw}"
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise BrowserlessHostError("browserless_host_invalid")
    hostname = (parsed.hostname or "").lower()
    allow = (lookup.get("BROWSERLESS_ALLOWED_HOSTS") or "").strip()
    if allow:
        allowed = {h.strip().lower() for h in allow.split(",") if h.strip()}
        if hostname not in allowed and raw.rstrip("/").lower() not in allowed:
            raise BrowserlessHostError("browserless_host_not_allowed")
    return f"{parsed.scheme}://{parsed.netloc}"


class AbortableHttpxTransport:
    """HTTP transport that closes the client when ``abort_event`` is set."""

    def __init__(self, abort_event: threading.Event | None = None) -> None:
        self.abort_event = abort_event
        self._client = None
        self.aborted = False

    def close(self) -> None:
        self.aborted = True
        c = self._client
        self._client = None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any] | str,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        import httpx
        from urllib.parse import urlparse

        if self.abort_event is not None and self.abort_event.is_set():
            raise BrowserlessAborted()
        # Loopback Browserless must not use corp HTTP(S)_PROXY (and polluted
        # proxy URLs with trailing \\n break httpx before the request).
        host = (urlparse(url).hostname or "").lower()
        trust_env = host not in {"127.0.0.1", "localhost", "::1"}
        self._client = httpx.Client(timeout=timeout_s, trust_env=trust_env)
        try:
            if self.abort_event is not None and self.abort_event.is_set():
                raise BrowserlessAborted()
            if isinstance(body, str):
                resp = self._client.post(url, headers=headers, content=body)
            else:
                resp = self._client.post(url, headers=headers, json=body)
            try:
                return resp.status_code, resp.json()
            except Exception:
                return resp.status_code, (resp.text or "")[:300]
        except BrowserlessAborted:
            raise
        except Exception as e:
            if self.aborted or (self.abort_event is not None and self.abort_event.is_set()):
                raise BrowserlessAborted() from e
            raise
        finally:
            self.close()


class FakeAbortableTransport:
    """Test double: optional delay; respects abort_event; supports status sequences."""

    def __init__(
        self,
        *,
        status: int = 200,
        payload: dict[str, Any] | None = None,
        delay_s: float = 0.0,
        status_sequence: list[int] | None = None,
    ) -> None:
        self.status = status
        self.payload = payload or {"data": {"ok": True, "result": {"kpis": {"a": 1}}}}
        self.delay_s = delay_s
        self.status_sequence = list(status_sequence or [])
        self.calls: list[dict[str, Any]] = []
        self.aborted = False
        self.abort_event: threading.Event | None = None

    def close(self) -> None:
        self.aborted = True
        if self.abort_event is not None:
            self.abort_event.set()

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any] | str,
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        import time

        self.calls.append(
            {
                "url_masked": mask_browserless_url(url),
                "content_type": headers.get("Content-Type"),
                "body_is_str": isinstance(body, str),
                "timeout_s": timeout_s,
            }
        )
        if self.abort_event is not None and self.abort_event.is_set():
            raise BrowserlessAborted()
        if self.delay_s > 0:
            end = time.monotonic() + self.delay_s
            while time.monotonic() < end:
                if self.abort_event is not None and self.abort_event.is_set():
                    raise BrowserlessAborted()
                time.sleep(0.05)
        if self.abort_event is not None and self.abort_event.is_set():
            raise BrowserlessAborted()
        if self.status_sequence:
            st = self.status_sequence.pop(0)
        else:
            st = self.status
        if st >= 400:
            return st, "browserless_error"
        return st, self.payload


class FunctionRunner:
    """POST /chromium/function or /function; 400/415/422 → one raw-JS retry (P14)."""

    def __init__(self, transport: Any | None = None) -> None:
        self.transport = transport

    def run(
        self,
        wrapped_code: str,
        *,
        abort_event: threading.Event | None = None,
        env: dict[str, str] | None = None,
    ) -> RunnerResult:
        lookup = env if env is not None else dict(os.environ)
        token = (lookup.get("BROWSERLESS_TOKEN") or "").strip()
        if not token:
            return RunnerResult(ok=False, payload=None, error_code="missing_browserless_token")
        try:
            validate_browserless_host(lookup.get("BROWSERLESS_HOST") or "", env=lookup)
        except BrowserlessHostError as e:
            return RunnerResult(ok=False, payload=None, error_code=e.error_code)

        # Force validated host into URL builder env
        env2 = dict(lookup)
        env2["BROWSERLESS_HOST"] = validate_browserless_host(
            lookup.get("BROWSERLESS_HOST") or "", env=lookup
        )
        # Ensure timeout ms for query string
        env2.setdefault("BROWSERLESS_TIMEOUT_MS", str(browserless_timeout_ms()))

        url = build_browserless_function_url(token=token, env=env2)
        http_s = browserless_http_timeout_s()
        headers_json = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }
        body = {"code": wrapped_code, "context": {}}
        _log.info(
            "browserless_runner url=%s code_len=%s",
            mask_browserless_url(url, token=token),
            len(wrapped_code or ""),
        )

        tx = self.transport
        if tx is None:
            tx = AbortableHttpxTransport(abort_event=abort_event)
        else:
            # Attach abort to fake transports
            if hasattr(tx, "abort_event"):
                tx.abort_event = abort_event

        raw_retried = False
        try:
            if abort_event is not None and abort_event.is_set():
                raise BrowserlessAborted()
            status, payload = tx.post_json(
                url, headers=headers_json, body=body, timeout_s=http_s
            )
            # Pre-execution content negotiation only — not a login/script retry (P6/P14)
            if status in (400, 415, 422):
                raw_retried = True
                headers_raw = {
                    "Content-Type": "application/javascript",
                    "Authorization": f"Bearer {token}",
                }
                status, payload = tx.post_json(
                    url, headers=headers_raw, body=wrapped_code, timeout_s=http_s
                )
        except BrowserlessAborted:
            return RunnerResult(ok=False, payload=None, error_code="browserless_aborted")
        except Exception as e:
            msg = mask_browserless_error(str(e), token=token)
            _log.info("browserless_runner_error err=%s", (msg or "")[:120])
            return RunnerResult(ok=False, payload=None, error_code="browserless_fetch_failed")

        if status < 200 or status >= 300:
            return RunnerResult(
                ok=False,
                payload=None,
                error_code=f"browserless_http_{status}",
                raw_js_retried=raw_retried,
            )
        if not isinstance(payload, dict):
            return RunnerResult(ok=False, payload=None, error_code="browserless_bad_payload")
        return RunnerResult(
            ok=True,
            payload=payload,
            provider="browserless",
            raw_js_retried=raw_retried,
        )
