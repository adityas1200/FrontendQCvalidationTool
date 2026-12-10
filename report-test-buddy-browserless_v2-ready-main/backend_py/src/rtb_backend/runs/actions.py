"""Run / scenario / analysis ACTIONS for Tests + Runs UI."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.errors import ApiError
from rtb_backend.runs.sanitize import allowlist_summary

# Live demo/seed statuses: pending, running, completed, failed, cancelled.
# 'queued' is not written anywhere today — do not treat as cancellable.
CANCELABLE_STATUSES = ("running",)

ANALYSIS_MAX_CHARS = 100 * 1024  # ≥100 KB; seed max observed ~37 chars


def _fk_on_delete(db: Session, table: str, constraint: str) -> str | None:
    row = db.execute(
        text(
            """
            SELECT delete_rule
            FROM information_schema.referential_constraints
            WHERE constraint_schema = 'public' AND constraint_name = :name
            """
        ),
        {"name": constraint},
    ).first()
    return str(row[0]) if row else None


def delete_preview(db: Session, run_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, status
            FROM public.runs
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(run_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    counts = db.execute(
        text(
            """
            SELECT
              count(*)::int AS total,
              count(*) FILTER (WHERE lower(coalesce(status,'')) IN ('pass','passed'))::int AS pass,
              count(*) FILTER (WHERE lower(coalesce(status,'')) IN ('fail','failed'))::int AS fail,
              count(*) FILTER (
                WHERE lower(coalesce(status,'')) NOT IN ('pass','passed','fail','failed')
              )::int AS pending
            FROM public.test_results
            WHERE run_id = CAST(:id AS uuid)
            """
        ),
        {"id": str(run_id)},
    ).mappings().one()
    status = str(row["status"] or "")
    active = status in CANCELABLE_STATUSES
    return {
        "run_id": str(row["id"]),
        "status": status,
        "can_delete": not active,
        "blocking_reason": "run_active" if active else None,
        "result_counts": {
            "pass": int(counts["pass"]),
            "fail": int(counts["fail"]),
            "pending": int(counts["pending"]),
            "total": int(counts["total"]),
        },
    }


def cancel_run(
    db: Session,
    run_id: UUID,
    *,
    cancelled_from: str = "runs_ui",
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    src = (cancelled_from or "runs_ui").strip()[:64] or "runs_ui"
    merge = {"cancelled": True, "in_progress": False, "cancelled_from": src}
    row = db.execute(
        text(
            """
            UPDATE public.runs
            SET status = 'cancelled',
                finished_at = now(),
                summary = COALESCE(summary, '{}'::jsonb) || CAST(:sum AS jsonb)
            WHERE id = CAST(:id AS uuid)
              AND status = ANY(CAST(:statuses AS text[]))
            RETURNING id, status, finished_at, summary
            """
        ),
        {
            "id": str(run_id),
            "sum": json.dumps(merge),
            "statuses": list(CANCELABLE_STATUSES),
        },
    ).mappings().first()
    if not row:
        exists = db.execute(
            text("SELECT status FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": str(run_id)},
        ).scalar()
        if exists is None:
            raise ApiError(404, "not_found")
        raise ApiError(409, "not_running")

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="run.cancel",
        target_type="run",
        target_id=run_id,
        ip=ip,
        meta={"run_id": str(run_id), "cancelled_from": src, "from_status": "running"},
    )
    return {
        "id": str(row["id"]),
        "status": row["status"],
        "finished_at": row["finished_at"],
        "summary": allowlist_summary(row["summary"]),
    }


def delete_run(
    db: Session,
    run_id: UUID,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, status FROM public.runs WHERE id = CAST(:id AS uuid)
            FOR UPDATE
            """
        ),
        {"id": str(run_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    if str(row["status"] or "") in CANCELABLE_STATUSES:
        raise ApiError(409, "run_active")

    # db/rds 05: test_results.run_id → runs ON DELETE CASCADE;
    # operator_notes.test_result_id → test_results ON DELETE CASCADE.
    # Still delete children explicitly so missing FKs cannot leave orphans.
    tr_rule = _fk_on_delete(db, "test_results", "test_results_run_id_fkey")
    on_rule = _fk_on_delete(db, "operator_notes", "operator_notes_test_result_id_fkey")
    _ = (tr_rule, on_rule)  # documented for operators / tests

    db.execute(
        text(
            """
            DELETE FROM public.operator_notes
            WHERE test_result_id IN (
              SELECT id FROM public.test_results WHERE run_id = CAST(:id AS uuid)
            )
            """
        ),
        {"id": str(run_id)},
    )
    db.execute(
        text(
            "DELETE FROM public.test_results WHERE run_id = CAST(:id AS uuid)"
        ),
        {"id": str(run_id)},
    )
    db.execute(
        text("DELETE FROM public.runs WHERE id = CAST(:id AS uuid)"),
        {"id": str(run_id)},
    )
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="run.delete",
        target_type="run",
        target_id=run_id,
        ip=ip,
        meta={"run_id": str(run_id)},
    )
    return {"deleted": True, "id": str(run_id)}


def defer_scenario(
    db: Session,
    scenario_id: UUID,
    *,
    write_note_memory: bool,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            UPDATE public.scenarios
            SET deferred = true
            WHERE id = CAST(:id AS uuid)
            RETURNING id, deferred
            """
        ),
        {"id": str(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")

    note_id = None
    if write_note_memory:
        # Today's Status-card behaviour: every defer inserts another note_memory row.
        note_id = db.execute(
            text(
                """
                INSERT INTO public.note_memory
                  (id, scenario_id, signature, decision, reason, weight)
                VALUES (
                  gen_random_uuid(), CAST(:sid AS uuid),
                  'ignore_future', 'ignore_future',
                  'Deferred from results view', 2
                )
                RETURNING id
                """
            ),
            {"sid": str(scenario_id)},
        ).scalar_one()

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="scenario.defer",
        target_type="scenario",
        target_id=scenario_id,
        ip=ip,
        meta={
            "scenario_id": str(scenario_id),
            "write_note_memory": write_note_memory,
            "note_memory_id": str(note_id) if note_id else None,
        },
    )
    return {"id": str(row["id"]), "deferred": True}


def restore_scenario(
    db: Session,
    scenario_id: UUID,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            UPDATE public.scenarios
            SET deferred = false
            WHERE id = CAST(:id AS uuid)
            RETURNING id, deferred
            """
        ),
        {"id": str(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="scenario.restore",
        target_type="scenario",
        target_id=scenario_id,
        ip=ip,
        meta={"scenario_id": str(scenario_id)},
    )
    return {"id": str(row["id"]), "deferred": False}


def save_analysis(
    db: Session,
    result_id: UUID,
    analysis: str,
    *,
    write_operator_note: bool,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    # Match FE RcaEditor: empty/whitespace is a no-op on client; API rejects.
    if not isinstance(analysis, str) or not analysis.strip():
        raise ApiError(400, "invalid_input")
    if len(analysis) > ANALYSIS_MAX_CHARS:
        raise ApiError(400, "invalid_input")

    row = db.execute(
        text(
            """
            UPDATE public.test_results
            SET analysis = :body
            WHERE id = CAST(:id AS uuid)
            RETURNING id, scenario_id, analysis
            """
        ),
        {"id": str(result_id), "body": analysis},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")

    note_id = None
    if write_operator_note:
        if row["scenario_id"] is None:
            note_id = db.execute(
                text(
                    """
                    INSERT INTO public.operator_notes
                      (id, test_result_id, scenario_id, note_type, body)
                    VALUES (
                      gen_random_uuid(), CAST(:tr AS uuid), NULL,
                      'rca_update', :body
                    )
                    RETURNING id
                    """
                ),
                {"tr": str(result_id), "body": analysis},
            ).scalar_one()
        else:
            note_id = db.execute(
                text(
                    """
                    INSERT INTO public.operator_notes
                      (id, test_result_id, scenario_id, note_type, body)
                    VALUES (
                      gen_random_uuid(), CAST(:tr AS uuid), CAST(:sid AS uuid),
                      'rca_update', :body
                    )
                    RETURNING id
                    """
                ),
                {
                    "tr": str(result_id),
                    "sid": str(row["scenario_id"]),
                    "body": analysis,
                },
            ).scalar_one()

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="test_result.analysis_update",
        target_type="test_result",
        target_id=result_id,
        ip=ip,
        meta={
            "test_result_id": str(result_id),
            "scenario_id": str(row["scenario_id"]) if row["scenario_id"] else None,
            "analysis_len": len(analysis),
            "write_operator_note": write_operator_note,
            "operator_note_id": str(note_id) if note_id else None,
        },
    )
    return {
        "id": str(row["id"]),
        "has_analysis": True,
        "analysis_len": len(analysis),
    }
