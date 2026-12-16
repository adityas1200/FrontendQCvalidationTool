import { apiFetch } from "./client";

export type RunResultCounts = {
  pass: number;
  fail: number;
  pending: number;
  total: number;
};

export type RunSummary = {
  pass?: number;
  fail?: number;
  pending?: number;
  total?: number;
  error?: string;
  errors?: unknown;
  failed_reports?: number;
  reports?: Record<string, { status?: string; error?: string; pass?: number; fail?: number; pending?: number; name?: string }>;
  child_count?: number;
  cancelled?: boolean;
  cancelled_from?: string;
  in_progress?: boolean;
};

export type RunRow = {
  id: string;
  scope_type: string | null;
  scope_id: string | null;
  trigger_source: string | null;
  status: string | null;
  started_at: string | null;
  finished_at: string | null;
  summary: RunSummary | null;
  result_counts?: RunResultCounts;
  /** Workstream brand fan-out: child report run ids (results live on these). */
  child_run_ids?: string[];
};

export type RunsListResponse = {
  items: RunRow[];
  limit: number;
  offset: number;
  total: number;
  truncated: boolean;
  scope_type?: string | null;
  scope_id?: string | null;
};

export type ScreenshotFields = {
  has_screenshot?: boolean;
  screenshot_available?: boolean;
  screenshot_url?: string | null;
};

export type RunResultRow = {
  id: string;
  run_id: string;
  scenario_id: string | null;
  scenario_title?: string | null;
  scenario_type?: string | null;
  status: string | null;
  criticality?: string | null;
  severity?: string | null;
  healing_status?: string | null;
  created_at: string;
  has_analysis?: boolean;
  analysis?: string | null;
  actual?: unknown;
  expected?: unknown;
  diff?: unknown;
  healing_proposal?: unknown;
} & ScreenshotFields;

export type RunResultsResponse = {
  items: RunResultRow[];
  limit: number;
  offset: number;
  total: number;
  truncated: boolean;
};

export type RunScopeScenario = {
  id: string;
  title: string | null;
  type: string | null;
  criticality: string | null;
  report_id: string;
  report: { id: string; name: string | null; workstream_id: string | null };
  workstream: { id: string; name: string | null } | null;
};

export type RunScopeScenariosResponse = {
  run_id: string;
  scope_type: "scenario" | "report" | "workstream";
  items: RunScopeScenario[];
};

export type RunProgress = {
  id: string;
  status: string | null;
  finished_at: string | null;
  summary_counts: {
    pass?: number | null;
    fail?: number | null;
    pending?: number | null;
    total?: number | null;
  };
  result_counts_by_status: RunResultCounts;
  updated_at?: string | null;
};

export type ExecutionLocksResponse = {
  activeRuns: Array<{
    id: string;
    scope_type: string;
    scope_id: string | null;
  }>;
  scenarioReport: Record<string, string>;
  reportWorkstream: Record<string, string>;
};

export function fetchRuns(
  params: {
    scope_type?: string;
    scope_id?: string;
    status?: string;
    q?: string;
    limit?: number;
    offset?: number;
  } = {},
) {
  const q = new URLSearchParams();
  if (params.scope_type) q.set("scope_type", params.scope_type);
  if (params.scope_id) q.set("scope_id", params.scope_id);
  if (params.status) q.set("status", params.status);
  if (params.q) q.set("q", params.q);
  if (params.limit != null) q.set("limit", String(params.limit));
  if (params.offset != null) q.set("offset", String(params.offset));
  const qs = q.toString();
  return apiFetch<RunsListResponse>(`/api/v1/runs${qs ? `?${qs}` : ""}`);
}

export function fetchRun(runId: string) {
  return apiFetch<RunRow>(`/api/v1/runs/${runId}`);
}

export function fetchRunScopeScenarios(runId: string) {
  return apiFetch<RunScopeScenariosResponse>(`/api/v1/runs/${runId}/scope-scenarios`);
}

