# RTB cutover plan: Supabase → AWS RDS (then remove Supabase)

**Status:** plan only (inventory dated **2026-12-09**). No code, AWS, Supabase, or `db/rds` changes were made for this document.  
**Scope:** prove **lower / staging** (`rtb-lower` + RDS `galaxy` / database `rtb`) end-to-end, then outline production. Production stays on Supabase until lower is proven.  
**Sources of truth:** [`RDS_MIGRATION_CONTEXT.md`](./RDS_MIGRATION_CONTEXT.md), [`RDS_DATABASE.md`](./RDS_DATABASE.md), live Supabase (not drifted `supabase/migrations` for schema), repo inventory below.  
**Already done:** empty RDS schema from live; SSM tunnel + `db-smoke` with `DB_BACKEND=rds`; in-process `schedule-tick` ticker on ECS/local.  
**Hard rule:** **Do not use Lovable on this branch** — Lovable sync/edits would re-introduce Supabase-shaped code and undo the cutover.

---

## 0. Current vs target (one picture)

```mermaid
flowchart LR
  subgraph today [Today]
    SPA1[React SPA]
    SBAuth[Supabase Auth]
    SBRest[Supabase PostgREST + RLS]
    Deno1[Deno gateway]
    SBPG[(Supabase Postgres)]
    SPA1 --> SBAuth
    SPA1 --> SBRest
    SPA1 --> Deno1
    Deno1 --> SBRest
    SBRest --> SBPG
    SBAuth --> SBPG
  end

  subgraph phase1to2 [Phases_1_2_no_split_brain]
    SPA_m[React SPA]
    API_m[Deno /api/v1 + functions]
    SB_m[(Supabase Postgres)]
    SPA_m --> API_m
    API_m --> SB_m
  end

  subgraph target [Phases_3plus_lower_then_prod]
    SPA2[React SPA]
    IdP[Entra or RTB login]
    API[Deno BFF + functions]
    RDS[(AWS RDS rtb / rtb_prod)]
    SPA2 --> IdP
    SPA2 --> API
    API --> RDS
  end
```

---

## 1. Inventory

Counts are **call-site / occurrence counts** from ripgrep (**2026-12-09**). Backend `.from(` raw totals include many `Array.from` false positives in MSTR templates; use **`.from("table")`** for migration sizing.

### 1.1 Frontend (`src/`) — grand totals

| Call type | Count | Notes |
|---|---:|---|
| `.from(` (PostgREST tables) | **226** | Primary CRUD surface |
| `.rpc(` | **0** | FE does not call RPCs |
| `.auth.` | **10** | Login / session / password |
| Function invoke (`invokeFunction` / `functions.invoke`) | **28** | Same-origin `/functions/v1/*` by default |
| `.storage.` | **1** | Public URL helper in platform facade only |
| `.channel(` / Realtime | **0** | Unused |

**31 files** with call sites. Heaviest pages: `ScenarioDetail.tsx`, `Settings.tsx`, `ReportDetail.tsx`, plus cascade helpers `deleteEntities.ts` / `duplicateEntities.ts`.

#### By feature / page (file + counts)

