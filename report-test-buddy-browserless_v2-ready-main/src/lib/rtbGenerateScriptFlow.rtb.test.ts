/**
 * #9d — rtb Generate (main / reference) via Python generate-script job.
 * Fakes only: global fetch is replaced; any *.supabase.co / functions/v1 call fails.
 * Toast contract: runs the UNCHANGED ScenarioDetail onSuccess/onError handlers
 * (extracted from source, compiled with esbuild) against the flow's result.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { ApiError } from "@/api/client";
import {
  GENERATE_POLL_INTERVAL_MS,
  GENERATE_POLL_TIMEOUT_MS,
  LLM_NO_CODE_MESSAGE,
  MAIN_NO_CODE_MESSAGE,
  g5ToDenoValidation,
  rtbGenerateScript,
} from "./rtbGenerateScriptFlow";
import { RTB_SUPABASE_ACTION_ALLOWLIST } from "./rtbSupabaseAllowlist";
import {
  buildModeMap,
  classifyHit,
  findHits,
  findSupabaseReachableImports,
  maskCommentsAndStrings,
  normalizeEol,
  scanSrcTree,
  formatLeaks,
} from "./rtbSupabaseStaticScan";

const repoRoot = resolve(process.cwd());
const PAGE = normalizeEol(readFileSync(join(repoRoot, "src/pages/ScenarioDetail.tsx"), "utf8"));
const SID = "11111111-1111-4111-8111-111111111111";
const MAIN_CODE = "export default async ({ page }) => { return { ok: true }; };";
const REF_CODE = "export default async ({ page }) => { return { ok: 'ref' }; };";

// ---------------------------------------------------------------------------
// Fake backend
// ---------------------------------------------------------------------------

type JobState = { status: string; error_code?: string | null; result_ref?: string | null };

class FakeBackend {
  calls: string[] = [];
  bodies: unknown[] = [];
  enqueueStatus = 200;
  enqueueBody: Record<string, unknown> = { job_id: "job-1" };
  /** Sequence of job states returned by successive GET /jobs/{id}. */
  jobStates: JobState[] = [{ status: "succeeded", result_ref: null }];
  script: Record<string, unknown> | null = { playwright_code: MAIN_CODE, assertion_spec: {} };
  private polls = 0;

  fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const abs = new URL(url, "http://127.0.0.1:8080");
    if (/\.supabase\.co$/i.test(abs.hostname) || abs.pathname.includes("/functions/v1/")) {
      throw new Error(`rtb mode: blocked Supabase/edge call ${abs.href}`);
    }
    const method = (init?.method || "GET").toUpperCase();
    this.calls.push(`${method} ${abs.pathname}`);
    if (init?.body) this.bodies.push(JSON.parse(String(init.body)));
    const json = (status: number, body: unknown) =>
      new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    if (method === "POST" && abs.pathname.endsWith("/generate-script")) {
      return json(this.enqueueStatus, this.enqueueBody);
    }
    if (method === "GET" && abs.pathname.startsWith("/api/v1/jobs/")) {
      const st = this.jobStates[Math.min(this.polls, this.jobStates.length - 1)];
      this.polls += 1;
      return json(200, {
        job_id: abs.pathname.split("/").pop(),
        kind: "generate_script",
        progress: {},
        run_id: null,
        created_at: null,
        started_at: null,
        finished_at: null,
        error_code: null,
        result_ref: null,
        ...st,
      });
    }
    if (method === "GET" && abs.pathname === `/api/v1/scenarios/${SID}/script`) {
      return json(200, { script: this.script });
    }
    return json(404, { error: "not_found" });
  });
}

const ref = (o: unknown) => JSON.stringify(o);

// ---------------------------------------------------------------------------
// Unchanged ScenarioDetail handlers, extracted + compiled
// ---------------------------------------------------------------------------

function sliceHandler(mutation: "genScript" | "genReferenceScript", key: "onSuccess" | "onError"): string {
  const start = PAGE.indexOf(`const ${mutation} = useMutation({`);
  expect(start).toBeGreaterThanOrEqual(0);
  const k = PAGE.indexOf(`    ${key}: `, start);
  expect(k).toBeGreaterThan(start);
  const exprStart = k + `    ${key}: `.length;
  // Arrow fn ends at the first "\n    }," (onSuccess / block onError) at this indent.
  const end = PAGE.indexOf("\n    },", exprStart);
  return PAGE.slice(exprStart, end + "\n    }".length);
}

