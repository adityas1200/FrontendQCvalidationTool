import { readFileSync } from "fs";
import path from "path";
import { describe, expect, it } from "vitest";

/**
 * Parity with Reports.tsx statusMap (single latest status per scenario)
 * and backend_py/screens/status.py. Not Dashboard combo overall.
 */
const fixturePath = path.resolve(
  __dirname,
  "../../backend_py/tests/fixtures/screens_list_status_parity.json",
);

function classify(status: string | null | undefined): "pass" | "fail" | "pending" {
  const st = String(status || "").toLowerCase();
  if (st === "pass") return "pass";
  if (
    st === "fail" ||
    st === "partial_extraction" ||
    st === "auth_failure" ||
    st === "browserless_timeout" ||
    st === "cancelled" ||
    st === "empty_extraction" ||
    st === "error" ||
    st === "failed"
  ) {
    return "fail";
  }
  return "pending";
}

describe("screens list status parity (single latest)", () => {
  it("matches fixture rollup used by Python", () => {
    const data = JSON.parse(readFileSync(fixturePath, "utf8"));
    const map: Record<string, { pass: number; fail: number; pending: number; total: number }> = {};
    for (const s of data.scenarios) {
      const rep = s.report_id as string;
      const m = (map[rep] ||= { pass: 0, fail: 0, pending: 0, total: 0 });
      m.total += 1;
      m[classify(data.latest_status_by_scenario[s.id])] += 1;
    }
    expect(map).toEqual(data.expected_rollup);
  });
});
