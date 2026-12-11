from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class JobCreateBody(BaseModel):
    kind: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    dedupe_key: str | None = Field(default=None, max_length=512)
    run_id: UUID | None = None


class JobCreateResponse(BaseModel):
    job_id: UUID


class JobStatusResponse(BaseModel):
    job_id: UUID
    kind: str
    status: str
    progress: dict[str, Any] = Field(default_factory=dict)
    result_ref: str | None = None
    error_code: str | None = None
    run_id: UUID | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
