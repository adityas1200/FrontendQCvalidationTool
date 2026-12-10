/** Correct known legacy login blocks on execution copies, never database scripts.
 * No browser/runtime dependency: shared by Cloud, local and browser callers.
 * SUITE_AUTH_MODE=zip uses prepareReportExecutionZip (no neutralizeFreshSessionWipe).
 * SUITE_AUTH_MODE=current uses prepareReportExecution (warm-reuse safe).
 */

import type { SuiteAuthMode } from "./suite-auth-mode.ts";

/** Prefer MicroStrategy Library #username/#password before legacy #Uid/#Pwd. */
export function preferLibraryLoginSelectors(code: string): string {
  let next = code;
  next = next.replace(
    /(['"])#Uid,\s*input\[placeholder\*="user name" i\]/g,
    "$1#username, #Uid, input[placeholder*=\"user name\" i]",
  );
  next = next.replace(
    /(['"])#Pwd,\s*input\[type="password"\]/g,
    "$1#password, #Pwd, input[type=\"password\"]",
  );
  next = next.replace(
    /input\[placeholder\*="user name" i\],\s*input\[name\*="user" i\],\s*input\[id\*="user" i\],\s*#Uid/g,
    'input[placeholder*="user name" i], input[name*="user" i], input[id*="user" i], #username, #Uid',
  );
  next = next.replace(
    /input\[type="password"\],\s*#Pwd/g,
    'input[type="password"], #password, #Pwd',
  );
  // PCC wait / __signInState lists that put legacy ids after password without #username.
  next = next.replace(
    /input\[type="password"\],\s*#password,\s*#Pwd,\s*#Uid\b/g,
    'input[type="password"], #password, #Pwd, #username, #Uid',
  );
  next = next.replace(
    /input\[type="password"\],\s*#Pwd,\s*#Uid\b/g,
    'input[type="password"], #password, #Pwd, #username, #Uid',
  );
  return next;
}

/**
 * PCC HCO scripts default `__FRESH = !HEADED`, which CDP-wipes cookies on every
 * headless run and destroys auth-session restore. Only wipe when the runtime
 * explicitly sets `__freshSession === true`.
 */
export function neutralizeFreshSessionWipe(code: string): string {
  if (!code || code.includes("RTB_FRESH_SESSION_V1")) return code;
  let next = code;
  next = next.replace(
    /const __FRESH\s*=\s*\(\s*typeof __freshSession\s*!==\s*['"]undefined['"]\s*\)\s*\?\s*!!__freshSession\s*:\s*!HEADED\s*;/g,
    "const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : false; // RTB_FRESH_SESSION_V1",
  );
  next = next.replace(
    /const __FRESH\s*=\s*typeof __freshSession\s*!==\s*['"]undefined['"]\s*\?\s*!!__freshSession\s*:\s*!HEADED\s*;/g,
    "const __FRESH = typeof __freshSession !== 'undefined' ? !!__freshSession : false; // RTB_FRESH_SESSION_V1",
  );
  return next;
}

/** Lengthen the baked-in 15s post-submit wait on large PCC scripts (still no retry). */
function extendPccLoginWait(code: string): string {
  if (!code) return code;
  let next = code;
  if (!next.includes("RTB_LOGIN_WAIT_MS_V1")) {
    next = next.replace(
      /log\('LOGIN waiting for the sign-in to finish \(15 s max\)'\);/g,
      "log('LOGIN waiting for the sign-in to finish (30 s max)'); // RTB_LOGIN_WAIT_MS_V1",
    );
    next = next.replace(
      /(log\('LOGIN waiting for the sign-in to finish \(30 s max\)'\); \/\/ RTB_LOGIN_WAIT_MS_V1[\s\S]{0,160}?const deadline = Date\.now\(\) \+ )15000(;)/,
      "$130000$2",
    );
  }
  // Also bump prior RTB_LOGIN_WAIT_V1 injections that still used 15s.
  next = next.replace(
    /(\/\/ RTB_LOGIN_WAIT_V1:[^\n]*\n[\s\S]{0,200}?const deadline = Date\.now\(\) \+ )15000(;)/,
    "$130000$2",
  );
  next = next.replace(
    /LOGIN_FAILED: sign-in completion not confirmed within 15000ms; no retry permitted/g,
    "LOGIN_FAILED: sign-in completion not confirmed within 30000ms; no retry permitted",
  );
  return next;
}

export function prepareReportLogin(code: string): string {
  if (!code) return code;
  let next = neutralizeFreshSessionWipe(preferLibraryLoginSelectors(code));
  next = extendPccLoginWait(next);
  if (next.includes("RTB_LOGIN_WAIT_V1")) return next;
  // Only the generated auth race (not filter/data waits) is eligible for wait rewrite.
  const race =
    /await Promise\.race\(\[\s*page\.waitForNavigation\(\{\s*waitUntil:\s*['"]domcontentloaded['"],\s*timeout:\s*15000\s*\}\)\.catch\(\(\)\s*=>\s*null\),\s*(__sleep|sleep)\(3000\),?\s*\]\);/g;
  const hasRace = race.test(next);
  race.lastIndex = 0;
  if (hasRace) {
    next = next.replace(
      race,
      `// RTB_LOGIN_WAIT_V1: observe completion, never navigate or submit again while pending.
      await (async () => {
        const deadline = Date.now() + 30000;
        let clearSince = null;
        while (Date.now() < deadline) {
          let state;
          try {
            state = await page.evaluate(() => {
              const visible = el => Boolean(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
              const inputs = Array.from(document.querySelectorAll('input[type="password"], #password, #Pwd, #username, #Uid, input[placeholder*="user name" i]'));
              const form = inputs.some(visible);
              const rejected = /login\\s*failure|error\\s*in\\s*login|invalid (user|credentials|password)|incorrect (user|password)|account.*(locked|disabled|expired)/i.test(document.body ? document.body.innerText : '');
              const loginPath = /(?:^|\\/)(?:login|signin|sign-in|logon|auth|authentication)(?:\\/|$)/i.test(location.pathname);
              return { form, rejected, loginPath, ready: document.readyState !== 'loading' };
            });
          } catch (_) { state = null; } // Redirects can temporarily destroy the evaluation context.
          if (state && state.rejected) throw new Error('LOGIN_FAILED: report login rejected; no retry permitted');
          if (state && state.ready && !state.form && !state.loginPath) {
            if (clearSince === null) clearSince = Date.now();
            if (Date.now() - clearSince >= 1000) return;
          } else { clearSince = null; }
          await new Promise(resolve => setTimeout(resolve, 250));
        }
        throw new Error('LOGIN_FAILED: sign-in completion not confirmed within 30000ms; no retry permitted');
      })();`,
    );
  }
  // Replace, rather than append to prefilled fields; verify both fields before submit.
  // Apply even when the wait race was absent (custom PCC scripts).
  next = next.replace(
    /await page\.type\((__userSel|userSel|__pwdSel|pwdSel),\s*([^;\n]+?)\)\.catch\(\(\)\s*=>\s*\{\}\);/g,
    (_match, selector: string, value: string) =>
      `await page.evaluate((selector) => {
        const field = document.querySelector(selector);
        if (!field) throw new Error('LOGIN_FAILED: login field unavailable');
        field.value = '';
        field.dispatchEvent(new Event('input', { bubbles: true }));
        field.dispatchEvent(new Event('change', { bubbles: true }));
      }, ${selector}).catch(() => { throw new Error('LOGIN_FAILED: login field could not be cleared'); });
      await page.type(${selector}, ${value}).catch(() => { throw new Error('LOGIN_FAILED: login field could not be filled'); });
      const __filled${selector} = await page.evaluate((selector) => {
        const field = document.querySelector(selector); return field ? field.value : null;
      }, ${selector}).catch(() => null);
      if (__filled${selector} !== ${value}) throw new Error('LOGIN_FAILED: login field verification failed');`,
  );
  // Known submit callbacks returned false or swallowed a click failure. Fail before waiting.
  next = next.replace(
    /\}, (__pwdSel|pwdSel)\)\.catch\(\(\)\s*=>\s*(?:\{\}|false)\);/g,
    "}, $1).catch(() => { throw new Error('LOGIN_FAILED: login submission failed'); }).then(submitted => { if (!submitted) throw new Error('LOGIN_FAILED: login submit control unavailable'); return submitted; });",
  );
  return next;
}

/** Zip path: login wait rewrite only — keeps script `__FRESH = !HEADED` for headless wipe. */
export function prepareReportLoginZip(code: string): string {
  if (!code || code.includes("RTB_LOGIN_WAIT_V1")) return code;
  const race =
    /await Promise\.race\(\[\s*page\.waitForNavigation\(\{\s*waitUntil:\s*['"]domcontentloaded['"],\s*timeout:\s*15000\s*\}\)\.catch\(\(\)\s*=>\s*null\),\s*(__sleep|sleep)\(3000\),?\s*\]\);/g;
  if (!race.test(code)) return code;
  race.lastIndex = 0;
  let next = code.replace(
    race,
    `// RTB_LOGIN_WAIT_V1: observe completion, never navigate or submit again while pending.
      await (async () => {
        const deadline = Date.now() + 15000;
        let clearSince = null;
        while (Date.now() < deadline) {
          let state;
          try {
            state = await page.evaluate(() => {
              const visible = el => Boolean(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
              const inputs = Array.from(document.querySelectorAll('input[type="password"], #Pwd, #Uid, input[placeholder*="user name" i]'));
              const form = inputs.some(visible);
              const rejected = /login\\s*failure|error\\s*in\\s*login|invalid (user|credentials|password)|incorrect (user|password)|account.*(locked|disabled|expired)/i.test(document.body ? document.body.innerText : '');
              const loginPath = /(?:^|\\/)(?:login|signin|sign-in|logon|auth|authentication)(?:\\/|$)/i.test(location.pathname);
              return { form, rejected, loginPath, ready: document.readyState !== 'loading' };
            });
          } catch (_) { state = null; }
          if (state && state.rejected) throw new Error('LOGIN_FAILED: report login rejected; no retry permitted');
          if (state && state.ready && !state.form && !state.loginPath) {
            if (clearSince === null) clearSince = Date.now();
            if (Date.now() - clearSince >= 1000) return;
          } else { clearSince = null; }
          await new Promise(resolve => setTimeout(resolve, 250));
        }
        throw new Error('LOGIN_FAILED: sign-in completion not confirmed within 15000ms; no retry permitted');
      })();`,
  );
  next = next.replace(
    /await page\.type\((__userSel|userSel|__pwdSel|pwdSel),\s*([^;\n]+?)\)\.catch\(\(\)\s*=>\s*\{\}\);/g,
    (_match, selector: string, value: string) =>
      `await page.evaluate((selector) => {
        const field = document.querySelector(selector);
        if (!field) throw new Error('LOGIN_FAILED: login field unavailable');
        field.value = '';
        field.dispatchEvent(new Event('input', { bubbles: true }));
        field.dispatchEvent(new Event('change', { bubbles: true }));
      }, ${selector}).catch(() => { throw new Error('LOGIN_FAILED: login field could not be cleared'); });
      await page.type(${selector}, ${value}).catch(() => { throw new Error('LOGIN_FAILED: login field could not be filled'); });
      const __filled${selector} = await page.evaluate((selector) => {
        const field = document.querySelector(selector); return field ? field.value : null;
      }, ${selector}).catch(() => null);
      if (__filled${selector} !== ${value}) throw new Error('LOGIN_FAILED: login field verification failed');`,
  );
  next = next.replace(
    /\}, (__pwdSel|pwdSel)\)\.catch\(\(\)\s*=>\s*(?:\{\}|false)\);/g,
    "}, $1).catch(() => { throw new Error('LOGIN_FAILED: login submission failed'); }).then(submitted => { if (!submitted) throw new Error('LOGIN_FAILED: login submit control unavailable'); return submitted; });",
  );
  return next;
}

function parseOrStub(
  code: string,
  parse: (source: string, options: any) => unknown,
): string {
  if (!code.trim()) return code;
  try {
    parse(
      /export\s+default/.test(code) ? code : `export default async ({ page }) => {\n${code}\n};`,
      { ecmaVersion: "latest", sourceType: "module" },
    );
    return code;
  } catch {
    return "export default async () => { throw new Error('LOGIN_FAILED: invalid script; no report login attempted'); };";
  }
}

/** Prevent the runtime's invalid-script login fallback without changing runtime. */
export function prepareReportExecution(
  code: string,
  parse: (source: string, options: any) => unknown,
): string {
  return parseOrStub(prepareReportLogin(code), parse);
}

/** Zip Report Test Buddy prepareReportExecution (no neutralizeFreshSessionWipe). */
export function prepareReportExecutionZip(
  code: string,
  parse: (source: string, options: any) => unknown,
): string {
  return parseOrStub(prepareReportLoginZip(code), parse);
}

export function prepareReportExecutionForAuth(
  code: string,
  parse: (source: string, options: any) => unknown,
  mode: SuiteAuthMode,
): string {
  return mode === "zip"
    ? prepareReportExecutionZip(code, parse)
    : prepareReportExecution(code, parse);
}
