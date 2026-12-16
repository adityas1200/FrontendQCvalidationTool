import { describe, expect, it } from "vitest";
import { scenarioScriptQueryKey, SCENARIO_SCRIPT_STALE_MS } from "./scenarioScriptQuery";

describe("scenarioScriptQuery", () => {
  it("uses one shared key shape for Run Detail and scenario cards", () => {
    expect(scenarioScriptQueryKey("d39dd845-2a1b-4493-822e-a27a2e67680a", true)).toEqual([
      "scenario-script",
      "d39dd845-2a1b-4493-822e-a27a2e67680a",
      true,
    ]);
  });

  it("keeps script rows fresh long enough to skip remount refetch storms", () => {
    expect(SCENARIO_SCRIPT_STALE_MS).toBeGreaterThanOrEqual(60_000);
  });
});
