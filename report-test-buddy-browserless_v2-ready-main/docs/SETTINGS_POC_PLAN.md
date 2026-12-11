# Settings (`/settings`) — POC plan

**Status:** DONE locally (`:55432` only). All 8 Settings tabs migrated in RTB (`migrated: true`). Warehouse **Test connection** remains disabled (“Not migrated yet”).  
**Rules:** local postgres:18 `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS; no commit; no secrets.  
**Related:** [`SCREEN_MIGRATION_ORDER.md`](./SCREEN_MIGRATION_ORDER.md) Batch 6, [`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md) §1.4, [`TESTS_AND_RUNS_ACTIONS_POC_PLAN.md`](./TESTS_AND_RUNS_ACTIONS_POC_PLAN.md) (audit pattern).

Default `VITE_AUTH_MODE=supabase` stays unchanged. RTB keeps supabase mode paths intact.

### Approved amendments

| # | Rule |
|---|---|
| A1 | No masked / last-4 display (not even of ref names). Return only `has_*_secret` booleans. |
| A2 | Never `SELECT *`. Explicit column allowlists in every query and response model. |
| A3 | Treat `extra`, `wrapper_payload_template`, header maps as possibly secret. Allowlist non-secret keys; drop secret-pattern keys → `has_*`. PATCH merges server-side; explicit `clear_*_secret` audited. |
| A4 | Settings validation: `{error:"validation_failed", fields:[names only]}` — never echo input. Do not log request bodies. |
| A5 | `api_tokens` (6b): `secrets.token_urlsafe(32)`; hash byte-identical to trigger-run; keep scopes JSON shape. |
| A6 | Before DELETE (6b): FK report + `GET .../{id}/delete-preview`; RESTRICT → 409 `in_use`. |
| A7 | `agent_model_config` upsert: UNIQUE(`agent_key`) exists → `ON CONFLICT`. Validate `provider_id` in `llm_providers` else 400. Do not add constraint without calling it out as 0003. |
| A8 | Global schedules: reuse screen-schedule validators (cron, scope). `scope_id` must exist for `scope_type` else 400. **Scheduler not migrated — nothing fires in rtb mode yet.** |
| A9 | Org tab: reuse existing workstream endpoints; no duplicate routes. |
| A10 | Audit meta on PATCH: changed field names + `secret_changed` / `secret_cleared` booleans only. |
| A11 | **Intentional parity difference:** warehouse edit form no longer preloads password/PEM (6b). |
| A12 | See **Findings for Mayank** below. |

---

## 1. Routes and sub-tabs

| Item | Detail |
|---|---|
| Path | `/settings` |
| Page | `src/pages/Settings.tsx` (single file; no child Settings components) |
| Nav | `rtbMigration.ts`: Settings, `adminOnly: true`, **`migrated: false`** |
| Gate | `ProtectedRoute adminOnly` → non-admin **No access**; unauth → `/auth` |
| RTB today | `App.tsx` RtbRoutes → `<NotMigrated />` |
| Deep links | Reports / ScenarioDetail open `/settings?tab=creds\|warehouse` |

### Sub-tabs (`?tab=`, default `llm`)

| Tab | Label | Tables / focus |
|---|---|---|
| `llm` | LLM Providers | `llm_providers` |
| `agents` | Agent Models | `agent_model_config` (+ list `llm_providers`) |
| `warehouse` | Warehouses | `warehouse_connectors` + **Test connection** |
| `creds` | Screen Credentials | `credential_profiles` |
| `browser` | Browser Runtime | `browser_runtime` |
| `schedule` | Schedules | `schedules` (+ `workstreams`/`reports` for bind) |
| `api` | External Triggers | `api_tokens` (+ `workstreams`/`reports` for scope) |
| `org` | Reports | `workstreams` (**business** table, not §1.4 admin secrets) |

**Scope proposal:** migrate all eight tabs under `/settings`. Org/`workstreams` already has Screens APIs — Settings Org can call existing workstream list/create or stay a thin admin UI over the same endpoints. Schedules tab is a **global** list/add (weaker than ReportDetail: no enable/delete/timezone); reuse `/api/v1/screens/{id}/schedules` patterns or add admin global list.

---

## 2. Every Supabase call / invoke (file:line) + VIEW / WRITE / ACTION

**ACTION** = Deno `invokeFunction` → stays **“Not migrated yet”** this batch (button disabled + tooltip in rtb until a later warehouse/worker batch).