| Feature | File | `.from` | `.auth` | fn invoke | Notes |
|---|---|---:|---:|---:|---|
| Auth / login | `src/pages/Auth.tsx` | 0 | 1 | 2 | `signInWithPassword`; `bootstrap-admin` ×2 |
| Session / roles | `src/contexts/AuthContext.tsx` | 1 | 3 | 0 | `user_roles`; `getSession` / `onAuthStateChange` / `signOut` |
| Route gate | `src/components/ProtectedRoute.tsx` | 0 | 0 | 0 | Uses `useAuth()` only |
| Profile | `src/pages/Profile.tsx` | 0 | 1 | 0 | `auth.updateUser` password |
| Admin users | `src/pages/AdminUsers.tsx` | 0 | 0 | 5 | All via `admin-users` |
| Settings | `src/pages/Settings.tsx` | 26 | 0 | 1 | LLM, warehouse, creds, schedules, tokens, runtime |
| Reports list | `src/pages/Reports.tsx` | 13 | 0 | 1 | + `agent-orchestrate` |
| Report detail | `src/pages/ReportDetail.tsx` | 20 | 0 | 3 | scenarios, schedules, runs |
| Scenarios list | `src/pages/Scenarios.tsx` | 4 | 0 | 0 | |
| Scenario detail | `src/pages/ScenarioDetail.tsx` | **53** | 0 | **8** | Scripts, filters, SQL, heal, playwright |
| Script agent UI | `src/components/ScriptAgentChat.tsx` | 1 | 1 | 0 | `script_agent_conversations` |
| Runs list | `src/pages/Runs.tsx` | 6 | 0 | 0 | |
| Run detail | `src/pages/RunDetail.tsx` | 8 | 0 | 0 | |
| Run cards | `RunScenarioCard.tsx` / `ScenarioResultCard.tsx` | 3+5 | 0 | 1+2 | heal / notes / results |
| Dashboard / Tests / Checks | `Dashboard` / `Tests` / `Checks` | 2+2+1 | 0 | 0 | |
| SQL templates | `src/pages/SqlTemplates.tsx` | 5 | 0 | 0 | |
| Cascade CRUD | `deleteEntities.ts` / `duplicateEntities.ts` | 21+21 | 0 | 0 | |
| Scope / scripts / results libs | `applyScope`, `canonicalScript`, `resultSync`, `runTestResults`, `latestTestResults`, `exportScreensExcel` | 14+3+5+2+2+4 | 0 | 0 | |
| Locks | `src/hooks/useExecutionLocks.ts` | 3 | 0 | 0 | |
| Functions client | `src/lib/functions.ts` | 0 | 3 | 1* | Session refresh for JWT |
| Platform stub | `src/lib/platform/index.ts` | 1 | 1 | 1 | 1 storage | AWS path **not implemented**; pages do not use it |
| Client / types | `integrations/supabase/client.ts`, `types.ts` | 0 | 0 | 0 | createClient + generated types |

\*Cloud invoke path; local uses `fetch('/functions/v1/...')`.

**Top tables by FE `.from` frequency:** `scenarios` (29), `reports` (27), `test_results` (25), `runs` (24), `workstreams` (17), filter matrix/keymap (14 each), `sql_templates` (11), `scripts` / `schedules` (10).

**Functions invoked from FE:** `bootstrap-admin`, `admin-users`, `agent-orchestrate`, `agent-scenarios`, `agent-scripts`, `agent-heal-script`, `agent-heal`, `playwright-runtime`, `run-warehouse-sql`, `test-warehouse-connectivity`, `headless-trace` (plus docs URL for `trigger-run`).

---

### 1.2 Backend (`supabase/functions/`, `backend/`)

| Pattern | Count | Notes |
|---|---:|---|
| Supabase `.from("table")` | **~90** | Real table access (exclude `Array.from`) |
| `.rpc(` | **3** | `finalize_workstream_report` ×2, `merge_script_spec` ×1 |
| `auth.admin` | **6** | `admin-users`, `bootstrap-admin` |
| `createClient` | **14** | auth/llm factories + admin fns |
| `getSupabase` / `getSupabaseForRequest` / `requireAuth` | 19 / 20 / 23 | Cross-cutting |
| `DB_BACKEND` / RDS path | **db-smoke only** among handlers | + `_shared/pg.ts`, `db.ts`, `db-backend.ts` |

#### By function (Supabase table `.from` + notable deps)

| Function | `.from("t")` | Auth / other | RDS today? |
|---|---:|---|---|
| `agent-orchestrate` | **40** | `requireAuth`, `.rpc(finalize_workstream_report)` | No |
| `agent-scripts` | 4 | `requireAuth`, `.rpc(merge_script_spec)` (+ many `Array.from` in templates) | No |
| `playwright-runtime` | 8 | `requireAuth` | No |
| `admin-users` | 5 | `auth.admin` ×4, `createClient` | No |
| `script-agent-chat` | 4 | `getSupabaseForRequest` | No |
| `run-warehouse-sql` | 4 | `requireAuth` | No |
| `agent-scenarios` | 4 | `requireAuth` | No |
| `agent-analyze` | 3 | `getSupabase` | No |
| `trigger-run` | 2 | `api_tokens` | No |
| `schedule-tick` | 2 | service role **or** `SCHEDULE_TICK_SECRET` | No |
| `agent-heal` / `agent-heal-script` / `agent-scrape` / `test-warehouse-connectivity` / `bootstrap-admin` | 1–2 each | Auth / roles | No |
| `headless-trace` | 0 | Auth only | No |
| **`db-smoke`** | 0 | `DB_SMOKE_TOKEN` only | **Yes** |

