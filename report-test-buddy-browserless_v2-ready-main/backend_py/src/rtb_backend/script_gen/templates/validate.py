from __future__ import annotations

import re

from rtb_backend.script_gen.templates.filter_core import has_filter_core


def validate_assembled_script(code: str) -> dict[str, object]:
    if not code or len(code) < 500:
        return {"ok": False, "reason": "too_short"}
    if not re.search(r"export\s+default\s+async\s*\(\s*\{\s*page", code):
        return {"ok": False, "reason": "missing_export"}
    if "waitForLoadingToFinish" not in code:
        return {"ok": False, "reason": "missing_wait_loading"}
    if "waitForDashboard" not in code:
        return {"ok": False, "reason": "missing_wait_dashboard"}
    if not re.search(r"GEO_ORDER\s*=\s*\[\s*['\"]Team['\"]", code) and "applyFiltersInOrder" not in code:
        return {"ok": False, "reason": "missing_geo_filters"}
    if "selectByLabel" in code and not has_filter_core(code):
        return {"ok": False, "reason": "missing_filter_core"}
    depth = 0
    for ch in code:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if depth < 0:
            return {"ok": False, "reason": "unbalanced_braces"}
    if depth != 0:
        return {"ok": False, "reason": "unbalanced_braces"}
    return {"ok": True}