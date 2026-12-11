-- 0003 worker_jobs (downgrade)
DROP INDEX IF EXISTS public.worker_jobs_run_id_idx;
DROP INDEX IF EXISTS public.worker_jobs_heartbeat_idx;
DROP INDEX IF EXISTS public.worker_jobs_created_by_idx;
DROP INDEX IF EXISTS public.worker_jobs_status_created_idx;
DROP INDEX IF EXISTS public.worker_jobs_dedupe_active_uidx;
DROP TABLE IF EXISTS public.worker_jobs;
