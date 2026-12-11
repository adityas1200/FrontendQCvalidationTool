# Plan: §7 #10 `playwright-runtime` + `headless-trace`

**Status:** **10a–10d built** (RD1–RD6). Local only; no commit.  

### #10c plan (K1–K8 folded)

| K | Rule |
|---|---|
| **K1** | Reference persist parity `persistReferenceHeadlessRun` (~L3520+). Enqueue accepts optional `target_run_id` (id only). On reference success, worker updates `test_results.expected` on that run’s existing rows (`source: "reference_script"`); **no rows → update nothing, insert nothing** (U3). Combo matching via `matchCombination` port. |
| **K2** | Persist gate = FE ~L681–684: persist when runtime returned without login failure and without top-level `errorMessage`. Nested scrape/execution errors still persist with fail (`scrapeFailed`) status; job stays **succeeded**. |
| **K3** | Today’s FE `runs.insert` / `test_results.insert` set **no** `created_by` / `user_id` / `triggered_by` columns (none exist). Audit via `summary.created_by` + `worker_jobs.created_by` from enqueuing user. Visibility: any authenticated user via existing `GET /api/v1/runs` (`require_user`). |
| **K4** | One transaction: insert `runs` + all `test_results` + finalize. Upload screenshot(s) **before** the tx; tx failure → orphaned objects (24h lifecycle). No run left `running` on error paths. |
| **K5** | `GET /api/v1/test-results/{id}/screenshot` (auth; ACL via result→run/scenario; missing → 404). Never accept a raw key from the client. |
| **K6** | Backend streams image bytes (`image/png`, `Cache-Control: private, max-age≤300`). No presigned URL to browser. Missing/expired/legacy Supabase → 404 `{error:"screenshot_expired"}`; list/detail carry `screenshot_status: "screenshot_expired" \| "available"`. |
| **K7** | Code artifact on ECS: local disk not shared. Store temp code via ArtifactStore (`job-code/` prefix prod / filesystem local), delete on job end, same 24h lifecycle. |
| **K8** | Tests: K1 both cases, K2, K3, K4, K5 IDOR, K6 expired+legacy, K7 fake store round-trip+delete; matrix (oversize, no base64/secrets in DB/job JSON). Vitest known 20. |

**Local only** — no commit, no RDS/AWS, no bucket creation, no secrets.
**Order note:** Moved **before** §7 #9 `agent-scripts` because agent-scripts validation and Auto-heal reuse this runtime.  
**Rules:** local Postgres `:55432` / `rtb` + `rtb_test` only; **Mayank applies staging Alembic `0001`–`0004` manually** (agent does not); no commit; never print secrets.  
**Size:** Larger than M → split into sub-batches (see §8).

### Mayank decisions (11 Dec)

| # | Decision |
|---|---|
| 1 | Staging RDS: apply Alembic **0001–0004** — Mayank runs manually; agent does not |
| 2 | Browserless runs in Docker on AWS (**host TBD**). Host/token/OSS from settings/env only — no hardcoding. **10b: ENV only** (`BROWSERLESS_HOST` / `TOKEN` / `OSS`); Settings host later only if in `BROWSERLESS_ALLOWED_HOSTS` |
| 3 | Screenshots: **new S3 bucket** (to create), objects expire **24h**. Store **S3 keys only** in DB (never signed URLs). Run detail shows **“screenshot expired”** when object gone — implement in **#10c** |
| 4 | ALB idle timeout → **300s**; keep **15s SSE** keep-alive (script-chat). Runtime uses job **poll**, not SSE |
| 5 | Magentic: **no ECS change** — keep `ANTHROPIC_BASE_URL` as is |

### Y amendments (approved)

| Id | Decision |
|---|---|
| Y1 | Manual spike `/function` vs CDP; recommend after you run spike |
| Y2 | *(superseded by Z1/Z2)* was: profile `FOR UPDATE` + HMAC seal → now Fernet + dedicated login lease |
| Y3 | `__creds` via `json.dumps` only |
| Y4 | Never log code/wrap; mask password/username/token in Browserless errors |
| Y5 | `extractKpisFromRun` shared FE module + golden fixtures → Python parity |
| Y6 | Claim `playwright_runtime` only if running count `< BROWSERLESS_CONCURRENT` (no advisory locks) |
| Y7 | `playwright_jobs`: FE ScenarioDetail read only; Deno runtime write — prefer **replace with `worker_jobs`** for RTB (optional parity write later) |

