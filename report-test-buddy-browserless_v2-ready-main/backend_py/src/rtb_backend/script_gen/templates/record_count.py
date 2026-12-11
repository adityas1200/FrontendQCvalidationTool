from __future__ import annotations

import re
from typing import Any

from rtb_backend.script_gen.templates._json_lit import json_lit
from rtb_backend.script_gen.templates._paths import REFERENCES_DIR
from rtb_backend.script_gen.templates.overview import normalize_report_url

from rtb_backend.script_gen.templates.grid import parse_grid_nav_steps, parse_sub_tabs

__all__ = ["sanitize_record_count_nav_steps", "assemble_record_count_script"]


def sanitize_record_count_nav_steps(nav_steps: list[str], sub_tabs: list[str]) -> list[str]:
    sub_keys = {str(s or "").strip().lower() for s in (sub_tabs or []) if str(s or "").strip()}
    junk_nav = re.compile(
        r"^(?:please\s+)?(?:visit|navigate|open|go|switch)(?:\s+(?:to|each|all|the|every|these|those))*$",
        re.I,
    )
    junk_phrase = re.compile(r"^(?:visit|navigate|open|go|switch)\s+(?:each|all|every|the)\b", re.I)
    out: list[str] = []
    seen: set[str] = set()
    for raw in nav_steps or []:
        s = re.sub(r"\s+", " ", str(raw or "")).strip()
        s = re.sub(r"^(?:to|on|of)\s+(?:the\s+)?", "", s, flags=re.I).strip()
        if (
            not s
            or junk_nav.match(s)
            or junk_phrase.match(s)
            or re.match(r"^(screen|page|dashboard|tab|sub[-\s]?tab)$", s, re.I)
            or s.lower() in sub_keys
        ):
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _load_record_count_reference() -> str:
    from rtb_backend.script_gen.templates._paths import read_packaged_text

    return read_packaged_text(REFERENCES_DIR / "browserless-record-count.js")


def assemble_record_count_script(opts: dict[str, Any]) -> str:
    src = _load_record_count_reference()
    report_url = normalize_report_url(str(opts.get("reportUrl") or ""))
    sub_tabs = [str(s or "").strip() for s in (opts.get("subTabs") or []) if str(s or "").strip()]
    nav_steps = sanitize_record_count_nav_steps(opts.get("navSteps") or [], sub_tabs)
    kpi_prefix = str(opts.get("kpiPrefix") or "Row Count").strip() or "Row Count"

    src = src.replace('const __reportUrl = "";', f"const __reportUrl = {json_lit(report_url)};")
    src = src.replace('const reportUrl = "";', f"const reportUrl = {json_lit(report_url)};")
    src = src.replace("const NAV_STEPS = [];", f"const NAV_STEPS = {json_lit(nav_steps)};")
    src = src.replace("const SUB_TABS = [];", f"const SUB_TABS = {json_lit(sub_tabs)};")
    src = src.replace("const KPI_PREFIX = 'Row Count';", f"const KPI_PREFIX = {json_lit(kpi_prefix)};")
    return src