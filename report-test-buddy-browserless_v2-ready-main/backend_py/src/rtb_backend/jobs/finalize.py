"""#11c run finalization — CAS + recount + workstream parent rollup.

Parity with Deno agent-orchestrate L2896–2963 / finalize_workstream_report.
Cancel wins via ``WHERE status = 'running'``. Never logs secrets/SQL/rows.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.json_codec import json_dumps

_log = logging.getLogger("rtb.jobs.finalize")

_ACTIVE_JOB = ("queued", "running")
_PASS = frozenset({"pass", "passed"})
_CANCELLED = frozenset({"cancelled", "canceled"})
_PENDING = frozenset({"pending", ""})


def _summary_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            return dict(json.loads(raw))
        except json.JSONDecodeError:
            return {}
    return {}


def _advisory_keys(run_id: str) -> tuple[int, int]:
    digest = hashlib.sha256(f"finalize:{run_id}".encode("utf-8")).digest()
    return (
        int.from_bytes(digest[0:4], "big", signed=True),
        int.from_bytes(digest[4:8], "big", signed=True),
    )


def _recount(db: Session, run_id: str) -> dict[str, int]:
    """Count outcomes for finalize / workstream rollup.

    Uses the same derived pass/fail as Runs Checks and Run Detail — raw
    ``test_results.status`` can stay stale ``fail`` (e.g. trend_error sentinel
    ``\"None\"``) while payloads re-derive to pass, which incorrectly marked
    brand suites ``failed`` / ``comparison_failed``.
    """
    from rtb_backend.scenarios.assertion_specs import assertion_specs_for_scenarios
    from rtb_backend.scenarios.result_status import _derived_result_status

    rows = db.execute(
        text(
            """
            SELECT id::text AS id,
                   scenario_id::text AS scenario_id,
                   status, actual, expected
            FROM public.test_results
            WHERE run_id = CAST(:rid AS uuid)
            """
        ),
        {"rid": run_id},
    ).mappings().all()

    scenario_ids = sorted(
        {
            str(r["scenario_id"] or "").strip()
            for r in rows
            if str(r.get("scenario_id") or "").strip()
        }
    )
    specs = assertion_specs_for_scenarios(db, scenario_ids)

    pass_n = fail_n = cancelled_n = pending_n = 0
    for r in rows:
        stored = str(r.get("status") or "").strip().lower()
        if stored in _CANCELLED:
            cancelled_n += 1
            continue
        derived = _derived_result_status(
            r, assertion_spec=specs.get(str(r.get("scenario_id") or "").strip())
        )
        if derived == "pass":
            pass_n += 1
        elif derived == "pending":
            pending_n += 1
        elif derived == "fail":
            fail_n += 1
        elif stored in _PASS:
            pass_n += 1
        elif stored in _PENDING or stored == "":
            pending_n += 1
        else:
            # browserless_timeout / empty_extraction / other terminal fails
            fail_n += 1

    return {
        "pass": pass_n,
        "fail": fail_n,
        "cancelled": cancelled_n,
        "pending": pending_n,
        "total": len(rows),
    }


def _active_job_count(db: Session, run_id: str) -> int:
    return int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.worker_jobs
                WHERE run_id = CAST(:rid AS uuid)
                  AND status = ANY(CAST(:st AS text[]))
                """
            ),
            {"rid": run_id, "st": list(_ACTIVE_JOB)},
        ).scalar()
        or 0
    )


def _had_worker_lost(db: Session, run_id: str) -> bool:
    return bool(
        db.execute(
            text(
                """
                SELECT 1 FROM public.worker_jobs
                WHERE run_id = CAST(:rid AS uuid)
                  AND error_code = 'worker_lost'
                LIMIT 1
                """
            ),
            {"rid": run_id},
        ).first()
    )


def _decide_status(counts: dict[str, int], *, worker_lost: bool) -> str:
    """Lifecycle when every scenario has finished executing.

    pending→running; cancelled→cancelled; worker_lost→failed (incomplete).
    KPI/comparison fails stay in counts — lifecycle is still completed.
    """
    if counts["pending"] > 0:
        return "running"
    if worker_lost:
        return "failed"
    if counts["cancelled"] > 0:
        return "cancelled"
    return "completed"


