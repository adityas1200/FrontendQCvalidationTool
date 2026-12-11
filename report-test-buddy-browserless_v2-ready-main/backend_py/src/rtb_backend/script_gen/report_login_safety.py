"""Execution-time script prep (Deno report-login-safety.ts) — no browser dependency."""

from __future__ import annotations

import re


def prefer_library_login_selectors(code: str) -> str:
    next_c = code
    next_c = re.sub(
        r"""(['"])#Uid,\s*input\[placeholder\*="user name" i\]""",
        r'\1#username, #Uid, input[placeholder*="user name" i]',
        next_c,
    )
    next_c = re.sub(
        r"""(['"])#Pwd,\s*input\[type="password"\]""",
        r'\1#password, #Pwd, input[type="password"]',
        next_c,
    )
    next_c = re.sub(
        r'input\[placeholder\*="user name" i\],\s*input\[name\*="user" i\],\s*'
        r'input\[id\*="user" i\],\s*#Uid',
        'input[placeholder*="user name" i], input[name*="user" i], input[id*="user" i], #username, #Uid',
        next_c,
    )
    next_c = re.sub(
        r'input\[type="password"\],\s*#Pwd',
        'input[type="password"], #password, #Pwd',
        next_c,
    )
    return next_c


def neutralize_fresh_session_wipe(code: str) -> str:
    if not code or "RTB_FRESH_SESSION_V1" in code:
        return code
    next_c = code
    next_c = re.sub(
        r"const __FRESH\s*=\s*\(\s*typeof __freshSession\s*!==\s*['\"]undefined['\"]\s*\)\s*\?"
        r"\s*!!__freshSession\s*:\s*!HEADED\s*;",
        "const __FRESH = (typeof __freshSession !== 'undefined') ? !!__freshSession : false; // RTB_FRESH_SESSION_V1",
        next_c,
    )
    next_c = re.sub(
        r"const __FRESH\s*=\s*typeof __freshSession\s*!==\s*['\"]undefined['\"]\s*\?\s*!!__freshSession\s*:\s*!HEADED\s*;",
        "const __FRESH = typeof __freshSession !== 'undefined' ? !!__freshSession : false; // RTB_FRESH_SESSION_V1",
        next_c,
    )
    return next_c


_LOGIN_WAIT_BLOCK = """// RTB_LOGIN_WAIT_V1: observe completion, never navigate or submit again while pending.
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
          } catch (_) { state = null; }
          if (state && state.rejected) throw new Error('LOGIN_FAILED: report login rejected; no retry permitted');
          if (state && state.ready && !state.form && !state.loginPath) {
            if (clearSince === null) clearSince = Date.now();
            if (Date.now() - clearSince >= 1000) return;
          } else { clearSince = null; }
          await new Promise(resolve => setTimeout(resolve, 250));
        }
        throw new Error('LOGIN_FAILED: sign-in completion not confirmed within 30000ms; no retry permitted');
      })();"""

_RACE_RE = re.compile(
    r"await Promise\.race\(\[\s*page\.waitForNavigation\(\{\s*waitUntil:\s*['\"]domcontentloaded['\"],\s*"
    r"timeout:\s*15000\s*\}\)\.catch\(\(\)\s*=>\s*null\),\s*(__sleep|sleep)\(3000\),?\s*\]\);",
    re.M,
)

_TYPE_REPLACE_RE = re.compile(
    r"await page\.type\((__userSel|userSel|__pwdSel|pwdSel),\s*([^;\n]+?)\)\.catch\(\(\)\s*=>\s*\{\}\);",
    re.M,
)

_SUBMIT_REPLACE_RE = re.compile(
    r"\}, (__pwdSel|pwdSel)\)\.catch\(\(\)\s*=>\s*(?:\{\}|false)\);",
    re.M,
)


def prepare_report_login(code: str) -> str:
    if not code:
        return code
    next_c = neutralize_fresh_session_wipe(prefer_library_login_selectors(code))
    if "RTB_LOGIN_WAIT_V1" in next_c:
        return next_c
    if _RACE_RE.search(next_c):
        next_c = _RACE_RE.sub(lambda _m: _LOGIN_WAIT_BLOCK, next_c)

    def _type_repl(m: re.Match[str]) -> str:
        selector, value = m.group(1), m.group(2)
        return (
            f"await page.evaluate((selector) => {{"
            f"const field = document.querySelector(selector);"
            f"if (!field) throw new Error('LOGIN_FAILED: login field unavailable');"
            f"field.value = ''; field.dispatchEvent(new Event('input', {{ bubbles: true }}));"
            f"field.dispatchEvent(new Event('change', {{ bubbles: true }}));"
            f"}}, {selector}).catch(() => {{ throw new Error('LOGIN_FAILED: login field could not be cleared'); }});"
            f"await page.type({selector}, {value}).catch(() => {{ throw new Error('LOGIN_FAILED: login field could not be filled'); }});"
            f"const __filled{selector} = await page.evaluate((selector) => {{"
            f"const field = document.querySelector(selector); return field ? field.value : null;"
            f"}}, {selector}).catch(() => null);"
            f"if (__filled{selector} !== {value}) throw new Error('LOGIN_FAILED: login field verification failed');"
        )

    next_c = _TYPE_REPLACE_RE.sub(_type_repl, next_c)
    next_c = _SUBMIT_REPLACE_RE.sub(
        r"}, \1).catch(() => { throw new Error('LOGIN_FAILED: login submission failed'); })"
        r".then(submitted => { if (!submitted) throw new Error('LOGIN_FAILED: login submit control unavailable'); return submitted; });",
        next_c,
    )
    return next_c


def prepare_report_execution(code: str) -> str:
    """Deno prepareReportExecution — parse step uses export-default probe only (no acorn)."""
    if not (code or "").strip():
        return code
    prepared = prepare_report_login(code)
    if not re.search(r"export\s+default", prepared):
        return (
            "export default async () => { throw new Error('LOGIN_FAILED: invalid script; "
            "no report login attempted'); };"
        )
    return prepared