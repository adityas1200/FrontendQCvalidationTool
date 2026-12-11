from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

# FE never sends these (src/ has zero existing_run_id). Rejected on HTTP; job-payload only.
HTTP_INTERNAL_ONLY_KEYS = frozenset({"existing_run_id", "parent_run_id", "exclude_run_id"})


class OrchestrateBody(BaseModel):
    """HTTP body for POST /orchestrate.

    Deno L1003–1018 fields except existing_run_id / parent_run_id / exclude_run_id
    (rejected on HTTP — see routes).
    """

    model_config = ConfigDict(extra="ignore")

    scope_type: Literal["workstream", "report", "scenario"]
    scope_id: str
    trigger_source: str = "manual"  # manual | schedule_manual | schedule | scenario_status_page | …
    concurrency: int | None = None
    single_combo_id: str | None = None
    schedule_id: str | None = None
    comparator_override: str | None = None  # gte|lte|eq|gt|lt


class OrchestrateStartResponse(BaseModel):
    run_id: str
    status: str
    concurrency: int
