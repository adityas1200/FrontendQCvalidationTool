"""§7 #10a — wrap creds, auth-session seal, KPI parity, claim concurrency."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from rtb_backend.browserless.auth_session import (
    AuthSessionKeyMissing,
    LoginLockTimeout,
    clear_auth_session_cache,
    decrypt_storage_state,
    encrypt_storage_state,
    load_storage_state,
    save_storage_state,
    with_cold_login_lock,
    wrap_code_with_auth_session,
)
from rtb_backend.browserless.errors import mask_browserless_error, mask_browserless_payload
from rtb_backend.browserless.kpis import extract_kpis_from_run
from rtb_backend.browserless.wrap import prepare_wrapped_script
from rtb_backend.jobs.service import PLAYWRIGHT_JOB_KIND, claim_next_job, enqueue_job
from tests.helpers import insert_user, login

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "kpi_extract"
CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


@pytest.fixture(autouse=True)
def _clear_auth(monkeypatch):
    clear_auth_session_cache()
    monkeypatch.setenv("AUTH_SESSION_KEY", "unit-test-auth-session-key-z1")
    yield
    clear_auth_session_cache()


# --- Y3 __creds json.dumps ---


@pytest.mark.parametrize(
    "password",
    [
        'p"quote',
        "p\\back",
        "p\nline",
        "p</script>",
        "p${}",
        "pünîcode",
        "mix\"\\</script>\n${}",
    ],
)
def test_y3_creds_json_dumps_special_chars(password):
    creds = {"username": 'u"x', "password": password}
    wrapped = prepare_wrapped_script(
        "export default async ({ page }) => ({ ok: true });",
        creds,
        "https://example.invalid",
        [],
    )
    assert "const __creds = " in wrapped
    # Must be JSON-encoded, not raw concatenation
    assert password not in wrapped or json.dumps(password)[1:-1] in wrapped
    # Parse the __creds literal
    start = wrapped.index("const __creds = ") + len("const __creds = ")
    end = wrapped.index(";", start)
    lit = wrapped[start:end].strip()
    parsed = json.loads(lit)
    assert parsed["password"] == password
    assert parsed["username"] == 'u"x'
    # filters also via dumps
    assert "const __filterCombinations = []" in wrapped or '"[]"' in wrapped or "[]" in wrapped


def test_y4_mask_error_and_no_code_in_payload():
    pw = "SuperSecretPass!"
    user = "mstr_user_xyz"
    tok = "bl-token-secret"
    err = f"Login failed for {user} password={pw} token={tok} at http://x?token={tok}"
    masked = mask_browserless_error(err, password=pw, username=user, token=tok)
    assert pw not in masked
    assert user not in masked
    assert tok not in masked
    payload = mask_browserless_payload(
        {"error": err, "code": "export default...", "screenshot_b64": "AAA"},
        password=pw,
        username=user,
        token=tok,
    )
    assert "code" not in payload
    assert "screenshot_b64" not in payload


# --- Y2 / Z1 / Z2 auth session ---


def test_z1_encrypt_roundtrip_file_has_no_cookie_names_or_values(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_SESSION_DIR", str(tmp_path))
    monkeypatch.setenv("AUTH_SESSION_KEY", "unit-test-auth-session-key-z1")
    state = {
        "cookies": [{"name": "sid", "value": "cookie-secret-value", "domain": "x.example"}],
        "origins": [],
    }
    blob = encrypt_storage_state(state)
    assert b"cookie-secret-value" not in blob
    assert b"sid" not in blob
    assert decrypt_storage_state(blob)["cookies"][0]["value"] == "cookie-secret-value"
    pid = str(uuid4())
    save_storage_state(pid, state)
    enc = (tmp_path / f"{pid}.enc").read_bytes()
    assert b"cookie-secret-value" not in enc
    assert b"sid" not in enc
    assert b"x.example" not in enc
    loaded = load_storage_state(pid)
    assert loaded["cookies"][0]["value"] == "cookie-secret-value"
    wrap = wrap_code_with_auth_session(
        "export default async ({ page }) => ({ ok: 1 });", loaded
    )
    assert "__persistedStorageState" in wrap
    assert "cookie-secret-value" in wrap  # inside Browserless job only; never logged


def test_z1_refuse_cache_without_auth_session_key(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_SESSION_DIR", str(tmp_path))
    monkeypatch.delenv("AUTH_SESSION_KEY", raising=False)
    state = {"cookies": [{"name": "sid", "value": "x"}], "origins": []}
    with pytest.raises(AuthSessionKeyMissing) as ei:
        encrypt_storage_state(state)
    assert ei.value.error_code == "auth_session_key_missing"
    with pytest.raises(AuthSessionKeyMissing):
        save_storage_state(str(uuid4()), state)
    assert list(tmp_path.iterdir()) == []


def test_z2_cold_login_lock_serializes(database_url, monkeypatch):
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine

    get_settings.cache_clear()
    init_engine(get_settings())

    eng = _sa(database_url)
    with eng.begin() as conn:
        pid = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, username, password_secret_ref)
                VALUES (gen_random_uuid(), 'L', 'u', 'x')
                RETURNING id
                """
            )
        ).scalar_one()
    order: list[int] = []
    started = threading.Event()

    def worker(n: int):
        def body():
            order.append(n)
            started.set()
            time.sleep(0.08)
            order.append(n + 10)

        with_cold_login_lock(pid, body, locked_by=f"w{n}", max_wait_s=10)

    t1 = threading.Thread(target=worker, args=(1,))
    t2 = threading.Thread(target=worker, args=(2,))
    t1.start()
    assert started.wait(timeout=5)
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    # Lease: second waits until first releases → pairs stay contiguous
    assert len(order) == 4
    assert order[0] + 10 == order[1]
    assert order[2] + 10 == order[3]
    eng.dispose()


