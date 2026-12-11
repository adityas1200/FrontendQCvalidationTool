"""LLM generate path — Deno agent-scripts L573–L1569 (agentKey ``scripts``).

Prompt assets extracted from Deno via ``scripts/extract-scripts-llm-prompt.mjs``.
Never log or store prompt text / raw LLM output.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from rtb_backend.llm.client import call_agent
from rtb_backend.llm.fake import get_llm_transport_override
from rtb_backend.llm.json_parse import try_parse_json

_log = logging.getLogger("rtb.script_gen.llm")

_ASSETS = Path(__file__).resolve().parent / "assets"


def _load_asset(name: str) -> str:
    return (_ASSETS / name).read_text(encoding="utf-8")


def scripts_system_prompt() -> str:
    """Deno agent-scripts ``const sys`` L573–L1342 (+ SCRIPT_GEN_SKILL_LLM_BLOCK)."""
    return _load_asset("scripts_system_prompt.txt")


def build_scripts_user_prompt(
    *,
    scenario: dict[str, Any],
    target_url: str,
    filter_combos: list[dict[str, Any]],
    cred: dict[str, Any] | None,
    is_reference_target: bool,
    main_should_use_reference_source: bool,
) -> str:
    """Deno L1349–L1417 — username/login_url in prompt (Mayank Q5 open)."""
    ui_main = _load_asset("ui_context_note_main.txt")
    ui_ref = _load_asset("ui_context_note_reference.txt")
    ui_note = ui_ref if is_reference_target else ui_main
    frontend_note = ""
    if main_should_use_reference_source:
        frontend_note = (
            "\nFRONTEND SOURCE: The description states the frontend UI values come from "
            "the REFERENCE URL (not the primary report URL). Open and scrape the Report "
            "URL provided below — it is already the reference URL, and __creds are the "
            "reference credentials. Do not attempt to switch URLs.\n"
        )
    reports = scenario.get("reports") or {}
    kpi_config = reports.get("kpi_config")
    if cred:
        cred_line = (
            f'yes (profile "{cred.get("name")}", username "{cred.get("username")}", '
            f'loginUrl "{cred.get("login_url") or "(none — use report URL)"}") '
            f"— use __creds in the script"
        )
    else:
        cred_line = "no — skip login block"
    return (
        f"{ui_note}{frontend_note}\n\n"
        f"Scenario: {scenario.get('title')}\n"
        f"Description: {scenario.get('description')}\n"
        f"Target: {'REFERENCE script (second screen)' if is_reference_target else 'MAIN script (first screen)'}\n"
        f"Report URL to open: {target_url}\n"
        f"KPI labels to scrape from the UI: {json.dumps(kpi_config)}\n"
        f"Credentials available: {cred_line}\n"
        f"Filter combinations ({len(filter_combos)}): {json.dumps(filter_combos)}"
    )


def recover_playwright_code(text: str) -> str | None:
    """Deno L1433–L1459."""
    if not text:
        return None
    key_m = re.search(r'"playwright_code"\s*:\s*"', text)
    if key_m:
        # find opening quote after colon
        colon = text.find(":", key_m.start())
        start = text.find('"', colon) + 1
        out: list[str] = []
        i = start
        while i < len(text):
            ch = text[i]
            if ch == "\\" and i + 1 < len(text):
                n = text[i + 1]
                out.append(
                    {
                        "n": "\n",
                        "t": "\t",
                        "r": "\r",
                        '"': '"',
                        "\\": "\\",
                        "/": "/",
                        "b": "\b",
                        "f": "\f",
                    }.get(n, n)
                )
                i += 2
                continue
            if ch == '"':
                break
            out.append(ch)
            i += 1
        recovered = "".join(out)
        if re.search(r"export\s+default\s+async\s*\(", recovered):
            return recovered
    fence = re.search(r"```(?:js|javascript|ts|typescript)?\s*([\s\S]*?)```", text)
    if fence and re.search(r"export\s+default\s+async\s*\(", fence.group(1)):
        return fence.group(1).strip()
    exp = text.find("export default async")
    if exp >= 0:
        return text[exp:].strip()
    return None


def inject_auth_preamble(playwright_code: str, *, report_url: str) -> str:
    """Deno L1483–L1568 — inject when cred profile present."""
    login_preamble = _AUTH_PREAMBLE_TEMPLATE.replace(
        "__REPORT_URL_JSON__", json.dumps(report_url)
    )
    m = re.search(
        r"(export\s+default\s+async\s*\(\s*\{\s*page[^}]*\}\s*\)\s*=>\s*\{)",
        playwright_code,
    )
    if m:
        return playwright_code.replace(m.group(1), f"{m.group(1)}\n{login_preamble}", 1)
    return f"export default async ({{ page }}) => {{\n{login_preamble}\n{playwright_code}\n}};"


# Exact Deno L1488–L1558 body (report URL substituted).
_AUTH_PREAMBLE_TEMPLATE = r"""
  // === AUTO-INJECTED SESSION-AWARE AUTH CHECK (do not remove) ===
  const __sleep = ms => new Promise(r => setTimeout(r, ms));
  const __reportUrl = __REPORT_URL_JSON__;
  const __tryWidenViewport = async () => {
    try { if (typeof page.setViewport === 'function') await page.setViewport({ width: 1920, height: 1080, deviceScaleFactor: 1 }); } catch (_) {}
    try { if (typeof page.setViewportSize === 'function') await page.setViewportSize({ width: 1920, height: 1080 }); } catch (_) {}
    try {
      await page.evaluate(() => {
        document.documentElement.style.zoom = '100%';
        if (document.body) document.body.style.zoom = '100%';
      });
    } catch (_) {}
  };
  await __tryWidenViewport();
  const __detectLoginForm = () => page.evaluate(() => {
    const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
    const hasUserField = !!document.querySelector(
      'input[placeholder*="user name" i], input[name*="user" i], input[id*="user" i], #username, #Uid'
    );
    const hasPwdField = !!document.querySelector('input[type="password"], #password, #Pwd');
    const hasLoginBtn = Array.from(document.querySelectorAll('button, input[type="submit"], div[role="button"], a'))
      .some(el => /log ?in/.test(norm(el.innerText || el.value || '')));
    return hasUserField || hasPwdField || hasLoginBtn;
  }).catch(() => false);
  await page.goto(__reportUrl, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
  await __sleep(2000);
  let __hasLoginForm = await __detectLoginForm();
  if (__hasLoginForm && typeof __creds !== 'undefined' && __creds && __creds.username) {
    const __onLoginPage = await page.evaluate(() => /\/auth\/ui\/loginPage/i.test(location.href)).catch(() => false);
    if (!__onLoginPage && __creds.loginUrl) {
      await page.goto(__creds.loginUrl, { waitUntil: 'domcontentloaded' }).catch(() => {});
      await __sleep(1000);
    }
    const __userSel = '#username, #Uid, input[placeholder*="user name" i], input[name*="user" i], input[id*="user" i], input[type="text"]';
    const __pwdSel  = '#password, #Pwd, input[type="password"], input[placeholder*="password" i]';
    await page.type(__userSel, __creds.username).catch(() => {});
    await page.type(__pwdSel, __creds.password).catch(() => {});
    await page.evaluate((pSel) => {
      const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
      const cands = Array.from(document.querySelectorAll('button, input[type="submit"], div[role="button"], a'));
      let btn = cands.find(el => norm(el.innerText || el.value || '') === 'log in with credentials');
      if (!btn) btn = cands.find(el => /log ?in/.test(norm(el.innerText || el.value || '')));
      if (btn) { btn.click(); return true; }
      const pwd = document.querySelector(pSel);
      const form = pwd && pwd.closest('form');
      if (form) { (form.requestSubmit ? form.requestSubmit() : form.submit()); return true; }
      return false;
    }, __pwdSel).catch(() => {});
    await Promise.race([
      page.waitForNavigation({ waitUntil: 'domcontentloaded', timeout: 15000 }).catch(() => null),
      __sleep(3000),
    ]);
    await __sleep(1500);
    const __loginFailed = await page.evaluate(() =>
      /login\s*failure|error\s*in\s*login|invalid (user|credentials|password)|incorrect (user|password)/i.test(document.body.innerText || '')
    ).catch(() => false);
    if (__loginFailed) {
      return { ok: false, error: 'LOGIN_FAILED', message: 'Credentials rejected by the report login page' };
    }
    await page.goto(__reportUrl, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch(() => {});
    await __sleep(2000);
    __hasLoginForm = await __detectLoginForm();
    if (__hasLoginForm) {
      return { ok: false, error: 'LOGIN_FAILED', message: 'Still on login page after submitting credentials' };
    }
    await __tryWidenViewport();
  } else if (__hasLoginForm) {
    return { ok: false, error: 'AUTH_REQUIRED', message: 'Login form present but no credentials provided' };
  }
  // === END AUTO-INJECTED AUTH CHECK ===
"""


class LlmNoCodeError(RuntimeError):
    """Maps to Deno LLM_NO_CODE / job error_code ``llm_bad_output``."""


def generate_via_llm(
    *,
    scenario: dict[str, Any],
    target_url: str,
    filter_combos: list[dict[str, Any]],
    cred: dict[str, Any] | None,
    is_reference_target: bool,
    main_should_use_reference_source: bool,
    db=None,
) -> str:
    """Call agentKey scripts; return playwright_code. Never logs prompt/raw."""
    sys_p = scripts_system_prompt()
    user_p = build_scripts_user_prompt(
        scenario=scenario,
        target_url=target_url,
        filter_combos=filter_combos,
        cred=cred,
        is_reference_target=is_reference_target,
        main_should_use_reference_source=main_should_use_reference_source,
    )
    env = {
        "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", ""),
        "ANTHROPIC_BASE_URL": os.environ.get(
            "ANTHROPIC_BASE_URL", "https://api.anthropic.com"
        ),
        "CLAUDE_MODEL": os.environ.get("CLAUDE_MODEL", ""),
    }
    if not (env["ANTHROPIC_API_KEY"] or "").strip():
        # Tests inject Fake transport; still need a non-empty key for call_agent.
        if get_llm_transport_override() is not None:
            env["ANTHROPIC_API_KEY"] = "test-key"
        else:
            raise RuntimeError("missing_anthropic_api_key")

    _log.info(
        "scripts_llm_start target=%s filter_combo_count=%s has_cred=%s",
        "reference" if is_reference_target else "main",
        len(filter_combos),
        bool(cred),
    )
    raw = call_agent(
        agent_key="scripts",
        messages=[
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        db=db,
        json_mode=True,
        transport=get_llm_transport_override(),
        env=env,
    )
    parsed = try_parse_json(raw) or {}
    code = None
    if isinstance(parsed, dict):
        code = parsed.get("playwright_code")
    if not code:
        code = recover_playwright_code(str(raw or ""))
    if not code or not str(code).strip():
        _log.info("scripts_llm_no_code raw_bytes=%s", len(str(raw or "")))
        raise LlmNoCodeError("LLM_NO_CODE")
    code = str(code)
    if cred:
        code = inject_auth_preamble(code, report_url=target_url)
    _log.info("scripts_llm_ok code_bytes=%s", len(code.encode("utf-8")))
    return code
