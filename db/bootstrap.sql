-- Cluster-level bootstrap for the Loker app databases on pg-shared.
-- Run once as a PostgreSQL superuser on the pg-shared instance:
--   psql -p 5433 -d postgres -v ON_ERROR_STOP=1 -f db/bootstrap.sql
--
-- Creates login roles without passwords and the two app databases.
-- Set host-local passwords afterwards with psql \password <role>; never commit
-- passwords, connection strings or dumps. Re-running is safe and leaves
-- existing role passwords untouched.

\set ON_ERROR_STOP on

DO $$
DECLARE
  role_row record;
BEGIN
  FOR role_row IN
    SELECT * FROM (VALUES
      ('loker_app_owner', 2),
      ('loker_api', 20),
      ('loker_ai', 15),
      ('loker_web_ro', 5),
      ('loker_gold_ro', 10),
      ('loker_app_staging_owner', 2),
      ('loker_api_staging', 10),
      ('loker_ai_staging', 8),
      ('loker_web_ro_staging', 3),
      ('loker_gold_ro_staging', 5),
      ('loker_embed_sync', 2),
      ('loker_embed_sync_staging', 2)
    ) AS v(role_name, connection_limit)
  LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_row.role_name) THEN
      EXECUTE format(
        'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT %s',
        role_row.role_name, role_row.connection_limit
      );
    ELSE
      EXECUTE format(
        'ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT %s',
        role_row.role_name, role_row.connection_limit
      );
    END IF;
    EXECUTE format('ALTER ROLE %I SET timezone TO %L', role_row.role_name, 'UTC');
  END LOOP;
END $$;

SELECT format(
  'CREATE DATABASE %I OWNER %I CONNECTION LIMIT %s TEMPLATE template0 ENCODING %L',
  'loker_app', 'loker_app_owner', 50, 'UTF8'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'loker_app')
\gexec

ALTER DATABASE loker_app OWNER TO loker_app_owner;
ALTER DATABASE loker_app CONNECTION LIMIT 50;
ALTER DATABASE loker_app SET timezone TO 'UTC';
REVOKE ALL ON DATABASE loker_app FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE loker_app TO loker_app_owner;
GRANT CONNECT ON DATABASE loker_app TO loker_api, loker_ai, loker_web_ro, loker_embed_sync;

SELECT format(
  'CREATE DATABASE %I OWNER %I CONNECTION LIMIT %s TEMPLATE template0 ENCODING %L',
  'loker_app_staging', 'loker_app_staging_owner', 30, 'UTF8'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'loker_app_staging')
\gexec

ALTER DATABASE loker_app_staging OWNER TO loker_app_staging_owner;
ALTER DATABASE loker_app_staging CONNECTION LIMIT 30;
ALTER DATABASE loker_app_staging SET timezone TO 'UTC';
REVOKE ALL ON DATABASE loker_app_staging FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE loker_app_staging TO loker_app_staging_owner;
GRANT CONNECT ON DATABASE loker_app_staging TO loker_api_staging, loker_ai_staging, loker_web_ro_staging, loker_embed_sync_staging;

-- Enable pgvector when the extension is installed on the server. If it is not
-- available, leave a notice and keep the initial schema vector-free (see
-- docs/database.md for the full-text fallback and host verification step).
\connect loker_app
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
    EXECUTE 'CREATE EXTENSION IF NOT EXISTS vector';
  ELSE
    RAISE NOTICE 'pgvector extension not installed on pg-shared; skipping loker_app extension';
  END IF;
END $$;

\connect loker_app_staging
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
    EXECUTE 'CREATE EXTENSION IF NOT EXISTS vector';
  ELSE
    RAISE NOTICE 'pgvector extension not installed on pg-shared; skipping loker_app_staging extension';
  END IF;
END $$;

-- If the existing ELT database is present, enable pgvector there too when
-- available so job embeddings can live alongside ELT gold data later.
SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'loker')::int AS has_loker \gset
\if :has_loker
\connect loker
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
    EXECUTE 'CREATE EXTENSION IF NOT EXISTS vector';
  ELSE
    RAISE NOTICE 'pgvector extension not installed on pg-shared; skipping loker extension';
  END IF;
END $$;
\endif

\connect postgres
