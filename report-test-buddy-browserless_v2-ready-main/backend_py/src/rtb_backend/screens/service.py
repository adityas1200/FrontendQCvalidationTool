from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.dashboard.combo import distinct_latest_per_combo, scenario_overall_status
from rtb_backend.dashboard.service import escape_like
from rtb_backend.errors import ApiError
from rtb_backend.scenarios.assertion_specs import assertion_specs_for_scenarios
from rtb_backend.screens.status import bucket_latest_result, rollup_from_latest_map

DEFAULT_TREE_LIMIT = 2000
DEFAULT_SCENARIO_LIMIT = 500
MAX_SCENARIO_LIMIT = 2000
DEFAULT_RUNS_LIMIT = 100
MAX_RUNS_LIMIT = 500
DEFAULT_VERSIONS_LIMIT = 200
MAX_VERSIONS_LIMIT = 500

# Keys that must never appear in API responses (any role).
FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "password_secret_ref",
        "api_key_secret_ref",
        "token_secret_ref",
        "ws_endpoint_secret_ref",
        "secret_ref",
        "secret",
    }
)


def _clamp(n: int, default: int, lo: int, hi: int) -> int:
    if n < lo:
        return default
    return min(n, hi)


def get_report_or_404(db: Session, report_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT r.id, r.name, r.url, r.reference_url, r.workstream_id,
                   r.default_sql_template_id, r.credential_profile_id,
                   r.reference_credential_profile_id, r.warehouse_connector_id,
                   r.brand_id, r.kpi_config, r.schedule_cron, r.created_at,
                   w.name AS workstream_name,
                   t.name AS default_sql_template_name
            FROM public.reports r
            LEFT JOIN public.workstreams w ON w.id = r.workstream_id
            LEFT JOIN public.sql_templates t ON t.id = r.default_sql_template_id
            WHERE r.id = CAST(:id AS uuid)
            """
        ),
        {"id": str(report_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return dict(row)


def build_tree(
    db: Session,
    *,
    q: str | None = None,
    workstream_id: UUID | None = None,
    limit: int = DEFAULT_TREE_LIMIT,
) -> dict[str, Any]:
    lim = _clamp(int(limit), DEFAULT_TREE_LIMIT, 1, DEFAULT_TREE_LIMIT)
    q_raw = (q or "").strip()
    q_like = f"%{escape_like(q_raw)}%" if q_raw else None
    params: dict[str, Any] = {
        "workstream_id": str(workstream_id) if workstream_id else None,
        "q": q_raw or None,
        "q_like": q_like,
        "limit": lim,
    }

    count_sql = """
        SELECT count(*)::int
        FROM public.reports r
        LEFT JOIN public.workstreams w ON w.id = r.workstream_id
        WHERE (CAST(:workstream_id AS uuid) IS NULL
               OR r.workstream_id = CAST(:workstream_id AS uuid))
          AND (
            CAST(:q AS text) IS NULL OR CAST(:q AS text) = ''
            OR r.name ILIKE CAST(:q_like AS text) ESCAPE '\\'
            OR COALESCE(r.url, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
            OR COALESCE(w.name, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
          )
    """
    total = int(db.execute(text(count_sql), params).scalar_one())
    truncated = total > lim

    screens = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT r.id, r.name, r.url, r.reference_url, r.workstream_id,
                       r.created_at, w.name AS workstream_name
                FROM public.reports r
                LEFT JOIN public.workstreams w ON w.id = r.workstream_id
                WHERE (CAST(:workstream_id AS uuid) IS NULL
                       OR r.workstream_id = CAST(:workstream_id AS uuid))
                  AND (
                    CAST(:q AS text) IS NULL OR CAST(:q AS text) = ''
                    OR r.name ILIKE CAST(:q_like AS text) ESCAPE '\\'
                    OR COALESCE(r.url, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
                    OR COALESCE(w.name, '') ILIKE CAST(:q_like AS text) ESCAPE '\\'
                  )
                ORDER BY COALESCE(w.name, ''), r.name
                LIMIT :limit
                """
            ),
            params,
        ).mappings().all()
    ]

    workstreams = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, name, created_at
                FROM public.workstreams
                WHERE (CAST(:workstream_id AS uuid) IS NULL
                       OR id = CAST(:workstream_id AS uuid))
                ORDER BY name
                """
            ),
            {"workstream_id": str(workstream_id) if workstream_id else None},
        ).mappings().all()
    ]

    # Status map: non-deferred scenarios for returned screens; single latest result.
    screen_ids = [str(s["id"]) for s in screens]
    status_by_report: dict[str, dict[str, int]] = {
        sid: {"pass": 0, "fail": 0, "pending": 0, "total": 0} for sid in screen_ids
    }
    if screen_ids:
        scen_rows = [
            dict(r)
            for r in db.execute(
                text(
                    """
                    SELECT id, report_id
                    FROM public.scenarios
                    WHERE deferred = false
                      AND report_id = ANY(CAST(:ids AS uuid[]))
                    """
                ),
                {"ids": screen_ids},
            ).mappings().all()
        ]
        scen_ids = [str(s["id"]) for s in scen_rows]
        latest_status: dict[str, str | None] = {}
        if scen_ids:
            specs_by_scenario = assertion_specs_for_scenarios(db, scen_ids)
            # Newest first; first row per scenario_id wins (single-latest semantics).
            # Load actual/expected so Screens ✓/✗ match brand Run Detail (KPI-derived).
            for r in db.execute(
                text(
                    """
                    SELECT scenario_id, status, actual, expected
                    FROM public.test_results
                    WHERE scenario_id = ANY(CAST(:ids AS uuid[]))
                    ORDER BY created_at DESC, id ASC
                    """
                ),
                {"ids": scen_ids},
            ).mappings().all():
                sid = str(r["scenario_id"])
                if sid not in latest_status:
                    latest_status[sid] = bucket_latest_result(
                        dict(r),
                        assertion_spec=specs_by_scenario.get(sid),
                    )
        status_by_report = rollup_from_latest_map(scen_rows, latest_status)
        for sid in screen_ids:
            status_by_report.setdefault(
                sid, {"pass": 0, "fail": 0, "pending": 0, "total": 0}
            )

    for s in screens:
        st = status_by_report.get(str(s["id"])) or {
            "pass": 0,
            "fail": 0,
            "pending": 0,
            "total": 0,
        }
        s.update(st)

    return {
        "workstreams": workstreams,
        "screens": screens,
        "truncated": truncated,
        "limit": lim,
        "total": total,
    }


def build_detail(
    db: Session, report_id: UUID, *, is_admin: bool
) -> dict[str, Any]:
    r = get_report_or_404(db, report_id)
    out: dict[str, Any] = {
        "id": r["id"],
        "name": r["name"],
        "url": r["url"],
        "reference_url": r.get("reference_url"),
        "workstream_id": r.get("workstream_id"),
        "workstream_name": r.get("workstream_name"),
        "default_sql_template_id": r.get("default_sql_template_id"),
        "default_sql_template_name": r.get("default_sql_template_name"),
        "brand_id": r.get("brand_id"),
        "kpi_config": r.get("kpi_config") or {},
        "schedule_cron": r.get("schedule_cron"),
        "created_at": r.get("created_at"),
        # Business-table FK ids are visible; no secret joins for non-admin.
        "credential_profile_id": r.get("credential_profile_id"),
        "reference_credential_profile_id": r.get("reference_credential_profile_id"),
        "warehouse_connector_id": r.get("warehouse_connector_id"),
    }
    if is_admin:
        # Names only — never secret refs.
        if r.get("credential_profile_id"):
            cp = db.execute(
                text(
                    """
                    SELECT id, name, username
                    FROM public.credential_profiles
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": str(r["credential_profile_id"])},
            ).mappings().first()
            if cp:
                out["credential_profile"] = {
                    "id": cp["id"],
                    "name": cp["name"],
                    "username": cp.get("username"),
                }
        if r.get("warehouse_connector_id"):
            wc = db.execute(
                text(
                    """
                    SELECT id, name, kind
                    FROM public.warehouse_connectors
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": str(r["warehouse_connector_id"])},
            ).mappings().first()
            if wc:
                out["warehouse_connector"] = {
                    "id": wc["id"],
                    "name": wc["name"],
                    "kind": wc.get("kind"),
                }
    _assert_no_secrets(out)
    return out


def list_scenarios(
    db: Session,
    report_id: UUID,
    *,
    q: str | None = None,
    include_deferred: bool = True,
    limit: int = DEFAULT_SCENARIO_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    lim = _clamp(int(limit), DEFAULT_SCENARIO_LIMIT, 1, MAX_SCENARIO_LIMIT)
    off = max(0, int(offset))
    q_raw = (q or "").strip()
    q_like = f"%{escape_like(q_raw)}%" if q_raw else None
    params = {
        "rid": str(report_id),
        "q": q_raw or None,
        "q_like": q_like,
        "include_deferred": include_deferred,
        "limit": lim,
        "offset": off,
    }
    where = """
        s.report_id = CAST(:rid AS uuid)
        AND (:include_deferred OR s.deferred = false)
        AND (
          CAST(:q AS text) IS NULL OR CAST(:q AS text) = ''
          OR s.title ILIKE CAST(:q_like AS text) ESCAPE '\\'
        )
    """
    total = int(
        db.execute(
            text(f"SELECT count(*)::int FROM public.scenarios s WHERE {where}"),
            params,
        ).scalar_one()
    )
    rows = [
        dict(r)
        for r in db.execute(
            text(
                f"""
                SELECT s.id, s.report_id, s.title, s.description, s.type, s.status,
                       s.criticality, s.deferred, s.created_at
                FROM public.scenarios s
                WHERE {where}
                ORDER BY s.created_at ASC, s.id ASC
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        ).mappings().all()
    ]
    return {
        "items": rows,
        "limit": lim,
        "offset": off,
        "total": total,
        "truncated": total > off + lim,
    }


