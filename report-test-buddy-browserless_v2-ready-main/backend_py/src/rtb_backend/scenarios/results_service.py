"""Scenario editor 7c — latest results VIEW, sync, delete execution log."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.browserless.kpis import flatten_stored_side, status_from_kpi_maps
from rtb_backend.errors import ApiError
from rtb_backend.runs.sanitize import (
    allowlist_summary,
    sanitize_payload,
    sanitize_text,
    screenshot_view,
)
from rtb_backend.scenarios.schemas import (
    HISTORY_DAYS_DEFAULT,
    HISTORY_DAYS_MAX,
    LATEST_RESULTS_DEFAULT,
    LATEST_RESULTS_MAX,
    LATEST_STATE_DEFAULT,
    LATEST_STATE_MAX,
    RESULT_JSON_MAX,
    ResultsSyncBody,
)
from rtb_backend.scenarios.service import _as_uuid, get_scenario_or_404


def _clamp(n: int, default: int, lo: int, hi: int) -> int:
    if n <= 0:
        return default
    return max(lo, min(hi, n))


def _json_size_ok(val: Any) -> bool:
    if val is None:
        return True
    blob = json.dumps(val, separators=(",", ":"), default=str)
    return len(blob.encode("utf-8")) <= RESULT_JSON_MAX


def _parse_jsonb(val: Any) -> Any:
    if isinstance(val, str):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return None
    return val


def _derived_result_status(row: Any) -> str:
    """Recompute pass/fail from stored payloads so history matches Runs/Latest."""
    stored = str(row.get("status") or "pending").lower()
    if stored in ("pass", "fail", "pending"):
        base = stored
    else:
        base = "pending"
    actual = _parse_jsonb(row.get("actual"))
    expected = _parse_jsonb(row.get("expected"))
    if not isinstance(actual, dict) and not isinstance(expected, dict):
        return base
    a = flatten_stored_side(actual if isinstance(actual, dict) else {})
    e = flatten_stored_side(expected if isinstance(expected, dict) else {})
    if not a and not e:
        return base
    return status_from_kpi_maps(a, e, scrape_failed=False)


def _result_meta(row: Any) -> dict[str, Any]:
    shot = screenshot_view(row.get("screenshot_url"))
    # Prefer derived comparison when payloads are present (history list).
    status = row.get("status")
    if "actual" in row.keys() or "expected" in row.keys():
        status = _derived_result_status(row)
    return {
        "id": str(row["id"]),
        "run_id": str(row["run_id"]) if row.get("run_id") else None,
        "scenario_id": str(row["scenario_id"]) if row.get("scenario_id") else None,
        "status": status,
        "created_at": row.get("created_at"),
        "has_analysis": bool(str(row.get("analysis") or "").strip()),
        **shot,
    }


def _result_full(row: Any) -> dict[str, Any]:
    out = _result_meta(row)
    out["analysis"] = sanitize_text(row.get("analysis"))
    out["actual"] = sanitize_payload(row.get("actual"))
    out["expected"] = sanitize_payload(row.get("expected"))
    out["diff"] = sanitize_payload(row.get("diff"))
    return out


def list_latest_results(
    db: Session,
    scenario_id: UUID,
    *,
    days: int = HISTORY_DAYS_DEFAULT,
    limit: int = LATEST_RESULTS_DEFAULT,
    offset: int = 0,
) -> dict[str, Any]:
    """Bounded history list — no large JSON payloads (E5/E6 VIEW)."""
    get_scenario_or_404(db, scenario_id)
    d = _clamp(int(days), HISTORY_DAYS_DEFAULT, 1, HISTORY_DAYS_MAX)
    lim = _clamp(int(limit), LATEST_RESULTS_DEFAULT, 1, LATEST_RESULTS_MAX)
    off = max(0, int(offset))
    params = {"sid": _as_uuid(scenario_id), "days": d, "limit": lim, "offset": off}
    total = int(
        db.execute(
            text(
                """
                SELECT count(*)::int FROM public.test_results
                WHERE scenario_id = CAST(:sid AS uuid)
                  AND created_at >= (now() - make_interval(days => :days))
                """
            ),
            params,
        ).scalar_one()
    )
    rows = db.execute(
        text(
            """
            SELECT id, run_id, scenario_id, status, created_at, analysis, screenshot_url,
                   actual, expected
            FROM public.test_results
            WHERE scenario_id = CAST(:sid AS uuid)
              AND created_at >= (now() - make_interval(days => :days))
            ORDER BY created_at DESC NULLS LAST, id ASC
            LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).mappings().all()
    return {
        "items": [_result_meta(r) for r in rows],
        "limit": lim,
        "offset": off,
        "total": total,
        "days": d,
        "truncated": total > off + lim,
    }


