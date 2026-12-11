from __future__ import annotations

import re
from typing import Any, Literal

from rtb_backend.script_gen.templates._json_lit import json_lit, re_sub_literal
from rtb_backend.script_gen.templates._paths import REFERENCES_DIR
from rtb_backend.script_gen.templates.filter_core import inject_filter_core
from rtb_backend.script_gen.templates.nav_parse import parse_nav_steps_from_scenario, parse_viz_title_from_scenario, scenario_text_blob


def _scenario_blob(scenario: Any) -> str:
    return scenario_text_blob(scenario)


def is_chart_scenario(scenario: Any, existing_script: Any | None = None) -> bool:
    if str((scenario or {}).get("type", "")).lower() == "trend":
        return False
    blob = _scenario_blob(scenario).lower()
    if re.search(r"\bgeography details\b", blob) and re.search(r"\bgrid\b", blob):
        return False
    if re.search(r"\bperformance\s*trends?\s*grid\b", blob) or (
        re.search(r"\bperformance\s*trend\b", blob) and re.search(r"\bgrid\b", blob)
    ):
        return False
    if re.search(r"\b(grid data|crosstab|on-page grid|all grid columns)\b", blob):
        return False
    says_kpi = re.search(r"\bkpis?\b", blob)
    explicit_chart = re.search(
        r"\b(show\s*data|chart\s*data|graph\s*data|line\s*chart|bar\s*chart)\b", blob
    )
    if says_kpi and not explicit_chart:
        return False
    if re.search(
        r"\b(show\s*data|chart\s*data|graph\s*data|line chart|bar chart|performance\s*trend|overall performance|activity\s*trend|segment\s*summary)\b",
        blob,
    ):
        return True
    if re.search(r"\b(chart|graph|plot)\b", blob) and not re.search(r"\boverview\b", blob) and not re.search(
        r"\bkpi\b", blob
    ):
        return True
    if (
        re.search(r"\bperformance\b", blob)
        and re.search(r"\b(weekly|monthly|quarterly|trend)\b", blob)
        and not re.search(r"\bactivity\b", blob)
    ):
        return True
    code = str(
        (existing_script or {}).get("playwright_code")
        or ((existing_script or {}).get("assertion_spec") or {}).get("__reference_playwright_code")
        or ""
    )
    return bool(re.search(r"openShowData|extractShowDataTable|clickChartTimeGrain", code))


def parse_chart_title(scenario: Any) -> str:
    return parse_viz_title_from_scenario(scenario, "chart")


def parse_chart_time_grain(
    scenario: Any, target: Literal["main", "reference"] = "main"
) -> str:
    blob = _scenario_blob(scenario).lower().replace("quaterly", "quarterly")

    def canon(g: str | None) -> str | None:
        v = str(g or "").lower()
        if v == "weekly":
            return "Weekly"
        if v == "quarterly":
            return "Quarterly"
        if v == "monthly":
            return "Monthly"
        return None

    toggles = [m.group(1) for m in re.finditer(r"\b(?:for\s+)?(weekly|monthly|quarterly)\s+toggle\b", blob)]
    if toggles:
        if target == "reference":
            return canon(toggles[-1]) or "Monthly"
        return canon(toggles[0]) or "Monthly"

    near_main = re.search(
        r"(?:\bprod\b|\bmain\b)[\s\S]{0,160}?\b(weekly|monthly|quarterly)\b|\b(weekly|monthly|quarterly)\b[\s\S]{0,160}?(?:\bprod\b|\bmain\b)",
        blob,
    )
    near_ref = list(
        re.finditer(
            r"(?:\bpre-?prod\b|\breference\b)[\s\S]{0,200}?\b(weekly|monthly|quarterly)\b",
            blob,
        )
    )
    if target == "reference" and near_ref:
        last = re.search(r"\b(weekly|monthly|quarterly)\b", near_ref[-1].group(0))
        return canon(last.group(1) if last else None) or "Monthly"

    if target == "reference":
        all_grains = re.findall(r"\b(weekly|monthly|quarterly)\b", blob)
        return canon(all_grains[-1] if all_grains else None) or "Monthly"

    if near_main:
        g = near_main.group(1) or near_main.group(2)
        return canon(g) or canon((re.findall(r"\b(weekly|monthly|quarterly)\b", blob) or [None])[0]) or "Monthly"
    all_grains = re.findall(r"\b(weekly|monthly|quarterly)\b", blob)
    return canon(all_grains[0] if all_grains else None) or "Monthly"