type Fakes = {
  toast: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn>; info: ReturnType<typeof vi.fn> };
  setCode: ReturnType<typeof vi.fn>;
  setRefCode: ReturnType<typeof vi.fn>;
  qc: { setQueryData: ReturnType<typeof vi.fn>; invalidateQueries: ReturnType<typeof vi.fn> };
};

function makeFakes(): Fakes {
  return {
    toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
    setCode: vi.fn(),
    setRefCode: vi.fn(),
    qc: { setQueryData: vi.fn(), invalidateQueries: vi.fn() },
  };
}

function compileHandler(
  mutation: "genScript" | "genReferenceScript",
  key: "onSuccess" | "onError",
  f: Fakes,
  flags: { hasMainCode?: boolean; hasRefCode?: boolean } = {},
): (arg: unknown) => unknown {
  const src = sliceHandler(mutation, key);
  // Handlers only use `: any` param annotations and `as any` casts — strip them, then
  // fail loudly if any other TS syntax sneaks in (new Function would throw).
  const js = `const __h = ${src.replace(/\(\s*(\w+)\s*:\s*any\s*\)/g, "($1)").replace(/\s+as\s+any\b/g, "")};`;
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const factory = new Function(
    "toast", "setCode", "setRefCode", "qc", "id", "hasMainCode", "hasRefCode", "isGenerateAborted",
    `${js}\nreturn __h;`,
  );
  return factory(
    f.toast, f.setCode, f.setRefCode, f.qc, SID,
    Boolean(flags.hasMainCode), Boolean(flags.hasRefCode),
    (e: unknown) => e instanceof ApiError && e.code === "aborted",
  );
}

// ---------------------------------------------------------------------------

