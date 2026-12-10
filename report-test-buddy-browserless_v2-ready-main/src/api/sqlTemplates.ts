import { apiFetch } from "./client";

export type SqlTemplate = {
  id: string;
  name: string;
  sql_text: string;
  scope: "project" | "report" | string;
  report_id: string | null;
  report_name: string | null;
  parameters?: unknown;
  tags?: string[] | null;
  created_at: string;
  used_by?: number;
};

export type SqlTemplateUsage = {
  id: string;
  used_by: number;
  reports: number;
  scripts: number;
};

export type ReportOption = { id: string; name: string };

export function listSqlTemplates(limit = 200, offset = 0) {
  const q = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  return apiFetch<{ items: SqlTemplate[]; limit: number; offset: number }>(
    `/api/v1/sql-templates?${q}`,
  );
}

export function createSqlTemplate(body: {
  name: string;
  sql_text: string;
  scope: "project" | "report";
  report_id?: string | null;
}) {
  return apiFetch<SqlTemplate>("/api/v1/sql-templates", { method: "POST", json: body });
}

export function updateSqlTemplate(
  id: string,
  body: Partial<{ name: string; sql_text: string; scope: "project" | "report"; report_id: string | null }>,
) {
  return apiFetch<SqlTemplate>(`/api/v1/sql-templates/${id}`, { method: "PATCH", json: body });
}

export function deleteSqlTemplate(id: string) {
  return apiFetch<void>(`/api/v1/sql-templates/${id}`, { method: "DELETE" });
}

export function getSqlTemplateUsage(id: string) {
  return apiFetch<SqlTemplateUsage>(`/api/v1/sql-templates/${id}/usage`);
}

export function listReportOptions() {
  return apiFetch<{ items: ReportOption[] }>("/api/v1/reports/options");
}
