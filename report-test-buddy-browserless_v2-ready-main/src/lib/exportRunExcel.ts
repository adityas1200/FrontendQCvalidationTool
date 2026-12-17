import * as XLSX from "xlsx";
import {
  deriveStoredResultRows,
  getGlobalCompareOp,
  toStoredTableModel,
  type KpiCompareOp,
} from "@/lib/kpi-values";
import { pickTrendView } from "@/lib/trend-payload";

export type RunExportResult = {
  id?: string;
  scenario_id?: string | null;
  status?: string | null;
  derivedStatus?: string | null;
  actual?: any;
  expected?: any;
  diff?: any;
  created_at?: string | null;
  scenarios?: {
    id?: string;
    title?: string | null;
    type?: string | null;
    criticality?: string | null;
    report_id?: string | null;
    reports?: {
      id?: string;
      name?: string | null;
      workstream_id?: string | null;
      workstreams?: { id?: string; name?: string | null } | null;
    } | null;
  } | null;
};

function excelValue(value: any): string | number | boolean {
  if (value == null) return "";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") return value;
  return JSON.stringify(value);
}

function uniqueSheetName(title: string, used: Set<string>) {
  const base =
    String(title || "Scenario")
      .replace(/[:\\/?*\[\]]/g, " ")
      .replace(/\s+/g, " ")
      .trim() || "Scenario";
  let candidate = base.slice(0, 31);
  let suffix = 2;
  while (used.has(candidate.toLowerCase())) {
    const ending = ` (${suffix++})`;
    candidate = `${base.slice(0, 31 - ending.length)}${ending}`;
  }
  used.add(candidate.toLowerCase());
  return candidate;
}

