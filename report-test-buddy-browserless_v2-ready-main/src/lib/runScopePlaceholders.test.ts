import { describe, expect, it } from "vitest";
import { runningScopePlaceholders } from "./runScopePlaceholders";

describe("runningScopePlaceholders", () => {
  const run = { status: "running", started_at: "2026-12-15T00:00:00.000Z" };
  const scenarios = [
    { id: "a", title: "Started", type: "warehouse_match", criticality: "medium" },
    { id: "b", title: "Not started", type: "warehouse_match", criticality: "high" },
    { id: "c", title: "Not started either", type: "reference_match", criticality: "low" },
  ];

  it("adds client-only pending rows for scope scenarios without a stored result", () => {
    const stubs = runningScopePlaceholders(run, [{ scenario_id: "a" }], scenarios, "run-1");
    expect(stubs).toHaveLength(2);
    expect(stubs.map((s) => s.scenario_id)).toEqual(["b", "c"]);
    expect(stubs.every((s) => s.status === "pending")).toBe(true);
    expect(stubs.every((s) => s.run_id === "run-1")).toBe(true);
  });

  it("falls back to stored results with no placeholders when the RTB scope query fails", () => {
    // React Query leaves data undefined on 400/401/403/network failure; Run Detail remains usable.
    expect(runningScopePlaceholders(run, [{ scenario_id: "a" }], undefined, "run-1")).toEqual([]);
  });

  it("stops creating placeholders when the run is terminal", () => {
    expect(runningScopePlaceholders({ ...run, status: "failed" }, [], scenarios, "run-1")).toEqual([]);
  });

  it("drops placeholders for scenarios that already have a child pass/fail result", () => {
    const stubs = runningScopePlaceholders(
      run,
      [{ scenario_id: "a" }, { scenario_id: "b" }],
      scenarios,
      "run-1",
    );
    expect(stubs).toHaveLength(1);
    expect(stubs[0].scenario_id).toBe("c");
  });
});
