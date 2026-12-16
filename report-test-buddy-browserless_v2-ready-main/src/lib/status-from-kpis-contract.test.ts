import { describe, expect, it } from "vitest";
import { deriveStoredResultStatus, unwrapStoredValues } from "./kpi-values";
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

describe("reference values nested under combo key null", () => {
  const actual = {
    values: {
      "Call Activity WE": "Dec 11 - 2026",
      "Claims ME": "Sep 30 - 2026",
      "Sales (NBRx)": "Nov 13 - 2026",
    },
  };
  const expected = {
    source: "reference_script",
    combo_id: null,
    values: {
      null: {
        "Call Activity WE": "Dec 11 - 2026",
        "Claims ME": "Sep 30 - 2026",
        "Refresh Date": "Dec 14 - 2026",
        "Sales (NBRx)": "Nov 13 - 2026",
        "Sales (NRx & TRx)": "Nov 27 - 2026",
      },
    },
  };
  const spec = {
    kpis: ["Call Activity WE", "Claims ME", "Sales (NBRx)"],
    kpi_tolerances: {
      "Call Activity WE": { value: 0, unit: "pct", op: "eq" },
      "Claims ME": { value: 0, unit: "pct", op: "eq" },
      "Sales (NBRx)": { value: 0, unit: "pct", op: "eq" },
    },
  };

  it("unwrap flattens values.null into KPI leaves", () => {
    const map = unwrapStoredValues(expected);
    expect(map["Call Activity WE"]).toBe("Dec 11 - 2026");
    expect(map["Claims ME"]).toBe("Sep 30 - 2026");
    expect(map["Sales (NBRx)"]).toBe("Nov 13 - 2026");
    expect(map.null).toBeUndefined();
  });

  it("Refresh Date Validations is pass when configured dates match", () => {
    expect(deriveStoredResultStatus({
      actual,
      expected,
      spec,
      scenarioType: "reference_match",
      fallbackStatus: "fail",
    })).toBe("pass");
  });
});

describe("Geography grid reference diagnostics must not keep result pending", () => {
  const grid = {
    rows: [
      { Key: "AA - East", "NBRx Total": "1,460.0", "TRx Total": "18,077.0" },
      { Key: "AC - West", "NBRx Total": "1,378.0", "TRx Total": "17,333.2" },
    ],
  };
  const actual = { values: { "Geography Details": grid } };
  const expected = {
    source: "reference_script",
    values: {
      "Geography Details": grid,
      subtab: { ms: 0 },
      metrics_check: { applied: "OK", ms: 3389 },
      load_after_filters: { ms: 1386 },
    },
  };

  it("unwrap drops reference diagnostic objects and keeps the grid", () => {
    const map = unwrapStoredValues(expected);
    expect(map["Geography Details"]).toEqual(grid);
    expect(map.subtab).toBeUndefined();
    expect(map.metrics_check).toBeUndefined();
    expect(map.load_after_filters).toBeUndefined();
  });

  it("deriveStoredResultStatus is pass when grids match despite diagnostics", () => {
    expect(deriveStoredResultStatus({
      actual,
      expected,
      scenarioType: "reference_match",
      fallbackStatus: "fail",
    })).toBe("pass");
  });
});

describe("results_by_id nested actual.values must not become phantom KPIs", () => {
  const actual = {
    values: {
      results_by_id: {
        "cdecb0e9-500b-4970-8c24-9efcfd365cf8": {
          Frequency: 2.9,
          "TRx Total": 7083,
          diagnostics: { ok: true },
        },
      },
      "Area: AA - East Region: Total Territory: Total Time Bucket: QTD": {
        Frequency: 2.9,
        "TRx Total": 7083,
      },
    },
  };
  const expected = {
    Frequency: 2.9,
    "TRx Total": 7083,
    values: { Frequency: 2.9 },
  };

  it("unwrap flattens results_by_id and drops combo-label / noise keys", () => {
    const map = unwrapStoredValues(actual);
    expect(Object.keys(map).sort()).toEqual(["Frequency", "TRx Total"].sort());
    expect(map.Frequency).toBe(2.9);
    expect(map["results_by_id"]).toBeUndefined();
  });

  it("deriveStoredResultStatus is pass despite stale pending + nested maps", () => {
    expect(deriveStoredResultStatus({
      actual,
      expected,
      fallbackStatus: "pending",
    })).toBe("pass");
  });
});

describe("main-only extract (actual without expected)", () => {
  it("deriveStoredResultStatus is pending, not fail/pass", () => {
    expect(deriveStoredResultStatus({
      actual: { values: { "NBRx Total": 1871 } },
      expected: { source: "manual_headless", values: {} },
      spec: { kpi_tolerances: { "NBRx Total": { value: 0, unit: "pct", op: "eq" } } },
      fallbackStatus: "pass",
    })).toBe("pending");
  });
});

describe("trend bare grain scores", () => {
  it("deriveStoredResultStatus is pass for Weekly/Monthly/Quarterly=1", () => {
    expect(deriveStoredResultStatus({
      actual: { values: { Weekly: 1, Monthly: 1, Quarterly: 1 } },
      expected: { source: "none", values: {}, row: null, where_clause: null },
      scenarioType: "trend",
      fallbackStatus: "pending",
    })).toBe("pass");
  });

  it("deriveStoredResultStatus is pass for Trend check scores (headless)", () => {
    expect(deriveStoredResultStatus({
      actual: {
        source: "manual_headless",
        values: {
          Weekly: 1,
          Monthly: 1,
          Quarterly: 1,
          "Trend check": 1,
          "Trend check Weekly": 1,
          "Trend check Monthly": 1,
          "Trend check Quarterly": 1,
        },
      },
      expected: { source: "manual_headless", values: {} },
      scenarioType: "trend",
      fallbackStatus: "pending",
    })).toBe("pass");
  });
});

describe("Sync flattens nested actual.values for Runs", () => {
  it("buildSyncRows rewrites results_by_id nests into flat KPI values", async () => {
    const { buildSyncRows } = await import("./resultSync");
    const label = "Area: AA - East Region: Total Territory: Total Time Bucket: QTD";
    const previous = [{
      id: "r1",
      status: "pending",
      actual: {
        combo_id: "c1",
        filter: label,
        requested_filters: {},
        values: {
          results_by_id: { c1: { "NBRx Total": 1871, Frequency: 2.9 } },
          [label]: { "NBRx Total": 1871, Frequency: 2.9 },
        },
      },
      expected: {
        combo_id: "c1",
        values: { "NBRx Total": 1871 },
        "NBRx Total": 1871,
        Frequency: 2.9,
      },
    }];
    const rows = buildSyncRows(
      "run",
      "scenario",
      [{ id: "c1", label, filters: {} }],
      // Tolerance-only Sync: no live actual — must still flatten stored nests.
      [{ combo: { id: "c1" }, expectedUpdated: true, expectedMap: { "NBRx Total": 1871 }, status: "pass" }],
      { "NBRx Total": { value: 0, unit: "pct", op: "eq" } },
      previous,
    );
    expect(rows).toHaveLength(1);
    expect(rows[0].actual.values).toEqual({ Frequency: 2.9, "NBRx Total": 1871 });
    expect(rows[0].actual.values.results_by_id).toBeUndefined();
    expect(rows[0].status).toBe("pass");
  });
});
