from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.dashboard.combo import (
    distinct_latest_per_combo,
    pair_combos_with_results,
    scenario_overall_status,
)
from rtb_backend.dashboard.service import escape_like
from rtb_backend.errors import ApiError
from rtb_backend.runs.sanitize import sanitize_payload, sanitize_text, screenshot_view

DEFAULT_STATUS_LIMIT = 500
MAX_STATUS_LIMIT = 2000
DEFAULT_HISTORY_LIMIT = 50
MAX_HISTORY_LIMIT = 200


def _clamp(n: int, default: int, lo: int, hi: int) -> int:
    if n < lo:
        return default
    return min(n, hi)


def list_status(
    db: Session,
    *,
    q: str | None = None,
    workstream_id: UUID | None = None,
    criticality: str | None = None,
    status: str | None = None,
    include_deferred: bool = True,
    limit: int = DEFAULT_STATUS_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    lim = _clamp(int(limit), DEFAULT_STATUS_LIMIT, 1, MAX_STATUS_LIMIT)
    off = max(0, int(offset))
    q_raw = (q or "").strip()
    q_like = f"%{escape_like(q_raw)}%" if q_raw else None
    crit = (criticality or "").strip().lower() or None
    status_f = (status or "").strip().lower() or None
    if status_f and status_f not in ("pass", "fail", "pending", "ran", "all"):
        raise ApiError(400, "invalid_input")
    if status_f == "all":
        status_f = None

    params: dict[str, Any] = {
        "ws": str(workstream_id) if workstream_id else None,
        "q": q_raw or None,
        "q_like": q_like,
        "crit": crit,
        "include_deferred": include_deferred,
        "limit": lim,
        "offset": off,
    }

    base_where = """
        (CAST(:include_deferred AS boolean) OR COALESCE(s.deferred, false) = false)
        AND (CAST(:ws AS uuid) IS NULL OR r.workstream_id = CAST(:ws AS uuid))
        AND (CAST(:crit AS text) IS NULL OR lower(COALESCE(s.criticality,'')) = CAST(:crit AS text))
        AND (
          CAST(:q AS text) IS NULL OR CAST(:q AS text) = ''
          OR s.title ILIKE CAST(:q_like AS text) ESCAPE '\\'
          OR COALESCE(r.name,'') ILIKE CAST(:q_like AS text) ESCAPE '\\'
          OR COALESCE(w.name,'') ILIKE CAST(:q_like AS text) ESCAPE '\\'
        )
    """

    # Fetch a wider page when status filter needs overall computation, then filter.
    fetch_limit = lim if not status_f else min(MAX_STATUS_LIMIT, max(lim * 5, lim + off + 200))
    fetch_offset = 0 if status_f else off
    params_fetch = {**params, "limit": fetch_limit, "offset": fetch_offset}

    rows = [
        dict(r)
        for r in db.execute(
            text(
                f"""
                SELECT s.id, s.title, s.type, s.criticality, s.deferred, s.status,
                       s.report_id, s.created_at,
                       r.name AS report_name, r.workstream_id,
                       w.name AS workstream_name
                FROM public.scenarios s
                LEFT JOIN public.reports r ON r.id = s.report_id
                LEFT JOIN public.workstreams w ON w.id = r.workstream_id
                WHERE {base_where}
                ORDER BY s.created_at DESC NULLS LAST, s.id ASC
                LIMIT :limit OFFSET :offset
                """
            ),
            params_fetch,
        ).mappings().all()
    ]

    total_unfiltered = int(
        db.execute(
            text(
                f"""
                SELECT count(*)::int
                FROM public.scenarios s
                LEFT JOIN public.reports r ON r.id = s.report_id
                LEFT JOIN public.workstreams w ON w.id = r.workstream_id
                WHERE {base_where}
                """
            ),
            params,
        ).scalar_one()
    )

    sids = [str(r["id"]) for r in rows]
    overall_by_sid = _overall_for_scenarios(db, sids) if sids else {}

    items = []
    for r in rows:
        sid = str(r["id"])
        overall = overall_by_sid.get(sid, "pending")
        if status_f == "ran" and overall == "pending":
            continue
        if status_f in ("pass", "fail", "pending") and overall != status_f:
            continue
        items.append(
            {
                "id": sid,
                "title": r.get("title"),
                "type": r.get("type"),
                "criticality": r.get("criticality"),
                "deferred": bool(r.get("deferred")),
                "status": r.get("status"),
                "report_id": str(r["report_id"]) if r.get("report_id") else None,
                "report_name": r.get("report_name"),
                "workstream_id": str(r["workstream_id"]) if r.get("workstream_id") else None,
                "workstream_name": r.get("workstream_name"),
                "created_at": r.get("created_at"),
                "overall_status": overall,
            }
        )

    if status_f:
        total = len(items)
        page = items[off : off + lim]
        truncated = total > off + lim
        return {
            "items": page,
            "limit": lim,
            "offset": off,
            "total": total,
            "truncated": truncated,
            "status_filter": status_f,
        }

    return {
        "items": items,
        "limit": lim,
        "offset": off,
        "total": total_unfiltered,
        "truncated": total_unfiltered > off + lim,
        "status_filter": None,
    }


def _overall_for_scenarios(db: Session, scenario_ids: list[str]) -> dict[str, str]:
    if not scenario_ids:
        return {}
    results = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, status, actual, expected, diff, created_at
                FROM public.test_results
                WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                ORDER BY created_at DESC NULLS LAST, id DESC
                """
            ),
            {"ids": scenario_ids},
        ).mappings().all()
    ]
    for r in results:
        r["id"] = str(r["id"])
        r["scenario_id"] = str(r["scenario_id"]) if r.get("scenario_id") else None

    latest_per = distinct_latest_per_combo(results)

    combos_rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, label, filters
                FROM public.scenario_filter_matrix
                WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                ORDER BY created_at ASC NULLS LAST, id ASC
                """
            ),
            {"ids": scenario_ids},
        ).mappings().all()
    ]
    combos_by: dict[str, list[dict[str, Any]]] = {sid: [] for sid in scenario_ids}
    for c in combos_rows:
        sid = str(c["scenario_id"])
        c["id"] = str(c["id"])
        c["scenario_id"] = sid
        combos_by.setdefault(sid, []).append(c)

    out: dict[str, str] = {}
    for sid in scenario_ids:
        out[sid] = scenario_overall_status(
            latest_per.get(sid) or [],
            combos_by.get(sid) or [],
        )
    return out


