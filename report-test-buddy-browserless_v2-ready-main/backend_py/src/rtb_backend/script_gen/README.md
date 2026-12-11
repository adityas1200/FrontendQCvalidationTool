# Python MSTR script-gen parity (#9b)

**Runtime is pure Python.** `assemble.try_working_templates` → `templates/orchestrate.py`.
No Node, Deno, `scripts/*.mjs`, or `supabase/` reads at runtime. The Python image
does not need Node or `supabase/functions`.

Dev-only (fixture / extract tooling — **not** imported by `rtb_backend`):
- `scripts/gen-mstr-template-fixtures.mjs` — regenerates `tests/fixtures/mstr_template_parity.json`
- `scripts/mstr-assemble-cli.mjs` — used only by that generator
- `scripts/extract-mstr-assembler-skeletons.mjs` — refreshes `templates/generated/*_skeleton.py`
- `scripts/extract-scripts-llm-prompt.mjs` — refreshes `script_gen/assets/*.txt`

## Packaged assets (under `script_gen/` only)

| Path | Role |
|------|------|
| `filter_core.js` | FILTER_CORE_JS block |
| `references/browserless-*.js` | Chart / record-count skeletons |
| `assets/*.txt` | LLM system + UI notes (agent-scripts L573–L1417) |
| `templates/generated/*_skeleton.py` | KPI / grid / date JS skeletons |
| `templates/assets/trend_continuity_helper.js.snippet` | Trend helper (unused until Deno CRLF bug fixed) |

## Detection order (Deno `agent-scripts` L277–L514)

`trend_check` → `record_count` → `geography_grid` → `kpi` → `chart_show_data` → `date_refresh` → LLM.

**Trend:** Deno `assembleTrendCheckScript` throws today (`extractChartAfterGrain` hook regex is LF-only; chart reference is CRLF). Caught at `agent-scripts` L311–319 → fall-through. Python mirrors that via `read_packaged_text` (no newline translation).