**Shared modules still on Supabase:** `_shared/auth.ts`, `llm.ts` (`getSupabase`), `canonical-script.ts`, `auth-session-gateway.ts`, `run-cancellation.ts`, `workstream-finalization.ts`, `run-session.ts` (hits `{SUPABASE_URL}/auth/v1/token`).

**`backend/server.ts`:** loads all functions including `db-smoke`; in-process schedule ticker POSTs `schedule-tick` (replaces external cron). No direct DB client.

**Tables touched from backend union:** `api_tokens`, `agent_model_config`, `credential_profiles`, `note_memory`, `playwright_jobs`, `reports`, `runs`, `scenario_filter_key_map`, `scenario_filter_matrix`, `scenarios`, `schedules`, `script_agent_conversations`, `scripts`, `sql_templates`, `test_results`, `user_roles`, `warehouse_connectors`.

---

### 1.3 Supabase Auth dependencies (must be replaced)

| Concern | Location | Behaviour today |
|---|---|---|
| Login | `Auth.tsx` | `supabase.auth.signInWithPassword` |
| Session + refresh | `AuthContext.tsx`, `functions.ts`, `run-session.ts` | localStorage session; refresh before function calls; long runs refresh via Auth HTTP |
| Roles | `AuthContext` → `user_roles`; `has_role()` in DB | `admin` / `user`; admin gates Settings + Admin UI |
| Password change | `Profile.tsx` | `auth.updateUser({ password })` |
| Admin user CRUD | `AdminUsers.tsx` → `admin-users` | `auth.admin.listUsers/createUser/deleteUser/updateUser` + `user_roles` |
| First admin | `bootstrap-admin` | Auth Admin + insert `user_roles` |
| JWT gate on agents | `_shared/auth.ts` `requireAuth` | Accepts service-role Bearer **or** validates user JWT via `auth.getUser()` |
| Signup default role | Migration `handle_new_user` on `auth.users` | Inserts `user_roles (role='user')` — **not on RDS**; must be reimplemented in backend |
| RDS stand-in | `public.users` | `id`, `email`, `password_hash` (nullable), timestamps — nothing in app reads/writes it yet |

---

### 1.4 RLS the frontend currently relies on

Effective policies after hardening migrations (no `ALTER POLICY` in repo). **`service_role` bypasses RLS** (used by Deno with service key). Browser uses **authenticated** JWT via anon key.

| Table group | Who | What | Enforcement cue |
|---|---|---|---|
| **Business data** (`workstreams`, `brands`, `reports`, `scenarios`, `runs`, `test_results`, `scripts`, `sql_templates`, `prerun_scripts`, `scenario_filter_matrix`, `scenario_versions`, `script_versions`, `scenario_filter_key_map`, `operator_notes`, `note_memory`, `warehouse_mock`, `playwright_jobs`) | Any **authenticated** user | Full read + write (`USING/CHECK (true)`) | **Not** tenant-isolated |
| **Admin secrets / config** (`api_tokens`, `credential_profiles`, `llm_providers`, `warehouse_connectors`, `browser_runtime`, `agent_model_config`, `schedules`) | **admin** only (`has_role`) | ALL | Must become BFF admin checks |
| **`user_roles`** | Own row SELECT; admin SELECT/ALL; restrictive write for admins only | RBAC | Must become BFF + `user_roles` / claims |
| **Storage `artifacts`** | Authenticated CRUD on private bucket | FE barely uses storage | Empty on Supabase; optional later on S3 |

**Cutover implication:** once the browser stops talking to PostgREST, **all of the above must be enforced in the Deno API** (admin vs user). RDS today has **no RLS** (`docs/RDS_DATABASE.md`); that is acceptable if the BFF is the only writer and uses a single DB role (`rtb_app`) with explicit authz in code.

---

### 1.5 Schedulers, cron, Supabase URLs / keys

