/**
 * Explicit ALLOWLIST of gated ACTION call sites that remain in migrated (or
 * shared) source under VITE_AUTH_MODE=rtb. VIEW/WRITE PostgREST must NOT be
 * listed here — those must be unreachable via `if (rtb)` / `enabled: !rtb` /
 * supabase-only files / `if (isRtbAuth()) throw` (see rtbSupabaseStaticScan).
 *
 * No wildcard ("*") names — every entry names an exact function/table.
 * Match key = `${file}::${kind}::${name}`.
 *
 * History: 17 (MIGRATION_INVENTORY §6) → 13 after #2/#4 removed
 * Settings/snowflakeAuth `test-warehouse-connectivity` and card `agent-heal`×2;
 * → 10 after #10d removed ScenarioDetail/headlessTraceRun playwright-runtime + headless-trace;
 * → 9 after feature removal dropped ScenarioDetail `agent-heal-script`;
 * → 6 after #11d ungated orchestrate (Reports/ReportDetail/ScenarioResultCard);
 * → 5 after #9d ungated ScenarioDetail Generate main/reference (`agent-scripts` now only
 *   after a closed `if (rtb) { … return }`, i.e. supabase-region; rtb uses generate-script).
 */
export type RtbSupabaseAllowEntry = {
  /** Path relative to repo root using forward slashes, e.g. src/pages/Reports.tsx */
  file: string;
  /** Call kind */
  kind: "invokeFunction" | "from" | "rpc" | "storage" | "channel" | "auth";
  /** Exact table / function name / "auth" / "storage" / "channel" (no "*") */
  name: string;
  /** 1-based line; 0 = any line in file for this kind+name */
  line: number;
  /** One-line reason the call is safe in rtb */
  reason: string;
};

export const RTB_SUPABASE_ACTION_ALLOWLIST: readonly RtbSupabaseAllowEntry[] = [
  // —— invokeFunction ACTIONS (UI gated or early-return; code still present) ——
  {
    file: "src/pages/ReportDetail.tsx",
    kind: "invokeFunction",
    name: "agent-scenarios",
    line: 0,
    reason: "if (rtb) throw + Generate disabled={rtb}",
  },
  {
    file: "src/pages/ScenarioDetail.tsx",
    kind: "invokeFunction",
    name: "run-warehouse-sql",
    line: 0,
    reason: "Supabase invoke only on !rtb branch; rtb uses enqueueRunSql",
  },
  {
    file: "src/pages/Auth.tsx",
    kind: "invokeFunction",
    name: "bootstrap-admin",
    line: 0,
    reason: "probe/bootstrap skipped when rtb; showBootstrap && !rtb",
  },
  // —— Script agent chat (rtb uses /api/v1/scripts/*/agent-chat; supabase path only when !rtb) ——
  {
    file: "src/components/ScriptAgentChat.tsx",
    kind: "auth",
    name: "auth",
    line: 0,
    reason: "gated behind !isRtbAuth() in ScriptAgentChat history queryFn",
  },
  {
    file: "src/components/ScriptAgentChat.tsx",
    kind: "from",
    name: "script_agent_conversations",
    line: 0,
    reason: "gated behind !isRtbAuth() in ScriptAgentChat history queryFn",
  },
];

export function allowlistKey(e: Pick<RtbSupabaseAllowEntry, "file" | "kind" | "name">): string {
  return `${e.file}::${e.kind}::${e.name}`;
}
