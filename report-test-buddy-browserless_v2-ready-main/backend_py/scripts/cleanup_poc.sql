-- POC cleanup for LOCAL test DB only. Do NOT run against RDS / :5433.
-- Review the SELECT counts, then run the DELETE/TRUNCATE block and COMMIT yourself.

BEGIN;

SELECT 'workstreams' AS entity, count(*)::int AS n FROM public.workstreams
UNION ALL SELECT 'reports', count(*)::int FROM public.reports
UNION ALL SELECT 'sql_templates', count(*)::int FROM public.sql_templates
UNION ALL SELECT 'scripts', count(*)::int FROM public.scripts
UNION ALL SELECT 'sessions', count(*)::int FROM public.sessions
UNION ALL SELECT 'user_roles', count(*)::int FROM public.user_roles
UNION ALL SELECT 'users', count(*)::int FROM public.users
ORDER BY 1;

-- Uncomment to wipe POC rows (keeps schema):
-- TRUNCATE public.sessions, public.user_roles, public.users,
--          public.scripts, public.sql_templates, public.reports, public.workstreams
--   CASCADE;

COMMIT;