def test_z2_settings_patch_not_blocked_during_login(app_client, database_url, monkeypatch):
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine

    get_settings.cache_clear()
    init_engine(get_settings())

    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200

    eng = _sa(database_url)
    with eng.begin() as conn:
        pid = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, username, password_secret_ref)
                VALUES (gen_random_uuid(), 'LockProf', 'u', 'ref')
                RETURNING id
                """
            )
        ).scalar_one()
    eng.dispose()

    hold = threading.Event()
    release = threading.Event()
    err: list[BaseException] = []

    def login_holder():
        try:
            def body():
                hold.set()
                assert release.wait(timeout=20)

            with_cold_login_lock(pid, body, locked_by="holder", max_wait_s=30, lease_s=60)
        except BaseException as e:
            err.append(e)

    t = threading.Thread(target=login_holder)
    t.start()
    assert hold.wait(timeout=5)

    t0 = time.monotonic()
    patched = app_client.patch(
        f"/api/v1/settings/credential-profiles/{pid}",
        headers=CSRF,
        json={"username": "u-patched"},
    )
    elapsed = time.monotonic() - t0
    release.set()
    t.join(timeout=15)

    assert not err, err
    assert patched.status_code == 200, patched.text
    assert patched.json()["username"] == "u-patched"
    assert elapsed < 2.0, f"Settings PATCH blocked during login: {elapsed:.2f}s"


def test_z2_login_lock_timeout(database_url, monkeypatch):
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine

    get_settings.cache_clear()
    init_engine(get_settings())

    eng = _sa(database_url)
    with eng.begin() as conn:
        pid = conn.execute(
            text(
                """
                INSERT INTO public.credential_profiles (id, name, username, password_secret_ref)
                VALUES (gen_random_uuid(), 'TO', 'u', 'x')
                RETURNING id
                """
            )
        ).scalar_one()
    eng.dispose()

    hold = threading.Event()
    release = threading.Event()

    def holder():
        def body():
            hold.set()
            release.wait(timeout=30)

        with_cold_login_lock(pid, body, locked_by="holder", max_wait_s=30, lease_s=60)

    t = threading.Thread(target=holder)
    t.start()
    assert hold.wait(timeout=5)
    with pytest.raises(LoginLockTimeout) as ei:
        with_cold_login_lock(pid, lambda: None, locked_by="waiter", max_wait_s=0.4, lease_s=60)
    assert ei.value.error_code == "login_lock_timeout"
    release.set()
    t.join(timeout=15)


# --- Y5 KPI fixtures ---


def test_y5_kpi_parity_with_fe_fixtures():
    if not FIXTURE_DIR.exists():
        pytest.skip("run vitest extractKpisFromRun.fixtures.test.ts first")
    files = list(FIXTURE_DIR.glob("*.json"))
    assert files, "no kpi fixtures"
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        got = extract_kpis_from_run(data["input"])
        assert got == data["expected"], path.name


# --- Y6 concurrent claim ---


def test_y6_playwright_claim_respects_browserless_concurrent(database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_CONCURRENT", "1")
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine, session_scope

    get_settings.cache_clear()
    init_engine(get_settings())

    db = session_scope()
    try:
        j1 = enqueue_job(db, kind=PLAYWRIGHT_JOB_KIND, payload={"scenario_id": str(uuid4())})
        j2 = enqueue_job(db, kind=PLAYWRIGHT_JOB_KIND, payload={"scenario_id": str(uuid4())})
        db.commit()
    finally:
        db.close()

    claimed = []
    errors = []

    def worker(wid: str):
        from rtb_backend.db import session_scope as ss

        d = ss()
        try:
            job = claim_next_job(d, worker_id=wid)
            d.commit()
            claimed.append((wid, str(job["id"]) if job else None))
        except Exception as e:
            errors.append(str(e))
            d.rollback()
        finally:
            d.close()

    t1 = threading.Thread(target=worker, args=("w1",))
    t2 = threading.Thread(target=worker, args=("w2",))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not errors
    ids = [c[1] for c in claimed]
    # With limit 1, at most one playwright job claimed while the other stays queued
    claimed_n = sum(1 for i in ids if i)
    assert claimed_n == 1, claimed

    # Non-playwright jobs still claimable
    db = session_scope()
    try:
        enqueue_job(db, kind="ping", payload={})
        db.commit()
        ping = claim_next_job(db, worker_id="w3")
        db.commit()
        assert ping is not None
        assert ping["kind"] == "ping"
    finally:
        db.close()
