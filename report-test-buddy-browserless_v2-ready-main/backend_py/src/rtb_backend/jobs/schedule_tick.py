"""#12 schedule-tick — due schedules → CAS last_run_at → enqueue_orchestrate(schedule).

Parity: ``supabase/functions/schedule-tick/index.ts``.
No HTTP endpoint. Does not write ``next_run_at``. ``created_by=None``.
409 after claim → slot spent (no rollback).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.errors import ApiError
from rtb_backend.jobs.orchestrate import enqueue_orchestrate
from rtb_backend.jobs.schedule_cron import cron_prev, is_due, schedule_baseline

_log = logging.getLogger("rtb.scheduler")

_VALID_SCOPES = frozenset({"workstream", "report"})

# In-process overlap guard (Deno server.ts L188–191). Multi-process = DB CAS.
_tick_lock = threading.Lock()
_tick_in_flight = False


def scheduler_enabled() -> bool:
    """SCHEDULER_ENABLED — default **false** (R2)."""
    raw = (os.environ.get("SCHEDULER_ENABLED") or "false").strip().lower()
    return raw in ("1", "true", "yes", "on")


def scheduler_interval_s() -> float:
    """SCHEDULER_INTERVAL_S — default 60, floor 15."""
    raw = (os.environ.get("SCHEDULER_INTERVAL_S") or "60").strip()
    try:
        n = float(raw)
    except ValueError:
        n = 60.0
    return max(15.0, n)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _claim_schedule(
    db: Session,
    *,
    schedule_id: str,
    old_last_run_at: datetime | None,
    now: datetime,
) -> bool:
    """CAS last_run_at (IS NOT DISTINCT FROM old). Returns True if this tick won."""
    row = db.execute(
        text(
            """
            UPDATE public.schedules
               SET last_run_at = CAST(:now AS timestamptz)
             WHERE id = CAST(:id AS uuid)
               AND last_run_at IS NOT DISTINCT FROM CAST(:old AS timestamptz)
         RETURNING id::text AS id
            """
        ),
        {
            "id": schedule_id,
            "now": now.isoformat(),
            "old": old_last_run_at.isoformat() if old_last_run_at is not None else None,
        },
    ).mappings().first()
    return bool(row)


def tick_due_schedules(
    db: Session,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate enabled schedules; claim + enqueue due ones. Deno L26–99."""
    now_utc = _as_utc(now) or datetime.now(timezone.utc)
    fired: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    rows = db.execute(
        text(
            """
            SELECT id::text AS id,
                   scope_type,
                   scope_id::text AS scope_id,
                   cron,
                   timezone,
                   last_run_at,
                   next_run_at,
                   created_at,
                   enabled
              FROM public.schedules
             WHERE enabled = true
             ORDER BY id
             LIMIT 500
            """
        )
    ).mappings().all()

    for s in rows:
        sid = s["id"]
        try:
            last = _as_utc(s["last_run_at"])
            created = _as_utc(s["created_at"])
            assert created is not None
            baseline = schedule_baseline(last_run_at=last, created_at=created)
            tz = (s["timezone"] or "UTC") if s["timezone"] is not None else "UTC"
            prev = cron_prev(cron=str(s["cron"] or ""), timezone_name=str(tz), now=now_utc)
            if not is_due(prev=prev, baseline=baseline):
                skipped.append(
                    {
                        "id": sid,
                        "reason": "not_due",
                        "prev": prev.isoformat(),
                        "baseline": baseline.isoformat(),
                    }
                )
                continue

            scope_type = str(s["scope_type"] or "")
            scope_id = s["scope_id"]
            if scope_type not in _VALID_SCOPES or not scope_id:
                skipped.append({"id": sid, "reason": "invalid_scope"})
                continue

            if not _claim_schedule(
                db,
                schedule_id=sid,
                old_last_run_at=last,
                now=now_utc,
            ):
                skipped.append({"id": sid, "reason": "already_claimed"})
                continue

            # Flush claim before enqueue so concurrent tickers see new last_run_at.
            db.flush()

            ok = True
            error_code: str | None = None
            run_id: str | None = None
            try:
                result = enqueue_orchestrate(
                    db,
                    scope_type=scope_type,
                    scope_id=str(scope_id),
                    created_by=None,
                    trigger_source="schedule",
                    schedule_id=sid,
                )
                run_id = str(result.get("run_id") or "") or None
            except ApiError as e:
                ok = False
                error_code = str(e.error or "api_error")
                # Decision 2: 409 busy → slot spent; do not revert last_run_at.
                _log.info(
                    "schedule_tick_enqueue_failed id=%s scope=%s:%s code=%s",
                    sid,
                    scope_type,
                    scope_id,
                    error_code,
                )
            except Exception:
                ok = False
                error_code = "enqueue_error"
                _log.exception(
                    "schedule_tick_enqueue_error id=%s scope=%s:%s",
                    sid,
                    scope_type,
                    scope_id,
                )

            fired.append(
                {
                    "id": sid,
                    "scope": f"{scope_type}:{scope_id}",
                    "cron": s["cron"],
                    "ok": ok,
                    "run_id": run_id,
                    "error_code": error_code,
                }
            )
        except Exception as e:
            skipped.append({"id": sid, "reason": "error", "error": type(e).__name__})
            _log.exception("schedule_tick_eval_error id=%s", sid)

    return {
        "ok": True,
        "now": now_utc.isoformat(),
        "fired": fired,
        "skipped": skipped,
    }


