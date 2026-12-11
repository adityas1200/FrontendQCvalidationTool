# #9 agent-scripts (Generate script)

**Status:** **#9d BUILT** (9a–9d complete; not committed — 9c+9d commit together).  
**#9c:** validate loop + `WORKER_CONCURRENCY` / `GENERATE_SCRIPT_MAX_RUNNING` + orchestrate inline auto-gen (**L1464 / L1574**).  
**Constraints:** Local only; no commit; no RDS/AWS; no secrets in jobs/logs/tracked files.  
**Rules:** rtb path only; E8 (no new UI); deny-by-default routes; static scan must stay clean (no Supabase on rtb Generate path).  
**Baselines:** Vitest **18**; Pytest **443** before #9c.  
**Hard rule:** Auto-heal / Analyze / Propose fix are **removed** on rtb — do **not** reuse or restore any heal / analyze / heal-script code, jobs, or allowlist entries.

### Decisions G1–G8 (locked)

| ID | Decision |
|---|---|
| G1 | #9b: port all six assemblers + detectors; goldens from REAL Deno `_shared/mstr-*-template.ts`; no Deno helper at runtime |
| G2 | Validate in-job (not child jobs) via ScriptRunner/FunctionRunner + 10a wrap; each attempt in Y6 gate; no 1-worker deadlock |
| G3 | Per attempt = P14 (600/615s). `GENERATE_SCRIPT_HARD_CAP_S` default **3540** (= 240 + 5×660). Heartbeat lease. FE poll ≥ hard cap; leave page stops poll only. |
| G4 | Login fail in validate → stop loop; soft-fail persist; `error_code=login_failed`; 1 runner call |
| G5 | Job result = `{ target, generated_by, validation }` only (≤256 KiB). No code in `worker_jobs`. FE reloads `GET …/script`. No LLM prompt/raw in logs or job JSON |
| G6 | Persist atomically (FOR UPDATE + jsonb merge) so main/reference/manual Save never clobber |
| G7 | Omit `log_file` / `json_log_file`. Drop unused `sql_templates` load |
| G8 | Dedupe `generate_script:{sid}:{target}`. Rate limit 10/60s **built** — keep vs drop is Proposed for Mayank |

---

## 1. Parity — today’s FE + Deno

### 1.1 FE — `ScenarioDetail.tsx` (today)

| Control | Lines | Request | RTB today |
|---|---|---|---|
| **Generate / Regenerate (main)** | `genScript` **L544–L586**; button **L1936** `disabled={rtb \|\| …}` | `invokeFunction("agent-scripts", { scenario_id: id })` | `if (rtb) throw NOT_MIGRATED` (**L546**) |
| **Generate reference** | `genReferenceScript` **L588–L616**; button **~L2026–2032** | `{ scenario_id: id, target: "reference" }` | same gate (**L590**) |

**Labels / info toasts (main)**  
- Labels **L537–L542** (`Generate` / `Regenerate` / `… main script`).  
- Info **L547–L551**: trend → “Generating trend script…”, else “Generating script… validation will run after generate (up to 5 attempts)”.

**Success handling (main) L563–L583**  
- Editor: `setCode(data.script.playwright_code)`.  
- Cache: `qc.setQueryData(["script", id], data.script)` + invalidate.  
- Toasts from `validation`:  
  - enabled+passed → success with `attempts/max_attempts` + optional `generated_by`  
  - enabled+!passed → **error** toast but code already applied (“Script saved but validation failed…”)  
  - `skipped_reason` → success with skip reason  
  - else plain success  

**Hard fail (main) L557–L560**  
- Empty `script.playwright_code` → throw (user-visible message about generator / skill template).

**Reference L597–L615**  
- Editor: `assertion_spec.__reference_playwright_code` → `setRefCode`.  
- Same validation toast pattern; empty code is **not** hard-failed (unlike main).  
- Button also requires `scenario.description` trim (**L2026**).

**Errors**  
- `onError`: `toast.error(e?.message || "Generation failed")` / reference variant (**L585**, **L616**).  
- Masked toast rule for rtb: prefer stable codes via `ApiError` where used elsewhere; Generate today surfaces `e.message` — plan: map job `error_code` → same human strings as today (no raw stack / no secret material).

**Timing**  
- Sync edge call today (can be minutes with validate×5). No FE poll.  
- #9 → enqueue + poll `/jobs/{id}` (same pattern as #10d Run).

### 1.2 Deno — `supabase/functions/agent-scripts/index.ts` (~1543 lines)

