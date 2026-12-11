-- 0004 credential_login_locks (upgrade)
-- Dedicated cold-login lease per credential profile.
-- Claim/release in short transactions only — never hold FOR UPDATE on credential_profiles
-- for the duration of a Browserless login (Settings PATCH must not block).

CREATE TABLE IF NOT EXISTS public.credential_login_locks (
  profile_id uuid PRIMARY KEY
    REFERENCES public.credential_profiles(id) ON DELETE CASCADE,
  locked_by text NOT NULL,
  locked_until timestamptz NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS credential_login_locks_until_idx
  ON public.credential_login_locks (locked_until);

COMMENT ON TABLE public.credential_login_locks IS
  'Cold-login lease rows; short claim tx + TTL — not a long FOR UPDATE on profiles';