### Z amendments (10a fix-before-spike)

| Id | Decision |
|---|---|
| Z1 | Cookie `storageState`: **Fernet** (authenticated encryption) with required env `AUTH_SESSION_KEY`; refuse to cache if missing. Memory first, then `.enc` under `backend_py/.data/auth-sessions` (gitignored). File must not contain cookie names/values in plaintext. |
| Z2 | Cold-login lock: **not** `FOR UPDATE` on `credential_profiles` (blocks Settings). Short lease on `credential_login_locks` (claim tx + `lock_timeout`); max wait → `error_code` `login_lock_timeout` (default 90s). |
| Z3 | Spike inputs: local exported scripts `backend_py/.data/spike-input/*.js` + `--login-url` / `--username` args; MSTR password via **getpass** only (never file/args/env). Outputs masked; screenshots local only. |
| Z4 | Spike run: venv `%LOCALAPPDATA%\rtb-backend-py-venv\Scripts\python.exe`; `BROWSERLESS_TOKEN` via `Read-Host`; `NO_PROXY` for localhost; `HTTPS_PROXY` if remote Browserless; `npm install playwright-core` for Node CDP spike; `backend_py/.data/` in `.gitignore`. |
| Z5 | **`playwright_jobs` → `worker_jobs` in 10d:** ScenarioDetail ~L1212–1225 “last job” panel (`useQuery` → `supabase.from("playwright_jobs")`) must read from a **Python endpoint** backed by `worker_jobs` (not Supabase `playwright_jobs`). Wire in batch **#10d** with FE ungate. |

### P amendments (10b plan — approved with P1–P12; STOP before build)

| Id | Decision |
|---|---|
| P1 | Parity first: cite FE+Deno Run scenario/reference (see plan); match today; anything new (e.g. 409 lock) → **Proposed for Mayank**, not built |
| P2 | Accept optional `code` (cap 500k); never log; store **outside** `worker_jobs.payload` (artifact id only) |
| P3 | Active dedupe → **200 same job_id+run_id**, no new run. No 409 for same-scenario busy unless P1 showed it (it does not) |
| P4 | Lock+insert+enqueue in **one tx** with `pg_advisory_xact_lock` on scenario+report; no new migration |
| P5 | Every terminal job finalizes linked `runs`; reaper on lease expiry |
| P6 | `playwright_runtime` **max_attempts=1**; lease expiry → `worker_lost`, not re-queued |
| P7 | Cancel watcher ≤5s aborts HTTP; note remote Browserless may outlive; slot frees when job terminal |
| P8 | Timeouts: script 420s < BL 480s < HTTP 510s < hard 540s (env defaults) |
| P9 | 10b host from **ENV only**; validate http/https; allowlist if Settings used later |
| P10 | progress/result ≤256 KiB; KPIs only; truncated flag |
| P11 | `ScriptRunner` seam; `FunctionRunner` now; CDP later |
| P12 | Tests for P4–P10 + secret/code/cookie absence; vitest known 20 |
| P13 | **No early `runs` at enqueue** (parity). Jobs-only cancel/dedupe/reaper. Enqueue → `{job_id}`. `POST /api/v1/jobs/{id}/cancel`. Runs+results on success in **10c** |
| P14 | Timeouts = Deno: BL `timeout` **600000** ms; HTTP = budget+15s (**615s**); job hard cap **660s**. Env-overridable. Keep 400/415/422 raw-JS retry (pre-exec only); never retry after login fail / script started |

**Canonical 10b plan:** P1–P14 approved and **implemented** (local; no commit).

---

## 1. Today (file:line)

### 1.1 Entry / gateway

