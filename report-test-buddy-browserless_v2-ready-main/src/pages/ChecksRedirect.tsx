import { Navigate, useLocation } from "react-router-dom";

/** UUID v1–v5 (any hex groups) — invalid → fall through to /scenarios. */
const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Map legacy `/checks` query params to migrated routes (rtb only).
 * Precedence: run_id → scenarios with status (+ optional workstream_id).
 */
export function checksRedirectTarget(search: string): string {
  const params = new URLSearchParams(
    search.startsWith("?") ? search.slice(1) : search,
  );
  const runId = (params.get("run_id") || "").trim();
  if (runId) {
    if (UUID_RE.test(runId)) return `/runs/${runId}`;
    return "/scenarios";
  }

  const status = (params.get("status") || "fail").trim() || "fail";
  const ws = (params.get("workstream_id") || "").trim();
  const next = new URLSearchParams();
  next.set("status", status);
  // Scenarios.tsx already reads workstream_id from the URL.
  if (ws) next.set("workstream_id", ws);
  return `/scenarios?${next.toString()}`;
}

/** RTB replacement for /checks — never mounts Checks.tsx. */
export default function ChecksRedirect() {
  const { search } = useLocation();
  return <Navigate to={checksRedirectTarget(search)} replace />;
}
