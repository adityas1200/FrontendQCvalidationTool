# Migration inventory (read-only)

**As of:** 2026-12-10 (post K1–K4 plan).  
**Rules:** inventory only — local `:55432`; nothing to RDS/AWS; no secrets.  
**Python:** `DATABASE_URL` only — no `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` on the BFF/worker.

---

## 1. `rtbMigration` routes

Source: `src/lib/rtbMigration.ts`.

### `RTB_NAV_ITEMS`

| `to` | Label | `migrated` |
|---|---|---|
| `/` | Dashboard | **true** |
| `/reports` | Screens | **true** |
| `/scenarios` | Tests execution status | **true** |
| `/runs` | Runs | **true** |
| `/sql-templates` | SQL templates | **true** |
| `/profile` | Profile | **true** |
| `/admin/users` | Users | **true** |
| `/settings` | Settings | **true** |

**Nav migrated: 8/8.**

### `isRtbMigratedPath` prefixes

| Path / rule | Result |
|---|---|
| Exact match of any migrated nav `to` | true |
| `/sql-templates…` | true |
| `/reports…` | true |
| `/tests` | true (redirect target treated migrated) |
| `/scenarios/…` | true (Scenario editor 7a–7c) |
| `/runs/…` | true |
| `/settings…` | true |
| `/checks` | **true** — **retired → redirect** (`ChecksRedirect`; delete `Checks.tsx` at Supabase removal) |
| other | false |

### `App.tsx` RtbRoutes (excl. `/auth`, `/tests` redirect, `*`)

| Route | Migrated UI? |
|---|---|
| `/` | yes |
| `/reports`, `/reports/:id` | yes |
| `/scenarios`, `/scenarios/:id` | yes |
| `/runs`, `/runs/:id` | yes |
| `/sql-templates` | yes |
| `/profile` | yes |
| `/admin/users` | yes |
| `/settings` | yes |
| `/checks` | **retired → redirect** (`ChecksRedirect` → `/runs/:id` or `/scenarios?status=…`; supabase mode still mounts `Checks.tsx`) |

**App routes handled: 12/12** (`/checks` retired → redirect, not migrated).

---

## 2. Supabase still reachable in `rtb` mode

Criterion: call can execute when `VITE_AUTH_MODE=rtb` without an early `if (rtb) return` / `enabled: !rtb` / disabled control that never fires.

**Enforcement:** J1 static scan (`rtbSupabaseGuard.rtb.test.ts`) — see §6 allowlist.

### Reachable in rtb — VIEW/WRITE on migrated panels

Migrated pages use `/api/v1…` branches. Remaining Deno invokes are **gated ACTIONS** (button `disabled={rtb}` or `if (rtb) throw/return` before invoke).

| Finding | Status |
|---|---|
| Screens “Cancel run” (`Reports.tsx` workstream cancel) previously wrote via `supabase.from("runs").update` in rtb | **Fixed** — rtb now calls `cancelRunApi` → `POST /api/v1/runs/{id}/cancel` |

After that fix: **no intentional rtb VIEW/WRITE still hits PostgREST** on migrated panels.

### Gated ACTIONS still present (code exists; UI blocked in rtb)

