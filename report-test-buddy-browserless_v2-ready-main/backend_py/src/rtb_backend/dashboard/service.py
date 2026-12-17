from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.dashboard.combo import distinct_latest_per_combo, scenario_overall_status

NO_WORKSTREAM_ID = "00000000-0000-0000-0000-000000000000"
NO_WORKSTREAM_NAME = "(No workstream)"
DEFAULT_LIMIT = 2000
_TERMINAL_RUN_STATUSES = ("completed", "failed")


def escape_like(q: str) -> str:
    """Escape %, _, and \\ for ILIKE … ESCAPE '\\'."""
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _resolve_covering_runs(
    db: Session,
    scenarios: list[dict[str, Any]],
) -> tuple[dict[str, str | None], dict[str, set[str]], dict[str, str]]:
    """Latest covering run per scenario and physical run ids for result lookup.

    A covering run is the newest completed/failed run whose scope is this
    scenario, its report, or its workstream. Brand parents expand to child
    report runs (same as Runs ``result_counts``).
    """
    covering_by_scenario: dict[str, str | None] = {
        str(s["id"]): None for s in scenarios
    }
    physical_by_covering: dict[str, set[str]] = {}
    last_run_by_report: dict[str, str] = {}
    if not scenarios:
        return covering_by_scenario, physical_by_covering, last_run_by_report

    scenario_ids = [str(s["id"]) for s in scenarios]
    report_ids = sorted(
        {
            str(s["report_id"])
            for s in scenarios
            if s.get("report_id") is not None
        }
    )
    workstream_ids = sorted(
        {
            str(s["workstream_id"])
            for s in scenarios
            if s.get("workstream_id") is not None
        }
    )

    runs = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id::text AS id,
                       scope_type,
                       scope_id::text AS scope_id,
                       started_at,
                       summary
                FROM public.runs
                WHERE status = ANY(CAST(:statuses AS text[]))
                  AND (
                    (scope_type = 'workstream'
                     AND :has_ws
                     AND scope_id = ANY(CAST(:ws_ids AS uuid[])))
                    OR (scope_type = 'report'
                        AND :has_reports
                        AND scope_id = ANY(CAST(:report_ids AS uuid[])))
                    OR (scope_type = 'scenario'
                        AND :has_scenarios
                        AND scope_id = ANY(CAST(:scenario_ids AS uuid[])))
                  )
                ORDER BY started_at DESC NULLS LAST, id DESC
                """
            ),
            {
                "statuses": list(_TERMINAL_RUN_STATUSES),
                "has_ws": bool(workstream_ids),
                "has_reports": bool(report_ids),
                "has_scenarios": bool(scenario_ids),
                # Empty lists bind as '{}' — safe with the has_* guards above.
                "ws_ids": workstream_ids,
                "report_ids": report_ids,
                "scenario_ids": scenario_ids,
            },
        ).mappings().all()
    ]

    def _parent_run_id(summary: Any) -> str:
        if isinstance(summary, dict):
            return str(summary.get("parent_run_id") or "").strip()
        if isinstance(summary, str) and summary.strip().startswith("{"):
            try:
                parsed = json.loads(summary)
                if isinstance(parsed, dict):
                    return str(parsed.get("parent_run_id") or "").strip()
            except Exception:
                return ""
        return ""

    # Exclude brand-child report runs as independent candidates when scoring
    # "latest covering": the parent workstream run owns that suite. Standalone
    # report runs (no parent_run_id) remain candidates.
    candidates = [
        r
        for r in runs
        if not (
            str(r.get("scope_type") or "") == "report"
            and _parent_run_id(r.get("summary"))
        )
    ]

    def _pick(sid: str, report_id: str | None, workstream_id: str | None) -> str | None:
        for r in candidates:
            st = str(r.get("scope_type") or "")
            scope = str(r.get("scope_id") or "")
            if st == "workstream" and workstream_id and scope == workstream_id:
                return str(r["id"])
            if st == "report" and report_id and scope == report_id:
                return str(r["id"])
            if st == "scenario" and scope == sid:
                return str(r["id"])
        return None

    covering_ids: set[str] = set()
    for s in scenarios:
        sid = str(s["id"])
        rid = str(s["report_id"]) if s.get("report_id") is not None else None
        wid = str(s["workstream_id"]) if s.get("workstream_id") is not None else None
        cov = _pick(sid, rid, wid)
        covering_by_scenario[sid] = cov
        if cov:
            covering_ids.add(cov)

    # Brand fan-out: child report runs under covering workstream parents
    # (same expansion as Runs result_counts). Also used for screen navigation.
    children_by_parent: dict[str, list[str]] = {}
    child_run_by_parent_report: dict[tuple[str, str], str] = {}
    if covering_ids:
        for row in db.execute(
            text(
                """
                SELECT id::text AS id,
                       scope_id::text AS scope_id,
                       summary->>'parent_run_id' AS parent_id
                FROM public.runs
                WHERE scope_type = 'report'
                  AND summary->>'parent_run_id' = ANY(CAST(:pids AS text[]))
                ORDER BY started_at DESC NULLS LAST, id DESC
                """
            ),
            {"pids": list(covering_ids)},
        ).mappings().all():
            pid = str(row["parent_id"] or "")
            cid = str(row["id"] or "")
            rid = str(row["scope_id"] or "")
            if not pid or not cid:
                continue
            children_by_parent.setdefault(pid, []).append(cid)
            key = (pid, rid)
            if rid and key not in child_run_by_parent_report:
                child_run_by_parent_report[key] = cid

    for cov in covering_ids:
        kids = children_by_parent.get(cov) or []
        physical_by_covering[cov] = {cov, *kids} if kids else {cov}

    # Navigation: open the run that produced Dashboard status for this screen.
    # Prefer the child report run under a brand parent when present.
    for s in scenarios:
        rid = str(s["report_id"]) if s.get("report_id") is not None else None
        if not rid or rid in last_run_by_report:
            continue
        cov = covering_by_scenario.get(str(s["id"]))
        if not cov:
            continue
        kids = children_by_parent.get(cov) or []
        if kids:
            last_run_by_report[rid] = child_run_by_parent_report.get((cov, rid), cov)
        else:
            last_run_by_report[rid] = cov

    # Fallback for reports with no covering run: newest standalone report run.
    missing_reports = [rid for rid in report_ids if rid not in last_run_by_report]
    if missing_reports:
        for r in db.execute(
            text(
                """
                SELECT DISTINCT ON (scope_id) id::text AS id, scope_id::text AS scope_id
                FROM public.runs
                WHERE scope_type = 'report'
                  AND scope_id = ANY(CAST(:rids AS uuid[]))
                  AND (
                    summary IS NULL
                    OR COALESCE(summary->>'parent_run_id', '') = ''
                  )
                ORDER BY scope_id, started_at DESC NULLS LAST, id DESC
                """
            ),
            {"rids": missing_reports},
        ).mappings().all():
            if r["scope_id"]:
                last_run_by_report[str(r["scope_id"])] = str(r["id"])

    return covering_by_scenario, physical_by_covering, last_run_by_report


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
    covering_by_scenario, physical_by_covering, last_run_by_report = _resolve_covering_runs(
        db, scenarios
    )

    if ids:
        physical_ids: set[str] = set()
        for cov in covering_by_scenario.values():
            if not cov:
                continue
            physical_ids |= physical_by_covering.get(cov) or {cov}

        raw_results: list[dict[str, Any]] = []
        if physical_ids:
            # Only results from each scenario's latest covering run (+ brand children).
            res_sql = """
                SELECT
                  tr.id, tr.scenario_id, tr.run_id, tr.status, tr.criticality,
                  tr.severity, tr.analysis, tr.expected, tr.actual, tr.diff, tr.created_at
                FROM public.test_results tr
                WHERE tr.scenario_id = ANY(CAST(:ids AS uuid[]))
                  AND tr.run_id = ANY(CAST(:run_ids AS uuid[]))
                ORDER BY tr.created_at DESC, tr.id ASC
            """
            raw_results = [
                dict(r)
                for r in db.execute(
                    text(res_sql),
                    {"ids": ids, "run_ids": list(physical_ids)},
                ).mappings().all()
            ]

        # Drop rows that belong to a physical run that is not this scenario's covering suite.
        allowed_physical_by_scenario: dict[str, set[str]] = {}
        for sid, cov in covering_by_scenario.items():
            if not cov:
                allowed_physical_by_scenario[sid] = set()
            else:
                allowed_physical_by_scenario[sid] = physical_by_covering.get(cov) or {cov}

        scoped_results = [
            r
            for r in raw_results
            if str(r.get("run_id") or "")
            in allowed_physical_by_scenario.get(str(r.get("scenario_id") or ""), set())
        ]
        latest_by_scenario = distinct_latest_per_combo(scoped_results)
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
