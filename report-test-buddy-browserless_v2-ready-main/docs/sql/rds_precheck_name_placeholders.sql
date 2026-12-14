WITH canon AS (
  SELECT DISTINCT ON (scenario_id) scenario_id, sql_template_id
  FROM public.scripts ORDER BY scenario_id, created_at DESC
), sc AS (
  SELECT s.id AS scenario_id, s.title, s.type, r.id AS report_id, r.name AS report_name,
         COALESCE(c.sql_template_id, r.default_sql_template_id) AS template_id
  FROM public.scenarios s JOIN public.reports r ON r.id = s.report_id
  LEFT JOIN canon c ON c.scenario_id = s.id
), ph AS (
  SELECT t.id, t.name,
         (SELECT string_agg(DISTINCT m[2], ', ')
            FROM regexp_matches(t.sql_text, '(^|[^:A-Za-z0-9_]):([A-Za-z_][A-Za-z0-9_]*)', 'g') AS m) AS placeholders
  FROM public.sql_templates t
)
SELECT 'a_template_placeholder' AS kind, ph.name AS template_or_report, NULL::text AS scenario,
       ph.placeholders AS detail,
       (SELECT count(*) FROM sc WHERE sc.template_id = ph.id)::text AS scenarios_using
FROM ph WHERE ph.placeholders IS NOT NULL
UNION ALL
SELECT 'b_combos_no_key_map', sc.report_name, sc.title,
       count(m.id)::text || ' combos; template=' || COALESCE(sc.template_id::text, 'none'), NULL
FROM sc JOIN public.scenario_filter_matrix m ON m.scenario_id = sc.scenario_id
WHERE NOT EXISTS (SELECT 1 FROM public.scenario_filter_key_map k WHERE k.report_id = sc.report_id)
GROUP BY sc.report_name, sc.title, sc.template_id
UNION ALL
SELECT 'c_unmapped_filter_key', sc.report_name, sc.title,
       f.key || ' (' || count(*) || ' combos)', NULL
FROM sc JOIN public.scenario_filter_matrix m ON m.scenario_id = sc.scenario_id
CROSS JOIN LATERAL jsonb_each_text(CASE WHEN jsonb_typeof(m.filters) = 'object' THEN m.filters ELSE '{}'::jsonb END) AS f(key, value)
WHERE lower(trim(COALESCE(f.value, ''))) <> 'total'
  AND EXISTS (SELECT 1 FROM public.scenario_filter_key_map k0 WHERE k0.report_id = sc.report_id)
  AND NOT EXISTS (SELECT 1 FROM public.scenario_filter_key_map k
                  WHERE k.report_id = sc.report_id AND k.fe_label = f.key AND COALESCE(k.be_column, '') <> '')
GROUP BY sc.report_name, sc.title, f.key
ORDER BY 1, 2, 3;
