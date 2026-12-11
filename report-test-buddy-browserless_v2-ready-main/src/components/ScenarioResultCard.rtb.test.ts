import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

describe("ScenarioResultCard rtb guard (S3 / #11d)", () => {
  it("runScenarioCombo uses enqueueOrchestrate on rtb before invokeFunction", () => {
    const src = readFileSync(
      resolve(__dirname, "ScenarioResultCard.tsx"),
      "utf8",
    ).replace(/\r\n/g, "\n");
    const start = src.indexOf("const runScenarioCombo = async");
    expect(start).toBeGreaterThanOrEqual(0);
    const body = src.slice(start, start + 900);
    expect(body).toContain("enqueueOrchestrate");
    expect(body.indexOf("if (rtb)")).toBeLessThan(body.indexOf("invokeFunction"));
    expect(body.indexOf("enqueueOrchestrate")).toBeLessThan(body.indexOf("invokeFunction"));
  });
});
