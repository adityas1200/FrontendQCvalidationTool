import { describe, expect, it } from "vitest";
import { pickTrendView } from "./trend-payload";

describe("pickTrendView", () => {
  it("reads nested grains from orchestrate persist", () => {
    const view = pickTrendView({
      filter: "combo_1",
      values: {
        grains: {
          Weekly: { periods: ["W1", "W2"], consecutive: true },
          Monthly: { periods: ["Jan", "Feb"], consecutive: true },
          Quarterly: { periods: ["Q1", "Q2"], consecutive: false, missing: ["Q3"] },
        },
        "Trend check": 0,
      },
    });
    expect(view?.grains.map((g) => g.name)).toEqual(["Weekly", "Monthly", "Quarterly"]);
    expect(view?.grains[0].periods).toEqual(["W1", "W2"]);
    expect(view?.consecutive).toBe(false);
  });

  it("reconstructs grains from Trend check scores when grains were stripped", () => {
    const view = pickTrendView({
      source: "manual_headless",
      values: {
        "Trend check": 1,
        "Trend check Weekly": 1,
        "Trend check Monthly": 1,
        "Trend check Quarterly": 1,
      },
    });
    expect(view?.grains).toHaveLength(3);
    expect(view?.grains.every((g) => g.score === 1)).toBe(true);
    expect(view?.consecutive).toBe(true);
  });

  it("treats bare Weekly/Monthly/Quarterly numeric scores as grains", () => {
    const view = pickTrendView({
      values: { Weekly: 1, Monthly: 1, Quarterly: 1 },
    });
    expect(view?.grains).toHaveLength(3);
    expect(view?.grains.every((g) => g.score === 1 && g.consecutive === true)).toBe(true);
    expect(view?.consecutive).toBe(true);
  });

  it("Latest hydration shape: flat combo block with only bare grain scores", () => {
    // configuredStoredValues keeps Weekly/Monthly/Quarterly from tolerances;
    // FilterComparisonTable feeds that flat block into pickTrendView via pickTrendPayload.
    const pwBlock = {
      Weekly: 1,
      Monthly: 1,
      Quarterly: 1,
      combo_id: "f29302be",
      filters_applied: { Area: "Total" },
    };
    const view = pickTrendView(pwBlock);
    expect(view?.grains).toHaveLength(3);
    expect(view?.consecutive).toBe(true);
    expect(view?.score).toBe(1);
  });

  it("does not treat script sentinel trend_error 'None' as a failure", () => {
    const view = pickTrendView({
      values: {
        Weekly: 1,
        Monthly: 1,
        Quarterly: 1,
        "Trend check": 1,
        "Trend check Weekly": 1,
        "Trend check Monthly": 1,
        "Trend check Quarterly": 1,
        consecutive: true,
        trend_error: "None",
        missing: "None",
        grains: {
          Weekly: { periods: ["09-18", "09-25"], consecutive: true, trend_error: null },
          Monthly: { periods: ["Jan-26"], consecutive: true, trend_error: "None" },
          Quarterly: { periods: ["Q3-25"], consecutive: true, missing: "None" },
        },
      },
    });
    expect(view?.trend_error).toBeNull();
    expect(view?.grains.every((g) => g.trend_error == null)).toBe(true);
    expect(view?.consecutive).toBe(true);
  });

  it("walks extracted.result when values omitted grains", () => {
    const view = pickTrendView({
      values: { "Trend check": 1 },
      extracted: {
        result: {
          grains: {
            Weekly: { periods: ["1/6/2026", "1/13/2026"], consecutive: true },
            Monthly: { periods: ["Jan 2026", "Feb 2026"], consecutive: true },
            Quarterly: { periods: ["Q4 2025", "Q1 2026"], consecutive: true },
          },
        },
      },
    });
    expect(view?.grains[1].periods).toEqual(["Jan 2026", "Feb 2026"]);
  });
});
