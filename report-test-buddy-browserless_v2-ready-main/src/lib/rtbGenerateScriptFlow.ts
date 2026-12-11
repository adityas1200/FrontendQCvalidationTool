/**
 * #9d RTB ScenarioDetail Generate (main) / Generate reference — Python API only.
 *
 * POST /api/v1/scenarios/{id}/generate-script → poll GET /api/v1/jobs/{id} →
 * reload GET /api/v1/scenarios/{id}/script. No Supabase / invokeFunction imports
 * (static scan: rtbSupabaseStaticScan.findSupabaseReachableImports).
 *
 * Returns the SAME response shape the Deno `agent-scripts` call produced
 * (`{ script, generated_by, validation }`, agent-scripts L558–L568 / ~L1611–L1620)
 * so ScenarioDetail's existing onSuccess toast branches (L563–L583 main,
 * L597–L615 reference) run unchanged in both modes.
 */
import { apiFetch, ApiError } from "@/api/client";
import { pollJobUntilDone, type JobStatus } from "@/api/jobs";
import { fetchCanonicalScriptApi, type CanonicalScript } from "@/api/scenarios";
import { PLAYWRIGHT_POLL_INTERVAL_MS } from "@/api/playwrightJobs";

export type GenerateTarget = "main" | "reference";

/** Same cadence as the 10d Run flow (RD3). */
export const GENERATE_POLL_INTERVAL_MS = PLAYWRIGHT_POLL_INTERVAL_MS;
/** G3: GENERATE_SCRIPT_HARD_CAP_S default 3540 s + 120 s margin. */
export const GENERATE_POLL_TIMEOUT_MS = (3540 + 120) * 1000;

/** Deno agent-scripts LLM_NO_CODE `message` (agent-scripts L1468–L1474). */
export const LLM_NO_CODE_MESSAGE =
  "Agent did not return playwright_code. The response was likely truncated or not valid JSON. Check edge function logs for the raw response.";

/** ScenarioDetail L557–L560 (main hard-fail on empty code). */
export const MAIN_NO_CODE_MESSAGE =
  "Generator returned no playwright_code. Check that local agent-scripts is running and the skill template matched.";

/** Deno-shaped validation as read by ScenarioDetail toasts. */
export type DenoValidation = {
  enabled: boolean;
  passed: boolean;
  attempts: number;
  max_attempts: number;
  skipped_reason?: string;
  reports: { summary: string }[];
};

export type GenerateResult = {
  script: CanonicalScript | null;
  target: GenerateTarget;
  generated_by: string | null;
  validation: DenoValidation | null;
};

/** G5 job result_ref: `{ target, generated_by, validation }` (Python public shape). */
type G5Validation = {
  enabled?: boolean;
  passed?: boolean;
  attempts?: number;
  max_attempts?: number;
  skipped_reason?: string;
  error?: string;
};

/** Python-only placeholders for "no last summary" — never shown as toast text (E8). */
const NO_SUMMARY = new Set(["validation_failed", "browserless_busy"]);

/**
 * G5 → Deno validation. Deno toasts read `reports[last].summary`
 * (ScenarioDetail L573 main / L606 reference); Python carries that last summary
 * as `validation.error` (validate_loop.public_validation_shape). Placeholders map
 * to `reports: []` so today's fallback text ("nav/filters/extract" / "checks failed")
 * is used, exactly like Deno's empty-reports skip paths (script-gen-validate-loop
 * L197–L231).
 */
export function g5ToDenoValidation(v: G5Validation | null | undefined): DenoValidation | null {
  if (!v || typeof v !== "object") return null;
  const summary = typeof v.error === "string" ? v.error.trim() : "";
  const out: DenoValidation = {
    enabled: Boolean(v.enabled),
    passed: Boolean(v.passed),
    attempts: Number(v.attempts || 0),
    max_attempts: Number(v.max_attempts || 0),
    reports: summary && !NO_SUMMARY.has(summary) ? [{ summary }] : [],
  };
  if (v.skipped_reason) out.skipped_reason = String(v.skipped_reason);
  return out;
}

/**
 * Failed job / API error → the Error message today's onError toasts
 * (`e?.message || "Generation failed"` L585, `… || "Reference script generation failed"` L616).
 * Empty message ⇒ today's default string. Raw codes are never surfaced except where
 * Deno itself surfaced the same string (reference LLM_NO_CODE, L594).
 */
export function generateFailureMessage(errorCode: string | null | undefined, target: GenerateTarget): string {
  const code = String(errorCode || "").trim();
  if (code === "llm_bad_output") {
    // Main: throw new Error(data.message || data.error) (L555) → the Deno message.
    // Reference: throw new Error(data.error) (L594) → "LLM_NO_CODE".
    return target === "reference" ? "LLM_NO_CODE" : LLM_NO_CODE_MESSAGE;
  }
  // Deno 500 catch returned String(e) — masked here; rate_limited / not_found /
  // generate_failed / poll timeout / failed_interrupted → today's default toast.
  return "";
}

export function isGenerateAborted(e: unknown): boolean {
  return e instanceof ApiError && e.code === "aborted";
}

export function enqueueGenerateScript(scenarioId: string, body: { target: GenerateTarget }) {
  return apiFetch<{ job_id: string }>(`/api/v1/scenarios/${scenarioId}/generate-script`, {
    method: "POST",
    json: body,
  });
}

function parseResultRef(ref: string | null): { generated_by?: unknown; validation?: G5Validation } {
  if (!ref) return {};
  try {
    const obj = JSON.parse(ref);
    return obj && typeof obj === "object" ? obj : {};
  } catch {
    return {};
  }
}

/**
 * Enqueue (dedupe returns the in-flight job_id → we simply poll it), poll to terminal,
 * reload the canonical script. Throws Error(mapped message) on failure; rethrows
 * ApiError("aborted") when the page is left (caller stays silent).
 */
export async function rtbGenerateScript(opts: {
  scenarioId: string;
  target: GenerateTarget;
  signal?: AbortSignal;
  intervalMs?: number;
  timeoutMs?: number;
  onProgress?: (st: JobStatus) => void;
}): Promise<GenerateResult> {
  const { scenarioId, target } = opts;
  let status: JobStatus;
  try {
    const { job_id } = await enqueueGenerateScript(scenarioId, { target });
    status = await pollJobUntilDone(job_id, {
      intervalMs: opts.intervalMs ?? GENERATE_POLL_INTERVAL_MS,
      timeoutMs: opts.timeoutMs ?? GENERATE_POLL_TIMEOUT_MS,
      signal: opts.signal,
    });
  } catch (e) {
    if (isGenerateAborted(e)) throw e;
    // 429 rate_limited, 404, 408 job_poll_timeout, network → today's default toast.
    throw new Error("");
  }
  opts.onProgress?.(status);
  if (status.status !== "succeeded") {
    throw new Error(generateFailureMessage(status.error_code, target));
  }
  const ref = parseResultRef(status.result_ref);
  let script: CanonicalScript | null;
  try {
    script = (await fetchCanonicalScriptApi(scenarioId)).script;
  } catch {
    throw new Error("");
  }
  if (target === "main" && !String(script?.playwright_code || "").trim()) {
    throw new Error(MAIN_NO_CODE_MESSAGE);
  }
  return {
    script,
    target,
    generated_by: typeof ref.generated_by === "string" ? ref.generated_by : null,
    validation: g5ToDenoValidation(ref.validation),
  };
}
