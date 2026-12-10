# SQL Templates POC — FastAPI + RDS + cookie auth (no Supabase)

**Status:** approved 2026-12-09; implement locally only.  
**Do not** apply migrations or data to AWS RDS. **Do not** change AWS.  
**Related:** [`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md) §1.4, [`PYTHON_RDS_REWRITE_PLAN.md`](./PYTHON_RDS_REWRITE_PLAN.md).

## Goal

Prove one vertical end-to-end **without Supabase**: login (cookie session) + SQL Templates CRUD against Postgres via `backend_py`, gated by `VITE_AUTH_MODE=rtb`.

When `VITE_AUTH_MODE` is unset or `supabase`, the SPA behaves **exactly as today**.

## `sql_templates` on RDS — what we found

From `db/rds/02_schema_from_live.sql` + `05_post_load_constraints.sql` (live-shaped staging schema):

| Concern | Finding |
|---|---|
| Columns | `id`, `scope`, `report_id`, `name`, `sql_text`, `parameters`, `tags`, `created_at` |
| Defaults | `id=gen_random_uuid()`, `scope='project'`, `parameters='{}'`, `tags=[]`, `created_at=now()` |
| `created_by` | **Absent** — nothing to set in Python |
| `updated_at` | **Absent** — nothing to set in Python |
| `auth.uid()` / RLS triggers | **None** on this table (RLS lived only on Supabase; RDS has no RLS) |
| Triggers | Only `scenarios_snapshot` / `scripts_snapshot` — **not** on `sql_templates` |
| FKs **from** templates | `report_id` → `reports(id)` **ON DELETE CASCADE** |
| FKs **to** templates | `reports.default_sql_template_id` **ON DELETE SET NULL**; `scripts.sql_template_id` **ON DELETE SET NULL** |

Python relies on DB defaults for `id` / `created_at` / `parameters` / `tags`, sets `scope`/`report_id`/`name`/`sql_text` explicitly, and does **not** invent `created_by` / `updated_at`.

Deletes succeed when a template is referenced: referencing FKs are **SET NULL**. The API exposes `used_by` (and `GET …/usage`) so the UI can warn before delete.

## Feature flag

| Env | Behaviour |
|---|---|
| `VITE_AUTH_MODE=supabase` (default) | Unchanged Supabase Auth + PostgREST |
| `VITE_AUTH_MODE=rtb` | Cookie `AuthContext` via `/api/v1/auth/*`; `/auth` + `/sql-templates` use Python API; **every other route** renders “Not migrated yet”; **zero** `*.supabase.co` requests (runtime guard) |

## HTTP surface (`backend_py`)

Error body: `{ "error": "<code>" }`.

| Method | Path | Auth | CSRF | Notes |
|---|---|---|---|---|
| POST | `/api/v1/auth/login` | public | yes | Cookie `rtb_session` |
| GET | `/api/v1/auth/me` | session | no | Roles from `user_roles` |
| POST | `/api/v1/auth/logout` | session | yes | |
| GET | `/api/v1/sql-templates?limit=&offset=` | session | no | `limit` default **200**, max **500**; includes `used_by` |
| GET | `/api/v1/sql-templates/{id}/usage` | session | no | `{ id, used_by, reports, scripts }` |
| POST | `/api/v1/sql-templates` | session | yes | Input limits below |
| PATCH | `/api/v1/sql-templates/{id}` | session | yes | Validate **merged** row |
| DELETE | `/api/v1/sql-templates/{id}` | session | yes | SET NULL on refs; no 409 |
| GET | `/api/v1/reports/options` | session | no | `{ "items": [{ "id", "name" }] }` |

**Input limits** (else `400` `{ "error": "invalid_input" }`): `name` 1–200 chars; `sql_text` ≤ 100 KB (UTF-8); `tags` ≤ 50; `parameters` must be a JSON **object** when present.

**Authz (§1.4):** any **authenticated** user.

**Startup:** refuses `DATABASE_URL` that points at Supabase.

**`create-admin`:** `--email` + interactive password (or env); inserts `users` + `user_roles` (`admin`) in one transaction.

## Frontend

- `src/api/client.ts` — cookie + `X-RTB-Request: 1` on mutating methods.
- Sql Templates UI shows **used by N** and confirms before delete.
- Vite proxies `/api` → `VITE_PYTHON_API_URL` (default `http://127.0.0.1:8100`).

## Tests & seed

- Local **postgres:18** only (port **≠ 5433**).
- Auth matrix + scope validation + **SET NULL on delete** (not 409).
- Input-limit tests → `invalid_input`.
- Seed: 2 reports + 3 templates; refuses non-local hosts.
- Cleanup helper (manual): `backend_py/scripts/cleanup_poc.sql` — shows counts then `COMMIT`; **do not auto-run**.

## AWS ALB note

On the **same domain** as the frontend, route **only `/api/*`** to the Python target group (so `rtb_session` is first-party). Do **not** send the SPA or `/functions/v1` to Python.

## Run against RDS (optional lower smoke — not default)

Use only when explicitly testing the SSM tunnel. **Never** point pytest or the seed at this URL.

1. Open tunnel: `127.0.0.1:5433` → galaxy RDS `5432`.
2. Set `DATABASE_URL` to the staging app URL with host `127.0.0.1` port `5433`.
3. Set `RDS_CA_BUNDLE` to the AWS `global-bundle.pem` path (TLS **verify-ca** on loopback; hostname check skipped).
4. Scope: **Project / SQL Templates POC only** — do not apply Alembic or seed to RDS unless separately approved; prefer read-only smoke or approved writes.
5. Backend still refuses Supabase URLs; it does **not** refuse `:5433` (that guard is for tests/seed).

## Local demo commands

```powershell
# Terminal A — API (after create-admin + seed)
cd backend_py
$env:DATABASE_URL = "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb"
$env:COOKIE_SECURE = "false"
$env:RDS_CA_BUNDLE = ""
uvicorn rtb_backend.main:app --reload --host 127.0.0.1 --port 8100

# Terminal B — UI
$env:VITE_AUTH_MODE = "rtb"
$env:VITE_PYTHON_API_URL = "http://127.0.0.1:8100"
npm run dev
```

Open: **http://127.0.0.1:8080/auth**

## Out of scope

- Applying Alembic / seed to RDS galaxy without approval.
- Migrating ScenarioDetail / Reports bind UIs.
- Deno agents, Storage, Realtime.
