"""prepareWrappedScript parity — __creds via json.dumps only (Y3)."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from rtb_backend.runs.sanitize import mask_secrets_in_text

_log = logging.getLogger("rtb.browserless.wrap")

# Never log code or wrapped code (Y4).


def _json_lit(value: Any) -> str:
    """JSON encoder for embedding in JS — never string-concatenate secrets."""
    return json.dumps(value, ensure_ascii=True)


def sanitize_browserless_code(code: str) -> str:
    """Light parity with playwright-runtime sanitizeBrowserlessCode (networkidle)."""
    out = code or ""
    out = re.sub(
        r"""waitUntil\s*:\s*['"]networkidle['"]""",
        "waitUntil: 'domcontentloaded'",
        out,
    )
    out = re.sub(
        r"""['"]networkidle['"]""",
        "'domcontentloaded'",
        out,
    )
    return out


def prepare_wrapped_script(
    code: str,
    creds: dict[str, Any] | None,
    report_url: str | None,
    filter_combinations: list[Any] | None = None,
) -> str:
    """Port of prepareWrappedScript (playwright-runtime/index.ts L547–650).

    ``__creds`` / filters / REPORT_URL are emitted with ``json.dumps`` only.
    """
    js_code = (code or "").strip()
    looks_python = bool(
        re.match(r"^\s*(import|from |def |async def |class )", js_code, re.M)
    ) or ("playwright.async_api" in js_code)
    if looks_python or not js_code:
        js_code = (
            "export default async ({ page }) => {\n"
            "  await page.goto('about:blank');\n"
            "  return { ok: true, note: 'Legacy/empty script — regenerate via "
            "agent-scripts for JS Playwright code.' };\n"
            "};"
        )
    elif not re.search(r"export\s+default", js_code):
        js_code = f"export default async ({{ page }}) => {{\n{js_code}\n}};"

    original_js = js_code
    js_code = sanitize_browserless_code(js_code)

    def assemble(user_source: str) -> str:
        creds_literal = (
            f"const __creds = {_json_lit(creds)};"
            if creds is not None
            else "const __creds = null;"
        )
        filters_literal = (
            f"const __filterCombinations = {_json_lit(filter_combinations or [])};"
        )
        process_shim = (
            f"var process = {{ env: {{ REPORT_URL: {_json_lit(report_url or '')} }} }};"
        )
        user_fn = re.sub(
            r"^[ \t]*export\s+default\s+",
            "const __userFn = ",
            user_source,
            count=1,
            flags=re.M,
        )
        if report_url:
            user_fn = re.sub(
                r"""const __reportUrl\s*=\s*process\.env\.REPORT_URL\s*\|\|\s*("[^"]*"|'[^']*')\s*;""",
                f"const __reportUrl = {_json_lit(report_url)};",
                user_fn,
            )
        return f"""
{creds_literal}
{filters_literal}
{process_shim}
{user_fn}
export default async (ctx) => {{
  try {{ ctx.page.setDefaultTimeout(15000); }} catch {{}}
  try {{ ctx.page.setDefaultNavigationTimeout(30000); }} catch {{}}
  try {{ if (typeof ctx.page.setViewport === 'function') await ctx.page.setViewport({{ width: 1920, height: 1080, deviceScaleFactor: 1 }}); }} catch {{}}
  try {{ await ctx.page.setViewportSize({{ width: 1920, height: 1080 }}); }} catch {{}}
  const applyZoom100 = async () => {{
    try {{
      await ctx.page.evaluate(() => {{
        document.documentElement.style.zoom = '100%';
        if (document.body) document.body.style.zoom = '100%';
      }});
    }} catch {{}}
  }};
  try {{
    const _goto = ctx.page.goto.bind(ctx.page);
    ctx.page.goto = async (...args) => {{
      const r = await _goto(...args);
      await applyZoom100();
      return r;
    }};
  }} catch {{}}
  await applyZoom100();
  let result = null, ok = true, error = null;
  try {{ result = await __userFn(ctx); }} catch (e) {{ ok = false; error = String(e && e.message || e); }}
  let screenshot = null, url = null;
  try {{ url = ctx.page.url(); }} catch {{}}
  try {{
    const dims = await ctx.page.evaluate(() => ({{
      w: Math.max(document.documentElement.scrollWidth, document.body ? document.body.scrollWidth : 0, document.documentElement.clientWidth),
      h: Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0, document.documentElement.clientHeight),
    }}));
    const targetW = Math.min(Math.max(dims.w || 1920, 1920), 1920);
    const targetH = Math.min(Math.max(dims.h || 1080, 1080), 2160);
    try {{ if (typeof ctx.page.setViewport === 'function') await ctx.page.setViewport({{ width: targetW, height: targetH, deviceScaleFactor: 1 }}); }} catch {{}}
    await ctx.page.setViewportSize({{ width: targetW, height: targetH }});
    await ctx.page.waitForTimeout(500);
  }} catch {{}}
  await applyZoom100();
  try {{ await ctx.page.evaluate(() => window.scrollTo(0, 0)); }} catch {{}}
  try {{ screenshot = await ctx.page.screenshot({{ encoding: 'base64', fullPage: true }}); }} catch {{}}
  return {{ ok, error, result, url, screenshot }};
}};"""

    wrapped = assemble(js_code)
    # Syntax validation is Deno-side today; Python relies on Browserless errors (masked).
    if not wrapped.strip():
        _log.info("browserless_wrap_empty")
        wrapped = assemble(original_js)
    return wrapped


def wrap_log_safe_summary(*, code_len: int, wrapped_len: int, has_creds: bool) -> None:
    """Log sizes only — never code or wrapped body."""
    _log.info(
        "browserless_wrap code_len=%s wrapped_len=%s has_creds=%s",
        code_len,
        wrapped_len,
        has_creds,
    )


def assert_no_code_in_text(text: str, *, code: str, wrapped: str) -> None:
    """Test helper: ensure neither raw code nor wrap appears in a log/error string."""
    if code and len(code) > 40 and code in text:
        raise AssertionError("code leaked into text")
    if wrapped and len(wrapped) > 40 and wrapped in text:
        raise AssertionError("wrapped code leaked into text")
    _ = mask_secrets_in_text(text)
