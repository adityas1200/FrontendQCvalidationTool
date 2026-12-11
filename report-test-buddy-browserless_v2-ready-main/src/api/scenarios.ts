import { apiFetch } from "./client";

export type ScenarioReportSummary = {
  id: string;
  name: string;
  url: string | null;
  reference_url: string | null;
  warehouse_connector_id: string | null;
  credential_profile_id: string | null;
  reference_credential_profile_id: string | null;
  default_sql_template_id: string | null;
};

export type ScenarioDetail = {
  id: string;
  report_id: string;
  title: string;
  description: string | null;
  type: string;
  criticality: string;
  status: string | null;
  deferred: boolean;
  created_at: string;
  prerun_id: string | null;
  reference_url: string | null;
  reports: ScenarioReportSummary;
};

export type ScenarioVersionMeta = {
  id: string;
  scenario_id: string;
  version: number;
  title: string | null;
  description: string | null;
  criticality: string | null;
  type: string | null;
  status: string | null;
  deferred: boolean;
  created_at: string;
};

export type CanonicalScript = {
  id: string;
  scenario_id: string;
  playwright_code: string;
  assertion_spec: Record<string, unknown>;
  sql_template_id: string | null;
  credential_profile_id: string | null;
  reference_credential_profile_id: string | null;
  created_at: string;
  has_code?: boolean;
};

export type ScriptVersionMeta = {
  id: string;
  script_id: string | null;
  scenario_id: string;
  version: number;
  sql_template_id: string | null;
  created_at: string;
  has_code: boolean;
  playwright_code_len: number;
};

export type FilterCombo = {
  id: string;
  scenario_id: string;
  label: string | null;
  filters: Record<string, string>;
  created_at?: string;
};

export type KeyMapRow = {
  id: string;
  report_id: string;
  fe_label: string;
  be_column: string;
};

export function fetchScenario(id: string) {
  return apiFetch<ScenarioDetail>(`/api/v1/scenarios/${id}`);
}

export function patchScenarioMeta(id: string, body: Record<string, unknown>) {
  return apiFetch<ScenarioDetail>(`/api/v1/scenarios/${id}`, {
    method: "PATCH",
    json: body,
  });
}

export function listScenarioVersions(id: string) {
  return apiFetch<{ items: ScenarioVersionMeta[] }>(
    `/api/v1/scenarios/${id}/scenario-versions`,
  );
}

export function fetchScenarioVersion(scenarioId: string, versionId: string) {
  return apiFetch<ScenarioVersionMeta>(
    `/api/v1/scenarios/${scenarioId}/scenario-versions/${versionId}`,
  );
}

export function duplicateScenarioById(id: string) {
  return apiFetch<{ id: string; title: string }>(
    `/api/v1/scenarios/${id}/duplicate`,
    { method: "POST" },
  );
}

export function fetchCanonicalScriptApi(id: string) {
  return apiFetch<{ script: CanonicalScript | null }>(
    `/api/v1/scenarios/${id}/script`,
  );
}

export function putCanonicalScriptApi(
  id: string,
  body: Record<string, unknown>,
) {
  return apiFetch<CanonicalScript>(`/api/v1/scenarios/${id}/script`, {
    method: "PUT",
    json: body,
  });
}

export function listScriptVersions(id: string) {
  return apiFetch<{ items: ScriptVersionMeta[] }>(
    `/api/v1/scenarios/${id}/script-versions`,
  );
}

export function fetchScriptVersion(scenarioId: string, versionId: string) {
  return apiFetch<
    ScriptVersionMeta & {
      playwright_code: string;
      assertion_spec: Record<string, unknown>;
    }
  >(`/api/v1/scenarios/${scenarioId}/script-versions/${versionId}`);
}

export function patchScriptCredentials(
  id: string,
  body: {
    field: "credential_profile_id" | "reference_credential_profile_id";
    value: string | null;
  },
) {
  return apiFetch(`/api/v1/scenarios/${id}/script/credentials`, {
    method: "POST",
    json: body,
  });
}

export function applyCredentialsToReport(
  id: string,
  body: {
    field: "credential_profile_id" | "reference_credential_profile_id";
    value: string | null;
  },
) {
  return apiFetch(`/api/v1/scenarios/${id}/apply-credentials`, {
    method: "POST",
    json: body,
  });
}

export function patchReportBinds(scenarioId: string, body: Record<string, unknown>) {
  return apiFetch(`/api/v1/scenarios/${scenarioId}/report-binds`, {
    method: "PATCH",
    json: body,
  });
}

export function listFilterMatrix(scenarioId: string) {
  return apiFetch<{ items: FilterCombo[] }>(
    `/api/v1/scenarios/${scenarioId}/filter-matrix`,
  );
}

export function createFilterCombo(
  scenarioId: string,
  body: { label?: string | null; filters: Record<string, string> },
) {
  return apiFetch<FilterCombo>(`/api/v1/scenarios/${scenarioId}/filter-matrix`, {
    method: "POST",
    json: body,
  });
}

export function updateFilterCombo(
  scenarioId: string,
  comboId: string,
  body: { label?: string | null; filters: Record<string, string> },
) {
  return apiFetch<FilterCombo>(
    `/api/v1/scenarios/${scenarioId}/filter-matrix/${comboId}`,
    { method: "PATCH", json: body },
  );
}

export function deleteFilterCombo(scenarioId: string, comboId: string) {
  return apiFetch(`/api/v1/scenarios/${scenarioId}/filter-matrix/${comboId}`, {
    method: "DELETE",
  });
}

