import { apiFetch } from "./client";

export type ScreensTree = {
  workstreams: Array<{ id: string; name: string; created_at?: string }>;
  screens: Array<{
    id: string;
    name: string;
    url: string;
    reference_url?: string | null;
    workstream_id: string;
    workstream_name?: string | null;
    pass: number;
    fail: number;
    pending: number;
    total: number;
  }>;
  truncated: boolean;
  limit: number;
  total: number;
};

export function fetchScreensTree(params: {
  q?: string;
  workstream_id?: string;
  limit?: number;
} = {}) {
  const q = new URLSearchParams();
  if (params.q) q.set("q", params.q);
  if (params.workstream_id) q.set("workstream_id", params.workstream_id);
  if (params.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return apiFetch<ScreensTree>(`/api/v1/screens/tree${qs ? `?${qs}` : ""}`);
}

export function fetchScreenDetail(reportId: string) {
  return apiFetch<Record<string, any>>(`/api/v1/screens/${reportId}`);
}

export function fetchScreenScenarios(
  reportId: string,
  params: { q?: string; include_deferred?: boolean; limit?: number; offset?: number } = {},
) {
  const q = new URLSearchParams();
  if (params.q) q.set("q", params.q);
  if (params.include_deferred === false) q.set("include_deferred", "false");
  if (params.limit) q.set("limit", String(params.limit));
  if (params.offset) q.set("offset", String(params.offset));
  const qs = q.toString();
  return apiFetch<{ items: any[]; truncated: boolean; total: number }>(
    `/api/v1/screens/${reportId}/scenarios${qs ? `?${qs}` : ""}`,
  );
}

export function fetchScreenPrerun(reportId: string) {
  return apiFetch<{ items: any[] }>(`/api/v1/screens/${reportId}/prerun`);
}

export function fetchScreenRuns(
  reportId: string,
  params: { scope_type: string; scope_id: string; limit?: number; offset?: number },
) {
  const q = new URLSearchParams();
  q.set("scope_type", params.scope_type);
  q.set("scope_id", params.scope_id);
  if (params.limit) q.set("limit", String(params.limit));
  if (params.offset != null) q.set("offset", String(params.offset));
  return apiFetch<{ items: any[]; truncated: boolean; total: number }>(
    `/api/v1/screens/${reportId}/runs?${q.toString()}`,
  );
}

export function fetchScreenSchedules(reportId: string) {
  return apiFetch<{ items: any[]; admin_only: boolean }>(
    `/api/v1/screens/${reportId}/schedules`,
  );
}

export function fetchWorkstreamSchedules(workstreamId: string) {
  return apiFetch<{ items: any[]; admin_only: boolean }>(
    `/api/v1/workstreams/${workstreamId}/schedules`,
  );
}

export function fetchScreenVersions(
  reportId: string,
  params: { kind: "scenario" | "script"; limit?: number; offset?: number },
) {
  const q = new URLSearchParams();
  q.set("kind", params.kind);
  if (params.limit) q.set("limit", String(params.limit));
  if (params.offset != null) q.set("offset", String(params.offset));
  return apiFetch<{ items: any[]; truncated: boolean; total: number }>(
    `/api/v1/screens/${reportId}/versions?${q.toString()}`,
  );
}

export function fetchScenarioVersionSnapshot(reportId: string, versionId: string) {
  return apiFetch<Record<string, any>>(
    `/api/v1/screens/${reportId}/versions/scenario/${versionId}`,
  );
}

export function fetchScriptVersionSnapshot(reportId: string, versionId: string) {
  return apiFetch<Record<string, any>>(
    `/api/v1/screens/${reportId}/versions/script/${versionId}`,
  );
}

export type DeletePreview = {
  kind: string;
  id: string;
  name?: string;
  title?: string;
  counts: Record<string, number>;
};

export function formatDeleteCounts(counts: Record<string, number>): string {
  const parts = Object.entries(counts)
    .filter(([, n]) => n > 0)
    .map(([k, n]) => `${k.replace(/_/g, " ")}: ${n}`);
  return parts.length ? parts.join(", ") : "no child rows";
}

export function fetchScreenOptions() {
  return apiFetch<{
    credentials: Array<{ id: string; name: string; username?: string }>;
    warehouses: Array<{ id: string; name: string; kind?: string }>;
    sql_templates: Array<{ id: string; name: string; scope: string; report_id?: string | null }>;
  }>("/api/v1/screens/options");
}

export function createWorkstream(body: { name: string }) {
  return apiFetch<{ id: string; name: string }>("/api/v1/workstreams", {
    method: "POST",
    json: body,
  });
}

export function patchWorkstream(id: string, body: { name: string }) {
  return apiFetch<{ id: string; name: string }>(`/api/v1/workstreams/${id}`, {
    method: "PATCH",
    json: body,
  });
}

export function previewDeleteWorkstream(id: string) {
  return apiFetch<DeletePreview>(`/api/v1/workstreams/${id}/delete-preview`);
}

export function deleteWorkstreamApi(id: string) {
  return apiFetch<{ deleted: boolean; counts: Record<string, number> }>(
    `/api/v1/workstreams/${id}`,
    { method: "DELETE" },
  );
}

export function duplicateWorkstreamApi(id: string) {
  return apiFetch<{ id: string; name: string }>(`/api/v1/workstreams/${id}/duplicate`, {
    method: "POST",
  });
}

export function createScreen(body: Record<string, unknown>) {
  return apiFetch<{ id: string; name: string }>("/api/v1/screens", {
    method: "POST",
    json: body,
  });
}

export function patchScreen(id: string, body: Record<string, unknown>) {
  return apiFetch<{ id: string; name: string; default_sql_template_id?: string | null }>(
    `/api/v1/screens/${id}`,
    { method: "PATCH", json: body },
  );
}

export function previewDeleteScreen(id: string) {
  return apiFetch<DeletePreview>(`/api/v1/screens/${id}/delete-preview`);
}

export function deleteScreenApi(id: string) {
  return apiFetch<{ deleted: boolean; counts: Record<string, number> }>(
    `/api/v1/screens/${id}`,
    { method: "DELETE" },
  );
}

export function duplicateScreenApi(id: string) {
  return apiFetch<{ id: string; name: string }>(`/api/v1/screens/${id}/duplicate`, {
    method: "POST",
  });
}

export function createScenario(reportId: string, body: Record<string, unknown>) {
  return apiFetch<{ id: string; title: string }>(
    `/api/v1/screens/${reportId}/scenarios`,
    { method: "POST", json: body },
  );
}

export function patchScenario(reportId: string, scenarioId: string, body: Record<string, unknown>) {
  return apiFetch<{ id: string; title: string }>(
    `/api/v1/screens/${reportId}/scenarios/${scenarioId}`,
    { method: "PATCH", json: body },
  );
}

export function previewDeleteScenario(reportId: string, scenarioId: string) {
  return apiFetch<DeletePreview>(
    `/api/v1/screens/${reportId}/scenarios/${scenarioId}/delete-preview`,
  );
}

export function deleteScenarioApi(reportId: string, scenarioId: string) {
  return apiFetch<{ deleted: boolean }>(
    `/api/v1/screens/${reportId}/scenarios/${scenarioId}`,
    { method: "DELETE" },
  );
}

export function duplicateScenarioApi(reportId: string, scenarioId: string) {
  return apiFetch<{ id: string; title: string }>(
    `/api/v1/screens/${reportId}/scenarios/${scenarioId}/duplicate`,
    { method: "POST" },
  );
}

export function putPrerun(reportId: string, body: { name: string; playwright_code: string }) {
  return apiFetch(`/api/v1/screens/${reportId}/prerun`, { method: "PUT", json: body });
}

export function cancelRunApi(runId: string, cancelled_from = "screens_ui") {
  return apiFetch(`/api/v1/runs/${runId}/cancel`, {
    method: "POST",
    json: { cancelled_from },
  });
}

export function deleteRunApi(runId: string) {
  return apiFetch(`/api/v1/runs/${runId}`, { method: "DELETE" });
}

export function createScheduleApi(reportId: string, body: Record<string, unknown>) {
  return apiFetch(`/api/v1/screens/${reportId}/schedules`, { method: "POST", json: body });
}

export function patchScheduleApi(reportId: string, scheduleId: string, body: Record<string, unknown>) {
  return apiFetch(`/api/v1/screens/${reportId}/schedules/${scheduleId}`, {
    method: "PATCH",
    json: body,
  });
}

export function deleteScheduleApi(reportId: string, scheduleId: string) {
  return apiFetch<void>(`/api/v1/screens/${reportId}/schedules/${scheduleId}`, {
    method: "DELETE",
  });
}

export function createWorkstreamScheduleApi(workstreamId: string, body: Record<string, unknown>) {
  return apiFetch(`/api/v1/workstreams/${workstreamId}/schedules`, { method: "POST", json: body });
}

export function patchWorkstreamScheduleApi(
  workstreamId: string,
  scheduleId: string,
  body: Record<string, unknown>,
) {
  return apiFetch(`/api/v1/workstreams/${workstreamId}/schedules/${scheduleId}`, {
    method: "PATCH",
    json: body,
  });
}

export function deleteWorkstreamScheduleApi(workstreamId: string, scheduleId: string) {
  return apiFetch<void>(`/api/v1/workstreams/${workstreamId}/schedules/${scheduleId}`, {
    method: "DELETE",
  });
}

/** #6 generate-scenarios — enqueue job; poll via pollJobUntilDone. */
export function enqueueGenerateScenarios(reportId: string, context: string) {
  return apiFetch<{ job_id: string }>(`/api/v1/reports/${reportId}/generate-scenarios`, {
    method: "POST",
    json: { context },
  });
}
