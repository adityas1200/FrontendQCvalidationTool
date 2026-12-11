/**
 * #11d FE ungate — source/guard tests (no browser).
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import { orchestrateStartErrorMessage } from "./orchestrate";
import { RTB_SUPABASE_ACTION_ALLOWLIST } from "@/lib/rtbSupabaseAllowlist";

const root = resolve(process.cwd());

function src(rel: string) {
  return readFileSync(resolve(root, rel), "utf8");
}

describe("#11d orchestrate FE ungate", () => {
  it("Reports.tsx rtb path uses enqueueOrchestrate; buttons not disabled by rtb", () => {
    const page = src("src/pages/Reports.tsx");
    expect(page).toContain('from "@/api/orchestrate"');
    expect(page).toContain("enqueueOrchestrate");
    expect(page).toMatch(/if\s*\(rtb\)\s*\{[\s\S]*?enqueueOrchestrate/);
    expect(page).not.toMatch(/disabled=\{rtb \|\| \(run\.isPending/);
    expect(page).not.toContain("agentsBlocked={rtb}");
    expect(page).toContain("orchestrateStartErrorMessage");
  });

  it("ReportDetail suite Run + ScheduleEditorRtb Run now use enqueueOrchestrate", () => {
    const page = src("src/pages/ReportDetail.tsx");
    expect(page).toContain("enqueueOrchestrate");
    expect(page).toMatch(/runSuite[\s\S]*?if\s*\(rtb\)\s*\{[\s\S]*?enqueueOrchestrate/);
    expect(page).toContain('trigger_source: "schedule_manual"');
    expect(page).toMatch(/const runNow = async[\s\S]*?enqueueOrchestrate/);
    expect(page).not.toMatch(/disabled=\{rtb \|\| runSuite\.isPending/);
    expect(page).not.toContain('title="Not migrated yet"><Play');
  });

  it("ScenarioResultCard scenario/combo Run uses enqueueOrchestrate on rtb", () => {
    const page = src("src/components/ScenarioResultCard.tsx");
    expect(page).toContain("enqueueOrchestrate");
    expect(page).toContain('trigger_source: "scenario_status_page"');
    expect(page).toContain("concurrency: 1");
    expect(page).not.toMatch(/if\s*\(rtb\)\s*\{\s*toast\.error\(NOT_MIGRATED\)/);
    expect(page).not.toMatch(/disabled=\{rtb \|\| runningComboId/);
  });

  it("409 toast includes Active run short id; never raw code alone", () => {
    const msg = orchestrateStartErrorMessage(
      new ApiError(409, "RUN_ALREADY_ACTIVE", {
        error: "RUN_ALREADY_ACTIVE",
        message: "An overlapping execution is already running.",
        active_run_id: "abcdef12-3456-7890-abcd-ef1234567890",
      }),
    );
    expect(msg).toContain("An overlapping execution is already running.");
    expect(msg).toContain("Active run: abcdef12");
    expect(msg).not.toBe("RUN_ALREADY_ACTIVE");

    const generic = orchestrateStartErrorMessage(new ApiError(500, "orchestrate_failed", null));
    expect(generic).toBe("Could not start the run");
    expect(generic).not.toBe("orchestrate_failed");
  });

  it("cancel stays on cancelRunApi / POST runs cancel (Reports)", () => {
    const page = src("src/pages/Reports.tsx");
    expect(page).toContain("cancelRunApi");
  });

  it("runSingleCombo stays Solo #10 (ScenarioDetail NOT_MIGRATED / playwright path)", () => {
    const page = src("src/pages/ScenarioDetail.tsx");
    expect(page).toMatch(/runSingleCombo[\s\S]{0,400}NOT_MIGRATED|toast\.error\(NOT_MIGRATED\)/);
    expect(page).not.toContain("enqueueOrchestrate");
  });

  // AI_TEST_CHANGE_ACK: #9d ungated ScenarioDetail Generate → allowlist 6 → 5 (agent-scripts dropped).
  it("allowlist is 5 with no agent-orchestrate entries", () => {
    expect(RTB_SUPABASE_ACTION_ALLOWLIST.length).toBe(5);
    const list = RTB_SUPABASE_ACTION_ALLOWLIST.map((e) => `${e.file}::${e.kind}::${e.name}`);
    expect(list.filter((k) => k.includes("agent-orchestrate"))).toEqual([]);
    expect(list).toEqual([
      "src/pages/ReportDetail.tsx::invokeFunction::agent-scenarios",
      "src/pages/ScenarioDetail.tsx::invokeFunction::run-warehouse-sql",
      "src/pages/Auth.tsx::invokeFunction::bootstrap-admin",
      "src/components/ScriptAgentChat.tsx::auth::auth",
      "src/components/ScriptAgentChat.tsx::from::script_agent_conversations",
    ]);
  });
});