def _bump_workstream_parent(
    db: Session,
    *,
    parent_run_id: str,
    report_id: str,
    child_status: str,
    counts: dict[str, int],
    account_error: str | None = None,
) -> None:
    """Parity with Deno finalizeChild / finalize_workstream_report (done >= child_count)."""
    k1, k2 = _advisory_keys(parent_run_id)
    db.execute(text("SELECT pg_advisory_xact_lock(:k1, :k2)"), {"k1": k1, "k2": k2})

    parent = db.execute(
        text(
            """
            SELECT id::text AS id, status, summary
            FROM public.runs
            WHERE id = CAST(:id AS uuid)
            FOR UPDATE
            """
        ),
        {"id": parent_run_id},
    ).mappings().first()
    if not parent or str(parent["status"] or "") != "running":
        return

    summary = _summary_dict(parent["summary"])
    reports = dict(summary.get("reports") or {})
    if report_id in reports:
        # Idempotent — already accounted
        return

    # Infra/incomplete only — KPI comparison fails do not fail the parent lifecycle.
    if account_error:
        child_error: str | None = account_error
        infra_error = True
    elif child_status == "cancelled" or int(counts.get("cancelled") or 0) > 0:
        child_error = "cancelled"
        infra_error = True
    elif child_status == "failed":
        child_error = "child_failed"
        infra_error = True
    elif int(counts.get("fail") or 0) > 0:
        child_error = "comparison_failed"
        infra_error = False
    else:
        child_error = None
        infra_error = False
    reports[report_id] = {
        "status": "error" if infra_error else "done",
        "pass": counts["pass"],
        "fail": counts["fail"] + counts["cancelled"],
        "error": child_error,
    }
    done = len(reports)
    child_count = int(summary.get("child_count") or 0)
    summary["reports"] = reports
    summary["done"] = done
    summary["pass"] = int(summary.get("pass") or 0) + counts["pass"]
    summary["fail"] = int(summary.get("fail") or 0) + counts["fail"] + counts["cancelled"]
    summary["total"] = int(summary.get("total") or 0) + counts["total"]

    if child_count > 0 and done >= child_count:
        infra_reports = sum(
            1 for r in reports.values() if isinstance(r, dict) and r.get("status") == "error"
        )
        new_status = "failed" if infra_reports > 0 else "completed"
        db.execute(
            text(
                """
                UPDATE public.runs
                SET status = :st,
                    finished_at = now(),
                    summary = CAST(:sum AS jsonb)
                WHERE id = CAST(:id AS uuid)
                  AND status = 'running'
                """
            ),
            {"id": parent_run_id, "st": new_status, "sum": json_dumps(summary)},
        )
        _log.info(
            "workstream_parent_finalized run_id=%s status=%s done=%s/%s",
            parent_run_id[:8],
            new_status,
            done,
            child_count,
        )
    else:
        db.execute(
            text(
                """
                UPDATE public.runs
                SET summary = CAST(:sum AS jsonb)
                WHERE id = CAST(:id AS uuid)
                  AND status = 'running'
                """
            ),
            {"id": parent_run_id, "sum": json_dumps(summary)},
        )


