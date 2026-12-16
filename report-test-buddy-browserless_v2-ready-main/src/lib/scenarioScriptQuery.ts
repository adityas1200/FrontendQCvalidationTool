import { fetchCanonicalScriptApi } from "@/api/scenarios";
import { fetchCanonicalScript } from "@/lib/canonicalScript";

/** Script configs rarely change while viewing a run — avoid remount storms. */
export const SCENARIO_SCRIPT_STALE_MS = 5 * 60 * 1000;

/** Shared React Query key for Run Detail / ScenarioResultCard (one network fetch per scenario). */
export function scenarioScriptQueryKey(scenarioId: string, rtb: boolean) {
  return ["scenario-script", scenarioId, rtb] as const;
}

export async function fetchScenarioScriptRow(scenarioId: string, rtb: boolean) {
  if (rtb) {
    const res = await fetchCanonicalScriptApi(scenarioId);
    return res.script;
  }
  return (await fetchCanonicalScript(scenarioId, "assertion_spec")).data;
}
