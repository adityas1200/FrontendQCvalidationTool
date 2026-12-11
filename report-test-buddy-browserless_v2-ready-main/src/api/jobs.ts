import { apiFetch, ApiError } from "./client";

export type JobStatus = {
  job_id: string;
  kind: string;
  status: string;
  progress: Record<string, unknown>;
  result_ref: string | null;
  error_code: string | null;
  run_id: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
};

const TERMINAL = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "failed_interrupted",
]);

export async function getJob(jobId: string): Promise<JobStatus> {
  return apiFetch(`/api/v1/jobs/${jobId}`);
}

/** Poll until terminal or timeout (default 2s / 10 min). */
export async function pollJobUntilDone(
  jobId: string,
  opts?: { intervalMs?: number; timeoutMs?: number; signal?: AbortSignal },
): Promise<JobStatus> {
  const intervalMs = opts?.intervalMs ?? 2000;
  const timeoutMs = opts?.timeoutMs ?? 10 * 60 * 1000;
  const started = Date.now();
  for (;;) {
    if (opts?.signal?.aborted) {
      throw new ApiError(499, "aborted");
    }
    const st = await getJob(jobId);
    if (TERMINAL.has(st.status)) return st;
    if (Date.now() - started >= timeoutMs) {
      throw new ApiError(408, "job_poll_timeout");
    }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
}
