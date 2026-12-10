import { wrapCodeWithAuthSession } from "./auth-session-wrap.ts";
import { neutralizeFreshSessionWipe, prepareReportExecutionForAuth } from "./report-login-safety.ts";

function assert(cond: unknown, msg = "assertion failed"): asserts cond {
  if (!cond) throw new Error(msg);
}
function assertEquals(a: unknown, b: unknown, msg?: string) {
  if (a !== b) throw new Error(msg || `expected ${Deno.inspect(b)}, got ${Deno.inspect(a)}`);
}
function assertIncludes(hay: string, needle: string, msg?: string) {
  if (!hay.includes(needle)) throw new Error(msg || `expected to include ${JSON.stringify(needle)}`);
}

const stubParse = (_src: string, _opts: any) => ({ type: "Program" });
const state = { cookies: [{ name: "iSession", value: "x", domain: "mstr", path: "/" }], origins: [] };
const src = `export default async ({ page }) => {
  const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : !HEADED;
  return { ok: true, fresh: __FRESH };
};`;

Deno.test("zip wrap does not set __freshSession=false when cookies present", () => {
  const out = wrapCodeWithAuthSession(src, state as any, "zip");
  assertEquals(out.includes("var __freshSession = false"), false);
  assertEquals(out.includes("clearCookies = async () => {}"), false);
});

Deno.test("current wrap sets __freshSession=false and stubs clearCookies", () => {
  const out = wrapCodeWithAuthSession(src, state as any, "current");
  assertIncludes(out, "var __freshSession = false");
  assertIncludes(out, "clearCookies = async () => {}");
});

Deno.test("zip prepare leaves __FRESH = !HEADED default intact", () => {
  const out = prepareReportExecutionForAuth(
    `const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : !HEADED;`,
    stubParse,
    "zip",
  );
  assertEquals(out.includes("RTB_FRESH_SESSION_V1"), false);
  assertIncludes(out, ": !HEADED");
});

Deno.test("current prepare neutralizes fresh wipe", () => {
  const raw = `const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : !HEADED;`;
  const out = prepareReportExecutionForAuth(raw, stubParse, "current");
  assertIncludes(out, "RTB_FRESH_SESSION_V1");
  assertEquals(neutralizeFreshSessionWipe(out), out);
});
