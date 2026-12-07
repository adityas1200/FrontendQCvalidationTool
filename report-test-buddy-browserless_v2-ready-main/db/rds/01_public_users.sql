-- Applied as rtb_app.
-- Required: psql -v ON_ERROR_STOP=1 -f 01_public_users.sql

CREATE TYPE public.app_role AS ENUM ('admin', 'user');

CREATE TABLE public.users (
  id uuid PRIMARY KEY,
  email text NOT NULL,
  password_hash text NULL,
  email_confirmed_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT users_email_key UNIQUE (email)
);