describe("#9d rtb Generate flow (Python generate-script)", () => {
  const originalFetch = globalThis.fetch;
  let be: FakeBackend;

  beforeEach(() => {
    be = new FakeBackend();
    globalThis.fetch = be.fetch as unknown as typeof fetch;
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.useRealTimers();
  });

  it("poll settings: 10d interval; timeout ≥ G3 hard cap 3540s + margin", () => {
    expect(GENERATE_POLL_INTERVAL_MS).toBe(2500);
    expect(GENERATE_POLL_TIMEOUT_MS).toBeGreaterThan(3540 * 1000);
  });

  it("main success → enqueue, poll, reload code; today's pass toast", async () => {
    be.jobStates = [
      { status: "queued" },
      { status: "running" },
      {
        status: "succeeded",
        result_ref: ref({
          target: "main",
          generated_by: "skill:kpi",
          validation: { enabled: true, passed: true, attempts: 2, max_attempts: 5 },
        }),
      },
    ];
    const out = await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 });
    expect(be.calls).toEqual([
      `POST /api/v1/scenarios/${SID}/generate-script`,
      "GET /api/v1/jobs/job-1",
      "GET /api/v1/jobs/job-1",
      "GET /api/v1/jobs/job-1",
      `GET /api/v1/scenarios/${SID}/script`,
    ]);
    expect(be.bodies).toEqual([{ target: "main" }]);
    expect(out.script?.playwright_code).toBe(MAIN_CODE);

    const f = makeFakes();
    await compileHandler("genScript", "onSuccess", f, { hasMainCode: false })(out);
    expect(f.setCode).toHaveBeenCalledWith(MAIN_CODE);
    expect(f.toast.success).toHaveBeenCalledWith(
      "Script generated (skill:kpi) — validation passed in 2/5 attempt(s)",
    );
    expect(f.qc.invalidateQueries).toHaveBeenCalledWith({ queryKey: ["script", SID] });
  });

  it("reference success → body target=reference; ref editor gets __reference_playwright_code", async () => {
    be.script = {
      playwright_code: MAIN_CODE,
      assertion_spec: { __reference_playwright_code: REF_CODE },
    };
    be.jobStates = [
      {
        status: "succeeded",
        result_ref: ref({
          target: "reference",
          generated_by: "skill:llm",
          validation: { enabled: true, passed: true, attempts: 1, max_attempts: 5 },
        }),
      },
    ];
    const out = await rtbGenerateScript({ scenarioId: SID, target: "reference", intervalMs: 1 });
    expect(be.bodies).toEqual([{ target: "reference" }]);
    const f = makeFakes();
    await compileHandler("genReferenceScript", "onSuccess", f, { hasRefCode: true })(out);
    expect(f.setRefCode).toHaveBeenCalledWith(REF_CODE);
    expect(f.setCode).not.toHaveBeenCalled();
    expect(f.toast.success).toHaveBeenCalledWith(
      "Reference regenerated — validation passed in 1/5 attempt(s)",
    );
  });

  it("validation soft-fail → code applied + today's error toast with last summary", async () => {
    be.jobStates = [
      {
        status: "succeeded",
        result_ref: ref({
          target: "main",
          generated_by: "skill:llm",
          validation: {
            enabled: true, passed: false, attempts: 5, max_attempts: 5,
            error: "Missing KPI NBRx",
          },
        }),
      },
    ];
    const out = await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 });
    const f = makeFakes();
    await compileHandler("genScript", "onSuccess", f, { hasMainCode: true })(out);
    expect(f.setCode).toHaveBeenCalledWith(MAIN_CODE);
    expect(f.toast.error).toHaveBeenCalledWith(
      "Script saved but validation failed after 5 attempt(s): Missing KPI NBRx",
    );
  });

  it("soft-fail without a summary → today's fallback text (no Python placeholder shown)", () => {
    for (const placeholder of ["validation_failed", "browserless_busy"]) {
      const v = g5ToDenoValidation({ enabled: true, passed: false, attempts: 0, max_attempts: 5, error: placeholder });
      expect(v?.reports).toEqual([]);
    }
  });

  it("validation skipped → today's skip toast", async () => {
    be.jobStates = [
      {
        status: "succeeded",
        result_ref: ref({
          target: "main",
          generated_by: "skill:trend_check",
          validation: {
            enabled: false, passed: false, attempts: 0, max_attempts: 5,
            skipped_reason: "BROWSERLESS_TOKEN not set — skipped validation run",
          },
        }),
      },
    ];
    const out = await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 });
    const f = makeFakes();
    await compileHandler("genScript", "onSuccess", f, { hasMainCode: false })(out);
    expect(f.toast.success).toHaveBeenCalledWith(
      "Script generated (skill:trend_check) (validation skipped: BROWSERLESS_TOKEN not set — skipped validation run)",
    );
  });

  it("job failed (llm_bad_output) → today's failure toast text (main: Deno message; ref: LLM_NO_CODE)", async () => {
    be.jobStates = [{ status: "failed", error_code: "llm_bad_output" }];
    const err = await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 }).catch((e) => e);
    const f = makeFakes();
    compileHandler("genScript", "onError", f)(err);
    expect(f.toast.error).toHaveBeenCalledWith(LLM_NO_CODE_MESSAGE);
    expect(be.calls.some((c) => c.endsWith("/script"))).toBe(false); // no reload on failure

    be = new FakeBackend();
    globalThis.fetch = be.fetch as unknown as typeof fetch;
    be.jobStates = [{ status: "failed", error_code: "llm_bad_output" }];
    const err2 = await rtbGenerateScript({ scenarioId: SID, target: "reference", intervalMs: 1 }).catch((e) => e);
    const f2 = makeFakes();
    compileHandler("genReferenceScript", "onError", f2)(err2);
    expect(f2.toast.error).toHaveBeenCalledWith("LLM_NO_CODE");
  });

  it("job failed (generate_failed / failed_interrupted) → today's default toast, no raw code", async () => {
    for (const [status, code] of [["failed", "generate_failed"], ["failed_interrupted", "worker_lost"]]) {
      be = new FakeBackend();
      globalThis.fetch = be.fetch as unknown as typeof fetch;
      be.jobStates = [{ status, error_code: code }];
      const err = await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 }).catch((e) => e);
      const f = makeFakes();
      compileHandler("genScript", "onError", f)(err);
      expect(f.toast.error).toHaveBeenCalledWith("Generation failed");
      const f2 = makeFakes();
      compileHandler("genReferenceScript", "onError", f2)(err);
      expect(f2.toast.error).toHaveBeenCalledWith("Reference script generation failed");
    }
  });

  it("main succeeded but reloaded code empty → today's hard-fail message (L557–L560)", async () => {
    be.script = { playwright_code: "", assertion_spec: {} };
    be.jobStates = [{ status: "succeeded", result_ref: ref({ target: "main", generated_by: "skill:llm", validation: {} }) }];
    const err = await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 }).catch((e) => e);
    expect((err as Error).message).toBe(MAIN_NO_CODE_MESSAGE);
  });

  it("429 rate_limited → today's error toast (no poll, no raw code)", async () => {
    be.enqueueStatus = 429;
    be.enqueueBody = { error: "rate_limited" };
    const err = await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 }).catch((e) => e);
    expect(be.calls).toEqual([`POST /api/v1/scenarios/${SID}/generate-script`]);
    const f = makeFakes();
    compileHandler("genScript", "onError", f)(err);
    expect(f.toast.error).toHaveBeenCalledWith("Generation failed");
    expect(JSON.stringify(f.toast.error.mock.calls)).not.toContain("rate_limited");
  });

  it("dedupe: enqueue returns an existing in-flight job_id → that job is polled (no second job)", async () => {
    be.enqueueBody = { job_id: "existing-job" };
    be.jobStates = [
      { status: "running" },
      { status: "succeeded", result_ref: ref({ target: "main", generated_by: "skill:llm", validation: {} }) },
    ];
    await rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 1 });
    expect(be.calls.filter((c) => c.startsWith("POST"))).toHaveLength(1);
    expect(be.calls.filter((c) => c.startsWith("GET /api/v1/jobs/"))).toEqual([
      "GET /api/v1/jobs/existing-job",
      "GET /api/v1/jobs/existing-job",
    ]);
  });

  it("poll timeout → today's default error toast", async () => {
    be.jobStates = [{ status: "running" }];
    const err = await rtbGenerateScript({
      scenarioId: SID, target: "main", intervalMs: 1, timeoutMs: 5,
    }).catch((e) => e);
    const f = makeFakes();
    compileHandler("genScript", "onError", f)(err);
    expect(f.toast.error).toHaveBeenCalledWith("Generation failed");
  });

  it("leaving the page aborts polling → no toast", async () => {
    be.jobStates = [{ status: "running" }];
    const ac = new AbortController();
    const p = rtbGenerateScript({ scenarioId: SID, target: "main", intervalMs: 5, signal: ac.signal });
    await new Promise((r) => setTimeout(r, 12));
    ac.abort();
    const err = await p.catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).code).toBe("aborted");
    const polls = be.calls.length;
    await new Promise((r) => setTimeout(r, 20));
    expect(be.calls.length).toBe(polls); // polling stopped
    const f = makeFakes();
    compileHandler("genScript", "onError", f)(err);
    compileHandler("genReferenceScript", "onError", f)(err);
    expect(f.toast.error).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// Supabase mode unchanged + static scan
