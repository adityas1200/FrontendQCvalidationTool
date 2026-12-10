// Deno tests for report-login-safety (corp VDI may lack vitest).
import {
  neutralizeFreshSessionWipe,
  preferLibraryLoginSelectors,
  prepareReportLogin,
  prepareReportExecution,
} from "./report-login-safety.ts";

function assert(cond: unknown, msg = "assertion failed"): asserts cond {
  if (!cond) throw new Error(msg);
}
function assertEquals(a: unknown, b: unknown, msg?: string) {
  if (a !== b) throw new Error(msg || `expected ${Deno.inspect(b)}, got ${Deno.inspect(a)}`);
}
function assertIncludes(hay: string, needle: string, msg?: string) {
  if (!hay.includes(needle)) {
    throw new Error(msg || `expected to include ${JSON.stringify(needle)}`);
  }
}
function assertNotIncludes(hay: string, needle: string, msg?: string) {
  if (hay.includes(needle)) {
    throw new Error(msg || `expected not to include ${JSON.stringify(needle)}`);
  }
}

Deno.test("preferLibraryLoginSelectors prefixes #username/#password", () => {
  const src =
    `const __userSel = '#Uid, input[placeholder*="user name" i], input[name*="user" i]';\n` +
    `const __pwdSel  = '#Pwd, input[type="password"], input[placeholder*="password" i]';\n` +
    `const inputs = Array.from(document.querySelectorAll('input[type="password"], #Pwd, #Uid'));`;
  const out = preferLibraryLoginSelectors(src);
  assertIncludes(out, "#username, #Uid, input[placeholder*=\"user name\" i]");
  assertIncludes(out, "#password, #Pwd, input[type=\"password\"]");
  assertIncludes(out, 'input[type="password"], #password, #Pwd, #username, #Uid');
});

Deno.test("neutralizeFreshSessionWipe disables default !HEADED wipe", () => {
  const src =
    `const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : !HEADED;`;
  const out = neutralizeFreshSessionWipe(src);
  assertIncludes(out, "RTB_FRESH_SESSION_V1");
  assertIncludes(out, ": false;");
  assertNotIncludes(out, ": !HEADED;");
  // Idempotent
  assertEquals(neutralizeFreshSessionWipe(out), out);
});

Deno.test("prepareReportLogin applies fresh wipe + selector fixes without race pattern", () => {
  const src = `
export default async ({ page }) => {
  let HEADED = false;
  const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : !HEADED;
  if (__FRESH) { /* wipe */ }
  const __userSel = '#Uid, input[placeholder*="user name" i], input[name*="user" i], input[id*="user" i], input[type="text"]';
  const __pwdSel  = '#Pwd, input[type="password"], input[placeholder*="password" i]';
  await page.type(__userSel, __creds.username).catch(() => {});
  await page.type(__pwdSel, __creds.password).catch(() => {});
  await page.evaluate((pSel) => { return false; }, __pwdSel).catch(() => {});
};
`;
  const out = prepareReportLogin(src);
  assertIncludes(out, "RTB_FRESH_SESSION_V1");
  assertIncludes(out, "#username, #Uid");
  assertIncludes(out, "#password, #Pwd");
  assertIncludes(out, "LOGIN_FAILED: login field could not be cleared");
  assertIncludes(out, "LOGIN_FAILED: login submit control unavailable");
});

Deno.test("prepareReportLogin rewrites generated wait race to 30s observe wait", () => {
  const src = `
export default async ({ page }) => {
  const __sleep = ms => new Promise(r => setTimeout(r, ms));
  const __userSel = '#Uid, input[placeholder*="user name" i]';
  const __pwdSel = '#Pwd, input[type="password"]';
  await page.type(__userSel, __creds.username).catch(() => {});
  await page.type(__pwdSel, __creds.password).catch(() => {});
  await page.evaluate((pSel) => { return true; }, __pwdSel).catch(() => {});
  await Promise.race([
    page.waitForNavigation({ waitUntil: 'domcontentloaded', timeout: 15000 }).catch(() => null),
    __sleep(3000),
  ]);
};
`;
  const out = prepareReportLogin(src);
  assertIncludes(out, "RTB_LOGIN_WAIT_V1");
  assertIncludes(out, "Date.now() + 30000");
  assertIncludes(out, "within 30000ms");
});

Deno.test("prepareReportExecution keeps valid module parseable", () => {
  const parse = (_src: string, _opts: unknown) => ({ type: "Program" });
  const out = prepareReportExecution(
    `export default async ({ page }) => {
      const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : !HEADED;
      return { ok: true };
    };`,
    parse,
  );
  assertIncludes(out, "RTB_FRESH_SESSION_V1");
  assert(out.includes("export default") || out.includes("ok: true"));
});

Deno.test("prepareReportExecution replaces invalid script with LOGIN_FAILED stub", () => {
  const parse = () => {
    throw new SyntaxError("bad");
  };
  const out = prepareReportExecution("export default async ({ page }) => { !!! };", parse);
  assertIncludes(out, "LOGIN_FAILED: invalid script");
});
