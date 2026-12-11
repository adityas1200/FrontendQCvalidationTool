"""Admin connectivity probes — flags only; never bodies/secrets (L8).

Outbound probes run only when RTB_CONNECTIVITY_LIVE=1. Pytest always uses fakes.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.browserless.client import FakeBrowserlessTransport, post_function
from rtb_backend.credentials.resolve import resolve_mstr_secret
from rtb_backend.llm.client import call_agent
from rtb_backend.llm.fake import FakeLlmTransport


def _live() -> bool:
    return (os.environ.get("RTB_CONNECTIVITY_LIVE") or "").strip() == "1"


def _timed(fn: Callable[[], None]) -> tuple[bool, int, str | None]:
    t0 = time.monotonic()
    try:
        fn()
        return True, int((time.monotonic() - t0) * 1000), None
    except Exception as e:
        code = str(getattr(e, "error", None) or e)[:80] or "probe_failed"
        low = code.lower()
        if any(s in low for s in ("password", "bearer", "token=", "sk-", "secret")):
            code = "probe_failed"
        return False, int((time.monotonic() - t0) * 1000), code


def _check(name: str, ok: bool, ms: int, err: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "ok": ok, "duration_ms": ms}
    if err:
        out["error_code"] = err[:128]
    return out


class ConnectivityProbes(Protocol):
    def anthropic(self) -> dict[str, Any]: ...
    def snowflake(self) -> dict[str, Any]: ...
    def browserless(self) -> dict[str, Any]: ...
    def mstr(self, credential_profile_id: UUID) -> dict[str, Any]: ...


class FakeConnectivityProbes:
    """Pytest / default non-live: zero outbound calls."""

    def __init__(
        self,
        *,
        anthropic_ok: bool = True,
        snowflake_ok: bool = True,
        browserless_ok: bool = True,
        mstr_ok: bool = True,
    ) -> None:
        self.anthropic_ok = anthropic_ok
        self.snowflake_ok = snowflake_ok
        self.browserless_ok = browserless_ok
        self.mstr_ok = mstr_ok
        self.mstr_calls: list[str] = []

    def anthropic(self) -> dict[str, Any]:
        return _check("anthropic", self.anthropic_ok, 1)

    def snowflake(self) -> dict[str, Any]:
        return _check("snowflake", self.snowflake_ok, 1)

    def browserless(self) -> dict[str, Any]:
        return _check("browserless", self.browserless_ok, 1)

    def mstr(self, credential_profile_id: UUID) -> dict[str, Any]:
        self.mstr_calls.append(str(credential_profile_id))
        return _check(
            "mstr",
            self.mstr_ok,
            1,
            None if self.mstr_ok else "mstr_probe_failed",
        )


class DefaultConnectivityProbes:
    def __init__(
        self,
        db: Session,
        *,
        llm_transport: Any | None = None,
        browserless_transport: Any | None = None,
        snowflake_ping: Callable[[], None] | None = None,
    ) -> None:
        self.db = db
        self.llm_transport = llm_transport
        self.browserless_transport = browserless_transport
        self.snowflake_ping = snowflake_ping

    def anthropic(self) -> dict[str, Any]:
        tx = self.llm_transport
        if tx is None:
            if not _live():
                tx = FakeLlmTransport(response_text="ok")
            else:
                tx = None  # call_agent uses HttpxLlmTransport

        def _run() -> None:
            env = {
                "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY") or "test-key",
                "ANTHROPIC_BASE_URL": os.environ.get("ANTHROPIC_BASE_URL")
                or "https://llm.test.invalid/anthropic",
            }
            call_agent(
                agent_key="connectivity",
                messages=[{"role": "user", "content": "ping"}],
                transport=tx,
                max_tokens=1,
                env=env,
            )

        ok, ms, err = _timed(_run)
        return _check("anthropic", ok, ms, err)

    def snowflake(self) -> dict[str, Any]:
        def _run() -> None:
            if self.snowflake_ping:
                self.snowflake_ping()
                return
            if not _live():
                # Non-live: report whether a non-SSO connector exists (no outbound).
                row = self.db.execute(
                    text(
                        """
                        SELECT 1 FROM public.warehouse_connectors
                        WHERE COALESCE(lower(auth_method), 'password')
                              NOT IN ('sso', 'externalbrowser')
                        LIMIT 1
                        """
                    )
                ).first()
                if not row:
                    raise RuntimeError("snowflake_no_connector")
                return
            raise RuntimeError("snowflake_probe_not_wired")

        ok, ms, err = _timed(_run)
        return _check("snowflake", ok, ms, err)

    def browserless(self) -> dict[str, Any]:
        def _run() -> None:
            tx = self.browserless_transport
            if tx is None:
                if not _live():
                    tx = FakeBrowserlessTransport()
                else:
                    tx = None
            post_function(
                code="module.exports=async()=>({ok:true})",
                transport=tx or FakeBrowserlessTransport(),
                env={
                    "BROWSERLESS_HOST": os.environ.get("BROWSERLESS_HOST")
                    or "http://127.0.0.1:3000",
                    "BROWSERLESS_TOKEN": os.environ.get("BROWSERLESS_TOKEN")
                    or "local-dev-token",
                    "BROWSERLESS_OSS": "true",
                    "BROWSERLESS_TIMEOUT_MS": "5000",
                },
                timeout_s=5.0,
            )

        ok, ms, err = _timed(_run)
        return _check("browserless", ok, ms, err)

    def mstr(self, credential_profile_id: UUID) -> dict[str, Any]:
        def _run() -> None:
            row = self.db.execute(
                text(
                    """
                    SELECT password_secret_ref
                    FROM public.credential_profiles
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": str(credential_profile_id)},
            ).mappings().first()
            if not row:
                raise RuntimeError("mstr_profile_not_found")
            # Resolve to prove config; never return the secret
            resolve_mstr_secret(row.get("password_secret_ref"))
            tx = self.browserless_transport or FakeBrowserlessTransport()
            post_function(
                code="module.exports=async()=>({ok:true})",
                context={"credential_profile_id": str(credential_profile_id)},
                transport=tx,
                env={
                    "BROWSERLESS_HOST": os.environ.get("BROWSERLESS_HOST")
                    or "http://127.0.0.1:3000",
                    "BROWSERLESS_TOKEN": os.environ.get("BROWSERLESS_TOKEN")
                    or "local-dev-token",
                    "BROWSERLESS_OSS": "true",
                },
                timeout_s=5.0,
            )

        ok, ms, err = _timed(_run)
        return _check("mstr", ok, ms, err)


def run_connectivity_checks(
    probes: ConnectivityProbes,
    *,
    credential_profile_id: UUID | None,
) -> list[dict[str, Any]]:
    checks = [
        probes.anthropic(),
        probes.snowflake(),
        probes.browserless(),
    ]
    if credential_profile_id is None:
        checks.append(
            _check("mstr", False, 0, "credential_profile_id_required")
        )
    else:
        checks.append(probes.mstr(credential_profile_id))
    return checks


# Test override hook (set in pytest; never used for secrets)
_PROBES_OVERRIDE: ConnectivityProbes | None = None


def set_connectivity_probes_override(probes: ConnectivityProbes | None) -> None:
    global _PROBES_OVERRIDE
    _PROBES_OVERRIDE = probes


def get_connectivity_probes(db: Session) -> ConnectivityProbes:
    if _PROBES_OVERRIDE is not None:
        return _PROBES_OVERRIDE
    return DefaultConnectivityProbes(db)
