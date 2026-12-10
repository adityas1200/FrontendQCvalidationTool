import { describe, expect, it } from "vitest";
import { deriveStoredResultStatus } from "./kpi-values";
import { deriveExecutionOutcome, outcomeStatus } from "../../supabase/functions/_shared/execution-status";

/**
 * Contract: configured KPI tolerances are the source of truth for pass/fail.
 * Extra expected-only keys from a reference script dump (Refresh Date, dates,
 * log, …) must not keep the stored status pending when configured KPIs match.
 */
describe("pending vs pass when reference dumps extra keys", () => {
  const actual = {
    values: {
      "Call Activity WE": "Nov 20 - 2026",
      "Sales (NBRx)": "Oct 23 - 2026",
      "Sales (TRx & NRx)": "Nov 06 - 2026",
    },
  };
  const expected = {
    source: "reference_script",
    values: {
      "Call Activity WE": "Nov 20 - 2026",
      "Sales (NBRx)": "Oct 23 - 2026",
      "Sales (TRx & NRx)": "Nov 06 - 2026",
      "Refresh Date": "Nov 23 - 2026",
      dates: {
        "Call Activity WE": "Nov 20 - 2026",
        "Refresh Date": "Nov 23 - 2026",
      },
      log: ["[0.0s] START"],
      timings: { load: 1 },
    },
  };
  const spec = {
    kpi_tolerances: {
      "Call Activity WE": { value: 0, unit: "pct", op: "gte" },
      "Sales (NBRx)": { value: 0, unit: "pct", op: "gte" },
      "Sales (TRx & NRx)": { value: 0, unit: "pct", op: "gte" },
    },
  };

  it("deriveStoredResultStatus is pass for configured KPIs despite Refresh Date", () => {
    expect(deriveStoredResultStatus({
      actual,
      expected,
      spec,
      fallbackStatus: "pending",
    })).toBe("pass");
  });

  it("stale pending fallbackStatus must not override a pass comparison", () => {
    expect(deriveStoredResultStatus({
      actual,
      expected,
      spec,
      fallbackStatus: "pending",
    })).toBe("pass");
  });

  it("raw deriveExecutionOutcome still treats explicit pending status as pending", () => {
    expect(outcomeStatus(deriveExecutionOutcome(
      { actual, expected, status: "pending" },
      "pass",
    ))).toBe("pending");
    expect(outcomeStatus(deriveExecutionOutcome(
      { actual, expected, status: undefined },
      "pass",
    ))).toBe("pass");
  });
});
