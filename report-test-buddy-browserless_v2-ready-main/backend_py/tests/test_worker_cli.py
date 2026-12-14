"""Worker entry: START line, runs until stopped, SIGTERM, fail-fast config, worker_stop.

Fakes only — no DB engine, no job claims, no Browserless, no scheduler thread.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from types import SimpleNamespace

import pytest

from rtb_backend import __main__ as cli
from rtb_backend.jobs import schedule_tick
from rtb_backend.jobs import worker as w

DB_URL = "postgresql://svc_user:S3cretPw@db.internal.example:5432/rtb_test"
BL_HOST = "http://browserless.internal:3000/?token=BL-TOKEN-SECRET"


@pytest.fixture
def fake_runtime(monkeypatch):
    calls = {"once": 0}

    def _once(**_kw):
        calls["once"] += 1
        return False  # idle → loop waits poll_idle_s

    monkeypatch.setattr(w, "get_settings", lambda: SimpleNamespace(database_url=DB_URL))
    monkeypatch.setattr(w, "init_engine", lambda *_a, **_k: None)
    monkeypatch.setattr(w, "run_worker_once", _once)
    monkeypatch.setattr(schedule_tick, "start_scheduler_thread", lambda **_k: None)
    monkeypatch.setattr(
        "rtb_backend.artifacts.store.validate_artifact_store_config", lambda: None
    )
    monkeypatch.setenv("BROWSERLESS_HOST", BL_HOST)
    monkeypatch.setenv("WORKER_CONCURRENCY", "2")
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    return calls


def _wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_config_problems_names_only():
    assert w.worker_config_problems("", {}) == ["DATABASE_URL", "BROWSERLESS_TOKEN"]
    assert w.worker_config_problems(DB_URL, {"BROWSERLESS_TOKEN": " "}) == ["BROWSERLESS_TOKEN"]
    assert w.worker_config_problems(DB_URL, {"BROWSERLESS_TOKEN": "t"}) == []


def test_cli_fails_fast_with_exit_2_and_no_values(monkeypatch, caplog):
    started = []
    monkeypatch.setattr("rtb_backend.config.get_settings", lambda: SimpleNamespace(database_url=""))
    monkeypatch.delenv("BROWSERLESS_TOKEN", raising=False)
    monkeypatch.setattr(w, "run_worker_loop", lambda **_k: started.append(1))
    with caplog.at_level(logging.INFO, logger="rtb.worker"):
        assert cli.run_worker_cli([]) == 2
    assert started == []
    assert "worker_config_error missing=DATABASE_URL,BROWSERLESS_TOKEN" in caplog.text
    assert "worker_stop reason=config_error" in caplog.text


def test_cli_exit_codes(monkeypatch):
    monkeypatch.setattr("rtb_backend.config.get_settings", lambda: SimpleNamespace(database_url=DB_URL))
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    monkeypatch.setattr(w, "run_worker_loop", lambda **_k: None)
    assert cli.run_worker_cli([]) == 0

    def _boom(**_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(w, "run_worker_loop", _boom)
    assert cli.run_worker_cli([]) == 1


def test_start_line_fields_and_no_secrets(fake_runtime, caplog):
    stop = threading.Event()
    with caplog.at_level(logging.INFO, logger="rtb.worker"):
        t = threading.Thread(
            target=w.run_worker_loop,
            kwargs={"stop_event": stop, "poll_idle_s": 0.05, "shutdown_grace_s": 1},
        )
        t.start()
        assert _wait_for(lambda: fake_runtime["once"] >= 2)
        stop.set()
        t.join(5)
    text = caplog.text
    start = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("worker_start"))
    for part in (
        "version=0.1.0",
        "db_host=db.internal.example:5432",
        "db_name=rtb_test",
        "browserless_host=http://browserless.internal:3000",
        "scheduler=off",
        "concurrency=2",
    ):
        assert part in start, (part, start)
    for secret in ("svc_user", "S3cretPw", "BL-TOKEN-SECRET"):
        assert secret not in text
    assert "worker_stop reason=stop_requested" in text


def test_runs_until_stopped(fake_runtime):
    stop = threading.Event()
    t = threading.Thread(
        target=w.run_worker_loop,
        kwargs={"stop_event": stop, "poll_idle_s": 0.02, "shutdown_grace_s": 1},
    )
    t.start()
    time.sleep(0.4)
    assert t.is_alive()
    assert fake_runtime["once"] > 2
    stop.set()
    t.join(5)
    assert not t.is_alive()


def test_sigterm_stops_cleanly(fake_runtime, caplog):
    original = signal.getsignal(signal.SIGTERM)
    try:
        w._install_signal_handlers()  # main thread → real handler registered
        handler = signal.getsignal(signal.SIGTERM)
        with caplog.at_level(logging.INFO, logger="rtb.worker"):
            t = threading.Thread(
                target=w.run_worker_loop,
                kwargs={"poll_idle_s": 0.02, "shutdown_grace_s": 1},  # own stop event
            )
            t.start()
            assert _wait_for(lambda: fake_runtime["once"] >= 1)
            handler(signal.SIGTERM, None)  # what the OS delivers on `docker stop`
            t.join(5)
        assert not t.is_alive()
        assert f"worker_stop reason=signal:{int(signal.SIGTERM)}" in caplog.text
    finally:
        signal.signal(signal.SIGTERM, original)
        w._STOP_EVENT.clear()
        w._STOP_REASON.clear()


def test_worker_stop_logged_on_startup_error(fake_runtime, monkeypatch, caplog):
    def _fail(*_a, **_k):
        raise RuntimeError("cannot connect")

    monkeypatch.setattr(w, "init_engine", _fail)
    with caplog.at_level(logging.INFO, logger="rtb.worker"):
        with pytest.raises(RuntimeError):
            w.run_worker_loop(stop_event=threading.Event())
    assert "worker_failed" in caplog.text
    assert "worker_stop reason=error:RuntimeError" in caplog.text
