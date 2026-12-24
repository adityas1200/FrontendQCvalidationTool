from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rtb_backend.errors import ApiError
from rtb_backend.json_codec import json_dumps
from rtb_backend.jobs.lease import (
    DEFAULT_LEASE_SECONDS,
    job_retention_days,
    retention_batch_size,
)
from rtb_backend.jobs.payload import assert_payload_ids_only

_log = logging.getLogger("rtb.jobs")

ACTIVE_STATUSES = ("queued", "running")
TERMINAL_STATUSES = ("succeeded", "failed", "cancelled", "failed_interrupted")


def enqueue_job(
    db: Session,
    *,
    kind: str,
    payload: dict[str, Any],
    created_by: UUID | str | None = None,
    dedupe_key: str | None = None,
    run_id: UUID | str | None = None,
) -> UUID:
    clean = assert_payload_ids_only(payload)
    kind_s = (kind or "").strip()
    if not kind_s:
        raise ApiError(400, "invalid_job_kind")
    dedupe = (dedupe_key or "").strip() or None

    if dedupe:
        existing = db.execute(
            text(
                """
                SELECT id FROM public.worker_jobs
                WHERE dedupe_key = :d AND status IN ('queued', 'running')
                LIMIT 1
                """
            ),
            {"d": dedupe},
        ).first()
        if existing:
            return UUID(str(existing[0]))

    params = {
        "kind": kind_s,
        "payload": json_dumps(clean),
        "dedupe": dedupe,
        "run_id": str(run_id) if run_id else None,
        "uid": str(created_by) if created_by else None,
    }
    insert_sql = text(
        """
        INSERT INTO public.worker_jobs
          (kind, payload, dedupe_key, run_id, created_by)
        VALUES
          (:kind, CAST(:payload AS jsonb), :dedupe, CAST(:run_id AS uuid), CAST(:uid AS uuid))
        RETURNING id
        """
    )
    try:
        with db.begin_nested():
            row = db.execute(insert_sql, params).first()
            return UUID(str(row[0]))
    except IntegrityError:
        if not dedupe:
            raise
        existing = db.execute(
            text(
                """
                SELECT id FROM public.worker_jobs
                WHERE dedupe_key = :d AND status IN ('queued', 'running')
                LIMIT 1
                """
            ),
            {"d": dedupe},
        ).first()
        if existing:
            return UUID(str(existing[0]))
        raise ApiError(409, "job_enqueue_conflict")


def get_job_for_viewer(
    db: Session,
    job_id: UUID | str,
    *,
    viewer_user_id: UUID | str,
    is_admin: bool,
) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, kind, status, progress, result_ref, error_code, run_id,
                   created_by, created_at, started_at, finished_at
            FROM public.worker_jobs
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(job_id)},
    ).mappings().first()
    # IDOR → 404 (do not reveal existence to non-owners)
    if not row:
        raise ApiError(404, "not_found")
    owner = str(row["created_by"] or "")
    if not is_admin and owner != str(viewer_user_id):
        raise ApiError(404, "not_found")
    return _public_job(row)


def _public_job(row: Any) -> dict[str, Any]:
    def _ts(v: Any) -> str | None:
        if v is None:
            return None
        if isinstance(v, datetime):
            return v.astimezone(timezone.utc).isoformat()
        return str(v)

    progress = row["progress"] or {}
    if isinstance(progress, str):
        progress = json.loads(progress)
    return {
        "job_id": UUID(str(row["id"])),
        "kind": row["kind"],
        "status": row["status"],
        "progress": progress if isinstance(progress, dict) else {},
        "result_ref": row["result_ref"],
        "error_code": row["error_code"],
        "run_id": UUID(str(row["run_id"])) if row["run_id"] else None,
        "created_at": _ts(row["created_at"]),
        "started_at": _ts(row["started_at"]),
        "finished_at": _ts(row["finished_at"]),
    }


