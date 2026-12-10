# AWS RDS database (staging / lower) - current state

## Where it is
- AWS account 717998086494, region us-east-1
- RDS instance: galaxy (PostgreSQL 18.3), private - NOT publicly accessible
- Host: galaxy.c2hm4e8qsrgh.us-east-1.rds.amazonaws.com, port 5432, SSL required
- Database: rtb
- App login: rtb_app (owns all tables). Credentials in AWS Secrets Manager secret rtb/staging-db
  (keys: username, password, host, port, dbname, DATABASE_URL). Admin login in rtb/galaxy-master.
  Never write real passwords into the repo.
- Network: only the rtb-lower ECS service can reach it. From a laptop it is reachable only via an
  SSM port-forwarding tunnel to localhost:5433 (being set up).

## How it was built
- Structure copied from LIVE Supabase (production), not from supabase/migrations (which has drifted).
- Scripts in repo, applied in this order: db/rds/00_extensions.sql, 01_public_users.sql,
  02_schema_from_live.sql, 05_post_load_constraints.sql. Verified with verify_columns.sql and
  verify_structure.sql.
- Differences between repo migrations and live are listed in db/rds/DRIFT_NOTE.md.

## Contents
- Extensions: pgcrypto, uuid-ossp
- Enum: app_role ('admin', 'user')
- 27 tables in schema public = 26 copied from Supabase + public.users (new)
- 210 columns total (204 from Supabase + 6 in public.users)
- Constraints: primary keys 27, foreign keys 22, unique 4, check 1
- Indexes: 37
- 5 functions, 2 triggers (scenarios_snapshot, scripts_snapshot)
- ALL TABLES ARE EMPTY - no data has been copied from Supabase.

## Tables (columns)
agent_model_config (6), api_tokens (6), brands (4), browser_runtime (6), credential_profiles (7),
llm_providers (9), note_memory (7), operator_notes (6), playwright_jobs (9), prerun_scripts (6),
reports (13), runs (8), scenario_filter_key_map (6), scenario_filter_matrix (5),
scenario_versions (10), scenarios (11), schedules (10), script_agent_conversations (6),
script_versions (8), scripts (10), sql_templates (8), test_results (16), user_roles (4),
warehouse_connectors (17), warehouse_mock (3), workstreams (3), users (6, new - replaces Supabase auth.users)

## Not in this database (Supabase-only)
- Supabase Auth (auth.users, sessions). public.users was created to hold users later.
- handle_new_user signup trigger (gave new users role 'user') - backend must do this later.
- pg_cron jobs, Supabase storage (bucket was empty), Vault, realtime.
- 8 foreign keys that exist only in repo migrations (listed in DRIFT_NOTE.md).

## Functions and triggers
Functions (from `db/rds/02_schema_from_live.sql`):
- `public.has_role`
- `public.snapshot_scenario_version`
- `public.snapshot_script_version`
- `public.finalize_workstream_report`
- `public.merge_script_spec`

Triggers (from `db/rds/05_post_load_constraints.sql`):
- `scenarios_snapshot` → `public.snapshot_scenario_version()`
- `scripts_snapshot` → `public.snapshot_script_version()`

## Rules for changes
- No direct edits on RDS. Every change = a new numbered SQL file in db/rds/migrations/ reviewed
  in Git, then applied to staging.
- Production stays on Supabase until staging is proven.
