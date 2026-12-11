from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

NAME_MAX = 200
URL_MAX = 2000
CRON_MAX = 200
TZ_MAX = 100
MODEL_MAX = 200
PROVIDER_MAX = 100
EXTRA_JSON_MAX = 32 * 1024
TEMPLATE_MAX = 64 * 1024
INSTRUCTION_MAX = 32 * 1024

LLM_KINDS = frozenset(
    {"ai_gateway", "openai", "anthropic", "google", "azure_openai", "bedrock", "custom_wrapper"}
)
AGENT_KEYS = frozenset(
    {"scrape", "scenarios", "scripts", "warehouse", "orchestrate", "analyze", "heal"}
)
ScopeType = Literal["workstream", "report"]
Comparator = Literal["gte", "lte", "eq", "gt", "lt"]


class LlmProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    kind: str = Field(min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=URL_MAX)
    model_default: str | None = Field(default=None, max_length=MODEL_MAX)
    api_key_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    wrapper_payload_template: str | None = Field(default=None, max_length=TEMPLATE_MAX)
    extra: dict[str, Any] | None = None


class AgentModelUpsert(BaseModel):
    agent_key: str = Field(min_length=1, max_length=64)
    llm_provider_id: UUID | None = None
    model: str | None = Field(default=None, max_length=MODEL_MAX)
    temperature: float | None = None
    system_instruction: str | None = Field(default=None, max_length=INSTRUCTION_MAX)
    clear_llm_provider: bool = False
    clear_system_instruction: bool = False


class BrowserRuntimeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    provider: str | None = Field(default=None, max_length=PROVIDER_MAX)
    ws_endpoint_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    extra: dict[str, Any] | None = None
    clear_ws_endpoint_secret: bool = False


class GlobalScheduleCreate(BaseModel):
    scope_type: ScopeType
    scope_id: UUID
    cron: str = Field(min_length=1, max_length=CRON_MAX)
    enabled: bool = True
    comparator: Comparator = "eq"
    timezone: str = Field(default="UTC", min_length=1, max_length=TZ_MAX)


WH_KINDS = frozenset(
    {"snowflake", "redshift", "databricks", "bigquery", "postgres", "rest", "mock"}
)
AuthMethod = Literal["password", "sso", "token", "keypair"]


class WarehouseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    kind: str = Field(min_length=1, max_length=64)
    host: str | None = Field(default=None, max_length=URL_MAX)
    port: int | None = None
    account: str | None = Field(default=None, max_length=NAME_MAX)
    database: str | None = Field(default=None, max_length=NAME_MAX)
    schema_name: str | None = Field(default=None, max_length=NAME_MAX, alias="schema")
    warehouse: str | None = Field(default=None, max_length=NAME_MAX)
    role: str | None = Field(default=None, max_length=NAME_MAX)
    http_path: str | None = Field(default=None, max_length=URL_MAX)
    auth_method: str | None = Field(default=None, max_length=64)
    username: str | None = Field(default=None, max_length=NAME_MAX)
    password_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    token_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    extra: dict[str, Any] | None = None

    model_config = {"populate_by_name": True}


class WarehousePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    kind: str | None = Field(default=None, min_length=1, max_length=64)
    host: str | None = Field(default=None, max_length=URL_MAX)
    port: int | None = None
    account: str | None = Field(default=None, max_length=NAME_MAX)
    database: str | None = Field(default=None, max_length=NAME_MAX)
    schema_name: str | None = Field(default=None, max_length=NAME_MAX, alias="schema")
    warehouse: str | None = Field(default=None, max_length=NAME_MAX)
    role: str | None = Field(default=None, max_length=NAME_MAX)
    http_path: str | None = Field(default=None, max_length=URL_MAX)
    auth_method: str | None = Field(default=None, max_length=64)
    username: str | None = Field(default=None, max_length=NAME_MAX)
    password_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    token_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    extra: dict[str, Any] | None = None
    clear_password_secret: bool = False
    clear_token_secret: bool = False
    clear_extra_keys: list[str] | None = None

    model_config = {"populate_by_name": True}


class CredentialCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    login_url: str | None = Field(default=None, max_length=URL_MAX)
    username: str | None = Field(default=None, max_length=NAME_MAX)
    password_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    extra: dict[str, Any] | None = None


class CredentialPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    login_url: str | None = Field(default=None, max_length=URL_MAX)
    username: str | None = Field(default=None, max_length=NAME_MAX)
    password_secret_ref: str | None = Field(default=None, max_length=NAME_MAX)
    extra: dict[str, Any] | None = None
    clear_password_secret: bool = False
    clear_extra_keys: list[str] | None = None


class ApiTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    scope_type: ScopeType
    scope_id: UUID | None = None
