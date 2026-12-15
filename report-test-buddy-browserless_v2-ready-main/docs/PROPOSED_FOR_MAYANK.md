# Proposed for Mayank — behaviour changes and RTB feature drops

Status: **proposals only**. Today the frontend, the Deno orchestrator and the Python
orchestrator all follow the current Deno behaviour described below. Any change must be
made in all three places together, or manual and scheduled runs will disagree.

Where the code lives:

| Path | Builds WHERE | Maps SQL → expected KPI values |
|---|---|---|
| Frontend (manual "Run SQL", both auth modes) | `src/pages/ScenarioDetail.tsx:1216-1233` (`buildWhereForCombo`) | `src/pages/ScenarioDetail.tsx:3806-3833` (`expectedForKpi`), `3403-3421` (`expectedFromSql`) |
| Deno orchestrator (Supabase mode) | `supabase/functions/agent-orchestrate/index.ts:952-973` (`buildWhere`), call 2277-2279 | `supabase/functions/agent-orchestrate/index.ts:2333-2374` |
| Python orchestrator (RTB mode) | `backend_py/src/rtb_backend/orchestrate/warehouse_parity.py` `build_where` (port of 952-973) | same file, `map_sql_to_expected` (port of 2333-2374) |

## Proposal 1 — treat "All" as "no filter" in the SQL WHERE clause

**Today:** only "Total" is skipped (Deno `index.ts:965-966`; frontend `ScenarioDetail.tsx:1222-1223`).
Every other value, including "All", becomes `<be_column> = '<value>'`.

**Problem seen (2026-12-14):** a combination with `"Territory Type": "all"` mapped to
`SALE_ORG_DESC` produced `"SALE_ORG_DESC" = 'all'`. No rows match, `sum(...)` returns
NULL, and no expected value can be saved.

**Proposal:** skip `"total"` **and** `"all"` (case-insensitive, trimmed) in all three
WHERE builders, and show "All" as "skipped in SQL" in the filter preview
(`ScenarioDetail.tsx:5484`).

**Risk:** a column whose real data contains the literal value "All" could no longer be
filtered on it. Confirm with report owners.

## Proposal 2 — use a single SQL value only when exactly one KPI is compared

**Today:** when no SQL column matches a KPI label and the query returned one value
(1 row × 1 column, `run-warehouse-sql/index.ts:260`), that value is assigned to **every**
unmatched KPI (Deno `index.ts:2368-2371`; frontend `ScenarioDetail.tsx:3825-3830`).

**Problem seen:** a template `SELECT sum(samples_dropped) AS METRIC_VALUE …` on a scenario
with 14 KPIs would give all 14 KPIs the same expected number, producing 13 wrong
comparisons.

**Proposal:** apply the single-value fallback only when the comparison list has exactly
one KPI; otherwise leave unmatched KPIs without an expected value (`no_expected_value`)
so the template author aliases the column to the KPI name (e.g. `AS SAMPLES_DROPPED`).

**Note:** the frontend uses `includes()` for loose column matching
(`ScenarioDetail.tsx:3818`) while Deno uses `startsWith()` (`index.ts:2342`). Worth
aligning at the same time.

## Features dropped in RTB mode — Approved by Mayank 2026-12-14

These have no Python equivalent and stay unavailable when `VITE_AUTH_MODE=rtb`. They still
work in Supabase mode. See also `docs/FEATURE_REMOVAL_PLAN.md`.

| Feature | Deno function | Where it is hidden in RTB | Replacement | Status |
|---|---|---|---|---|
| AI heal (heal proposal on result cards, Heal script, Auto-heal, Approve heal) | `agent-heal`, `agent-heal-script` | `RunScenarioCard.tsx:124-126`, `ScenarioResultCard.tsx:138-140`, `ScenarioDetail.tsx:849,890,1991,2015` | Regenerate, or script agent chat | **Approved by Mayank 2026-12-14** |
| AI failure analysis (LLM text on failed results) | `agent-analyze` (called from `agent-orchestrate/index.ts:2878`) | not called by the Python orchestrator; Settings agent list `AGENTS_RTB` omits it (`Settings.tsx:55`) | manual analysis edit (`PATCH /api/v1/test-results/{id}/analysis`) | **Approved by Mayank 2026-12-14** |
| First-admin screen | `bootstrap-admin` | `Auth.tsx` (`showBootstrap && !rtb`) | CLI `python -m rtb_backend create-admin` | **Approved by Mayank 2026-12-14** |
| agent-scrape | `agent-scrape` | no caller anywhere (frontend, Deno or Python) | none needed; the "scrape" row in Settings → agent models is unused config | **Approved by Mayank 2026-12-14** |

