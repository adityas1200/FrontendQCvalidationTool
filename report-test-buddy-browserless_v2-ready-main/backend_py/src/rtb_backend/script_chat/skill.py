"""Compact skill text — parity source: supabase/functions/_shared/script-agent-chat-skill.ts."""

SCRIPT_AGENT_CHAT_SKILL_VERSION = "2026-10-30.1"

SCRIPT_AGENT_CHAT_SKILL = f"""RTB SCRIPT AGENT CHAT SKILL v{SCRIPT_AGENT_CHAT_SKILL_VERSION}
Mission: fix THIS generated Playwright script so Save → Run headless applies expected_filter_combo chips, then extracts on-screen KPIs/row counts. Prefer getHelper + proposeScript over GEO_ORDER cosmetics or soft-skip.

## Runtime
- Entry: export default async ({{ page }}) => {{ … }}. Keep Puppeteer-compatible APIs.
- Use __creds / __filterCombinations — never hard-code filter values.
- Preserve auth/login. Return {{ navigation, results: {{ <combo>: {{ filters_applied, ok, error?, …values }} }} }}.

## Filters
Order: Team → Brand → Area → Region → Territory → Time Bucket → others.
Label present but chip wrong → FILTER_NOT_APPLIED (never soft-skip / continue / pretend ok).
Do not inject a new filter-core block; patch helpers already present. Do not drop still-used GEO_ORDER keys.

## Tools
- getHelper: full helper source from live editor script.
- lookupScript: exact snippets to copy into proposeScript.original.
- proposeScript: exact search-and-replace edits; does not save or run.
"""
