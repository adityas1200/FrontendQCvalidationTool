from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.dashboard.service import escape_like
from rtb_backend.errors import ApiError
from rtb_backend.runs.sanitize import (
    allowlist_summary,
    sanitize_payload,
    sanitize_text,
    screenshot_view,
)

DEFAULT_RUNS_LIMIT = 100
MAX_RUNS_LIMIT = 200
DEFAULT_RESULTS_LIMIT = 500
MAX_RESULTS_LIMIT = 2000


def _clamp(n: int, default: int, lo: int, hi: int) -> int:
    if n < lo:
        return default
    return min(n, hi)


def _serialize_run(row: dict[str, Any], *, result_counts: dict[str, int] | None = None) -> dict[str, Any]:
    out = {
        "id": str(row["id"]),
        "scope_type": row.get("scope_type"),
        "scope_id": str(row["scope_id"]) if row.get("scope_id") else None,
        "trigger_source": row.get("trigger_source"),
        "status": row.get("status"),
        "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
        "summary": allowlist_summary(row.get("summary")),
    }
    if result_counts is not None:
        out["result_counts"] = result_counts
    return out


def _result_counts_sql(db: Session, run_ids: list[str]) -> dict[str, dict[str, int]]:
    if not run_ids:
        return {}
    rows = db.execute(
        text(
            """
            SELECT run_id::text AS run_id,
                   count(*)::int AS total,
                   count(*) FILTER (WHERE lower(status) = 'pass')::int AS pass,
                   count(*) FILTER (
                     WHERE lower(status) IN (
                       'fail','partial_extraction','auth_failure','browserless_timeout',
                       'cancelled','empty_extraction','error','failed'
                     )
                   )::int AS fail,
                   count(*) FILTER (
                     WHERE lower(COALESCE(status,'')) NOT IN (
                       'pass','fail','partial_extraction','auth_failure','browserless_timeout',
                       'cancelled','empty_extraction','error','failed'
                     )
                   )::int AS pending
            FROM public.test_results
            WHERE run_id = ANY(CAST(:ids AS uuid[]))
            GROUP BY run_id
            """
        ),
        {"ids": run_ids},
    ).mappings().all()
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        out[str(r["run_id"])] = {
            "pass": int(r["pass"] or 0),
            "fail": int(r["fail"] or 0),
            "pending": int(r["pending"] or 0),
            "total": int(r["total"] or 0),
        }
    for rid in run_ids:
        out.setdefault(rid, {"pass": 0, "fail": 0, "pending": 0, "total": 0})
    return out


