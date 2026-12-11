"""Trend-check template — Deno ``mstr-trend-check-template.ts``.

Production Deno today throws on ``extractChartAfterGrain`` because the chart
reference is CRLF while the hook regex requires LF-only ``\\n``
(``mstr-trend-check-template.ts`` L581–584). ``agent-scripts/index.ts`` L311–319
catches and falls through to later templates / LLM.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from rtb_backend.script_gen.templates.chart import (
    assemble_chart_script,
    parse_chart_nav_steps,
    parse_chart_time_grain,
    parse_chart_title,
)
from rtb_backend.script_gen.templates.nav_parse import scenario_text_blob

TREND_CHECK_KPI = "Trend check"


def is_trend_check_scenario(scenario: Any, existing_script: Any | None = None) -> bool:
    if str((scenario or {}).get("type", "")).lower() == "trend":
        return True
    blob = scenario_text_blob(scenario).lower().replace("quaterly", "quarterly")
    if re.search(r"\b(consecutive|consequent)\b", blob) and re.search(
        r"\b(month|week|quarter|period|toggle)\b", blob
    ):
        return True
    if re.search(r"\b(missing|absent|gap)\b", blob) and re.search(
        r"\b(month|week|quarter|period)\b", blob
    ):
        return True
    code = str(
        (existing_script or {}).get("playwright_code")
        or ((existing_script or {}).get("assertion_spec") or {}).get(
            "__reference_playwright_code"
        )
        or ""
    )
    return bool(re.search(r"analyzeTrendContinuity|TREND_CHECK_KPI", code))


def parse_trend_chart_title(scenario: Any) -> str:
    return parse_chart_title(scenario)


def parse_trend_time_grain(
    scenario: Any, target: Literal["main", "reference"] = "main"
) -> str:
    return parse_chart_time_grain(scenario, target)


def parse_trend_nav_steps(scenario: Any) -> list[str]:
    return parse_chart_nav_steps(scenario)


def assemble_trend_check_script(opts: dict[str, Any]) -> str:
    """Port of Deno ``assembleTrendCheckScript`` through the failing hook check.

    With the packaged CRLF chart reference, the LF-only ``extractFn`` fails —
    same as Deno — and the caller falls through. Full continuity splice is
    unused until the Deno reference/regex bug is fixed (Mayank).
    """
    src = assemble_chart_script(opts)

    apply_hook = re.compile(
        r"const applyTimeGrain = async \(\) => \{\s*await sleep\(500\);[\s\S]*?"
        r"let r = await clickChartTimeGrain\(TIME_GRAIN, CHART_TITLE\);[\s\S]*?"
        r"r = await clickByText\(TIME_GRAIN, \{ openers: NAV_OPENERS, preferMiddle: true \}\);"
        r"[\s\S]*?r = await clickByText\(TIME_GRAIN, \{ openers: NAV_OPENERS \}\);\s*\}"
    )
    if not apply_hook.search(src):
        raise RuntimeError("trend_check assemble: applyTimeGrain hook not found")

    # Intentionally LF-only ``\n`` — Deno bug vs CRLF reference (L581–584).
    extract_fn = re.compile(
        r"  const extractChartAfterGrain = async \(row\) => \{[\s\S]*?\n  \};\n\n  if \(filterCombinations"
    )
    if not extract_fn.search(src):
        raise RuntimeError("trend_check assemble: extractChartAfterGrain hook not found")

    raise RuntimeError(
        "trend_check assemble: hooks matched; full Deno splice not required "
        "while CRLF reference keeps production on the throw path"
    )