| Mechanism | Status |
|---|---|
| **Live Supabase `pg_cron`** | **Two jobs exist** (not in repo migrations): **job 1** `schedule-tick-every-minute` (**failing**); **job 2** `schedule-tick-managed` (calls `schedule-tick`) |
| `schedule-tick` function | Reads `schedules`, claims due rows, fires `agent-orchestrate` |
| In-process ticker | `backend/server.ts` every ~60s (`SCHEDULE_TICK_*`) — also active on ECS/local |
| EventBridge | Docs / infra sketch only — **not wired** |
| Env keys in use | `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `VITE_SUPABASE_*`, `SCHEDULE_TICK_SECRET`, `DB_*` / `DATABASE_URL` (staging) |
| Lovable | Preview/AI only — **must not be used on this cutover branch** (see hard rule above) |

**pg_cron cutover actions (approval required before changing live Supabase):**

1. **Find job 2 URL** — query live cron/pg_net config (e.g. `cron.job` / job body / `net._http_response`) to see whether it hits **hosted Edge** `…/functions/v1/schedule-tick` or another base URL; record the exact URL and auth header pattern (service role vs secret). Do **not** change jobs without approval.
2. **Avoid double ticks** while ECS in-process ticker is on:
   - Prefer **one** driver: either disable Supabase job 2 **or** set `SCHEDULE_TICK_ENABLED=false` on ECS — not both active against the same `schedules` table.
   - Job 1 is already failing; treat as dead weight — schedule disable with job 2.
   - Claim logic in `schedule-tick` reduces duplicates but does not make dual drivers safe under load.
3. **At lower/prod cutover off Supabase** — with approval, unschedule/disable both pg_cron jobs so nothing calls Supabase Edge after the app no longer uses that project.

---

## 2. Target design

### 2.1 Browser → backend API only

Replace `src/integrations/supabase/client.ts` usage with a **shared FE API client** (e.g. `src/api/client.ts` + resource modules under `src/api/`) that:

- Sends `Authorization: Bearer <access_token>` (Entra or RTB JWT).
- Calls same-origin `/api/v1/...` (new) and keeps `/functions/v1/...` for heavy agents until renamed.
- Never holds DB passwords or service-role keys.

**Proposed API shape (map FE features → routes):**

| Feature | Example routes | Replaces |
|---|---|---|
| Auth session | `POST /api/v1/auth/login`, `POST /logout`, `GET /me` | `auth.signIn*`, `getSession`, `user_roles` read |
| Admin users | `GET/POST/PATCH/DELETE /api/v1/users`, `POST .../reset-password` | `admin-users` + Auth Admin |
| Workstreams / reports / scenarios | REST CRUD `/api/v1/workstreams`, `/reports`, `/scenarios` (+ nested filters, scripts, sql, prerun) | Most FE `.from` |
| Cascade delete / duplicate | `POST /api/v1/reports/:id/duplicate`, `DELETE ...` | `duplicateEntities` / `deleteEntities` |
| Runs / results | `/api/v1/runs`, `/runs/:id/results` | Runs pages + result libs |
| Settings | `/api/v1/settings/{llm,warehouse,credentials,browser,schedules,tokens}` | Settings page (admin) |
| SQL templates | `/api/v1/sql-templates` | SqlTemplates page |
| Notes / memory | under results or `/api/v1/notes` | ScenarioResultCard |
| Agents (keep) | Existing `/functions/v1/agent-*`, `playwright-runtime`, warehouse, heal | Already BFF-ish; switch DB client only |

**Shared FE client steps:** (1) add `apiFetch` + types, (2) migrate one domain at a time behind feature flags, (3) delete supabase client when zero imports remain.  
**Authz:** every `/api/v1` route must enforce §1.4 (authenticated for business tables; **admin** for secrets/config/schedules/tokens; `user_roles` rules). Ship an **automated authorisation test matrix** (see §2.6).

### 2.2 Backend data layer (SQL repositories; Supabase first, RDS later)

Introduce repositories behind **one interface** used by `/api/v1` and edge functions.

| Approach | When |
|---|---|
| **Preferred:** same SQL repos via `postgres` + `DATABASE_URL` | If we can obtain a **direct Postgres connection string** to the Supabase project DB (session mode / pooler). Then Phase 3 is mostly swapping `DATABASE_URL` to RDS + `DB_BACKEND=rds`. |
| **Fallback:** repos wrap supabase-js | If no direct PG URL is available; SQL/RDS path lands at Phase 3 switch only. |

| `DB_BACKEND` | Behaviour |
|---|---|
| unset / empty | Repos use Supabase (JS or direct PG URL to Supabase) — **no split-brain with FE** once Phase 1 is done |
| `rds` | Same SQL repos → RDS (`_shared/pg.ts` / `db.ts`); TLS rules unchanged (CA verify; loopback hostname skip for SSM only; never `rejectUnauthorized:false`) |

Keep `finalize_workstream_report` / `merge_script_spec` as SQL functions (verify bodies vs live).

### 2.3 Login options (do **not** choose here — manager decides)

#### (a) Bayer Entra ID SSO (OIDC)

| | |
|---|---|
| **Pros** | Corporate SSO, MFA, joiner/leaver via Entra; no password store in RTB; aligns with `RTB_TARGET_ARCHITECTURE_AND_MIGRATION.md` |
| **Cons** | App registration / redirect URIs / conditional access; admin provisioning story (Graph/SCIM or manual); longer integration; RunSession refresh must leave Supabase Auth |
| **Work** | Entra app + SPA MSAL (or BFF auth code); Deno JWKS validation; map `oid`/`sub` → `public.users.id`; upsert user on first login; `user_roles` keyed by that id; replace `requireAuth`; rewrite `admin-users` (no Auth Admin — roles only or Graph); **handle_new_user** → “on first successful OIDC login, insert `users` + default `user_roles.role='user'` unless pre-provisioned admin” |
| **password_hash** | Unused (leave null) |

#### (b) Own login: `public.users` + bcrypt + session/JWT

| | |
|---|---|
| **Pros** | Fully off Supabase Auth; works offline/corp without Entra ticket; matches existing email/password UX |
| **Cons** | You own password reset, lockout, MFA (if required); Bayer security review; **password hashes cannot be exported from Supabase Auth** |
| **Work** | `POST /auth/login` verifies bcrypt(`password_hash`); issue JWT or httpOnly session; `GET /me` + roles; Profile password change; `admin-users` writes `users` + `user_roles`; default role `'user'` |
| **Migration of identities** | Live project has **1 `auth.users` row** and **1 `user_roles` row**. Copy id + email into `public.users` (`password_hash` null). **Option (b) requires a one-time password reset** (set hash via admin bootstrap / reset flow) — no hash import |

**Roles (both options):** keep `app_role` + `user_roles`; enforce admin-only routes in BFF (mirror §1.4).

### 2.4 Replacement for schedule-tick cron

| Approach | Work |
|---|---|
| **Near term** | Single driver only: ECS in-process ticker **or** Supabase job 2 — see §1.5 |
| **Later (Phase 5)** | AWS EventBridge Scheduler → HTTPS `/functions/v1/schedule-tick` with `SCHEDULE_TICK_SECRET`; set `SCHEDULE_TICK_ENABLED=false` on the task; disable both Supabase pg_cron jobs (approval) |

### 2.5 Connection pooling, backups, secret refs

**RDS pooling (`db.t4g.micro`):**

- Micro instances have a **low `max_connections`** (on the order of ~60–100 depending on parameter group — confirm with `SHOW max_connections` before load).
- Use a **small pool per ECS task** (e.g. postgres.js `max: 3–5`); size so `(tasks × pool) + admin/jump + migrations ≪ max_connections`.
- Prefer **one shared pool** in the Deno process (not a new pool per request). Avoid opening a connection per concurrent orchestrate child without bounds.
- Document pool env (e.g. `PG_POOL_MAX`) when implementing Phase 2/3.

**Backups before real data:**

- **Enable RDS automated backups** (and verify retention / preferred window) on `galaxy` **before** loading non-empty staging data.
- Take a manual snapshot immediately before the Phase 3 load/switch.

**Where `*_secret_ref` values resolve today:**

| Column / ref | Resolution |
|---|---|
| `warehouse_connectors.password_secret_ref` / `token_secret_ref` | `_shared/snowflake-auth.ts` → `resolveSnowflakeSecret(...)` → **`Deno.env.get(name)`**, allowlisted (`SNOWFLAKE_PASSWORD`, `SNOWFLAKE_TOKEN`, plus names in `SNOWFLAKE_SECRET_REFS`) |
| `llm_providers.api_key_secret_ref` | Stored/displayed in Settings; **LLM calls today use `ANTHROPIC_API_KEY` (and related) from process env** in `_shared/llm.ts` — the DB ref is not the live lookup path |
| `credential_profiles` / browser secrets | Profile rows hold refs/fields used by runtime; sensitive values expected from **server env / Secrets Manager**, not from the browser |
| Cutover | Keep resolving secrets from **ECS task env / AWS Secrets Manager**; do not put raw secrets in RDS rows |

### 2.6 Automated authorisation test matrix

For **every** `/api/v1` route (and retained `/functions/v1` mutating agents where feasible), automated tests must assert:

| Caller | Expected |
|---|---|
| **No login** (missing/invalid token) | **401** |
| **Role `user`** | **200/2xx** on business CRUD; **403** on admin-only tables/routes (§1.4: tokens, credentials, llm, warehouse, browser_runtime, agent_model_config, schedules, admin user writes) |
| **Role `admin`** | **200/2xx** on admin + business routes |

Implement as Deno or vitest+supertest-style suite against the gateway; CI-gated before Phase 1 is “done”. Extend matrix when Phase 4 swaps the token issuer (Supabase JWT → Entra / RTB JWT).

---

## 3. Data load (Supabase → RDS staging)

**Schema already exists.** Load **data only**. Do **not** apply drifted `supabase/migrations`.

### 3.1 Backup reality

| Artifact | Notes |
|---|---|
| `agentic-frontend-validations_261204.backup` (4 Dec, Lovable) | **Exists but stale** — use only as a dry-run rehearsal if needed |
| **Cutover source of truth** | **Fresh data-only export** from live Supabase at Phase 3 freeze (pg_dump `--data-only` / CSV). Do not load the stale Lovable backup into RDS for go-live |

### 3.2 Preconditions

1. RDS empty verified (`db-smoke` counts 0) or truncated deliberately.
2. **RDS automated backups enabled** + pre-load manual snapshot (§2.5).
3. SSM tunnel or ECS can reach RDS; approved credentials; pool sized (§2.5).
4. Snapshot live row counts before export.
5. Identity: **1 auth user / 1 user_roles row** — keep UUID; plan password reset if option (b).

### 3.3 Load steps (inside Phase 3 write freeze)

1. **Fresh export** from live: 26 public tables + map `auth.users` → `public.users`. Storage empty — skip.
2. **Order:** parents before children (workstreams → … → `user_roles` after `users`).
3. **Disable triggers** during load:
   ```sql
   ALTER TABLE public.scenarios DISABLE TRIGGER scenarios_snapshot;
   ALTER TABLE public.scripts DISABLE TRIGGER scripts_snapshot;
   -- load data --
   ALTER TABLE public.scenarios ENABLE TRIGGER scenarios_snapshot;
   ALTER TABLE public.scripts ENABLE TRIGGER scripts_snapshot;
   ```
4. Optional `session_replication_role = replica` only with approval; any DDL via `db/rds/migrations/`.
5. **Do not** add the 8 repo-only FKs ([`DRIFT_NOTE.md`](../db/rds/DRIFT_NOTE.md)).
6. **Verify** source vs RDS `COUNT(*)`; `db-smoke`; spot-check FKs / RPCs.
7. Record procedure in git — **no dumps/secrets/PII in the repo**.

### 3.4 Auth / users data

- Insert `public.users` (id, email, timestamps; `password_hash` null).
- Copy the single `user_roles` row.
- If login option (b): **one-time password reset** after switch (hashes not exportable).

---

## 4. Phased order (lower first) — avoid split-brain

**Order:** **FE → `/api/v1` (still on Supabase) → SQL repos → data load + `DB_BACKEND=rds` in one step → login → scheduler → remove Supabase.**

```mermaid
flowchart TD
  P1[Phase1_FE_to_API_Supabase]
  P2[Phase2_SQL_repos]
  P3[Phase3_Load_and_RDS_switch]
  P4[Phase4_Login]
  P5[Phase5_Scheduler]
  P6[Phase6_Remove_Supabase]
  P1 --> P2 --> P3 --> P4 --> P5 --> P6