### LLM — `llm_providers`

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:64` | `.from("llm_providers").select("*")` |
| WRITE | `Settings.tsx:77–80` | `.insert({ name, kind, base_url, model_default, api_key_secret_ref, wrapper_payload_template, extra })` |
| VIEW | `Settings.tsx:124` | same select (AgentsTab) |

No update/delete UI today.

### Agent models — `agent_model_config`

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:123` | `.select("*")` |
| WRITE | `Settings.tsx:127` | `.update(patch).eq("id", …)` |
| WRITE | `Settings.tsx:128` | `.insert({ agent_key, …patch })` |

Hard-coded agent keys (`:26`): scrape, scenarios, scripts, warehouse, orchestrate, analyze, heal.

### Warehouses — `warehouse_connectors`

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:162` | `.select("*")` |
| WRITE | `Settings.tsx:246` | `.update(payload)` |
| WRITE | `Settings.tsx:250` | `.insert(payload)` |
| WRITE | `Settings.tsx:449` | `.delete().eq("id", …)` |
| **ACTION** | `Settings.tsx:276` → `snowflakeAuth.ts:79–80` | `testWarehouseConnectivity(payload)` → `invokeFunction("test-warehouse-connectivity", { connector })` |
| **ACTION** | `Settings.tsx:294` | `invokeFunction("test-warehouse-connectivity", { connector_id })` |

### Credentials — `credential_profiles`

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:468` | `.select("*")` |
| WRITE | `Settings.tsx:499` / `:503` | update / insert |
| WRITE | `Settings.tsx:513` | delete |

### Browser — `browser_runtime`

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:572` | `.select("*")` |
| WRITE | `Settings.tsx:575` | `.insert({ name, provider, ws_endpoint_secret_ref })` |

No edit/delete/test.

### Schedules — `schedules` (+ bind helpers)

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:595` | `.from("schedules").select("*")` |
| VIEW | `Settings.tsx:596–597` | `workstreams` / `reports` `id,name` |
| WRITE | `Settings.tsx:604` | `.insert({ scope_type, scope_id, cron, enabled: true })` |

