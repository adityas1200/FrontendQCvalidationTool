import { runtimeScrapeSucceeded } from "./brand-extraction.ts";

function assertEquals(a: unknown, b: unknown, msg?: string) {
  if (a !== b) throw new Error(msg || `expected ${Deno.inspect(b)}, got ${Deno.inspect(a)}`);
}

const prisma = "AA - East / Total / Total / R12M / Prisma Health Tuomey Hospital";

Deno.test("runtimeScrapeSucceeded false when combo has HCO_NOT_SELECTED", () => {
  const payload = {
    ok: true,
    extracted: {
      ok: true,
      result: {
        results: {
          [prisma]: {
            ok: false,
            error: "HCO_NOT_SELECTED_IN_SEARCH: Prisma Health Tuomey Hospital",
          },
        },
      },
    },
  };
  assertEquals(runtimeScrapeSucceeded(payload, [{ label: prisma, id: "1" }]), false);
});

Deno.test("runtimeScrapeSucceeded false for PAGE_NOT_RESPONDING envelope", () => {
  assertEquals(runtimeScrapeSucceeded({ ok: false, error: "PAGE_NOT_RESPONDING" }, []), false);
});

Deno.test("runtimeScrapeSucceeded true when combo has KPI values and no error", () => {
  const payload = {
    ok: true,
    extracted: {
      result: {
        results: {
          [prisma]: { "KPI A": 1, "KPI B": 2 },
        },
      },
    },
  };
  assertEquals(runtimeScrapeSucceeded(payload, [{ label: prisma }]), true);
});

Deno.test("runtimeScrapeSucceeded ignores extracted_ok alone when combo failed", () => {
  const payload = {
    ok: true,
    extracted: {
      result: {
        results: {
          [prisma]: { error: "DROPDOWN_DID_NOT_OPEN", ok: false },
        },
      },
    },
    auth_session_reused: true,
  };
  assertEquals(runtimeScrapeSucceeded(payload, [{ label: prisma }]), false);
});
