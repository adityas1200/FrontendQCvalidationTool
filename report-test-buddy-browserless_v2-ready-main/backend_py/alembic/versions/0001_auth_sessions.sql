-- 0001_auth_sessions (upgrade)
-- Auth lockout / forced password change / sessions for Python FastAPI backend.

ALTER TABLE public.users
  ADD COLUMN IF NOT EXISTS failed_attempts integer NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS locked_until timestamptz NULL,
  ADD COLUMN IF NOT EXISTS must_change_password boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true;

-- Application always stores lowercase emails; enforce uniqueness on lower(email).
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_key ON public.users (lower(email));

CREATE TABLE IF NOT EXISTS public.sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  token_hash bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  absolute_expires_at timestamptz NOT NULL,
  ip inet NULL,
  user_agent text NULL,
  CONSTRAINT sessions_token_hash_key UNIQUE (token_hash)
);

CREATE INDEX IF NOT EXISTS sessions_user_id_idx ON public.sessions (user_id);
CREATE INDEX IF NOT EXISTS sessions_expires_at_idx ON public.sessions (expires_at);

COMMENT ON COLUMN public.sessions.token_hash IS 'SHA-256 of session cookie token; raw token never stored';
COMMENT ON COLUMN public.users.must_change_password IS 'True after admin create/reset until user changes password';
COMMENT ON COLUMN public.users.is_active IS 'False = login rejected with generic 401; sessions revoked';
