# RTB staging migration: Supabase -> AWS RDS

## Goal
Move the RTB "lower" (staging) environment from Supabase to a private AWS RDS PostgreSQL.
Production stays on Supabase. Live Supabase is the source of truth; the repo's
supabase/migrations have drifted from it and must NOT be used to build RDS.

## AWS (already done, do NOT recreate)
- Account 717998086494, region us-east-1, ECS cluster "default".
- RDS instance "galaxy": PostgreSQL 18.3, private (not publicly accessible), db.t4g.micro.
- Database "rtb", app login "rtb_app" (owns all objects).
- RDS security group rtb-rds-staging-sg allows port 5432 only from the rtb-lower ECS task SG.
- Secrets Manager: rtb/galaxy-master (admin) and rtb/staging-db (rtb_app login + DATABASE_URL
  with sslmode=require). Never print secret values.
- Schema applied from db/rds: 26 tables copied from live Supabase + public.users, 5 functions,
  2 triggers, 37 indexes, constraints: check=1, foreign keys=22, primary keys=27, unique=4.
- ALL TABLES ARE EMPTY. No data was copied.
- Not migrated: Supabase auth, the handle_new_user signup trigger, pg_cron jobs, storage (empty).

## Repo state (this branch, fresh from main)
- db/rds/ restored and committed: 00_extensions, 01_public_users, 02_schema_from_live,
  05_post_load_constraints (22 FKs), verify_columns, verify_structure, README, DRIFT_NOTE.
- DRIFT_NOTE lists repo vs live differences (8 repo-only FKs, scenarios.reference_url missing
  in repo, scripts.updated_at only in repo, script_agent_conversations not in repo migrations,
  finalize_workstream_report body differs, finalize_workstream_child only in repo).

## Network facts
- Developer laptop is on a corporate network: no direct internet, HTTP proxy
  http://10.185.190.10:8080 only, port 5432 to the internet is blocked.
- So the laptop can reach RDS only through an AWS SSM Session Manager tunnel to localhost:5433
  (planned, not built yet). AWS CLI v2 + Session Manager plugin are installed; SSO sign-in in progress.
- Containers are built with Podman/Docker using proxy build args.

## Task now: backend connection + test endpoint (plan first, wait for approval)
1. supabase/functions/_shared/pg.ts and _shared/db.ts: Postgres client used ONLY when
   DB_BACKEND=rds, connecting with DATABASE_URL.
   - Verify the RDS certificate using AWS global-bundle.pem baked into the backend image.
   - For localhost/127.0.0.1 only (SSM tunnel): verify the CA but skip the hostname check.
   - Never use rejectUnauthorized:false.
2. supabase/functions/db-smoke/index.ts:
   - Requires "Authorization: Bearer <DB_SMOKE_TOKEN>"; compare in constant time.
   - If DB_SMOKE_TOKEN is unset or empty, return 503 for every request.
   - Wrong/missing token -> 401.
   - Success -> JSON with db_backend, server_version, and row counts per table (no row data).
   - Do NOT accept SUPABASE_SERVICE_ROLE_KEY or SCHEDULE_TICK_SECRET as the token.
3. Register db-smoke in backend/server.ts. Add DATABASE_URL, DB_BACKEND, DB_SMOKE_TOKEN
   (empty placeholders) to .env.example.
4. Backend Dockerfile: download global-bundle.pem from
   https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem and cache the Postgres
   driver at build time (build uses the corporate proxy via build args).
5. When DB_BACKEND is unset, behaviour must be exactly as today (Supabase). No other handler changes.

## Rules
- Show a plan listing every file you will create/change before editing.
- AWS CLI: read-only commands only (describe/list/get). Ask before anything that creates,
  changes or deletes AWS resources. Never print secrets.
- Do not touch Supabase (no Lovable fixes, no migrations against production).
- Do not change db/rds without approval.
