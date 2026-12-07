-- Applied as rtb_app AFTER data load.
-- Required: psql -v ON_ERROR_STOP=1 -f 05_post_load_constraints.sql

-- ========== FOREIGN KEYS (live names; user_roles -> public.users) ==========

ALTER TABLE public.brands
  ADD CONSTRAINT brands_workstream_id_fkey
  FOREIGN KEY (workstream_id) REFERENCES public.workstreams(id) ON DELETE CASCADE;

ALTER TABLE public.agent_model_config
  ADD CONSTRAINT agent_model_config_llm_provider_id_fkey
  FOREIGN KEY (llm_provider_id) REFERENCES public.llm_providers(id) ON DELETE SET NULL;

ALTER TABLE public.reports
  ADD CONSTRAINT reports_brand_id_fkey
  FOREIGN KEY (brand_id) REFERENCES public.brands(id) ON DELETE CASCADE;

ALTER TABLE public.reports
  ADD CONSTRAINT reports_credential_profile_id_fkey
  FOREIGN KEY (credential_profile_id) REFERENCES public.credential_profiles(id) ON DELETE SET NULL;

ALTER TABLE public.reports
  ADD CONSTRAINT reports_warehouse_connector_id_fkey
  FOREIGN KEY (warehouse_connector_id) REFERENCES public.warehouse_connectors(id) ON DELETE SET NULL;

ALTER TABLE public.reports
  ADD CONSTRAINT reports_workstream_id_fkey
  FOREIGN KEY (workstream_id) REFERENCES public.workstreams(id) ON DELETE CASCADE;

ALTER TABLE public.reports
  ADD CONSTRAINT reports_default_sql_template_id_fkey
  FOREIGN KEY (default_sql_template_id) REFERENCES public.sql_templates(id) ON DELETE SET NULL;

ALTER TABLE public.reports
  ADD CONSTRAINT reports_reference_credential_profile_id_fkey
  FOREIGN KEY (reference_credential_profile_id) REFERENCES public.credential_profiles(id) ON DELETE SET NULL;

ALTER TABLE public.scenarios
  ADD CONSTRAINT scenarios_report_id_fkey
  FOREIGN KEY (report_id) REFERENCES public.reports(id) ON DELETE CASCADE;

ALTER TABLE public.sql_templates
  ADD CONSTRAINT sql_templates_report_id_fkey
  FOREIGN KEY (report_id) REFERENCES public.reports(id) ON DELETE CASCADE;

ALTER TABLE public.scripts
  ADD CONSTRAINT scripts_scenario_id_fkey
  FOREIGN KEY (scenario_id) REFERENCES public.scenarios(id) ON DELETE CASCADE;

ALTER TABLE public.scripts
  ADD CONSTRAINT scripts_sql_template_id_fkey
  FOREIGN KEY (sql_template_id) REFERENCES public.sql_templates(id) ON DELETE SET NULL;

ALTER TABLE public.scripts
  ADD CONSTRAINT scripts_credential_profile_id_fkey
  FOREIGN KEY (credential_profile_id) REFERENCES public.credential_profiles(id) ON DELETE SET NULL;

ALTER TABLE public.scripts
  ADD CONSTRAINT scripts_reference_credential_profile_id_fkey
  FOREIGN KEY (reference_credential_profile_id) REFERENCES public.credential_profiles(id) ON DELETE SET NULL;

ALTER TABLE public.test_results
  ADD CONSTRAINT test_results_run_id_fkey
  FOREIGN KEY (run_id) REFERENCES public.runs(id) ON DELETE CASCADE;

ALTER TABLE public.test_results
  ADD CONSTRAINT test_results_scenario_id_fkey
  FOREIGN KEY (scenario_id) REFERENCES public.scenarios(id) ON DELETE CASCADE;

ALTER TABLE public.operator_notes
  ADD CONSTRAINT operator_notes_test_result_id_fkey
  FOREIGN KEY (test_result_id) REFERENCES public.test_results(id) ON DELETE CASCADE;

ALTER TABLE public.operator_notes
  ADD CONSTRAINT operator_notes_scenario_id_fkey
  FOREIGN KEY (scenario_id) REFERENCES public.scenarios(id) ON DELETE SET NULL;

ALTER TABLE public.note_memory
  ADD CONSTRAINT note_memory_scenario_id_fkey
  FOREIGN KEY (scenario_id) REFERENCES public.scenarios(id) ON DELETE CASCADE;

ALTER TABLE public.user_roles
  ADD CONSTRAINT user_roles_user_id_fkey
  FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE public.scenario_filter_key_map
  ADD CONSTRAINT scenario_filter_key_map_report_id_fkey
  FOREIGN KEY (report_id) REFERENCES public.reports(id) ON DELETE CASCADE;

ALTER TABLE public.script_agent_conversations
  ADD CONSTRAINT script_agent_conversations_script_id_fkey
  FOREIGN KEY (script_id) REFERENCES public.scripts(id) ON DELETE CASCADE;

-- ========== UNIQUE CONSTRAINTS ==========

ALTER TABLE public.agent_model_config
  ADD CONSTRAINT agent_model_config_agent_key_key UNIQUE (agent_key);

ALTER TABLE public.user_roles
  ADD CONSTRAINT user_roles_user_id_role_key UNIQUE (user_id, role);

ALTER TABLE public.script_agent_conversations
  ADD CONSTRAINT script_agent_conversations_script_id_user_id_key UNIQUE (script_id, user_id);

-- ========== CHECK ==========

ALTER TABLE public.schedules
  ADD CONSTRAINT schedules_comparator_chk
  CHECK (comparator IS NULL OR comparator = ANY (ARRAY['gte'::text, 'lte'::text, 'eq'::text, 'gt'::text, 'lt'::text]));

-- ========== INDEXES ==========

CREATE INDEX idx_reports_workstream ON public.reports (workstream_id);

CREATE INDEX idx_scenario_filter_key_map_report ON public.scenario_filter_key_map (report_id);

CREATE UNIQUE INDEX scenario_filter_key_map_report_fe_label_key
  ON public.scenario_filter_key_map (report_id, fe_label);

CREATE INDEX scenario_versions_scenario_idx
  ON public.scenario_versions (scenario_id, version DESC);

CREATE INDEX script_versions_scenario_idx
  ON public.script_versions (scenario_id, version DESC);

CREATE INDEX script_versions_script_idx
  ON public.script_versions (script_id, version DESC);

-- ========== TRIGGERS ==========

CREATE TRIGGER scenarios_snapshot
  AFTER INSERT OR UPDATE ON public.scenarios
  FOR EACH ROW
  EXECUTE FUNCTION public.snapshot_scenario_version();

CREATE TRIGGER scripts_snapshot
  AFTER INSERT OR UPDATE ON public.scripts
  FOR EACH ROW
  EXECUTE FUNCTION public.snapshot_script_version();
