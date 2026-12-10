# Tests execution status + Runs — VIEW POC plan (plan only)

**Status:** approved + implemented (VIEW) 2026-12-09. Local `:55432` only.  
**Rules:** local postgres:18 `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS; no commit; no secrets.  
**Related:** [`SCREEN_MIGRATION_ORDER.md`](./SCREEN_MIGRATION_ORDER.md) Batch 2 (Runs) + Batch 4 list slice, [`SCREENS_POC_PLAN.md`](./SCREENS_POC_PLAN.md), [`DASHBOARD_POC_PLAN.md`](./DASHBOARD_POC_PLAN.md), [`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md) §1.4.

Default `VITE_AUTH_MODE=supabase` stays unchanged. RTB keeps supabase mode paths intact.

---

## 1. Routes confirmed

| UI label (`rtbMigration.ts`) | Path | Page | In this VIEW plan? |
|---|---|---|---|
| **Tests execution status** | `/scenarios` (+ `/tests` → redirect) | `src/pages/Scenarios.tsx` + `ScenarioResultCard.tsx` | **Yes** |
| **Runs** | `/runs` | `src/pages/Runs.tsx` | **Yes** |
| **Runs** (detail) | `/runs/:id` | `src/pages/RunDetail.tsx` + `RunScenarioCard.tsx` | **Yes** |
| (linked editor) | `/scenarios/:id` | `ScenarioDetail.tsx` | **No** — Batch 4 editor; note dependency only |

Today under `VITE_AUTH_MODE=rtb` these nav items are `migrated: false` (placeholder). VIEW migration flips list+detail reads; all ACTION buttons stay disabled + tooltip.

---

## 2. Every Supabase call / invoke — VIEW vs ACTION

### 2.1 `/scenarios` — `Scenarios.tsx`

| file:line | Call | Kind |
|---|---|---|
| :95 | `workstreams.select("id, name")` | **VIEW** |
| :102–107 | `scenarios.select(...reports/workstreams).eq(deferred).limit(2000)` | **VIEW** |
| :108–111 | `fetchLatestRunResultsByScenarioIds` → `test_results` (paged) | **VIEW** |
| :115 | `fetchFilterMatrixByScenarioIds` → `scenario_filter_matrix` | **VIEW** |
| :117–121 | `scripts.select(...).in(scenario_id).limit(5000)` | **VIEW** |
| :214 | `scenarios.update({ deferred: false })` (Restore) | **ACTION** |

### 2.2 `ScenarioResultCard.tsx` (only from Scenarios)

| file:line | Call | Kind | Deno / notes |
|---|---|---|---|
| :79 | `fetchCanonicalScript` → `scripts` read | **VIEW** | |
| :122 | `invokeFunction("agent-heal", { test_result_id })` | **ACTION** | **`agent-heal`** |
| :132 | `scenarios.update({ deferred: true })` | **ACTION** | |
| :133–139 | `note_memory.insert` | **ACTION** | |
| :146 | `test_results.update({ analysis })` | **ACTION** | Save RCA |
| :147–152 | `operator_notes.insert` | **ACTION** | |
| :163–169 | `invokeFunction("agent-orchestrate", { scope_type:"scenario", … })` | **ACTION** | **`agent-orchestrate`** (Run / Run combo) |
| :337–342 | `test_results.select` history limit 50 | **VIEW** | |

### 2.3 Helpers polled from Scenarios

| file:line | Call | Kind |
|---|---|---|
| `latestTestResults.ts` :18–24 | `test_results` paged by scenario ids | **VIEW** |
| `latestTestResults.ts` :105–107 | `scenario_filter_matrix` paged | **VIEW** |
| `useExecutionLocks.ts` :22–58 | `runs` (running) + `scenarios` + `reports` | **VIEW** (rtb already skips PostgREST) |
| `canonicalScript.ts` :139–140 | `scripts` read limit 25 | **VIEW** |

### 2.4 `/runs` — `Runs.tsx`

| file:line | Call | Kind |
|---|---|---|
| :26 | `workstreams.select` | **VIEW** |
| :31 | `reports.select` | **VIEW** |
| :36 | `scenarios.select` | **VIEW** |
| :42 | `runs.select("*").order.limit(200)` — **no scope filter today** | **VIEW** |
| :61–62 | `fetchRunTestResults` + `fetchRunAssertionSpecs` | **VIEW** |
| :148 | `runs.delete` | **ACTION** |
| :268–275 | `runs.update` cancelled | **ACTION** |

### 2.5 `/runs/:id` — `RunDetail.tsx`

| file:line | Call | Kind |
|---|---|---|
| :48 | `runs.select("*").eq(id)` | **VIEW** |
| :56 | `fetchRunTestResults([id])` | **VIEW** |
| :70–89 | `scenarios` / `reports` for pending stubs by run `scope_type`+`scope_id` | **VIEW** |
| :128 | `fetchRunAssertionSpecs` | **VIEW** |
| :195 | `reports.select` for failed report names | **VIEW** |
| :238–245 | `runs.update` cancel | **ACTION** |
| :262 | `runs.delete` | **ACTION** |

