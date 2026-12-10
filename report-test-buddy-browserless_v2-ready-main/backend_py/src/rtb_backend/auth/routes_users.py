from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from rtb_backend.auth import service_users
from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import SettingsDep, get_db, require_admin
from rtb_backend.auth.schemas import UserCreateRequest, UserPatchRequest, UserResponse

router = APIRouter(prefix="/api/v1/users", tags=["users"])


@router.get("", response_model=list[UserResponse])
def list_users(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> list[UserResponse]:
    return [UserResponse(**u) for u in service_users.list_users(db)]


@router.post("", response_model=UserResponse, status_code=201)
def create_user(
    body: UserCreateRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> UserResponse:
    created = service_users.create_user(
        db,
        email=body.email,
        temporary_password=body.temporary_password,
        role=body.role,
        actor_user_id=admin["user_id"],
        ip=client_ip(request, settings),
    )
    db.commit()
    return UserResponse(**created)


@router.get("/{user_id}/delete-preview")
def user_delete_preview(
    user_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[dict[str, Any], Depends(require_admin)],
) -> dict[str, Any]:
    return service_users.delete_preview(db, user_id)


@router.patch("/{user_id}", response_model=UserResponse)
def patch_user(
    user_id: UUID,
    body: UserPatchRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> UserResponse:
    updated = service_users.patch_user(
        db,
        user_id,
        actor_user_id=admin["user_id"],
        email=body.email,
        role=body.role,
        is_active=body.is_active,
        temporary_password=body.temporary_password,
        ip=client_ip(request, settings),
    )
    db.commit()
    return UserResponse(**updated)


@router.delete("/{user_id}", status_code=204, response_class=Response)
def delete_user(
    user_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    admin: Annotated[dict[str, Any], Depends(require_admin)],
) -> Response:
    service_users.delete_user(
        db,
        user_id,
        actor_user_id=admin["user_id"],
        ip=client_ip(request, settings),
    )
    db.commit()
    return Response(status_code=204)
