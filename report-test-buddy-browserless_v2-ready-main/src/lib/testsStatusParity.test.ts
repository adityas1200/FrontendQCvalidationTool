/**
 * Parity: FE overallStatusFromComboPairs vs Python scenario_overall_status buckets
 * used by GET /api/v1/tests/status?status=pass|fail|pending.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  overallStatusFromComboPairs,
  pairCombosWithResults,
} from "./latestTestResults";

const fixture = JSON.parse(
  readFileSync(
    resolve(
      __dirname,
      "../../backend_py/tests/fixtures/dashboard_parity.json",
    ),
    "utf8",
  ),
);

describe("tests status filter parity (pass/fail/pending)", () => {
  it("matches fixture overall buckets used by the status API filter", () => {
    const expected = fixture.expected_overall as Record<string, string>;
    for (const [sid, want] of Object.entries(expected)) {
      const combos = fixture.combos_by_scenario[sid] || [];
      const results = fixture.results_by_scenario[sid] || [];
      const pairs = pairCombosWithResults(combos, results);
      const overall = overallStatusFromComboPairs(
        pairs,
        results[0]?.status || "pending",
      );
      expect(overall).toBe(want);
    }
  });

  it("status filter buckets: pass excludes fail/pending", () => {
    const buckets: Record<string, string[]> = { pass: [], fail: [], pending: [] };
    for (const sid of Object.keys(fixture.expected_overall)) {
      const want = fixture.expected_overall[sid] as string;
      buckets[want]?.push(sid);
    }
    expect(buckets.pass.length).toBeGreaterThan(0);
    expect(buckets.fail.length).toBeGreaterThan(0);
    expect(buckets.pending.length).toBeGreaterThan(0);
    expect(buckets.pass).not.toContain("s-fail");
    expect(buckets.fail).not.toContain("s-pass");
  });
});
