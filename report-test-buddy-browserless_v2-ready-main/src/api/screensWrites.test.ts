import { describe, expect, it } from "vitest";
import { formatDeleteCounts } from "./screens";
import * as screensApi from "./screens";

describe("screens write API surface (rtb)", () => {
  it("formatDeleteCounts lists only positive counts", () => {
    expect(formatDeleteCounts({ scenarios: 2, scripts: 0, filter_matrix: 3 })).toBe(
      "scenarios: 2, filter matrix: 3",
    );
    expect(formatDeleteCounts({})).toBe("no child rows");
  });

  it("exposes write helpers that target /api/v1 only (no supabase.co URLs in module)", () => {
    const src = Object.values(screensApi)
      .filter((v) => typeof v === "function")
      .map((fn) => String(fn))
      .join("\n");
    expect(src).not.toMatch(/supabase\.co/i);
    expect(typeof screensApi.createScreen).toBe("function");
    expect(typeof screensApi.deleteScreenApi).toBe("function");
    expect(typeof screensApi.duplicateScreenApi).toBe("function");
    expect(typeof screensApi.previewDeleteScreen).toBe("function");
    expect(typeof screensApi.createScheduleApi).toBe("function");
    expect(typeof screensApi.createWorkstreamScheduleApi).toBe("function");
    expect(typeof screensApi.fetchWorkstreamSchedules).toBe("function");
    expect(typeof screensApi.patchWorkstreamScheduleApi).toBe("function");
    expect(typeof screensApi.deleteWorkstreamScheduleApi).toBe("function");
  });
});
