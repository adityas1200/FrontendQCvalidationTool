-- Applied as rtb_app after 02 (and after 01).
-- Expect: 26 live tables with exact column counts + public.users = 6.
-- Required: psql -v ON_ERROR_STOP=1 -f verify_columns.sql

WITH expected(table_name, expected_cols) AS (
  VALUES
    ('agent_model_config', 6),
    ('api_tokens', 6),
    ('brands', 4),
    ('browser_runtime', 6),
    ('credential_profiles', 7),
    ('llm_providers', 9),
    ('note_memory', 7),
    ('operator_notes', 6),
    ('playwright_jobs', 9),
    ('prerun_scripts', 6),
    ('reports', 13),
    ('runs', 8),
    ('scenario_filter_key_map', 6),
    ('scenario_filter_matrix', 5),
    ('scenario_versions', 10),
    ('scenarios', 11),
    ('schedules', 10),
    ('script_agent_conversations', 6),
    ('script_versions', 8),
    ('scripts', 10),
    ('sql_templates', 8),
    ('test_results', 16),
    ('user_roles', 4),
    ('users', 6),
    ('warehouse_connectors', 17),
    ('warehouse_mock', 3),
    ('workstreams', 3)
),
actual AS (
  SELECT c.relname AS table_name, count(*)::int AS actual_cols
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  JOIN pg_attribute a ON a.attrelid = c.oid
  WHERE n.nspname = 'public'
    AND c.relkind = 'r'
    AND a.attnum > 0
    AND NOT a.attisdropped
  GROUP BY c.relname
)
SELECT
  e.table_name,
  e.expected_cols,
  COALESCE(a.actual_cols, 0) AS actual_cols,
  CASE
    WHEN a.actual_cols IS NULL THEN 'MISSING_TABLE'
    WHEN a.actual_cols = e.expected_cols THEN 'OK'
    ELSE 'COUNT_MISMATCH'
  END AS status
FROM expected e
LEFT JOIN actual a ON a.table_name = e.table_name
ORDER BY e.table_name;

DO $$
DECLARE
  bad int;
BEGIN
  SELECT count(*) INTO bad
  FROM (
    WITH expected(table_name, expected_cols) AS (
      VALUES
        ('agent_model_config', 6),
        ('api_tokens', 6),
        ('brands', 4),
        ('browser_runtime', 6),
        ('credential_profiles', 7),
        ('llm_providers', 9),
        ('note_memory', 7),
        ('operator_notes', 6),
        ('playwright_jobs', 9),
        ('prerun_scripts', 6),
        ('reports', 13),
        ('runs', 8),
        ('scenario_filter_key_map', 6),
        ('scenario_filter_matrix', 5),
        ('scenario_versions', 10),
        ('scenarios', 11),
        ('schedules', 10),
        ('script_agent_conversations', 6),
        ('script_versions', 8),
        ('scripts', 10),
        ('sql_templates', 8),
        ('test_results', 16),
        ('user_roles', 4),
        ('users', 6),
        ('warehouse_connectors', 17),
        ('warehouse_mock', 3),
        ('workstreams', 3)
    ),
    actual AS (
      SELECT c.relname AS table_name, count(*)::int AS actual_cols
      FROM pg_class c
      JOIN pg_namespace n ON n.oid = c.relnamespace
      JOIN pg_attribute a ON a.attrelid = c.oid
      WHERE n.nspname = 'public'
        AND c.relkind = 'r'
        AND a.attnum > 0
        AND NOT a.attisdropped
      GROUP BY c.relname
    )
    SELECT 1
    FROM expected e
    LEFT JOIN actual a ON a.table_name = e.table_name
    WHERE a.actual_cols IS DISTINCT FROM e.expected_cols
  ) x;
  IF bad > 0 THEN
    RAISE EXCEPTION 'verify_columns failed: % table(s) mismatch', bad;
  END IF;
  RAISE NOTICE 'verify_columns OK';
END $$;