def list_latest_state(
    db: Session,
    scenario_id: UUID,
    *,
    limit: int = LATEST_STATE_DEFAULT,
) -> dict[str, Any]:
    """Newest results for per-combo pairing — light meta only."""
    get_scenario_or_404(db, scenario_id)
    lim = _clamp(int(limit), LATEST_STATE_DEFAULT, 1, LATEST_STATE_MAX)
    rows = db.execute(
        text(
            """
            SELECT id, run_id, scenario_id, status, created_at, analysis, screenshot_url
            FROM public.test_results
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY created_at DESC NULLS LAST, id ASC
            LIMIT :limit
            """
        ),
        {"sid": _as_uuid(scenario_id), "limit": lim},
    ).mappings().all()
    return {"items": [_result_meta(r) for r in rows], "limit": lim}


def get_scenario_result(
    db: Session, scenario_id: UUID, result_id: UUID
) -> dict[str, Any]:
    """Full sanitized payloads for one result belonging to this scenario."""
    get_scenario_or_404(db, scenario_id)
    row = db.execute(
        text(
            """
            SELECT id, run_id, scenario_id, status, created_at, analysis,
                   screenshot_url, actual, expected, diff
            FROM public.test_results
            WHERE id = CAST(:rid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            """
        ),
        {"rid": _as_uuid(result_id), "sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return _result_full(row)


def list_results_for_run(
    db: Session,
    scenario_id: UUID,
    run_id: UUID,
    *,
    limit: int = 200,
) -> dict[str, Any]:
    """T7: run-scoped results for persistWarehouseExpected via Python sync."""
    get_scenario_or_404(db, scenario_id)
    lim = _clamp(int(limit), 200, 1, LATEST_STATE_MAX)
    rows = db.execute(
        text(
            """
            SELECT id, run_id, scenario_id, status, created_at, analysis,
                   screenshot_url, actual, expected, diff
            FROM public.test_results
            WHERE scenario_id = CAST(:sid AS uuid)
              AND run_id = CAST(:run AS uuid)
            ORDER BY id ASC
            LIMIT :limit
            """
        ),
        {
            "sid": _as_uuid(scenario_id),
            "run": _as_uuid(run_id),
            "limit": lim,
        },
    ).mappings().all()
    return {"items": [_result_full(r) for r in rows], "limit": lim}


def _run_or_404(db: Session, run_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, status, summary
            FROM public.runs
            WHERE id = CAST(:id AS uuid)
            FOR UPDATE
            """
        ),
        {"id": _as_uuid(run_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return dict(row)


def _summarize_rows(rows: list[dict[str, Any]], expected_units: int) -> tuple[dict[str, Any], str]:
    """Parity with summarizeResultRows / outcomeCounts (pass/fail/pending)."""
    pass_n = fail_n = pending_n = 0
    for r in rows:
        st = str(r.get("status") or "").lower()
        if st in ("pass", "passed"):
            pass_n += 1
        elif st in ("fail", "failed"):
            fail_n += 1
        else:
            pending_n += 1
    while pass_n + fail_n + pending_n < expected_units:
        pending_n += 1
    summary = {
        "pass": pass_n,
        "fail": fail_n,
        "pending": pending_n,
        "total": pass_n + fail_n + pending_n,
    }
    status = "running" if pending_n else "completed"
    return summary, status


def sync_scenario_results(
    db: Session,
    scenario_id: UUID,
    body: ResultsSyncBody,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """E6: validate shape/size; only this scenario's test_results; one txn; update runs.summary."""
    get_scenario_or_404(db, scenario_id)
    run = _run_or_404(db, body.run_id)
    status = str(run.get("status") or "")
    if status in ("running", "cancelled"):
        raise ApiError(409, "run_not_syncable")

    if body.expected_status is not None and status != body.expected_status:
        raise ApiError(409, "run_changed")
    if body.expected_summary is not None:
        cur = run.get("summary") or {}
        if isinstance(cur, str):
            try:
                cur = json.loads(cur)
            except json.JSONDecodeError:
                cur = {}
        if cur != body.expected_summary:
            raise ApiError(409, "run_changed")

    updated = 0
    inserted = 0
    for row_in in body.rows:
        for field in (row_in.actual, row_in.expected, row_in.diff):
            if not _json_size_ok(field):
                raise ApiError(400, "invalid_input")
        actual_blob = (
            json.dumps(row_in.actual, separators=(",", ":"), default=str)
            if row_in.actual is not None
            else None
        )
        expected_blob = (
            json.dumps(row_in.expected, separators=(",", ":"), default=str)
            if row_in.expected is not None
            else None
        )
        diff_blob = (
            json.dumps(row_in.diff, separators=(",", ":"), default=str)
            if row_in.diff is not None
            else None
        )
        if row_in.id is not None:
            existing = db.execute(
                text(
                    """
                    SELECT id FROM public.test_results
                    WHERE id = CAST(:id AS uuid)
                      AND scenario_id = CAST(:sid AS uuid)
                      AND run_id = CAST(:run AS uuid)
                    FOR UPDATE
                    """
                ),
                {
                    "id": _as_uuid(row_in.id),
                    "sid": _as_uuid(scenario_id),
                    "run": _as_uuid(body.run_id),
                },
            ).first()
            if not existing:
                raise ApiError(404, "not_found")
            db.execute(
                text(
                    """
                    UPDATE public.test_results SET
                      status = :status,
                      actual = CAST(:actual AS jsonb),
                      expected = CAST(:expected AS jsonb),
                      diff = CAST(:diff AS jsonb),
                      analysis = :analysis
                    WHERE id = CAST(:id AS uuid)
                      AND scenario_id = CAST(:sid AS uuid)
                    """
                ),
                {
                    "id": _as_uuid(row_in.id),
                    "sid": _as_uuid(scenario_id),
                    "status": row_in.status,
                    "actual": actual_blob,
                    "expected": expected_blob,
                    "diff": diff_blob,
                    "analysis": row_in.analysis,
                },
            )
            updated += 1
        else:
            db.execute(
                text(
                    """
                    INSERT INTO public.test_results (
                      id, run_id, scenario_id, status, actual, expected, diff, analysis
                    ) VALUES (
                      gen_random_uuid(), CAST(:run AS uuid), CAST(:sid AS uuid),
                      :status, CAST(:actual AS jsonb), CAST(:expected AS jsonb),
                      CAST(:diff AS jsonb), :analysis
                    )
                    """
                ),
                {
                    "run": _as_uuid(body.run_id),
                    "sid": _as_uuid(scenario_id),
                    "status": row_in.status,
                    "actual": actual_blob,
                    "expected": expected_blob,
                    "diff": diff_blob,
                    "analysis": row_in.analysis,
                },
            )
            inserted += 1

    all_rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, status FROM public.test_results
                WHERE run_id = CAST(:run AS uuid)
                ORDER BY id
                """
            ),
            {"run": _as_uuid(body.run_id)},
        ).mappings().all()
    ]
    prev_summary = run.get("summary") or {}
    if isinstance(prev_summary, str):
        try:
            prev_summary = json.loads(prev_summary)
        except json.JSONDecodeError:
            prev_summary = {}
    if not isinstance(prev_summary, dict):
        prev_summary = {}
    expected_units = max(len(all_rows), int(prev_summary.get("total") or 0))
    summary_counts, new_status = _summarize_rows(all_rows, expected_units)
    merged = {**prev_summary, **summary_counts}
    cleaned = allowlist_summary(merged) or summary_counts

    updated_run = db.execute(
        text(
            """
            UPDATE public.runs
            SET status = :status,
                summary = CAST(:summary AS jsonb),
                finished_at = CASE WHEN :status = 'running' THEN NULL ELSE now() END
            WHERE id = CAST(:id AS uuid)
              AND status = :old_status
            RETURNING id, status, summary
            """
        ),
        {
            "id": _as_uuid(body.run_id),
            "status": new_status,
            "old_status": status,
            "summary": json.dumps(cleaned),
        },
    ).mappings().first()
    if not updated_run:
        raise ApiError(409, "run_changed")

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="results.sync",
        target_type="test_results",
        target_id=scenario_id,
        ip=ip,
        meta={
            "scenario_id": str(scenario_id),
            "run_id": str(body.run_id),
            "updated": updated,
            "inserted": inserted,
            "rows": len(body.rows),
        },
    )
    return {
        "run_id": str(body.run_id),
        "updated": updated,
        "inserted": inserted,
        "summary": cleaned,
        "status": new_status,
    }


def delete_result_preview(
    db: Session, scenario_id: UUID, result_id: UUID
) -> dict[str, Any]:
    get_scenario_or_404(db, scenario_id)
    row = db.execute(
        text(
            """
            SELECT id, run_id, status
            FROM public.test_results
            WHERE id = CAST(:rid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            """
        ),
        {"rid": _as_uuid(result_id), "sid": _as_uuid(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    run_id = row.get("run_id")
    remaining = 0
    runs_to_remove = 0
    if run_id:
        remaining = int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int FROM public.test_results
                    WHERE run_id = CAST(:run AS uuid) AND id <> CAST(:rid AS uuid)
                    """
                ),
                {"run": str(run_id), "rid": _as_uuid(result_id)},
            ).scalar_one()
        )
        runs_to_remove = 1 if remaining == 0 else 0
    return {
        "result_id": str(row["id"]),
        "run_id": str(run_id) if run_id else None,
        "results_to_remove": 1,
        "runs_to_remove": runs_to_remove,
        "remaining_on_run": remaining,
        "status": row.get("status"),
    }


def delete_scenario_result(
    db: Session,
    scenario_id: UUID,
    result_id: UUID,
    *,
    actor_user_id: UUID | str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """E5: delete only this scenario's result; remove run iff empty; one txn; audit."""
    get_scenario_or_404(db, scenario_id)
    preview = delete_result_preview(db, scenario_id, result_id)
    run_id = preview.get("run_id")

    deleted = db.execute(
        text(
            """
            DELETE FROM public.test_results
            WHERE id = CAST(:rid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            RETURNING id
            """
        ),
        {"rid": _as_uuid(result_id), "sid": _as_uuid(scenario_id)},
    ).first()
    if not deleted:
        raise ApiError(404, "not_found")

    run_deleted = False
    if run_id:
        remaining = int(
            db.execute(
                text(
                    "SELECT count(*)::int FROM public.test_results WHERE run_id = CAST(:run AS uuid)"
                ),
                {"run": run_id},
            ).scalar_one()
        )
        if remaining == 0:
            db.execute(
                text("DELETE FROM public.runs WHERE id = CAST(:run AS uuid)"),
                {"run": run_id},
            )
            run_deleted = True
        else:
            rem_rows = [
                dict(r)
                for r in db.execute(
                    text(
                        "SELECT status FROM public.test_results WHERE run_id = CAST(:run AS uuid)"
                    ),
                    {"run": run_id},
                ).mappings().all()
            ]
            summary, new_status = _summarize_rows(rem_rows, len(rem_rows))
            # FE used failed/running/completed; map fail>0 → failed for parity with deleteHistoryRow
            if summary["fail"] > 0:
                new_status = "failed"
            elif summary["pending"] > 0:
                new_status = "running"
            else:
                new_status = "completed"
            db.execute(
                text(
                    """
                    UPDATE public.runs
                    SET status = :status, summary = CAST(:summary AS jsonb)
                    WHERE id = CAST(:run AS uuid)
                    """
                ),
                {"run": run_id, "status": new_status, "summary": json.dumps(summary)},
            )

    write_admin_audit(
        db,
        actor_user_id=actor_user_id,
        action="results.delete_log",
        target_type="test_results",
        target_id=scenario_id,
        ip=ip,
        meta={
            "scenario_id": str(scenario_id),
            "result_id": str(result_id),
            "run_id": run_id,
            "results_deleted": 1,
            "runs_deleted": 1 if run_deleted else 0,
        },
    )
    return {
        "deleted": True,
        "result_id": str(result_id),
        "run_id": run_id,
        "runs_deleted": 1 if run_deleted else 0,
        "results_deleted": 1,
    }
