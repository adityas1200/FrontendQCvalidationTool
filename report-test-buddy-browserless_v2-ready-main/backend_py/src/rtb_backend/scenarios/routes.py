from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import SettingsDep, get_db, require_user
from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.errors import ApiError
from rtb_backend.jobs.generate_script import (
    allow_generate_script,
    enqueue_generate_script,
)
from rtb_backend.jobs.playwright_runtime import enqueue_playwright_runtime
from rtb_backend.jobs.schemas import JobCreateResponse
from rtb_backend.jobs.warehouse_sql import allow_warehouse_sql, enqueue_warehouse_sql
from rtb_backend.scenarios import filters_service, results_service, script_service, service
from rtb_backend.scenarios.schemas import (
    ApplyCredentialsBody,
    FilterApplyAllBody,
    FilterApplyBody,
    FilterComboIn,
    FilterMatrixPut,
    KeyMapIn,
    ReportBindPatch,
    ResultsSyncBody,
    ScenarioEditorPatch,
    ScriptPut,
)
from rtb_backend.screens import writes
from rtb_backend.screens.schemas import ScreenPatch

router = APIRouter(tags=["scenarios"])


# --- 7a shell ---


@router.get("/api/v1/scenarios/{scenario_id}")
def get_scenario(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.get_scenario_detail(db, scenario_id)


@router.patch("/api/v1/scenarios/{scenario_id}")
def patch_scenario(
    scenario_id: UUID,
    body: ScenarioEditorPatch,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.patch_scenario_meta(db, scenario_id, body)


@router.get("/api/v1/scenarios/{scenario_id}/scenario-versions")
def list_scenario_versions(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    limit: int = Query(default=50),
    offset: int = Query(default=0),
) -> dict[str, Any]:
    return service.list_scenario_versions(db, scenario_id, limit=limit, offset=offset)


@router.get("/api/v1/scenarios/{scenario_id}/scenario-versions/{version_id}")
def get_scenario_version(
    scenario_id: UUID,
    version_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.get_scenario_version(db, scenario_id, version_id)


@router.post("/api/v1/scenarios/{scenario_id}/duplicate", status_code=201)
def duplicate_scenario(
    scenario_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.duplicate_scenario_by_id(
        db,
        scenario_id,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/api/v1/scenarios/{scenario_id}/delete-preview")
def scenario_delete_preview(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.delete_preview_by_id(db, scenario_id)


@router.delete("/api/v1/scenarios/{scenario_id}")
def delete_scenario(
    scenario_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return service.delete_scenario_by_id(
        db,
        scenario_id,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


# --- 7b script ---


@router.get("/api/v1/scenarios/{scenario_id}/script")
def get_script(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    row = script_service.get_canonical_script(db, scenario_id)
    return {"script": row}


@router.get("/api/v1/scenarios/{scenario_id}/jobs/latest")
def get_scenario_latest_job(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    sess: Annotated[dict[str, Any], Depends(require_user)],
    kind: str = "playwright_runtime",
) -> dict[str, Any]:
    """Z5/RD2: latest worker_jobs row for scenario (replaces playwright_jobs read)."""
    from rtb_backend.scenarios.service import get_scenario_or_404

    _ = sess
    get_scenario_or_404(db, scenario_id)
    kind_s = (kind or "playwright_runtime").strip() or "playwright_runtime"
    row = db.execute(
        text(
            """
            SELECT id, kind, status, progress, error_code, run_id,
                   created_at, started_at, finished_at
            FROM public.worker_jobs
            WHERE kind = :kind
              AND payload->>'scenario_id' = :sid
            ORDER BY created_at DESC
            LIMIT 1
            """
        ),
        {"kind": kind_s, "sid": str(scenario_id)},
    ).mappings().first()
    if not row:
        return {"job": None}
    progress = row["progress"]
    if isinstance(progress, str):
        import json as _json

        try:
            progress = _json.loads(progress)
        except Exception:
            progress = {}
    return {
        "job": {
            "job_id": str(row["id"]),
            "kind": row["kind"],
            "status": row["status"],
            "progress": progress if isinstance(progress, dict) else {},
            "error_code": row["error_code"],
            "run_id": str(row["run_id"]) if row["run_id"] else None,
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "started_at": row["started_at"].isoformat() if row["started_at"] else None,
            "finished_at": row["finished_at"].isoformat() if row["finished_at"] else None,
        }
    }


@router.post(
    "/api/v1/scenarios/{scenario_id}/run",
    response_model=JobCreateResponse,
)
def post_scenario_run(
    scenario_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
    body: Annotated[dict[str, Any] | None, Body()] = None,
) -> JobCreateResponse:
    """#10b enqueue playwright_runtime. Returns {job_id} only (P13 — no early runs)."""
    uid = sess["user_id"]
    payload = body or {}
    mode = payload.get("mode") if isinstance(payload.get("mode"), str) else "headless"
    target = payload.get("target") if isinstance(payload.get("target"), str) else "main"
    code = payload.get("code") if isinstance(payload.get("code"), str) else None
    filters = (
        payload.get("filter_combinations")
        if isinstance(payload.get("filter_combinations"), list)
        else None
    )
    script_version_id = (
        str(payload["script_version_id"])
        if payload.get("script_version_id") is not None
        else None
    )
    target_run_id = (
        str(payload["target_run_id"])
        if payload.get("target_run_id") is not None
        else None
    )
    job_id = enqueue_playwright_runtime(
        db,
        scenario_id=scenario_id,
        created_by=uid,
        mode=mode,
        target=target,
        code=code,
        filter_combinations=filters,
        script_version_id=script_version_id,
        target_run_id=target_run_id,
    )
    write_admin_audit(
        db,
        actor_user_id=uid,
        action="playwright_runtime_enqueued",
        target_type="scenario",
        target_id=str(scenario_id),
        meta={"job_id": str(job_id), "mode": mode, "target": target},
        ip=client_ip(request, settings),
    )
    return JobCreateResponse(job_id=job_id)


@router.post(
    "/api/v1/scenarios/{scenario_id}/run-sql",
    response_model=JobCreateResponse,
)
def post_run_sql(

    scenario_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
    body: Annotated[dict[str, Any] | None, Body()] = None,
) -> JobCreateResponse:
    """Enqueue #8 warehouse_sql job. FE Run SQL ungated; orchestrate stays gated."""
    uid = sess["user_id"]
    if not allow_warehouse_sql(f"warehouse_sql:{uid}"):
        raise ApiError(429, "rate_limited")
    payload = body or {}
    job_id = enqueue_warehouse_sql(
        db,
        scenario_id=scenario_id,
        created_by=uid,
        sql=payload.get("sql") if isinstance(payload.get("sql"), str) else None,
        sql_template_id=(
            str(payload["sql_template_id"])
            if payload.get("sql_template_id") is not None
            else None
        ),
        filters=payload.get("filters") if isinstance(payload.get("filters"), dict) else None,
        filter_pairs=(
            payload.get("filter_pairs")
            if isinstance(payload.get("filter_pairs"), list)
            else None
        ),
        where_clause=(
            payload.get("where_clause")
            if isinstance(payload.get("where_clause"), str)
            else None
        ),
        limit=payload.get("limit"),
    )
    write_admin_audit(
        db,
        actor_user_id=uid,
        action="warehouse_sql_enqueued",
        target_type="scenario",
        target_id=str(scenario_id),
        meta={"job_id": str(job_id)},
        ip=client_ip(request, settings),
    )
    return JobCreateResponse(job_id=job_id)



@router.post(
    "/api/v1/scenarios/{scenario_id}/generate-script",
    response_model=JobCreateResponse,
)
def post_generate_script(
    scenario_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
    body: Annotated[dict[str, Any] | None, Body()] = None,
) -> JobCreateResponse:
    """#9a enqueue generate_script. FE ungate is #9d — route ready for poll contract."""
    uid = sess["user_id"]
    if not allow_generate_script(f"generate_script:{uid}"):
        raise ApiError(429, "rate_limited")
    payload = body or {}
    target = payload.get("target") if isinstance(payload.get("target"), str) else "main"
    skip_validate = (
        payload.get("skip_validate")
        if isinstance(payload.get("skip_validate"), bool)
        else None
    )
    raw_attempts = payload.get("validate_max_attempts")
    validate_max_attempts: int | None = None
    if raw_attempts is not None and raw_attempts != "":
        try:
            validate_max_attempts = int(raw_attempts)
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_input") from None
    job_id = enqueue_generate_script(
        db,
        scenario_id=scenario_id,
        created_by=uid,
        target=target,
        skip_validate=skip_validate,
        validate_max_attempts=validate_max_attempts,
    )
    write_admin_audit(
        db,
        actor_user_id=uid,
        action="generate_script_enqueued",
        target_type="scenario",
        target_id=str(scenario_id),
        meta={"job_id": str(job_id), "target": (target or "main").strip().lower()},
        ip=client_ip(request, settings),
    )
    return JobCreateResponse(job_id=job_id)


@router.put("/api/v1/scenarios/{scenario_id}/script")
def put_script(
    scenario_id: UUID,
    body: ScriptPut,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return script_service.put_canonical_script(
        db,
        scenario_id,
        body,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/api/v1/scenarios/{scenario_id}/script-versions")
def list_script_versions(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    limit: int = Query(default=50),
    offset: int = Query(default=0),
) -> dict[str, Any]:
    return script_service.list_script_versions(
        db, scenario_id, limit=limit, offset=offset
    )


@router.get("/api/v1/scenarios/{scenario_id}/script-versions/{version_id}")
def get_script_version(
    scenario_id: UUID,
    version_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return script_service.get_script_version(db, scenario_id, version_id)


@router.post("/api/v1/scenarios/{scenario_id}/script/credentials")
def patch_script_credentials(
    scenario_id: UUID,
    body: ApplyCredentialsBody,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return script_service.patch_script_credentials(
        db,
        scenario_id,
        field=body.field,
        value=body.value,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.post("/api/v1/scenarios/{scenario_id}/apply-credentials")
def apply_credentials(
    scenario_id: UUID,
    body: ApplyCredentialsBody,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return script_service.apply_credentials_to_report(
        db,
        scenario_id,
        field=body.field,
        value=body.value,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.patch("/api/v1/scenarios/{scenario_id}/report-binds")
def patch_report_binds(
    scenario_id: UUID,
    body: ReportBindPatch,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    """G4: same validation as PATCH /api/v1/screens/{report_id}; audit ids only."""
    report_id = service.resolve_report_id(db, scenario_id)
    screen_body = ScreenPatch(
        warehouse_connector_id=body.warehouse_connector_id,
        clear_warehouse_connector=body.clear_warehouse_connector,
        reference_url=body.reference_url,
        clear_reference_url=body.clear_reference_url,
        credential_profile_id=body.credential_profile_id,
        clear_credential_profile=body.clear_credential_profile,
        reference_credential_profile_id=body.reference_credential_profile_id,
        clear_reference_credential_profile=body.clear_reference_credential_profile,
        default_sql_template_id=body.default_sql_template_id,
        clear_default_sql_template=body.clear_default_sql_template,
    )
    out = writes.patch_screen(db, report_id, screen_body)
    changed: dict[str, Any] = {"scenario_id": str(scenario_id), "report_id": str(report_id)}
    if body.clear_warehouse_connector or body.warehouse_connector_id is not None:
        changed["warehouse_connector_id"] = (
            None if body.clear_warehouse_connector else str(body.warehouse_connector_id)
        )
    if body.clear_reference_url or body.reference_url is not None:
        changed["reference_url_set"] = not body.clear_reference_url and bool(
            (body.reference_url or "").strip()
        )
    if body.clear_credential_profile or body.credential_profile_id is not None:
        changed["credential_profile_id"] = (
            None if body.clear_credential_profile else str(body.credential_profile_id)
        )
    if (
        body.clear_reference_credential_profile
        or body.reference_credential_profile_id is not None
    ):
        changed["reference_credential_profile_id"] = (
            None
            if body.clear_reference_credential_profile
            else str(body.reference_credential_profile_id)
        )
    if body.clear_default_sql_template or body.default_sql_template_id is not None:
        changed["default_sql_template_id"] = (
            None
            if body.clear_default_sql_template
            else str(body.default_sql_template_id)
        )
    write_admin_audit(
        db,
        actor_user_id=sess["user_id"],
        action="report.binds",
        target_type="reports",
        target_id=report_id,
        ip=client_ip(request, settings),
        meta=changed,
    )
    return out


# --- 7b filters ---


@router.get("/api/v1/scenarios/{scenario_id}/filter-matrix")
def get_filter_matrix(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.list_filter_matrix(db, scenario_id)


@router.post("/api/v1/scenarios/{scenario_id}/filter-matrix", status_code=201)
def post_filter_combo(
    scenario_id: UUID,
    body: FilterComboIn,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.add_filter_combo(db, scenario_id, body)


@router.put("/api/v1/scenarios/{scenario_id}/filter-matrix")
def put_filter_matrix(
    scenario_id: UUID,
    body: FilterMatrixPut,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.put_filter_matrix(db, scenario_id, body)


@router.patch("/api/v1/scenarios/{scenario_id}/filter-matrix/{combo_id}")
def patch_filter_combo(
    scenario_id: UUID,
    combo_id: UUID,
    body: FilterComboIn,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.patch_filter_combo(db, scenario_id, combo_id, body)


@router.delete("/api/v1/scenarios/{scenario_id}/filter-matrix/{combo_id}")
def delete_filter_combo(
    scenario_id: UUID,
    combo_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.delete_filter_combo(db, scenario_id, combo_id)


@router.post("/api/v1/scenarios/{scenario_id}/filter-matrix/apply")
def apply_filter_combo(
    scenario_id: UUID,
    body: FilterApplyBody,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.apply_combo_to_scope(
        db,
        scenario_id,
        body,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.post("/api/v1/scenarios/{scenario_id}/filter-matrix/apply-all")
def apply_all_filter_combos(
    scenario_id: UUID,
    body: FilterApplyAllBody,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.apply_all_combos_to_scope(
        db,
        scenario_id,
        body,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/api/v1/screens/{report_id}/filter-key-map")
def get_key_map(
    report_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.list_key_map(db, report_id)


@router.post("/api/v1/screens/{report_id}/filter-key-map", status_code=201)
def post_key_map(
    report_id: UUID,
    body: KeyMapIn,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.add_key_map(db, report_id, body)


@router.patch("/api/v1/screens/{report_id}/filter-key-map/{map_id}")
def patch_key_map(
    report_id: UUID,
    map_id: UUID,
    body: KeyMapIn,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.patch_key_map(db, report_id, map_id, body)


@router.delete("/api/v1/screens/{report_id}/filter-key-map/{map_id}")
def delete_key_map(
    report_id: UUID,
    map_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return filters_service.delete_key_map(db, report_id, map_id)


@router.post("/api/v1/screens/{report_id}/filter-key-map/push-workstream")
def push_key_map_workstream(
    report_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    """H1: copy FE↔BE key map to other reports in the same workstream (DB only)."""
    return filters_service.push_key_map_to_workstream(
        db,
        report_id,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


# --- 7c results ---


@router.get("/api/v1/scenarios/{scenario_id}/latest-results")
def latest_results(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    days: int = Query(default=30),
    limit: int = Query(default=80),
    offset: int = Query(default=0),
) -> dict[str, Any]:
    return results_service.list_latest_results(
        db, scenario_id, days=days, limit=limit, offset=offset
    )


@router.get("/api/v1/scenarios/{scenario_id}/latest-state")
def latest_state(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    limit: int = Query(default=200),
) -> dict[str, Any]:
    return results_service.list_latest_state(db, scenario_id, limit=limit)


@router.get("/api/v1/scenarios/{scenario_id}/results/{result_id}")
def get_result(
    scenario_id: UUID,
    result_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return results_service.get_scenario_result(db, scenario_id, result_id)


@router.get("/api/v1/scenarios/{scenario_id}/run-results")
def list_run_results(
    scenario_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
    run_id: UUID = Query(...),
    limit: int = Query(default=200),
) -> dict[str, Any]:
    """T7 helper: list test_results for a run (persistWarehouseExpected)."""
    return results_service.list_results_for_run(
        db, scenario_id, run_id, limit=limit
    )


@router.post("/api/v1/scenarios/{scenario_id}/results/sync")
def sync_results(
    scenario_id: UUID,
    body: ResultsSyncBody,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return results_service.sync_scenario_results(
        db,
        scenario_id,
        body,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/api/v1/scenarios/{scenario_id}/results/{result_id}/delete-preview")
def result_delete_preview(
    scenario_id: UUID,
    result_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return results_service.delete_result_preview(db, scenario_id, result_id)


@router.delete("/api/v1/scenarios/{scenario_id}/results/{result_id}")
def delete_result(
    scenario_id: UUID,
    result_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, Any]:
    return results_service.delete_scenario_result(
        db,
        scenario_id,
        result_id,
        actor_user_id=sess["user_id"],
        ip=client_ip(request, settings),
    )
