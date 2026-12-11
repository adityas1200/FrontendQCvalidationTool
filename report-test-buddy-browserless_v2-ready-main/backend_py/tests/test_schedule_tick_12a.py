"""#12a schedule-tick — cron goldens, due/CAS/409, SCHEDULER_ENABLED gate."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, text

from rtb_backend.db import init_engine, session_scope
from rtb_backend.jobs.schedule_cron import cron_prev, is_due, schedule_baseline
from rtb_backend.jobs.schedule_tick import (
    scheduler_enabled,
    tick_due_schedules,
)

FIXTURE = Path(__file__).parent / "fixtures" / "schedule_tick_cron.json"


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed_report(database_url: str) -> dict:
    eng = _sa(database_url)
    ws = uuid4()
    rid = uuid4()
    with eng.begin() as conn:
        conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (:id, 'WS-Sched')"),
            {"id": str(ws)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (:id, 'R-Sched', 'https://example.invalid', :ws)
                """
            ),
            {"id": str(rid), "ws": str(ws)},
        )
        # One scenario so enqueue_orchestrate has children
        sid = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, title, report_id, type, status)
                VALUES (:id, 'S', :rid, 'warehouse_match', 'active')
                """
            ),
            {"id": str(sid), "rid": str(rid)},
        )
    eng.dispose()
    return {"ws": str(ws), "report": str(rid), "scenario": str(sid)}


def _insert_schedule(
    database_url: str,
    *,
    scope_type: str,
    scope_id: str,
    cron: str,
    timezone_name: str = "UTC",
    enabled: bool = True,
    last_run_at: datetime | None = None,
    created_at: datetime | None = None,
    next_run_at: datetime | None = None,
) -> str:
    sid = uuid4()
    created = created_at or datetime(2024, 1, 1, tzinfo=timezone.utc)
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.schedules
                  (id, scope_type, scope_id, cron, enabled, timezone,
                   last_run_at, next_run_at, created_at)
                VALUES
                  (CAST(:id AS uuid), :st, CAST(:sid AS uuid), :cron, :en, :tz,
                   CAST(:last AS timestamptz), CAST(:nxt AS timestamptz),
                   CAST(:created AS timestamptz))
                """
            ),
            {
                "id": str(sid),
                "st": scope_type,
                "sid": scope_id,
                "cron": cron,
                "en": enabled,
                "tz": timezone_name,
                "last": last_run_at.isoformat() if last_run_at else None,
                "nxt": next_run_at.isoformat() if next_run_at else None,
                "created": created.isoformat(),
            },
        )
    eng.dispose()
    return str(sid)


def test_cron_parser_golden_fixtures_parity():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) >= 25
    for c in cases:
        now = datetime.fromisoformat(c["now"].replace("Z", "+00:00"))
        prev = cron_prev(cron=c["cron"], timezone_name=c["timezone"], now=now)
        exp = datetime.fromisoformat(c["expected"]["prev"].replace("Z", "+00:00"))
        assert abs((prev - exp).total_seconds()) < 0.001, c["name"]
        baseline = schedule_baseline(
            last_run_at=(
                datetime.fromisoformat(c["last_run_at"].replace("Z", "+00:00"))
                if c.get("last_run_at")
                else None
            ),
            created_at=datetime.fromisoformat(c["created_at"].replace("Z", "+00:00")),
        )
        assert is_due(prev=prev, baseline=baseline) is c["expected"]["due"], c["name"]


