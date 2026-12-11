# Plan: §7 #4 `test-warehouse-connectivity` + #5 `agent-heal-script`

**Status:** APPROVED + built (R1–R7 amendments).  
**Rules:** local Postgres `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS until approved; no commit; never print secrets.  
**E8:** no new UI or behaviour beyond today during migration.

---

## 1. §7 #4 — `test-warehouse-connectivity`

### 1.1 Today's behaviour (file:line)

| Piece | Location | Behaviour |
|---|---|---|
| Deno entry | `supabase/functions/test-warehouse-connectivity/index.ts` L139–221 | `requireAuth`; body is either `connector_id` **or** inline `connector` object |
| Saved mode | L149–152 | Load `warehouse_connectors.*` by id; 404-ish throw if missing |
| Unsaved mode | L153–167 | Accept form payload (incl. `password_secret_ref` / `token_secret_ref` / `extra.private_key_*`); `normalizeSnowflakeAuth` |
| Probe SQL | L77, L90; sidecar L293 | **`SELECT CURRENT_VERSION()`** (not `SELECT 1`). Password path also does login-request first (L42–75) |
| Success shape | L105–106, L128; sidecar L295–299 | `{ ok: true, auth_mode, version, message }` — HTTP **200** even on soft fail |
| Soft fail | L193–213 | `{ ok: false, auth_mode, error, hints? }` — still HTTP 200 |
| Hard fail | L216–219 | HTTP 500 `{ ok: false, error }` |
| Password/token path | L22–129 | Direct HTTPS to `*.snowflakecomputing.com` (login + statements/query APIs). OAuth statement body `timeout: 30` (seconds). **No AbortSignal** on Deno `fetch` |
| SSO / keypair path | L131–137 → `_shared/snowflake-auth.ts` `callSnowflakeSso` L226–254 | POST sidecar `SNOWFLAKE_SSO_URL` + `/v1/test` |
| Sidecar | `backend/snowflake-sso/app.py` L287–303 | `snowflake.connector`; SSO `login_timeout` **120s** (L29, L145); runs `SELECT CURRENT_VERSION()` |
| FE unsaved | `Settings.tsx` `testConnection` L384–413 → `snowflakeAuth.ts` `testWarehouseConnectivity` L79–80 | Builds `snowflakePayload(...)` and sends **`{ connector }`** (secrets from form fields) |
| FE saved | `Settings.tsx` `testSaved` L415–432 | `invokeFunction(..., { connector_id: w.id })` |
| RTB gate | `Settings.tsx` L385, L416, L546 | `if (rtb) return toast`; Test buttons `disabled={rtb}` |

### 1.2 Auth modes

| Mode | How resolved today | ECS? |
|---|---|---|
| **password** | `password_secret_ref` → env name via `SNOWFLAKE_SECRET_REFS` / literals (`snowflake-auth.ts` L12–22); Deno login REST | **yes** |
| **token** | `token_secret_ref` → Bearer OAuth / PAT; SQL API | **yes** |
| **keypair** | `extra.private_key_path` or `private_key_pem` (+ passphrase); sidecar `SNOWFLAKE_JWT` | **yes** (PEM in connector; path is VDI-only) |
| **SSO / externalbrowser** | `authenticator` `sso` \| `externalbrowser` \| IdP URL; sidecar sets `authenticator=externalbrowser` | **no** |

**SSO today is not a React popup.**  
`snowflakeAuth.ts` only packages the connector and calls the Deno function (L79–80). The **Python sidecar** on the backend host (`scripts/dev-sso.ps1` → `:8002`) opens the **OS browser on that machine** (`app.py` L3–5, L137–145). Requires interactive TTY/desktop; Fargate cannot complete Bayer login.

**What can work on ECS:** password, token, keypair (PEM stored/resolved server-side). SSO must stay VDI/bastion-only (or operators switch connector to service auth).

### 1.3 Local connectors inventory (ids/names only)

Queried `public.warehouse_connectors` on local `:55432` databases **`rtb`** and **`rtb_test`**: **0 rows**.  
No local connectors to list by mode. Re-run before build if demo data is seeded; flag any `auth_method` / `extra.authenticator` in (`sso`, `externalbrowser`, `http…`) for Mayank.

### 1.4 Unsaved-form secrets vs `worker_jobs` (L4) — recommendation

Unsaved Test connection sends password / token / PEM in the HTTP body today. Those **must not** enter `worker_jobs.payload` (`jobs/payload.py` forbids secret-like keys; L4).

| Option | Pros | Cons |
|---|---|---|
| **A. Sync in API, hard timeout (~20s), never persist/log secrets** | Matches today’s “test before save”; no job table; ALB-safe if ≤ ~20–30s | Blocks one API worker during probe; SSO 120s login **cannot** fit — reject SSO on ECS/API with clear code |
| B. Require save first, then test by `connector_id` only | Cleaner audit; secrets only via stored refs | Changes Settings UX (test-before-save gone) — E8 risk |

**Recommend A** for migration parity:  
`POST /api/v1/settings/warehouse-connectors/test` (and/or `…/{id}/test`) runs **synchronously** in the API process with a **hard timeout of 20s** (under typical ALB idle timeout), using `snowflake-connector-python` (or HTTP login path for password/token). Request secrets live only in memory for the call; **never** write them to DB, jobs, logs, audits, or error bodies.  
SSO on this endpoint: return `{error: "sso_not_supported_on_server"}` (or keep VDI-only path via optional local sidecar **outside** ECS) — do not wait 120s behind ALB.

Saved-connector tests resolve secrets server-side via existing `resolve_snowflake_secret` (`credentials/resolve.py`).

### 1.5 Python driver / proxy / CA / errors

- Driver: **`snowflake-connector-python`** (already used by sidecar).
- Honour `HTTP(S)_PROXY` / `NO_PROXY`; Bayer MITM: prefer installing Bayer root CA (`REQUESTS_CA_BUNDLE` / connector SSL); sidecar today may set `insecure_mode` when proxy env is set (`app.py` L159–167) — **do not enable insecure SSL on ECS**; document VDI-only insecure flag if still needed locally.
- **Always close** connection/cursor in `finally` (no connection cache in the API probe — unlike sidecar’s `_connections` dict).
- Map failures to **`{ "error": "<code>" }`** only — **no raw driver messages** (they often include account/host/user). Suggested codes: `incomplete_config`, `auth_failed`, `network_failed`, `timeout`, `sso_not_supported_on_server`, `not_found`, `rate_limited`, `csrf_required`. Soft UI can still toast a short safe message derived from the code (not `str(exc)`).

### 1.6 Authz / CSRF / rate limit / audit

| Rule | Plan |
|---|---|
| Who | **`require_admin`** (Settings already admin-only CRUD) |
| CSRF | Required on POST |
| Rate limit | e.g. **10/min/admin** → 429 `rate_limited` |
| Audit | `warehouse.test` with meta `{ connector_id? \| "unsaved", ok: bool }` only — **never** account/user/secret |
| IDOR | Unknown `connector_id` → **404** |

### 1.7 Tests (pytest fakes only)

- Inject a **fake Snowflake connector** (same pattern as `FakeLlmTransport`) — no real network.
- Cases: unauth 401, non-admin 403, CSRF 403, incomplete → error code, fake ok + version, fake fail → mapped code (no raw text), rate limit 429, saved id 404, audit meta shape, timeout path, SSO rejected with `sso_not_supported_on_server`.

### 1.8 Proposed API (parity, not new product)

| Endpoint | Body | Notes |
|---|---|---|
| `POST /api/v1/settings/warehouse-connectors/test` | `{ connector: {…} }` **or** `{ connector_id }` | Sync; 20s hard timeout |
| FE | Ungate Settings Test connection / Test on row | Same toasts as today (`ok` / code-based fail); remove Deno invoke |

---

## 2. §7 #5 — `agent-heal-script`

### 2.1 Today's behaviour (file:line)

| Piece | Location | Behaviour |
|---|---|---|
| Deno | `supabase/functions/agent-heal-script/index.ts` L12–140 | `requireAuth`; Anthropic Messages; returns `{ proposal, used_screenshot }` |
| Inputs | L17 | `scenario_id` (required), `code`, `error`, `run_result`, `screenshot_b64`, `screenshot_url`, `playwright_version` (default `1.47.0`), `prior_attempts` |
| Scenario context | L24–28 | `scenarios.title, description, reports(name,url)` |
| System prompt | L30–71 | Inline “Playwright self-healing agent” — **not** the `mstr-*-template.ts` generators. Embeds **MSTR/RTB filter-core rules** (do not rewrite `@@RTB_FILTER_CORE_*@@` / `mstr-filter-core.ts` helpers). Instructs `__creds?.username` / `__creds?.password` — never hardcode |
| Output | L34–35, L125–132 | Strict JSON `{ patched_playwright_code, rationale, changes[] }` → `{ proposal: parsed, used_screenshot }` |
| Parse | L125 | `tryParseJson`; empty/`{}` still returned (Deno does **not** fail job on bad JSON today) |
| One-shot FE | `ScenarioDetail.tsx` `healScript` L730–755 | Passes editor `code`, runtime error, `run_result`, screenshot fields |
| Approve | `approveHeal` L757–768 | `persistCanonicalScript` → already **Python** `PUT …/script` in rtb (G1). Reject button L1786 clears local state only |
| Auto-heal loop | `autoHeal` L770–879 | Repeated `playwright-runtime` + `agent-heal-script` + save; needs runtime |

**UI note (E8 / R6):** `healScript` exists but **no button calls it**. **Do not** add or wire a Heal script button. Backend only: `POST /api/v1/scenarios/{id}/heal-script` + job kind `heal_script`. **Auto-heal stays gated** until **#10/#11** wires runtime + this enqueue. Allowlist reason updated accordingly.

### 2.2 Screenshots

| Source today | Where |
|---|---|
| **base64 from runtime** | `playwright-runtime` takes `page.screenshot({ encoding: 'base64', fullPage: true })` and returns `screenshot_b64` (e.g. L722–726, L785–787). Viewport comment ~L588 (avoid huge fullPage OOM) |
| FE → heal | Prefers `runResult.screenshot_b64` \|\| `extracted.screenshot`; else `screenshot_url` (L734–744, L844–845) |
| `screenshot_url` | Column on `test_results` / run payloads historically (often Supabase Storage signed URL in Deno world). Display: ScenarioDetail L2404–2405 |
| Caps in Deno | Image sent raw to Anthropic if present; `run_result` JSON sliced to **2000** chars (L84); `prior_attempts` to **6000** (L74); code uncapped in Deno |

**Before #10 in rtb:** there is **no** playwright-runtime port and **no** screenshot artifact pipeline equivalent to Deno’s live `screenshot_b64`.  
**Propose: text-only heal-script until #10** (error + capped `run_result` + code + scenario meta). Do not put `screenshot_b64` in `worker_jobs` (already forbidden in `jobs/payload.py` L33–34). After #10, optional image via artifact ref / short-lived fetch — not inline in the job row.

### 2.3 Job design (Python)

| Item | Plan |
|---|---|
| Kind | `heal_script` |
| Enqueue | `POST /api/v1/scenarios/{id}/heal-script` (name bikeshed OK) |
| Payload | **Ids + non-secret fields only** — e.g. `{ scenario_id, error?, playwright_version? }`; load canonical (or accept capped editor `code` in payload if unsaved heal is required for parity — **no** secret keys, **no** `screenshot_b64`) |
| Dedupe | Server-set `heal_script:{scenario_id}` while `queued`/`running` |
| Authz | Authenticated user (parity with Deno `requireAuth`); unknown scenario → **404**; CSRF on POST |
| Rate limit | e.g. **10/min/user** → 429 |
| Prompt caps | Reuse/extend `prompt_caps.py` — code head+tail 40k; error/run_result capped; secret **masking** so MSTR/`__creds` material never reaches the LLM |
| LLM JSON | On parse failure / missing `patched_playwright_code`: write nothing; job `failed` / `error_code=llm_bad_output` (intentional hardening vs Deno returning `{}`) |
| Result | Proposal returned via job status `result_ref` or small result blob (**not** raw LLM text on failure) |
| Poll | Same as heal: FE poll `GET /api/v1/jobs/{id}` every **2s**, 10 min timeout; button **Proposing…** |

### 2.4 FE (E8 / R6)

- **No new Heal script button** (none calls `healScript` today).
- **Auto-heal** remains `disabled` / early-return in rtb until **#10 + #11** (needs runtime loop + this API).
- Approve & save path unchanged (Python script PUT) when a proposal exists from Auto-heal (still gated).

### 2.5 Out of scope

- Auto-heal loop, playwright-runtime, screenshot/artifact upload, MSTR template generation (`agent-scripts`), heal apply/reject for **card** `healing_proposal` (separate; see HEAL_ANALYZE_PLAN “Proposed for Mayank”).

---

## 3. Authz matrix (to implement with tests)

### #4 warehouse test

| Case | Expected |
|---|---|
| unauth | 401 |
| non-admin | 403 |
| no CSRF | 403 `csrf_required` |
| unknown connector_id | 404 |
| SSO mode on server | error code `sso_not_supported_on_server` (no long hang) |
| 11th / min | 429 `rate_limited` |
| fake ok | 200 `{ ok: true, … }` without secrets |
| fake fail | `{ error: code }` — no driver text |

### #5 heal-script

| Case | Expected |
|---|---|
| unauth | 401 |
| no CSRF | 403 |
| unknown scenario | 404 |
| other user’s job poll | 404 |
| admin sees job | 200 |
| second click while running | same `job_id` (dedupe) |
| rate limit | 429 |
| LLM bad JSON (fake) | `llm_bad_output`; no proposal persisted |

---

## 4. Dependency / order

| Item | Depends on |
|---|---|
| #4 | Settings 6b CRUD + `resolve_snowflake_secret`; optional local sidecar only for VDI SSO experiments (not ECS) |
| #5 | Worker foundation (#0), LLM client, jobs poll FE pattern from heal; **screenshots wait for #10** |

---

## 5. Questions for Mayank (non-blocking for plan approval)

1. Confirm **sync 20s** warehouse test (option A) vs require-save-first (B).  
2. ECS: Bayer CA bundle approach vs any approved insecure flag (VDI-only)?  
3. Heal-script: must unsaved editor `code` be sent, or is “save then heal” enough?  
4. Re-seed / list real `warehouse_connectors` auth modes once demo DB has rows.

---

## 6. STOP

Plan only. No implementation, no commit, no RDS/AWS, no secrets printed.
