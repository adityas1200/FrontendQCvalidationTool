import { deriveStoredResultStatus, type StoredResultStatus } from "./kpi-values";
import { deriveExecutionOutcome } from "../../supabase/functions/_shared/execution-status";

function storedStatusOnly(status: string | null | undefined): StoredResultStatus {
  return status === "pass" || status === "fail" || status === "pending" ? status : "pending";
}

export function deriveRunResults<T extends {
  actual?: any; expected?: any; diff?: any; status?: string | null;
  scenario_id?: string | null; scenarios?: { type?: string | null } | null;
}>(results: T[], specs: Record<string, any> = {}) {
  return results.map((row) => {
    const sid = String(row.scenario_id || "");
    // Missing map entry ≠ empty spec. Empty `{}` means "no configured KPIs"
    // (compare extracted keys). Absent key means specs are still loading or
    // this scenario was not in the batch — do not all-key false-fail.
    if (!sid || !Object.prototype.hasOwnProperty.call(specs, sid)) {
      const stored = storedStatusOnly(row.status);
      return {
        ...row,
        executionOutcome: deriveExecutionOutcome(row, stored),
        derivedStatus: stored,
      };
    }
    const derived = deriveStoredResultStatus({
      actual: row.actual,
      expected: row.expected,
      diff: row.diff,
      spec: specs[sid],
      scenarioType: row.scenarios?.type || undefined,
      fallbackStatus: row.status,
    });
    return {
      ...row,
      executionOutcome: deriveExecutionOutcome(row, derived),
      derivedStatus: derived,
    };
  });
}

export function countRunCases(results: Array<{ scenario_id?: string | null; derivedStatus: StoredResultStatus }>) {
  const cases = new Map<string, StoredResultStatus>();
  for (const row of results) {
    if (!row.scenario_id) continue;
    const previous = cases.get(row.scenario_id);
    cases.set(row.scenario_id, previous === "fail" || row.derivedStatus === "fail" ? "fail"
      : previous === "pending" || row.derivedStatus === "pending" ? "pending" : "pass");
  }
  const values = [...cases.values()];
  return {
    pass: values.filter((s) => s === "pass").length,
    fail: values.filter((s) => s === "fail").length,
    pending: values.filter((s) => s === "pending").length,
    total: cases.size,
  };
}

/** Child-report errors that are KPI outcomes, not infra / incomplete execution. */
function isComparisonOnlyReportError(report: any): boolean {
  return String(report?.error || "") === "comparison_failed";
}

/**
 * Lifecycle badge for a finished run.
 * Comparison fails stay in check counts; "failed" is reserved for infra /
 * incomplete execution (summary errors, unfinished cases).
 */
export function presentedRunStatus(run: { status?: string | null; summary?: any }, counts: ReturnType<typeof countRunCases>) {
  if (run.status !== "completed" && run.status !== "failed") return run.status;
  const summary = run.summary || {};
  const summaryError = String(summary.error || "").trim();
  const executionFailed =
    (summaryError && summaryError !== "comparison_failed") ||
    Number(summary.failed_reports) > 0 ||
    Object.values(summary.reports || {}).some(
      (report: any) => report?.status === "error" && !isComparisonOnlyReportError(report),
    );
  if (executionFailed) return "failed";
  if (!counts.total) return run.status;
  if (counts.pending) return "pending";
  // All scenarios executed — pass/fail of checks does not change the lifecycle badge.
  return "completed";
}

export function matchesRunOutcome(run: Parameters<typeof presentedRunStatus>[0], counts: ReturnType<typeof countRunCases>, filter: string | null) {
  const status = presentedRunStatus(run, counts);
  if (filter === "pass") return status === "completed" && counts.total > 0 && !counts.fail && !counts.pending;
  // "Failing" = comparison failures and/or execution failures.
  if (filter === "fail") return counts.fail > 0 || status === "failed";
  if (filter === "running" || filter === "cancelled") return status === filter;
  return true;
}