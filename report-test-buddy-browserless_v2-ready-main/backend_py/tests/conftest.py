from __future__ import annotations

import os
import subprocess
import threading
import warnings
import sys
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_PY = Path(__file__).resolve().parents[1]
DB_RDS = REPO_ROOT / "db" / "rds"

# Demo/app DB stays `rtb`. Tests always use a sibling DB on the same container.
TEST_DB_NAME = "rtb_test"
DEFAULT_ADMIN_URL = "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb"
CONTAINER = "rtb-pg18-auth-test"


def assert_safe_test_database_url(url: str, *, require_test_db: bool = False) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    port = parsed.port or 5432
    db = (parsed.path or "/").lstrip("/") or "postgres"
    if host not in {"localhost", "127.0.0.1"}:
        raise RuntimeError(
            f"Refusing tests: DATABASE_URL host must be localhost/127.0.0.1, got {host!r}"
        )
    if port == 5433:
        raise RuntimeError(
            "Refusing tests: port 5433 is the staging RDS SSM tunnel — use a local Postgres port"
        )
    if require_test_db and db != TEST_DB_NAME:
        raise RuntimeError(
            f"Refusing tests/truncation: database name must be {TEST_DB_NAME!r}, got {db!r}"
        )


def _with_db_name(url: str, db_name: str) -> str:
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path=f"/{db_name}"))


def _docker(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def ensure_postgres() -> str:
    """Ensure local container is up; return URL for the isolated test database."""
    admin_url = (os.environ.get("DATABASE_URL") or DEFAULT_ADMIN_URL).strip()
    # Allow pointing at either /rtb or /rtb_test; we always normalize to rtb_test.
    assert_safe_test_database_url(admin_url)
    admin_url = _with_db_name(admin_url, "rtb")
    test_url = _with_db_name(admin_url, TEST_DB_NAME)
    parsed = urlparse(admin_url)
    port = str(parsed.port or 5432)

    def _ping(url: str) -> bool:
        try:
            eng = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
            eng.dispose()
            return True
        except Exception:
            return False

    if not _ping(admin_url):
        _docker(["rm", "-f", CONTAINER])
        run = _docker(
            [
                "run",
                "-d",
                "--name",
                CONTAINER,
                "-e",
                "POSTGRES_USER=rtb_app",
                "-e",
                "POSTGRES_PASSWORD=rtb",
                "-e",
                "POSTGRES_DB=rtb",
                "-p",
                f"{port}:5432",
                "public.ecr.aws/docker/library/postgres:18",
            ]
        )
        if run.returncode != 0:
            raise RuntimeError(f"Failed to start postgres:18: {run.stderr}")
        for _ in range(60):
            time.sleep(1)
            if _ping(admin_url):
                break
        else:
            raise RuntimeError("Postgres container did not become ready")

    # Create isolated test DB (never truncate demo `rtb`).
    eng = create_engine(
        admin_url.replace("postgresql://", "postgresql+psycopg://", 1),
        isolation_level="AUTOCOMMIT",
    )
    with eng.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"),
            {"n": TEST_DB_NAME},
        ).first()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{TEST_DB_NAME}" OWNER rtb_app'))
    eng.dispose()

    assert_safe_test_database_url(test_url, require_test_db=True)
    return test_url


def _psql_file(sql_path: Path, db_name: str = TEST_DB_NAME) -> None:
    """Load SQL via psql inside the test container (avoids psycopg % placeholder issues)."""
    copy = _docker(["cp", str(sql_path), f"{CONTAINER}:/tmp/schema.sql"])
    if copy.returncode != 0:
        raise RuntimeError(f"docker cp failed: {copy.stderr}")
    run = _docker(
        [
            "exec",
            "-i",
            CONTAINER,
            "psql",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "rtb_app",
            "-d",
            db_name,
            "-f",
            "/tmp/schema.sql",
        ]
    )
    if run.returncode != 0:
        raise RuntimeError(f"psql {sql_path.name} failed: {run.stderr}\n{run.stdout}")