export function applyFilterComboApi(
  scenarioId: string,
  body: {
    scope: "report" | "workstream";
    combo_id?: string;
    label?: string | null;
    filters?: Record<string, string>;
  },
) {
  return apiFetch<{ targets: number; inserted: number; skipped: number }>(
    `/api/v1/scenarios/${scenarioId}/filter-matrix/apply`,
    { method: "POST", json: body },
  );
}

export function applyAllFilterCombosApi(
  scenarioId: string,
  scope: "report" | "workstream",
) {
  return apiFetch<{ targets: number; inserted: number; skipped: number }>(
    `/api/v1/scenarios/${scenarioId}/filter-matrix/apply-all`,
    { method: "POST", json: { scope } },
  );
}

export function listFilterKeyMap(reportId: string) {
  return apiFetch<{ items: KeyMapRow[] }>(
    `/api/v1/screens/${reportId}/filter-key-map`,
  );
}

export function createFilterKeyMap(
  reportId: string,
  body: { fe_label: string; be_column: string },
) {
  return apiFetch<KeyMapRow>(`/api/v1/screens/${reportId}/filter-key-map`, {
    method: "POST",
    json: body,
  });
}

export function updateFilterKeyMap(
  reportId: string,
  mapId: string,
  body: { fe_label: string; be_column: string },
) {
  return apiFetch<KeyMapRow>(`/api/v1/screens/${reportId}/filter-key-map/${mapId}`, {
    method: "PATCH",
    json: body,
  });
}

export function deleteFilterKeyMap(reportId: string, mapId: string) {
  return apiFetch(`/api/v1/screens/${reportId}/filter-key-map/${mapId}`, {
    method: "DELETE",
  });
}

export function pushFilterKeyMapToWorkstream(reportId: string) {
  return apiFetch<{
    targets: number;
    inserted: number;
    updated: number;
    skipped: number;
    written: number;
  }>(`/api/v1/screens/${reportId}/filter-key-map/push-workstream`, {
    method: "POST",
  });
}

/** Light meta for history / latest-state lists (no actual/expected/diff/analysis). */
export type ScenarioResultMeta = {
  id: string;
  run_id: string | null;
  scenario_id: string | null;
  status: string | null;
  created_at: string;
  has_analysis?: boolean;
  has_screenshot?: boolean;
  screenshot_available?: boolean;
  screenshot_url?: string | null;
};

export type ScenarioResultDetail = ScenarioResultMeta & {
  analysis?: string | null;
  actual?: Record<string, unknown> | null;
  expected?: Record<string, unknown> | null;
  diff?: unknown;
};

export function fetchLatestResults(
  scenarioId: string,
  opts?: { days?: number; limit?: number; offset?: number },
) {
  const sp = new URLSearchParams();
  if (opts?.days != null) sp.set("days", String(opts.days));
  if (opts?.limit != null) sp.set("limit", String(opts.limit));
  if (opts?.offset != null) sp.set("offset", String(opts.offset));
  const qs = sp.toString();
  return apiFetch<{ items: ScenarioResultMeta[]; total: number; days: number }>(
    `/api/v1/scenarios/${scenarioId}/latest-results${qs ? `?${qs}` : ""}`,
  );
}

export function fetchLatestState(scenarioId: string, limit = 200) {
  return apiFetch<{ items: ScenarioResultMeta[] }>(
    `/api/v1/scenarios/${scenarioId}/latest-state?limit=${limit}`,
  );
}

export function fetchScenarioResult(scenarioId: string, resultId: string) {
  return apiFetch<ScenarioResultDetail>(
    `/api/v1/scenarios/${scenarioId}/results/${resultId}`,
  );
}

export function syncScenarioResultsApi(
  scenarioId: string,
  body: {
    run_id: string;
    rows: Array<{
      id?: string;
      status: string;
      actual?: Record<string, unknown> | null;
      expected?: Record<string, unknown> | null;
      diff?: unknown;
      analysis?: string | null;
    }>;
    expected_status?: string;
    expected_summary?: Record<string, unknown>;
  },
) {
  return apiFetch<{
    run_id: string;
    updated: number;
    inserted: number;
    summary: Record<string, unknown>;
    status: string;
  }>(`/api/v1/scenarios/${scenarioId}/results/sync`, {
    method: "POST",
    json: body,
  });
}

/** T7: run-scoped results for persistWarehouseExpected. */
export function fetchRunResults(scenarioId: string, runId: string, limit = 200) {
  return apiFetch<{ items: ScenarioResultDetail[]; limit: number }>(
    `/api/v1/scenarios/${scenarioId}/run-results?run_id=${encodeURIComponent(runId)}&limit=${limit}`,
  );
}

/** #8 run-warehouse-sql — enqueue job; poll via pollJobUntilDone. */
export function enqueueRunSql(
  scenarioId: string,
  body: {
    sql?: string | null;
    sql_template_id?: string | null;
    filters?: Record<string, unknown> | null;
    filter_pairs?: Array<{ be: string; value: string; fe?: string }>;
    where_clause?: string | null;
    limit?: number;
  },
) {
  return apiFetch<{ job_id: string }>(`/api/v1/scenarios/${scenarioId}/run-sql`, {
    method: "POST",
    json: body,
  });
}

export function fetchResultDeletePreview(scenarioId: string, resultId: string) {
  return apiFetch<{
    result_id: string;
    run_id: string | null;
    results_to_remove: number;
    runs_to_remove: number;
    remaining_on_run: number;
  }>(`/api/v1/scenarios/${scenarioId}/results/${resultId}/delete-preview`);
}

export function deleteScenarioResult(scenarioId: string, resultId: string) {
  return apiFetch<{
    deleted: boolean;
    results_deleted: number;
    runs_deleted: number;
  }>(`/api/v1/scenarios/${scenarioId}/results/${resultId}`, {
    method: "DELETE",
  });
}
