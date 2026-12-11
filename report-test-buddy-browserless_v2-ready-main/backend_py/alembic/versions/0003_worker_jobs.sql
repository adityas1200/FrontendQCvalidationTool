-- 0003 worker_jobs (upgrade)
-- Durable job queue for LLM / Browserless / orchestrate work (ALB ~60s vs long LLM).
-- Payload must store ids only — never passwords, tokens, PEM, or prompt text.

CREATE TABLE IF NOT EXISTS public.worker_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN (
      'queued', 'running', 'succeeded', 'failed', 'cancelled', 'failed_interrupted'
    )),
  dedupe_key text NULL,
  run_id uuid NULL REFERENCES public.runs(id) ON DELETE SET NULL,
  created_by uuid NULL REFERENCES public.users(id) ON DELETE SET NULL,
  attempt int NOT NULL DEFAULT 0,
  progress jsonb NOT NULL DEFAULT '{}'::jsonb,
  result_ref text NULL,
  error_code text NULL,
  locked_by text NULL,
  locked_at timestamptz NULL,
  heartbeat_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz NULL,
  finished_at timestamptz NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- One active job per dedupe_key (double-click / retry → same job_id).
CREATE UNIQUE INDEX IF NOT EXISTS worker_jobs_dedupe_active_uidx
  ON public.worker_jobs (dedupe_key)
  WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running');

CREATE INDEX IF NOT EXISTS worker_jobs_status_created_idx
  ON public.worker_jobs (status, created_at);

CREATE INDEX IF NOT EXISTS worker_jobs_created_by_idx
  ON public.worker_jobs (created_by, created_at DESC);

CREATE INDEX IF NOT EXISTS worker_jobs_heartbeat_idx
  ON public.worker_jobs (status, heartbeat_at)
  WHERE status = 'running';

CREATE INDEX IF NOT EXISTS worker_jobs_run_id_idx
  ON public.worker_jobs (run_id)
  WHERE run_id IS NOT NULL;

COMMENT ON TABLE public.worker_jobs IS
  'Async worker queue; payload ids-only; heartbeat_at for lease reclaim';
COMMENT ON COLUMN public.worker_jobs.payload IS
  'Ids and non-secret params only — never passwords, tokens, PEM, or prompts';
COMMENT ON COLUMN public.worker_jobs.heartbeat_at IS
  'Worker refreshes during long work; reclaim when older than lease';