function formatScenarioType(type?: string | null) {
  const raw = String(type || "").trim();
  if (!raw) return "";
  return raw
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function conditionLabel(op?: string | null) {
  if (op === "lte") return "actual ≤ reference";
  if (op === "gte") return "actual ≥ reference";
  if (op === "gt") return "actual > reference";
  if (op === "lt") return "actual < reference";
  if (op === "eq") return "actual = reference";
  return "";
}

function isValidOp(op: any): op is KpiCompareOp {
  return op === "eq" || op === "lte" || op === "gte" || op === "gt" || op === "lt";
}

/** Shared compare condition from assertion_spec (matches RunScenarioCard). */
export function resolveScenarioCondition(spec: any, scenarioType?: string | null): string {
  const type = String(scenarioType || "").toLowerCase();
  if (type === "trend") return "consecutive week / month / quarter periods";
  if (type === "functional") return "";
  const liveSpec = spec && typeof spec === "object" ? spec : {};
  if (isValidOp(liveSpec.compare_op)) return conditionLabel(liveSpec.compare_op);
  const tols = liveSpec.kpi_tolerances && typeof liveSpec.kpi_tolerances === "object"
    ? liveSpec.kpi_tolerances
    : {};
  if (type === "reference_match") {
    const ops = Object.values(tols)
      .map((v: any) => (typeof v === "object" ? v?.op : undefined))
      .filter(isValidOp);
    if (ops.length && ops.every((o) => o === ops[0])) return conditionLabel(ops[0]);
    return conditionLabel(getGlobalCompareOp(tols));
  }
  // warehouse_match / range_check: show shared op when all KPIs agree
  const ops = Object.values(tols)
    .map((v: any) => (typeof v === "object" ? v?.op : undefined))
    .filter(isValidOp);
  if (ops.length && ops.every((o) => o === ops[0])) return conditionLabel(ops[0]);
  if (ops.length) return "per-KPI conditions";
  return conditionLabel("eq");
}

function fullScenarioName(result: RunExportResult): string {
  const s = result.scenarios;
  const title = s?.title || "(deleted scenario)";
  const ws = s?.reports?.workstreams?.name;
  const report = s?.reports?.name;
  if (ws && report) return `${ws} / ${report} / ${title}`;
  if (report) return `${report} / ${title}`;
  return title;
}

function comboLabel(result: RunExportResult, index: number): string {
  const filters = result.actual?.filters_applied || null;
  const fromApplied =
    filters && typeof filters === "object"
      ? Object.entries(filters)
          .filter(([key]) => key && !String(key).startsWith("__"))
          .map(([, value]) => {
            if (value == null) return "";
            if (typeof value === "object") {
              return String(
                (value as any).option ?? (value as any).verified ?? (value as any).value ?? "",
              ).trim();
            }
            return String(value).trim();
          })
          .filter(Boolean)
          .join(" / ")
      : "";
  const raw = String(
    result.actual?.filter || result.expected?.filter || fromApplied || `Filter #${index + 1}`,
  );
  return /^combo[_ ]?\d+$/i.test(raw) && fromApplied ? fromApplied : raw;
}

function appendGrid(rows: any[][], heading: string, value: any) {
  const table = toStoredTableModel(value);
  if (!table) return false;
  rows.push([heading]);
  rows.push(table.columns);
  for (const row of table.rows) rows.push(row.map(excelValue));
  return true;
}

function kpiStatus(pass: boolean | null | undefined, fallback: string): string {
  if (pass === true) return "pass";
  if (pass === false) return "fail";
  return fallback || "pending";
}

function scenarioSheetRows(
  group: RunExportResult[],
  spec: any,
): any[][] {
  const first = group[0];
  const scenarioType = first.scenarios?.type || "warehouse_match";
  const overall =
    group.some((r) => (r.derivedStatus || r.status) === "fail")
      ? "fail"
      : group.some((r) => (r.derivedStatus || r.status) === "pending")
      ? "pending"
      : "pass";

  const rows: any[][] = [
    ["Full Scenario Name", fullScenarioName(first)],
    ["Reference Type", formatScenarioType(scenarioType)],
    ["Condition", resolveScenarioCondition(spec, scenarioType)],
    ["Overall Status", overall],
    [],
  ];

  group.forEach((result, idx) => {
    const status = String(result.derivedStatus || result.status || "pending");
    rows.push(["Filter Combination", comboLabel(result, idx)]);
    rows.push(["Combination Status", status]);
    if (result.created_at) {
      rows.push(["Executed At", new Date(result.created_at).toISOString()]);
    }

    const derived = deriveStoredResultRows({
      actual: result.actual,
      expected: result.expected,
      diff: result.diff,
      spec,
      scenarioType,
      fallbackStatus: result.status,
    });

    if (String(scenarioType).toLowerCase() === "trend") {
      const trend = pickTrendView(
        result.actual,
        result.actual?.values,
        result.actual?.extracted,
        result.actual?.extracted?.result,
        result.expected,
        result.diff,
      );
      rows.push(["Grain", "Periods", "Missing", "Status"]);
      if (trend?.grains?.length) {
        for (const g of trend.grains) {
          const gPass = g.consecutive === true || g.score === 1;
          const gFail =
            g.consecutive === false ||
            g.score === 0 ||
            (g.missing || []).length > 0 ||
            !!g.trend_error;
          const gStatus = gPass && !gFail ? "pass" : gFail ? "fail" : "pending";
          rows.push([
            g.name,
            (g.periods || []).join(", "),
            (g.missing || []).join(", "),
            gStatus,
          ]);
        }
      } else {
        rows.push(["(no trend periods stored)", "", "", status]);
      }
      rows.push([]);
      return;
    }

    rows.push(["KPI", "Actual", "Expected", "Diff", "Status"]);
    if (!derived.rows.length) {
      rows.push(["(no KPI values)", "", "", "", status]);
    } else {
      for (const r of derived.rows) {
        const actualGrid = toStoredTableModel(r.a);
        const expectedGrid = toStoredTableModel(r.e);
        if (actualGrid || expectedGrid) {
          rows.push([r.k, "", "", "", kpiStatus(r.pass, status)]);
          appendGrid(rows, "Actual Grid", r.a);
          appendGrid(rows, "Expected Grid", r.e);
        } else {
          const diffText =
            r.error
              ? r.error
              : r.diff != null
              ? `${r.diff > 0 ? "+" : ""}${r.diff}${
                  r.deltaPct != null
                    ? ` (${r.deltaPct > 0 ? "+" : ""}${r.deltaPct.toFixed(2)}%)`
                    : ""
                }`
              : "";
          rows.push([
            r.k,
            excelValue(r.a),
            excelValue(r.e),
            diffText,
            kpiStatus(r.pass, status),
          ]);
        }
      }
    }
    rows.push([]);
  });

  return rows;
}

/**
 * Build and download an Excel workbook for a finished run.
 * One sheet per scenario; each sheet starts with full name, reference type,
 * condition, then the output table(s) with status.
 */
export function exportRunToExcel({
  runId,
  results,
  assertionSpecs = {},
  filename,
}: {
  runId?: string;
  results: RunExportResult[];
  assertionSpecs?: Record<string, any>;
  filename?: string;
}) {
  const order: string[] = [];
  const groups = new Map<string, RunExportResult[]>();
  for (const r of results) {
    const sid = String(r.scenario_id || "");
    if (!sid) continue;
    if (!groups.has(sid)) {
      groups.set(sid, []);
      order.push(sid);
    }
    groups.get(sid)!.push(r);
  }

  if (!order.length) {
    throw new Error("No scenario results to export");
  }

  const workbook = XLSX.utils.book_new();
  const usedNames = new Set<string>();

  for (const sid of order) {
    const group = groups.get(sid)!;
    const title = group[0].scenarios?.title || sid.slice(0, 8) || "Scenario";
    const sheetName = uniqueSheetName(title, usedNames);
    const spec = Object.prototype.hasOwnProperty.call(assertionSpecs, sid)
      ? assertionSpecs[sid]
      : {};
    const sheet = XLSX.utils.aoa_to_sheet(scenarioSheetRows(group, spec));
    sheet["!cols"] = [
      { wch: 36 },
      { wch: 32 },
      { wch: 32 },
      { wch: 28 },
      { wch: 12 },
    ];
    XLSX.utils.book_append_sheet(workbook, sheet, sheetName);
  }

  const stamp = new Date().toISOString().slice(0, 10);
  const shortId = runId ? runId.slice(0, 8) : "run";
  XLSX.writeFile(workbook, filename || `run-${shortId}-results-${stamp}.xlsx`);
  return { scenarioCount: order.length };
}

/** True when the run has finished executing (export is allowed). */
export function isRunExportable(run?: { status?: string | null } | null): boolean {
  const status = String(run?.status || "");
  return status === "completed" || status === "failed";
}
