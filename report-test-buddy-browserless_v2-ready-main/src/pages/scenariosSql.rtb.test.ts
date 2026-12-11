import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = resolve(__dirname, "..");

describe("scenarios + run-sql rtb ungates (#6/#8)", () => {
  it("ReportDetail ungates Generate scenarios via Python job poll", () => {
    const page = readFileSync(resolve(root, "pages/ReportDetail.tsx"), "utf8");
    expect(page).toContain("enqueueGenerateScenarios");
    expect(page).toContain("pollJobUntilDone");
    expect(page).toContain("disabled={genScenarios.isPending || !genContext.trim()}");
    expect(page).not.toContain("disabled={rtb || genScenarios.isPending || !genContext.trim()}");
    // #11d: Run suite ungated — no longer disabled={rtb || runSuite…}
    expect(page).not.toContain("disabled={rtb || runSuite.isPending");
    expect(page).toContain("enqueueOrchestrate");
  });

  it("ScenarioDetail ungates Run SQL and wires persistWarehouseExpected via sync", () => {
    const page = readFileSync(resolve(root, "pages/ScenarioDetail.tsx"), "utf8");
    expect(page).toContain("enqueueRunSql");
    expect(page).toContain("fetchRunResults");
    expect(page).toContain("pollJobUntilDone");
    expect(page).toContain("disabled={!tplId || sqlRunning}");
    expect(page).toContain("syncScenarioResultsApi(scenarioId");
    expect(page).toContain("rtb?: boolean");
    // Other ACTIONS stay gated
    // AI_TEST_CHANGE_ACK: #9d ungated Generate (main) — was `disabled={rtb || genScript.isPending}`.
    expect(page).toContain("disabled={genScript.isPending}");
    expect(page).not.toContain("disabled={rtb || genScript.isPending}");
  });

  it("API clients expose enqueue paths", () => {
    const screens = readFileSync(resolve(root, "api/screens.ts"), "utf8");
    const scenarios = readFileSync(resolve(root, "api/scenarios.ts"), "utf8");
    expect(screens).toContain("/api/v1/reports/${reportId}/generate-scenarios");
    expect(scenarios).toContain("/api/v1/scenarios/${scenarioId}/run-sql");
    expect(scenarios).toContain("/api/v1/scenarios/${scenarioId}/run-results");
  });
});