def finalize_run(db: Session, run_id: str | UUID | None) -> str | None:
    """Idempotent finalizer. Returns new status or None if no-op / still running.

    Advisory lock + CAS ``WHERE status='running'``. Stays running while any child
    job is queued/running. Cancel wins (no overwrite of cancelled).
    """
    if not run_id:
        return None
    rid = str(run_id)
    k1, k2 = _advisory_keys(rid)
    db.execute(text("SELECT pg_advisory_xact_lock(:k1, :k2)"), {"k1": k1, "k2": k2})

    run = db.execute(
        text(
            """
            SELECT id::text AS id, scope_type, scope_id::text AS scope_id,
                   status, summary
            FROM public.runs
            WHERE id = CAST(:id AS uuid)
            FOR UPDATE
            """
        ),
        {"id": rid},
    ).mappings().first()
    if not run:
        return None
    if str(run["status"] or "") != "running":
        return str(run["status"] or "")

    # Workstream parent: stay running until child report runs account (done >= child_count).
    # orchestrate_report jobs use parent run_id; must not finalize parent when they end.
    if str(run["scope_type"] or "") == "workstream":
        summary = _summary_dict(run["summary"])
        child_count = int(summary.get("child_count") or 0)
        done = int(summary.get("done") or 0)
        active_jobs = _active_job_count(db, rid)
        active_children = int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int FROM public.runs
                    WHERE status = 'running'
                      AND scope_type = 'report'
                      AND summary->>'parent_run_id' = :pid
                    """
                ),
                {"pid": rid},
            ).scalar()
            or 0
        )
        # Still expanding / executing children — keep parent running.
        if active_jobs > 0 or active_children > 0:
            summary["in_progress"] = True
            db.execute(
                text(
                    """
                    UPDATE public.runs
                    SET summary = CAST(:sum AS jsonb)
                    WHERE id = CAST(:id AS uuid) AND status = 'running'
                    """
                ),
                {"id": rid, "sum": json_dumps(summary)},
            )
            return "running"
        if child_count == 0:
            # Empty workstream — Deno L1350–1355 completed with zero counts
            db.execute(
                text(
                    """
                    UPDATE public.runs
                    SET status = 'completed', finished_at = now(),
                        summary = CAST(:sum AS jsonb)
                    WHERE id = CAST(:id AS uuid) AND status = 'running'
                    """
                ),
                {
                    "id": rid,
                    "sum": json_dumps(
                        {**summary, "in_progress": False, "pass": 0, "fail": 0, "total": 0}
                    ),
                },
            )
            return "completed"
        if done < child_count:
            # All jobs/children idle but rollup incomplete: orchestrate_report jobs
            # failed/cancelled without creating report runs (or never bumped `done`).
            # Close as failed so orphan_run_sweep cannot spin forever on this parent.
            missing = child_count - done
            summary["done"] = child_count
            summary["fail"] = int(summary.get("fail") or 0) + missing
            summary["in_progress"] = False
            summary["error"] = summary.get("error") or "workstream_children_incomplete"
            db.execute(
                text(
                    """
                    UPDATE public.runs
                    SET status = 'failed', finished_at = now(),
                        summary = CAST(:sum AS jsonb)
                    WHERE id = CAST(:id AS uuid) AND status = 'running'
                    """
                ),
                {"id": rid, "sum": json_dumps(summary)},
            )
            _log.info(
                "workstream_parent_incomplete run_id=%s done=%s/%s missing=%s",
                rid[:8],
                done,
                child_count,
                missing,
            )
            return "failed"
        # done >= child_count already applied by _bump_workstream_parent
        return str(run["status"] or "running")

    if _active_job_count(db, rid) > 0:
        # Keep running; refresh summary counts for UI poll
        counts = _recount(db, rid)
        summary = _summary_dict(run["summary"])
        summary.update(
            {
                "pass": counts["pass"],
                "fail": counts["fail"],
                "pending": counts["pending"],
                "cancelled": counts["cancelled"],
                "total": counts["total"],
                "in_progress": True,
            }
        )
        db.execute(
            text(
                """
                UPDATE public.runs
                SET summary = CAST(:sum AS jsonb)
                WHERE id = CAST(:id AS uuid) AND status = 'running'
                """
            ),
            {"id": rid, "sum": json_dumps(summary)},
        )
        return "running"

    counts = _recount(db, rid)
    worker_lost = _had_worker_lost(db, rid)
    new_status = _decide_status(counts, worker_lost=worker_lost)
    if new_status == "running":
        # pending rows but no active jobs — treat as failed incomplete
        new_status = "failed"

    summary = _summary_dict(run["summary"])
    summary.update(
        {
            "pass": counts["pass"],
            "fail": counts["fail"],
            "pending": counts["pending"],
            "cancelled": counts["cancelled"],
            "total": counts["total"],
            "in_progress": False,
        }
    )
    if worker_lost:
        summary["error"] = summary.get("error") or "worker_lost"
        summary["worker_reclaim"] = True

    row = db.execute(
        text(
            """
            UPDATE public.runs
            SET status = :st,
                finished_at = now(),
                summary = CAST(:sum AS jsonb)
            WHERE id = CAST(:id AS uuid)
              AND status = 'running'
            RETURNING status
            """
        ),
        {"id": rid, "st": new_status, "sum": json_dumps(summary)},
    ).mappings().first()
    if not row:
        # Cancel won the race
        return None

    final = str(row["status"])
    _log.info("finalize_run run_id=%s status=%s total=%s", rid[:8], final, counts["total"])

    # Workstream child report → parent rollup
    parent_id = summary.get("parent_run_id")
    if (
        parent_id
        and run["scope_type"] == "report"
        and run.get("scope_id")
    ):
        _bump_workstream_parent(
            db,
            parent_run_id=str(parent_id),
            report_id=str(run["scope_id"]),
            child_status=final,
            counts=counts,
        )
    return final


# Run statuses that end a run. Anything else (queued / pending / running / …) on a
# workstream child report run means the parent is still in progress.
TERMINAL_RUN_STATUSES = ("completed", "failed", "cancelled", "canceled")


def is_sweepable(row: Any) -> bool:
    """Pure orphan decision for one candidate (already has no active jobs).

    A workstream parent owns no jobs after expansion, so "no active jobs" alone is
    not orphan evidence: skip it while any child report run is non-terminal.
    """
    if str(row.get("scope_type") or "") == "workstream":
        return int(row.get("active_children") or 0) == 0
    return True


def sweep_orphan_running_runs(db: Session, *, limit: int = 100) -> int:
    """Finalize runs still ``running`` with no active child jobs (P5 orphan sweep).

    Workstream parents with non-terminal child report runs are not orphans (they
    finalize via ``_bump_workstream_parent``); they are swept only once no child
    job and no non-terminal child run remains.
    """
    rows = db.execute(
        text(
            """
            SELECT r.id::text AS id,
                   r.scope_type,
                   (
                     SELECT count(*)::int FROM public.runs c
                     WHERE r.scope_type = 'workstream'
                       AND c.scope_type = 'report'
                       AND c.summary->>'parent_run_id' = r.id::text
                       AND c.status IS NOT NULL
                       AND c.status <> ALL(CAST(:term AS text[]))
                   ) AS active_children
            FROM public.runs r
            WHERE r.status = 'running'
              AND NOT EXISTS (
                SELECT 1 FROM public.worker_jobs j
                WHERE j.run_id = r.id
                  AND j.status = ANY(CAST(:st AS text[]))
              )
            ORDER BY r.started_at ASC NULLS LAST
            LIMIT :lim
            """
        ),
        {"st": list(_ACTIVE_JOB), "term": list(TERMINAL_RUN_STATUSES), "lim": limit},
    ).mappings().all()
    n = 0
    for row in rows:
        if not is_sweepable(row):
            continue
        finalize_run(db, row["id"])
        n += 1
    if n:
        _log.info("orphan_run_sweep count=%s", n)
    return n


def persist_cancelled_unexecuted(db: Session, run_id: str) -> int:
    """Deno cancel path: leftover scenarios without rows → status cancelled (L2966–2997).

    Does not invent combo rows beyond one synthetic per scenario missing any result.
    """
    scenarios = db.execute(
        text(
            """
            SELECT s.id::text AS id, s.criticality
            FROM public.runs r
            JOIN public.scenarios s ON (
              (r.scope_type = 'scenario' AND s.id = r.scope_id)
              OR (r.scope_type = 'report' AND s.report_id = r.scope_id)
              OR (
                r.scope_type = 'workstream'
                AND s.report_id IN (
                  SELECT id FROM public.reports WHERE workstream_id = r.scope_id
                )
              )
            )
            WHERE r.id = CAST(:rid AS uuid)
              AND COALESCE(s.deferred, false) = false
              AND NOT EXISTS (
                SELECT 1 FROM public.test_results tr
                WHERE tr.run_id = r.id AND tr.scenario_id = s.id
              )
            """
        ),
        {"rid": run_id},
    ).mappings().all()
    n = 0
    for s in scenarios:
        crit = s.get("criticality") or "medium"
        db.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, diff,
                   criticality, severity, rank_score)
                VALUES (
                  gen_random_uuid(), CAST(:rid AS uuid), CAST(:sid AS uuid),
                  'cancelled',
                  CAST(:exp AS jsonb), CAST(:act AS jsonb),
                  CAST(:diff AS jsonb), :crit, :crit, NULL
                )
                """
            ),
            {
                "rid": run_id,
                "sid": s["id"],
                "exp": json_dumps(
                    {
                        "source": "none",
                        "error": "cancelled",
                        "unexecuted": True,
                        "values": {},
                    }
                ),
                "act": json_dumps(
                    {"error": "cancelled", "unexecuted": True, "values": {}}
                ),
                "diff": json_dumps(
                    {"failure_category": "cancelled", "error": "cancelled"}
                ),
                "crit": crit,
            },
        )
        n += 1
    return n
