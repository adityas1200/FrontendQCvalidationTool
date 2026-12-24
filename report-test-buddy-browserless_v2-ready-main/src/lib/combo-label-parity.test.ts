import { describe, expect, it } from "vitest";
import cases from "./combo-label-cases.json";
import { isComboRow, looksLikeFilterLabelKpi, unwrapStoredValues } from "./kpi-values";

// Same fixture as backend_py/tests/test_combo_pick_and_projection.py
// (test_combo_label_parity_cases_with_frontend) — keeps FE looksLikeFilterLabelKpi
// and backend looks_like_combo_label identical.
describe("combo label parity with backend looks_like_combo_label", () => {
  it.each(cases.label)("treats %j as a filter label", (k) => {
    expect(looksLikeFilterLabelKpi(k)).toBe(true);
  });
  it.each(cases.kpi)("treats %j as a KPI name", (k) => {
    expect(looksLikeFilterLabelKpi(k)).toBe(false);
  });
});

describe("combo-label keys do not leak into stored values", () => {
  const row = (v: number) => ({
    combo_id: null,
    requested_filters: { Area: "Total" },
    filter_verification: { ok: true },
    "Blink TRx": v,
  });

  it("drops slash-label nests next to real KPI keys (stored-row evidence shape)", () => {
    const out = unwrapStoredValues({
      values: {
        "Blink TRx": 7,
        "Total/Total/Total/QTD/All/Total": row(1),
        "AA - East /Total/Total/QTD/All/Total": row(2),
        "AA - East  / Total": row(3),
      },
    });
    expect(out).toEqual({ "Blink TRx": 7 });
  });

  it("recognises a combo row under an unrecognised key", () => {
    expect(isComboRow(row(5))).toBe(true);
    expect(isComboRow({ "Blink TRx": 5 })).toBe(false);
    const out = unwrapStoredValues({ values: { "0": row(5) } });
    expect(out).toEqual({ "Blink TRx": 5 });
  });
});
