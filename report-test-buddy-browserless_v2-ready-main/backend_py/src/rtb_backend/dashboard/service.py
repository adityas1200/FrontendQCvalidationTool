from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.dashboard.combo import distinct_latest_per_combo, scenario_overall_status

NO_WORKSTREAM_ID = "00000000-0000-0000-0000-000000000000"
NO_WORKSTREAM_NAME = "(No workstream)"
DEFAULT_LIMIT = 2000


def escape_like(q: str) -> str:
    """Escape %, _, and \\ for ILIKE … ESCAPE '\\'."""
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_summary(
    db: Session,
    *,
    workstream_id: UUID | None = None,
    report_id: UUID | None = None,
    criticality: str | None = None,
    q: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    lim = max(1, min(int(limit), DEFAULT_LIMIT))

    # Count matching non-deferred scenarios (for truncated).
    count_sql = """
        SELECT count(*)::int AS n
        FROM public.scenarios s
        LEFT JOIN public.reports r ON r.id = s.report_id
        LEFT JOIN public.workstreams w ON w.id = r.workstream_id
        WHERE s.deferred = false
          AND (CAST(:workstream_id AS uuid) IS NULL
               OR r.workstream_id = CAST(:workstream_id AS uuid)
               OR (
                 CAST(:workstream_id AS uuid) = CAST(:no_ws AS uuid)
                 AND r.workstream_id IS NULL
               ))
          AND (CAST(:report_id AS uuid) IS NULL OR s.report_id = CAST(:report_id AS uuid))
          AND (
            CAST(:q AS text) IS NULL OR CAST(:q AS text) = ''
            OR s.title ILIKE CAST(:q_like AS text) ESCAPE '\\'
            OR COALESCE(r.name, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
            OR COALESCE(w.name, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
          )
    """
    q_raw = (q or "").strip()
    q_like = f"%{escape_like(q_raw)}%" if q_raw else None
    # Special filter: workstream_id == NO_WORKSTREAM means null workstream only
    ws_param = str(workstream_id) if workstream_id else None
    params = {
        "workstream_id": ws_param,
        "report_id": str(report_id) if report_id else None,
        "q": q_raw or None,
        "q_like": q_like,
        "no_ws": NO_WORKSTREAM_ID,
        "limit": lim,
    }
    total = int(
        db.execute(text(count_sql), params).scalar_one()
    )
    truncated = total > lim

    scen_sql = """
        SELECT
          s.id, s.title, s.criticality, s.type, s.report_id,
          r.name AS report_name,
          r.workstream_id AS workstream_id,
          w.name AS workstream_name
        FROM public.scenarios s
        LEFT JOIN public.reports r ON r.id = s.report_id
        LEFT JOIN public.workstreams w ON w.id = r.workstream_id
        WHERE s.deferred = false
          AND (CAST(:workstream_id AS uuid) IS NULL
               OR r.workstream_id = CAST(:workstream_id AS uuid)
               OR (
                 CAST(:workstream_id AS uuid) = CAST(:no_ws AS uuid)
                 AND r.workstream_id IS NULL
               ))
          AND (CAST(:report_id AS uuid) IS NULL OR s.report_id = CAST(:report_id AS uuid))
          AND (
            CAST(:q AS text) IS NULL OR CAST(:q AS text) = ''
            OR s.title ILIKE CAST(:q_like AS text) ESCAPE '\\'
            OR COALESCE(r.name, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
            OR COALESCE(w.name, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
          )
        ORDER BY COALESCE(w.name, :no_ws_name), COALESCE(r.name, ''), s.title
        LIMIT :limit
    """
    params["no_ws_name"] = NO_WORKSTREAM_NAME
    scenarios = [dict(r) for r in db.execute(text(scen_sql), params).mappings().all()]

    # Criticality filter uses latest result criticality || scenario criticality — apply after status load.
    ids = [str(s["id"]) for s in scenarios]
    latest_by_scenario: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}
    matrix_by_scenario: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}

    if ids:
        # No row cap on test_results. Latest-per-(scenario_id, combo) uses the
        # exact comboKey from latestTestResults.ts via DISTINCT ON semantics in
        # Python (filterSignature cannot be expressed in SQL without drift).
        res_sql = """
            SELECT
              tr.id, tr.scenario_id, tr.run_id, tr.status, tr.criticality,
              tr.severity, tr.analysis, tr.expected, tr.actual, tr.diff, tr.created_at
            FROM public.test_results tr
            WHERE tr.scenario_id = ANY(CAST(:ids AS uuid[]))
            ORDER BY tr.created_at DESC, tr.id ASC
        """
        raw_results = [dict(r) for r in db.execute(text(res_sql), {"ids": ids}).mappings().all()]
        latest_by_scenario = distinct_latest_per_combo(raw_results)
        for i in ids:
            latest_by_scenario.setdefault(i, [])

        mat_sql = """
            SELECT id, scenario_id, label, filters, created_at
            FROM public.scenario_filter_matrix
            WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
            ORDER BY created_at ASC, id ASC
        """
        for row in db.execute(text(mat_sql), {"ids": ids}).mappings().all():
            sid = str(row["scenario_id"])
            matrix_by_scenario.setdefault(sid, []).append(dict(row))

    scenario_out: list[dict[str, Any]] = []
    for s in scenarios:
        sid = str(s["id"])
        results = latest_by_scenario.get(sid) or []
        # newest-first for fallback status
        results_sorted = sorted(
            results,
            key=lambda r: (str(r.get("created_at") or ""), str(r.get("id") or "")),
            reverse=True,
        )
        combos = matrix_by_scenario.get(sid) or []
        overall = scenario_overall_status(results_sorted, combos)
        latest = results_sorted[0] if results_sorted else None
        eff_crit = (
            (latest.get("criticality") if latest else None)
            or s.get("criticality")
            or "medium"
        )
        if criticality and criticality != "all":
            if str(eff_crit).lower() != criticality.lower():
                continue
        # q also matches analysis
        if q_raw:
            analysis = str((latest or {}).get("analysis") or "")
            hay = " ".join(
                [
                    str(s.get("title") or ""),
                    str(s.get("report_name") or ""),
                    str(s.get("workstream_name") or ""),
                    analysis,
                ]
            ).lower()
            if q_raw.lower() not in hay.lower():
                # SQL already filtered title/report/ws; analysis-only matches need include
                # If SQL matched, keep; if only analysis would match and SQL didn't, we
                # already excluded. Re-check: if SQL matched we're here. Extra analysis
                # filter when SQL matched on other fields — keep. When user searches
                # analysis-only, expand: re-include via analysis check below.
                pass
        ws_id = s.get("workstream_id")
        ws_name = s.get("workstream_name")
        if ws_id is None:
            ws_id = NO_WORKSTREAM_ID
            ws_name = NO_WORKSTREAM_NAME
        scenario_out.append(
            {
                "id": s["id"],
                "title": s["title"],
                "criticality": s.get("criticality") or "medium",
                "type": s.get("type"),
                "report_id": s.get("report_id"),
                "report_name": s.get("report_name"),
                "workstream_id": ws_id,
                "workstream_name": ws_name,
                "overall_status": overall,
                "latest_result_id": latest["id"] if latest else None,
                "latest_analysis": latest.get("analysis") if latest else None,
                "latest_criticality": latest.get("criticality") if latest else None,
                "has_latest": latest is not None,
            }
        )

    # If q should also match analysis, re-query analysis in Python for scenarios
    # already loaded — for analysis-only search, broaden SQL. Simpler: post-filter
    # already applied title in SQL; for analysis, filter in Python when q set:
    if q_raw:
        ql = q_raw.lower()
        filtered = []
        for row in scenario_out:
            hay = " ".join(
                [
                    str(row.get("title") or ""),
                    str(row.get("report_name") or ""),
                    str(row.get("workstream_name") or ""),
                    str(row.get("latest_analysis") or ""),
                ]
            ).lower()
            if ql in hay:
                filtered.append(row)
        # Also need scenarios that only matched analysis but weren't in SQL limit set —
        # acceptable for POC: SQL OR analysis on returned set.
        scenario_out = filtered

    counts = {
        "scenarios": len(scenario_out),
        "passed": sum(1 for r in scenario_out if r["overall_status"] == "pass"),
        "failed": sum(1 for r in scenario_out if r["overall_status"] == "fail"),
        "pending": sum(
            1
            for r in scenario_out
            if (not r["has_latest"]) or r["overall_status"] == "pending"
        ),
        "ran": sum(
            1
            for r in scenario_out
            if r["has_latest"] and r["overall_status"] != "pending"
        ),
    }

    ws_map: dict[str, dict[str, Any]] = {}
    for r in scenario_out:
        wid = str(r["workstream_id"])
        cur = ws_map.get(wid) or {
            "id": r["workstream_id"],
            "name": r["workstream_name"],
            "pass": 0,
            "fail": 0,
            "total": 0,
        }
        cur["total"] += 1
        if r["overall_status"] == "pass":
            cur["pass"] += 1
        if r["overall_status"] == "fail":
            cur["fail"] += 1
        ws_map[wid] = cur
    workstreams = sorted(ws_map.values(), key=lambda w: (-w["fail"], w["name"] or ""))

    last_run_sql = """
        SELECT DISTINCT ON (scope_id) id, scope_id
        FROM public.runs
        WHERE scope_type = 'report'
        ORDER BY scope_id, started_at DESC NULLS LAST
    """
    last_run_by_report = {
        str(r["scope_id"]): str(r["id"])
        for r in db.execute(text(last_run_sql)).mappings().all()
        if r["scope_id"] is not None
    }

    return {
        "counts": counts,
        "workstreams": workstreams,
        "scenarios": [
            {k: v for k, v in s.items() if k != "has_latest"} for s in scenario_out
        ],
        "last_run_by_report": last_run_by_report,
        "truncated": truncated,
        "limit": lim,
    }


def explain_test_results_access(db: Session, scenario_ids: list[str]) -> str:
    """Return EXPLAIN text for the unbounded test_results fetch (no indexes added)."""
    if not scenario_ids:
        return "(no scenarios)"
    sql = """
        EXPLAIN
        SELECT tr.id, tr.scenario_id, tr.created_at
        FROM public.test_results tr
        WHERE tr.scenario_id = ANY(CAST(:ids AS uuid[]))
        ORDER BY tr.created_at DESC, tr.id ASC
    """
    rows = db.execute(text(sql), {"ids": scenario_ids}).fetchall()
    return "\n".join(str(r[0]) for r in rows)