### 2.6 `RunScenarioCard.tsx` (only from RunDetail)

| file:line | Call | Kind | Deno |
|---|---|---|---|
| :82–83, :475–478 | `fetchCanonicalScript` | **VIEW** | |
| :107 | `invokeFunction("agent-heal", …)` | **ACTION** | **`agent-heal`** |
| :117 | `scenarios.update` defer | **ACTION** | |
| :124 | `test_results.update` analysis | **ACTION** | |
| :406–411 | `test_results` history limit 50 | **VIEW** | |

### 2.7 ACTION list (rtb: disabled + tooltip “Not migrated yet”)

| UI action | Deno / table write | Surfaces |
|---|---|---|
| Run / Run combo | **`agent-orchestrate`** | ScenarioResultCard |
| Propose fix / heal | **`agent-heal`** | ScenarioResultCard, RunScenarioCard |
| Cancel run | `runs` update | Runs, RunDetail |
| Delete run | `runs` delete | Runs, RunDetail |
| Defer scenario | `scenarios` (+ `note_memory` on status page) | both cards |
| Restore deferred | `scenarios` update | Scenarios |
| Save RCA | `test_results` (+ `operator_notes` on status page) | both cards |

**Not called from these VIEW surfaces today:** `playwright-runtime`, `run-warehouse-sql`, `headless-trace`, `trigger-run`, `agent-scripts`, `agent-heal-script`, `agent-analyze` (backend may fill `analysis`; FE only polls). Those remain out of scope; if any button appears, same disabled + tooltip rule.

**`/scenarios/:id` (Batch 4, out of plan):** `agent-scripts`, `agent-heal-script`, `playwright-runtime`, `run-warehouse-sql`, plus heavy PostgREST writes — do not migrate in this VIEW batch.

---

## 3. Proposed `/api/v1` VIEW endpoints

