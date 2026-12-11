import { apiFetch } from "./client";

export type LlmProvider = {
  id: string;
  name: string;
  kind: string;
  base_url?: string | null;
  model_default?: string | null;
  created_at?: string | null;
  has_api_key_secret: boolean;
  has_wrapper_payload_template: boolean;
  extra?: Record<string, unknown>;
};

export type AgentModel = {
  agent_key: string;
  id: string | null;
  llm_provider_id: string | null;
  model: string | null;
  temperature: number | null;
  system_instruction: string | null;
};

export type BrowserRuntime = {
  id: string;
  name: string;
  provider?: string | null;
  created_at?: string | null;
  has_ws_secret: boolean;
  extra?: Record<string, unknown>;
};

export type GlobalSchedule = {
  id: string;
  scope_type: "workstream" | "report";
  scope_id: string | null;
  cron: string;
  enabled: boolean;
  last_run_at?: string | null;
  next_run_at?: string | null;
  created_at?: string | null;
  comparator?: string | null;
  timezone?: string | null;
};

export function listLlmProviders() {
  return apiFetch<LlmProvider[]>("/api/v1/settings/llm-providers");
}

export function createLlmProvider(body: {
  name: string;
  kind: string;
  base_url?: string | null;
  model_default?: string | null;
  api_key_secret_ref?: string | null;
  wrapper_payload_template?: string | null;
  extra?: Record<string, unknown>;
}) {
  return apiFetch<LlmProvider>("/api/v1/settings/llm-providers", {
    method: "POST",
    json: body,
  });
}

export function listAgentModels() {
  return apiFetch<AgentModel[]>("/api/v1/settings/agent-models");
}

export function upsertAgentModel(body: {
  agent_key: string;
  llm_provider_id?: string | null;
  model?: string | null;
  temperature?: number | null;
  system_instruction?: string | null;
  clear_llm_provider?: boolean;
  clear_system_instruction?: boolean;
}) {
  return apiFetch<AgentModel>("/api/v1/settings/agent-models", {
    method: "PUT",
    json: body,
  });
}

export function listBrowserRuntimes() {
  return apiFetch<BrowserRuntime[]>("/api/v1/settings/browser-runtimes");
}

export function createBrowserRuntime(body: {
  name: string;
  provider?: string | null;
  ws_endpoint_secret_ref?: string | null;
  extra?: Record<string, unknown>;
  clear_ws_endpoint_secret?: boolean;
}) {
  return apiFetch<BrowserRuntime>("/api/v1/settings/browser-runtimes", {
    method: "POST",
    json: body,
  });
}

export function listGlobalSchedules() {
  return apiFetch<GlobalSchedule[]>("/api/v1/settings/schedules");
}

export function createGlobalSchedule(body: {
  scope_type: "workstream" | "report";
  scope_id: string;
  cron: string;
  enabled?: boolean;
  comparator?: string;
  timezone?: string;
}) {
  return apiFetch<GlobalSchedule>("/api/v1/settings/schedules", {
    method: "POST",
    json: body,
  });
}

export type WarehouseConnector = {
  id: string;
  name: string;
  kind: string;
  host?: string | null;
  port?: number | null;
  account?: string | null;
  database?: string | null;
  schema?: string | null;
  warehouse?: string | null;
  role?: string | null;
  http_path?: string | null;
  auth_method?: string | null;
  username?: string | null;
  created_at?: string | null;
  has_password_secret: boolean;
  has_token_secret: boolean;
  extra?: Record<string, unknown>;
  has_private_key_pem?: boolean;
  has_private_key_passphrase?: boolean;
  has_private_key_path?: boolean;
};

export type CredentialProfile = {
  id: string;
  name: string;
  login_url?: string | null;
  username?: string | null;
  created_at?: string | null;
  has_password_secret: boolean;
  extra?: Record<string, unknown>;
};

export type ApiTokenRow = {
  id: string;
  name: string;
  scopes: { scope_type?: string | null; scope_id?: string | null };
  last_used_at?: string | null;
  created_at?: string | null;
  token?: string;
};

export type SettingsDeletePreview = {
  kind: string;
  id: string;
  name: string;
  on_delete: string;
  counts: Record<string, number>;
  warning?: string;
  code_references?: string[];
};

export function listWarehouses() {
  return apiFetch<WarehouseConnector[]>("/api/v1/settings/warehouse-connectors");
}

export function createWarehouse(body: Record<string, unknown>) {
  return apiFetch<WarehouseConnector>("/api/v1/settings/warehouse-connectors", {
    method: "POST",
    json: body,
  });
}

export function patchWarehouse(id: string, body: Record<string, unknown>) {
  return apiFetch<WarehouseConnector>(`/api/v1/settings/warehouse-connectors/${id}`, {
    method: "PATCH",
    json: body,
  });
}

export function previewDeleteWarehouse(id: string) {
  return apiFetch<SettingsDeletePreview>(
    `/api/v1/settings/warehouse-connectors/${id}/delete-preview`,
  );
}

export function deleteWarehouse(id: string) {
  return apiFetch<void>(`/api/v1/settings/warehouse-connectors/${id}`, {
    method: "DELETE",
  });
}

export type WarehouseTestResult = {
  ok: boolean;
  auth_mode?: string;
  version?: string | number | null;
  message?: string;
  error?: string;
  hints?: string[];
};

/** Sync probe — soft-fail shape matches Deno (HTTP 200 even when ok:false). */
export function testWarehouseConnectivityApi(body: {
  connector_id?: string;
  connector?: Record<string, unknown>;
}) {
  return apiFetch<WarehouseTestResult>("/api/v1/settings/warehouse-connectors/test", {
    method: "POST",
    json: body,
  });
}

export function listCredentials() {
  return apiFetch<CredentialProfile[]>("/api/v1/settings/credential-profiles");
}

export function createCredential(body: Record<string, unknown>) {
  return apiFetch<CredentialProfile>("/api/v1/settings/credential-profiles", {
    method: "POST",
    json: body,
  });
}

export function patchCredential(id: string, body: Record<string, unknown>) {
  return apiFetch<CredentialProfile>(`/api/v1/settings/credential-profiles/${id}`, {
    method: "PATCH",
    json: body,
  });
}

export function previewDeleteCredential(id: string) {
  return apiFetch<SettingsDeletePreview>(
    `/api/v1/settings/credential-profiles/${id}/delete-preview`,
  );
}

export function deleteCredential(id: string) {
  return apiFetch<void>(`/api/v1/settings/credential-profiles/${id}`, {
    method: "DELETE",
  });
}

export function listApiTokens() {
  return apiFetch<ApiTokenRow[]>("/api/v1/settings/api-tokens");
}

export function createApiToken(body: {
  name: string;
  scope_type: "workstream" | "report";
  scope_id?: string | null;
}) {
  return apiFetch<ApiTokenRow>("/api/v1/settings/api-tokens", {
    method: "POST",
    json: body,
  });
}

export function previewDeleteApiToken(id: string) {
  return apiFetch<SettingsDeletePreview>(`/api/v1/settings/api-tokens/${id}/delete-preview`);
}

export function deleteApiToken(id: string) {
  return apiFetch<void>(`/api/v1/settings/api-tokens/${id}`, { method: "DELETE" });
}
