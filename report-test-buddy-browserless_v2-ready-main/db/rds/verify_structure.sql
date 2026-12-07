-- Applied as rtb_app after 05_post_load_constraints.sql.
-- Required: psql -v ON_ERROR_STOP=1 -f verify_structure.sql

-- Constraint counts by type (public)
SELECT
  CASE c.contype
    WHEN 'p' THEN 'primary_key'
    WHEN 'f' THEN 'foreign_key'
    WHEN 'u' THEN 'unique'
    WHEN 'c' THEN 'check'
    ELSE c.contype::text
  END AS constraint_type,
  count(*)::int AS count
FROM pg_constraint c
JOIN pg_class t ON t.oid = c.conrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname = 'public'
GROUP BY c.contype
ORDER BY 1;

-- Index count in public (includes PK/unique indexes)
SELECT count(*)::int AS public_index_count
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind = 'i';

-- Named objects we expect after 05
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(x, ', ' ORDER BY x) INTO missing
  FROM (
    SELECT unnest(ARRAY[
      'brands_workstream_id_fkey',
      'user_roles_user_id_fkey',
      'agent_model_config_agent_key_key',
      'user_roles_user_id_role_key',
      'script_agent_conversations_script_id_user_id_key',
      'schedules_comparator_chk',
      'idx_reports_workstream',
      'idx_scenario_filter_key_map_report',
      'scenario_filter_key_map_report_fe_label_key',
      'scenario_versions_scenario_idx',
      'script_versions_scenario_idx',
      'script_versions_script_idx',
      'scenarios_snapshot',
      'scripts_snapshot'
    ]) AS x
  ) wanted
  WHERE NOT EXISTS (
    SELECT 1 FROM pg_constraint c WHERE c.conname = wanted.x
  )
  AND NOT EXISTS (
    SELECT 1 FROM pg_class i
    JOIN pg_namespace n ON n.oid = i.relnamespace
    WHERE n.nspname = 'public' AND i.relkind = 'i' AND i.relname = wanted.x
  )
  AND NOT EXISTS (
    SELECT 1 FROM pg_trigger t WHERE t.tgname = wanted.x AND NOT t.tgisinternal
  );

  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'verify_structure missing objects: %', missing;
  END IF;

  -- Soft expectations after full G2+05 (27 tables incl users)
  IF (SELECT count(*) FROM pg_constraint c
      JOIN pg_class t ON t.oid = c.conrelid
      JOIN pg_namespace n ON n.oid = t.relnamespace
      WHERE n.nspname = 'public' AND c.contype = 'p') < 27 THEN
    RAISE EXCEPTION 'expected at least 27 primary keys in public';
  END IF;

  IF (SELECT count(*) FROM pg_constraint c
      JOIN pg_class t ON t.oid = c.conrelid
      JOIN pg_namespace n ON n.oid = t.relnamespace
      WHERE n.nspname = 'public' AND c.contype = 'f') < 29 THEN
    RAISE EXCEPTION 'expected at least 29 foreign keys in public';
  END IF;

  RAISE NOTICE 'verify_structure OK';
END $$;
