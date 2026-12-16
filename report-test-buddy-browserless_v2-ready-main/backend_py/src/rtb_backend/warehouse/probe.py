"""Settings warehouse connectivity probe — sync, 60s hard timeout, fakes in pytest."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from typing import Any, Callable, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.rate_limit import SlidingWindowRateLimiter
from rtb_backend.errors import ApiError
from rtb_backend.warehouse.host import resolve_allowed_snowflake_host
from rtb_backend.warehouse.secrets import resolve_secret_for_warehouse_test

_log = logging.getLogger("rtb.warehouse.probe")

# 60s: via the corporate proxy a Snowflake connect takes ~20-30s (slow TLS per
# request + OCSP fetch timeouts). 20s produced false "timed out" results.
PROBE_TIMEOUT_S = 60.0
_test_limiter = SlidingWindowRateLimiter(10, 60)

# Pytest injects a fake — never dial Snowflake in tests.
_PROBE_OVERRIDE: Callable[..., dict[str, Any]] | None = None

HINTS: dict[str, list[str]] = {
    "sso_not_supported_on_server": [
        "SSO (external browser) cannot run on the API server.",
        "Use Key pair (paste PEM) or Password / Programmatic Access Token.",
    ],
    "key_path_not_supported_on_server": [
        "Private key file paths are not supported on the server.",
        "Paste the PEM (and passphrase if encrypted) instead.",
    ],
    "invalid_host": [
        "Host must be derived from the Snowflake account or end in .snowflakecomputing.com.",
    ],
    "incomplete_config": [
        "Account, warehouse, role, and credentials for the selected auth mode are required.",
    ],
    "auth_failed": [
        "Snowflake rejected the credentials. Confirm username and auth material.",
    ],
    "ip_not_allowed": [
        "Snowflake blocked this client's IP (network policy / allowlist).",
        "Ask a Snowflake admin to allow the ECS/NAT egress IP(s) for this environment.",
        "This is not a bad password — the account was reached but the source IP was denied.",
    ],
    "network_failed": [
        "Could not reach Snowflake. Check network, proxy, and account host.",
        "Confirm Account resolves (or set Host to the full *.snowflakecomputing.com / privatelink hostname).",
        "Corporate DNS NXDOMAIN usually means the account locator is wrong or privatelink-only.",
    ],
    "timeout": [
        "Connection test timed out. Retry or check warehouse/role availability.",
    ],
    "secret_unavailable": [
        "Configured warehouse secret is unavailable on this server.",
    ],
}


def classify_snowflake_error(exc: BaseException) -> str:
    """Map driver/OS errors to safe codes — never return exception text (may leak secrets)."""
    name = type(exc).__name__.lower()
    # Driver messages can include account/user; only match coarse tokens.
    msg = str(exc or "").lower()
    # Truncate before scanning so huge PEMs never linger in locals via str(exc).
    msg = msg[:400]
    if "timed out" in msg or "timeout" in name or "timeout" in msg:
        return "timeout"
    # Snowflake uses 250001 for several failures — check IP allowlist before auth.
    # Typical text: "IP […] is not allowed to access Snowflake".
    if (
        "is not allowed to access snowflake" in msg
        or "network policy" in msg
        or ("not allowed" in msg and "ip" in msg)
    ):
        return "ip_not_allowed"
    auth_tokens = (
        "390100",
        "390144",
        "jwt",
        "incorrect username",
        "invalid credentials",
        "login failed",
        "private key",
        "private_key",
        "password was specified",
        "authentication failed",
        "unauthorized",
    )
    # 250001 alone is ambiguous (auth, IP policy, connect). Prefer specific phrases.
    if any(t in msg for t in auth_tokens):
        return "auth_failed"
    if "250001" in msg and (
        "password" in msg or "username" in msg or "credential" in msg or "jwt" in msg
    ):
        return "auth_failed"
    net_tokens = (
        "name or service not known",
        "nodename nor servname",
        "getaddrinfo",
        "nxdomain",
        "name resolution",
        "failed to resolve",
        "connection refused",
        "connection reset",
        "network is unreachable",
        "no route to host",
        "could not connect to snowflake",
        "ssl",
        "certificate",
        "proxy",
        "unreachable",
        "errno 110",
        "errno 111",
        "errno -2",
        "errno -3",
    )
    if any(t in msg for t in net_tokens) or any(
        t in name for t in ("gaierror", "socket", "connection", "ssl", "proxy", "http")
    ):
        return "network_failed"
    # Bare 250001 with no clearer signal → treat as connectivity (includes many IP/policy cases).
    if "250001" in msg:
        return "network_failed"
    return "network_failed"


class SnowflakeProbe(Protocol):
    def __call__(self, *, params: dict[str, Any], auth_mode: str) -> dict[str, Any]: ...


def set_snowflake_probe_override(fn: Callable[..., dict[str, Any]] | None) -> None:
    global _PROBE_OVERRIDE
    _PROBE_OVERRIDE = fn


def clear_warehouse_test_limiter() -> None:
    _test_limiter.clear()


def allow_warehouse_test(actor_key: str) -> bool:
    return _test_limiter.allow(actor_key)


def soft(
    *,
    ok: bool,
    auth_mode: str | None = None,
    error: str | None = None,
    version: Any = None,
    message: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": ok}
    if auth_mode is not None:
        out["auth_mode"] = auth_mode
    if ok:
        if version is not None:
            out["version"] = version
        out["message"] = message or "Snowflake connection successful"
    else:
        out["error"] = error or "auth_failed"
        hints = HINTS.get(out["error"])
        if hints:
            out["hints"] = list(hints)
    return out


def _resolve_auth_mode(connector: dict[str, Any]) -> str:
    if (connector.get("token_secret_ref") or "").strip():
        return "token"
    extra = connector.get("extra") if isinstance(connector.get("extra"), dict) else {}
    auth = str(extra.get("authenticator") or connector.get("auth_method") or "password")
    a = auth.strip().lower()
    method = str(connector.get("auth_method") or "").strip().lower()
    if method == "keypair" or a in ("snowflake_jwt", "keypair", "key_pair"):
        return "keypair"
    if method == "sso" or a in ("sso", "externalbrowser") or a.startswith("http"):
        return "sso"
    if method == "token" or a == "token":
        return "token"
    return "password"


def _load_saved_connector(db: Session, connector_id: UUID | str) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, name, kind, host, account, database, schema, warehouse, role,
                   auth_method, username, password_secret_ref, token_secret_ref, extra
            FROM public.warehouse_connectors
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(connector_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    d = dict(row)
    if d.get("extra") and not isinstance(d["extra"], dict):
        import json

        try:
            d["extra"] = json.loads(d["extra"]) if isinstance(d["extra"], str) else {}
        except Exception:
            d["extra"] = {}
    return d


def _build_connect_params(
    connector: dict[str, Any],
    *,
    auth_mode: str,
) -> dict[str, Any] | dict[str, Any]:
    """Return connect params, or a soft-fail dict with ok=False."""
    try:
        account_id, _hostname = resolve_allowed_snowflake_host(
            account=connector.get("account"),
            host=connector.get("host"),
        )
    except ApiError as e:
        if e.error == "invalid_host":
            return soft(ok=False, auth_mode=auth_mode, error="invalid_host")
        raise

    warehouse = (connector.get("warehouse") or "").strip()
    role = (connector.get("role") or "").strip()
    user = (connector.get("username") or "").strip()
    if not warehouse or not role:
        return soft(ok=False, auth_mode=auth_mode, error="incomplete_config")

    extra = connector.get("extra") if isinstance(connector.get("extra"), dict) else {}

    if auth_mode == "sso":
        return soft(ok=False, auth_mode=auth_mode, error="sso_not_supported_on_server")

    if auth_mode == "keypair":
        key_path = (
            extra.get("private_key_path")
            if isinstance(extra.get("private_key_path"), str)
            else connector.get("private_key_path")
        )
        if isinstance(key_path, str) and key_path.strip():
            return soft(
                ok=False, auth_mode=auth_mode, error="key_path_not_supported_on_server"
            )
        pem = extra.get("private_key_pem") or connector.get("private_key_pem")
        if not isinstance(pem, str) or not pem.strip():
            return soft(ok=False, auth_mode=auth_mode, error="incomplete_config")
        if not user:
            return soft(ok=False, auth_mode=auth_mode, error="incomplete_config")
        passphrase = extra.get("private_key_passphrase") or connector.get(
            "private_key_passphrase"
        )
        params: dict[str, Any] = {
            "account": account_id,
            "user": user,
            "warehouse": warehouse,
            "role": role,
            "authenticator": "SNOWFLAKE_JWT",
            "private_key_pem": pem.strip() + ("\n" if not pem.endswith("\n") else ""),
        }
        if isinstance(passphrase, str) and passphrase.strip():
            params["private_key_passphrase"] = passphrase.strip()
        _add_db_schema(params, connector)
        return {"_params": params, "_auth_mode": auth_mode}

    if auth_mode == "token":
        try:
            token = resolve_secret_for_warehouse_test(
                connector.get("token_secret_ref"), "token"
            )
        except RuntimeError:
            return soft(ok=False, auth_mode=auth_mode, error="secret_unavailable")
        if not token:
            return soft(ok=False, auth_mode=auth_mode, error="incomplete_config")
        params = {
            "account": account_id,
            "warehouse": warehouse,
            "role": role,
            "authenticator": "oauth",
            "token": token,
        }
        if user:
            params["user"] = user
        _add_db_schema(params, connector)
        return {"_params": params, "_auth_mode": auth_mode}

    # password
    if not user:
        return soft(ok=False, auth_mode=auth_mode, error="incomplete_config")
    try:
        password = resolve_secret_for_warehouse_test(
            connector.get("password_secret_ref"), "password"
        )
    except RuntimeError:
        return soft(ok=False, auth_mode=auth_mode, error="secret_unavailable")
    if not password:
        return soft(ok=False, auth_mode=auth_mode, error="incomplete_config")
    params = {
        "account": account_id,
        "user": user,
        "password": password,
        "warehouse": warehouse,
        "role": role,
    }
    _add_db_schema(params, connector)
    return {"_params": params, "_auth_mode": auth_mode}


def _add_db_schema(params: dict[str, Any], connector: dict[str, Any]) -> None:
    database = (connector.get("database") or "").strip()
    schema = (connector.get("schema") or "").strip()
    if database:
        params["database"] = database
    if schema:
        params["schema"] = schema


def _real_snowflake_probe(*, params: dict[str, Any], auth_mode: str) -> dict[str, Any]:
    """Live probe via snowflake-connector-python. Never enable insecure SSL."""
    import os
    import tempfile

    # Key-pair: write PEM to a temp file (never log PEM). Prefer file path API.
    temp_path: str | None = None
    connect_kwargs = dict(params)
    pem = connect_kwargs.pop("private_key_pem", None)
    passphrase = connect_kwargs.pop("private_key_passphrase", None)
    try:
        if pem:
            fd, temp_path = tempfile.mkstemp(suffix=".p8", prefix="rtb_sf_")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(pem)
            connect_kwargs["private_key_file"] = temp_path
            if passphrase:
                connect_kwargs["private_key_file_pwd"] = passphrase

        import snowflake.connector

        conn = None
        cur = None
        try:
            conn = snowflake.connector.connect(**connect_kwargs)
            cur = conn.cursor()
            cur.execute("SELECT CURRENT_VERSION()")
            row = cur.fetchone()
            version = row[0] if row else None
            return soft(
                ok=True,
                auth_mode=auth_mode,
                version=version,
                message="Snowflake connection successful",
            )
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    except Exception as exc:
        # Map to safe codes — never return/log driver text (may include account/user).
        code = classify_snowflake_error(exc)
        _log.info("warehouse_probe_failed auth_mode=%s error=%s", auth_mode, code)
        return soft(ok=False, auth_mode=auth_mode, error=code)
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def _execute_probe(params: dict[str, Any], auth_mode: str) -> dict[str, Any]:
    if _PROBE_OVERRIDE is not None:
        return _PROBE_OVERRIDE(params=params, auth_mode=auth_mode)
    return _real_snowflake_probe(params=params, auth_mode=auth_mode)


def run_warehouse_test(
    db: Session,
    *,
    body: dict[str, Any],
    actor_user_id: UUID | str,
) -> dict[str, Any]:
    """Run probe; always returns soft-fail JSON shape (caller wraps HTTP 200)."""
    connector_id = body.get("connector_id")
    raw_connector = body.get("connector")

    if connector_id:
        connector = _load_saved_connector(db, connector_id)
        audit_target = str(connector_id)
    elif isinstance(raw_connector, dict):
        connector = dict(raw_connector)
        # Flatten extra authenticator if present
        extra = connector.get("extra")
        if isinstance(extra, dict) and "authenticator" in extra and "auth_method" not in connector:
            pass
        audit_target = "unsaved"
    else:
        raise ApiError(400, "invalid_input")

    auth_mode = _resolve_auth_mode(connector)
    built = _build_connect_params(connector, auth_mode=auth_mode)
    if built.get("ok") is False:
        return built

    params = built["_params"]
    auth_mode = built["_auth_mode"]

    def _call() -> dict[str, Any]:
        return _execute_probe(params, auth_mode)

    # wait=False on shutdown so a timed-out probe cannot block the HTTP worker
    # until the stranded Snowflake connect finishes (S0).
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        fut = pool.submit(_call)
        try:
            result = fut.result(timeout=PROBE_TIMEOUT_S)
        except FuturesTimeout:
            result = soft(ok=False, auth_mode=auth_mode, error="timeout")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    # Never leave secrets in locals longer than needed — drop refs
    params.clear()
    return result
