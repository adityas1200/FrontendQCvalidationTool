/**
 * #11d — POST /api/v1/orchestrate (rtb suite / report / scenario Run).
 * Never toast raw error codes; 409 includes Active run: {shortId}.
 */
import { apiFetch, ApiError } from "./client";

export type OrchestrateBody = {
  scope_type: "workstream" | "report" | "scenario";
  scope_id: string;
  concurrency?: number | null;
  trigger_source?: string;
  schedule_id?: string | null;
  single_combo_id?: string | null;
  comparator_override?: string | null;
};

export type OrchestrateStartResponse = {
  run_id: string;
  status: string;
  concurrency: number;
};

export function enqueueOrchestrate(body: OrchestrateBody) {
  return apiFetch<OrchestrateStartResponse>("/api/v1/orchestrate", {
    method: "POST",
    json: body,
  });
}

/** User-facing toast for start failures — masks codes; 409 matches Deno Active run: … */
export function orchestrateStartErrorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    const body = e.body || {};
    if (e.status === 409 || e.code === "RUN_ALREADY_ACTIVE") {
      const base =
        (typeof body.message === "string" && body.message.trim()) ||
        "An overlapping execution is already running.";
      const active = body.active_run_id;
      const suffix = active
        ? ` Active run: ${String(active).slice(0, 8)}.`
        : "";
      return `${base}${suffix}`;
    }
    if (typeof body.message === "string" && body.message.trim()) {
      return body.message.trim();
    }
    return "Could not start the run";
  }
  const msg = (e as { message?: string } | null)?.message;
  if (typeof msg === "string" && msg.trim() && !/^[a-z0-9_]+$/i.test(msg.trim())) {
    return msg.trim();
  }
  return "Could not start the run";
}