PLAYWRIGHT_JOB_KIND = "playwright_runtime"
GENERATE_SCRIPT_KIND = "generate_script"
# Kinds that consume Browserless capacity (Y6 / O3 slots).
BROWSERLESS_JOB_KINDS = frozenset(
    {
        PLAYWRIGHT_JOB_KIND,
        GENERATE_SCRIPT_KIND,
        "orchestrate_scenario",
        "orchestrate_report",
    }
)
# Suite children gated by per-run concurrency (O2).
ORCHESTRATE_CHILD_KINDS = frozenset({"orchestrate_scenario", "orchestrate_report"})


def generate_script_max_running() -> int:
    """Cap concurrent generate_script jobs DB-wide (#9c). Env GENERATE_SCRIPT_MAX_RUNNING."""
    import os

    raw = (os.environ.get("GENERATE_SCRIPT_MAX_RUNNING") or "").strip()
    try:
        n = int(raw) if raw else 1
    except ValueError:
        n = 1
    return max(1, min(n, 10))


def browserless_concurrent_limit() -> int:
    """Cap concurrent Browserless slots (Y6). Env BROWSERLESS_CONCURRENT."""
    import os

    raw = (os.environ.get("BROWSERLESS_CONCURRENT") or "").strip()
    try:
        n = int(raw)
    except ValueError:
        n = 3
    return max(1, min(n, 10))


def _payload_dict(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return raw if isinstance(raw, dict) else {}


def browserless_slots_for_payload(kind: str, payload: dict[str, Any] | None) -> int:
    """O3: payload.browserless_slots (default 1 for Browserless kinds, else 0)."""
    p = payload or {}
    raw = p.get("browserless_slots")
    if raw is not None:
        try:
            return max(0, min(int(raw), 10))
        except (TypeError, ValueError):
            pass
    if kind in BROWSERLESS_JOB_KINDS:
        # orchestrate_* / generate_script without slots key: 0 (enqueue sets explicit slots).
        if kind in ORCHESTRATE_CHILD_KINDS and "browserless_slots" not in p:
            return 0
        if kind == GENERATE_SCRIPT_KIND and "browserless_slots" not in p:
            return 0
        return 1
    return 0


# pg_advisory_xact_lock key for Y6 slot accounting ("RTBY6").
_SLOT_LOCK_KEY = 0x5254425936


def _lock_slot_accounting(db: Session) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _SLOT_LOCK_KEY})


def _running_usage(db: Session) -> tuple[int, int, dict[str, int]]:
    """(browserless slots held, running generate_script count, running children per run)."""
    running = db.execute(
        text(
            """
            SELECT id, kind, payload, run_id
            FROM public.worker_jobs
            WHERE status = 'running'
            """
        )
    ).mappings().all()
    running_slots = 0
    running_generate_script = 0
    running_by_run: dict[str, int] = {}
    for r in running:
        rk = str(r["kind"] or "")
        rp = _payload_dict(r["payload"])
        running_slots += browserless_slots_for_payload(rk, rp)
        if rk == GENERATE_SCRIPT_KIND:
            running_generate_script += 1
        rid = str(r["run_id"]) if r["run_id"] else None
        if rid and rk in ORCHESTRATE_CHILD_KINDS:
            running_by_run[rid] = running_by_run.get(rid, 0) + 1
    return running_slots, running_generate_script, running_by_run


def try_acquire_job_browserless_slot(db: Session, job_id: UUID | str, *, worker_id: str) -> bool:
    """W5: take one Y6 slot for a RUNNING job (generate_script validate attempt).

    Sets payload.browserless_slots=1 iff running slots + 1 ≤ BROWSERLESS_CONCURRENT.
    Caller commits. Same advisory lock as claim_next_job, so it cannot race claims.
    """
    _lock_slot_accounting(db)
    used, _, _ = _running_usage(db)
    if used + 1 > browserless_concurrent_limit():
        return False
    row = db.execute(
        text(
            """
            UPDATE public.worker_jobs
            SET payload = payload || '{"browserless_slots": 1}'::jsonb,
                heartbeat_at = now(), updated_at = now()
            WHERE id = CAST(:id AS uuid) AND status = 'running' AND locked_by = :w
            RETURNING id
            """
        ),
        {"id": str(job_id), "w": worker_id},
    ).first()
    return row is not None


