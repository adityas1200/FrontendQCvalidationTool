/**
 * RTB ScenarioDetail Run headless/headed/reference — Python API only.
 * Worker resolves credentials, report URL, wrapping; FE must not touch Supabase.
 */
import { fetchCanonicalScriptApi, type CanonicalScript } from "@/api/scenarios";
import {
  enqueueScenarioRun,
  pollPlaywrightJobUntilDone,
} from "@/api/playwrightJobs";
import type { JobStatus } from "@/api/jobs";
import { fetchResultScreenshotObjectUrl } from "@/lib/rtbResultScreenshot";
import { fetchLatestState } from "@/api/scenarios";

export type RtbFilterCombo = {
  id?: string;
  label?: string | null;
  filters?: Record<string, unknown>;
};

export type RtbRunPayload = {
  ok: true;
  extracted: unknown;
  mode?: unknown;
  requested_mode?: unknown;
  fallback_reason?: unknown;
  provider?: unknown;
  __rtb_run_id?: string | null;
  __rtb_test_result_ids?: string[];
  __rtb_screenshot_urls?: Record<string, string>;
  __rtb_screenshot_expired?: boolean;
};

/** Pre-run: load script via Python (never supabase.from("scripts")). */
export async function rtbLoadCanonicalScript(
  scenarioId: string,
): Promise<CanonicalScript | null> {
  const { script } = await fetchCanonicalScriptApi(scenarioId);
  return script;
}

/** Reference target when no in-flight main save — Python latest-state. */
export async function rtbLookupLatestRunId(
  scenarioId: string,
): Promise<string | null> {
  const res = await fetchLatestState(scenarioId, 1);
  return res.items?.[0]?.run_id || null;
}

export async function rtbExecuteMainRun(opts: {
  scenarioId: string;
  mode: "headless" | "headed";
  editorCode: string;
  filterCombinations?: RtbFilterCombo[] | null;
  signal?: AbortSignal;
  onProgress?: (st: JobStatus) => void;
}): Promise<{
  status: JobStatus;
  script: CanonicalScript | null;
  runCode: string;
  payload: RtbRunPayload;
  savedRunId: string | null;
}> {
  const script = await rtbLoadCanonicalScript(opts.scenarioId);
  const dbCode = String(script?.playwright_code || "").trim();
  const editorCode = String(opts.editorCode || "").trim();
  const runCode = dbCode || editorCode;
  if (!runCode) {
    throw new Error("No saved script for this scenario. Generate or Save first.");
  }
  const { job_id } = await enqueueScenarioRun(opts.scenarioId, {
    mode: opts.mode,
    target: "main",
    code: runCode,
    filter_combinations: opts.filterCombinations?.map((c) => ({
      id: c.id,
      label: c.label,
      filters: c.filters,
    })),
  });
  const status = await pollPlaywrightJobUntilDone(job_id, {
    signal: opts.signal,
    onProgress: opts.onProgress,
  });
  const progress = (status.progress || {}) as Record<string, any>;
  const ids: string[] = Array.isArray(progress.test_result_ids)
    ? progress.test_result_ids.map(String)
    : [];
  const shotUrls: Record<string, string> = {};
  let anyExpired = false;
  if (status.status === "succeeded") {
    for (const rid of ids) {
      const shot = await fetchResultScreenshotObjectUrl(rid);
      if (shot.url) shotUrls[rid] = shot.url;
      else if (shot.expired) anyExpired = true;
    }
  }
  const savedRunId = (progress.run_id || status.run_id || null) as string | null;
  const payload: RtbRunPayload = {
    ok: true,
    extracted: progress.extracted || { ok: true, result: { kpis: progress.kpis || {} } },
    mode: progress.mode,
    requested_mode: progress.requested_mode,
    fallback_reason: progress.fallback_reason,
    provider: progress.provider,
    __rtb_run_id: savedRunId,
    __rtb_test_result_ids: ids,
    __rtb_screenshot_urls: shotUrls,
    __rtb_screenshot_expired: anyExpired && !Object.keys(shotUrls).length,
  };
  return { status, script, runCode, payload, savedRunId };
}

export async function rtbExecuteReferenceRun(opts: {
  scenarioId: string;
  mode: "headless" | "headed";
  editorRefCode: string;
  targetRunId: string;
  filterCombinations?: RtbFilterCombo[] | null;
  signal?: AbortSignal;
  onProgress?: (st: JobStatus) => void;
}): Promise<{
  status: JobStatus;
  script: CanonicalScript | null;
  runRef: string;
  payload: RtbRunPayload;
}> {
  const script = await rtbLoadCanonicalScript(opts.scenarioId);
  const dbRef = String(
    (script?.assertion_spec as any)?.__reference_playwright_code || "",
  ).trim();
  const runRef = dbRef || String(opts.editorRefCode || "").trim();
  if (!runRef) {
    throw new Error(
      "No saved reference script for this scenario. Generate or Save first.",
    );
  }
  const { job_id } = await enqueueScenarioRun(opts.scenarioId, {
    mode: opts.mode,
    target: "reference",
    code: runRef,
    target_run_id: opts.targetRunId,
    filter_combinations: opts.filterCombinations?.map((c) => ({
      id: c.id,
      label: c.label,
      filters: c.filters,
    })),
  });
  const status = await pollPlaywrightJobUntilDone(job_id, {
    signal: opts.signal,
    onProgress: opts.onProgress,
  });
  const progress = (status.progress || {}) as Record<string, any>;
  const payload: RtbRunPayload = {
    ok: true,
    extracted: progress.extracted || { ok: true, result: { kpis: progress.kpis || {} } },
    mode: progress.mode,
    requested_mode: progress.requested_mode,
    fallback_reason: progress.fallback_reason,
  };
  return { status, script, runRef, payload };
}
