# RTB feature removal — Auto-heal / External trigger / Propose fix / Analyze

**Status:** BUILT locally (P1 display + hide Agents heal/analyze). #9 still paused.  
**Mayank confirmation** still pending for product sign-off.  
**Constraints:** Local only; no commit; no RDS/AWS; no secrets; no table/column drops / no migrations.  
**Supabase-mode FE branches + Deno functions stay UNTOUCHED** until Supabase cutover.

---

## 0. Decision summary

| Feature | RTB action | Deno / supabase-mode |
|---|---|---|
| **A) Auto-heal** (+ heal-script job #5) | Remove FE + Python route/job/tests/docs | Leave Deno `agent-heal-script` |
| **B) External trigger** (`trigger-run` + API tokens UI/API) | Hide/remove rtb Settings → External Triggers + Python `/api/v1/settings/api-tokens*` | Leave Deno `trigger-run` |
| **C) Propose fix** (#2 heal) | Remove FE buttons + Python `POST …/heal` + job `heal` | Leave Deno `agent-heal` |
| **D) Analyze** (#3) | Remove Python `analyze` job + enqueue helper; stop any rtb auto-enqueue | Leave Deno `agent-analyze` |

**Shared keep:** `pollJobUntilDone` / `getJob` (move out of `heal.ts`), LLM client, ArtifactStore, Run/SQL/Generate/Chat/Settings (minus tokens), schedules CRUD, `analysis` column for Sync/manual RCA strings.

---

## 1. Inventory (remove vs shared keep)

Legend: **REMOVE** = used only by a removed feature on the rtb/Python path. **KEEP** = shared or still required.

### A) Auto-heal

| Location | file:line (approx) | Verdict |
|---|---|---|
| FE Auto-heal button + retries | `ScenarioDetail.tsx` **L1960–L1972**, state **L226–L227**, `autoHeal` **L860+**, invokes `agent-heal-script` **L929** | **REMOVE** (rtb hide/delete UI + dead rtb paths) |
| FE Approve & save | `approveHeal` **L846+**, button **~L1985** | **REMOVE** from rtb (only serves Auto-heal proposals) |
| FE one-shot `healScript` | **~L827** (`agent-heal-script`) — unwired E8 | **REMOVE** rtb dead code / keep supabase branch until cutover |
| Allowlist | `rtbSupabaseAllowlist.ts` **L58–L62** `agent-heal-script` | **REMOVE** entry |
| Vitest | `scenarioHealApprove.rtb.test.ts` (entire); `scriptChat.rtb.test.ts` asserts Auto-heal disabled line | **REMOVE** / rewrite keep-tests |
| Python route | `scenarios/routes.py` **L296–L322** `POST …/heal-script` | **REMOVE** |
| Python job | `jobs/heal_script.py` (entire); worker dispatch **L50–L53** | **REMOVE** |
| Pytest | `tests/test_heal_script.py` — all 5 tests (list §8) | **REMOVE** |
| Docs | `WAREHOUSE_TEST_HEALSCRIPT_PLAN.md` #5; `RUNTIME_PLAN` Auto-heal rows; `MIGRATION_INVENTORY` #5 | Update |
| Deno | `supabase/functions/agent-heal-script/` | **KEEP** (supabase-mode / prod) |
| LLM agent key | `heal_script.py` `agent_key="heal"` **L154–L155** | Key unused after A+C removed → Settings Agents |

### B) External trigger (`trigger-run` + API tokens)

| Location | file:line (approx) | Verdict |
|---|---|---|
| FE Settings tab | `Settings.tsx` **L70** `External Triggers`; `ApiTab` **L966–L1084**; webhook URL → `/functions/v1/trigger-run` **L1019** | **REMOVE** tab in **rtb only** (or hide trigger) |
| FE API | `src/api/settings.ts` **~L252–L271** `list/create/deleteApiTokens` | **REMOVE** rtb callers; module may shrink |
| FE test | `src/api/settings.test.ts` asserts `/api/v1/settings/api-tokens` | Trim |
| Python routes | `settings/routes.py` **~L275+** api-tokens CRUD | **REMOVE** |
| Python service | `settings/service_6b.py` token helpers **~L657–L770**; `settings/tokens.py` hash | **REMOVE** (or quarantine) |
| Pytest | `test_settings_6b.py` `test_token_hash_matches_trigger_run_algorithm`, token parts of `test_credential_and_api_token_flow` | **REMOVE** / split keep credential tests |
| Deno | `trigger-run/index.ts` **L1–L47** — Bearer → `api_tokens` hash → `last_used_at` → `agent-orchestrate` | **KEEP** until Supabase removal |
| Docs | `MIGRATION_INVENTORY` #13 | Update |

**Note:** There is **no** Python `trigger-run` endpoint today — rtb only manages tokens that target Deno.

### C) Propose fix + D) Analyze

| Location | file:line (approx) | Verdict |
|---|---|---|
| FE Propose fix | `ScenarioResultCard.tsx` **L138–L161**, **L368–L387**; `RunScenarioCard.tsx` **L125–L148**, **L274–L304** | **REMOVE** buttons + `enqueueHeal` |
| FE `src/api/heal.ts` | `enqueueHeal` **L23–L25**; `pollJobUntilDone` **L32–L50**; `getJob` **L27–L28** | **REMOVE** `enqueueHeal` only; **KEEP/MOVE** poll+getJob → `src/api/jobs.ts` (used by Run SQL `ScenarioDetail` **L1126**, **L1234**; type import `rtbPlaywrightRunFlow.ts` **L10**) |
| Vitest | `runsActions.rtb.test.ts` **L30–L37** expects Propose fix **ungated** | **REWRITE** → assert absent / not rendered in rtb |
| Python heal route | `test_results/routes.py` **L50–L60** `POST /{id}/heal` | **REMOVE** |
| Python jobs | `jobs/heal_analyze.py` — `enqueue_heal` / `handle_heal` / `enqueue_analyze` / `handle_analyze`; worker **L42–L48** | **REMOVE** |
| LLM keys | `agent_key="heal"` **L176–L177**; `agent_key="analyze"` **L261–L262** | Unused after removal |
| Fake LLM hook | `heal_analyze._LLM_TRANSPORT` imported by `scenarios_gen.py`, `heal_script.py` | **KEEP** pattern — move override to `llm/` or `scenarios_gen` so Generate scenarios still fakes LLM |
| Pytest | `test_heal_analyze.py` (all heal/analyze tests; see §8). **`test_jobs_get_authz_matrix`** is jobs GET authz — **KEEP** by relocating to `test_jobs_*.py` | Split |
| Deno | `agent-heal`, `agent-analyze` | **KEEP** |
| Docs | `HEAL_ANALYZE_PLAN.md`; inventory #2/#3 | Update |

**Analyze callers today:** no public FE “Analyze” button; Deno orchestrate fires `agent-analyze`; Python `enqueue_analyze` is server helper for tests/future orchestrate. Removing D = delete Python analyze job now; #11 must not reintroduce without new plan.

### Shared KEEP (must stay green)

| Item | Why |
|---|---|
| Agent chat (#7) | Unrelated |
| Generate scenarios (#6) | Uses LLM transport override currently via `heal_analyze` module — **relocate**, don’t delete transport |
| Generate script (#9) | Paused; plan stands |
| Run SQL (#8) | Uses `pollJobUntilDone` from `heal.ts` — **move** |
| Test connection (#4) | Keep |
| Run scenario / reference (#10) | Keep; job poll helpers shared |
| Settings LLM / Warehouses / Creds / Browser / Org | Keep |
| Settings **Schedules** | **KEEP** — not only for removed features. CRUD for suite/report cron; ticker is Deno `schedule-tick` → orchestrate (**#11/#12**). External Triggers ≠ Schedules |
| `test_results.analysis` | **Dual-use** — Sync/Reference/warehouse strings + manual Save RCA + (historically) analyze agent. **Keep column**; see §4 display proposal |
| Job worker foundation, `unknown_job_kind` path | Extend for leftover heal/analyze/heal_script → fail clear code |

---

## 2. Removal approach (rtb/Python only)

1. **FE rtb:** Hide/remove Auto-heal, Approve & save, Propose fix, External Triggers tab; no new UI (E8). Supabase `else` branches untouched.  
2. **Move** `getJob` + `pollJobUntilDone` (+ `JobStatus`) to `src/api/jobs.ts`; update Run SQL + playwright flow imports; delete `enqueueHeal` with heal module or leave thin deprecated stub unused.  
3. **Python:** Delete/disable routes `POST …/heal`, `POST …/heal-script`, `…/api-tokens*`; remove job modules or leave stubs that only fail; strip worker `heal` / `analyze` / `heal_script` handlers.  
4. **Leftover queued jobs:** In `handle_job_skeleton`, map those kinds → `failed` + `error_code=feature_removed` (no crash).  
5. **Allowlist:** Drop `agent-heal-script` → **9** entries (from 10). Static scan must pass.  
6. **Tests/docs:** As §7–§8.  
7. **No migrations / no drops.**

---

## 3. Existing stored data — display proposal (choose; do not assume)

### Today’s display

| Surface | `analysis` | `healing_proposal` |
|---|---|---|
| **Run detail / `RunScenarioCard`** | Shows **RCA:** block when `latest.analysis` set (**~L268–L271**); Save RCA editor (**~L539–L550**) | Proposal box + patched code when fail + proposal (**~L274–L282**); Propose fix button |
| **Tests status / `ScenarioResultCard`** | `storedRunLog` → **RCA:** vs **Log:** (**~L266**, **L335–L340**); Save RCA | Same pattern (**~L368+**) |
| **Scenario Execution history** | Shows `r.analysis` or `…` if `has_analysis` (**L2485**) — includes Sync (“Updated from explicit Sync”) not only LLM RCA | N/A |
| **Latest result tab** | Comment **L2434**: stale RCA intentionally hidden | N/A |

### Proposal (need your pick)

| Option | `analysis` / RCA | `healing_proposal` |
|---|---|---|
| **P1 — Hide heal UI only (recommended)** | **Keep** read-only RCA + **Keep** Save RCA (ops notes). Stop writing via analyze job. | **Hide** proposal UI + Propose fix in rtb (data remains in DB) |
| **P2 — Read-only archive** | Keep RCA read-only; disable Save RCA too | Show proposal read-only, no Propose fix |
| **P3 — Hide both** | Hide RCA blocks in rtb (history still may show Sync analysis strings — clarify) | Hide |

**Recommendation:** **P1** — RCA/Sync notes stay useful; heal proposals are product-removed.

### Post-go-live cleanup candidates (no drop now)

| Table / column | After removal |
|---|---|
| `public.api_tokens` | Unused by rtb app (Deno trigger-run only until cutover) |
| `test_results.healing_proposal` | Write path removed; read optional |
| `test_results.healing_status` | Same |
| `test_results.analysis` | **Still used** (Sync/manual) — do **not** list as drop |
| `test_results.severity` / `rank_score` | Analyze-written; display sparse — candidate later |
| `agent_model_config` rows `heal`, `analyze` | Orphan agent keys |

---

## 4. Settings → Agent Models

Today `AGENTS` (`Settings.tsx` **L53**):  
`scrape`, `scenarios`, `scripts`, `warehouse`, `orchestrate`, **`analyze`**, **`heal`**.

| Key | After removal |
|---|---|
| `heal` | Unused (Propose fix + heal-script gone) → **Propose: hide** from rtb Agents tab |
| `analyze` | Unused → **Propose: hide** |
| `scripts` / `scenarios` / `warehouse` / `orchestrate` / `scrape` | **Keep** (Generate script/scenarios, SQL, future #11, scrape legacy) |

---

## 5. Read-only SQL (do **not** run here)

```sql
-- API tokens: recent use vs never used (local/ops confirmation only)
SELECT
  id,
  name,
  scopes,
  created_at,
  last_used_at,
  CASE
    WHEN last_used_at IS NULL THEN 'never'
    WHEN last_used_at >= now() - interval '30 days' THEN 'used_last_30d'
    WHEN last_used_at >= now() - interval '90 days' THEN 'used_31_90d'
    ELSE 'used_older_than_90d'
  END AS use_bucket
FROM public.api_tokens
ORDER BY last_used_at DESC NULLS LAST, created_at DESC;
```

If every row is `never` / old, external `trigger-run` callers are unlikely active.

---

## 6. Docs updates (this PLAN)

- **`MIGRATION_INVENTORY.md`:** Mark #2/#3/#5/#13 as **rtb-removed (pending Mayank)**; note Deno retained; pause wording on rtb heal.  
- **`RUNTIME_PLAN.md`:** Drop Auto-heal from #10/#11 FE tables; **Proposed for Mayank** — remove heal Apply/Reject card item; add this removal as **pending Mayank confirmation**; pause #9 until removal built.  
- **`AGENT_SCRIPTS_PLAN.md`:** Note blocked on this removal.  
- Heal plans: stamp superseded for rtb.

---

## 7. Report — #11, allowlist, test counts

### New #11 orchestrator scope (proposed)

**In:** Suite/report **Run** (orchestrate), schedule-tick wiring (#12), per-combo re-run card (`runSingleCombo`) if still desired.  
**Out:** Auto-heal loop, Propose fix, Analyze enqueue, External trigger (stays out / retired on rtb).  
**Answer:** Yes — **#11 ≈ Run buttons (suite/report) + locks + schedules ticker**, not heal.

### Allowlist count

| When | Count |
|---|---|
| Now (#10d) | **10** |
| After this removal | **9** (drop `ScenarioDetail` `agent-heal-script`) |

(Generate script #9 later drops `agent-scripts` → 8 when ungated.)

### Pytest — remove (by name)

**File `test_heal_script.py` (remove file):**  
`test_heal_script_unknown_404`, `test_heal_script_authz_csrf_dedupe_worker`, `test_heal_script_llm_bad_output`, `test_heal_script_payload_no_screenshot_or_creds`, `test_heal_script_rate_limit`

**File `test_heal_analyze.py`:**  
Remove: `test_heal_enqueue_unknown_404`, `test_heal_enqueue_dedupe_and_worker`, `test_heal_llm_bad_output_writes_nothing`, `test_analyze_helper_and_rank`, `test_heal_authz_unauth_401`, `test_heal_authz_csrf_403`, `test_heal_dedupe_while_running`, `test_heal_rate_limit`  
**Relocate/keep:** `test_try_parse_json_parity` (if still needed elsewhere), `test_jobs_get_authz_matrix` → jobs test module

**File `test_settings_6b.py`:**  
Remove/split: `test_token_hash_matches_trigger_run_algorithm`; token assertions inside `test_credential_and_api_token_flow` (keep credential half)

**Net:** roughly **−13 to −15** heal/token-focused tests; **+1** leftover-job `feature_removed` worker test; jobs authz retained.

### Vitest — change

| File | Change |
|---|---|
| `runsActions.rtb.test.ts` | Stop requiring Propose fix / `enqueueHeal`; assert **not** shown in rtb |
| `scenarioHealApprove.rtb.test.ts` | Remove or rewrite “absent in rtb” |
| `playwrightJobs.rtb.test.ts` / allowlist tests | Expect allowlist **9** |
| `settings.test.ts` | Drop api-tokens path asserts if routes gone |

---

## 8. Build batches (after approval)

| Batch | Scope |
|---|---|
| **R1** | Move `jobs.ts` poll helpers; FE hide Propose fix / Auto-heal / Approve; External Triggers hidden in rtb |
| **R2** | Remove Python heal/analyze/heal_script routes+handlers; leftover job fail code; relocate LLM fake hook |
| **R3** | Remove api-tokens Python+FE rtb tab; adjust settings tests |
| **R4** | Docs + allowlist 9 + vitest/pytest green |

---

## 9. STOP

**PLAN ONLY — awaiting Mayank confirmation + your pick on §3 display (P1/P2/P3) and Agents hide.**  
**#9 Generate script remains paused.** No implementation until approved.