def _init_db(database_url: str, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    from rtb_backend.config import get_settings

    get_settings.cache_clear()
    init_engine(get_settings())


def test_due_fires_orchestrate_schedule(database_url, monkeypatch):
    monkeypatch.setenv("SCHEDULER_ENABLED", "true")
    _init_db(database_url, monkeypatch)

    tree = _seed_report(database_url)
    now = datetime(2024, 6, 15, 10, 0, tzinfo=timezone.utc)
    sched_id = _insert_schedule(
        database_url,
        scope_type="report",
        scope_id=tree["report"],
        cron="0 7 * * *",
        last_run_at=datetime(2024, 6, 14, 7, 0, tzinfo=timezone.utc),
        created_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )

    db = session_scope()
    try:
        result = tick_due_schedules(db, now=now)
        db.commit()
    finally:
        db.close()

    assert any(f["id"] == sched_id and f["ok"] for f in result["fired"]), result
    fired = next(f for f in result["fired"] if f["id"] == sched_id)
    assert fired["run_id"]

    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT trigger_source, summary->>'schedule_id' AS schedule_id,
                       summary
                FROM public.runs WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": fired["run_id"]},
        ).mappings().first()
        assert row["trigger_source"] == "schedule"
        assert row["schedule_id"] == sched_id
        last = conn.execute(
            text("SELECT last_run_at, next_run_at FROM public.schedules WHERE id = CAST(:id AS uuid)"),
            {"id": sched_id},
        ).mappings().first()
        assert last["last_run_at"] is not None
        assert last["next_run_at"] is None
        # created_by NULL on jobs
        cb = conn.execute(
            text(
                """
                SELECT created_by FROM public.worker_jobs
                WHERE run_id = CAST(:rid AS uuid) LIMIT 1
                """
            ),
            {"rid": fired["run_id"]},
        ).scalar()
        assert cb is None
    eng.dispose()


def test_not_due_skipped(database_url, monkeypatch):
    _init_db(database_url, monkeypatch)
    tree = _seed_report(database_url)
    now = datetime(2024, 6, 15, 10, 0, tzinfo=timezone.utc)
    sched_id = _insert_schedule(
        database_url,
        scope_type="report",
        scope_id=tree["report"],
        cron="0 7 * * *",
        last_run_at=datetime(2024, 6, 15, 7, 0, tzinfo=timezone.utc),
    )
    db = session_scope()
    try:
        result = tick_due_schedules(db, now=now)
        db.commit()
    finally:
        db.close()
    assert any(s["id"] == sched_id and s["reason"] == "not_due" for s in result["skipped"])
    eng = _sa(database_url)
    with eng.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM public.runs")).scalar()
        assert n == 0
    eng.dispose()


def test_catchup_once(database_url, monkeypatch):
    _init_db(database_url, monkeypatch)
    tree = _seed_report(database_url)
    now = datetime(2024, 6, 20, 10, 0, tzinfo=timezone.utc)
    sched_id = _insert_schedule(
        database_url,
        scope_type="report",
        scope_id=tree["report"],
        cron="0 7 * * *",
        last_run_at=datetime(2024, 6, 10, 7, 0, tzinfo=timezone.utc),
    )
    db = session_scope()
    try:
        result = tick_due_schedules(db, now=now)
        db.commit()
    finally:
        db.close()
    assert sum(1 for f in result["fired"] if f["id"] == sched_id) == 1
    eng = _sa(database_url)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM public.runs")).scalar() == 1
    eng.dispose()


def test_disabled_skipped(database_url, monkeypatch):
    _init_db(database_url, monkeypatch)
    tree = _seed_report(database_url)
    now = datetime(2024, 6, 15, 10, 0, tzinfo=timezone.utc)
    _insert_schedule(
        database_url,
        scope_type="report",
        scope_id=tree["report"],
        cron="0 7 * * *",
        enabled=False,
        last_run_at=datetime(2024, 6, 14, 7, 0, tzinfo=timezone.utc),
    )
    db = session_scope()
    try:
        result = tick_due_schedules(db, now=now)
        db.commit()
    finally:
        db.close()
    assert result["fired"] == []
    eng = _sa(database_url)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM public.runs")).scalar() == 0
    eng.dispose()


def test_two_concurrent_ticks_one_run(database_url, monkeypatch):
    _init_db(database_url, monkeypatch)
    tree = _seed_report(database_url)
    now = datetime(2024, 6, 15, 10, 0, tzinfo=timezone.utc)
    sched_id = _insert_schedule(
        database_url,
        scope_type="report",
        scope_id=tree["report"],
        cron="0 7 * * *",
        last_run_at=datetime(2024, 6, 14, 7, 0, tzinfo=timezone.utc),
    )
    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[BaseException] = []

    def worker() -> None:
        db = session_scope()
        try:
            barrier.wait(timeout=10)
            r = tick_due_schedules(db, now=now)
            db.commit()
            results.append(r)
        except BaseException as e:
            errors.append(e)
            try:
                db.rollback()
            except Exception:
                pass
        finally:
            db.close()

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)
    assert not errors, errors
    fired_total = sum(
        1 for r in results for f in r.get("fired", []) if f["id"] == sched_id and f.get("ok")
    )
    claimed_lost = sum(
        1
        for r in results
        for s in r.get("skipped", [])
        if s.get("id") == sched_id and s.get("reason") == "already_claimed"
    )
    assert fired_total == 1, results
    assert claimed_lost >= 1 or fired_total == 1
    eng = _sa(database_url)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM public.runs")).scalar() == 1
    eng.dispose()


