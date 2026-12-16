"""Canonical assertion_spec lookup — leaf module (no screens/runs service imports).

Kept separate so screens.service can load specs without importing runs.service
(which historically cycles: screens.writes → screens.service → runs.service → …).
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def assertion_specs_for_scenarios(
    db: Session, scenario_ids: list[str]
) -> dict[str, Any]:
    """Canonical assertion_spec per scenario (newest coded script wins)."""
    sids = [s for s in scenario_ids if s and not str(s).startswith("row:")]
    if not sids:
        return {}
    rows = db.execute(
        text(
            """
            SELECT DISTINCT ON (scenario_id)
                   scenario_id::text AS scenario_id,
                   assertion_spec
            FROM public.scripts
            WHERE scenario_id = ANY(CAST(:sids AS uuid[]))
            ORDER BY scenario_id,
                     (
                       playwright_code IS NOT NULL
                       AND length(btrim(playwright_code)) > 0
                     ) DESC,
                     created_at DESC NULLS LAST
            """
        ),
        {"sids": sids},
    ).mappings().all()
    out: dict[str, Any] = {}
    for r in rows:
        sid = str(r["scenario_id"] or "")
        spec = r.get("assertion_spec")
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except json.JSONDecodeError:
                spec = {}
        out[sid] = spec if isinstance(spec, dict) else {}
    return out
