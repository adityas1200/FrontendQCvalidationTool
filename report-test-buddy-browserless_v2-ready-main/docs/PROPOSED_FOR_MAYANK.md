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

## Implemented in Python only (2026-12-23) — configured-KPI matching, `kpi_not_found`, orphan sweep

**Status:** implemented in the Python orchestrator (RTB mode) only. Deno
(`supabase/functions/agent-orchestrate`) and the frontend are **not** changed. No data was
rewritten: existing `test_results` / `runs` rows, including old `pending` rows, stay as they
are. No migration or backfill.

**Trigger:** brand run `cbc11da1` (upper) ended `failed`. Four `reference_match` results
stayed `pending` because the configured KPI name did not match the key the script returned:
configured `"Performance Trend Grid Data"` / `"Segment Summary Graph"`, script and reference
returned `"Performance Trend"` / `"Segment Summary"`. The actual side was saved as
`{"<configured name>": null}`, the expected side kept the short key, so the row derived to
`pending`. The finalizer turns leftover `pending` into a `failed` report run, and one failed
report run marks the whole brand run `failed`.

### 1. Configured KPI name matching (single-candidate suffix rule)

Code: `backend_py/src/rtb_backend/orchestrate/warehouse_parity.py`
(`resolve_configured_kpi`, `kpi_suffix_candidate`, `project_actual_for_comparison`,
`align_reference_expected`).

- The existing lookup (alias, then exact name ignoring case, spaces and punctuation) runs
  first and is unchanged. Scenarios already configured with the short name (for example
  `"Segment Summary"`) resolve exactly as before.
- Only if that misses: remove ONE trailing `Grid Data`, `Grid`, `Graph` or `Table` from the configured
  name and accept the result only when exactly one top-level key matches. Two candidates →
  not found. No other fuzzy or prefix matching.
- `reference_match` expected side: projected onto the configured names exactly like the actual
  side (see section 4.4 below; this replaces the earlier "keep raw keys, add the configured key"
  behaviour). Both stored sides contain the configured name, so the finalizer and the Run Detail
  UI match it exactly.

**Deno difference:** Deno has no suffix rule; it uses exact/alias lookup only
(`lookupConfiguredKpiValue`) and stores the reference expected side under raw keys.

### 2. `kpi_not_found` error instead of a silent `pending`

Code: `backend_py/src/rtb_backend/jobs/orchestrate_exec.py` (`apply_kpi_not_found`,
`_build_expected_for_combo`); `warehouse_parity.map_sql_to_expected(missing_out=…)`.

Applies to `reference_match` and `warehouse_match` scenarios only. When a configured KPI cannot be
resolved on a side, the result records (key / column names only, at most 20, never values):

- actual side: `actual.error = "kpi_not_found: configured 'X'; script returned keys [...]"`
- expected side, reference: `expected.error = "kpi_not_found: configured 'X'; reference returned keys [...]"`
- expected side, warehouse: `expected.error = "kpi_not_found: configured 'X'; warehouse returned keys [...]"`
  (only when no SQL column matches and there is no scalar; a matching column with zero rows,
  or a failed SQL call, is not `kpi_not_found`)

An existing error on that side (e.g. `missing_filter_mapping`, `network_failed`, reference code
missing) is kept and not overwritten. The row status becomes `fail` and `diff.failure_category`
is set to `kpi_not_found` if no category is set.

A non-empty `actual.error` or `expected.error` already derives to `fail` in both
`backend_py/.../scenarios/result_status.py` (`_first_payload_error`) and the UI
(`src/lib/kpi-values.ts` `firstPayloadError`), so no status logic was changed.

**Change in how brand runs end:** before, a missing configured KPI left the row `pending`, the
report run ended `failed` and the brand (workstream) run ended `failed`. Now the row is `fail`,
the report run ends `completed` (recorded on the parent as `comparison_failed`), and the brand
run ends **`completed` with failed checks**. Brand runs still end `failed` for infrastructure
problems (`worker_lost`, cancelled children, children that never ran, or rows that are still
genuinely `pending`).

**Deno difference:** Deno leaves these rows without an error (the comparison stays
incomplete). Manual/solo runs in Python (`persist_manual_run`) are not changed.

### 3. Orphan-run sweep no longer picks up active brand runs

Code: `backend_py/src/rtb_backend/jobs/finalize.py` (`sweep_orphan_running_runs`,
`is_sweepable`, `TERMINAL_RUN_STATUSES`).

A brand (workstream) run owns no jobs after its report runs are created, so every worker loop
selected it as an orphan, locked it and rewrote its summary (`orphan_run_sweep count=1` logged
~2,390 times, about 1.7/s, during `cbc11da1`). Now a workstream run is swept only when it has no
active job **and** no child report run in a non-terminal status (anything other than
`completed`, `failed`, `cancelled`/`canceled` — i.e. `queued`, `pending`, `running` count as
active). Report and scenario runs are swept as before. A brand run whose report runs never got
created is still swept and closed as `failed` (`workstream_children_incomplete`).

**Deno difference:** none intended; this is Python worker code with no Deno counterpart changed.

Tests: `backend_py/tests/test_kpi_projection_and_sweep.py` (fakes only).

## 4. Implemented in Python only (2026-12-23) — per-combo result mapping in brand runs

**Status:** implemented in the Python orchestrator (`backend_py/.../jobs/orchestrate_exec.py`),
`browserless/kpis.py`, `jobs/combo_match.py`, `orchestrate/warehouse_parity.py`, and the frontend
label filter (`src/lib/kpi-values.ts`). Deno `agent-orchestrate` and the script templates are
**not** changed. No data migration; existing rows keep their stored status.

