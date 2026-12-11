import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  PLAYWRIGHT_POLL_INTERVAL_MS,
  PLAYWRIGHT_POLL_TIMEOUT_MS,
  mapPlaywrightJobError,
  progressToHeadlessSteps,
} from "./playwrightJobs";
import { RTB_SUPABASE_ACTION_ALLOWLIST } from "@/lib/rtbSupabaseAllowlist";

const root = join(__dirname, "..");

describe("10d playwright job FE helpers", () => {
  it("RD3 poll timeout is >= 700s and interval 2–3s", () => {
    expect(PLAYWRIGHT_POLL_TIMEOUT_MS).toBeGreaterThanOrEqual(700_000);
    expect(PLAYWRIGHT_POLL_INTERVAL_MS).toBeGreaterThanOrEqual(2000);
    expect(PLAYWRIGHT_POLL_INTERVAL_MS).toBeLessThanOrEqual(3000);
  });

  it("U1/RD5: login strings; masked message if present; never raw error_code", () => {
    const main = mapPlaywrightJobError("login_failed", "main");
    expect(main.toast).toBe("Report sign-in failed; no retry was attempted.");
    const ref = mapPlaywrightJobError("login_failed", "reference");
    expect(ref.toast).toBe("Reference sign-in failed; no retry was attempted.");
    // L782–783: free-form masked message wins
    expect(
      mapPlaywrightJobError("browserless_http_429", "main", {
        message: "Browserless returned 429 Too Many Requests",
      }).toast,
    ).toBe("Browserless returned 429 Too Many Requests");
    expect(
      mapPlaywrightJobError("run_failed", "main", { error: "KPI extract timed out" }).toast,
    ).toBe("KPI extract timed out");
    // No message → "Run failed"; never toast the machine code
    expect(mapPlaywrightJobError("browserless_http_500").toast).toBe("Run failed");
    expect(mapPlaywrightJobError("browserless_http_429").toast).toBe("Run failed");
    expect(mapPlaywrightJobError("job_poll_timeout").toast).toBe("Run failed");
    expect(mapPlaywrightJobError(null).toast).toBe("Run failed");
    // Message that is just the code is treated as absent
    expect(
      mapPlaywrightJobError("browserless_http_429", "main", { message: "browserless_http_429" }).toast,
    ).toBe("Run failed");
  });

  it("maps progress phases to HeadlessStepLog-compatible steps", () => {
    const steps = progressToHeadlessSteps({ phase: "browserless" }, Date.now() - 1000);
    expect(steps.map((s) => s.step)).toEqual(["queued", "wrapping", "browserless"]);
  });

  it("ScenarioDetail rtb path enqueues/polls and does not FE-persist", () => {
    const page = readFileSync(join(root, "pages/ScenarioDetail.tsx"), "utf8");
    expect(page).toContain("rtbExecuteMainRun");
    expect(page).toContain("rtbExecuteReferenceRun");
    expect(page).toContain("fetchLatestPlaywrightJob");
    expect(page).not.toMatch(/actionsDisabled=\{rtb\}/);
    const runMode = page
      .slice(page.indexOf("const runMode = async"), page.indexOf("const healScript ="))
      .replace(/\r\n/g, "\n");
    const rtbMain = runMode.slice(
      runMode.indexOf("if (rtb) {"),
      runMode.indexOf("\n      return;\n    }\n    const saveTarget = createManualExecutionTarget") +
        "\n      return;\n    }".length,
    );
    expect(rtbMain).toContain("rtbExecuteMainRun");
    expect(rtbMain).not.toContain("persistManualHeadlessRun");
    expect(rtbMain).not.toContain("fetchCanonicalScript(");
  });

  // AI_TEST_CHANGE_ACK: #9d ungated ScenarioDetail Generate → allowlist 6 → 5 (agent-scripts dropped).
  it("allowlist is 5 after #11d (agent-orchestrate ×3) and #9d (agent-scripts)", () => {
    expect(RTB_SUPABASE_ACTION_ALLOWLIST.length).toBe(5);
    const keys = RTB_SUPABASE_ACTION_ALLOWLIST.map((e) => `${e.file}::${e.name}`);
    expect(keys).not.toContain("src/pages/Reports.tsx::agent-orchestrate");
    expect(keys).not.toContain("src/pages/ReportDetail.tsx::agent-orchestrate");
    expect(keys).not.toContain("src/components/ScenarioResultCard.tsx::agent-orchestrate");
    expect(keys).not.toContain("src/pages/ScenarioDetail.tsx::playwright-runtime");
    expect(keys).not.toContain("src/pages/ScenarioDetail.tsx::agent-heal-script");
    expect(keys).not.toContain("src/pages/ScenarioDetail.tsx::agent-scripts");
  });
});


