from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from rtb_backend.json_codec import json_dumps
from rtb_backend.screens.schemas import Criticality, ScenarioType

TITLE_MAX = 500
DESC_MAX = 32 * 1024  # 32 KiB
STATUS_MAX = 100
VERSIONS_DEFAULT = 50
VERSIONS_MAX = 200

# G2: no CHECK on scenarios.status in db/rds (free text, default 'active').
# Only 'active' appears in FE/seeds today; accept any non-empty ≤ STATUS_MAX so
# history restore of legacy values does not 400. Re-check Lovable backup distincts.
PLAYWRIGHT_CODE_MAX = 512 * 1024
ASSERTION_SPEC_MAX = 768 * 1024
FILTERS_JSON_MAX = 32 * 1024
LABEL_MAX = 200
RESULT_JSON_MAX = 2 * 1024 * 1024  # 2 MiB per actual/expected/diff/analysis
REF_CODE_KEY = "__reference_playwright_code"


class ScenarioEditorPatch(BaseModel):
    """Meta patch for ScenarioDetail (includes status for history restore)."""

    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    type: ScenarioType | None = None
    criticality: Criticality | None = None
    deferred: bool | None = None
    description: str | None = Field(default=None, max_length=DESC_MAX)
    status: str | None = Field(default=None, min_length=1, max_length=STATUS_MAX)


class ScriptPut(BaseModel):
    playwright_code: str | None = None
    assertion_spec: dict[str, Any] | None = None
    sql_template_id: UUID | None = None
    clear_sql_template: bool = False
    credential_profile_id: UUID | None = None
    clear_credential_profile: bool = False
    reference_credential_profile_id: UUID | None = None
    clear_reference_credential_profile: bool = False
    preferred_id: UUID | None = None
    # When True, assertion_spec.__reference_playwright_code from the body is applied
    # (reference editor). When False/omitted, server preserves existing reference code (G1).
    update_reference_code: bool = False

    @model_validator(mode="after")
    def size_limits(self) -> ScriptPut:
        if self.playwright_code is not None:
            if len(self.playwright_code.encode("utf-8")) > PLAYWRIGHT_CODE_MAX:
                raise ValueError("invalid_input")
        if self.assertion_spec is not None:
            import json

            blob = json.dumps(self.assertion_spec, separators=(",", ":"))
            if len(blob.encode("utf-8")) > ASSERTION_SPEC_MAX:
                raise ValueError("invalid_input")
        return self


class FilterComboIn(BaseModel):
    label: str | None = Field(default=None, max_length=LABEL_MAX)
    filters: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def filters_size(self) -> FilterComboIn:
        import json

        blob = json.dumps(self.filters, separators=(",", ":"))
        if len(blob.encode("utf-8")) > FILTERS_JSON_MAX:
            raise ValueError("invalid_input")
        return self


class FilterMatrixPut(BaseModel):
    items: list[FilterComboIn] = Field(default_factory=list)


class FilterApplyBody(BaseModel):
    scope: Literal["report", "workstream"] = "report"
    label: str | None = Field(default=None, max_length=LABEL_MAX)
    filters: dict[str, Any] = Field(default_factory=dict)
    combo_id: UUID | None = None  # optional: copy existing combo

    @model_validator(mode="after")
    def filters_size(self) -> FilterApplyBody:
        import json

        blob = json.dumps(self.filters, separators=(",", ":"))
        if len(blob.encode("utf-8")) > FILTERS_JSON_MAX:
            raise ValueError("invalid_input")
        return self


class FilterApplyAllBody(BaseModel):
    scope: Literal["report", "workstream"] = "report"


class KeyMapIn(BaseModel):
    fe_label: str = Field(min_length=1, max_length=LABEL_MAX)
    be_column: str = Field(min_length=1, max_length=LABEL_MAX)


class ApplyCredentialsBody(BaseModel):
    field: Literal["credential_profile_id", "reference_credential_profile_id"]
    value: UUID | None = None  # null = clear / use report default on scripts


class ReportBindPatch(BaseModel):
    """Scenario-editor binds on the parent report (warehouse / reference URL / default creds)."""

    warehouse_connector_id: UUID | None = None
    clear_warehouse_connector: bool = False
    reference_url: str | None = Field(default=None, max_length=2000)
    clear_reference_url: bool = False
    credential_profile_id: UUID | None = None
    clear_credential_profile: bool = False
    reference_credential_profile_id: UUID | None = None
    clear_reference_credential_profile: bool = False
    default_sql_template_id: UUID | None = None
    clear_default_sql_template: bool = False


# --- 7c results ---

LATEST_RESULTS_DEFAULT = 80
LATEST_RESULTS_MAX = 200
LATEST_STATE_DEFAULT = 200
LATEST_STATE_MAX = 500
HISTORY_DAYS_DEFAULT = 30
HISTORY_DAYS_MAX = 90
ANALYSIS_MAX = 32 * 1024
STATUS_RESULT_MAX = 64


class ResultsSyncRow(BaseModel):
    id: UUID | None = None
    status: str = Field(min_length=1, max_length=STATUS_RESULT_MAX)
    actual: dict[str, Any] | None = None
    expected: dict[str, Any] | None = None
    diff: Any = None
    analysis: str | None = Field(default=None, max_length=ANALYSIS_MAX)

    @model_validator(mode="after")
    def json_sizes(self) -> ResultsSyncRow:
        for field in ("actual", "expected", "diff"):
            val = getattr(self, field)
            if val is None:
                continue
            try:
                blob = json_dumps(val, separators=(",", ":"))
            except TypeError as e:
                # API bodies are JSON-only. Fail at validation rather than later during JSONB write.
                raise ValueError("invalid_input") from e
            if len(blob.encode("utf-8")) > RESULT_JSON_MAX:
                raise ValueError("invalid_input")
        return self


class ResultsSyncBody(BaseModel):
    run_id: UUID
    rows: list[ResultsSyncRow] = Field(default_factory=list, max_length=200)
    # Optimistic concurrency (parity with resultSync.ts filter on status+summary).
    expected_status: str | None = Field(default=None, max_length=64)
    expected_summary: dict[str, Any] | None = None
