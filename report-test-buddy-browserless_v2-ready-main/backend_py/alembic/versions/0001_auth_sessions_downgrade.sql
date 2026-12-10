-- 0001_auth_sessions (downgrade)

DROP INDEX IF EXISTS public.sessions_expires_at_idx;
DROP INDEX IF EXISTS public.sessions_user_id_idx;
DROP TABLE IF EXISTS public.sessions;

DROP INDEX IF EXISTS public.users_email_lower_key;

ALTER TABLE public.users
  DROP COLUMN IF EXISTS is_active,
  DROP COLUMN IF EXISTS must_change_password,
  DROP COLUMN IF EXISTS locked_until,
  DROP COLUMN IF EXISTS failed_attempts;
