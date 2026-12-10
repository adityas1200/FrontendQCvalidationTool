from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from rtb_backend.errors import ApiError

Scope = Literal["project", "report"]
SQL_TEXT_MAX_BYTES = 100 * 1024
NAME_MAX = 200
TAGS_MAX = 50


def validate_template_fields(
    *,
    name: str | None = None,
    sql_text: str | None = None,
    tags: list[str] | None = None,
    parameters: Any = None,
    check_parameters: bool = False,
) -> None:
    if name is not None:
        n = name.strip()
        if len(n) < 1 or len(n) > NAME_MAX:
            raise ApiError(400, "invalid_input")
    if sql_text is not None:
        if len(sql_text.encode("utf-8")) > SQL_TEXT_MAX_BYTES:
            raise ApiError(400, "invalid_input")
        if len(sql_text) < 1:
            raise ApiError(400, "invalid_input")
    if tags is not None and len(tags) > TAGS_MAX:
        raise ApiError(400, "invalid_input")
    if check_parameters and parameters is not None and not isinstance(parameters, dict):
        raise ApiError(400, "invalid_input")


class SqlTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    sql_text: str = Field(min_length=1)
    scope: Scope = "project"
    report_id: UUID | None = None
    parameters: dict[str, Any] | None = None
    tags: list[str] | None = None

    @field_validator("parameters", mode="before")
    @classmethod
    def parameters_must_be_object(cls, v: Any) -> Any:
        if v is None:
            return v
        if not isinstance(v, dict):
            raise ValueError("invalid_input")
        return v

    @model_validator(mode="after")
    def limits(self) -> SqlTemplateCreate:
        try:
            validate_template_fields(
                name=self.name,
                sql_text=self.sql_text,
                tags=self.tags,
                parameters=self.parameters,
                check_parameters=self.parameters is not None,
            )
        except ApiError as e:
            raise ValueError(e.error) from e
        return self


class SqlTemplatePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    sql_text: str | None = Field(default=None, min_length=1)
    scope: Scope | None = None
    report_id: UUID | None = None
    parameters: dict[str, Any] | None = None
    tags: list[str] | None = None

    @field_validator("parameters", mode="before")
    @classmethod
    def parameters_must_be_object(cls, v: Any) -> Any:
        if v is None:
            return v
        if not isinstance(v, dict):
            raise ValueError("invalid_input")
        return v

    @model_validator(mode="after")
    def limits(self) -> SqlTemplatePatch:
        data = self.model_dump(exclude_unset=True)
        try:
            validate_template_fields(
                name=data.get("name"),
                sql_text=data.get("sql_text"),
                tags=data.get("tags"),
                parameters=data.get("parameters"),
                check_parameters="parameters" in data,
            )
        except ApiError as e:
            raise ValueError(e.error) from e
        return self


class SqlTemplateOut(BaseModel):
    id: UUID
    name: str
    sql_text: str
    scope: str
    report_id: UUID | None
    report_name: str | None = None
    parameters: Any = None
    tags: list[str] | None = None
    created_at: datetime
    used_by: int = 0


class SqlTemplateListOut(BaseModel):
    items: list[SqlTemplateOut]
    limit: int
    offset: int


class SqlTemplateUsageOut(BaseModel):
    id: UUID
    used_by: int
    reports: int
    scripts: int


class ReportOption(BaseModel):
    id: UUID
    name: str


class ReportOptionsOut(BaseModel):
    items: list[ReportOption]