| Call | file:line (approx) | Kind | Gate |
|---|---|---|---|
| `invokeFunction("agent-scripts")` | `ScenarioDetail.tsx` ~522, ~562 | ACTION | `if (rtb) throw`; Generate disabled |
| `invokeFunction("agent-heal-script")` | `ScenarioDetail.tsx` ~738, ~839 | ACTION | auto-heal / approve paths gated |
| `invokeFunction("playwright-runtime")` | `ScenarioDetail.tsx` ~790, ~893; via `headlessTraceRun.ts` | ACTION | runMode / ref run gated |
| `invokeFunction("run-warehouse-sql")` | `ScenarioDetail.tsx` ~976, ~1065 | ACTION | Run SQL disabled |
| `script-agent-chat` (SSE/`functionEndpoint`) | `ScriptAgentChat.tsx` ~71 | ACTION | Agent chat button disabled when rtb |
| `invokeFunction("agent-orchestrate")` | `Reports.tsx` ~127; `ReportDetail.tsx` ~144, ~869; `ScenarioResultCard.tsx` ~189 | ACTION | `if (rtb) throw` / buttons disabled |
| `invokeFunction("agent-scenarios")` | `ReportDetail.tsx` ~122 | ACTION | `if (rtb) throw` |
| `invokeFunction("agent-heal")` | `ScenarioResultCard.tsx` ~132; `RunScenarioCard.tsx` ~119 | ACTION | Heal button `disabled={rtb}` |
| `invokeFunction("test-warehouse-connectivity")` | `Settings.tsx` ~419; `snowflakeAuth.ts` ~80 | ACTION | Settings test buttons disabled / `if (rtb) return` |
| `invokeFunction("bootstrap-admin")` | `Auth.tsx` ~49, ~82 | ACTION | supabase-mode Auth branch only |

### Supabase `.from` / `.rpc` / `.auth` in rtb

On migrated screens, data paths use `if (rtb) { api… } else { supabase… }`. **No intentional rtb VIEW/WRITE still hits PostgREST.**  
(Helpers such as `applyScope.ts` / `canonicalScript.ts` still contain supabase clients but ScenarioDetail rtb branches call Python APIs instead — including H1 key-map push.)

`supabase.auth` / `.rpc`: not used on rtb happy-path UI (cookie auth via BFF).

---

## 3. Deno functions (`supabase/functions/`)

| Function | Purpose (1 line) | Called from | Python equiv? | Size | External deps |
|---|---|---|---|---|---|
| `admin-users` | Admin user management over Supabase Auth/roles | Legacy FE (Users now BFF) | **yes** — `/api/v1/users*` | S (~127) | — |
| `agent-analyze` | Rank/analyze failures with note memory | Internal / sparse FE | **no** | S (~31) | — |
| `agent-heal` | Propose heal for a `test_result` | Tests/Runs cards (gated) | **no** | S (~27) | — |
| `agent-heal-script` | LLM patch Playwright from error + screenshot | ScenarioDetail (gated) | **no** | S (~121) | Anthropic, MSTR |
| `agent-orchestrate` | Run suite/scenario orchestration | Reports/ReportDetail/Tests cards (gated); schedules | **no** | L (~2999) | Browserless |
| `agent-scenarios` | LLM generate scenarios for a report | ReportDetail (gated) | **no** | S (~138) | — |
| `agent-scrape` | Mock KPI scrape when browser runtime absent | Internal / legacy | **no** | S (~37) | — |
| `agent-scripts` | Generate Playwright scripts (+ validation loops) | ScenarioDetail (gated) | **no** | L (~1543) | Browserless, MSTR |
| `bootstrap-admin` | First-admin bootstrap / probe | Auth.tsx (supabase mode) | **yes*** — CLI create-admin / RTB auth | S (~84) | — |
| `db-smoke` | Token-gated DB smoke check | Ops / external token | **no** | S (~47) | — |
| `headless-trace` | Collect headless step timing/events | FE via headless helper (gated) | **no** | S (~61) | Browserless |
| `playwright-runtime` | Execute Playwright via Browserless `/function` | ScenarioDetail / headlessTraceRun (gated) | **no** | L (~929) | Browserless, MSTR |
| `run-warehouse-sql` | Run bound SQL template against warehouse | ScenarioDetail (gated) | **no** | M (~359) | Snowflake |
| `schedule-tick` | Due-schedule runner (token) | Cron / external ticker | **no** (schedules CRUD exists; ticker not) | S (~101) | — |
| `script-agent-chat` | Streaming chat to edit scripts | ScriptAgentChat (gated) | **no** | M (~299) | Anthropic |
| `test-warehouse-connectivity` | Probe warehouse connector | Settings (gated); snowflakeAuth | **no** | M (~206) | Snowflake |
| `trigger-run` | API-token scoped run trigger | External API clients | **no** (tokens CRUD exists; trigger not) | S (~42) | — |

