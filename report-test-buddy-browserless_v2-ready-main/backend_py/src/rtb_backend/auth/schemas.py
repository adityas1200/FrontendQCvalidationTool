from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class MeResponse(BaseModel):
    id: UUID
    email: str
    roles: list[str]
    must_change_password: bool = False


class UserCreateRequest(BaseModel):
    email: str
    temporary_password: str
    role: str = Field(default="user")


class UserPatchRequest(BaseModel):
    email: str | None = None
    role: str | None = None
    is_active: bool | None = None
    temporary_password: str | None = None


class UserResponse(BaseModel):
    id: UUID
    email: str
    roles: list[str]
    is_active: bool
    must_change_password: bool
