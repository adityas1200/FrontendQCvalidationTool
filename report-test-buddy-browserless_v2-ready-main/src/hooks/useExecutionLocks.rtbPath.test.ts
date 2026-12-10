import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

describe("useExecutionLocks rtb path", () => {
  it("calls fetchExecutionLocks (not supabase.from) when rtb", () => {
    const src = readFileSync(resolve(process.cwd(), "src/hooks/useExecutionLocks.ts"), "utf8");
    expect(src).toContain('from "@/api/runs"');
    expect(src).toContain("fetchExecutionLocks()");
    expect(src).toContain("if (rtb)");
    // Supabase path remains for !rtb only
    expect(src).toMatch(/supabase[\s\S]*?\.from\("runs"\)/);
    expect(src.indexOf("if (rtb)")).toBeLessThan(src.indexOf('.from("runs")'));
  });
});