def release_job_browserless_slot(db: Session, job_id: UUID | str, *, worker_id: str) -> None:
    """W5: drop the validate-attempt slot (payload.browserless_slots=0). Caller commits."""
    db.execute(
        text(
            """
            UPDATE public.worker_jobs
            SET payload = payload || '{"browserless_slots": 0}'::jsonb,
                updated_at = now()
            WHERE id = CAST(:id AS uuid) AND locked_by = :w
            """
        ),
        {"id": str(job_id), "w": worker_id},
    )


def claim_next_job(db: Session, *, worker_id: str) -> dict[str, Any] | None:
    """Claim next queued job.

    Y6 / O3: Browserless kinds claim only if running slot sum + needed ≤ BROWSERLESS_CONCURRENT.
    O2: orchestrate children also need running children for that run < runs.summary.concurrency.
    """
    limit = browserless_concurrent_limit()
    # W4: serialize gate evaluation across worker threads/processes. Without this,
    # two claimers can both read the same running-slot sum and oversubscribe Y6.
    # Transaction-scoped: released on the caller's commit/rollback (claims are short).
    _lock_slot_accounting(db)
    # Peek candidates under SKIP LOCKED; claim first that passes gates.
    candidates = db.execute(
        text(
            """
            SELECT id, kind, payload, run_id, created_by, attempt
            FROM public.worker_jobs
            WHERE status = 'queued'
            ORDER BY created_at
            FOR UPDATE SKIP LOCKED
            LIMIT 32
            """
        )
    ).mappings().all()
    if not candidates:
        return None

    running_slots, running_generate_script, running_by_run = _running_usage(db)

    gen_cap = generate_script_max_running()

    run_conc_cache: dict[str, int] = {}

    def run_concurrency(run_id: str) -> int:
        if run_id in run_conc_cache:
            return run_conc_cache[run_id]
        row = db.execute(
            text(
                """
                SELECT summary FROM public.runs WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": run_id},
        ).mappings().first()
        conc = 3
        if row and isinstance(row["summary"], dict):
            try:
                conc = int(row["summary"].get("concurrency") or 3)
            except (TypeError, ValueError):
                conc = 3
        elif row and isinstance(row["summary"], str):
            try:
                s = json.loads(row["summary"])
                conc = int(s.get("concurrency") or 3)
            except (TypeError, ValueError, json.JSONDecodeError):
                conc = 3
        conc = max(1, min(conc, 10))
        run_conc_cache[run_id] = conc
        return conc

    chosen = None
    for c in candidates:
        kind = str(c["kind"] or "")
        payload = _payload_dict(c["payload"])
        need = browserless_slots_for_payload(kind, payload)
        if kind == GENERATE_SCRIPT_KIND and running_generate_script >= gen_cap:
            continue
        if need > 0 and running_slots + need > limit:
            continue
        rid = str(c["run_id"]) if c["run_id"] else None
        if kind in ORCHESTRATE_CHILD_KINDS and rid:
            suite_cap = run_concurrency(rid)
            if kind == "orchestrate_report":
                # How many reports may run in parallel = parent summary.concurrency
                cap = suite_cap
            else:
                try:
                    payload_cap = int(payload.get("concurrency") or suite_cap)
                except (TypeError, ValueError):
                    payload_cap = suite_cap
                cap = max(1, min(payload_cap, suite_cap, 10))
            if running_by_run.get(rid, 0) >= cap:
                continue
        chosen = c
        break

    if not chosen:
        return None

    row = db.execute(
        text(
            """
            UPDATE public.worker_jobs j
            SET status = 'running',
                locked_by = :w,
                locked_at = now(),
                heartbeat_at = now(),
                started_at = COALESCE(started_at, now()),
                attempt = attempt + 1,
                updated_at = now()
            WHERE j.id = CAST(:id AS uuid)
              AND j.status = 'queued'
            RETURNING id, kind, payload, run_id, created_by, attempt
            """
        ),
        {"w": worker_id, "id": str(chosen["id"])},
    ).mappings().first()
    if not row:
        return None
    payload = _payload_dict(row["payload"])
    return {
        "id": UUID(str(row["id"])),
        "kind": row["kind"],
        "payload": payload,
        "run_id": UUID(str(row["run_id"])) if row["run_id"] else None,
        "created_by": UUID(str(row["created_by"])) if row["created_by"] else None,
        "attempt": int(row["attempt"] or 0),
    }


def heartbeat_job(db: Session, job_id: UUID | str, *, worker_id: str) -> bool:
    """Refresh one owned running job and report whether ownership still matched."""
    result = db.execute(
        text(
            """
            UPDATE public.worker_jobs
            SET heartbeat_at = now(), updated_at = now()
            WHERE id = CAST(:id AS uuid)
              AND status = 'running'
              AND locked_by = :w
            """
        ),
        {"id": str(job_id), "w": worker_id},
    )
    return result.rowcount == 1


def heartbeat_job_detached(job_id: UUID | str, *, worker_id: str) -> bool:
    """Bounded heartbeat transaction isolated from handler/result transactions."""
    from rtb_backend.db import session_scope

    db = session_scope()
    try:
        # A blocked heartbeat must become an observable failure before its lease expires.
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        db.execute(text("SET LOCAL statement_timeout = '10s'"))
        owned = heartbeat_job(db, job_id, worker_id=worker_id)
        db.commit()
        return owned
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def update_job_progress(
    db: Session,
    job_id: UUID | str,
    *,
    worker_id: str,
    progress: dict[str, Any],
) -> None:
    # Merge so cancel_requested (P7) is not wiped by phase updates.
    db.execute(
        text(
            """
            UPDATE public.worker_jobs
            SET progress = COALESCE(progress, '{}'::jsonb) || CAST(:prog AS jsonb),
                heartbeat_at = now(),
                updated_at = now()
            WHERE id = CAST(:id AS uuid)
              AND status = 'running'
              AND locked_by = :w
            """
        ),
        {"prog": json_dumps(progress or {}), "id": str(job_id), "w": worker_id},
    )


def update_job_progress_detached(
    job_id: UUID | str,
    *,
    worker_id: str,
    progress: dict[str, Any],
) -> bool:
    """Best-effort bounded progress patch outside a handler's result transaction."""
    from rtb_backend.db import session_scope

    db = session_scope()
    try:
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        db.execute(text("SET LOCAL statement_timeout = '10s'"))
        update_job_progress(db, job_id, worker_id=worker_id, progress=progress)
        db.commit()
        return True
    except Exception:
        db.rollback()
        _log.exception("progress_update_failed job_id=%s worker_id=%s", job_id, worker_id)
        return False
    finally:
        db.close()


def update_job_run_detached(job_id: UUID | str, *, run_id: UUID | str) -> bool:
    """Best-effort bounded run link after the result transaction has committed.

    ``worker_jobs.run_id`` references ``runs.id`` with ON DELETE SET NULL, so this
    helper runs only after the main transaction made the referenced run durable.
    """
    from rtb_backend.db import session_scope

    db = session_scope()
    try:
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        db.execute(text("SET LOCAL statement_timeout = '10s'"))
        db.execute(
            text(
                """
                UPDATE public.worker_jobs
                SET run_id = CAST(:rid AS uuid)
                WHERE id = CAST(:jid AS uuid)
                """
            ),
            {"rid": str(run_id), "jid": str(job_id)},
        )
        db.commit()
        return True
    except Exception:
        db.rollback()
        _log.exception("job_run_link_failed job_id=%s run_id=%s", job_id, run_id)
        return False
    finally:
        db.close()


def complete_job(
    db: Session,
    job_id: UUID | str,
    *,
    worker_id: str,
    status: str,
    result_ref: str | None = None,
    error_code: str | None = None,
    progress: dict[str, Any] | None = None,
) -> None:
    if status not in ("succeeded", "failed", "cancelled", "failed_interrupted"):
        raise ValueError("invalid terminal status")
    # When progress is omitted, keep the row's existing progress (10d RD4:
    # test_result_ids / run_id written by the handler must survive complete_job).
    db.execute(
        text(
            """
            UPDATE public.worker_jobs
            SET status = :st,
                result_ref = COALESCE(:ref, result_ref),
                error_code = :err,
                progress = CASE
                  WHEN CAST(:has_prog AS boolean) THEN CAST(:prog AS jsonb)
                  ELSE progress
                END,
                finished_at = now(),
                updated_at = now(),
                heartbeat_at = now()
            WHERE id = CAST(:id AS uuid)
              AND locked_by = :w
              AND status = 'running'
            """
        ),
        {
            "st": status,
            "ref": result_ref,
            "err": error_code,
            "has_prog": progress is not None,
            "prog": json_dumps(progress if progress is not None else {}),
            "id": str(job_id),
            "w": worker_id,
        },
    )


def reclaim_stale_jobs(
    db: Session,
    *,
    lease_seconds: float | int = DEFAULT_LEASE_SECONDS,
) -> int:
    """P5/P6: stale heartbeat → failed_interrupted/worker_lost (no retry); then finalize_run."""
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
    rows = db.execute(
        text(
            """
            WITH stale AS (
              SELECT id, run_id, kind, payload, locked_by, heartbeat_at,
                     EXTRACT(EPOCH FROM (now() - heartbeat_at)) AS heartbeat_age_s
              FROM public.worker_jobs
              WHERE status = 'running'
                AND (
                  heartbeat_at IS NULL
                  OR heartbeat_at < CAST(:cutoff AS timestamptz)
                )
              FOR UPDATE
            )
            UPDATE public.worker_jobs j
            SET status = 'failed_interrupted',
                error_code = 'worker_lost',
                finished_at = now(),
                updated_at = now(),
                locked_by = NULL
            FROM stale s
            WHERE j.id = s.id
            RETURNING j.id, s.run_id, s.kind, s.payload, s.locked_by,
                      s.heartbeat_at, s.heartbeat_age_s
            """
        ),
        {"cutoff": cutoff.isoformat()},
    ).mappings().all()
    n = len(rows)
    for r in rows:
        _log.warning(
            "worker_reclaim job_id=%s kind=%s locked_by=%s heartbeat_at=%s heartbeat_age_s=%s error_code=worker_lost",
            r["id"],
            r["kind"],
            r["locked_by"],
            r["heartbeat_at"],
            None if r["heartbeat_age_s"] is None else round(float(r["heartbeat_age_s"]), 1),
        )
    # C2: a reaped orchestrate_scenario child never returns through its handler, so
    # the zero-row safety net must run here (Deno buildUnexecutedRows, browserless_timeout).
    reaped_children = [
        r for r in rows if r["run_id"] and str(r["kind"] or "") == "orchestrate_scenario"
    ]
    if reaped_children:
        from rtb_backend.jobs.orchestrate_exec import ensure_scenario_has_rows

        for r in reaped_children:
            p = _payload_dict(r["payload"])
            sid = str(p.get("scenario_id") or "")
            if not sid:
                continue
            try:
                with db.begin_nested():
                    ensure_scenario_has_rows(
                        db,
                        run_id=str(r["run_id"]),
                        scenario_id=sid,
                        error_code="worker_lost",
                        single_combo_id=p.get("single_combo_id"),
                    )
            except Exception:
                _log.exception("reclaim_zero_row_guard_failed job_id=%s", r["id"])
    run_ids = {str(r["run_id"]) for r in rows if r["run_id"]}
    if run_ids:
        from rtb_backend.jobs.finalize import finalize_run

        for rid in run_ids:
            finalize_run(db, rid)
    if n:
        _log.info("worker_reclaim count=%s error_code=worker_lost", n)
    return n


def request_job_cancel(db: Session, job_id: UUID | str) -> None:
    """Mark running job cancel_requested in progress; queued → cancelled."""
    db.execute(
        text(
            """
            UPDATE public.worker_jobs
            SET progress = COALESCE(progress, '{}'::jsonb)
                  || jsonb_build_object('cancel_requested', true),
                updated_at = now()
            WHERE id = CAST(:id AS uuid)
              AND status = 'running'
            """
        ),
        {"id": str(job_id)},
    )
    db.execute(
        text(
            """
            UPDATE public.worker_jobs
            SET status = 'cancelled',
                error_code = COALESCE(error_code, 'cancelled'),
                finished_at = COALESCE(finished_at, now()),
                updated_at = now(),
                progress = COALESCE(progress, '{}'::jsonb)
                  || jsonb_build_object('cancel_requested', true)
            WHERE id = CAST(:id AS uuid)
              AND status = 'queued'
            """
        ),
        {"id": str(job_id)},
    )


def is_job_cancel_requested(db: Session, job_id: UUID | str) -> bool:
    row = db.execute(
        text(
            """
            SELECT status, progress
            FROM public.worker_jobs
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(job_id)},
    ).mappings().first()
    if not row:
        return True
    st = str(row["status"] or "")
    if st == "cancelled":
        return True
    if st in ("succeeded", "failed", "failed_interrupted"):
        return False
    prog = row["progress"] or {}
    if isinstance(prog, str):
        try:
            prog = json.loads(prog)
        except json.JSONDecodeError:
            prog = {}
    return bool(isinstance(prog, dict) and prog.get("cancel_requested"))


def cancel_job_for_viewer(
    db: Session,
    job_id: UUID | str,
    *,
    viewer_user_id: UUID | str,
    is_admin: bool,
) -> dict[str, Any]:
    """P13: POST /api/v1/jobs/{id}/cancel — owner/admin; IDOR→404."""
    row = db.execute(
        text(
            """
            SELECT id, kind, status, progress, result_ref, error_code, run_id,
                   created_by, created_at, started_at, finished_at
            FROM public.worker_jobs
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(job_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    owner = str(row["created_by"] or "")
    if not is_admin and owner != str(viewer_user_id):
        raise ApiError(404, "not_found")
    st = str(row["status"] or "")
    if st in ("succeeded", "failed", "cancelled", "failed_interrupted"):
        return _public_job(row)
    request_job_cancel(db, job_id)
    # Re-read
    row2 = db.execute(
        text(
            """
            SELECT id, kind, status, progress, result_ref, error_code, run_id,
                   created_by, created_at, started_at, finished_at
            FROM public.worker_jobs
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(job_id)},
    ).mappings().first()
    return _public_job(row2)


def run_gate_for_job(db: Session, run_id: UUID | str | None) -> str | None:
    """If run_id is set but missing or cancelled, return error_code to cancel the job.

    Does not create or recreate runs. Uses the in-memory run_id from claim so
    ON DELETE SET NULL on worker_jobs.run_id cannot hide a mid-job delete.
    """
    if not run_id:
        return None
    row = db.execute(
        text(
            """
            SELECT status FROM public.runs
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(run_id)},
    ).mappings().first()
    if not row:
        return "run_missing"
    if str(row["status"] or "") == "cancelled":
        return "run_cancelled"
    return None


def purge_old_jobs(
    db: Session,
    *,
    retention_days: int | None = None,
    batch_size: int | None = None,
) -> int:
    """Delete terminal jobs older than retention (batched)."""
    days = retention_days if retention_days is not None else job_retention_days()
    batch = batch_size if batch_size is not None else retention_batch_size()
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rows = db.execute(
        text(
            """
            DELETE FROM public.worker_jobs
            WHERE id IN (
              SELECT id FROM public.worker_jobs
              WHERE status IN ('succeeded', 'failed', 'cancelled', 'failed_interrupted')
                AND finished_at IS NOT NULL
                AND finished_at < CAST(:cutoff AS timestamptz)
              ORDER BY finished_at
              LIMIT :lim
            )
            RETURNING id
            """
        ),
        {"cutoff": cutoff.isoformat(), "lim": batch},
    ).fetchall()
    n = len(rows)
    if n:
        _log.info("worker_jobs_purged count=%s retention_days=%s", n, days)
    return n
