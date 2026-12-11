from __future__ import annotations

import re
from typing import Any, Literal

from rtb_backend.script_gen.templates.chart import (
    assemble_chart_script,
    is_chart_scenario,
    parse_chart_nav_steps,
    parse_chart_time_grain,
    parse_chart_title,
)
from rtb_backend.script_gen.templates.date_template import (
    assemble_date_script,
    is_date_scenario,
    parse_date_labels,
    parse_date_nav_steps,
)
from rtb_backend.script_gen.templates.grid import (
    assemble_grid_script,
    is_grid_scenario,
    is_record_count_scenario,
    parse_grid_columns,
    parse_grid_nav_steps,
    parse_grid_time_grain,
    parse_grid_title,
    parse_sub_tabs,
)
from rtb_backend.script_gen.templates.overview import (
    assemble_kpi_script,
    is_kpi_scenario,
    normalize_report_url,
    parse_kpi_labels,
    parse_kpi_nav_steps,
)
from rtb_backend.script_gen.templates.record_count import (
    assemble_record_count_script,
    sanitize_record_count_nav_steps,
)
from rtb_backend.script_gen.templates.skill import skill_generated_by
from rtb_backend.script_gen.templates.trend import (
    TREND_CHECK_KPI,
    assemble_trend_check_script,
    is_trend_check_scenario,
    parse_trend_chart_title,
    parse_trend_nav_steps,
    parse_trend_time_grain,
)
from rtb_backend.script_gen.templates.validate import validate_assembled_script


def try_working_templates(
    *,
    scenario: dict[str, Any],
    existing_script: dict[str, Any] | None,
    target: str,
    report_url: str,
) -> dict[str, Any] | None:
    """Mirror Deno agent-scripts tryWorkingTemplates selection order."""
    is_ref = target == "reference"
    tgt: Literal["main", "reference"] = "reference" if is_ref else "main"
    report_url_norm = normalize_report_url(str(report_url or ""))

    if is_trend_check_scenario(scenario, existing_script):
        try:
            code = assemble_trend_check_script(
                {
                    "reportUrl": report_url_norm,
                    "chartTitle": parse_trend_chart_title(scenario),
                    "timeGrain": parse_trend_time_grain(scenario, tgt),
                    "navSteps": parse_trend_nav_steps(scenario),
                }
            )
            v = validate_assembled_script(code)
            if v.get("ok"):
                return {
                    "kind": "trend_check",
                    "generated_by": skill_generated_by("trend_check"),
                    "code": code,
                    "meta": {
                        "kpi_labels": [
                            f"{TREND_CHECK_KPI} Weekly",
                            f"{TREND_CHECK_KPI} Monthly",
                            f"{TREND_CHECK_KPI} Quarterly",
                        ]
                    },
                }
        except Exception:
            pass

    if is_record_count_scenario(scenario):
        sub_tabs = parse_sub_tabs(scenario)
        if sub_tabs:
            report_name = str((scenario.get("reports") or {}).get("name", "")).strip().lower()
            nav_steps = [
                step
                for step in sanitize_record_count_nav_steps(parse_grid_nav_steps(scenario), sub_tabs)
                if not report_name or step.strip().lower() != report_name
            ]
            code = assemble_record_count_script(
                {"reportUrl": report_url_norm, "navSteps": nav_steps, "subTabs": sub_tabs}
            )
            v = validate_assembled_script(code)
            if v.get("ok"):
                return {
                    "kind": "record_count",
                    "generated_by": skill_generated_by("record_count"),
                    "code": code,
                }

    if is_grid_scenario(scenario, existing_script):
        grid_title = parse_grid_title(scenario)
        time_grain = parse_grid_time_grain(scenario, tgt)
        spec = (existing_script or {}).get("assertion_spec") or {}
        tol_keys = [k for k in (spec.get("kpi_tolerances") or {}) if k]
        kpi_from_spec = ""
        kpis = spec.get("kpis")
        if isinstance(kpis, list):
            for k in kpis:
                label = str((k or {}).get("label") or (k or {}).get("name") or k or "").strip()
                if label:
                    kpi_from_spec = label
                    break
        from_title = re.sub(r"\s+[–—-].*$", "", str(scenario.get("title") or "")).strip()
        kpi_label = tol_keys[0] if tol_keys else kpi_from_spec or from_title or grid_title or "Grid"
        code = assemble_grid_script(
            {
                "reportUrl": report_url_norm,
                "gridTitle": grid_title,
                "navSteps": parse_grid_nav_steps(scenario),
                "expectedColumns": parse_grid_columns(scenario, existing_script, grid_title),
                "timeGrain": time_grain,
                "kpiLabel": kpi_label,
            }
        )
        v = validate_assembled_script(code)
        if v.get("ok"):
            return {
                "kind": "geography_grid",
                "generated_by": skill_generated_by("geography_grid"),
                "code": code,
            }

    if is_kpi_scenario(scenario, existing_script, is_ref):
        code = assemble_kpi_script(
            {
                "reportUrl": report_url_norm,
                "kpiLabels": parse_kpi_labels(scenario, existing_script, False),
                "navSteps": parse_kpi_nav_steps(scenario, []),
            }
        )
        v = validate_assembled_script(code)
        if v.get("ok"):
            return {"kind": "kpi", "generated_by": skill_generated_by("kpi"), "code": code}

    if is_chart_scenario(scenario, existing_script):
        try:
            code = assemble_chart_script(
                {
                    "reportUrl": report_url_norm,
                    "chartTitle": parse_chart_title(scenario),
                    "timeGrain": parse_chart_time_grain(scenario, tgt),
                    "navSteps": parse_chart_nav_steps(scenario),
                }
            )
            v = validate_assembled_script(code)
            if v.get("ok"):
                return {
                    "kind": "chart_show_data",
                    "generated_by": skill_generated_by("chart_show_data"),
                    "code": code,
                }
        except Exception:
            pass

    if is_date_scenario(scenario, existing_script):
        code = assemble_date_script(
            {
                "reportUrl": report_url_norm,
                "dateLabels": parse_date_labels(scenario, existing_script),
                "navSteps": parse_date_nav_steps(scenario, []),
            }
        )
        v = validate_assembled_script(code)
        if v.get("ok"):
            return {
                "kind": "date_refresh",
                "generated_by": skill_generated_by("date_refresh"),
                "code": code,
            }

    return None