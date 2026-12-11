# §7 #11 `agent-orchestrate` (suite / report / scenario Run) — PLAN ONLY

**Status:** **#11a–#11d BUILT** (FE ungate done). Decisions 1–7 + O1–O8 approved.  
**Constraints:** Local only; no commit; no RDS/AWS; no secrets. **#9 Generate script stays paused.**  
**rtb/Python only.** Supabase-mode FE branches + Deno untouched.  
**Decisions locked:** `script_missing` fail row **until #9c**; then restore Deno auto-gen L1464/L1574 inline in `orchestrate_scenario` (no child-of-child; Y6 counted) — see `AGENT_SCRIPTS_PLAN.md`. runSingleCombo = Solo #10; login breaker run-scoped (11b); workstream parent+report children; SUITE_MAIN_REF_PARALLEL; 409 toast; analyze/heal **off permanently** (do not restore).  
**Allowlist after #11d:** **6**. After **#9d:** drop ScenarioDetail `agent-scripts` → **5**.  
**Baselines:** Vitest **18**; Pytest **421** (post-#12a).

---

## 0. Scope (FE buttons to ungate)

| UI | File:line (approx) | Deno today | rtb #11 |
|---|---|---|---|
| Workstream / report Run | `Reports.tsx` **L125–128**, buttons ~**L314–372** | `agent-orchestrate` `{scope_type, scope_id, concurrency}` | Ungate → Python enqueue |
| Report suite Run | `ReportDetail.tsx` **L155–162** | same, `scope_type: "report"` | Ungate |
| Schedule “Run now” | `ReportDetail.tsx` **L879–881** | `trigger_source: "schedule_manual"` | Ungate (same enqueue; #12 cron later) |
| Scenario / combo Run (Tests status) | `ScenarioResultCard.tsx` **L196–212**, buttons **L258–271**, **L298–314** | orchestrate `scope_type: "scenario"` + optional `single_combo_id` | Ungate |
| Combo re-run card | `ScenarioDetail.tsx` `runSingleCombo` **L974–1014** | **`playwright-runtime` only** — **no** `runs` row / orchestrate | See §6 Mayank — keep #10-style **or** unify onto orchestrate |

**Not in #11:** Auto-heal / Approve / Propose fix / Analyze / External trigger / Generate script (#9) / schedule-tick cron (#12).

---

## 1. Parity (Deno + FE)

Primary source: `supabase/functions/agent-orchestrate/index.ts` (~3000 lines).

### 1.1 Inputs per entry point

| Entry | Payload |
|---|---|
| Workstream | `{ scope_type: "workstream", scope_id, concurrency }` — default `trigger_source: "manual"` |
| Report | `{ scope_type: "report", scope_id, concurrency }` |
| Schedule manual | + `trigger_source: "schedule_manual"`, `schedule_id` |
| Scenario / combo (status) | `{ scope_type: "scenario", scope_id, single_combo_id?, trigger_source: "scenario_status_page", concurrency: 1 }` |
| Cron (#12 later) | `schedule-tick` → `{ scope_type, scope_id, trigger_source: "schedule", schedule_id }` |
| API (#13 removed on rtb) | `trigger-run` → `trigger_source: "api"` — **not** rebuilt on rtb |

Body fields Deno accepts (**L1003–1018**): `scope_type`, `scope_id`, `trigger_source`, `existing_run_id`, `single_report_id`, `single_combo_id`, `schedule_id`, `concurrency`, `comparator_override`.  
Mode: FE never sends suite mode; Playwright hardcodes **`headless`**.  
Combos: matrix `{ id, label, filters }`; empty matrix → one synthetic `{ id:null, filters:{} }`.

### 1.2 Order of steps per scenario (important)

Documented Deno intent (**L122–130**) — **warehouse is after scrape**, not before:

1. **Ensure script** — empty → `agent-scripts` (**L1464**; ref **L1574**).  
2. **Playwright** — full filter matrix in one Browserless call by default (`isolateCombos = false`, **L1744–1876**); optional main∥ref via `SUITE_MAIN_REF_PARALLEL`.  
3. **Per combo (pool):** if scrape failed → persist fail row; else build **expected** via **reference KPIs** or **`run-warehouse-sql`** (**L2276–2374**) → **compare** → **persist** `test_results` (**L2820–2855**).  
4. On fail → **`agent-analyze`** fire-and-forget (**L2878**) — **STRIP on Python**.  
5. Report rollup + finalize run (**L2896–2963**).

**Strip list (heal/analyze from orchestrate):**

| Call | Present in Deno orchestrate? | Python #11 |
|---|---|---|
| `agent-analyze` | **Yes** L2878 | **Omit** (feature removed) |
| `agent-heal` / `agent-heal-script` | **No** | — |
| `agent-scripts` auto-gen | **Yes** L1464 / L1574 | **#11:** `script_missing` fail row. **#9c:** restore via shared `generate_script` **inline** in `orchestrate_scenario` (no nested job; Browserless gate counted). No heal. |

### 1.3 `runs` row

- Created when **no** `existing_run_id` (**L1042–1070**): `{ scope_type, scope_id, trigger_source, status: "running", summary }`.  
- Workstream summary seeds `{ pass, fail, total, done, child_count, concurrency }`; else `{ concurrency }`.  
- Immediate response: `{ run_id, status: "running", concurrency }` (**L3105–3107**).  
- Overlap → **409** `RUN_ALREADY_ACTIVE` + `active_run_id` (**L1052–1061**).

### 1.4 `test_results` per combo

One row per combo (or synthetic). Typical success shape: `run_id`, `scenario_id`, `status`, `expected` `{ combo_id, source, filter, values, sql, … }`, `actual` `{ values, execution, filter, … }`, `diff`, `criticality` / `severity` / `rank_score`, `screenshot_url`. Scrape-fail / early-fail rows thinner (**L2146–2183**, **L1418+**).

### 1.5 Execution locks

- Deno: `findActiveRunConflict` before insert → **409**.  
- FE: `useExecutionLocks` — rtb already `GET /api/v1/execution-locks` (**3s**); disables Run buttons; Cancel when locked.  
- `invokeFunction` appends `Active run: …` to toast (`functions.ts` **L143–154**).

### 1.6 Concurrency

- Cap body / `ORCHESTRATE_CONCURRENCY` / `BROWSERLESS_CONCURRENT`, clamp **1–10**, default **3**.  
- Scenarios: `mapPool(…, concurrency)`. Combos after scrape: pool up to `min(concurrency, 8)` for SQL/compare/persist (not N Browserless by default).  
- Workstream: report pool = concurrency; each child report forced `concurrency: 1`.

### 1.7 Progress UI

- FE polls **`runs` + `test_results`** (or rtb `fetchRun` / `fetchRunResults`) every **3s** while `running` — **not** primarily `GET /api/v1/runs/{id}/progress` (endpoint exists; unused by these UIs).  
- Keep feeding `runs.summary` + growing `test_results` so existing RunDetail / ReportDetail tabs keep working. Optionally enrich `/progress` for future without changing FE.

### 1.8 Cancel

- FE: set `runs.status = cancelled` (supabase) or `POST /api/v1/runs/{id}/cancel` (rtb — already exists).  
- Deno: cooperative checks of `runs.status`; stop claiming new units; in-flight Browserless may finish; do not overwrite cancelled with completed.

### 1.9 Finalize

- Recount `test_results` → `completed` \| `failed` \| stay `running` if pending; cancel wins via `.eq("status","running")`.  
- Workstream: child report finalize + parent when `done >= child_count`.

### 1.10 Login failure mid-suite

- In-process breaker keyed by credential profile (**L1623–1650**): later same-key calls stubbed with `__rtb_login_blocked` — **no** Browserless. Suite continues other scenarios; does **not** cancel whole run on first MSTR fail.  
- JWT/auth-session expiry → leftover `auth_failure`, run `failed`.

---

## 2. Python design

### 2.1 Reuse

| Capability | Module |
|---|---|
| Warehouse expected | #8 `jobs/warehouse_sql.py` / `run_warehouse_sql` callable (**T8**) |
| Browserless | #10 `FunctionRunner`, wrap, creds, auth-session, P14 timeouts |
| Persist + screenshots | `persist_manual_run.py`, ArtifactStore, screenshot stream |
| Compare | `browserless/kpis.py`, `jobs/combo_match.py` |
| Locks UI | existing `GET /execution-locks` |
| Cancel gate | `run_gate_for_job` + extend `cancel_run` to fan-out job cancel |
| Y6 | claim gate already limits concurrent `playwright_runtime` |

### 2.2 Job model — **no parent that waits on children**

**Proposed (recommended):**

1. **`orchestrate` job** (short): under `pg_advisory_xact_lock` for scope → conflict check → **INSERT `runs`** → expand scenario/combo plan → **enqueue child jobs** (`orchestrate_scenario` and/or reuse `playwright_runtime` + follow-on `orchestrate_combo` / inline warehouse+compare) with `run_id` set → **complete orchestrate as `succeeded`** (does not wait).  
2. **Children** do work and persist their own `test_results`.  
3. **Finalizer:** after each child terminal (or a lightweight `orchestrate_finalize` job enqueued when last child completes / reaper), recount results and CAS-update `runs` if still `running`.  
4. **#12:** `schedule-tick` Python later calls the same `enqueue_orchestrate(...)` used by HTTP.

**Why not parent waits on children:** single worker deadlock (parent holds slot while children never claim).

**Alternative (justify only if Mayank prefers):** multi-worker required + parent polls — reject for local 1-worker default.

**Child shape (proposed):**

- Prefer **one child per scenario** that: ensures script → one `playwright_runtime`-equivalent Browserless call (full matrix) → per-combo warehouse/compare/persist (in-process, like Deno after scrape). Respects Y6 via `playwright_runtime` kind **or** same claim gate for a dedicated kind that counts toward Browserless.  
- Workstream: orchestrate enqueues **per-report** child orchestrate jobs (`existing_run_id` / parent run accounting) with concurrency 1 inside report — parity with Deno children.

### 2.3 Gates & safety

| Rule | Behaviour |
|---|---|
| Y6 | Children that hit Browserless use existing concurrent claim (`BROWSERLESS_CONCURRENT`) |
| P6 | No auto-retry of script/login after start |
| Login breaker | Persist per-run (or DB-backed) “cred profile blocked” so **other workers** honor it — improve on Deno in-process-only (**Mayank** if stricter) |
| Locks | Match 409 + `active_run_id`; race-safe `pg_advisory_xact_lock` on scope key before insert |
| Cancel | Extend `cancel_run`: mark run cancelled; **queued** children → `cancelled`; **running** → `progress.cancel_requested` (P7 abort); finalizer no-op if not `running` |
| Crash / P5 | Lease reaper → `failed_interrupted` / `worker_lost` on jobs; run reaper finalizes stuck `running` runs with no active jobs |
| Timeouts | Per child = P14; **no** global suite timer on orchestrate job |
| Payloads | IDs only in job JSON; no secrets/code/base64; never log SQL/rows/creds |

### 2.4 HTTP (proposed)

| Method | Path | Notes |
|---|---|---|
| `POST` | `/api/v1/orchestrate` or `/api/v1/runs` start | Body = Deno fields; returns `{ run_id, status, concurrency }`; 409 on lock |
| existing | `POST /api/v1/runs/{id}/cancel` | Fan-out job cancel |
| existing | `GET /api/v1/runs/{id}`, results, execution-locks | Progress UI unchanged |

Shared `enqueue_orchestrate(db, …)` for FE, tests, and future #12.

### 2.5 Analyze / heal

**Do not** call analyze/heal. Failed rows keep empty `analysis` unless user Save RCA / Sync strings.

### 2.6 Missing script

**#11 (current):** if no canonical script → persist fail row `error_code=script_missing`; do not call generate.  
**#9c (locked):** replace that with inline auto-gen (Deno L1464/L1574 parity) — shared generate logic inside the orchestrate child; no child-of-child jobs; Y6/Browserless gate counted. See `AGENT_SCRIPTS_PLAN.md` §2.4.

---

## 3. FE (rtb)

- Replace `if (rtb) throw NOT_MIGRATED` + `invokeFunction("agent-orchestrate")` with `enqueueOrchestrate` / `apiFetch` in: `Reports.tsx`, `ReportDetail.tsx` (suite + schedule Run now), `ScenarioResultCard.tsx`.  
- Same toasts: `Run: {shortId} is in progress`; busy/409 message parity (`Active run: …`).  
- Poll: keep today’s RunDetail / locks / runs-report queries (E8).  
- Allowlist: drop `agent-orchestrate` entries when rtb paths no longer invoke (Reports ×?, ReportDetail, ScenarioResultCard) → expect allowlist **9 → ~6** (exact recount at 11d).  
- Static scan: supabase-region only for remaining Deno branches.  
- `runSingleCombo`: see §6 — default **keep Deno behaviour** (direct #10 run, no suite row) unless Mayank chooses unify.

---

## 4. Sub-batches

| Batch | Scope |
|---|---|
| **#11a** | `enqueue_orchestrate` + advisory lock + 409 + `runs` insert + expand plan + enqueue children stubs; HTTP + unit tests; **no FE** |
| **#11b** | Child execution: script check → Browserless (#10) → warehouse (#8) → compare → persist (10c); login breaker; Y6; no analyze |
| **#11c** | Finalize / cancel fan-out / reaper (P5); workstream parent accounting; cancel mid-suite tests |
| **#11d** | FE ungate Run buttons (+ schedule Run now); allowlist/static scan; vitest wiring; **manual checklist** |

---

## 5. Tests

**Pytest (fakes only):**

- Golden expand: workstream → N reports; report → scenarios; scenario ± `single_combo_id`  
- Lock busy → 409 + `active_run_id`; race two enqueues → one wins  
- Cancel mid-suite → queued cancelled; running sees `run_cancelled` / cancel_requested; run stays cancelled  
- Worker crash / lease expiry → run finalized (not stuck `running`)  
- Login fail → later same-profile children skip Browserless  
- Multi-combo persist shapes; screenshot keys local/S3  
- Job payload / logs: no secrets, code, base64, raw SQL rows  
- No `analyze`/`heal` job kinds enqueued  
- Finalizer recount → `completed`/`failed`

**Vitest baseline:** **18** failed. **Pytest baseline:** **421**.

---

## 6. Proposed for Mayank

1. ~~**Missing script**~~ — **locked:** `script_missing` until #9c; then inline auto-gen (see AGENT_SCRIPTS_PLAN).  
2. **`runSingleCombo`:** keep as Solo `#10` (locked for #11).  
3. **Login breaker persistence:** DB/run-scoped (multi-worker) vs Deno in-process-only.  
4. **Workstream model:** one parent `runs` + child report jobs (Deno) vs flatten all scenarios under one run.  
5. **Main∥reference parallel** (`SUITE_MAIN_REF_PARALLEL`): port env flag or always sequential.  
6. **409 UX:** keep toast-only vs optional FE dialog with `active_run_id`.  
7. ~~**Restore analyze later?**~~ — **locked no:** analyze/heal/propose-fix stay removed; do not restore.

---

## 7. STOP

**PLAN ONLY — awaiting approval to build (suggest start #11a).**  
#9 remains paused. No implementation until signed off.
