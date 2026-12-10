// Gateway wrapper around playwright-runtime: load/save MicroStrategy sessions
// keyed by credential profile. playwright-runtime itself is left unchanged.
// SUITE_AUTH_MODE=zip → zip wrap + zip login prepare + force fresh (reused:false).
// SUITE_AUTH_MODE=current → warm reuse + sessionLooksCold + neutralizeFreshSessionWipe.
// Cold/fresh logins are always serialized per credential profile (one at a time).

import { getSupabaseForRequest } from "./auth.ts";
import { fetchCanonicalScript } from "./canonical-script.ts";
import { authSessionLog } from "./auth-session-log.ts";
import { parse } from "npm:acorn@^8.15.0";
import { prepareReportExecutionForAuth } from "./report-login-safety.ts";
import { resolveSuiteAuthMode } from "./suite-auth-mode.ts";
import {
  clearAuthSession,
  extractionLooksUnusable,
  loadAuthSession,
  saveAuthSession,
  sessionLooksCold,
  shouldClearAuthSession,
  shouldRetryAuthSessionFresh,
  shouldSaveAuthSession,
  summarizeExtractionShape,
} from "./auth-session-store.ts";
import {
  extractCapturedStorageState,
  extractCaptureMeta,
  stripCapturedStorageState,
  wrapCodeWithAuthSession,
} from "./auth-session-wrap.ts";

type Handler = (req: Request) => Response | Promise<Response>;

/** Per credential-profile chain: serialize cold/fresh MSTR logins (never overlap). */
const coldLoginChains = new Map<string, Promise<unknown>>();

async function withColdLoginGuard<T>(
  profileId: string | null,
  cold: boolean,
  fn: () => Promise<T>,
  meta: { scenario_id?: string; target?: string } = {},
): Promise<T> {
  if (!profileId || !cold) return fn();
  const prev = coldLoginChains.get(profileId) ?? Promise.resolve();
  const run = prev.then(fn, fn);
  coldLoginChains.set(profileId, run.then(() => undefined, () => undefined));
  authSessionLog("auth_session_cold_login_serialized", {
    profile: profileId,
    scenario_id: meta.scenario_id || null,
    target: meta.target || null,
  });
  return run;
}

function asReportRow(reports: unknown): Record<string, any> {
  if (!reports) return {};
  if (Array.isArray(reports)) return (reports[0] && typeof reports[0] === "object") ? reports[0] : {};
  return typeof reports === "object" ? reports as Record<string, any> : {};
}

async function resolveCredentialProfileId(
  req: Request,
  scenarioId: string | undefined,
  target: "main" | "reference",
): Promise<string | null> {
  if (!scenarioId) return null;
  try {
    const sb = getSupabaseForRequest(req);
    const { data: scriptRow } = await fetchCanonicalScript(
      sb,
      scenarioId,
      "credential_profile_id, reference_credential_profile_id",
    );
    const script = scriptRow as { credential_profile_id?: string | null; reference_credential_profile_id?: string | null } | null;
    const { data: scenario } = await sb.from("scenarios")
      .select("reports(credential_profile_id, reference_credential_profile_id)")
      .eq("id", scenarioId)
      .maybeSingle();
    const report = asReportRow(scenario?.reports);
    if (target === "reference") {
      return script?.reference_credential_profile_id
        || report.reference_credential_profile_id
        || script?.credential_profile_id
        || report.credential_profile_id
        || null;
    }
    return script?.credential_profile_id || report.credential_profile_id || null;
  } catch {
    authSessionLog("auth_session_profile_resolve_failed", {
      error_category: "resolve_error",
    });
    return null;
  }
}

async function invokePlaywright(
  handler: Handler,
  req: Request,
  body: Record<string, unknown>,
  code: string,
): Promise<{ raw?: Response; status: number; headers: Headers; payload: any }> {
  const nextBody = { ...body, code };
  const headers = new Headers(req.headers);
  headers.set("content-type", "application/json");
  const nextReq = new Request(req.url, {
    method: req.method,
    headers,
    body: JSON.stringify(nextBody),
  });
  const resp = await handler(nextReq);
  const contentType = resp.headers.get("content-type") || "";
  if (!contentType.includes("application/json")) {
    return { raw: resp, status: resp.status, headers: resp.headers, payload: null };
  }
  try {
    return { status: resp.status, headers: resp.headers, payload: await resp.json() };
  } catch {
    return { raw: resp, status: resp.status, headers: resp.headers, payload: null };
  }
}

