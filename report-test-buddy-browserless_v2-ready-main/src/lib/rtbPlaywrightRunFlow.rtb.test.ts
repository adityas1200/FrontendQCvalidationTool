/**
 * Runtime guard: rtb Run headless + Run reference must never hit *.supabase.co.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";

vi.mock("@/lib/authMode", () => ({
  isRtbAuth: () => true,
}));

const root = join(__dirname, "..");

function extractRtbBranch(fnSrc: string): string {
  const normalized = fnSrc.replace(/\r\n/g, "\n");
  const ifRtb = normalized.indexOf("if (rtb) {");
  expect(ifRtb).toBeGreaterThanOrEqual(0);
  const endLen = "\n      return;\n    }".length;
  const markers = [
    "\n      return;\n    }\n    const saveTarget = createManualExecutionTarget",
    "\n      return;\n    }\n    setReferenceSteps([]);",
  ];
  let close = -1;
  for (const m of markers) {
    close = normalized.indexOf(m, ifRtb);
    if (close >= 0) break;
  }
  expect(close).toBeGreaterThan(ifRtb);
  return normalized.slice(ifRtb, close + endLen);
}

describe("rtb playwright run flow — live Supabase guard", () => {
  const originalFetch = globalThis.fetch;
  const apiCalls: string[] = [];

  beforeEach(async () => {
    apiCalls.length = 0;
    vi.resetModules();
    if (!(globalThis as any).URL.createObjectURL) {
      (globalThis as any).URL.createObjectURL = () => "blob:rtb-test";
    }

    // Same fail-closed policy as installRtbSupabaseGuard (boot), applied on global fetch.
    const backendFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.href
            : (input as Request).url;
      const abs = new URL(url, "http://127.0.0.1:8080").href;
      const host = new URL(abs).hostname;
      if (/\.supabase\.co$/i.test(host)) {
        return Promise.reject(
          new Error(`rtb mode: blocked request to Supabase host ${host}`),
        );
      }
      apiCalls.push(`${(init?.method || "GET").toUpperCase()} ${new URL(abs).pathname}`);

      if (abs.includes("/api/v1/scenarios/") && abs.includes("/script") && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            script: {
              id: "scr-1",
              scenario_id: "sc-1",
              playwright_code: "export default async ({ page }) => ({ ok: true });",
              assertion_spec: {
                __reference_playwright_code:
                  "export default async ({ page }) => ({ ok: true, ref: 1 });",
              },
              sql_template_id: null,
              credential_profile_id: null,
              reference_credential_profile_id: null,
              created_at: new Date().toISOString(),
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (abs.includes("/api/v1/scenarios/") && abs.endsWith("/run") && init?.method === "POST") {
        return new Response(JSON.stringify({ job_id: "job-1" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (abs.includes("/api/v1/jobs/job-1")) {
        return new Response(
          JSON.stringify({
            job_id: "job-1",
            kind: "playwright_runtime",
            status: "succeeded",
            progress: {
              phase: "done",
              run_id: "run-1",
              test_result_ids: ["tr-1"],
              kpis: { Revenue: 1 },
              extracted: { ok: true, result: { kpis: { Revenue: 1 } } },
              mode: "headless",
              requested_mode: "headless",
            },
            error_code: null,
            run_id: "run-1",
            created_at: null,
            started_at: null,
            finished_at: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (abs.includes("/api/v1/test-results/tr-1/screenshot")) {
        return new Response(new Uint8Array([137, 80, 78, 71]), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }
      if (abs.includes("/latest-state") || abs.includes("/latest")) {
        return new Response(
          JSON.stringify({ items: [{ id: "tr-0", run_id: "run-prior" }] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ error: `unmocked ${abs}` }), { status: 500 });
    });

    (globalThis as any).window = globalThis;
    globalThis.fetch = backendFetch as typeof fetch;
    // Also install app boot guard (wraps window.fetch) so both layers are active.
    const { installRtbSupabaseGuard } = await import("./rtbSupabaseGuard");
    installRtbSupabaseGuard();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("Run headless loads script via API, POSTs /run, never hits Supabase", async () => {
    const { rtbExecuteMainRun } = await import("./rtbPlaywrightRunFlow");

    await expect(
      fetch("https://abcdefgh.supabase.co/rest/v1/scripts"),
    ).rejects.toThrow(/blocked request to Supabase/);

    const out = await rtbExecuteMainRun({
      scenarioId: "sc-1",
      mode: "headless",
      editorCode: "",
    });
    expect(out.status.status).toBe("succeeded");
    expect(out.savedRunId).toBe("run-1");
    expect(apiCalls.some((c) => c.startsWith("POST ") && c.includes("/run"))).toBe(true);
    expect(apiCalls.some((c) => c.includes("/script"))).toBe(true);
    expect(apiCalls.every((c) => !/supabase/i.test(c))).toBe(true);
  });

  it("Run reference loads script via API, POSTs /run with target_run_id, never hits Supabase", async () => {
    const { rtbExecuteReferenceRun } = await import("./rtbPlaywrightRunFlow");
    const out = await rtbExecuteReferenceRun({
      scenarioId: "sc-1",
      mode: "headless",
      editorRefCode: "",
      targetRunId: "run-prior",
    });
    expect(out.status.status).toBe("succeeded");
    expect(apiCalls.some((c) => c.startsWith("POST ") && c.includes("/run"))).toBe(true);
    expect(apiCalls.every((c) => !/supabase/i.test(c))).toBe(true);
  });

  it("ScenarioDetail rtb branches call rtbExecute* and not fetchCanonicalScript", () => {
    const page = readFileSync(join(root, "pages/ScenarioDetail.tsx"), "utf8");
    const runMode = page.slice(
      page.indexOf("const runMode = async"),
      page.indexOf("const healScript ="),
    );
    const rtbMain = extractRtbBranch(runMode);
    expect(rtbMain).toContain("rtbExecuteMainRun");
    expect(rtbMain).not.toContain("fetchCanonicalScript(");
    expect(rtbMain).not.toContain("persistManualHeadlessRun");
    expect(rtbMain).not.toContain("supabase.");

    const runRef = page.slice(
      page.indexOf("const runRefMode = async"),
      page.indexOf("const runSql = async"),
    );
    const rtbRef = extractRtbBranch(runRef);
    expect(rtbRef).toContain("rtbExecuteReferenceRun");
    expect(rtbRef).not.toContain("fetchCanonicalScript(");
    expect(rtbRef).not.toContain("persistReferenceHeadlessRun");
    expect(rtbRef).not.toContain("supabase.");
  });
});