// ---------------------------------------------------------------------------

describe("#9d Supabase mode unchanged + static scan", () => {
  function mutationBody(name: "genScript" | "genReferenceScript"): string {
    const start = PAGE.indexOf(`const ${name} = useMutation({`);
    const end = PAGE.indexOf("    onSuccess:", start);
    return PAGE.slice(start, end);
  }

  it("Supabase branch still calls agent-scripts with today's exact args, after the rtb return", () => {
    const main = mutationBody("genScript");
    const ref = mutationBody("genReferenceScript");
    expect(main).toContain(
      'const { data, error } = await invokeFunction("agent-scripts", { scenario_id: id });',
    );
    expect(ref).toContain(
      'const { data, error } = await invokeFunction("agent-scripts", { scenario_id: id, target: "reference" });',
    );
    for (const body of [main, ref]) {
      const rtbIdx = body.indexOf("if (rtb) {");
      const retIdx = body.indexOf("return await rtbGenerateScript(", rtbIdx);
      const invIdx = body.indexOf('invokeFunction("agent-scripts"');
      expect(rtbIdx).toBeGreaterThan(-1);
      expect(retIdx).toBeGreaterThan(rtbIdx);
      expect(invIdx).toBeGreaterThan(retIdx);
      expect(body).not.toContain("NOT_MIGRATED");
    }
  });

  it("Generate buttons are no longer rtb-disabled / NOT_MIGRATED-titled", () => {
    expect(PAGE).toContain(
      '<Button size="sm" variant="outline" disabled={genScript.isPending} onClick={() => genScript.mutate()}>',
    );
    expect(PAGE).toContain(
      "disabled={genReferenceScript.isPending || !(scenario as any)?.description?.trim()}",
    );
    expect(PAGE).not.toMatch(/disabled=\{rtb \|\| gen(Script|ReferenceScript)\.isPending/);
  });

  it("static scan: every ScenarioDetail agent-scripts call is supabase-region (not allowlisted)", () => {
    const masked = maskCommentsAndStrings(PAGE);
    const modes = buildModeMap(masked);
    const hits = findHits("src/pages/ScenarioDetail.tsx", PAGE).filter((h) => h.name === "agent-scripts");
    expect(hits.length).toBe(2);
    for (const h of hits) {
      const c = classifyHit(h, PAGE, modes);
      expect(c.ok).toBe(true);
      expect(c.via).toBe("supabase-region");
    }
  });

  it("static scan: rtb Generate flow has NO path to Supabase, incl. via helper imports", () => {
    const reach = findSupabaseReachableImports("src/lib/rtbGenerateScriptFlow.ts", repoRoot);
    expect(reach, JSON.stringify(reach, null, 2)).toEqual([]);
    const flowSrc = readFileSync(join(repoRoot, "src/lib/rtbGenerateScriptFlow.ts"), "utf8");
    expect(maskCommentsAndStrings(flowSrc)).not.toMatch(/\bsupabase\b|\binvokeFunction\b/);
  });

  it("static scan detector is live: a helper importing @/lib/functions is reported", () => {
    // ScenarioDetail itself imports @/lib/functions → must be flagged by the walker.
    const reach = findSupabaseReachableImports("src/pages/ScenarioDetail.tsx", repoRoot);
    expect(reach.some((r) => r.reason === "imports @/lib/functions")).toBe(true);
  });

  it("full-tree static scan has zero leaks", () => {
    const leaks = scanSrcTree(resolve(repoRoot, "src"), repoRoot).filter((h) => !h.ok);
    expect(leaks, formatLeaks(leaks)).toEqual([]);
  });

  it("allowlist = 5, no agent-scripts entry", () => {
    expect(RTB_SUPABASE_ACTION_ALLOWLIST.length).toBe(5);
    expect(RTB_SUPABASE_ACTION_ALLOWLIST.map((e) => `${e.file}::${e.kind}::${e.name}`)).toEqual([
      "src/pages/ReportDetail.tsx::invokeFunction::agent-scenarios",
      "src/pages/ScenarioDetail.tsx::invokeFunction::run-warehouse-sql",
      "src/pages/Auth.tsx::invokeFunction::bootstrap-admin",
      "src/components/ScriptAgentChat.tsx::auth::auth",
      "src/components/ScriptAgentChat.tsx::from::script_agent_conversations",
    ]);
  });

  it("no heal / analyze / propose code is reused by the rtb Generate flow", () => {
    const reach = new Set<string>();
    // Walk via the same import resolver: every file reachable must not be heal/analyze/proposal.
    const flowSrc = readFileSync(join(repoRoot, "src/lib/rtbGenerateScriptFlow.ts"), "utf8");
    for (const m of flowSrc.matchAll(/from\s+["']([^"']+)["']/g)) reach.add(m[1]);
    for (const spec of reach) expect(spec).not.toMatch(/heal|analy[sz]e|propos/i);
    expect(flowSrc).not.toMatch(/agent-heal|agent-analyze|proposal/i);
  });
});
