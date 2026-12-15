"""DB TLS connect args for psycopg 3 (fakes only — no network, no RDS).

Regression for the ECS startup failure:
    psycopg.ProgrammingError: invalid connection option "sslcontext"
Earlier tests never reached the TLS branch (every test DB is loopback with
RDS_CA_BUNDLE="" → no connect args), so the invalid option was never handed to psycopg.
"""

from __future__ import annotations

import ssl
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from sqlalchemy import create_engine, event

from rtb_backend import db as dbmod
from rtb_backend.config import Settings

REMOTE_URL = "postgresql://rtb_app:fake-password@galaxy-fake.abc123.us-east-1.rds.amazonaws.com:5432/rtb"
TUNNEL_URL = "postgresql://rtb_app:fake-password@127.0.0.1:5433/rtb"
LOCAL_URL = "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb_test"


@pytest.fixture
def ca_bundle(tmp_path: Path) -> Path:
    # Content is irrelevant for building args; libpq only reads it at TLS handshake.
    p = tmp_path / "rds-global-bundle.pem"
    p.write_text("-----BEGIN CERTIFICATE-----\nZmFrZQ==\n-----END CERTIFICATE-----\n")
    return p


def _settings(url: str, ca: str) -> Settings:
    return Settings(database_url=url, rds_ca_bundle=ca)


def test_remote_with_bundle_uses_libpq_options_only(ca_bundle: Path):
    args = dbmod.build_connect_args(_settings(REMOTE_URL, str(ca_bundle)))
    assert args == {"sslmode": "verify-full", "sslrootcert": str(ca_bundle)}
    assert "sslcontext" not in args


def test_remote_without_bundle_is_a_clear_error():
    with pytest.raises(RuntimeError, match="RDS_CA_BUNDLE is required"):
        dbmod.build_connect_args(_settings(REMOTE_URL, ""))


def test_remote_with_missing_bundle_file_is_a_clear_error(tmp_path: Path):
    with pytest.raises(RuntimeError, match="RDS_CA_BUNDLE file not found"):
        dbmod.build_connect_args(_settings(REMOTE_URL, str(tmp_path / "missing.pem")))


@pytest.mark.parametrize("url", [LOCAL_URL, "postgresql://u:p@localhost:55432/rtb_test"])
def test_loopback_without_bundle_unchanged(url: str):
    assert dbmod.build_connect_args(_settings(url, "")) == {}


def test_loopback_tunnel_with_bundle_verify_ca(ca_bundle: Path):
    # SSM tunnel: RDS cert presented on 127.0.0.1 → CA check without hostname check (unchanged).
    args = dbmod.build_connect_args(_settings(TUNNEL_URL, str(ca_bundle)))
    assert args == {"sslmode": "verify-ca", "sslrootcert": str(ca_bundle)}


@pytest.mark.parametrize("url", [REMOTE_URL, TUNNEL_URL])
def test_connect_args_are_valid_libpq_options(url: str, ca_bundle: Path):
    """psycopg validates option names in make_conninfo — an invalid name fails here."""
    args = dbmod.build_connect_args(_settings(url, str(ca_bundle)))
    parsed = conninfo_to_dict(make_conninfo(url, **args))
    assert parsed["sslmode"] == args["sslmode"]
    assert parsed["sslrootcert"] == str(ca_bundle)


def test_make_conninfo_rejects_sslcontext():
    """Negative control: proves the check above would have caught the old bug."""
    with pytest.raises(psycopg.ProgrammingError, match='invalid connection option "sslcontext"'):
        make_conninfo(REMOTE_URL, sslcontext=ssl.create_default_context())


def test_init_engine_passes_sslmode_and_rootcert_to_psycopg(ca_bundle: Path, monkeypatch):
    """Full SQLAlchemy → psycopg path without network: capture what would be passed to
    psycopg.connect and validate it with make_conninfo. sslmode must NOT be dropped
    (libpq would fall back to sslmode=prefer, which does not verify the server)."""
    created: dict = {}
    real_create_engine = create_engine

    def capture_engine(*a, **kw):
        eng = real_create_engine(*a, **kw)
        created["engine"] = eng
        return eng

    monkeypatch.setattr(dbmod, "create_engine", capture_engine)
    monkeypatch.setattr(dbmod, "_engine", None)
    monkeypatch.setattr(dbmod, "_SessionLocal", None)

    class _Stop(Exception):
        pass

    seen: dict = {}
    dbmod.init_engine(_settings(REMOTE_URL, str(ca_bundle)))
    eng = created["engine"]

    @event.listens_for(eng, "do_connect")
    def _capture(dialect, conn_rec, cargs, cparams):
        seen["cargs"], seen["cparams"] = list(cargs), dict(cparams)
        raise _Stop()

    try:
        with pytest.raises(Exception) as ei:
            eng.connect()
        assert isinstance(ei.value, _Stop) or isinstance(getattr(ei.value, "orig", None), _Stop) \
            or "_Stop" in repr(ei.value)
    finally:
        eng.dispose()
        monkeypatch.setattr(dbmod, "_engine", None)
        monkeypatch.setattr(dbmod, "_SessionLocal", None)

    cparams = seen["cparams"]
    assert cparams["sslmode"] == "verify-full"
    assert cparams["sslrootcert"] == str(ca_bundle)
    assert "sslcontext" not in cparams
    # psycopg.connect() takes these as its own keywords and passes every other kwarg to
    # make_conninfo (libpq). The libpq part must be a valid conninfo.
    psycopg_own = {"autocommit", "prepare_threshold", "context", "row_factory", "cursor_factory"}
    libpq_params = {k: v for k, v in cparams.items() if k not in psycopg_own}
    conninfo = seen["cargs"][0] if seen["cargs"] else ""
    parsed = conninfo_to_dict(make_conninfo(conninfo, **libpq_params))
    assert parsed["host"] == "galaxy-fake.abc123.us-east-1.rds.amazonaws.com"
    assert parsed["sslmode"] == "verify-full"


def test_connect_args_override_url_sslmode(ca_bundle: Path):
    """A ?sslmode=require in DATABASE_URL must not weaken verification."""
    url = REMOTE_URL + "?sslmode=require"
    args = dbmod.connect_args_for(url, str(ca_bundle))
    parsed = conninfo_to_dict(make_conninfo(url, **args))
    assert parsed["sslmode"] == "verify-full"


def test_supabase_guard_still_refuses():
    with pytest.raises(RuntimeError, match="Supabase"):
        dbmod.init_engine(
            _settings("postgresql://postgres:x@db.abcdef.supabase.co:5432/postgres", "")
        )