\*bootstrap: capability exists outside Deno; not a 1:1 HTTP port of the Edge function.

`_shared/` is library code (not a deployable function).

---

## 4. Totals

| Metric | Count |
|---|---|
| Nav items migrated | **8/8** |
| App routes handled (excl. auth/`*`) | **12/12** (`/checks` **retired → redirect**) |
| Deno functions with Python/BFF equivalent | **2/17** (`admin-users`, `bootstrap-admin` capability) |
| Deno **ACTION** runtimes ported (orchestrate/heal/scripts/runtime/SQL/chat/connectivity/tick/trigger/analyze/scrape/trace) | **0/15** |

---

## 5. H1 note (key-map push) — implemented this pass

**Today (supabase):** `applyKeyMapToWorkstream` in `src/lib/applyScope.ts` **:180–232** — reads `scenario_filter_key_map` for the source report, resolves other reports in the same workstream (`reportIdsInWorkstream` :22–67), inserts missing `(report_id, fe_label)` rows and updates differing `be_column`. **Tables written:** `scenario_filter_key_map` only. **No Deno function.**

**RTB now:** `POST /api/v1/screens/{report_id}/filter-key-map/push-workstream` — same-workstream only, one transaction, audit `filter_key_map.push_workstream` with counts; unknown report → 404.

---

## 6. RTB Supabase ACTION allowlist (K1)

Source: `src/lib/rtbSupabaseAllowlist.ts` (enforced by `src/lib/rtbSupabaseGuard.rtb.test.ts`).

