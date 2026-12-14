"""pytest DB guard: never a non-_test DB, never the tunnel, never manage containers.

Pure unit tests — no database, no real docker calls.
"""

from __future__ import annotations

import os
import subprocess

import pytest

from tests import conftest as cf


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb",
        "postgresql://rtb_app:rtb@127.0.0.1:55432/postgres",
        "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb_test_copy",
        "postgresql://rtb_app:rtb@127.0.0.1:55432/",
    ],
)
def test_refuses_db_not_ending_in_test(url):
    with pytest.raises(RuntimeError, match="_test"):
        cf.assert_safe_test_database_url(url)


@pytest.mark.parametrize(
    "url,match",
    [
        ("postgresql://rtb_app:x@127.0.0.1:5433/rtb_test", "5433"),
        ("postgresql://rtb_app:x@localhost:5433/rtb_test", "5433"),
        ("postgresql://rtb_app:x@galaxy.example:5432/rtb_test", "localhost"),
        ("postgresql://rtb_app:x@10.0.0.5:55432/rtb_test", "localhost"),
    ],
)
def test_refuses_tunnel_and_remote(url, match):
    with pytest.raises(RuntimeError, match=match):
        cf.assert_safe_test_database_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb_test",
        "postgresql://rtb_app:rtb@localhost:55432/foo_test",
    ],
)
def test_accepts_local_test_db(url):
    cf.assert_safe_test_database_url(url)


def test_default_is_rtb_test_and_app_database_url_is_ignored():
    url = cf.resolve_test_database_url(
        {"DATABASE_URL": "postgresql://rtb_app:x@127.0.0.1:5433/rtb"}  # app/RDS URL
    )
    assert url == cf.DEFAULT_TEST_DATABASE_URL
    assert url.endswith("/rtb_test")


def test_test_database_url_override_is_guarded():
    with pytest.raises(RuntimeError, match="_test"):
        cf.resolve_test_database_url(
            {"TEST_DATABASE_URL": "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb"}
        )
    assert (
        cf.resolve_test_database_url(
            {"TEST_DATABASE_URL": "postgresql://rtb_app:rtb@127.0.0.1:55432/foo_test"}
        )
        == "postgresql://rtb_app:rtb@127.0.0.1:55432/foo_test"
    )


def test_database_url_pinned_to_test_db_at_import():
    assert os.environ["DATABASE_URL"] == cf.TEST_DATABASE_URL
    assert cf.TEST_DB_NAME.endswith("_test")


def test_unreachable_postgres_raises_and_never_touches_docker(monkeypatch):
    docker_calls: list[list[str]] = []
    real_run = subprocess.run

    def _fake_run(cmd, *a, **kw):
        if cmd and cmd[0] == "docker":
            docker_calls.append(list(cmd))
            raise AssertionError(f"docker must not be called: {cmd}")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(cf.subprocess, "run", _fake_run)
    monkeypatch.setattr(cf, "_ping", lambda _url: False)
    with pytest.raises(RuntimeError, match="not reachable.*docker start"):
        cf.ensure_postgres("postgresql://rtb_app:rtb@127.0.0.1:55432/rtb_test")
    assert docker_calls == []


def test_ensure_postgres_refuses_unsafe_url_before_connecting(monkeypatch):
    pings: list[str] = []
    monkeypatch.setattr(cf, "_ping", lambda u: pings.append(u) or True)
    with pytest.raises(RuntimeError, match="_test"):
        cf.ensure_postgres("postgresql://rtb_app:rtb@127.0.0.1:55432/rtb")
    assert pings == []


@pytest.mark.parametrize(
    "sub", ["rm", "run", "stop", "kill", "start", "restart", "create", "volume", "compose"]
)
def test_docker_helper_refuses_lifecycle_commands(monkeypatch, sub):
    def _boom(*_a, **_k):
        raise AssertionError("subprocess must not be reached")

    monkeypatch.setattr(cf.subprocess, "run", _boom)
    with pytest.raises(RuntimeError, match="never manage"):
        cf._docker([sub, cf.CONTAINER])


def test_ensure_postgres_never_connects_to_app_db(monkeypatch):
    pinged: list[str] = []
    monkeypatch.setattr(cf, "_ping", lambda u: pinged.append(u) or False)
    with pytest.raises(RuntimeError):
        cf.ensure_postgres("postgresql://rtb_app:rtb@127.0.0.1:55432/rtb_test")
    assert pinged == ["postgresql://rtb_app:rtb@127.0.0.1:55432/postgres"]
