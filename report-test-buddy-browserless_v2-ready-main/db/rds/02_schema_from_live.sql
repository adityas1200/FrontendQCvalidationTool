-- Applied as rtb_app.
-- Live column order/types/defaults/NOT NULL from Supabase inventory (204 cols, 26 tables).
-- PRIMARY KEYs only. FKs/unique/check/indexes/triggers are in 05_post_load_constraints.sql.
-- Required: psql -v ON_ERROR_STOP=1 -f 02_schema_from_live.sql

-- ========== TABLES ==========

CREATE TABLE public.agent_model_config (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  agent_key text NOT NULL,
  llm_provider_id uuid NULL,
  model text NULL,
  temperature numeric NULL DEFAULT 0.2,
  system_instruction text NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.api_tokens (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  name text NOT NULL,
  token_hash text NOT NULL,
  scopes jsonb NOT NULL DEFAULT '{}'::jsonb,
  last_used_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.brands (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  workstream_id uuid NOT NULL,
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.browser_runtime (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  name text NOT NULL,
  ws_endpoint_secret_ref text NULL,
  provider text NULL,
  extra jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.credential_profiles (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  name text NOT NULL,
  login_url text NULL,
  username text NULL,
  password_secret_ref text NULL,
  extra jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.llm_providers (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  name text NOT NULL,
  kind text NOT NULL,
  base_url text NULL,
  model_default text NULL,
  api_key_secret_ref text NULL,
  extra jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  wrapper_payload_template text NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.note_memory (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scenario_id uuid NULL,
  signature text NOT NULL,
  decision text NOT NULL,
  reason text NULL,
  weight numeric NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.operator_notes (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  test_result_id uuid NULL,
  scenario_id uuid NULL,
  note_type text NOT NULL,
  body text NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.playwright_jobs (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scenario_id uuid NULL,
  prerun_id uuid NULL,
  mode text NOT NULL DEFAULT 'headless'::text,
  status text NOT NULL DEFAULT 'pending'::text,
  live_url text NULL,
  last_event jsonb NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.prerun_scripts (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  report_id uuid NOT NULL,
  name text NOT NULL,
  playwright_code text NULL,
  steps jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.reports (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  brand_id uuid NULL,
  name text NOT NULL,
  url text NOT NULL,
  reference_url text NULL,
  credential_profile_id uuid NULL,
  warehouse_connector_id uuid NULL,
  kpi_config jsonb NOT NULL DEFAULT '{}'::jsonb,
  schedule_cron text NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  workstream_id uuid NOT NULL,
  default_sql_template_id uuid NULL,
  reference_credential_profile_id uuid NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.runs (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scope_type text NOT NULL,
  scope_id uuid NULL,
  trigger_source text NOT NULL DEFAULT 'manual'::text,
  status text NOT NULL DEFAULT 'pending'::text,
  started_at timestamptz NULL DEFAULT now(),
  finished_at timestamptz NULL,
  summary jsonb NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (id)
);

-- Live attnums skip 2 (dropped scenario_id). Create order: id, fe_label, be_column, created_at, updated_at, report_id.
CREATE TABLE public.scenario_filter_key_map (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  fe_label text NOT NULL,
  be_column text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  report_id uuid NOT NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.scenario_filter_matrix (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scenario_id uuid NOT NULL,
  label text NULL,
  filters jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.scenario_versions (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scenario_id uuid NOT NULL,
  version integer NOT NULL,
  title text NULL,
  description text NULL,
  criticality text NULL,
  type text NULL,
  status text NULL,
  deferred boolean NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.scenarios (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  report_id uuid NOT NULL,
  title text NOT NULL,
  description text NULL,
  type text NULL,
  status text NULL DEFAULT 'active'::text,
  created_at timestamptz NOT NULL DEFAULT now(),
  deferred boolean NOT NULL DEFAULT false,
  criticality text NOT NULL DEFAULT 'medium'::text,
  prerun_id uuid NULL,
  reference_url text NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.schedules (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scope_type text NOT NULL,
  scope_id uuid NULL,
  cron text NOT NULL,
  enabled boolean NOT NULL DEFAULT true,
  last_run_at timestamptz NULL,
  next_run_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  comparator text NULL,
  timezone text NOT NULL DEFAULT 'UTC'::text,
  PRIMARY KEY (id)
);

CREATE TABLE public.script_agent_conversations (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  script_id uuid NOT NULL,
  user_id uuid NOT NULL,
  messages jsonb NOT NULL DEFAULT '[]'::jsonb,
  access_denial jsonb NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.script_versions (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  script_id uuid NOT NULL,
  scenario_id uuid NOT NULL,
  version integer NOT NULL,
  playwright_code text NULL,
  assertion_spec jsonb NOT NULL DEFAULT '{}'::jsonb,
  sql_template_id uuid NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.scripts (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scenario_id uuid NOT NULL,
  assertion_spec jsonb NOT NULL DEFAULT '{}'::jsonb,
  playwright_code text NULL,
  sql_template_id uuid NULL,
  sql_filters jsonb NOT NULL DEFAULT '{}'::jsonb,
  debug_status text NULL DEFAULT 'draft'::text,
  created_at timestamptz NOT NULL DEFAULT now(),
  credential_profile_id uuid NULL,
  reference_credential_profile_id uuid NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.sql_templates (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  scope text NOT NULL DEFAULT 'project'::text,
  report_id uuid NULL,
  name text NOT NULL,
  sql_text text NOT NULL,
  parameters jsonb NOT NULL DEFAULT '{}'::jsonb,
  tags text[] NULL DEFAULT ARRAY[]::text[],
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.test_results (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL,
  scenario_id uuid NULL,
  status text NOT NULL,
  expected jsonb NULL,
  actual jsonb NULL,
  diff jsonb NULL,
  screenshot_url text NULL,
  dom_snapshot_url text NULL,
  analysis text NULL,
  severity text NULL,
  rank_score numeric NULL DEFAULT 0,
  healing_proposal jsonb NULL,
  healing_status text NULL DEFAULT 'none'::text,
  created_at timestamptz NOT NULL DEFAULT now(),
  criticality text NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.user_roles (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  role public.app_role NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.warehouse_connectors (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  name text NOT NULL,
  kind text NOT NULL,
  host text NULL,
  port integer NULL,
  account text NULL,
  "database" text NULL,
  "schema" text NULL,
  warehouse text NULL,
  "role" text NULL,
  http_path text NULL,
  auth_method text NULL,
  username text NULL,
  password_secret_ref text NULL,
  token_secret_ref text NULL,
  extra jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

CREATE TABLE public.warehouse_mock (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  table_name text NOT NULL,
  "row" jsonb NOT NULL,
  PRIMARY KEY (id)
);

CREATE TABLE public.workstreams (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id)
);

-- ========== FUNCTIONS (exactly 5; no handle_new_user; no finalize_workstream_child) ==========

CREATE OR REPLACE FUNCTION public.has_role(_user_id uuid, _role public.app_role)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.user_roles WHERE user_id = _user_id AND role = _role
  );
$$;

CREATE OR REPLACE FUNCTION public.snapshot_scenario_version()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
DECLARE
  next_v int;
BEGIN
  SELECT COALESCE(MAX(version), 0) + 1 INTO next_v
  FROM public.scenario_versions
  WHERE scenario_id = NEW.id;
  INSERT INTO public.scenario_versions (
    scenario_id, version, title, description, criticality, type, status, deferred
  ) VALUES (
    NEW.id, next_v, NEW.title, NEW.description, NEW.criticality, NEW.type, NEW.status, NEW.deferred
  );
  RETURN NEW;
END;
$fn$;

CREATE OR REPLACE FUNCTION public.snapshot_script_version()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
DECLARE
  next_v int;
BEGIN
  SELECT COALESCE(MAX(version), 0) + 1 INTO next_v
  FROM public.script_versions
  WHERE script_id = NEW.id;
  INSERT INTO public.script_versions (
    script_id, scenario_id, version, playwright_code, assertion_spec, sql_template_id
  ) VALUES (
    NEW.id, NEW.scenario_id, next_v, NEW.playwright_code, NEW.assertion_spec, NEW.sql_template_id
  );
  RETURN NEW;
END;
$fn$;

-- Live body (counts via jsonb_each). Repo migration 20261014184500 differs (jsonb_object_length).
CREATE OR REPLACE FUNCTION public.finalize_workstream_report(
  p_run_id uuid,
  p_report_id uuid,
  p_add_pass integer,
  p_add_fail integer,
  p_had_error boolean,
  p_error_message text DEFAULT NULL
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  cur public.runs%ROWTYPE;
  s jsonb;
  reports jsonb;
  child_count integer;
  done_count integer;
  failed_count integer;
  errors jsonb;
BEGIN
  SELECT * INTO cur FROM public.runs WHERE id = p_run_id FOR UPDATE;
  IF NOT FOUND OR cur.status <> 'running' THEN RETURN; END IF;

  s := COALESCE(cur.summary, '{}'::jsonb);
  reports := COALESCE(s -> 'reports', '{}'::jsonb);
  IF reports ? p_report_id::text THEN RETURN; END IF; -- already recorded

  reports := reports || jsonb_build_object(p_report_id::text, jsonb_build_object(
    'status', CASE WHEN p_had_error THEN 'error' ELSE 'done' END,
    'pass', COALESCE(p_add_pass, 0),
    'fail', COALESCE(p_add_fail, 0),
    'error', p_error_message
  ));
  child_count := COALESCE((s ->> 'child_count')::integer, 0);
  SELECT count(*), count(*) FILTER (WHERE value ->> 'status' = 'error')
    INTO done_count, failed_count FROM jsonb_each(reports);

  errors := COALESCE(s -> 'errors', '[]'::jsonb);
  IF p_had_error THEN
    errors := errors || jsonb_build_array(COALESCE(p_error_message, 'report error'));
  END IF;

  s := s || jsonb_build_object(
    'pass', COALESCE((s ->> 'pass')::integer, 0) + COALESCE(p_add_pass, 0),
    'fail', COALESCE((s ->> 'fail')::integer, 0) + COALESCE(p_add_fail, 0),
    'total', COALESCE((s ->> 'total')::integer, 0) + COALESCE(p_add_pass, 0) + COALESCE(p_add_fail, 0),
    'done', done_count,
    'failed_reports', failed_count,
    'reports', reports
  );
  IF jsonb_array_length(errors) > 0 THEN s := s || jsonb_build_object('errors', errors); END IF;

  UPDATE public.runs SET
    summary = s,
    status = CASE WHEN child_count > 0 AND done_count >= child_count
      THEN CASE WHEN failed_count > 0 THEN 'failed' ELSE 'completed' END
      ELSE status END,
    finished_at = CASE WHEN child_count > 0 AND done_count >= child_count THEN now() ELSE finished_at END
  WHERE id = p_run_id;
END;
$$;

CREATE OR REPLACE FUNCTION public.merge_script_spec(
  p_id uuid,
  p_patch jsonb,
  p_remove text[] DEFAULT '{}',
  p_fields jsonb DEFAULT '{}'::jsonb
)
RETURNS SETOF public.scripts
LANGUAGE sql
SECURITY INVOKER
SET search_path = public
AS $$
  UPDATE public.scripts SET
    assertion_spec = (COALESCE(assertion_spec, '{}'::jsonb) - COALESCE(p_remove, '{}')) || COALESCE(p_patch, '{}'::jsonb),
    playwright_code = CASE WHEN p_fields ? 'playwright_code' THEN p_fields->>'playwright_code' ELSE playwright_code END,
    debug_status = CASE WHEN p_fields ? 'debug_status' THEN p_fields->>'debug_status' ELSE debug_status END,
    credential_profile_id = CASE WHEN p_fields ? 'credential_profile_id' THEN (p_fields->>'credential_profile_id')::uuid ELSE credential_profile_id END
  WHERE id = p_id
  RETURNING *;
$$;
