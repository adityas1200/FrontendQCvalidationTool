/** Client-only Deno-equivalent pending rows for a running suite.
 * Scope lookup errors deliberately map to no placeholders: stored results still render. */
export function runningScopePlaceholders(
  run: { status?: string | null; started_at?: string | null } | null | undefined,
  results: Array<{ scenario_id?: string | null }> | null | undefined,
  scopeScenarios: any[] | null | undefined,
  runId?: string,
) {
  if (run?.status !== "running" || !scopeScenarios) return [];
  const have = new Set((results || []).map((r) => r.scenario_id).filter(Boolean));
  return scopeScenarios
    .filter((s) => !have.has(s.id))
    .map((s) => ({
      id: `pending-${s.id}`,
      scenario_id: s.id,
      run_id: runId,
      status: "pending",
      criticality: s.criticality,
      severity: null,
      analysis: null,
      expected: null,
      actual: null,
      diff: null,
      healing_status: null,
      healing_proposal: null,
      screenshot_url: null,
      created_at: run?.started_at || new Date().toISOString(),
      scenarios: s,
    }));
}