**Trigger:** brand run "Kerendia Athena Prod" (upper). Scenarios that pass when run on their
own stayed `pending` in the brand run: actual `{"Blink TRx": null}` / `{"Samples Dropped": null}`
with no error; HCP Customer "Refresh & Data Dates" with all-null actual and an expected side
holding only `next_combo_start`; other rows with combo labels such as
`"Total/Total/Total/QTD/All/Total"` stored as KPI keys in `expected.values`.

### 4.1 Hidden false passes from merged values (fixed)

The orchestrator makes one Browserless call per target with every filter combination. The
templates return each combination's KPIs directly on its row
(`results_by_id[<id>] = {combo_id, requested_filters, …, "Blink TRx": 10}`), with no `values` key.
The old `_pick_combo_kpis` did not recognise that row shape and fell back to flattening the
**whole** payload: every combination got the same merged map, and later combinations overwrote
earlier ones.

Consequence beyond the pending rows: when main and reference (or main and warehouse) happened to
agree on the *last* combination, **every combination passed**, including ones whose own values
differed. Example reproduced in the tests: main c1=10, c2=20; reference c1=20, c2=20 → old code
stored 20 vs 20 for both and passed c1. Past brand-run passes for multi-combination scenarios
using the templates should therefore not be treated as proof that each combination matched.

Now (`pick_combo_result`):
- each combination is located by exact id in `results_by_id` (or a row's own `combo_id`), then by
  normalised label in `results` / `results_by_id` (case, spacing and `/`, ` / `, ` | ` separators
  ignored); a match is accepted only when exactly one row qualifies;
- the row is read directly, minus bookkeeping keys (`combo_id`, `requested_filters`,
  `filters_applied`, `filter_verification`, `ok`, `error`, `timings`, …);
- with **more than one** combination the whole payload is never flattened: an unlocated
  combination fails with `combo_not_found_in_payload`. This includes saved scripts that ignore
  `__filterCombinations` and return one flat map — before, every combination silently received
  the same values;
- a single combination (or the `{"id": null}` placeholder for scenarios without filters) keeps
  the flat fallback, so scripts without combination support still work.

### 4.2 Combination labels no longer leak into stored values

Label detection (`looks_like_combo_label`, FE `looksLikeFilterLabelKpi`, kept identical and
parity-tested against `src/lib/combo-label-cases.json`) now also covers slash labels with any
spacing (`AA - East  / Total`, `AA - East /Total/…`, `Total/Total/…`; date-only keys such as
`12/20/2026` excluded) and pipe labels with any spacing. A dict carrying combination-row
bookkeeping is never stored as a KPI value under any key.

### 4.3 Row-level script errors are failures

A combination row with `ok: false` or an `error` (e.g. `FILTER_DRIFT`) used to be ignored because
only the top-level payload was checked. Now: main side → `actual.error`, reference side →
`expected.error`, status `fail`, `diff.failure_category = "scrape_failed"`
(`combo_not_found_in_payload` for unlocated combinations).

### 4.4 Expected side projected to configured KPI labels

For `reference_match`, `expected.values` is now built exactly like `actual.values`: only the
configured comparison labels (plus trend keys) are stored, resolved by alias / exact / suffix rule.
Reference bookkeeping (`next_combo_start`, `browser`, `timings`, …) can no longer appear as an
expected KPI. Scenarios with no configured labels keep the raw map (Deno behaviour). Raw
reference keys are not stored separately; they appear by name only in error messages.

### 4.5 `pending` → `fail` for empty configured KPIs (safety net)

The templates turn "label not found" or a dashboard that had not finished loading into `null`
without an error. For `reference_match` / `warehouse_match` with configured labels, a configured
KPI that is null or blank on either side, with no other error on that side, now records
`kpi_empty_or_not_found: configured 'X'; <script|reference|warehouse> returned keys [...]` (names
only, max 20) and the row is `fail` — never `pending`. Existing errors and failure categories
win. Effect on brand runs: these rows used to stay `pending`, the report run ended `failed` and
the brand run ended `failed`; now the rows are `fail` and the brand run ends `completed` with
failed checks. A warehouse query that returns zero rows now shows this error on the expected
side as well (Deno already failed such KPIs with `no_expected_value`, without an error text).

### Deno differences (all Python-only)

| Behaviour | Deno `agent-orchestrate` | Python (now) |
|---|---|---|
| Combination lookup | `pickComboKpis`: id key, then flatten fallback | id, then normalised label, single match only; no flatten with >1 combination |
| Template rows without `values` | flattened whole payload | row read directly |
| Row `ok:false` / `error` | ignored | `fail`, `scrape_failed` |
| Reference `expected.values` | raw reference keys | projected to configured labels |
| Configured KPI null, no error | stays pending / incomplete | `fail`, `kpi_empty_or_not_found` |
| Label filter (`looksLikeFilterLabelKpi`) | ` / ` and ` \| ` only | any spacing, 2+ slashes, combo rows |

Manual / solo runs (`persist_manual_run`) are unchanged.

### Not done yet (planned)

- Stop sending the `{"id": null}` placeholder to scripts for scenarios without filters.
- Template changes: per-KPI `__errors`, a `waitForDashboard` timeout flag, a bounded wait for a
  non-empty value. These only reach existing scenarios when their scripts are regenerated.
- Retry one combination once on `dashboard_not_ready`.

Tests: `backend_py/tests/test_combo_pick_and_projection.py` (fakes only),
`src/lib/combo-label-parity.test.ts` (vitest).
