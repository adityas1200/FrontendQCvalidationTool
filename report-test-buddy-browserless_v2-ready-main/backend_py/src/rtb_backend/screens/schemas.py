from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

NAME_MAX = 200
TITLE_MAX = 200
PRERUN_CODE_MAX_BYTES = 500 * 1024
URL_MAX = 2000
CRON_MAX = 200
TZ_MAX = 100

Criticality = Literal["low", "medium", "high", "critical"]
ScenarioType = Literal[
    "warehouse_match",
    "reference_match",
    "trend",
    "range_check",
    "functional_check",
]
Comparator = Literal["gte", "lte", "eq", "gt", "lt"]


class WorkstreamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)


class WorkstreamPatch(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)


class ScreenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    url: str = Field(min_length=1, max_length=URL_MAX)
    workstream_id: UUID
    reference_url: str | None = Field(default=None, max_length=URL_MAX)
    credential_profile_id: UUID | None = None
    reference_credential_profile_id: UUID | None = None
    warehouse_connector_id: UUID | None = None
    default_sql_template_id: UUID | None = None
    brand_id: UUID | None = None


class ScreenPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    url: str | None = Field(default=None, min_length=1, max_length=URL_MAX)
    workstream_id: UUID | None = None
    reference_url: str | None = Field(default=None, max_length=URL_MAX)
    credential_profile_id: UUID | None = None
    reference_credential_profile_id: UUID | None = None
    warehouse_connector_id: UUID | None = None
    default_sql_template_id: UUID | None = None
    brand_id: UUID | None = None
    clear_default_sql_template: bool = False
    clear_reference_url: bool = False
    clear_credential_profile: bool = False
    clear_reference_credential_profile: bool = False
    clear_warehouse_connector: bool = False
    clear_brand: bool = False


class ScenarioCreate(BaseModel):
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    type: ScenarioType = "warehouse_match"
    criticality: Criticality = "medium"
    description: str | None = Field(default=None, max_length=4000)


class ScenarioPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    type: ScenarioType | None = None
    criticality: Criticality | None = None
    deferred: bool | None = None
    description: str | None = Field(default=None, max_length=4000)


class FilterMatrixPut(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


class PrerunPut(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    playwright_code: str = Field(default="")
    steps: list[Any] | dict[str, Any] | None = None


class ScheduleCreate(BaseModel):
    cron: str = Field(min_length=1, max_length=CRON_MAX)
    enabled: bool = True
    comparator: Comparator = "eq"
    timezone: str = Field(default="UTC", min_length=1, max_length=TZ_MAX)


class SchedulePatch(BaseModel):
    cron: str | None = Field(default=None, min_length=1, max_length=CRON_MAX)
    enabled: bool | None = None
    comparator: Comparator | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=TZ_MAX)