def scenario_results(db: Session, report_id: UUID, scenario_id: UUID) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    scen = db.execute(
        text(
            """
            SELECT id, report_id, title
            FROM public.scenarios
            WHERE id = CAST(:sid AS uuid) AND report_id = CAST(:rid AS uuid)
            """
        ),
        {"sid": str(scenario_id), "rid": str(report_id)},
    ).mappings().first()
    if not scen:
        raise ApiError(404, "not_found")

    combos = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, label, filters, created_at
                FROM public.scenario_filter_matrix
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"sid": str(scenario_id)},
        ).mappings().all()
    ]
    raw = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, run_id, status, criticality, analysis,
                       expected, actual, diff, created_at
                FROM public.test_results
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC, id ASC
                """
            ),
            {"sid": str(scenario_id)},
        ).mappings().all()
    ]
    latest_map = distinct_latest_per_combo(raw)
    latest = latest_map.get(str(scenario_id), [])
    overall = scenario_overall_status(latest, combos)
    # Present latest_by_combo for UI
    by_combo = []
    from rtb_backend.dashboard.combo import combo_key, combination_id

    for r in latest:
        by_combo.append(
            {
                "combo_key": combo_key(r),
                "combo_id": combination_id(r),
                "result": {
                    "id": r.get("id"),
                    "status": r.get("status"),
                    "created_at": r.get("created_at"),
                    "analysis": r.get("analysis"),
                    "criticality": r.get("criticality"),
                },
            }
        )
    return {
        "scenario_id": scenario_id,
        "combos": combos,
        "latest_by_combo": by_combo,
        "overall_status": overall,
    }


def list_prerun(db: Session, report_id: UUID) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, report_id, name, playwright_code, steps, created_at
                FROM public.prerun_scripts
                WHERE report_id = CAST(:rid AS uuid)
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"rid": str(report_id)},
        ).mappings().all()
    ]
    for row in rows:
        _assert_no_secrets(row)
    return {"items": rows}


def list_runs(
    db: Session,
    report_id: UUID,
    *,
    scope_type: str,
    scope_id: UUID,
    limit: int = DEFAULT_RUNS_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    """Always require scope_type AND scope_id. Path report_id is for authz context only
    when scope is this report; workstream-scoped listing must still match both filters.

    Delegates the actual query/serialization to ``rtb_backend.runs.service.list_runs``
    (no forked SQL).
    """
    from rtb_backend.runs import service as runs_service

    report = get_report_or_404(db, report_id)
    st = (scope_type or "").strip().lower()
    if st not in ("report", "workstream", "scenario"):
        raise ApiError(400, "invalid_input")
    # Caller may only ask for this report's runs, or its parent workstream runs.
    if st == "report" and str(scope_id) != str(report_id):
        raise ApiError(400, "invalid_input")
    if st == "workstream" and str(scope_id) != str(report.get("workstream_id") or ""):
        raise ApiError(400, "invalid_input")
    if st == "scenario":
        # Must belong to this report
        ok = db.execute(
            text(
                """
                SELECT 1 FROM public.scenarios
                WHERE id = CAST(:sid AS uuid) AND report_id = CAST(:rid AS uuid)
                """
            ),
            {"sid": str(scope_id), "rid": str(report_id)},
        ).first()
        if not ok:
            raise ApiError(400, "invalid_input")

    return runs_service.list_runs(
        db,
        scope_type=st,
        scope_id=scope_id,
        limit=limit,
        offset=offset,
    )


def list_schedules(
    db: Session, report_id: UUID, *, is_admin: bool
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    return _list_schedules_for_scope(
        db, scope_type="report", scope_id=report_id, is_admin=is_admin
    )


def list_workstream_schedules(
    db: Session, workstream_id: UUID, *, is_admin: bool
) -> dict[str, Any]:
    _get_workstream_or_404(db, workstream_id)
    return _list_schedules_for_scope(
        db, scope_type="workstream", scope_id=workstream_id, is_admin=is_admin
    )


def _get_workstream_or_404(db: Session, workstream_id: UUID) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, name FROM public.workstreams
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(workstream_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return dict(row)


def _list_schedules_for_scope(
    db: Session, *, scope_type: str, scope_id: UUID, is_admin: bool
) -> dict[str, Any]:
    if not is_admin:
        # Match RLS: empty list, not an error.
        return {"items": [], "admin_only": True}
    items = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scope_type, scope_id, cron, enabled, last_run_at,
                       next_run_at, created_at, comparator, timezone
                FROM public.schedules
                WHERE scope_type = :stype
                  AND scope_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC
                """
            ),
            {"stype": scope_type, "sid": str(scope_id)},
        ).mappings().all()
    ]
    return {"items": items, "admin_only": False}


