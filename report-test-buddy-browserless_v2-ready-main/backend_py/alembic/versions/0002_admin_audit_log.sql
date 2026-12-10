-- 0002 admin audit log (upgrade)
-- Audited actions: user CRUD/role/password-reset, run cancel/delete,
-- scenario defer/restore, test_result analysis updates.
-- Never store passwords or analysis bodies in meta.

CREATE TABLE IF NOT EXISTS public.admin_audit_log (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  actor_user_id uuid NULL REFERENCES public.users(id) ON DELETE SET NULL,
  action text NOT NULL,
  target_user_id uuid NULL,
  target_email text NULL,
  target_type text NULL,
  target_id uuid NULL,
  ip inet NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  meta jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS admin_audit_log_created_at_idx
  ON public.admin_audit_log (created_at DESC);
CREATE INDEX IF NOT EXISTS admin_audit_log_actor_idx
  ON public.admin_audit_log (actor_user_id);
CREATE INDEX IF NOT EXISTS admin_audit_log_target_idx
  ON public.admin_audit_log (target_user_id);
CREATE INDEX IF NOT EXISTS admin_audit_log_target_type_id_idx
  ON public.admin_audit_log (target_type, target_id);

COMMENT ON TABLE public.admin_audit_log IS
  'Audit of admin user actions and authenticated run/scenario/test_result actions; meta must never contain passwords or analysis bodies';
