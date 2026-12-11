from __future__ import annotations

import ssl
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from rtb_backend.config import Settings, get_settings

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _is_loopback(host: str) -> bool:
    h = (host or "").strip().lower()
    return h in {"localhost", "127.0.0.1", "::1"}


def sqlalchemy_url(database_url: str) -> str:
    url = database_url.strip()
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    return url


def build_connect_args(settings: Settings) -> dict[str, Any]:
    """TLS: verify-full for RDS hosts; verify-ca (CA trust, no hostname) for loopback tunnel."""
    parsed = urlparse(settings.database_url)
    host = parsed.hostname or ""
    ca = (settings.rds_ca_bundle or "").strip()
    args: dict[str, Any] = {}

    # Local test containers often run without TLS.
    if _is_loopback(host) and not ca:
        return args

    if not ca:
        raise RuntimeError(
            "RDS_CA_BUNDLE is required for TLS connections (path to AWS global-bundle.pem)",
        )
    ca_path = Path(ca)
    if not ca_path.is_file():
        raise RuntimeError(f"RDS_CA_BUNDLE file not found: {ca}")

    ctx = ssl.create_default_context(cafile=str(ca_path))
    ctx.verify_mode = ssl.CERT_REQUIRED
    if _is_loopback(host):
        # SSM tunnel: cert is for RDS hostname, presented on 127.0.0.1
        ctx.check_hostname = False
    else:
        ctx.check_hostname = True
    args["sslmode"] = "verify-ca" if _is_loopback(host) else "verify-full"
    args["sslrootcert"] = str(ca_path)
    # Also pass SSLContext for psycopg3
    args["sslcontext"] = ctx
    return args


def assert_not_supabase_database_url(database_url: str) -> None:
    """Refuse startup when pointed at a Supabase project DB."""
    raw = (database_url or "").strip().lower()
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if "supabase.co" in host or "supabase.com" in host or ".supabase." in host:
        raise RuntimeError(
            "Refusing to start: DATABASE_URL points at Supabase. "
            "Use local postgres:18 or AWS RDS only."
        )
    if "supabase" in raw and ("pooler" in raw or "db." in raw):
        raise RuntimeError(
            "Refusing to start: DATABASE_URL looks like a Supabase connection string."
        )


def init_engine(settings: Settings | None = None, *, min_pool_size: int | None = None) -> Engine:
    """``min_pool_size`` (W4): worker process raises the pool to cover its threads."""
    global _engine, _SessionLocal
    settings = settings or get_settings()
    if not settings.database_url.strip():
        raise RuntimeError("DATABASE_URL is required")
    assert_not_supabase_database_url(settings.database_url)
    url = sqlalchemy_url(settings.database_url)
    connect_args = build_connect_args(settings)
    # Avoid duplicate sslmode in URL conflicting with connect_args
    _engine = create_engine(
        url,
        pool_size=max(settings.pg_pool_size, min_pool_size or 0),
        max_overflow=settings.pg_max_overflow,
        pool_pre_ping=True,
        connect_args={k: v for k, v in connect_args.items() if k != "sslmode"},
    )
    _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        return init_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        init_engine()
    assert _SessionLocal is not None
    return _SessionLocal


def session_scope() -> Session:
    return get_session_factory()()