Auth: any authenticated user (`require_user`); CSRF not required on GET. Error shape `{ "error": "<code>" }`.  
SQL: parameterised `text()` + `CAST(:p AS uuid)`; **always** filter polymorphic runs with **both** `scope_type` and `scope_id` when scoping. Explicit `limit`/`offset` + **`truncated: bool`**.  
Reuse: Dashboard combo helpers (`rtb_backend.dashboard.combo` / Screens status) for per-combo latest where the status page needs combo pairs; Screens tree patterns for workstream/report joins. Prefer shared `results_combo` if already extracted — do not fork.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/tests/status` | Tests execution status list: scenarios (+ report/workstream names), deferred filter, search `q`, filters `workstream_id` / `criticality` / `status`, limit/offset, `truncated` |
| GET | `/api/v1/tests/status/{scenario_id}/combos` | Filter matrix + latest result **per combo** (reuse combo helper); overall status |
| GET | `/api/v1/tests/status/{scenario_id}/history` | Recent results meta only (default limit 50, max 200), `truncated`; **no** full actual/expected blobs by default |
| GET | `/api/v1/runs` | Run list: **require** `scope_type` + `scope_id` **or** allow unscoped with hard max + `truncated`; prefer scoped. Status filter, limit/offset |
| GET | `/api/v1/runs/{run_id}` | Run header (no secrets) |
| GET | `/api/v1/runs/{run_id}/results` | Result rows for run: status, criticality, scenario titles, ids; **omit** large `actual`/`expected`/`analysis`/`healing_proposal` unless `include=…` |
| GET | `/api/v1/runs/{run_id}/results/{result_id}` | On-demand detail: analysis, actual/expected/diff summaries, healing meta, screenshot **path only if already a non-signed app path** — never mint signed URLs |
| GET | `/api/v1/runs/{run_id}/progress` | Polling snapshot for live UI (see §5) |
| GET | `/api/v1/execution-locks` | **Required** in rtb: running scopes for Screens + Tests badges (replaces supabase `useExecutionLocks`) |

**Limits (proposed):** status list default **500** max **2000**; runs list default **100** max **200**; results per run default **500** max **2000**; history default **50** max **200**.

**Empty DB:** 200 + empty arrays. Unknown ids → 404 `{error:not_found}`.

---

## 4. Fields returned (never secrets)

**Hard exclude everywhere:** `password`, `password_hash`, `*_secret_ref`, `secret`, `api_key`, raw tokens, warehouse passwords, signed URL query strings, `screenshotb64` / base64 blobs.

| Resource | Allowed fields (representative) |
|---|---|
| Scenario (list) | `id`, `title`, `type`, `criticality`, `deferred`, `status`, `report_id`, `report_name`, `workstream_id`, `workstream_name`, `created_at` |
| Combo + latest | `combo_id`, `label`, `filters` (non-secret map), `result.id`, `result.status`, `result.created_at`, `result.criticality`, `result.severity`, `has_analysis` (bool), `has_screenshot` (bool) — not full analysis/screenshot body |
| Run (list/header) | `id`, `scope_type`, `scope_id`, `status`, `trigger_source`, `started_at`, `finished_at`, `summary` (pass/fail counts only; strip nested secrets if any) |
| Result (list) | `id`, `run_id`, `scenario_id`, `scenario_title`, `status`, `criticality`, `severity`, `healing_status`, `created_at`, flags above |
| Result (on-demand) | above + `analysis` (text), redacted `actual`/`expected`/`diff` (KPI values only; strip noise keys already known to FE), `healing_proposal` **without** forcing large patched code unless explicitly requested later, `screenshot_url` only if it is a relative/public path — **never** generate signed URLs |
| Locks / progress | `run_id`, `scope_type`, `scope_id`, `status`, counts |

Credential / warehouse tables: **not** listed on these VIEW endpoints.

---

## 5. Live progress — today vs proposed

**Today (no realtime channels):**

| Surface | Mechanism |
|---|---|
| Scenarios | `refetchInterval` **3s** while any active lock; **5s** while fail/pending awaits `analysis`; bump refetch when active-run count changes |
| Runs / RunDetail | `refetchInterval` **3s** while any/`this` run `status === "running"` |
| Locks | `useExecutionLocks` polls running `runs` every **3s** (disabled in rtb today) |

**Proposed (rtb VIEW):**  
`GET /api/v1/runs/{id}/progress` (and/or list `?running=1`) returning `{ status, finished_at, summary_counts, result_counts_by_status, updated_at }`. FE keeps the same **3s polling** while `status === "running"`; no WebSocket in this batch. Optional `GET /api/v1/execution-locks` for Screens/Tests badges.

---

## 6. Tests (local `rtb_test` on `:55432` only)

- **Auth matrix:** 401 unauthenticated; `must_change_password` → 403; user 200 on VIEW GETs; CSRF OK on GET.
- **Parity:** status buckets / combo overall fixtures aligned with current FE helpers (document list vs combo semantics if they differ).
- **Paging:** `truncated` true when total > limit; offset stable.
- **Scope filtering:** runs endpoints reject or ignore incomplete scope; with both `scope_type`+`scope_id`, only matching rows; cross-scope leakage test.
- **Empty DB:** 200 empty.
- **No-secret-fields:** response JSON must not contain forbidden keys / `supabase.co` signed patterns / `arn:secret`.
- **On-demand:** list endpoints omit analysis/actual blobs; detail endpoint returns them without secrets.
- Regression: full `backend_py` pytest + vitest vs known failure list.

---

## 7. Seed (local only)

Extend local seed script (host guard: localhost, refuse `:5433`):

- Workstream → screen → scenarios (active + deferred).
- Filter matrix + latest results pass/fail/pending.
- Runs in states: `running`, `completed`, `cancelled`, `failed` (or app-equivalent), each with `scope_type`+`scope_id` (report and scenario scopes at minimum).
- At least one result with `analysis` text and one with screenshot path placeholder (non-signed).
- Never seed real secrets into API-visible columns.

---

## 8. FE impact (after approval only)

- Mark `/scenarios`, `/runs`, `/runs/:id` migrated in `rtbMigration.ts`.
- Branch `isRtbAuth()` for VIEW fetches via `src/api/…`; keep ACTION buttons disabled + tooltip.
- Wire polling to progress/locks endpoints; do not call supabase in rtb.
- Confirm **0** `*.supabase.co` on these routes in rtb.

---

## 9. Approval gate

Reply approving this **VIEW-only** plan to implement. ACTION (orchestrate, heal, cancel, delete, defer, RCA save, Playwright, warehouse, headless-trace) stays disabled until a later batch. `/scenarios/:id` remains Batch 4.

## 10. Implemented deltas (approved VIEW batch)

1. **GET /api/v1/runs** � unscoped list allowed (newest first, default 100, max 200, `truncated`). Scoping requires **both** `scope_type` and `scope_id`; only one ? `400 invalid_input`. Cross-scope leakage covered in pytest.
2. **result_counts** � per-run pass/fail/pending/total aggregated in SQL on list/detail; result rows only on `/runs/{id}/results`.
3. **actual/expected/diff** � strip forbidden secret keys only; KPI values unchanged (parity).
4. **Screenshots** � Supabase Storage / signed URLs ? `has_screenshot: true`, `screenshot_available: false`, `screenshot_url: null`; UI shows "Screenshot not available yet". Local `/screenshot/�` paths returned as-is. Covered by pytest + UI helper.
5. **runs.summary allowlist** (`SUMMARY_ALLOWLIST` in `runs/sanitize.py`): `pass`, `fail`, `pending`, `total`, `error`, `errors`, `failed_reports`, `reports` (nested `status|error|pass|fail|pending|name`), `child_count`, `cancelled`, `cancelled_from`, `in_progress`. Free-form `error`/`errors` (and nested report `error`) are passed through `mask_secrets_in_text` (connection URIs, password=/token=/api_key=, Bearer, AKIA/ASIA, JWTs); same masking on runs/tests-status payloads via `sanitize_payload` / `sanitize_text`.
6. **Reuse** � Screens `list_runs` delegates to `runs.service.list_runs`; status/combos reuse Dashboard `combo` helpers. **GET /api/v1/execution-locks** required for Screens + Tests running badges in rtb.
7. **Parity** � status filter pass/fail/pending vs FE `overallStatusFromComboPairs` (pytest + `testsStatusParity.test.ts`).

