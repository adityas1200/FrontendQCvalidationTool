import { readFileSync } from "node:fs";
import { resolve } from "node:path";

describe("tests + runs ACTIONS rtb wiring", () => {
  it("Runs/RunDetail cancel+delete use /api/v1 helpers in rtb", () => {
    const runs = readFileSync(resolve(process.cwd(), "src/pages/Runs.tsx"), "utf8");
    const detail = readFileSync(resolve(process.cwd(), "src/pages/RunDetail.tsx"), "utf8");
    expect(runs).toContain("cancelRun");
    expect(runs).toContain("fetchRunDeletePreview");
    expect(runs).toContain('"runs_ui"');
    expect(detail).toContain("cancelRun");
    expect(detail).toContain("deleteRun");
    expect(runs).not.toContain("supabase.co");
    expect(detail).not.toContain("supabase.co");
  });

  it("Status defer/RCA write note_memory/operator_notes; Run detail does not", () => {
    const status = readFileSync(
      resolve(process.cwd(), "src/components/ScenarioResultCard.tsx"),
      "utf8",
    );
    const runCard = readFileSync(
      resolve(process.cwd(), "src/components/RunScenarioCard.tsx"),
      "utf8",
    );
    expect(status).toContain("deferScenario(scenarioId, true)");
    expect(status).toContain("saveTestResultAnalysis(trId, body, true)");
    expect(runCard).toContain("deferScenario(scenarioId, false)");
    expect(runCard).toContain("saveTestResultAnalysis(trId, body, false)");
    expect(status).toContain("Propose fix");
    expect(runCard).toContain("Propose fix");
    expect(status).toMatch(/proposeFix[\s\S]*disabled=\{rtb\}/);
  });

  it("Scenarios restore uses restoreScenario API", () => {
    const src = readFileSync(resolve(process.cwd(), "src/pages/Scenarios.tsx"), "utf8");
    expect(src).toContain("restoreScenario");
  });
});
