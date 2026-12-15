from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import create_engine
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


def connect_args_for(database_url: str, rds_ca_bundle: str | None) -> dict[str, Any]:
    """libpq TLS options for psycopg 3 (passed to ``psycopg.connect`` via SQLAlchemy).

    Only real libpq keywords — psycopg/libpq reject anything else at connect time
    (e.g. asyncpg's ``sslcontext`` → ``invalid connection option "sslcontext"``).

    * remote host (RDS): ``sslmode=verify-full`` + ``sslrootcert=<RDS_CA_BUNDLE>`` (required)
    * loopback + bundle (SSM tunnel; cert names the RDS host, not 127.0.0.1):
      ``sslmode=verify-ca`` + ``sslrootcert``
    * loopback without bundle (local test container, no TLS): no options (unchanged)
    """
    host = urlparse((database_url or "").strip()).hostname or ""
    ca = (rds_ca_bundle or "").strip()

    # Local test containers often run without TLS.
    if _is_loopback(host) and not ca:
        return {}

    if not ca:
        raise RuntimeError(
            "RDS_CA_BUNDLE is required for TLS connections (path to AWS global-bundle.pem)",
        )
    ca_path = Path(ca)
    if not ca_path.is_file():
        raise RuntimeError(f"RDS_CA_BUNDLE file not found: {ca}")

    return {
        "sslmode": "verify-ca" if _is_loopback(host) else "verify-full",
        "sslrootcert": str(ca_path),
    }


def build_connect_args(settings: Settings) -> dict[str, Any]:
    """TLS connect args for the app engine (API, worker, CLI). See ``connect_args_for``."""
    return connect_args_for(settings.database_url, settings.rds_ca_bundle)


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
    # sslmode MUST be passed: without it libpq defaults to sslmode=prefer, which ignores
    # sslrootcert and does not verify the server. connect_args override any URL ?sslmode=.
    _engine = create_engine(
        url,
        pool_size=max(settings.pg_pool_size, min_pool_size or 0),
        max_overflow=settings.pg_max_overflow,
        pool_pre_ping=True,
        connect_args=build_connect_args(settings),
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