| Step | Cite | Behaviour |
|---|---|---|
| Auth | **L174–L176** | `requireAuth`; 401 `unauthorized` |
| Body | **L179–L192** | `scenario_id` (required); `target`: `reference` \| `main`; optional `skip_validate`, `validate_max_attempts` (FE does **not** send these) |
| Load | **L196–L259** | `scenarios`+`reports(*)`; filter matrix; canonical script cred IDs + `assertion_spec`; `credential_profiles` **name/username/login_url only** (no password); `sql_templates` loaded but **unused** |
| Source URL heuristic | **L233–L259** | `warehouse_match` + description regex → main may scrape `reference_url` (`mainShouldUseReferenceSource`) |
| Templates | **L277–L514** | Order: `trend_check` → `record_count` → `geography_grid` → `kpi` → `chart_show_data` → `date_refresh` → miss → LLM. Assemblers in `_shared/mstr-*-template.ts` |
| Validate | `_shared/script-gen-validate-loop.ts` | Default **5** attempts (env / body, clamp 1–10); calls local `playwright-runtime` headless, **first combo only**; skip if trend skill / `SCRIPT_VALIDATE_ON_GENERATE=false` / no `BROWSERLESS_TOKEN`; Magentic **repair only** for non-stable (`skill:llm`), not for stable `skill:*` templates |
| LLM | **~L573–L1620**, `_shared/llm.ts` | `callAgent({ agentKey: "scripts", json: true })`; Magentic `ANTHROPIC_BASE_URL`; model `CLAUDE_MODEL` / sonnet; timeout ~240s; 3 fetch retries; expect `{ playwright_code }`; may inject auth preamble when cred profile present |
| Persist | `persistGeneratedScript` **L66–L170** | See §1.3 |
| Response 200 | **L558–L568**, **~L1611–L1620** | `{ script, target, generated_by, validation, log_file?, json_log_file?, …meta }` |
| Errors | **L188–L192**, catch **~L1621+** | 400 missing id; 500 `LLM_NO_CODE` + `message`/`raw_preview`; 500 `error: String(e)` + log paths |

**Rate limit / dedupe today:** **none** on Deno Generate (sync). Double-click can overlap; `merge_script_spec` only protects main↔reference key patches.

### 1.3 What it writes (parity target)

| Target | Writes | Versions? |
|---|---|---|
| **Main** | `scripts.playwright_code`, `debug_status: "draft"`; `assertion_spec` keys `__generated_by`, `__generated_at`, optional `__main_uses_reference_source`; trend may seed `kpis` + `kpi_tolerances`; optional `credential_profile_id` when main uses reference source | **No** version table — overwrite/merge canonical row via `merge_script_spec` RPC (**L57–L64**, **L95–L99**, **L142**) |
| **Reference** | **Only** `assertion_spec.__reference_playwright_code` / `__reference_generated_by` / `__reference_generated_at` (merge patch). Insert path: empty main `playwright_code` + draft | Does **not** overwrite main code (**L93–L94**) |
| Editor | FE sets local `code` / `refCode` from response; DB already saved | |

Failed validation still **persists** last script (soft fail + error toast) — product behaviour to keep unless Mayank says otherwise.

---

## 2. Python design (proposed)

### 2.1 API + job

| Piece | Plan |
|---|---|
| Route | `POST /api/v1/scenarios/{scenario_id}/generate-script` (permission declared; CSRF; authz) |
| Body | `{ "target": "main" \| "reference" }` only from FE (IDs in path). Optional internal/test: `skip_validate`, `validate_max_attempts` — **not** exposed in UI (E8) |
| Enqueue | `kind=generate_script`, payload **IDs only**: `scenario_id`, `target` (+ optional bool/int flags). `assert_payload_ids_only`. **No** code, prompts, passwords, screenshots |
| Dedupe | `generate_script:{scenario_id}:{target}` — return existing queued/running `job_id` (same class as other generate jobs; **not** heal) |
| Rate limit | Sliding window (`10` / `60s` per actor) → `429 rate_limited` — **new** limiter for generate-script only; do not import removed heal rate-limit modules |
| Response | `{ job_id }` immediately |
| Poll | Existing `GET /api/v1/jobs/{id}` until terminal |
| Result | `result_ref` = `{ target, generated_by, validation }` only (**G5**). FE reloads code via `GET /api/v1/scenarios/{id}/script`. No `log_file` (**G7**) |

### 2.2 Worker