```

### Phase 1 — Frontend → backend API (`/api/v1`), backend still on Supabase

| | |
|---|---|
| **Goal** | Browser **stops calling PostgREST**; all CRUD via `/api/v1`. Data remains in **Supabase**. Enforce §1.4 in the API. No FE/BE split-brain. |
| **Files** | `src/api/*` client; migrate §1.1 pages/libs (~226 `.from`); nginx `/api/v1`; new Deno routes on `backend/server.ts`; authz helpers mirroring RLS; authorisation test matrix (§2.6) |
| **Effort** | **4–8 weeks** |
| **Tests** | UI CRUD matrix; §2.6 authz matrix (admin / user / none); no browser calls to `*.supabase.co` PostgREST; agents still work |
| **Rollback** | Redeploy SPA that still uses `integrations/supabase/client`; leave `/api/v1` dormant |

### Phase 2 — Backend data layer (repositories)

| | |
|---|---|
| **Goal** | One repository interface for `/api/v1` + edge functions. Prefer **direct Postgres URL to Supabase** so SQL is identical for RDS; else wrap supabase-js until Phase 3. |
| **Files** | `_shared/repos/*`; wire `agent-orchestrate`, `playwright-runtime`, `schedule-tick`, other handlers; extend `pg.ts`/`db.ts` as needed; pool config (§2.5) |
| **Effort** | **3–5 weeks** (orchestrate-heavy) |
| **Tests** | Repo unit tests; one brand suite still on Supabase; finalize/merge RPC parity |
| **Rollback** | Feature-flag repos off; handlers fall back to previous supabase-js paths |

### Phase 3 — Data load + switch lower to `DB_BACKEND=rds` (one step)

| | |
|---|---|
| **Goal** | Write freeze → fresh export → load RDS → point **whole app** at RDS (`DATABASE_URL` + `DB_BACKEND=rds`) in one cutover. |
| **Files** | ECS task def / Secrets Manager; load runbook; optional `db/rds/migrations/` only if approved DDL |
| **Effort** | **2–4 days** calendar (prep longer); freeze window **1–3 hours** |
| **Tests** | Count verification; `db-smoke`; smoke UI + one run on lower |
| **Rollback** | Set `DB_BACKEND=` empty / restore Supabase `DATABASE_URL` or supabase-js mode; redeploy prior task def; RDS snapshot retained |

### Phase 4 — Login replacement

| | |
|---|---|
| **Goal** | Entra **or** bcrypt (§2.3); no Supabase Auth on lower |
| **Files** | `Auth.tsx`, `AuthContext`, `Profile`, `admin-users`, `bootstrap-admin`, `_shared/auth.ts`, `run-session.ts`, `functions.ts` |
| **Effort** | Entra **2–4 weeks**; bcrypt **1–2 weeks** (+ one-time password reset) |
| **Tests** | Login/logout; §2.6 matrix with new tokens; long-run session; bootstrap |
| **Rollback** | Feature-flag prior Supabase Auth validation; keep IdP config inert |

### Phase 5 — Scheduler

| | |
|---|---|
| **Goal** | EventBridge (or single in-process ticker); no double ticks; disable Supabase pg_cron jobs with approval (§1.5) |
| **Files** | `backend/server.ts` ticker flags; EventBridge; Secrets Manager |
| **Effort** | **2–5 days** |
| **Tests** | One due schedule fires once; no duplicate claims |
| **Rollback** | Re-enable in-process ticker; leave EventBridge disabled |

### Phase 6 — Remove Supabase from lower

| | |
|---|---|
| **Goal** | No Supabase keys in lower task def; docs/CI guard against supabase client / Lovable |
| **Files** | ECS task def, `.env.example`, DEPLOY docs; purge dead Auth Admin paths |
| **Effort** | **3–5 days** |
| **Tests** | Clean deploy; `db-smoke` + full UI smoke; no egress to Supabase |
| **Rollback** | Previous task definition revision |

**Soak:** do not start `rtb_prod` until Phase 6 is green for an agreed period (e.g. 2 weeks). **Never use Lovable on this branch.**

---

## 5. Production cutover outline

| Topic | Plan |
|---|---|
| **Database** | Separate DB **`rtb_prod`** on a production RDS instance (not staging `rtb` on `galaxy`). Secrets Manager + SG from prod ECS only |
| **Sizing / pool** | From lower metrics; expect **≥ db.t4g.small**; set pool so `tasks × PG_POOL_MAX ≪ max_connections`; Multi-AZ / backup retention per Bayer standard |
| **App** | Same phase order as lower (API first, then SQL repos, then one-step data+RDS switch); prod `DB_BACKEND=rds` only after lower soak |
| **Data** | Freeze → fresh data-only dump → load `rtb_prod` (triggers off) → verify → switch |
| **Downtime** | **1–3 hours** first cutover |
| **Auth** | Same choice as lower; option (b) ⇒ planned password resets |
| **Scheduler** | EventBridge; disable any remaining Supabase cron (approval) |
| **Rollback** | Prior ECS task def → Supabase; keep RDS snapshot |
| **Success** | Login; full workstream run; single scheduler; no Supabase egress; backups restored in drill |

---

## 6. Risks and open decisions (for manager)

### Risks

| Risk | Impact | Mitigation |
|---|---|---|
| FE PostgREST surface (~226 calls) | Schedule slip | Phase 1 `src/api` migration; freeze non-critical features |
| Split-brain FE/BE databases | Data corruption | **Phase order forbids FE-on-Supabase + BE-on-RDS**; API first, then one-step RDS switch |
| Dual `schedule-tick` (pg_cron + in-process) | Duplicate runs | §1.5: one driver; disable jobs with approval |
| No direct Supabase PG URL | Harder Phase 2 | Fallback supabase-js repos; SQL only at Phase 3 |
| Stale Lovable backup | Wrong staging data | Fresh export at cutover only |
| Lovable used on branch | Re-adds Supabase code | **Hard ban** on this branch |
| `db.t4g.micro` connection exhaustion | Outages under orchestrate | Pool limits (§2.5); scale instance if needed |
| Auth choice delay | Blocks Phase 4–6 | Decide Entra vs bcrypt early |
| Option (b) no password hashes | Login blocked | One-time reset for the single user |
| RLS coarse / missing on RDS | Authz bugs | BFF enforces §1.4 + §2.6 matrix |
| Schema / finalize RPC drift | Wrong finalization | Validate against **live** |
| Jump host / private RDS | Dev friction | SSM tunnel; prefer ECS tests |

### Open decisions (need explicit choice)

1. **Login:** (a) Bayer Entra SSO vs (b) RTB bcrypt + JWT (implies one-time password reset).
2. **Can we get a direct Postgres URL** to the Supabase DB for Phase 2 SQL repos?
3. **Admin provisioning** after Auth change: Entra groups vs manual `user_roles`?
4. **Self-signup** vs admin-only user create?
5. **Who runs** the fresh cutover export, and when is the write freeze?
6. **Disable pg_cron jobs 1–2** — who approves, and when relative to ECS ticker?
7. **EventBridge in Phase 5** vs keep in-process ticker on lower longer?
8. **Prod sizing / Multi-AZ / backup retention**?
9. **Soak duration** on lower before `rtb_prod`?
10. **RLS on RDS** vs BFF-only (recommended: BFF-only initially)?

### Recommendation summary (non-binding)

- Lower path: **Phase 1 API (still Supabase) → Phase 2 repos → Phase 3 fresh load + RDS switch → Phase 4 login → Phase 5 scheduler → Phase 6 remove Supabase**.
- Prefer **Entra** if IAM allows; else **bcrypt** + one-time reset for the single user.
- Prefer **direct Supabase PG URL** in Phase 2 so SQL is portable.
- Do **not** use Lovable on this branch; do **not** load the stale 4 Dec backup for go-live.
- Keep Deno + Browserless/MSTR path; production = `rtb_prod` + downtime + task-def rollback.

---

## Appendix A — Done vs not done (checklist)

| Item | Status |
|---|---|
| RDS schema from live | Done (empty) |
| `db-smoke` + TLS CA in image | Done |
| SSM tunnel localhost:5433 | Done (ops) |
| Phase 1 FE → `/api/v1` | **Not done** |
| Phase 2 SQL repos | **Not done** |
| Phase 3 data load + `DB_BACKEND=rds` | **Not done** |
| Phase 4 Auth off Supabase | **Not done** |
| Phase 5 EventBridge / single scheduler | **Not done** — Python `#12` ticker is inside worker (`SCHEDULER_ENABLED`); at cutover disable Deno `SCHEDULE_TICK_ENABLED` + Supabase `pg_cron` (see [`SCHEDULE_TICK_PLAN.md`](./SCHEDULE_TICK_PLAN.md) R4) |
| Phase 3/5 **data-load burst guard** | After loading backup into RTB DB, operator runs: `UPDATE public.schedules SET last_run_at = now() WHERE enabled = true;` **before** `SCHEDULER_ENABLED=true` (R5) |
| Phase 6 Remove Supabase from lower | **Not done** |
| `rtb_prod` + prod cutover | **Not done** |
| Lovable banned on branch | **Policy — enforce in process** |

## Appendix B — Related docs

- [`RDS_MIGRATION_CONTEXT.md`](./RDS_MIGRATION_CONTEXT.md)
- [`RDS_DATABASE.md`](./RDS_DATABASE.md)
- [`../db/rds/DRIFT_NOTE.md`](../db/rds/DRIFT_NOTE.md)
- [`../RTB_TARGET_ARCHITECTURE_AND_MIGRATION.md`](../RTB_TARGET_ARCHITECTURE_AND_MIGRATION.md)
