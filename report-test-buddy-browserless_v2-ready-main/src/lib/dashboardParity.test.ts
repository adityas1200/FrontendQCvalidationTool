import { readFileSync } from "fs";
import path from "path";
import { describe, expect, it } from "vitest";
import {
  combinationId,
  filterSignature,
  rowFilters,
} from "../../supabase/functions/_shared/combination-identity";
import {
  overallStatusFromComboPairs,
  pairCombosWithResults,
} from "./latestTestResults";

/**
 * Same fixture as backend_py/tests/fixtures/dashboard_parity.json.
 * Ensures FE overallStatusFromComboPairs matches Python scenario_overall_status.
 */
const fixturePath = path.resolve(
  __dirname,
  "../../backend_py/tests/fixtures/dashboard_parity.json",
);

/** Exact port of latestTestResults.ts comboKey (not exported). */
function comboKey(r: any): string {
  const id = combinationId(r);
  const signature = filterSignature(rowFilters(r));
  if (id) return `id:${id}`;
  if (signature && signature !== "[]") return `filters:${signature}`;
  const v = r?.actual?.filter ?? r?.expected?.filter ?? r?.actual?.combo ?? r?.expected?.combo;
  const s = String(v ?? "").trim();
  return s ? s.toLowerCase() : "__single__";
}

function latestPerCombo(rows: any[]): any[] {
  const newest = new Map<string, any>();
  const ordered = [...rows].sort(
    (a, b) =>
      String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")) ||
      String(a.id ?? "").localeCompare(String(b.id ?? "")),
  );
  for (const r of ordered) {
    const k = comboKey(r);
    if (!newest.has(k)) newest.set(k, r);
  }
  return Array.from(newest.values());
}

describe("dashboard parity with Python fixture", () => {
  it("matches expected_overall and counts", () => {
    const data = JSON.parse(readFileSync(fixturePath, "utf8"));
    const overall: Record<string, string> = {};
    for (const [sid, results] of Object.entries(data.results_by_scenario) as [string, any[]][]) {
      const latest = latestPerCombo(results);
      const combos = data.combos_by_scenario[sid] || [];
      const pairs = pairCombosWithResults(combos, latest);
      overall[sid] = overallStatusFromComboPairs(pairs, latest[0]?.status || "pending");
    }
    expect(overall).toEqual(data.expected_overall);
    const statuses = Object.values(overall);
    const counts = {
      scenarios: statuses.length,
      passed: statuses.filter((s) => s === "pass").length,
      failed: statuses.filter((s) => s === "fail").length,
      pending: statuses.filter((s) => s === "pending").length,
      ran: statuses.filter((s) => s === "pass" || s === "fail").length,
    };
    expect(counts).toEqual(data.expected_counts);
  });
});