| Piece | Location | Behaviour |
|---|---|---|
| Deno function | `supabase/functions/playwright-runtime/index.ts` `Deno.serve` ~L790–975 | Auth, create `playwright_jobs`, wrap script, Browserless CDP or `/function`, return JSON |
| Gateway mount | `backend/server.ts` ~L23–41, L88–100 | Routes `POST /functions/v1/playwright-runtime`; auth-session wrap before handler |
| FE invoke | `src/lib/functions.ts` ~L98–103 | `prepareReportExecution(code)` then `invokeFunction("playwright-runtime", …)`; **throws in rtb** |
| ScenarioDetail | `src/pages/ScenarioDetail.tsx` ~L649–650, L737, L1787–1795 | `if (rtb) toast NOT_MIGRATED`; `RuntimeBlock actionsDisabled={rtb}` |

### 1.2 Inputs

Typical body from FE (`ScenarioDetail` ~L671, L899–904, L946–948):

- `mode`: `headless` \| `headed`
- `scenario_id`, `code` (editor / reference), optional `script_version`, `filter_combinations`
- Reference: `target: "reference"` + code from `assertion_spec.__reference_playwright_code`
- **No password in FE body** — server resolves credentials

### 1.3 Script wrapping

| Layer | File:line | What |
|---|---|---|
| FE safety | `src/lib/functions.ts` + `report-login-safety.ts` | Login selector fixes, cookie-wipe neutralize |
| Auth-session gateway | `_shared/auth-session-gateway.ts` ~L147–163, `auth-session-wrap.ts` | Cookie `storageState` reuse; cold-login serialize per profile |
| Runtime wrap | `playwright-runtime/index.ts` `prepareWrappedScript` **L547–650** | Sanitize; inject `const __creds = …`, `const __filterCombinations = …`, `process.env.REPORT_URL` shim; outer `export default` with screenshot |
| Creds placeholders | same ~L374–375 | `YOUR_USERNAME_HERE` / `YOUR_PASSWORD_HERE` → `__creds?.username` / `password` |
| Filter-core helpers | **Not injected at runtime** | Embedded in generated scripts from `_shared/mstr-filter-core.ts` (`FILTER_CORE_JS`); runtime only supplies `__filterCombinations` |
| MSTR login | User script + `__creds`; fallback `safeNavigationScript` ~L422–476, L646–648 | Goto → form → type creds → submit |

### 1.4 Browserless call

| Item | Today |
|---|---|
| Prefer CDP | `BROWSERLESS_PREFER_CDP` default on (`index.ts` ~L653–658); `runOneShotBrowserlessCdp` via `_shared/browserless-cdp.ts` |
| CDP WS | `/?token=&launch=` → `connectOverCDP` → **new** `browser.newContext()` + `newPage` (never reuse default context) ~`browserless-cdp.ts` L49–106 |
| `/function` fallback | OSS: `/chromium/function`; cloud: `/function` (`buildBrowserlessFunctionUrl` ~L108–149) |
| Query | `token`, `timeout` (ms, default **600000**), `launch` JSON `{ args, defaultViewport }` |
| Body | `{ code, context: {} }` + `Authorization: Bearer`; retry as raw JS on 400/415/422 (~L165–195) |
| Client abort | `AbortSignal.timeout(budget + 15_000)` |
| Launch args | `CAPTURE_LAUNCH_ARGS` + `BROWSERLESS_CHROMIUM_ARGS` (1920×1080) |

Python bridge already mirrors token/query/body: `backend_py/src/rtb_backend/browserless/client.py` (mask token in logs).

### 1.5 CDP pool / concurrency

