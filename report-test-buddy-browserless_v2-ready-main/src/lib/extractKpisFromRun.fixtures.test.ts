/**
 * Y5: generate golden fixtures from the real FE extractKpisFromRun, then assert shape.
 */
import { writeFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { extractKpisFromRun } from "@/lib/extractKpisFromRun";

const outDir = resolve(__dirname, "../../backend_py/tests/fixtures/kpi_extract");

const cases: Record<string, unknown> = {
  nested_kpis: {
    extracted: { result: { kpis: { NRx: 12, TRx: 34 } } },
  },
  combo_merge: {
    extracted: {
      result: {
        "Team / Brand": { NRx: 1 },
        "Team / Brand2": { TRx: 2 },
      },
    },
  },
  noise_filtered: {
    extracted: {
      result: {
        ok: true,
        error: null,
        filters_applied: { Team: "A" },
        NRx: 99,
        screenshot_b64: "AAAA",
      },
    },
  },
};

describe("extractKpisFromRun fixtures (Y5)", () => {
  it("writes golden JSON from the real FE function", () => {
    mkdirSync(outDir, { recursive: true });
    for (const [name, input] of Object.entries(cases)) {
      const expected = extractKpisFromRun(input);
      writeFileSync(
        resolve(outDir, `${name}.json`),
        JSON.stringify({ input, expected }, null, 2) + "\n",
      );
      expect(expected).toBeTruthy();
    }
  });

  it("nested_kpis extracts NRx/TRx", () => {
    expect(extractKpisFromRun(cases.nested_kpis)).toMatchObject({ NRx: 12, TRx: 34 });
  });

  it("noise_filtered drops ok/error/filters/screenshot", () => {
    const out = extractKpisFromRun(cases.noise_filtered)!;
    expect(out.NRx).toBe(99);
    expect(out.ok).toBeUndefined();
    expect(out.screenshot_b64).toBeUndefined();
  });
});
