from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy.orm import Session

from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import SettingsDep, get_db, require_admin
from rtb_backend.settings import service
from rtb_backend.settings import service_6b
from rtb_backend.settings.schemas import (
    AgentModelUpsert,
    BrowserRuntimeCreate,
    CredentialCreate,
    CredentialPatch,
    GlobalScheduleCreate,
    LlmProviderCreate,
    WarehouseCreate,
    WarehousePatch,
)

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


@router.get("/llm-providers")
def get_llm_providers(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> list[dict[str, Any]]:
    return service.list_llm_providers(db)


@router.post("/llm-providers", status_code=201)
def post_llm_provider(
    body: LlmProviderCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service.create_llm_provider(
        db,
        body,
        actor_user_id=admin["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/agent-models")
def get_agent_models(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> list[dict[str, Any]]:
    return service.list_agent_models(db)


@router.put("/agent-models")
def put_agent_model(
    body: AgentModelUpsert,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service.upsert_agent_model(
        db,
        body,
        actor_user_id=admin["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/browser-runtimes")
def get_browser_runtimes(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> list[dict[str, Any]]:
    return service.list_browser_runtimes(db)


@router.post("/browser-runtimes", status_code=201)
def post_browser_runtime(
    body: BrowserRuntimeCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service.create_browser_runtime(
        db,
        body,
        actor_user_id=admin["user_id"],
        ip=client_ip(request, settings),
    )


@router.get("/schedules")
def get_schedules(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> list[dict[str, Any]]:
    return service.list_schedules(db)


@router.post("/schedules", status_code=201)
def post_schedule(
    body: GlobalScheduleCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service.create_global_schedule(
        db,
        body,
        actor_user_id=admin["user_id"],
        ip=client_ip(request, settings),
    )


@router.post("/warehouse-connectors/test")
def post_warehouse_test(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
    body: Annotated[dict[str, Any], Body()] = None,
) -> dict[str, Any]:
    """Sync Snowflake probe (≤20s). Soft-fail HTTP 200 {ok:false,…}; never logs secrets."""
    from rtb_backend.auth.audit import write_admin_audit
    from rtb_backend.errors import ApiError
    from rtb_backend.warehouse.probe import allow_warehouse_test, run_warehouse_test

    uid = admin["user_id"]
    if not allow_warehouse_test(f"wh_test:{uid}"):
        raise ApiError(429, "rate_limited")
    payload = body or {}
    result = run_warehouse_test(db, body=payload, actor_user_id=uid)
    target = payload.get("connector_id")
    meta: dict[str, Any] = {"ok": bool(result.get("ok"))}
    if not target:
        meta["unsaved"] = True
    write_admin_audit(
        db,
        actor_user_id=uid,
        action="warehouse.test",
        target_type="warehouse_connector",
        target_id=str(target) if target else None,
        ip=client_ip(request, settings),
        meta=meta,
    )
    return result


@router.get("/warehouse-connectors")
def get_warehouses(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> list[dict[str, Any]]:
    return service_6b.list_warehouses(db)


@router.post("/warehouse-connectors", status_code=201)
def post_warehouse(
    body: WarehouseCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service_6b.create_warehouse(
        db, body, actor_user_id=admin["user_id"], ip=client_ip(request, settings)
    )


@router.patch("/warehouse-connectors/{wid}")
def patch_warehouse(
    wid: UUID,
    body: WarehousePatch,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service_6b.patch_warehouse(
        db, wid, body, actor_user_id=admin["user_id"], ip=client_ip(request, settings)
    )


@router.get("/warehouse-connectors/{wid}/delete-preview")
def preview_warehouse(
    wid: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service_6b.preview_delete_warehouse(db, wid)


@router.delete("/warehouse-connectors/{wid}", status_code=204, response_class=Response)
def delete_warehouse(
    wid: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> Response:
    service_6b.delete_warehouse(
        db, wid, actor_user_id=admin["user_id"], ip=client_ip(request, settings)
    )
    return Response(status_code=204)


@router.get("/credential-profiles")
def get_credentials(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> list[dict[str, Any]]:
    return service_6b.list_credentials(db)


@router.post("/credential-profiles", status_code=201)
def post_credential(
    body: CredentialCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service_6b.create_credential(
        db, body, actor_user_id=admin["user_id"], ip=client_ip(request, settings)
    )


@router.patch("/credential-profiles/{cid}")
def patch_credential(
    cid: UUID,
    body: CredentialPatch,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service_6b.patch_credential(
        db, cid, body, actor_user_id=admin["user_id"], ip=client_ip(request, settings)
    )


@router.get("/credential-profiles/{cid}/delete-preview")
def preview_credential(
    cid: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service_6b.preview_delete_credential(db, cid)


@router.delete("/credential-profiles/{cid}", status_code=204, response_class=Response)
def delete_credential(
    cid: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> Response:
    service_6b.delete_credential(
        db, cid, actor_user_id=admin["user_id"], ip=client_ip(request, settings)
    )
    return Response(status_code=204)