def load_baseline_schema(url: str) -> None:
    assert_safe_test_database_url(url, require_test_db=True)
    reset = _docker(
        [
            "exec",
            "-i",
            CONTAINER,
            "psql",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "rtb_app",
            "-d",
            TEST_DB_NAME,
            "-c",
            "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public; "
            "GRANT ALL ON SCHEMA public TO rtb_app; GRANT ALL ON SCHEMA public TO public;",
        ]
    )
    if reset.returncode != 0:
        raise RuntimeError(
            f"schema reset failed: rc={reset.returncode} "
            f"stderr={reset.stderr!r} stdout={reset.stdout[-2000:]!r}"
        )

    for name in (
        "00_extensions.sql",
        "01_public_users.sql",
        "02_schema_from_live.sql",
        "05_post_load_constraints.sql",
    ):
        _psql_file(DB_RDS / name, TEST_DB_NAME)

    env = os.environ.copy()
    env["DATABASE_URL"] = url
    py = sys.executable
    stamp = subprocess.run(
        [py, "-m", "alembic", "stamp", "0000_baseline"],
        cwd=str(BACKEND_PY),
        env=env,
        capture_output=True,
        text=True,
    )
    if stamp.returncode != 0:
        up0 = subprocess.run(
            [py, "-m", "alembic", "upgrade", "0000_baseline"],
            cwd=str(BACKEND_PY),
            env=env,
            capture_output=True,
            text=True,
        )
        if up0.returncode != 0:
            raise RuntimeError(f"alembic baseline failed: {stamp.stderr}\n{up0.stderr}")
    up = subprocess.run(
        [py, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_PY),
        env=env,
        capture_output=True,
        text=True,
    )
    if up.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed: {up.stderr}\n{up.stdout}")


# H2: keep worker shutdown / slot polling short under test (prod defaults unchanged).
os.environ.setdefault("WORKER_SHUTDOWN_GRACE_S", "5")
os.environ.setdefault("GENERATE_SCRIPT_SLOT_POLL_S", "0.05")


@pytest.fixture(scope="session")
def database_url() -> str:
    url = ensure_postgres()
    assert_safe_test_database_url(url, require_test_db=True)
    load_baseline_schema(url)
    return url


@pytest.fixture(scope="session")
def app_client(database_url: str):
    os.environ["DATABASE_URL"] = database_url
    os.environ["COOKIE_SECURE"] = "false"
    os.environ["RDS_CA_BUNDLE"] = ""  # local container: no TLS
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine
    from rtb_backend.main import create_app

    get_settings.cache_clear()
    init_engine(get_settings())
    app = create_app()
    with TestClient(app) as client:
        yield client


_LEAK_THREAD_PREFIXES = ("rtb-hb-", "rtb-worker-", "rtb-scheduler", "pw-cancel-")


def _leaked_sessions(conn) -> list:
    return conn.execute(
        text(
            """
            SELECT pid, left(query, 120) AS q
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND pid <> pg_backend_pid()
              AND state LIKE 'idle in transaction%'
            """
        )
    ).mappings().all()


def _assert_no_leaks(sa_url: str, nodeid: str) -> None:
    """F3: fail the test that leaked an open transaction or a worker thread.

    Short grace (≤2s) so a heartbeat mid-commit or a thread finishing join is not
    misreported. Leaked sessions are terminated so the NEXT test is not blocked.
    """
    deadline = time.monotonic() + 2.0
    eng = create_engine(sa_url, isolation_level="AUTOCOMMIT")
    try:
        while True:
            with eng.connect() as conn:
                leaked = _leaked_sessions(conn)
                threads = [
                    t.name
                    for t in threading.enumerate()
                    if t.is_alive() and t.name.startswith(_LEAK_THREAD_PREFIXES)
                ]
                if not leaked and not threads:
                    return
                if time.monotonic() >= deadline:
                    for row in leaked:
                        conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": row["pid"]})
                    break
            time.sleep(0.1)
    finally:
        eng.dispose()
    parts = []
    if leaked:
        parts.append(
            "open transaction(s): "
            + "; ".join(f"pid={r['pid']} last_query={r['q']!r}" for r in leaked)
        )
    if threads:
        parts.append(f"live worker thread(s): {threads}")
    pytest.fail(f"{nodeid} leaked " + " | ".join(parts), pytrace=False)


