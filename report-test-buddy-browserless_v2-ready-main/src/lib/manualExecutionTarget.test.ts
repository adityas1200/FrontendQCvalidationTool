import { describe, expect, it } from "vitest";
import { createManualExecutionTarget, requireSavedRun } from "./manualExecutionTarget";

describe("createManualExecutionTarget", () => {
  it("resolves once — later complete(null) does not overwrite a saved run id", async () => {
    const t = createManualExecutionTarget("s1");
    expect(t.isSettled()).toBe(false);
    t.complete("run-abc");
    expect(t.isSettled()).toBe(true);
    t.complete(null);
    await expect(t.savedRun).resolves.toBe("run-abc");
  });

  it("requireSavedRun throws a clear message when no Actual run exists", async () => {
    await expect(requireSavedRun(Promise.resolve(null))).rejects.toThrow(/Run Test script/i);
  });
});
