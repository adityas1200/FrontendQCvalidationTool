/** Brand-suite auth behaviour switch.
 * "zip" = Report Test Buddy.zip fresh-login path (reused:false).
 * "current" = warm reuse + sessionLooksCold + neutralizeFreshSessionWipe.
 * Default "zip" so brand suite matches known-good 908b3223 / 80311bf1.
 */

export type SuiteAuthMode = "zip" | "current";

export function resolveSuiteAuthMode(
  body?: { suite_auth_mode?: unknown } | null,
): SuiteAuthMode {
  const fromBody = typeof body?.suite_auth_mode === "string"
    ? body.suite_auth_mode.trim().toLowerCase()
    : "";
  const fromEnv = (Deno.env.get("SUITE_AUTH_MODE") || "").trim().toLowerCase();
  const raw = fromBody || fromEnv || "zip";
  return raw === "current" ? "current" : "zip";
}
