import { corsHeaders } from "../_shared/cors.ts";
import {
  isRdsBackend,
  rdsSmokeProbe,
  timingSafeEqualString,
} from "../_shared/db.ts";

function json(status: number, body: Record<string, unknown>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
  });
}

function extractBearer(req: Request): string {
  const auth = req.headers.get("Authorization") || "";
  const m = auth.match(/^Bearer\s+(.+)$/i);
  return (m?.[1] || "").trim();
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { headers: corsHeaders });
  }

  const expected = (Deno.env.get("DB_SMOKE_TOKEN") || "").trim();
  // Disabled when unset/empty — do not fall back to service-role or schedule secrets.
  if (!expected) {
    return json(503, { error: "db-smoke disabled (DB_SMOKE_TOKEN unset)" });
  }

  const token = extractBearer(req);
  if (!token || !timingSafeEqualString(token, expected)) {
    return json(401, { error: "unauthorized" });
  }

  // Reject accidental reuse of other secrets even if they somehow match length tricks —
  // only DB_SMOKE_TOKEN is accepted (already compared). Documented: never accept
  // SUPABASE_SERVICE_ROLE_KEY or SCHEDULE_TICK_SECRET as alternatives.

  if (!isRdsBackend()) {
    return json(503, {
      error: "DB_BACKEND is not rds",
      db_backend: (Deno.env.get("DB_BACKEND") || "").trim() || null,
    });
  }

  try {
    const result = await rdsSmokeProbe();
    return json(200, result);
  } catch (e) {
    const message = e instanceof Error ? e.message : String(e);
    return json(500, { error: "db-smoke failed", detail: message.slice(0, 300) });
  }
});
