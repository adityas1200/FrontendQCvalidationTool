# Screen migration order — full tool off Supabase

**Status:** document only (2026-12-09).  
**Rules:** local postgres:18 for tests; nothing to RDS/AWS without approval; no commit of secrets.  
**Related:** [`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md) §1.4, [`SQL_TEMPLATES_POC.md`](./SQL_TEMPLATES_POC.md), [`PYTHON_RDS_REWRITE_PLAN.md`](./PYTHON_RDS_REWRITE_PLAN.md).  
**Note:** `docs/MIGRATION_BRIEF.md` was referenced but is **not present** in this repo; this map follows the cutover/POC rules instead.

**Cleanup (do not delete yet):** `src/lib/kpi-values.test.ts` is a duplicate of `kpi-values.ts` (implementation exports only, no `describe`/`it`). Vitest reports “No test suite found”. Real KPI status tests live in `status-from-kpis-contract.test.ts`. Rename/remove in a later cleanup pass.

Admin-only tables (§1.4): `api_tokens`, `credential_profiles`, `llm_providers`, `warehouse_connectors`, `browser_runtime`, `agent_model_config`, `schedules`.  
Business tables: any authenticated user (full R/W today).

---

## Summary

| Metric | Value |
|---|---:|
| Routed screens (excl. `/auth`, redirects, 404) | **12** (1=`/` **S** … 8=`/checks` **S** … 12=`/settings` **L**) |
| Shared libs with Supabase | **10+** |
| Edge functions from FE | **11** |
| Proposed batches | **6** |
| Rough effort | **~3×S + 4×M + 4×L** (ScenarioDetail dominates) |

---

## Batches (proposed order)

| Batch | Focus | Screens / work | Size |
|---|---|---|---|
| **0** (done) | Auth cookie + SQL Templates | `/auth` (rtb), `/sql-templates` | S–M |
| **1** | Read-only overview | `/` Dashboard, `/checks` | S+S |
| **2** | Simple list + profile | `/runs`, `/runs/:id` (**VIEW + cancel/delete ACTIONS done** local), `/profile` (**done** local) | M+S |
| **3** | Tree CRUD | `/reports`, `/reports/:id` (+ delete/duplicate helpers) | L+L |
| **4** | Scenarios + scripts | `/scenarios` (**VIEW + defer/restore/RCA ACTIONS done** local; orchestrate/heal still gated), `/scenarios/:id`, ScriptAgentChat, result cards | M+L |
| **5** | Agents / Playwright / warehouse | Edge → Python workers; Settings warehouse test | L |
| **6** | Scheduler + admin | `schedules`, `/settings`, `/admin/users` (**Users done** local), ticker | L+S |

---

## Per-route inventory

### `/auth` — `src/pages/Auth.tsx` — **S**

| Call | file:line |
|---|---|
| `invokeFunction("bootstrap-admin")` | Auth.tsx:49, :80 (supabase mode) |
| `.auth.signInWithPassword` | Auth.tsx:84 (supabase mode) |
| RTB: `POST /api/v1/auth/login` | Auth.tsx via `api/auth.ts` |

**Python:** already `/api/v1/auth/*` (+ CLI create-admin; no HTTP bootstrap).

---

### `/` Dashboard — `src/pages/Dashboard.tsx` — **S** (Batch 1 — rtb implemented)

| Call | file:line |
|---|---|
| supabase: `.from("scenarios")` + latest results + matrix + runs | Dashboard.tsx (supabase branch) |
| rtb: `GET /api/v1/dashboard/summary` | `src/api/dashboard.ts` → `backend_py` dashboard service |

No `.rpc`, invoke, storage, realtime. **Plan:** [`DASHBOARD_POC_PLAN.md`](./DASHBOARD_POC_PLAN.md) (approved + implemented locally).

---

### `/reports` — `src/pages/Reports.tsx` — **L** (Batch 3a–3c — rtb reads + writes done)

| Mode | Behaviour |
|---|---|
| supabase | existing PostgREST + helpers (unchanged) |
| rtb | `GET/POST/PATCH/DELETE /api/v1/screens…` + workstreams; cascade delete/dup server-side; agents still “Not migrated yet” |

Plan: [`SCREENS_POC_PLAN.md`](./SCREENS_POC_PLAN.md).

---

### `/reports/:id` — `src/pages/ReportDetail.tsx` — **L** (Batch 3a–3c — rtb reads + writes done)

| Mode | Behaviour |
|---|---|
| supabase | existing PostgREST + helpers (unchanged) |
| rtb | screen detail + scenario/prerun/run/schedule writes; schedule writes **admin**; default SQL bind (3c); agents still disabled |

---

### `/scenarios` — `src/pages/Scenarios.tsx` — **M**

| Kind | file:line |
|---|---|
| R | :95, :102-120 | `workstreams`, `scenarios`, `scripts` + latestTestResults / matrix |
| W | :214 | `scenarios.deferred` |
| Child | ScenarioResultCard | `agent-heal`, `agent-orchestrate`, `note_memory`, `operator_notes`, `test_results` |

---

### `/scenarios/:id` — `src/pages/ScenarioDetail.tsx` — **L** (~5k LOC)

Direct `.from` (non-exhaustive): scenarios 69,4172; warehouse_connectors 73; reports 79,224,318; sql_templates 98,997,4345; test_results 135+; scripts 273+; credential_profiles 290; runs 355+; filter key map 845+; playwright_jobs 977+; versions 4232,4283; matrix 4513+.

| invoke | lines | → Python later |
|---|---|---|
| `agent-scripts` | 397,436 | `/api/v1/agents/scripts` or keep worker |
| `agent-heal-script` | 572,672 | heal worker |
| `playwright-runtime` | 623,726 | browser worker |
| `run-warehouse-sql` | 807,889 | warehouse worker |

Also ScriptAgentChat → `script-agent-chat` stream; canonicalScript / resultSync helpers.

---

### `/runs` — `src/pages/Runs.tsx` — **M**

| Call | file:line |
|---|---|
| R `workstreams`,`reports`,`scenarios`,`runs` | :26-42 |
| helpers runTestResults | :61-62 |
| D/W runs | :148, :268-275 |

---

### `/runs/:id` — `src/pages/RunDetail.tsx` — **M**

| Call | file:line |
|---|---|
| R runs/scenarios/reports | :48, :70-88, :195 |
| helpers | :56 |
| cancel/delete | :238-262 |
| RunScenarioCard | agent-heal, scenarios, test_results |

---

### `/checks` — `src/pages/Checks.tsx` — **S** (8th of 12)

| Call | file:line |
|---|---|
| `.from("test_results").select(...scenarios/reports/workstreams)` | :17-24 |

---

### `/sql-templates` — `src/pages/SqlTemplates.tsx` — **M** (Batch 0 done for rtb; 9th of 12)

| Mode | Behaviour |
|---|---|
| supabase | `.from` at :38,:51,:78,:115,:147 |
| rtb | `src/api/sqlTemplates.ts` → `/api/v1/sql-templates`, `/api/v1/reports/options` |

---

### `/profile` — `src/pages/Profile.tsx` — **S**

| `.auth.updateUser` password | :27 → `POST /api/v1/auth/change-password` |

---

### `/admin/users` — `src/pages/AdminUsers.tsx` — **S**

| `invokeFunction("admin-users"…)` | :21,:30,:38,:112,:151 → already `/api/v1/users` in Python |

---

### `/settings` — `src/pages/Settings.tsx` — **L** (12th of 12 routed screens; size confirmed **L**; all admin-only tables)

**Local RTB Settings done** (all 8 tabs; `rtbMigration.migrated: true`). Warehouse Test connection still Not migrated. Delete-preview counts all credential FKs (reports×2 + scripts×2) and warehouse screens. See [`SETTINGS_POC_PLAN.md`](./SETTINGS_POC_PLAN.md).

| Area | tables | file:line (approx) | Edge |
|---|---|---|---|
| LLM | `llm_providers` | 64,77 | — |
| Agent models | `agent_model_config` | 123-128 | — |
| Warehouse | `warehouse_connectors` | 162+ | `test-warehouse-connectivity` :294 |
| Creds | `credential_profiles` | 468+ | — |
| Browser | `browser_runtime` | 572+ | — |
| Schedules | `schedules` | 595+ | — |
| Tokens | `api_tokens` | 634+ | — |

**Python:** `/api/v1/settings/{llm-providers,agent-models,browser-runtimes,schedules}` (6a) + warehouse/creds/tokens (6b) with `require_admin`. Org reuses `/api/v1/workstreams`.

---

## Shared helpers

| Helper | Supabase | Used by |
|---|---|---|
| `deleteEntities.ts` | multi-table D | Reports, ReportDetail |
| `duplicateEntities.ts` | multi-table I | Reports, ReportDetail, ScenarioDetail |
| `latestTestResults.ts` | `test_results`, `scenario_filter_matrix` | Dashboard, Scenarios, Reports, Tests |
| `runTestResults.ts` | `test_results`, `scripts` | Runs, RunDetail |
| `canonicalScript.ts` | `scripts` | ScenarioDetail, duplicateEntities |
| `resultSync.ts` | `test_results`, `runs` | ScenarioDetail |
| `functions.ts` | auth session + invoke | many |
| `useExecutionLocks.ts` | `runs`, `scenarios`, `reports` | Reports, Scenarios |
| `platform/index.ts` | from/auth/storage | **unused by pages** |
| `headlessTraceRun.ts` | playwright-runtime | ScenarioDetail path |
| `snowflakeAuth.ts` | test-warehouse-connectivity | Settings |

**Migrate early:** AuthContext (done for rtb), `api/client`, then server-side delete/duplicate, then latestTestResults as SQL in BFF.

---

## Edge → Python mapping

| Edge function | Python destination (proposed) |
|---|---|
| `bootstrap-admin` | CLI only (done) |
| `admin-users` | `/api/v1/users` (done) |
| `agent-orchestrate` | `/api/v1/runs` + worker |
| `agent-scenarios` / `agent-scripts` / `agent-heal*` | `/api/v1/agents/...` workers |
| `playwright-runtime` | browser worker service |
| `run-warehouse-sql` / `test-warehouse-connectivity` | warehouse service |
| `script-agent-chat` | streaming agent endpoint |
| `schedule-tick` / `trigger-run` | scheduler + token auth |
| `db-smoke` | optional health |

---

## Dependencies (high level)

```text
Dashboard → scenarios/runs/results libs
Reports ↔ ReportDetail → ScenarioDetail
Scenarios → ScenarioDetail / ScenarioResultCard
Runs → RunDetail → RunScenarioCard
Settings → Reports (creds, connectors)
ScenarioDetail → almost everything
```

---

## Final checklist — remove Supabase

- [ ] All routes migrated; `VITE_AUTH_MODE=rtb` default in lower
- [ ] Zero imports of `@/integrations/supabase/*`
- [ ] Remove `VITE_SUPABASE_*`, `SUPABASE_*`, service role from deploy
- [ ] Delete or archive `supabase/` functions (or keep only as historical)
- [ ] Remove `@supabase/supabase-js` from package.json
- [ ] Remove `rtbSupabaseGuard` / `VITE_AUTH_MODE` dual path once supabase mode retired
- [ ] ALB: `/api/*` → Python; `/functions/v1` retired or renamed
- [ ] Disable Supabase pg_cron; EventBridge/in-process ticker only
- [ ] Confirm Storage unused or S3 replacement
- [ ] Prod cutover after lower soak ([`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md))
