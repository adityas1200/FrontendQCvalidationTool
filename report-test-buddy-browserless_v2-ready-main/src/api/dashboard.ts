import { apiFetch } from "./client";

export type DashboardSummary = {
  counts: {
    scenarios: number;
    passed: number;
    failed: number;
    pending: number;
    ran: number;
  };
  workstreams: Array<{
    id: string;
    name: string;
    pass: number;
    fail: number;
    total: number;
  }>;
  scenarios: Array<{
    id: string;
    title: string;
    criticality: string;
    type?: string | null;
    report_id: string | null;
    report_name: string | null;
    workstream_id: string;
    workstream_name: string;
    overall_status: string;
    latest_result_id?: string | null;
    latest_analysis?: string | null;
    latest_criticality?: string | null;
  }>;
  last_run_by_report: Record<string, string>;
  truncated: boolean;
  limit: number;
};

export function fetchDashboardSummary(params: {
  workstream_id?: string;
  report_id?: string;
  criticality?: string;
  q?: string;
  limit?: number;
} = {}) {
  const q = new URLSearchParams();
  if (params.workstream_id) q.set("workstream_id", params.workstream_id);
  if (params.report_id) q.set("report_id", params.report_id);
  if (params.criticality && params.criticality !== "all") q.set("criticality", params.criticality);
  if (params.q) q.set("q", params.q);
  if (params.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return apiFetch<DashboardSummary>(`/api/v1/dashboard/summary${qs ? `?${qs}` : ""}`);
}
