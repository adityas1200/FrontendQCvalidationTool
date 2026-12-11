/**
 * Playwright runtime job helpers (10d).
 * Dedicated poll timeout ≥700s — do not reuse heal's 10‑minute default (RD3).
 */
import { apiFetch, ApiError } from "./client";
import type { JobStatus } from "./jobs";
import { getJob } from "./jobs";

/** RD3: interval 2–3s; overall wait ≥ job hard cap 660s + margin. */
export const PLAYWRIGHT_POLL_INTERVAL_MS = 2500;
export const PLAYWRIGHT_POLL_TIMEOUT_MS = 700_000;

const TERMINAL = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "failed_interrupted",
]);

export function enqueueScenarioRun(
  scenarioId: string,
  body: {
    mode?: "headless" | "headed";
    target?: "main" | "reference";
    code?: string | null;
    filter_combinations?: unknown[];
    script_version_id?: string | null;
    target_run_id?: string | null;
  },
) {
  return apiFetch<{ job_id: string }>(`/api/v1/scenarios/${scenarioId}/run`, {
    method: "POST",
    json: body,
  });
}

export function fetchLatestPlaywrightJob(scenarioId: string) {
  return apiFetch<{
    job: {
      job_id: string;
      kind: string;
      status: string;
      progress: Record<string, unknown>;
      error_code: string | null;
      run_id: string | null;
      created_at: string | null;
      started_at: string | null;
      finished_at: string | null;
    } | null;
  }>(`/api/v1/scenarios/${scenarioId}/jobs/latest?kind=playwright_runtime`);
}

/** Poll until terminal; abort via signal when leaving the page (RD3). */
export async function pollPlaywrightJobUntilDone(
  jobId: string,
  opts?: {
    intervalMs?: number;
    timeoutMs?: number;
    signal?: AbortSignal;
    onProgress?: (st: JobStatus) => void;
  },
): Promise<JobStatus> {
  const intervalMs = opts?.intervalMs ?? PLAYWRIGHT_POLL_INTERVAL_MS;
  const timeoutMs = opts?.timeoutMs ?? PLAYWRIGHT_POLL_TIMEOUT_MS;
  const started = Date.now();
  for (;;) {
    if (opts?.signal?.aborted) {
      throw new ApiError(499, "aborted");
    }
    const st = await getJob(jobId);
    opts?.onProgress?.(st);
    if (TERMINAL.has(st.status)) return st;
    if (Date.now() - started >= timeoutMs) {
      throw new ApiError(408, "job_poll_timeout");
    }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
}

/**
 * RD5 / U1 — map job failure → today's ScenarioDetail toast / runError strings.
 * Login: ScenarioDetail L781 / L1119.
 * Else (L782–783): masked message || error text, else "Run failed".
 * Never toast the raw error_code (e.g. browserless_http_429).
 */
export function mapPlaywrightJobError(
  errorCode: string | null | undefined,
  target: "main" | "reference" = "main",
  detail?: { message?: unknown; error?: unknown } | null,
): { toast: string; runError: string } {
  const code = (errorCode || "").trim();
  if (code === "login_failed") {
    if (target === "reference") {
      return {
        toast: "Reference sign-in failed; no retry was attempted.",
        runError:
          "Report sign-in stopped: login failed. Confirm account access before rerunning.",
      };
    }
    return {
      toast: "Report sign-in failed; no retry was attempted.",
      runError:
        "Report sign-in stopped: login failed. Confirm account access before rerunning.",
    };
  }
  // Today L782: data?.message || error?.message || (ok===false ? data?.error : null) || "Run failed"
  const msg = String(detail?.message ?? "").trim() || String(detail?.error ?? "").trim();
  if (msg && msg !== code) {
    return { toast: msg, runError: msg };
  }
  return { toast: "Run failed", runError: "Run failed" };
}

/** Pull masked human text from job progress (never use error_code as the toast). */
export function jobErrorDetailFromProgress(
  progress: Record<string, unknown> | null | undefined,
): { message?: unknown; error?: unknown } {
  if (!progress || typeof progress !== "object") return {};
  return {
    message: progress.message ?? progress.error_message,
    error: progress.error,
  };
}

/** Coarse phases for HeadlessStepLog (Proposed: not per-await trace). */
export function progressToHeadlessSteps(
  progress: Record<string, unknown> | null | undefined,
  startedAtMs: number,
): import("@/lib/headlessTrace").HeadlessStep[] {
  const phase = String(progress?.phase || "queued");
  const order = ["queued", "wrapping", "browserless", "done"] as const;
  const idx = Math.max(0, order.indexOf(phase as (typeof order)[number]));
  const now = Date.now();
  const steps: import("@/lib/headlessTrace").HeadlessStep[] = [];
  for (let i = 0; i <= idx; i++) {
    const p = order[i];
    const done = i < idx || phase === "done";
    steps.push({
      sequence: i + 1,
      timestamp: new Date(startedAtMs + i * 100).toISOString(),
      step: p,
      state: progress?.ok === false && p === "done" ? "error" : done ? "complete" : "start",
      elapsed_ms: Math.max(0, now - startedAtMs),
    });
  }
  return steps;
}