function diagFields(
  profileId: string | null,
  target: "main" | "reference",
  scenarioId: string | undefined,
  reused: boolean,
  payload: unknown,
) {
  const shape = summarizeExtractionShape(payload);
  const meta = extractCaptureMeta(payload);
  return {
    profile: profileId,
    target,
    scenario_id: scenarioId || null,
    reused,
    extracted_ok: shape.extracted_ok,
    extracted_error: shape.error,
    url_path: shape.url_path,
    useful_key_count: shape.useful_key_count,
    empty_key_count: shape.empty_key_count,
    unusable: shape.unusable,
    partial: shape.partial,
    capture_attempted: meta.capture_attempted,
    capture_succeeded: meta.capture_succeeded,
  };
}

export function withPlaywrightAuthSession(handler: Handler): Handler {
  return async (req: Request) => {
    if (req.method === "OPTIONS") return await handler(req);

    let body: Record<string, unknown>;
    try {
      body = await req.json();
    } catch {
      return await handler(req);
    }

    const suiteAuthMode = resolveSuiteAuthMode(body);
    const scenarioId = typeof body.scenario_id === "string" ? body.scenario_id : undefined;
    const target: "main" | "reference" = body.target === "reference" ? "reference" : "main";
    const code = typeof body.code === "string"
      ? prepareReportExecutionForAuth(body.code, parse, suiteAuthMode)
      : "";
    const profileId = await resolveCredentialProfileId(req, scenarioId, target);

    let storageState = null;
    if (suiteAuthMode === "zip") {
      // Zip parity: never inject a warm session for suite scrapes (reused:false).
      if (profileId) {
        authSessionLog("auth_session_zip_force_fresh", {
          target,
          profile: profileId,
          scenario_id: scenarioId || null,
          suite_auth_mode: "zip",
        });
      }
      storageState = null;
    } else if (profileId) {
      storageState = await loadAuthSession(profileId);
      if (storageState && sessionLooksCold(storageState)) {
        authSessionLog("auth_session_treated_cold", {
          target,
          profile: profileId,
          scenario_id: scenarioId || null,
          reason: "expired_or_invalid_cookies",
        });
        storageState = null;
      } else if (storageState) {
        authSessionLog("auth_session_reuse", {
          target,
          profile: profileId,
          cookies: storageState.cookies?.length || 0,
          scenario_id: scenarioId || null,
        });
      }
    } else {
      authSessionLog("auth_session_skip", {
        reason: "no_credential_profile",
        target,
        scenario_id: scenarioId || null,
      });
    }

    const initialCold = suiteAuthMode === "zip"
      ? true
      : sessionLooksCold(storageState);
    const wrappedCode = code
      ? wrapCodeWithAuthSession(code, storageState, suiteAuthMode)
      : code;
    if (code && wrappedCode !== code) {
      authSessionLog("auth_session_wrap", {
        target,
        profile: profileId,
        reused: Boolean(storageState),
        cold: initialCold,
        suite_auth_mode: suiteAuthMode,
        code_bytes: wrappedCode.length,
        scenario_id: scenarioId || null,
      });
    }

    let reused = Boolean(storageState);
    let attempt = await withColdLoginGuard(
      profileId,
      initialCold,
      () => invokePlaywright(handler, req, body, wrappedCode),
      { scenario_id: scenarioId, target },
    );
    let authAttempt = 1;
    const AUTH_FRESH_RETRY_MAX = 2;

    const landedCold = suiteAuthMode === "current"
      ? sessionLooksCold(null, attempt.payload)
      : false;
    if (profileId && reused && attempt.payload && shouldRetryAuthSessionFresh(attempt.payload)) {
      authSessionLog("auth_session_reuse_miss_retry_fresh", {
        ...diagFields(profileId, target, scenarioId, true, attempt.payload),
        reason: "auth_failure_evidence",
        session_action: "clear_and_fresh_login",
        attempt: authAttempt + 1,
        max_attempts: AUTH_FRESH_RETRY_MAX,
        cold_from_login_page: landedCold,
        suite_auth_mode: suiteAuthMode,
      });
      await clearAuthSession(profileId, "auth_failure_reuse_miss");
      const freshWrapped = code
        ? wrapCodeWithAuthSession(code, null, suiteAuthMode)
        : code;
      attempt = await withColdLoginGuard(
        profileId,
        true,
        () => invokePlaywright(handler, req, body, freshWrapped),
        { scenario_id: scenarioId, target },
      );
      reused = false;
      authAttempt += 1;
    } else if (
      profileId &&
      reused &&
      attempt.payload &&
      extractionLooksUnusable(attempt.payload) &&
      !shouldClearAuthSession(attempt.payload)
    ) {
      authSessionLog("auth_session_extraction_failed_session_preserved", {
        ...diagFields(profileId, target, scenarioId, true, attempt.payload),
        reason: "non_auth_unusable_extraction",
        session_action: "preserve",
        session_preserved: true,
      });
    }

    if (
      profileId &&
      !reused &&
      authAttempt < AUTH_FRESH_RETRY_MAX &&
      attempt.payload &&
      shouldRetryAuthSessionFresh(attempt.payload)
    ) {
      authSessionLog("auth_session_fresh_login_retry", {
        ...diagFields(profileId, target, scenarioId, false, attempt.payload),
        reason: "auth_failure_after_fresh",
        session_action: "clear_and_fresh_login",
        attempt: authAttempt + 1,
        max_attempts: AUTH_FRESH_RETRY_MAX,
        cold_from_login_page: suiteAuthMode === "current"
          ? sessionLooksCold(null, attempt.payload)
          : false,
        suite_auth_mode: suiteAuthMode,
      });
      await clearAuthSession(profileId, "auth_failure_fresh_retry");
      const freshWrapped = code
        ? wrapCodeWithAuthSession(code, null, suiteAuthMode)
        : code;
      attempt = await withColdLoginGuard(
        profileId,
        true,
        () => invokePlaywright(handler, req, body, freshWrapped),
        { scenario_id: scenarioId, target },
      );
      authAttempt += 1;
    }

    if (attempt.payload && typeof attempt.payload === "object") {
      (attempt.payload as any).auth_session_attempts = authAttempt;
      (attempt.payload as any).auth_session_reused = reused;
      (attempt.payload as any).suite_auth_mode = suiteAuthMode;
    }

    if (!attempt.payload) {
      return attempt.raw || new Response(JSON.stringify({ error: "playwright_runtime_non_json" }), {
        status: attempt.status || 502,
        headers: { "content-type": "application/json" },
      });
    }

    const payload = attempt.payload;
    const extracted = payload?.extracted ?? payload;
    const captured = extractCapturedStorageState(payload);
    const cookieCount = (captured && typeof captured === "object" && Array.isArray((captured as any).cookies))
      ? (captured as any).cookies.length
      : 0;
    const shape = summarizeExtractionShape(payload);
    const captureMeta = extractCaptureMeta(payload);

    if (profileId) {
      if (shouldClearAuthSession(extracted) || shouldClearAuthSession(payload)) {
        authSessionLog("auth_session_clear_requested", {
          ...diagFields(profileId, target, scenarioId, reused, payload),
          reason: "auth_failure_evidence",
          cookie_count: cookieCount,
        });
        await clearAuthSession(profileId, "auth_failure_evidence");
      } else if (shouldSaveAuthSession(payload, captured)) {
        await saveAuthSession(profileId, captured);
        if (shape.partial) {
          authSessionLog("auth_session_partial_extraction", {
            ...diagFields(profileId, target, scenarioId, reused, payload),
            cookie_count: cookieCount,
            session_preserved: true,
            session_saved: true,
            configured_count: null,
          });
        }
      } else {
        authSessionLog("auth_session_not_saved", {
          ...diagFields(profileId, target, scenarioId, reused, payload),
          cookie_count: cookieCount,
          reason: shape.unusable ? "unusable_extraction" : "invalid_or_missing_capture",
          session_preserved: true,
          capture_attempted: captureMeta.capture_attempted,
          capture_succeeded: captureMeta.capture_succeeded,
        });
      }
    }

    const cleaned = stripCapturedStorageState(payload);
    cleaned.auth_session_reused = reused;
    cleaned.auth_session_attempts = authAttempt;
    cleaned.suite_auth_mode = suiteAuthMode;

    return new Response(JSON.stringify(cleaned), {
      status: attempt.status,
      headers: {
        "content-type": "application/json",
        ...Object.fromEntries(
          [...attempt.headers.entries()].filter(([k]) => {
            const key = k.toLowerCase();
            return key !== "content-type" && key !== "content-length";
          }),
        ),
      },
    });
  };
}
