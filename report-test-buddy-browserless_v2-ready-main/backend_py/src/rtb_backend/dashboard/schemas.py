from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class DashboardCounts(BaseModel):
    scenarios: int
    passed: int
    failed: int
    pending: int
    ran: int


class DashboardWorkstream(BaseModel):
    id: UUID | str
    name: str
    pass_: int = Field(alias="pass")
    fail: int
    total: int

    model_config = {"populate_by_name": True}


class DashboardScenario(BaseModel):
    id: UUID
    title: str
    criticality: str
    type: str | None = None
    report_id: UUID | None = None
    report_name: str | None = None
    workstream_id: UUID | str
    workstream_name: str
    overall_status: str
    latest_result_id: UUID | None = None
    latest_analysis: str | None = None
    latest_criticality: str | None = None


class DashboardSummaryOut(BaseModel):
    counts: DashboardCounts
    workstreams: list[dict[str, Any]]
    scenarios: list[dict[str, Any]]
    last_run_by_report: dict[str, str]
    truncated: bool
    limit: int