## Python/Deno parity gaps — not implemented

### Snowflake DATE/TIMESTAMP result format is unverified

**Status:** not implemented; Python uses ISO text at the connector boundary.

Deno uses two Snowflake HTTP paths in `run-warehouse-sql/index.ts`:

- OAuth: `POST /api/v2/statements` (lines 173–205);
- password session: `POST /queries/v1/query-request` (lines 207–249).

Neither request sets `resultFormat`, `DATE_OUTPUT_FORMAT`, `TIME_OUTPUT_FORMAT`,
`TIMESTAMP_*_OUTPUT_FORMAT`, or session parameters. Deno reads `rowType` only for column
names, and assigns the `data` / `rowset` array values straight into `rows` (252–260). Therefore
this repository does not prove whether Snowflake returns DATE as formatted text or epoch days,
nor whether TIMESTAMP_NTZ is formatted text or epoch seconds in the deployed session.

Python's Snowflake connector yields native `date` / `datetime`; RTB converts those to ISO text
until a recorded Deno/Snowflake payload establishes the exact format. This affects raw
`expected.row` / SQL job result display values; configured date comparison still receives text.

### Cold-login serialization is deferred to storage-state reuse

Python has a cross-task `credential_login_locks` lease, but it is intentionally not wired
without session reuse: locking every Browserless call would serialize whole same-profile suites.
When encrypted storage-state reuse lands, Python will serialize only the first cold/fresh login
per credential profile, matching Deno's `withColdLoginGuard` intent.

### Result timing persistence is absent in Python

Deno stores `actual.timing = scenarioTiming.snapshot(...)` on normal and failure result rows
(`agent-orchestrate/index.ts:1982,2154,2824`). Python has no timing collector or result timing
write, so Run Timing shows "no timing data saved" for Python-orchestrated runs.

### Result finalization/counting differs from Deno

Deno derives totals from persisted payload execution outcomes and leaves a run `running` while
there are pending rows (`agent-orchestrate/index.ts:2941–2962`). Python recounts raw
`test_results.status` values and turns pending rows with no active jobs into `failed`
(`jobs/finalize.py:45–88,335–340`). This is not changed in this round.

- all authenticated users can edit workstreams/screens/scenarios/runs (Deno parity); consider admin-only writes

## External triggers — deferred

**Status:** deferred, kept removed in RTB mode. The Settings tab is hidden
(`Settings.tsx:74,84`), the token routes return 404 (`backend_py/tests/test_feature_removed.py:37-53`),
and the RTB nginx template answers `/functions/v1/trigger-run` with 410 like every other
`/functions/v1/*` path.

**If restored**, it needs:

- a new URL: callers change `https://<project>.supabase.co/functions/v1/trigger-run`
  to `https://<upper-host>/functions/v1/trigger-run`;
- new tokens created on upper (Supabase data is not loaded into upper, so existing
  `api_tokens` rows will not be there);
- the same behaviour as Deno `supabase/functions/trigger-run/index.ts`, except that an
  unexpected error returns `500 {"error":"internal_error"}` instead of Deno's
  `{"error": String(e)}`, which leaks internal details.

## Related differences found while porting (no change proposed yet)

- The shared Python comparator `status_from_kpi_maps` (`backend_py/.../browserless/kpis.py:240`)
  skips KPIs whose expected value is null; Deno fails them (`no_expected_value`,
  `index.ts:2650-2672`). The Python orchestrator's warehouse path now applies the Deno
  rule locally; manual-run persistence still uses the skip rule.
