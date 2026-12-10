import { apiFetch } from "./client";
import type { ScreenshotFields } from "./runs";

export type TestsStatusItem = {
  id: string;
  title: string;
  type?: string | null;
  criticality?: string | null;
  deferred?: boolean;
  status?: string | null;
  report_id: string | null;
  report_name?: string | null;
  workstream_id?: string | null;
  workstream_name?: string | null;
  created_at?: string | null;
  overall_status: string;
};

export type TestsStatusListResponse = {
  items: TestsStatusItem[];
  limit: number;
  offset: number;
  total: number;
  truncated: boolean;
  status_filter?: string | null;
};

export type TestsStatusComboPair = {
  label: string;
  comboId?: string | null;
  result: ({
    id: string;
    status?: string | null;
    created_at?: string | null;
    criticality?: string | null;
    severity?: string | null;
    has_analysis?: boolean;
  } & ScreenshotFields) | null;
};

export type TestsStatusCombosResponse = {
  scenario_id: string;
  combos: TestsStatusComboPair[];
  overall_status: string;
};

export type TestsStatusResultDetail = {
  id: string;
  run_id?: string | null;
  scenario_id: string;
  status?: string | null;
  criticality?: string | null;
  severity?: string | null;
  created_at?: string | null;
  has_analysis?: boolean;
  analysis?: string | null;
  actual?: unknown;
  expected?: unknown;
  diff?: unknown;
  healing_status?: string | null;
  healing_proposal?: unknown;
} & ScreenshotFields;

export type TestsStatusHistoryItem = {
  id: string;
  run_id?: string | null;
  status?: string | null;
  criticality?: string | null;
  severity?: string | null;
  created_at?: string | null;
  has_analysis?: boolean;
} & ScreenshotFields;

export type TestsStatusHistoryResponse = {
  items: TestsStatusHistoryItem[];
  limit: number;
  offset: number;
  total: number;
  truncated: boolean;
};

export function fetchTestsStatus(
  params: {
    q?: string;
    workstream_id?: string;
    criticality?: string;
    status?: string;
    include_deferred?: boolean;
    limit?: number;
    offset?: number;
  } = {},
) {
  const q = new URLSearchParams();
  if (params.q) q.set("q", params.q);
  if (params.workstream_id) q.set("workstream_id", params.workstream_id);
  if (params.criticality && params.criticality !== "all") q.set("criticality", params.criticality);
  if (params.status && params.status !== "all") q.set("status", params.status);
  if (params.include_deferred === false) q.set("include_deferred", "false");
  if (params.limit != null) q.set("limit", String(params.limit));
  if (params.offset != null) q.set("offset", String(params.offset));
  const qs = q.toString();
  return apiFetch<TestsStatusListResponse>(`/api/v1/tests/status${qs ? `?${qs}` : ""}`);
}

export function fetchTestsStatusCombos(scenarioId: string) {
  return apiFetch<TestsStatusCombosResponse>(`/api/v1/tests/status/${scenarioId}/combos`);
}

export function fetchTestsStatusHistory(
  scenarioId: string,
  params: { limit?: number; offset?: number } = {},
) {
  const q = new URLSearchParams();
  if (params.limit != null) q.set("limit", String(params.limit));
  if (params.offset != null) q.set("offset", String(params.offset));
  const qs = q.toString();
  return apiFetch<TestsStatusHistoryResponse>(
    `/api/v1/tests/status/${scenarioId}/history${qs ? `?${qs}` : ""}`,
  );
}

export function fetchTestsStatusResultDetail(scenarioId: string, resultId: string) {
  return apiFetch<TestsStatusResultDetail>(
    `/api/v1/tests/status/${scenarioId}/results/${resultId}`,
  );
}

export function deferScenario(scenarioId: string, write_note_memory: boolean) {
  return apiFetch<{ id: string; deferred: boolean }>(`/api/v1/scenarios/${scenarioId}/defer`, {
    method: "POST",
    json: { write_note_memory },
  });
}

export function restoreScenario(scenarioId: string) {
  return apiFetch<{ id: string; deferred: boolean }>(`/api/v1/scenarios/${scenarioId}/restore`, {
    method: "POST",
  });
}

export function saveTestResultAnalysis(
  resultId: string,
  analysis: string,
  write_operator_note: boolean,
) {
  return apiFetch<{ id: string; has_analysis: boolean; analysis_len: number }>(
    `/api/v1/test-results/${resultId}/analysis`,
    {
      method: "PATCH",
      json: { analysis, write_operator_note },
    },
  );
}