1. Load scenario + report + filter matrix + canonical script + cred **metadata** (username/login_url/name) — resolve secrets only inside validate/runtime path already used by #10 (never into job payload or Magentic user blob beyond today’s username/loginUrl).  
2. **Template path** then **LLM path** — same order as Deno L277–L514.  
3. **Validate loop** — reuse #10 Browserless/playwright path (inline client or nested job); first combo; max attempts parity; trend skip; no Magentic repair for stable `skill:*`.  
4. **Persist** — SQL equivalent of `persistGeneratedScript` / `merge_script_spec` (extend `script_service`): main vs reference keys as §1.3.  
5. Mask errors; terminal `error_code` for FE toast mapping (`llm_bad_output`, `not_found`, `rate_limited`, `generate_failed`, …).  
6. Large code for validate: **ArtifactStore** (like #10 job-code), not `worker_jobs.payload`.

### 2.3 LLM

- Reuse `rtb_backend.llm.client.call_agent` + Magentic `ANTHROPIC_BASE_URL` / model env (shared LLM client — **not** heal-specific modules).  
- Pytest: **Fake LLM transport** — no network.  
- Fake Browserless for validate (existing #10 fakes).

### 2.4 Orchestrate auto-gen (#9c — Deno L1464 / L1574)

When a suite/scenario child finds **no canonical script**, **replace** today’s `script_missing` fail-row behaviour:

| Rule | Detail |
|---|---|
| Where | Inside **`orchestrate_scenario` child handler** — same process as the child job |
| What | Call the **same** `generate_script` logic used by the HTTP/worker Generate path (shared function, not a copy of heal) |
| Jobs | **No child-of-child** — do **not** enqueue a nested `generate_script` job; run generate inline in the orchestrate child |
| Browserless / Y6 | Validate (and any Browserless used by generate) **counts toward the existing Browserless claim gate** (same slots as #10 / suite children) |
| After gen | Continue the scenario child (playwright → warehouse → compare → persist) with the new script; if generate fails, persist a clear fail row (not silent) |
| Heal/analyze | **Never** call heal/analyze from this path |

---

## 3. FE (rtb only)

| Change | Detail |
|---|---|
| Ungate (#9d) | Remove `rtb` throw / `disabled={rtb}` / title `NOT_MIGRATED` on **Generate main** + **Generate reference** only |
| Call | `enqueueGenerateScript(scenarioId, { target })` → `pollJobUntilDone` (reuse #10d poll helpers: abort on leave; interval/timeout class as Run) |
| Apply result | Same as today: set editor code / refCode; setQueryData script; **same toast branches** from `validation` / `generated_by` |
| Errors | Map `error_code` → today’s strings; never toast raw stacks or secret-bearing previews (`raw_preview` stays server-side) |
| E8 | No new buttons, panels, or copy beyond enabling existing controls |
| Supabase | rtb branch must not call `invokeFunction("agent-scripts")` |
| Allowlist (#9d) | Drop `src/pages/ScenarioDetail.tsx::invokeFunction::agent-scripts` → expect allowlist **6 → 5**. Static scan + guard tests must pass |

Supabase path unchanged (still Deno invoke).

---

## 4. Tests

### Pytest
- Authz / CSRF on enqueue  
- IDOR 404 other user’s scenario  
- Dedupe same `job_id`  
- Rate limit 429  
- `llm_bad_output` / empty code → failed job, no partial secret in payload  
- Job JSON: IDs-only assert  
- Persist parity: main writes `playwright_code` + `__generated_*`; reference writes only `__reference_*` (main code untouched)  
- Template hit path with fake assemblers or fixture skill  
- Validate skip (trend / force) vs enabled loop with FakeBrowserless  
- Fake LLM only in CI  
- **#9c:** missing script → inline auto-gen (no nested job); Browserless gate counted; no `script_missing` row when gen succeeds; gen fail → explicit fail row; **no** heal/analyze kinds  

### Vitest
- Ungate Generate main + reference in rtb (disabled/title/invoke absence)  
- Poll + toast contract fixtures (pass / fail-saved / skip)  
- Allowlist length **5** and no `ScenarioDetail` `agent-scripts` entry  
- Keep baseline **18** failed; no new failures (`AI_TEST_CHANGE_ACK` only if an existing expectation must change)

**Pytest baseline after #12a:** **421** — #9 batches must only add/pass their own tests without dropping below green on that set.

---

## 5. Sub-batches (suggested)

| Batch | Scope |
|---|---|
| **#9a** | **BUILT** — `POST …/generate-script`; enqueue/dedupe/rate-limit; stub worker; `persist_generated_script` (G6); tests; **no FE ungate** |
| **#9b** | **BUILT (V1–V3 fixes)** — pure-Python G1 (`script_gen/templates/`); Deno goldens; LLM assets packaged; trend fall-through parity; no validate |
| **#9c** | **BUILT** — `WORKER_CONCURRENCY` + `GENERATE_SCRIPT_MAX_RUNNING`; validate loop (`script_gen/validate_loop.py`); orchestrate inline auto-gen; soft-fail persist |
| **#9d** | **BUILT** — `src/lib/rtbGenerateScriptFlow.ts` (enqueue → poll `/jobs/{id}` 2.5 s / 3660 s → reload `GET …/script`; returns Deno-shaped `{script, generated_by, validation}` so ScenarioDetail onSuccess toasts L563–L583 / L597–L615 run unchanged); ScenarioDetail ungated; abort on unmount; allowlist **5**; `findSupabaseReachableImports` static proof; vitest `rtbGenerateScriptFlow.rtb.test.ts` |

---

## 6. Proposed for Mayank

1. ~~Template port~~ — **G1 locked** (six assemblers + Deno goldens in #9b).  
2. ~~Validate in-job~~ — **G2 locked**.  
3. **Failed validation still overwrites draft** — keep Deno soft-fail persist?  
4. ~~Hard cap~~ — **G3 locked** (`GENERATE_SCRIPT_HARD_CAP_S` default 3540).  
5. **Username/loginUrl in Magentic prompt** — keep parity or strip further.  
6. **Reference Generate without hard-empty check** — keep FE soft behaviour?  
7. **Campaign flags** `skip_validate` / `validate_max_attempts` — API-only or never on rtb FE.  
8. ~~Session file logs~~ — **G7 locked** (omit).  
9. **Concurrent Generate vs Run lock** — dedupe enough, or also block while Run holds scenario?  
10. ~~`sql_templates` load~~ — **G7 locked** (drop).  
11. **Rate limit 10/60s (G8)** — keep for prod vs remove (built in #9a).
12. **Trend template broken today** — `assembleTrendCheckScript` throws `extractChartAfterGrain hook not found` because the chart reference is CRLF while the hook regex requires LF-only `\n` (`mstr-trend-check-template.ts` L581–584). Deno catches at `agent-scripts` L311–319 and falls through (often to `chart_show_data` / LLM). Not a fixture-input problem; Python mirrors the throw. Fix options: normalize reference to LF, or make the regex `\r?\n`-tolerant — then add ≥5 `trend_check` goldens.

13. **(#9d) Resume Generate spinner after page reload** — today (Deno, sync) a reload loses the in-flight Generate; rtb keeps that UI (E8). A second click after reload hits dedupe and polls the SAME job (no second job). Auto-resume on mount (via `GET …/jobs/latest?kind=generate_script`) would be new behaviour — proposed, not built.
14. **(#9d) Reference `LLM_NO_CODE` toast** — Deno reference path throws `data.error` (ScenarioDetail L594) so users see the raw string `LLM_NO_CODE`; rtb mirrors it exactly. Proposed: show the main-path human message instead.
15. **(#9d) Python-only `browserless_busy` / `validation_failed` placeholders** — mapped to Deno's empty `reports[]` so today's fallback text ("nav/filters/extract" / "checks failed") is shown; never surfaced verbatim (E8). Proposed: a distinct "Browserless busy — validation not run" message.
16. **(#9d) Failed-job error text** — Deno surfaced `String(e)` for 500s; rtb masks every non-`llm_bad_output` code (incl. 429 `rate_limited`, `job_poll_timeout`, `worker_lost`) to today's default toast ("Generation failed" / "Reference script generation failed").
17. **(#9d) `qc.setQueryData(["script", id], …)` key** — pre-existing quirk: the script query key is `["script", id, rtb]`, so setQueryData misses in both modes; the following `invalidateQueries(["script", id])` refetches. Left as-is (Supabase path unchanged).

**Locked:** G1–G8; #9c inline auto-gen; #9d allowlist → 5; no heal restore; vitest 18.

---

## 7. Out of scope

- Auto-heal / Analyze / Propose fix / `agent-heal` / `agent-heal-script` — **removed; do not restore**  
- ScriptAgentChat (separate batch if ever)  
- New UI (E8)  
- Supabase Deno deletion (leave for cutover)  
- RDS/AWS/commit  

---

## 8. Manual checklist (after build)

1. rtb: Generate main on KPI scenario → editor fills → toast validation pass or soft-fail → refresh still has code.  
2. Generate reference (with description) → ref editor fills; main code unchanged.  
3. Network: `/generate-script` + `/jobs/{id}` only (no `agent-scripts`, no supabase).  
4. Double-click → single job (dedupe).  
5. Fake/offline Magentic → toast mapped error; no secrets in job row.  
6. Trend scenario → skip validate reason in toast.  
7. Suite Run with empty script → auto-gen then scrape (no `script_missing`); Network shows no nested generate job id beyond the orchestrate child.  
8. After #9d: allowlist count **5**.  

---

## 9. STOP

**#9d complete — STOP.** 9c + 9d uncommitted (commit together). No commit / RDS / AWS / secrets.

### Worker concurrency (#9c)

`WORKER_CONCURRENCY` (default 4) threads per process, independent claim/heartbeat/lease. `GENERATE_SCRIPT_MAX_RUNNING` (default 1) DB-counted across workers. Y6 Browserless gate + O2/O3 still apply.