def run_scheduler_once(*, now: datetime | None = None) -> dict[str, Any] | None:
    """One tick with in-process overlap guard. Returns None if skipped (in flight)."""
    global _tick_in_flight
    if not _tick_lock.acquire(blocking=False):
        return None
    try:
        if _tick_in_flight:
            return None
        _tick_in_flight = True
    finally:
        _tick_lock.release()

    from rtb_backend.db import session_scope

    db = session_scope()
    try:
        result = tick_due_schedules(db, now=now)
        db.commit()
        _log.info(
            "schedule_tick fired=%s skipped=%s",
            len(result.get("fired") or []),
            len(result.get("skipped") or []),
        )
        return result
    except Exception:
        _log.exception("schedule_tick_failed")
        try:
            db.rollback()
        except Exception:
            pass
        return {"ok": False, "fired": [], "skipped": []}
    finally:
        db.close()
        with _tick_lock:
            _tick_in_flight = False


def start_scheduler_thread(*, stop_event: threading.Event | None = None) -> threading.Thread | None:
    """Background ticker for the worker process. No-op when SCHEDULER_ENABLED=false."""
    enabled = scheduler_enabled()
    interval = scheduler_interval_s()
    _log.info(
        "scheduler %s interval_s=%s",
        "enabled" if enabled else "disabled",
        interval,
    )
    if not enabled:
        return None

    stop = stop_event or threading.Event()

    def _loop() -> None:
        # Deno first catch-up ~5s; keep short so tests can join quickly when disabled path unused.
        if stop.wait(5.0):
            return
        while not stop.is_set():
            run_scheduler_once()
            if stop.wait(interval):
                return

    t = threading.Thread(target=_loop, name="rtb-scheduler", daemon=True)
    t.start()
    return t


def run_scheduler_loop() -> None:
    """Standalone ``python -m rtb_backend scheduler`` — same tick code as worker thread."""
    from rtb_backend.config import get_settings
    from rtb_backend.db import init_engine

    settings = get_settings()
    init_engine(settings)
    enabled = scheduler_enabled()
    interval = scheduler_interval_s()
    _log.info(
        "scheduler_standalone %s interval_s=%s",
        "enabled" if enabled else "disabled",
        interval,
    )
    if not enabled:
        _log.info("scheduler_standalone idle (SCHEDULER_ENABLED=false); sleeping")
        while True:
            time.sleep(interval)
    while True:
        run_scheduler_once()
        time.sleep(interval)