**Allowlist size: 5** (no `"*"` wildcards). History: 17 → 13 (#2/#4) → 10 (#10d) → 9 (feature removal) → 6 (#11d orchestrate) → **5 (#9d Generate)**.

K1 hardening: `invokeFunction` / `functionEndpoint` / `authHeaders`, `platform.*` adapters, and `invokeAdminUsers` **throw** `… is not available in rtb` when `isRtbAuth()` — so their supabase call bodies are scan-unreachable. Removed allowlist rows for `AdminUsers.tsx`, `functions.ts`, `platform/index.ts`.

| file | kind | name | reason |
|---|---|---|---|
| `src/pages/ReportDetail.tsx` | invokeFunction | agent-scenarios | if (rtb) throw + Generate disabled={rtb} |
| `src/pages/ScenarioDetail.tsx` | invokeFunction | run-warehouse-sql | Supabase invoke only on !rtb branch; rtb uses enqueueRunSql |
| `src/pages/Auth.tsx` | invokeFunction | bootstrap-admin | probe/bootstrap skipped when rtb; showBootstrap && !rtb |
| `src/components/ScriptAgentChat.tsx` | auth | auth | gated behind !isRtbAuth() in history queryFn |
| `src/components/ScriptAgentChat.tsx` | from | script_agent_conversations | gated behind !isRtbAuth() in history queryFn |

#9d: `ScenarioDetail.tsx::invokeFunction::agent-scripts` removed — both calls now sit after a closed `if (rtb) { … return await rtbGenerateScript(…) }` (supabase-region). `findSupabaseReachableImports("src/lib/rtbGenerateScriptFlow.ts")` proves the rtb flow has no direct or helper-import path to Supabase.
| `src/lib/snowflakeAuth.ts` | invokeFunction | test-warehouse-connectivity | Settings SSO path early-returns in rtb before calling |
| `src/components/ScriptAgentChat.tsx` | auth | auth | chat opener disabled={rtb} in ScenarioDetail |
| `src/components/ScriptAgentChat.tsx` | from | script_agent_conversations | chat opener disabled={rtb} in ScenarioDetail |

Leak-proof (K1): temporary `supabase.from("k1_leak_probe")` in `Reports.tsx` → failed at `Reports.tsx:44 from(k1_leak_probe)`; removed; guard green again.

### `/checks` → `workstream_id`

`Scenarios.tsx` reads `workstream_id` at **line 90**. Redirect keeps the param.

---

## 7. Deno ACTION porting order (K2)

Foundation first; Python uses **`DATABASE_URL` only** (no Supabase service role). See [`WORKER_FOUNDATION_PLAN.md`](./WORKER_FOUNDATION_PLAN.md).

| # | Item | Notes |
|---|---|---|
| **0** | **Foundation** | LLM client, credential resolution, job worker, artifacts, Browserless JS bridge, connectivity admin — plan only in `WORKER_FOUNDATION_PLAN.md` |
| **1** | `db-smoke` → **`GET /api/v1/health/db`** | Returns no row data; intended **ECS health check** |
| **2** | `agent-heal` | **rtb-removed (pending Mayank)** — Propose fix out of RTB/Python; Deno kept until Supabase cutover. See `FEATURE_REMOVAL_PLAN.md` |
| **3** | `agent-analyze` | **rtb-removed (pending Mayank)** — Analyze job out of RTB/Python; Deno kept. See `FEATURE_REMOVAL_PLAN.md` |
| **4** | `test-warehouse-connectivity` | Settings probe; DB credential resolution (not Secrets Manager yet) |
| **5** | `agent-heal-script` | **rtb-removed (pending Mayank)** — Auto-heal / heal-script out of RTB/Python; Deno kept. See `FEATURE_REMOVAL_PLAN.md` |
| **6** | `agent-scenarios` | ReportDetail (gated) |
| **7** | `script-agent-chat` | **SSE** streaming chat |
| **8** | `run-warehouse-sql` | ScenarioDetail + orchestrate callee |
| **9** | `agent-scripts` | **#9a–#9d BUILT:** [`AGENT_SCRIPTS_PLAN.md`](./AGENT_SCRIPTS_PLAN.md) — enqueue/persist; templates+LLM; validate loop + inline auto-gen (#9c); FE rtb Generate main/reference via `rtbGenerateScriptFlow` (#9d); allowlist **5**; vitest **18** |
| **10** | `playwright-runtime` **+** `headless-trace` | **Together**; JS scripts → Browserless `/function`; MSTR login inside Browserless |
| **11** | `agent-orchestrate` | **BUILT #11a–d:** [`ORCHESTRATE_PLAN.md`](./ORCHESTRATE_PLAN.md) — no heal/analyze; `script_missing` until #9c; #12 reuses enqueue |
| **12** | `schedule-tick` | **BUILT #12a:** [`SCHEDULE_TICK_PLAN.md`](./SCHEDULE_TICK_PLAN.md) — worker-embedded ticker (`SCHEDULER_ENABLED` default false); CAS `last_run_at`; `enqueue_orchestrate(trigger_source=schedule)` |
| **13** | `trigger-run` | **rtb-removed (pending Mayank)** — External Triggers + api-tokens out of RTB/Python; Deno kept. See `FEATURE_REMOVAL_PLAN.md` |

### Retire proposal — `agent-scrape`

**Propose RETIRE** (mock KPI scrape only; **no FE caller**). Marked **“needs Mayank OK”** before deleting the Deno function / gateway registration.

Already have Python capability (not ACTION ports): `admin-users`, `bootstrap-admin`.

**Guard:** FE gates stay until each row is behind `/api/v1` with CSRF + authz tests. `invokeFunction` itself throws in rtb (K1).

---

## 8. Questions for Mayank (K4)

1. **Browserless** — Where does it run for ECS (managed Browserless Cloud vs self-hosted URL on the Bayer network)? Which hostnames must be on `NO_PROXY`?
2. **Warehouses / SSO** — Which `warehouse_connectors` still use `sso` / `externalbrowser`? Confirm service-auth (password / key-pair / token) for automation on ECS.
3. **S3** — Bucket name/account for run screenshots/artifacts; retention days; IAM role for the task?
4. **Worker process** — Separate ECS service (recommended job-table worker) or same task as the API?
5. **`agent-scrape`** — OK to **retire** (mock only, no FE caller)?
6. **RTB test execution** — Confirm understanding: **rtb cannot run real tests until #10–#11 land** (runtime + orchestrate); until then ACTIONS stay gated / `invokeFunction` throws in rtb.
