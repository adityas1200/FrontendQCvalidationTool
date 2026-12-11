import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = resolve(__dirname, "..");

describe("scenario editor 7a/7b/7c rtb wiring", () => {
  it("App mounts ScenarioDetail for /scenarios/:id in RtbRoutes", () => {
    const app = readFileSync(resolve(root, "App.tsx"), "utf8");
    const rtbRoutes = app.slice(0, app.indexOf("function SupabaseRoutes"));
    expect(rtbRoutes).toContain('path="/scenarios/:id"');
    expect(rtbRoutes).toContain("<ScenarioDetail />");
    expect(rtbRoutes).not.toMatch(/path="\/scenarios\/:id"\s+element=\{Placeholder\}/);
  });

  it("ScenarioDetail uses RTB scenario APIs and gates ACTIONS", () => {
    const page = readFileSync(resolve(root, "pages/ScenarioDetail.tsx"), "utf8");
    expect(page).toContain('from "@/api/scenarios"');
    expect(page).toContain("fetchScenario");
    expect(page).toContain("patchScenarioMeta");
    expect(page).toContain("duplicateScenarioById");
    expect(page).toContain("listScenarioVersions");
    expect(page).toContain("fetchCanonicalScriptApi");
    expect(page).toContain("putCanonicalScriptApi");
    expect(page).toContain("listFilterMatrix");
    expect(page).toContain("fetchScreenOptions");
    expect(page).toContain("fetchLatestResults");
    expect(page).toContain("syncScenarioResultsApi");
    expect(page).toContain("deleteScenarioResult");
    expect(page).toContain("pushFilterKeyMapToWorkstream");
    expect(page).toContain("update_reference_code");
    expect(page).toContain("Used by ${usage.used_by} scenarios — save anyway?");
    expect(page).toContain('const NOT_MIGRATED = "Not migrated yet"');
    // AI_TEST_CHANGE_ACK: #9d ungated Generate (main) — was `disabled={rtb || genScript.isPending}`.
    expect(page).toContain("disabled={genScript.isPending}");
    expect(page).not.toContain("disabled={rtb || genScript.isPending}");
    // 10d: Run headless/headed ungated — RuntimeBlock no longer actionsDisabled={rtb}
    expect(page).toContain("rtbExecuteMainRun");
    expect(page).not.toContain("actionsDisabled={rtb}");
  });

  it("F2: ACTIONS still show Not migrated yet; 7c panels use RTB APIs", () => {
    const page = readFileSync(resolve(root, "pages/ScenarioDetail.tsx"), "utf8");
    expect(page).toContain("function NotMigratedPanel");
    expect(page).toContain('data-testid="rtb-not-migrated"');
    expect(page).not.toContain('<NotMigratedPanel label="latest-result" />');
    expect(page).not.toContain('<NotMigratedPanel label="execution-history" />');
  });

  it("isRtbMigratedPath includes scenario detail", () => {
    const mig = readFileSync(resolve(root, "lib/rtbMigration.ts"), "utf8");
    expect(mig).toContain('path.startsWith("/scenarios/")');
  });
});
