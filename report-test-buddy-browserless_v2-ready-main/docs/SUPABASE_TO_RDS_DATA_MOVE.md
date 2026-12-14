# Supabase → RDS data move — plan only (not used for upper)

**Status (2026-12-14):** Mayank decided the upper environment starts with **only the data
already in RDS**. No Supabase data is loaded. This document keeps the plan in case a move is
needed later. No scripts exist for it; nothing here has been run.

## Scope

- Copy: the 25 app tables in `public` (list in `db/rds/02_schema_from_live.sql`) plus
  Supabase `auth.users` → RTB `public.users`.
- Do not copy: `auth.*` internals (sessions, refresh tokens), `storage.*`, or the RDS-only
  tables (`sessions`, `admin_audit_log`, `worker_jobs`, `credential_login_locks`).

## Steps

1. **Export from Supabase (read-only).** In one `REPEATABLE READ READ ONLY` transaction,
   `\copy` each table to CSV using explicit column lists taken from `02_schema_from_live.sql`,
   plus a `source_counts.csv` with `count(*)` per table from the same snapshot.
   For users: `id, lower(trim(email)), encrypted_password, email_confirmed_at, created_at,
   updated_at, banned_until` from `auth.users` where `email IS NOT NULL AND deleted_at IS NULL`.
2. **Stage into RDS.** Create schema `rtb_import` with tables `LIKE public.<t>` (no keys,
   FKs or triggers) and load the CSVs there. `public` is not touched.
3. **Read-only pre-check.** Stop if any blocking finding:
   - staged count ≠ export count, per table;
   - id conflicts per table (same id in `public` with different content; identical rows
     count as "already present" so a re-run is safe);
   - users by **email**: duplicate `lower(email)` inside the export, an email already in RDS
     under a different id, an id already in RDS with a different email;
   - natural-key duplicates against existing RDS rows: workstream name; workstream + report
     name; workstream + report + scenario title (case-insensitive, trimmed);
   - other unique keys: `agent_model_config.agent_key`, `scenario_filter_key_map
     (report_id, fe_label)`, `user_roles (user_id, role)`, `script_agent_conversations
     (script_id, user_id)`;
   - FK orphans (staged FK value found in neither the export nor RDS) for the 22 FKs in
     `db/rds/05_post_load_constraints.sql`.

   Information only, not blocking: count of `test_results` with a non-null `screenshot_url`
   (split `runs/…` vs other); env-var names used in `*_secret_ref` columns; users with no
   password hash; banned users; config rows (connectors, credential profiles, LLM
   providers, templates) whose name already exists in RDS.
4. **Load in one transaction**, only if the pre-check is clean (the load re-runs it as a gate):
   - `INSERT … SELECT … ON CONFLICT (id) DO NOTHING` in FK order;
   - disable the `scenarios_snapshot` / `scripts_snapshot` triggers during the load,
     otherwise every copied scenario/script creates an extra version row;
   - `reports` ↔ `sql_templates` reference each other: insert reports with
     `default_sql_template_id = NULL`, then templates, then set the default;
   - users: `password_hash = encrypted_password` (Supabase stores `$2a$` bcrypt, which RTB's
     bcrypt check reads), `is_active = false` if banned;
   - record before/after counts per table.
5. **Verify (read-only):** before/after/added per table; every staged id present in `public`
   (users by id and email).
6. **Clean up:** drop `rtb_import`; delete the local export folder.

## Secrets in the export

- `auth_users.csv` contains **password hashes**. The `*_secret_ref` columns in
  `credential_profiles`, `warehouse_connectors`, `browser_runtime` and `llm_providers` can
  contain **plaintext passwords** (see below).
- Keep the whole export folder in `%TEMP%` only — never in the repo, OneDrive, chat or a
  ticket — and delete it right after the load.

## Encryption check (done 2026-12-14)

There is no encryption key or scheme to carry over. Each `*_secret_ref` column holds either
an environment-variable **name** or the **literal secret**, in plaintext, in both Supabase
and RDS:

| Column | Deno | Python | Same? |
|---|---|---|---|
| `warehouse_connectors.password_secret_ref` / `token_secret_ref` | `_shared/snowflake-auth.ts:12-22` | `credentials/resolve.py:13-35` | Yes |
| `credential_profiles.password_secret_ref` (MSTR) | `playwright-runtime/index.ts:509-510`: env var if set, else the literal | `credentials/resolve.py` `resolve_mstr_secret`: same rule (fixed 2026-12-14; before that an env-name-looking value with no env var was an error) | Yes |
| `llm_providers.api_key_secret_ref` | not read; key comes from `ANTHROPIC_API_KEY` (`_shared/llm.ts:213`) | not read; `llm/client.py:91` | Yes (unused) |

## Screenshots

Deno never uploads screenshots to Supabase Storage (`playwright-runtime` returns base64;
there is no `storage.from(...)` in `supabase/functions`), so there are probably no files to
move. Rows with a Supabase URL in `screenshot_url` show as `screenshot_expired` in RTB
(`test_results/screenshot.py:43-46` only serves S3 keys starting with `runs/`). If files
did exist, they would go to `runs/{run_id}/scenarios/{scenario_id}/{result_id}.png` with
`screenshot_url` rewritten to that key.
