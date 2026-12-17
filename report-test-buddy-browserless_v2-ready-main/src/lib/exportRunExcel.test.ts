import { describe, expect, it } from "vitest";
import { isRunExportable, resolveScenarioCondition } from "./exportRunExcel";

describe("isRunExportable", () => {
  it("allows completed and failed runs only", () => {
    expect(isRunExportable({ status: "completed" })).toBe(true);
    expect(isRunExportable({ status: "failed" })).toBe(true);
    expect(isRunExportable({ status: "running" })).toBe(false);
    expect(isRunExportable({ status: "cancelled" })).toBe(false);
    expect(isRunExportable(null)).toBe(false);
  });
});

describe("resolveScenarioCondition", () => {
  it("uses assertion_spec.compare_op for reference_match", () => {
    expect(
      resolveScenarioCondition({ compare_op: "lte" }, "reference_match"),
    ).toBe("actual ≤ reference");
  });

  it("falls back to shared KPI op", () => {
    expect(
      resolveScenarioCondition(
        { kpi_tolerances: { Count: { value: 1, unit: "pct", op: "gte" } } },
        "reference_match",
      ),
    ).toBe("actual ≥ reference");
  });

  it("describes trend checks", () => {
    expect(resolveScenarioCondition({}, "trend")).toBe(
      "consecutive week / month / quarter periods",
    );
  });
});