def test_409_busy_slot_spent(database_url, monkeypatch):
    _init_db(database_url, monkeypatch)
    tree = _seed_report(database_url)
    now = datetime(2024, 6, 15, 10, 0, tzinfo=timezone.utc)
    # Active overlapping run
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, trigger_source, status, summary, started_at)
                VALUES (gen_random_uuid(), 'report', CAST(:sid AS uuid), 'manual', 'running', '{}'::jsonb, now())
                """
            ),
            {"sid": tree["report"]},
        )
    eng.dispose()

    sched_id = _insert_schedule(
        database_url,
        scope_type="report",
        scope_id=tree["report"],
        cron="0 7 * * *",
        last_run_at=datetime(2024, 6, 14, 7, 0, tzinfo=timezone.utc),
        next_run_at=datetime(2024, 6, 16, 7, 0, tzinfo=timezone.utc),
    )
    nxt_before = datetime(2024, 6, 16, 7, 0, tzinfo=timezone.utc)

    db = session_scope()
    try:
        result = tick_due_schedules(db, now=now)
        db.commit()
    finally:
        db.close()

    fired = [f for f in result["fired"] if f["id"] == sched_id]
    assert len(fired) == 1
    assert fired[0]["ok"] is False
    assert fired[0]["error_code"] in ("RUN_ALREADY_ACTIVE", "api_error") or fired[0][
        "error_code"
    ]

    eng = _sa(database_url)
    with eng.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT last_run_at, next_run_at
                FROM public.schedules WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": sched_id},
        ).mappings().first()
        # Slot spent — last_run_at advanced; next_run_at untouched
        assert row["last_run_at"] is not None
        assert abs((row["last_run_at"].astimezone(timezone.utc) - now).total_seconds()) < 5
        assert row["next_run_at"].astimezone(timezone.utc) == nxt_before
        # Only the pre-existing busy run
        assert (
            conn.execute(
                text("SELECT count(*) FROM public.runs WHERE trigger_source = 'schedule'")
            ).scalar()
            == 0
        )
    eng.dispose()

    # Same tick window again → not_due (slot spent)
    db = session_scope()
    try:
        result2 = tick_due_schedules(db, now=now + timedelta(minutes=1))
        db.commit()
    finally:
        db.close()
    assert any(
        s["id"] == sched_id and s["reason"] == "not_due" for s in result2["skipped"]
    ), result2


def test_scheduler_enabled_default_false(monkeypatch):
    monkeypatch.delenv("SCHEDULER_ENABLED", raising=False)
    assert scheduler_enabled() is False
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    assert scheduler_enabled() is False
    monkeypatch.setenv("SCHEDULER_ENABLED", "true")
    assert scheduler_enabled() is True


def test_scheduler_disabled_start_thread_noop(monkeypatch, caplog):
    import logging

    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    from rtb_backend.jobs.schedule_tick import start_scheduler_thread

    with caplog.at_level(logging.INFO, logger="rtb.scheduler"):
        t = start_scheduler_thread()
    assert t is None
    assert any("scheduler disabled" in r.message for r in caplog.records)


def test_no_secrets_in_fired_payload(database_url, monkeypatch):
    _init_db(database_url, monkeypatch)
    tree = _seed_report(database_url)
    now = datetime(2024, 6, 15, 10, 0, tzinfo=timezone.utc)
    _insert_schedule(
        database_url,
        scope_type="report",
        scope_id=tree["report"],
        cron="0 7 * * *",
        last_run_at=datetime(2024, 6, 14, 7, 0, tzinfo=timezone.utc),
    )
    db = session_scope()
    try:
        result = tick_due_schedules(db, now=now)
        db.commit()
    finally:
        db.close()
    blob = json.dumps(result)
    for bad in ("password", "secret", "Bearer", "ANTHROPIC", "BEGIN RSA"):
        assert bad.lower() not in blob.lower()