def scenario_combos(db: Session, scenario_id: UUID) -> dict[str, Any]:
    sc = db.execute(
        text(
            """
            SELECT id, title, report_id FROM public.scenarios
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(scenario_id)},
    ).mappings().first()
    if not sc:
        raise ApiError(404, "not_found")

    combos = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, label, filters FROM public.scenario_filter_matrix
                WHERE scenario_id = CAST(:id AS uuid)
                ORDER BY created_at ASC NULLS LAST, id ASC
                """
            ),
            {"id": str(scenario_id)},
        ).mappings().all()
    ]
    for c in combos:
        c["id"] = str(c["id"])

    results = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, status, actual, expected, diff, created_at,
                       criticality, severity, analysis, screenshot_url
                FROM public.test_results
                WHERE scenario_id = CAST(:id AS uuid)
                ORDER BY created_at DESC NULLS LAST, id DESC
                """
            ),
            {"id": str(scenario_id)},
        ).mappings().all()
    ]
    for r in results:
        r["id"] = str(r["id"])
        r["scenario_id"] = str(r["scenario_id"]) if r.get("scenario_id") else None

    latest = distinct_latest_per_combo(results).get(str(scenario_id), [])
    pairs = pair_combos_with_results(combos, latest)
    overall = scenario_overall_status(latest, combos)

    out_pairs = []
    for p in pairs:
        result = p.get("result")
        meta = None
        if result:
            shot = screenshot_view(result.get("screenshot_url"))
            meta = {
                "id": str(result["id"]),
                "status": result.get("status"),
                "created_at": result.get("created_at"),
                "criticality": result.get("criticality"),
                "severity": result.get("severity"),
                "has_analysis": bool(str(result.get("analysis") or "").strip()),
                **shot,
            }
        out_pairs.append(
            {
                "label": p.get("label"),
                "comboId": p.get("comboId"),
                "result": meta,
            }
        )
    return {
        "scenario_id": str(scenario_id),
        "combos": out_pairs,
        "overall_status": overall,
    }


def scenario_history(
    db: Session,
    scenario_id: UUID,
    *,
    limit: int = DEFAULT_HISTORY_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    exists = db.execute(
        text("SELECT 1 FROM public.scenarios WHERE id = CAST(:id AS uuid)"),
        {"id": str(scenario_id)},
    ).first()
    if not exists:
        raise ApiError(404, "not_found")
    lim = _clamp(int(limit), DEFAULT_HISTORY_LIMIT, 1, MAX_HISTORY_LIMIT)
    off = max(0, int(offset))
    params = {"id": str(scenario_id), "limit": lim, "offset": off}
    total = int(
        db.execute(
            text(
                "SELECT count(*)::int FROM public.test_results WHERE scenario_id = CAST(:id AS uuid)"
            ),
            params,
        ).scalar_one()
    )
    rows = db.execute(
        text(
            """
            SELECT id, run_id, status, criticality, severity, created_at,
                   analysis, screenshot_url
            FROM public.test_results
            WHERE scenario_id = CAST(:id AS uuid)
            ORDER BY created_at DESC NULLS LAST, id DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).mappings().all()
    items = []
    for r in rows:
        shot = screenshot_view(r.get("screenshot_url"))
        items.append(
            {
                "id": str(r["id"]),
                "run_id": str(r["run_id"]) if r.get("run_id") else None,
                "status": r.get("status"),
                "criticality": r.get("criticality"),
                "severity": r.get("severity"),
                "created_at": r.get("created_at"),
                "has_analysis": bool(str(r.get("analysis") or "").strip()),
                **shot,
            }
        )
    return {
        "items": items,
        "limit": lim,
        "offset": off,
        "total": total,
        "truncated": total > off + lim,
    }


def scenario_result_detail(db: Session, scenario_id: UUID, result_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, run_id, scenario_id, status, criticality, severity,
                   analysis, screenshot_url, actual, expected, diff,
                   healing_status, healing_proposal, created_at
            FROM public.test_results
            WHERE id = CAST(:rid AS uuid) AND scenario_id = CAST(:sid AS uuid)
            """
        ),
        {"rid": str(result_id), "sid": str(scenario_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    shot = screenshot_view(row.get("screenshot_url"))
    return {
        "id": str(row["id"]),
        "run_id": str(row["run_id"]) if row.get("run_id") else None,
        "scenario_id": str(row["scenario_id"]),
        "status": row.get("status"),
        "criticality": row.get("criticality"),
        "severity": row.get("severity"),
        "created_at": row.get("created_at"),
        "has_analysis": bool(str(row.get("analysis") or "").strip()),
        "analysis": sanitize_text(row.get("analysis")),
        "actual": sanitize_payload(row.get("actual")),
        "expected": sanitize_payload(row.get("expected")),
        "diff": sanitize_payload(row.get("diff")),
        "healing_status": row.get("healing_status"),
        "healing_proposal": sanitize_payload(row.get("healing_proposal")),
        **shot,
    }