@pytest.fixture(autouse=True)
def clean_auth_tables(database_url: str, app_client, request):
    # Hard guard: never truncate demo DB `rtb`.
    assert_safe_test_database_url(database_url, require_test_db=True)

    from rtb_backend.auth.routes_auth import _change_password_limiter, _login_limiter
    from rtb_backend.admin.routes import clear_connectivity_limiter
    from rtb_backend.admin.connectivity import set_connectivity_probes_override
    from rtb_backend.llm.fake import set_llm_transport_override
    from rtb_backend.jobs.scenarios_gen import clear_scenarios_gen_limiter
    from rtb_backend.jobs.generate_script import clear_generate_script_limiter
    from rtb_backend.jobs.playwright_runtime import set_playwright_runner_override
    from rtb_backend.jobs.warehouse_sql import (
        clear_warehouse_sql_limiter,
        set_snowflake_sql_override,
    )
    from rtb_backend.artifacts.store import set_artifact_store_override
    from rtb_backend.warehouse.probe import (
        clear_warehouse_test_limiter,
        set_snowflake_probe_override,
    )
    from rtb_backend.script_chat.limits import clear_script_chat_limiters
    from rtb_backend.script_chat.stream_fake import clear_script_chat_stream_override
    from rtb_backend.script_chat.anthropic_stream import clear_stream_llm_transport

    _login_limiter.clear()
    _change_password_limiter.clear()
    clear_connectivity_limiter()
    clear_scenarios_gen_limiter()
    clear_generate_script_limiter()
    clear_warehouse_sql_limiter()
    clear_warehouse_test_limiter()
    clear_script_chat_limiters()
    clear_script_chat_stream_override()
    clear_stream_llm_transport()
    set_connectivity_probes_override(None)
    set_llm_transport_override(None)
    set_snowflake_probe_override(None)
    set_snowflake_sql_override(None)
    set_playwright_runner_override(None)
    set_artifact_store_override(None)
    app_client.cookies.clear()

    sa_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa_url, isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        # H1/H2: a session leaked "idle in transaction" by an earlier test (worker
        # thread, heartbeat, un-joined helper) holds AccessShare locks, and TRUNCATE
        # then waits forever — that was the ~1h full-run hang. Reap them loudly and
        # bound the lock wait so any remaining blocker fails this test instead.
        leaked = conn.execute(
            text(
                """
                SELECT pid, left(query, 120) AS q
                FROM pg_stat_activity
                WHERE datname = current_database()
                  AND pid <> pg_backend_pid()
                  AND state LIKE 'idle in transaction%'
                """
            )
        ).mappings().all()
        for row in leaked:
            warnings.warn(
                f"reaping leaked idle-in-transaction session pid={row['pid']} last_query={row['q']!r}"
            )
            conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": row["pid"]})
        conn.execute(text("SET lock_timeout = '15s'"))
        conn.execute(text("DROP TABLE IF EXISTS public._poc_sql_template_hold"))
        conn.execute(
            text(
                "TRUNCATE public.admin_audit_log, public.sessions, public.user_roles, public.users, "
                "public.operator_notes, public.note_memory, "
                "public.worker_jobs, "
                "public.test_results, public.runs, public.schedules, "
                "public.scenario_versions, public.script_versions, "
                "public.scenario_filter_matrix, public.prerun_scripts, "
                "public.scripts, public.scenarios, public.sql_templates, "
                "public.reports, public.workstreams, "
                "public.agent_model_config, public.llm_providers, public.browser_runtime, "
                "public.api_tokens, "
                "public.credential_login_locks, "
                "public.credential_profiles, public.warehouse_connectors CASCADE"
            )
        )
    eng.dispose()
    yield
    _assert_no_leaks(sa_url, request.node.nodeid)


def csrf_headers() -> dict[str, str]:
    return {"X-RTB-Request": "1"}