| Knob | Code | Default |
|---|---|---|
| CDP slot pool | `_shared/browserless-cdp-slots.ts` L30–40, L119–168 | size = `CDP_SLOT_POOL_SIZE` else `BROWSERLESS_CONCURRENT` (default **3**, max 10) |
| Slot wait | `CDP_SLOT_WAIT_MS` | 120000 → 503 `cdp_slot_wait_timeout` |
| Auth session disk | `backend_py/.data/auth-sessions/*.enc` (Fernet; `AUTH_SESSION_KEY`) | Not a browser pool; cookie reuse only; Deno still used `.auth-sessions/` |
| Orchestrate (out of scope for #10 FE buttons) | `ORCHESTRATE_CONCURRENCY`, `SUITE_MAIN_REF_PARALLEL` | Used by #11 |

### 1.6 Return payload (`playwright-runtime` ~L938–940)

```json
{
  "job_id": "<uuid>",
  "extracted": { "ok", "error", "result", "url", … },
  "screenshot_b64": "<base64|null>",
  "live_url": null,
  "provider": "browserless" | "browserless-cdp" | "local-chrome",
  "mode": "headless" | "headed",
  "fallback_reason": "…"
}
```

- KPIs live under `extracted.result` / nested results; FE `extractKpisFromRun` (`ScenarioDetail` ~L3209+)
- Timings: FE `__run_timing` via `headlessTraceRun.ts` / `run-timing.ts`; optional `__rtb_timing`
- Deno writes **`playwright_jobs` only** (insert ~L821–827, update ~L932–936) — **not** `runs` / `test_results`

### 1.7 Who writes `runs` / `test_results`

| Writer | When | Lines |
|---|---|---|
| **FE** `persistManualHeadlessRun` | Manual Run headless/headed success | `runs.insert` ~L3450–3458; `test_results.insert` ~L3533; finalize ~L3540 |
| **FE** `persistReferenceHeadlessRun` | Reference run | ~L961–965 / ~L3560+ |
| **Deno** `agent-orchestrate` | Suite/report (#11) | `runs` / many `test_results` inserts |
| **Deno** `playwright-runtime` | Never `runs`/`test_results` | jobs only |

**Python plan:** worker persists `runs` + `test_results` (FE stops writing Supabase); same shapes as today.

---

## 2. `headless-trace` — callback vs fold-in

### Today

| Step | File:line |
|---|---|
| Create session | `headless-trace/index.ts` L46–55 → `{ id, callback_url }` |
| Instrument script | `src/lib/headlessTrace.ts` — `__headlessStep` `fetch(callback)` per await |
| Browserless POSTs steps | `POST ?id&capability` **no auth** L23–40 |
| FE polls | `headlessTraceRun.ts` GET every 1.5s |
| Caps | 5 traces/owner, 100 global; self-hosted only (Edge → 409 L17–18) |

**Steps are NOT in the `playwright-runtime` JSON response** — live UI only via poll.

### Plan (ECS has no public callback)

**Default recommendation:** fold step events into the **runtime job result** (and/or worker progress heartbeat), not a public callback URL.

| Option | Pros | Cons |
|---|---|---|
| **A. Fold into runtime response** (preferred) | Works on ECS; no inbound URL; single poll via `worker_jobs` | No live mid-run step UI unless job heartbeat carries `progress.steps` |
| **B. Keep callback to internal ALB** | Closer to today | Needs private callback base; Browserless must reach backend; more moving parts |
| **C. Drop live steps in v1** | Smallest | UX regression vs today’s step list |

**Plan default:** **A** — instrument optionally under a flag; collect steps in-process when using CDP path (Python holds the page); for `/function` path, either skip live steps or return `steps[]` in the final JSON. FE polls `GET /api/v1/jobs/{id}` for heartbeat/`progress` instead of `headless-trace`. Gate live step UI if CDP-only.

---

## 3. Credentials

| Rule | Plan |
|---|---|
| Resolve | Server-side from `credential_profiles.password_secret_ref` → secret store / env (parity with Deno `Deno.env.get(ref) ?? ref` ~L509–511) |
| Pass | Only into Browserless **function/CDP context** as `__creds` inside wrapped JS — never in FE response |
| Never | Logged; in `worker_jobs.payload` / result; returned to FE; in URLs |
| Mask | All Browserless error/log text via existing `mask_secrets_in_text` + `mask_browserless_url` |

---

## 4. Screenshots / artifacts

Align with `WORKER_FOUNDATION_PLAN.md` §d:

| Item | Plan |
|---|---|
| Store | **#10c:** new S3 bucket (Mayank creates); local/MinIO for dev. Lifecycle **24h** expire |
| Key layout | `runs/{run_id}/scenarios/{scenario_id}/{artifact_id}.png` |
| DB | Store **S3 object key only** (never signed URLs, never bytes) |
| FE | Short-lived signed GET from `GET /api/v1/artifacts/...`; if object gone → **“screenshot expired”** |
| Caps | Reject / truncate oversize (Deno wrap ~L588–589); e.g. max decoded PNG **5 MiB** (confirm in 10c) |
| Response | Job/result carries `screenshot_key` not `screenshot_b64` |

---

## 5. Job design

| Item | Plan |
|---|---|
| Kind | `playwright_runtime` (name TBD to match worker registry) |
| Enqueue | `POST /api/v1/scenarios/{id}/run` (+ reference variant or `target=main\|reference`) |
| Dedupe | Per `(scenario_id, target, script_hash, mode)` short window — avoid double-click storms |
| Heartbeat | Worker heartbeats during long Browserless call (reuse job worker heartbeat) |
| Cancel | Client cancel → job cancelled → **abort in-flight Browserless/CDP request** (`AbortSignal`) |
| Timeout | Parity with Deno default **600s** (+15s client skew); env `BROWSERLESS_TIMEOUT_MS` |
| Concurrency | **DB-based semaphore** (or advisory lock) keyed `browserless` with limit `BROWSERLESS_CONCURRENT` — works across multiple worker processes (in-memory CDP slots alone are insufficient on multi-replica ECS) |
| Execution locks | Reuse existing scenario/report execution-lock semantics from foundation plan so orchestrate (#11) and manual run cannot stomp |
| Persist | Worker writes `runs` + `test_results` (+ artifact key); updates job result without secrets/screenshot bytes |

---

## 6. FE ungates (#10 vs #11)

| Control | #10 | Stays gated until #11 |
|---|---|---|
| **Run headless / Run headed** (main) in ScenarioDetail | **Ungate** → Python job + poll | |
| **Run reference** headless/headed | **Ungate** | |
| Per-combo re-run (result card) / `runSingleCombo` | | **#11 orchestrator** (gated in 10d; NOT_MIGRATED) |
| Auto-heal / heal-script invoke of runtime | Still gated / uses job from #5 — wire when ready | |
| Suite / report **orchestrate** | | **Gated until #11** |
| Generate script / agent-scripts | | **#9** |

---

## 7. Tests

| Layer | Plan |
|---|---|
| Pytest | `FakeBrowserlessTransport` (existing client fake) + fake CDP optional; wrap/creds injection unit tests (password never in payload/logs); job enqueue/cancel/timeout; artifact key written; IDOR 404; CSRF |
| No real Browserless in CI | fakes only |
| Manual later | Real Browserless against local `:3000` — checklist in build STOP, not CI |

---

## 8. Sub-batches (larger than M)

| Batch | Scope |
|---|---|
| **#10a** | Wrap parity (`__creds`, filters, sanitize), Browserless client call (CDP and/or `/function`), fake tests, credential masking |
| **#10b** | Enqueue/poll/cancel + Y6 claim gate + P1–P12 (ScriptRunner, timeouts, finalize runs, no auto-retry). **No FE ungate** |
| **#10c** | Persist main `runs`/`test_results` (FE gate); reference updates expected via `target_run_id` (K1); S3/local keys; stream `GET /test-results/{id}/screenshot` (K5–K6); code via ArtifactStore `job-code/` (K7) |
| **#10d** | FE ungate Run scenario / Run reference; fold headless-trace into job progress; vitest ungates; **last-job panel → Python `worker_jobs`** |

### #10d (built with RD1–RD6)

**Rules:** rtb only; Supabase unchanged; E8; local only; no commit/RDS/AWS/secrets.

| Item | Behaviour |
|---|---|
| Ungate | `POST /scenarios/{id}/run` + `pollPlaywrightJobUntilDone` (RD3: 2.5s / 700s, abort on leave) |
| No FE persist | Worker persists; rtb never calls `persistManual*` / `persistReference*` |
| Screenshots | `GET /test-results/{id}/screenshot`; expired → plain message |
| Headed | Same fallback toast as L688–689 / L962–963 |
| Trace | Coarse `progress.phase` → `HeadlessStepLog` (same look) |
| **RD1** | No Cancel button; cancel API server-side only |
| **RD2** | `GET …/jobs/latest` wired; **not rendered** |
| **RD4** | `run_id` + `test_result_ids[]` on progress |
| **RD5** | `error_code` → today’s toasts (login L781/L1119; else L782/L1120 pattern) |
| **RD6** | Allowlist 17→13→10 |

**Allowlist history (RD6):**
- **17** — `docs/MIGRATION_INVENTORY.md` §6 initial list
- **→13** — removed `#4` Settings + `snowflakeAuth` `test-warehouse-connectivity` (2) and `#2` card `agent-heal`×2 (`ScenarioResultCard`, `RunScenarioCard`)
- **→10** — `#10d` removed ScenarioDetail `playwright-runtime`, headlessTraceRun `playwright-runtime` + `headless-trace`
- **→9** — feature removal dropped ScenarioDetail `agent-heal-script` (Auto-heal UI hidden in rtb)

**#11 orchestrator:** PLAN in [`ORCHESTRATE_PLAN.md`](./ORCHESTRATE_PLAN.md) — suite/report/scenario Run (+ status-card combo); strip analyze/heal; #12 reuses enqueue. **`runSingleCombo`:** Deno is Solo `#10` (not orchestrate) — Mayank choose unify vs keep.

**Manual checklist** (browser, `VITE_AUTH_MODE=rtb`, local API + worker):

1. **Run scenario (headless)** — Running… → coarse Headless steps → KPI toast → Result KPIs + screenshot/expired. Network: `/run` + `/jobs/{id}` only.
2. **Run reference** — prior main run → expected updates; toast “Reference: extracted N KPIs”.
3. **Cancel** — server-only (`POST /jobs/{id}/cancel`); no Cancel button on solo RuntimeBlock.
4. **Headed fallback** — today’s fallback warning toast.
5. **Expired screenshot** — plain “Screenshot expired”; not a red runtime error.
6. **Supabase cut-off** — `VITE_SUPABASE_URL=http://127.0.0.1:9`; run scenario + reference; Network filter `supabase|:9/` shows **nothing**.

---

## 9. Questions for Mayank

1. ~~Confirm fold headless-trace into job progress~~ → done (coarse phases).
2. CDP vs `/function` after spike. *(10b ships `FunctionRunner` seam)*
3. ~~Screenshot retention~~ → **24h S3** (11 Dec). Implemented in 10c.
4. ~~DB semaphore~~ → Y6 claim gate.

### Proposed for Mayank (not in 10d)

- Cancel button for single runs (solo RuntimeBlock)
- Show last-job panel (query wired; JSX still unused)
- Step log: coarse phases (queued/wrapping/browserless/done) vs per-await trace — **shipping coarse now**; confirm product OK
- 409 when another run holds scenario/report lock; local headed Chrome on ECS; Settings host without allowlist

### Proposed for Mayank — feature removal (pending confirmation)

**Confirm remove from RTB/Python** (Deno untouched until Supabase cutover): Auto-heal, External trigger (`trigger-run` + Settings API tokens), Propose fix, Analyze. Full inventory: [`FEATURE_REMOVAL_PLAN.md`](./FEATURE_REMOVAL_PLAN.md).

**Dropped from this list:** heal **Apply / Reject** UX decision (feature itself is proposed removed; no Apply/Reject card work).

**Also choose:** stored `analysis` / `healing_proposal` display — P1 hide heal UI keep RCA (recommended) / P2 read-only archive / P3 hide both; Agents tab hide `heal` + `analyze`.

**#9 Generate script:** paused until this removal is built.

---

## 10. STOP (this doc)

**10d built with RD1–RD6.** Feature removal PLAN ONLY — see `FEATURE_REMOVAL_PLAN.md`. No RDS/AWS/commit from agent until asked.