### API tokens — `api_tokens`

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:634` | `.select("*")` |
| VIEW | `Settings.tsx:635–636` | workstreams / reports for scope |
| WRITE | `Settings.tsx:643–647` | client SHA-256 → `.insert({ name, token_hash, scopes })` |

**No revoke/delete UI today** — plan adds server-side revoke.

### Org — `workstreams`

| Kind | file:line | Call |
|---|---|---|
| VIEW | `Settings.tsx:693` | `.select("*")` |
| WRITE | `Settings.tsx:695` | `.insert({ name })` |

### Out of Settings (consumers; not this page’s migrate surface)

| Table | Consumer | Notes |
|---|---|---|
| `credential_profiles` / `warehouse_connectors` | Reports, ScenarioDetail (supabase) | Bind dropdowns; RTB already uses sanitized `GET /api/v1/screens/options` |
| `schedules` | ReportDetail, `deleteEntities`, `schedule-tick` | Screen-scoped CRUD already partially on Python |
| `agent_model_config` | `_shared/llm.ts` `callAgent` (service role) | Server-only; FE non-admin never reads |
| `api_tokens` | `trigger-run` | Hash match + `last_used_at` — **ACTION** stays Deno until trigger migrates |
| `llm_providers` | **not** read by live LLM path | Runtime uses `ANTHROPIC_API_KEY` env |
| `browser_runtime` | no `.from` in workers found | Comment-only in scrape |

---

## 3. Access (§1.4)

All of: `api_tokens`, `credential_profiles`, `llm_providers`, `warehouse_connectors`, `browser_runtime`, `agent_model_config`, `schedules` → **admin-only** in BFF (`require_admin`).  
Non-admin → API **403** `{error: admin_required}`; UI → existing **No access** (`ProtectedRoute`).

### Non-admin needs today

| Need | Today | Proposal |
|---|---|---|
| Bind credential / warehouse on Screens | RTB: `GET /api/v1/screens/options` (`id`, `name`, `username` / `kind` only) | **Keep** — safe read-only for any authenticated user; **no** secret refs |
| Agent model / LLM / browser / tokens | Settings only (admin RLS) | **No** non-admin FE endpoint |
| `agent_model_config` for agents | Service-role in Deno | Stay server-side when workers move; never expose to browser |

---

## 4. Secrets policy

### Where real secrets live today

| Secret | Resolution today | In DB? |
|---|---|---|
| Anthropic / Magentic LLM key | `ANTHROPIC_API_KEY` (+ base URL / model) **env** | `llm_providers.api_key_secret_ref` is a **name**; live path ignores DB key |
| Snowflake password / token | `resolveSnowflakeSecret` → `Deno.env.get(ref) ?? literal` | Often **literal** stored in `password_secret_ref` / PEM in `extra` (bad but current) |
| MSTR password | `Deno.env.get(ref) ?? ref` in playwright-runtime | `credential_profiles.password_secret_ref` name or literal |
| Browserless WS | env name e.g. `BROWSER_WS_ENDPOINT` | `browser_runtime.ws_endpoint_secret_ref` |
| AWS Secrets Manager | Documented for RDS staging DB URL — **not** wired as the store for these Settings refs yet | Do **not** move secrets into Postgres |

### API / UI contract (this batch)

| Field | GET response | PUT/PATCH/POST |
|---|---|---|
| `*_secret_ref`, PEM, passphrase, raw passwords, `token_hash` | **Never** return secret values or ref names (A1). Only `has_password_secret` / `has_api_key_secret` / `has_token_secret` / `has_ws_secret` (and `has_*` from scrubbed `extra`). | Write-only: omit / null = leave unchanged; non-empty string = set new ref/value; explicit `clear_*_secret` clears |
| Edit forms | Do **not** preload password/PEM into inputs (change vs today for warehouse) | Explicit “set new secret” fields |
| Audit `meta` | ids, names, lengths, flags only — **no** secret strings |

Do not copy secrets into new DB columns.

---

## 5. `api_tokens`

| Step | Today | Plan |
|---|---|---|
| Create | FE generates UUID×2 string; SHA-256 in browser; inserts `token_hash` + `scopes` | **Server** generates token + hash; response returns **plaintext once** `{ token, id, name, scopes }`; never again |
| List | name, scopes, `last_used_at` | Same; never `token_hash` |
| Show once | Banner “will not be shown again” (`Settings.tsx:680–684`) | Keep |
| Revoke | **Missing** | `DELETE /api/v1/settings/api-tokens/{id}` (admin); row deleted |
| Consume | `trigger-run` hashes Bearer and matches | Unchanged this batch (ACTION) |

---

## 6. Validation, last-write-wins, audit

| Area | Limits (proposed; align with Screens NAME_MAX / URL_MAX patterns) |
|---|---|
| Names | required; trim; max ~200 |
| URLs (`login_url`, `base_url`, host-ish) | http(s) validation where applicable; max length |
| Cron | non-empty; max 200 (match screen schedules) |
| JSON `extra` / headers | parseable JSON; size cap (e.g. 32 KiB) |
| Model / agent_key | allowlist for agent_key = today’s 7 keys |
| Concurrency | **last-write-wins** (no If-Match; same as Screens) |

**Audit** (`admin_audit_log`, already on Alembic 0002):

- `target_type` = table name (`llm_providers`, `warehouse_connectors`, …)
- `target_id` = row uuid
- `action` e.g. `settings.llm.create`, `settings.token.revoke`
- `meta`: no secrets; may include `name`, `kind`, `has_secret` flags

---

## 7. Empty-DB behaviour

| Tab | Today | Plan |
|---|---|---|
| Most lists | Blank under Add form (no “empty” copy) | Keep parity (optional short empty hint OK if product wants; default = match today) |
| Agents | Always 7 cards even with 0 rows | Keep |
| Warehouses / creds / tokens | Empty list | Keep |

---

## 8. Proposed `/api/v1` surface (all `require_admin` + CSRF on writes)

| Method | Path | Notes |
|---|---|---|
| GET/POST | `/api/v1/settings/llm-providers` | list sanitized; create |
| GET/PATCH | `/api/v1/settings/agent-models` | list + upsert by `agent_key` |
| GET/POST | `/api/v1/settings/warehouse-connectors` | sanitized list; create |
| PATCH/DELETE | `/api/v1/settings/warehouse-connectors/{id}` | write-only secrets |
| GET/POST/PATCH/DELETE | `/api/v1/settings/credential-profiles` | same pattern |
| GET/POST | `/api/v1/settings/browser-runtimes` | |
| GET/POST | `/api/v1/settings/schedules` | global list/add; optional later enable/delete |
| GET/POST | `/api/v1/settings/api-tokens` | POST returns token once |
| DELETE | `/api/v1/settings/api-tokens/{id}` | revoke |
| — | warehouse **Test** | **Not migrated** (keep ACTION disabled in rtb) |

Reuse: `GET /api/v1/screens/options` for non-admin bind; existing screen schedule routes for ReportDetail.

FE: mark Settings `migrated: true`; wire tabs to `src/api/settings.ts`; disable Test connection + any Deno-only control with “Not migrated yet”.

---

## 9. Tests (local `rtb_test` `:55432`)

| Case | Assert |
|---|---|
| Authz matrix | Unauth 401; user **403** on every settings endpoint; admin 2xx; CSRF on writes |
| No secrets in any response | Fixture with fake password/PEM/hash → GET bodies contain no plaintext / no `password_hash` / no raw token |
| Write-only secrets | PATCH with omit leaves stored ref; PATCH with value updates; GET never echoes value |
| Token once | POST returns `token`; subsequent GET list has no token / no hash |
| Revoke | DELETE then trigger-style lookup would miss (unit on DB row gone) |
| Audit | `target_type` = table; meta scrubbed |
| Empty DB | list endpoints `[]` / agents still return 7 keys with null config |
| Parity | Field sets match today’s UI columns (minus secret leak) |
| FE | Source test: rtb Settings uses `/api/v1/settings`; test-warehouse invoke gated |

Regression: full pytest + vitest (0 new failures vs known 20).

---

## 10. Seed (local only)

- Fake LLM provider with `api_key_secret_ref: "FAKE_OPENAI_KEY"` (env name only).
- One warehouse connector with **ref name** `FAKE_SNOWFLAKE_PASSWORD` (not a real password).
- One credential profile with ref `FAKE_MSTR_PASSWORD`, fake login URL.
- One browser runtime `BROWSER_WS_ENDPOINT`.
- Optional agent_model_config rows pointing at fake provider.
- **No** real tokens/passwords in seed; no commit of secrets.

---

## 11. Alembic `0003`

**Likely none required** for masking (API-only) or revoke (DELETE row).

Add **`0003`** only if implementation introduces a new column/table (e.g. `api_tokens.revoked_at`, `*_secret_last4`). If so: upgrade + downgrade SQL; list for later RDS apply. Prefer no schema change unless product requires revoke soft-delete.

---

## 12. Side note — `public/patch-*` (unchanged)

| File | What it is |
|---|---|
| `public/patch-pcc-territory-5.js` | Browser one-off: sets `window.__patchPccTerritory5(sb)` to rewrite stored Playwright scripts from version stamp `2026-12-03.4` → `2026-12-03.5` (Territory scoring / Region→Territory settle) and insert new `scripts` rows with QA URL swap |
| `public/patch-to-2026-12-03.5.mjs` | Same patch logic as a **Deno CLI** script (Supabase JS client + `SUPABASE_*` env + access token); prints JSON results |

**Who/what created them:** Untracked (`git status ??`); filesystem timestamps **2026-12-03 ~20:26**. Manual ops/hotfix artifacts for PCC brand scripts — **not** referenced by `src/`, `index.html`, vite, or nginx. **App does not use them at runtime.** Do not change in this batch.

---

## 13. Approval gate

**Approved** (with A1–A12). Implement 6a first; wait for approval before 6b.  
**Out of this batch:** `test-warehouse-connectivity`, `trigger-run` / schedule-tick workers, moving secrets into AWS SM.

---

## 14. Intentional parity difference (A11)

The warehouse edit form **no longer preloads** password / PEM / passphrase into inputs. Operators set a new secret explicitly (write-only). Today’s supabase UI still preloads those fields; RTB deliberately does not.

---

## 15. Findings for Mayank (A12)

**Today:** several Settings tables store **literal secrets** (or secret-shaped strings) in Postgres columns and JSON, not only env-name refs:

| Location | What shows up in practice |
|---|---|
| `warehouse_connectors.password_secret_ref` / `token_secret_ref` | Often a **literal password/token**, because workers resolve `Deno.env.get(ref) ?? literal` |
| `warehouse_connectors.extra` | PEM / passphrase / private key material under keys like `private_key_pem` |
| `credential_profiles.password_secret_ref` | Env name **or** literal password |
| `llm_providers.api_key_secret_ref` | Usually an env name; live LLM path still uses process env |
| `browser_runtime.ws_endpoint_secret_ref` | Env name or literal WS URL |
| `api_tokens.token_hash` | Hash only (OK); plaintext never re-readable |

**Recommendation (later batch, not 6a/6b):** move real secret values to **AWS Secrets Manager** (or equivalent); keep only SM ARNs / names in DB; scrub `extra` of secret keys at write time; rotate anything currently stored as literal. Until then, BFF returns only `has_*` flags and never echoes refs or values.