export function fetchRunProgress(runId: string) {
  return apiFetch<RunProgress>(`/api/v1/runs/${runId}/progress`);
}

/** One request: scenario_id → assertion_spec for every case in the run. */
export function fetchRunAssertionSpecsByRun(runId: string) {
  return apiFetch<{ run_id: string; specs: Record<string, Record<string, unknown>> }>(
    `/api/v1/runs/${runId}/assertion-specs`,
  );
}

export function fetchRunResults(
  runId: string,
  params: { limit?: number; offset?: number; include_payloads?: boolean } = {},
) {
  const q = new URLSearchParams();
  if (params.limit != null) q.set("limit", String(params.limit));
  if (params.offset != null) q.set("offset", String(params.offset));
  if (params.include_payloads) q.set("include_payloads", "true");
  const qs = q.toString();
  return apiFetch<RunResultsResponse>(
    `/api/v1/runs/${runId}/results${qs ? `?${qs}` : ""}`,
  );
}

/** Discover child report runs for a brand parent (fallback when child_run_ids absent). */
export async function discoverChildRunIds(parentRunId: string): Promise<string[]> {
  const listed = await fetchRuns({ limit: 200 });
  return (listed.items || [])
    .filter((row) => row.summary && (row.summary as any).parent_run_id === parentRunId)
    .map((row) => row.id);
}

/**
 * Brand suite results: merge parent + child report run rows so completed
 * screens show pass/fail instead of staying pending placeholders.
 */
export async function fetchBrandSuiteResults(
  runId: string,
  parent: Pick<RunRow, "scope_type" | "summary" | "child_run_ids">,
): Promise<RunResultRow[]> {
  const parentRes = await fetchRunResults(runId, { include_payloads: true, limit: 2000 });
  const byScenario = new Map<string, RunResultRow>();
  for (const item of parentRes.items || []) {
    if (item.scenario_id) byScenario.set(item.scenario_id, item);
  }

  const isBrand = parent.scope_type === "workstream" || Number(parent.summary?.child_count || 0) > 0;
  if (!isBrand) return [...byScenario.values()];

  let childIds = parent.child_run_ids?.length
    ? [...parent.child_run_ids]
    : await discoverChildRunIds(runId);

  if (!childIds.length) return [...byScenario.values()];

  const batches = await Promise.all(
    childIds.map((cid) =>
      fetchRunResults(cid, { include_payloads: true, limit: 500 }).catch(
        () => ({ items: [] as RunResultRow[] }),
      ),
    ),
  );
  for (const batch of batches) {
    for (const item of batch.items || []) {
      if (!item.scenario_id) continue;
      const prev = byScenario.get(item.scenario_id);
      // Prefer a real child result over an empty/pending parent stub.
      if (
        !prev ||
        prev.status === "pending" ||
        (prev.actual == null && item.actual != null)
      ) {
        byScenario.set(item.scenario_id, item);
      }
    }
  }
  return [...byScenario.values()];
}

export function fetchRunResultDetail(runId: string, resultId: string) {
  return apiFetch<RunResultRow>(`/api/v1/runs/${runId}/results/${resultId}`);
}

export function fetchExecutionLocks() {
  return apiFetch<ExecutionLocksResponse>("/api/v1/execution-locks");
}

export type RunDeletePreview = {
  run_id: string;
  status: string;
  can_delete: boolean;
  blocking_reason?: string | null;
  result_counts: RunResultCounts;
};

export function cancelRun(runId: string, cancelled_from = "runs_ui") {
  return apiFetch<{ id: string; status: string; finished_at?: string; summary?: RunSummary }>(
    `/api/v1/runs/${runId}/cancel`,
    { method: "POST", json: { cancelled_from } },
  );
}

export function fetchRunDeletePreview(runId: string) {
  return apiFetch<RunDeletePreview>(`/api/v1/runs/${runId}/delete-preview`);
}

export function deleteRun(runId: string) {
  return apiFetch<{ deleted: boolean; id: string }>(`/api/v1/runs/${runId}`, {
    method: "DELETE",
  });
}