def list_version_meta(
    db: Session,
    report_id: UUID,
    *,
    kind: str,
    limit: int = DEFAULT_VERSIONS_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    lim = _clamp(int(limit), DEFAULT_VERSIONS_LIMIT, 1, MAX_VERSIONS_LIMIT)
    off = max(0, int(offset))
    k = (kind or "").strip().lower()
    if k not in ("scenario", "script"):
        raise ApiError(400, "invalid_input")
    params = {"rid": str(report_id), "limit": lim, "offset": off}
    if k == "scenario":
        total = int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int
                    FROM public.scenario_versions v
                    JOIN public.scenarios s ON s.id = v.scenario_id
                    WHERE s.report_id = CAST(:rid AS uuid)
                    """
                ),
                params,
            ).scalar_one()
        )
        items = [
            dict(r)
            for r in db.execute(
                text(
                    """
                    SELECT v.id, v.scenario_id, v.version, v.title, v.criticality,
                           v.type, v.status, v.deferred, v.created_at
                    FROM public.scenario_versions v
                    JOIN public.scenarios s ON s.id = v.scenario_id
                    WHERE s.report_id = CAST(:rid AS uuid)
                    ORDER BY v.created_at DESC, v.id DESC
                    LIMIT :limit OFFSET :offset
                    """
                ),
                params,
            ).mappings().all()
        ]
    else:
        total = int(
            db.execute(
                text(
                    """
                    SELECT count(*)::int
                    FROM public.script_versions v
                    JOIN public.scenarios s ON s.id = v.scenario_id
                    WHERE s.report_id = CAST(:rid AS uuid)
                    """
                ),
                params,
            ).scalar_one()
        )
        items = [
            dict(r)
            for r in db.execute(
                text(
                    """
                    SELECT v.id, v.script_id, v.scenario_id, v.version,
                           v.sql_template_id, v.created_at
                    FROM public.script_versions v
                    JOIN public.scenarios s ON s.id = v.scenario_id
                    WHERE s.report_id = CAST(:rid AS uuid)
                    ORDER BY v.created_at DESC, v.id DESC
                    LIMIT :limit OFFSET :offset
                    """
                ),
                params,
            ).mappings().all()
        ]
    return {
        "kind": k,
        "items": items,
        "limit": lim,
        "offset": off,
        "total": total,
        "truncated": total > off + lim,
    }


def get_scenario_version_snapshot(db: Session, report_id: UUID, version_id: UUID) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    row = db.execute(
        text(
            """
            SELECT v.*
            FROM public.scenario_versions v
            JOIN public.scenarios s ON s.id = v.scenario_id
            WHERE v.id = CAST(:vid AS uuid)
              AND s.report_id = CAST(:rid AS uuid)
            """
        ),
        {"vid": str(version_id), "rid": str(report_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return dict(row)


def get_script_version_snapshot(db: Session, report_id: UUID, version_id: UUID) -> dict[str, Any]:
    get_report_or_404(db, report_id)
    row = db.execute(
        text(
            """
            SELECT v.*
            FROM public.script_versions v
            JOIN public.scenarios s ON s.id = v.scenario_id
            WHERE v.id = CAST(:vid AS uuid)
              AND s.report_id = CAST(:rid AS uuid)
            """
        ),
        {"vid": str(version_id), "rid": str(report_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    out = dict(row)
    _assert_no_secrets(out)
    return out


def _assert_no_secrets(obj: Any) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in FORBIDDEN_SECRET_KEYS or str(k).lower().endswith(
                "_secret_ref"
            ):
                raise ApiError(500, "secret_leak_prevented")
            _assert_no_secrets(v)
    elif isinstance(obj, list):
        for x in obj:
            _assert_no_secrets(x)
