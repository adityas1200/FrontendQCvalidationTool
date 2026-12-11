import { resolve } from "node:path";
import { RTB_SUPABASE_ACTION_ALLOWLIST } from "./rtbSupabaseAllowlist";
import {
  formatLeaks,
  scanSrcTree,
  wouldFlagFetchCanonicalScriptInSharedPath,
  collectSupabaseOnlyIoExports,
} from "./rtbSupabaseStaticScan";

/**
 * J1 / I1 redo — STATIC SCAN of every src/ file for supabase.from|rpc|storage|channel|auth
 * and invokeFunction. Each hit must be (a) unreachable in rtb or (b) on the ACTION allowlist.
 * Also flags rtb-reachable calls into supabase-only helper I/O exports (T2).
 */
describe("J1 rtb Supabase static scan", () => {
  const repoRoot = resolve(process.cwd());
  const srcRoot = resolve(repoRoot, "src");

  it("every supabase/invoke hit is supabase-unreachable or allowlisted", () => {
    const hits = scanSrcTree(srcRoot, repoRoot);
    const leaks = hits.filter((h) => !h.ok);
    if (leaks.length) {
      throw new Error(
        `rtb supabase leaks (${leaks.length}):\n${formatLeaks(leaks)}\n\n` +
          `Allowlist size: ${RTB_SUPABASE_ACTION_ALLOWLIST.length}. ` +
          `Add a gate or an ACTION allowlist entry (file+call+reason).`,
      );
    }
    expect(hits.length).toBeGreaterThan(50);
  });

  it("allowlist is non-empty, exact names only, and entries have reasons", () => {
    expect(RTB_SUPABASE_ACTION_ALLOWLIST.length).toBeGreaterThan(0);
    for (const e of RTB_SUPABASE_ACTION_ALLOWLIST) {
      expect(e.file.startsWith("src/")).toBe(true);
      expect(e.name).not.toBe("*");
      expect(e.name.trim().length).toBeGreaterThan(0);
      expect(e.reason.trim().length).toBeGreaterThan(8);
    }
  });

  it("T2: flags ScenarioDetail→fetchCanonicalScript shared-path regression fixture", () => {
    expect(wouldFlagFetchCanonicalScriptInSharedPath()).toBe(true);
    const { names } = collectSupabaseOnlyIoExports(repoRoot);
    expect(names.has("fetchCanonicalScript")).toBe(true);
    expect(names.has("persistCanonicalScript")).toBe(true);
  });
});
