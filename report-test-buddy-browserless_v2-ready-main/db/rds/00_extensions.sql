-- Applied as RDS master (or a role that can CREATE EXTENSION).
-- Required: psql -v ON_ERROR_STOP=1 -f 00_extensions.sql

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