def list_runs(
    db: Session,
    *,
    scope_type: str | None = None,
    scope_id: UUID | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = DEFAULT_RUNS_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    st = (scope_type or "").strip().lower() or None
    has_st = st is not None
    has_sid = scope_id is not None
    if has_st ^ has_sid:
        raise ApiError(400, "invalid_input")
    if has_st and st not in ("report", "workstream", "scenario"):
        raise ApiError(400, "invalid_input")

    lim = _clamp(int(limit), DEFAULT_RUNS_LIMIT, 1, MAX_RUNS_LIMIT)
    off = max(0, int(offset))
    q_raw = (q or "").strip()
    q_like = f"%{escape_like(q_raw)}%" if q_raw else None
    status_f = (status or "").strip().lower() or None
    params: dict[str, Any] = {
        "st": st,
        "sid": str(scope_id) if scope_id else None,
        "status": status_f,
        "q": q_raw or None,
        "q_like": q_like,
        "limit": lim,
        "offset": off,
    }

    where = [
        "(CAST(:st AS text) IS NULL OR (scope_type = CAST(:st AS text) AND scope_id = CAST(:sid AS uuid)))",
        "(CAST(:status AS text) IS NULL OR lower(status) = CAST(:status AS text))",
        """(
          CAST(:q AS text) IS NULL OR CAST(:q AS text) = ''
          OR id::text ILIKE CAST(:q_like AS text) ESCAPE '\\'
          OR COALESCE(trigger_source,'') ILIKE CAST(:q_like AS text) ESCAPE '\\'
        )""",
    ]
    where_sql = " AND ".join(where)

    total = int(
        db.execute(
            text(f"SELECT count(*)::int FROM public.runs WHERE {where_sql}"),
            params,
        ).scalar_one()
    )
    items_raw = [
        dict(r)
        for r in db.execute(
            text(
                f"""
                SELECT id, scope_type, scope_id, trigger_source, status,
                       started_at, finished_at, summary
                FROM public.runs
                WHERE {where_sql}
                ORDER BY started_at DESC NULLS LAST, id ASC
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        ).mappings().all()
    ]
    ids = [str(r["id"]) for r in items_raw]
    counts = _result_counts_sql(db, ids)
    items = [
        _serialize_run(r, result_counts=counts.get(str(r["id"])))
        for r in items_raw
    ]
    return {
        "items": items,
        "limit": lim,
        "offset": off,
        "total": total,
        "truncated": total > off + lim,
        "scope_type": st,
        "scope_id": str(scope_id) if scope_id else None,
    }


def get_run(db: Session, run_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, scope_type, scope_id, trigger_source, status,
                   started_at, finished_at, summary
            FROM public.runs WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(run_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    counts = _result_counts_sql(db, [str(run_id)]).get(str(run_id))
    return _serialize_run(dict(row), result_counts=counts)


def run_progress(db: Session, run_id: UUID) -> dict[str, Any]:
    run = get_run(db, run_id)
    counts = run.get("result_counts") or {}
    summary = run.get("summary") or {}
    return {
        "id": run["id"],
        "status": run["status"],
        "finished_at": run.get("finished_at"),
        "summary_counts": {
            "pass": summary.get("pass"),
            "fail": summary.get("fail"),
            "pending": summary.get("pending"),
            "total": summary.get("total"),
        },
        "result_counts_by_status": counts,
        "updated_at": run.get("finished_at") or run.get("started_at"),
    }


def list_run_results(
    db: Session,
    run_id: UUID,
    *,
    limit: int = DEFAULT_RESULTS_LIMIT,
    offset: int = 0,
    include_payloads: bool = False,
) -> dict[str, Any]:
    get_run(db, run_id)
    lim = _clamp(int(limit), DEFAULT_RESULTS_LIMIT, 1, MAX_RESULTS_LIMIT)
    off = max(0, int(offset))
    params = {"rid": str(run_id), "limit": lim, "offset": off}
    total = int(
        db.execute(
            text(
                "SELECT count(*)::int FROM public.test_results WHERE run_id = CAST(:rid AS uuid)"
            ),
            params,
        ).scalar_one()
    )
    cols = """
        tr.id, tr.run_id, tr.scenario_id, tr.status, tr.criticality, tr.severity,
        tr.healing_status, tr.created_at, tr.analysis, tr.screenshot_url,
        s.title AS scenario_title, s.type AS scenario_type, s.report_id,
        rep.name AS report_name, rep.workstream_id,
        w.name AS workstream_name
    """
    if include_payloads:
        cols += ", tr.actual, tr.expected, tr.diff, tr.healing_proposal"
    rows = db.execute(
        text(
            f"""
            SELECT {cols}
            FROM public.test_results tr
            LEFT JOIN public.scenarios s ON s.id = tr.scenario_id
            LEFT JOIN public.reports rep ON rep.id = s.report_id
            LEFT JOIN public.workstreams w ON w.id = rep.workstream_id
            WHERE tr.run_id = CAST(:rid AS uuid)
            ORDER BY tr.created_at DESC NULLS LAST, tr.id ASC
            LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).mappings().all()
    items = []
    for r in rows:
        shot = screenshot_view(r.get("screenshot_url"))
        item: dict[str, Any] = {
            "id": str(r["id"]),
            "run_id": str(r["run_id"]),
            "scenario_id": str(r["scenario_id"]) if r.get("scenario_id") else None,
            "scenario_title": r.get("scenario_title"),
            "scenario_type": r.get("scenario_type"),
            "report_id": str(r["report_id"]) if r.get("report_id") else None,
            "report_name": r.get("report_name"),
            "workstream_id": str(r["workstream_id"]) if r.get("workstream_id") else None,
            "workstream_name": r.get("workstream_name"),
            "status": r.get("status"),
            "criticality": r.get("criticality"),
            "severity": r.get("severity"),
            "healing_status": r.get("healing_status"),
            "created_at": r.get("created_at"),
            "has_analysis": bool(str(r.get("analysis") or "").strip()),
            **shot,
        }
        if include_payloads:
            item["analysis"] = sanitize_text(r.get("analysis"))
            item["actual"] = sanitize_payload(r.get("actual"))
            item["expected"] = sanitize_payload(r.get("expected"))
            item["diff"] = sanitize_payload(r.get("diff"))
            item["healing_proposal"] = sanitize_payload(r.get("healing_proposal"))
        items.append(item)
    return {
        "items": items,
        "limit": lim,
        "offset": off,
        "total": total,
        "truncated": total > off + lim,
    }


def get_run_result(db: Session, run_id: UUID, result_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT tr.id, tr.run_id, tr.scenario_id, tr.status, tr.criticality, tr.severity,
                   tr.healing_status, tr.healing_proposal, tr.created_at, tr.analysis,
                   tr.screenshot_url, tr.actual, tr.expected, tr.diff,
                   s.title AS scenario_title, s.type AS scenario_type, s.report_id,
                   rep.name AS report_name, rep.workstream_id,
                   w.name AS workstream_name
            FROM public.test_results tr
            LEFT JOIN public.scenarios s ON s.id = tr.scenario_id
            LEFT JOIN public.reports rep ON rep.id = s.report_id
            LEFT JOIN public.workstreams w ON w.id = rep.workstream_id
            WHERE tr.id = CAST(:id AS uuid) AND tr.run_id = CAST(:rid AS uuid)
            """
        ),
        {"id": str(result_id), "rid": str(run_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    shot = screenshot_view(row.get("screenshot_url"))
    return {
        "id": str(row["id"]),
        "run_id": str(row["run_id"]),
        "scenario_id": str(row["scenario_id"]) if row.get("scenario_id") else None,
        "scenario_title": row.get("scenario_title"),
        "scenario_type": row.get("scenario_type"),
        "report_id": str(row["report_id"]) if row.get("report_id") else None,
        "report_name": row.get("report_name"),
        "workstream_id": str(row["workstream_id"]) if row.get("workstream_id") else None,
        "workstream_name": row.get("workstream_name"),
        "status": row.get("status"),
        "criticality": row.get("criticality"),
        "severity": row.get("severity"),
        "healing_status": row.get("healing_status"),
        "created_at": row.get("created_at"),
        "has_analysis": bool(str(row.get("analysis") or "").strip()),
        "analysis": sanitize_text(row.get("analysis")),
        "actual": sanitize_payload(row.get("actual")),
        "expected": sanitize_payload(row.get("expected")),
        "diff": sanitize_payload(row.get("diff")),
        "healing_proposal": sanitize_payload(row.get("healing_proposal")),
        **shot,
    }


_SCOPE_SCENARIO_FORBIDDEN_KEYS = frozenset(
    {
        "password", "password_hash", "password_secret_ref", "api_key_secret_ref",
        "token_secret_ref", "ws_endpoint_secret_ref", "secret_ref", "secret",
    }
)


def _assert_scope_scenarios_safe(value: Any) -> None:
    """Defense-in-depth: this read response must never grow secret-bearing fields."""
    if isinstance(value, dict):
        for key, nested in value.items():
            low = str(key).lower()
            if low in _SCOPE_SCENARIO_FORBIDDEN_KEYS or low.endswith("_secret_ref"):
                raise ApiError(500, "secret_leak_prevented")
            _assert_scope_scenarios_safe(nested)
    elif isinstance(value, list):
        for nested in value:
            _assert_scope_scenarios_safe(nested)


def list_run_scope_scenarios(db: Session, run_id: UUID) -> dict[str, Any]:
    """Deno RunDetail pending-stub source for scenario/report/workstream runs.

    This is read-only display metadata, not persisted pending ``test_results`` rows.
    Deno orchestrator scope types are exactly scenario, report and workstream.
    """
    run = db.execute(
        text("SELECT id, scope_type, scope_id FROM public.runs WHERE id = CAST(:id AS uuid)"),
        {"id": str(run_id)},
    ).mappings().first()
    if not run:
        raise ApiError(404, "not_found")
    scope_type = str(run.get("scope_type") or "")
    scope_id = str(run.get("scope_id") or "")
    if scope_type not in ("scenario", "report", "workstream") or not scope_id:
        raise ApiError(400, "unsupported_scope_type")

    scope_where = {
        "scenario": "s.id = CAST(:scope_id AS uuid)",
        "report": "s.report_id = CAST(:scope_id AS uuid)",
        "workstream": "r.workstream_id = CAST(:scope_id AS uuid)",
    }[scope_type]
    rows = [
        dict(row)
        for row in db.execute(
            text(
                f"""
                SELECT s.id, s.title, s.type, s.criticality, s.report_id,
                       r.id AS report_id_join, r.name AS report_name, r.workstream_id,
                       w.id AS workstream_id_join, w.name AS workstream_name
                FROM public.scenarios s
                JOIN public.reports r ON r.id = s.report_id
                LEFT JOIN public.workstreams w ON w.id = r.workstream_id
                WHERE {scope_where} AND COALESCE(s.deferred, false) = false
                ORDER BY COALESCE(w.name, ''), r.name, s.title, s.id
                """
            ),
            {"scope_id": scope_id},
        ).mappings().all()
    ]
    items = [
        {
            "id": str(row["id"]),
            "title": row["title"],
            "type": row["type"],
            "criticality": row["criticality"],
            "report_id": str(row["report_id"]),
            "report": {
                "id": str(row["report_id_join"]),
                "name": row["report_name"],
                "workstream_id": str(row["workstream_id"]) if row.get("workstream_id") else None,
            },
            "workstream": (
                {"id": str(row["workstream_id_join"]), "name": row["workstream_name"]}
                if row.get("workstream_id_join")
                else None
            ),
        }
        for row in rows
    ]
    out = {"run_id": str(run["id"]), "scope_type": scope_type, "items": items}
    _assert_scope_scenarios_safe(out)
    return out


def execution_locks(db: Session) -> dict[str, Any]:
    """Running scopes for badges (replaces supabase useExecutionLocks in rtb)."""
    active = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scope_type, scope_id
                FROM public.runs
                WHERE status = 'running'
                ORDER BY started_at DESC NULLS LAST
                LIMIT 1000
                """
            )
        ).mappings().all()
    ]
    for r in active:
        r["id"] = str(r["id"])
        if r.get("scope_id"):
            r["scope_id"] = str(r["scope_id"])

    scenario_ids = [
        r["scope_id"]
        for r in active
        if r.get("scope_type") == "scenario" and r.get("scope_id")
    ]
    scenario_report: dict[str, str] = {}
    if scenario_ids:
        for row in db.execute(
            text(
                """
                SELECT id::text AS id, report_id::text AS report_id
                FROM public.scenarios
                WHERE id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            {"ids": scenario_ids},
        ).mappings().all():
            if row.get("report_id"):
                scenario_report[str(row["id"])] = str(row["report_id"])

    report_ids = {
        r["scope_id"]
        for r in active
        if r.get("scope_type") == "report" and r.get("scope_id")
    }
    report_ids.update(scenario_report.values())
    report_workstream: dict[str, str] = {}
    if report_ids:
        for row in db.execute(
            text(
                """
                SELECT id::text AS id, workstream_id::text AS workstream_id
                FROM public.reports
                WHERE id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            {"ids": list(report_ids)},
        ).mappings().all():
            if row.get("workstream_id"):
                report_workstream[str(row["id"])] = str(row["workstream_id"])

    return {
        "activeRuns": active,
        "scenarioReport": scenario_report,
        "reportWorkstream": report_workstream,
    }
