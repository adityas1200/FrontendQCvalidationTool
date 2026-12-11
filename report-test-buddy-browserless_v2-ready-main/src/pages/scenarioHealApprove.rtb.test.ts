import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * FEATURE_REMOVAL_PLAN: Auto-heal / Approve UI hidden in rtb (!rtb wrappers).
 * Supabase-mode branches and Deno remain untouched.
 */
describe("Auto-heal / Approve hidden in rtb", () => {
  const page = readFileSync(resolve(__dirname, "ScenarioDetail.tsx"), "utf8").replace(
    /\r\n/g,
    "\n",
  );

  it("Auto-heal extra/footer only render when !rtb", () => {
    expect(page).toMatch(/extra=\{\s*!rtb \?/);
    expect(page).toMatch(/footer=\{\s*!rtb \?/);
    expect(page).toContain("Auto-heal");
    expect(page).toContain("onClick={autoHeal}");
    expect(page).toContain("disabled={rtb || autoHealing || !!running}");
    expect(page).not.toMatch(/onClick=\{healScript\}/);
  });

  it("Approve & save stays supabase-only (inside !rtb footer)", () => {
    expect(page).toContain("Approve & save");
    expect(page).toContain("onClick={approveHeal}");
    const approveFn = page.slice(
      page.indexOf("const approveHeal = async"),
      page.indexOf("const autoHeal = async"),
    );
    expect(approveFn).toMatch(/if \(rtb\)/);
    expect(approveFn).toMatch(/toast\.error\(NOT_MIGRATED\)/);
    expect(approveFn).not.toContain("putCanonicalScriptApi");
  });
});