def parse_chart_nav_steps(scenario: Any) -> list[str]:
    return parse_nav_steps_from_scenario(scenario, allow_geography=False)


def _load_chart_reference() -> str:
    from rtb_backend.script_gen.templates._paths import read_packaged_text

    return read_packaged_text(REFERENCES_DIR / "browserless-chart-showdata.js")


def assemble_chart_script(opts: dict[str, Any]) -> str:
    from rtb_backend.script_gen.templates.overview import normalize_report_url

    src = inject_filter_core(_load_chart_reference())
    report_url = normalize_report_url(str(opts.get("reportUrl") or ""))
    chart_title = str(opts.get("chartTitle") or "").strip() or "Chart"
    time_grain = str(opts.get("timeGrain") or "Monthly").strip() or "Monthly"
    nav_steps = [
        s
        for s in (opts.get("navSteps") or [])
        if s and not re.match(r"^(weekly|monthly|quarterly)$", str(s), re.I)
    ]
    nav_lit = json_lit(nav_steps)
    url_lit = json_lit(report_url)
    title_lit = json_lit(chart_title)
    grain_lit = json_lit(time_grain)

    src = src.replace('const __reportUrl = "";', f"const __reportUrl = {url_lit};")
    src = re_sub_literal(
        r"const __reportUrl = process\.env\.REPORT_URL \|\| [^;]+;",
        f"const __reportUrl = {url_lit};",
        src,
    )
    src = re_sub_literal(r"const NAV_STEPS = \[[^\]]*\];", f"const NAV_STEPS = {nav_lit};", src)
    src = re_sub_literal(r"const CHART_TITLE = '[^']*';", f"const CHART_TITLE = {title_lit};", src)
    src = re_sub_literal(r'const CHART_TITLE = "[^"]*";', f"const CHART_TITLE = {title_lit};", src)
    src = re_sub_literal(
        r"const CHART_WAIT_TITLE = '[^']*';", f"const CHART_WAIT_TITLE = {title_lit};", src
    )
    src = re_sub_literal(
        r'const CHART_WAIT_TITLE = "[^"]*";', f"const CHART_WAIT_TITLE = {title_lit};", src
    )
    src = re.sub(
        r"clickChartTimeGrain\(TIME_GRAIN,\s*['\"][^'\"]*['\"]\)",
        "clickChartTimeGrain(TIME_GRAIN, CHART_TITLE)",
        src,
    )
    src = re_sub_literal(
        r"async \(grain, chartTitle = ['\"][^'\"]*['\"]\)",
        f"async (grain, chartTitle = {title_lit})",
        src,
    )
    src = re_sub_literal(
        r"String\(chartTitle \|\| ['\"][^'\"]*['\"]\)",
        f"String(chartTitle || {title_lit})",
        src,
    )
    time_grain_pat = (
        r"const TIME_GRAIN = \(typeof __timeGrain !== 'undefined' && __timeGrain\)\s*\|\|\s*"
        r"\(typeof context !== 'undefined' && context && context\.timeGrain\)\s*\|\|\s*['\"]Monthly['\"];"
    )
    replacement = f"""const TIME_GRAIN = (typeof __timeGrain !== 'undefined' && __timeGrain)
    || (typeof context !== 'undefined' && context && context.timeGrain)
    || {grain_lit};"""
    src = re_sub_literal(time_grain_pat, replacement, src)
    return src