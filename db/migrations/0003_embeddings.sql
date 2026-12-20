-- 0003_embeddings.sql — local vector store (schema loker_vectors) in each app DB.
-- Applied per database by go/cmd/migrate as the env owner role after 0002_grants.sql.
--
-- Runs with pgvector when the extension is available (enabled by db/bootstrap.sql
-- as superuser, or attempted here when permitted). If pgvector is unavailable on
-- pg-shared, tables fall back to double precision[] with a 1024-dimension check
-- so the app/worker can still read vectors locally without a z6 request. Every
-- statement is idempotent and safe to re-run in a local/dev database.

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector')
     AND NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
    BEGIN
      CREATE EXTENSION IF NOT EXISTS vector;
    EXCEPTION WHEN OTHERS THEN
      RAISE NOTICE 'pgvector available but could not be enabled; using array fallback';
    END;
  END IF;
END $$;

CREATE SCHEMA IF NOT EXISTS loker_vectors;
REVOKE ALL ON SCHEMA loker_vectors FROM PUBLIC;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
    EXECUTE $ddl$
      CREATE TABLE IF NOT EXISTS loker_vectors.job_embedding (
        job_key bigint PRIMARY KEY,
        model text NOT NULL,
        model_version text NOT NULL,
        dim integer NOT NULL CHECK (dim = 1024),
        content_hash text NOT NULL CHECK (content_hash <> ''),
        embedding vector(1024) NOT NULL,
        embedded_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
      )
    $ddl$;
    EXECUTE $ddl$
      CREATE TABLE IF NOT EXISTS loker_vectors.profile_embedding (
        user_id uuid PRIMARY KEY REFERENCES app.users(id) ON DELETE CASCADE,
        model text NOT NULL,
        model_version text NOT NULL,
        dim integer NOT NULL CHECK (dim = 1024),
        content_hash text NOT NULL CHECK (content_hash <> ''),
        embedding vector(1024) NOT NULL,
        embedded_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
      )
    $ddl$;
  ELSE
    EXECUTE $ddl$
      CREATE TABLE IF NOT EXISTS loker_vectors.job_embedding (
        job_key bigint PRIMARY KEY,
        model text NOT NULL,
        model_version text NOT NULL,
        dim integer NOT NULL CHECK (dim = 1024),
        content_hash text NOT NULL CHECK (content_hash <> ''),
        embedding double precision[] NOT NULL CHECK (cardinality(embedding) = 1024),
        embedded_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
      )
    $ddl$;
    EXECUTE $ddl$
      CREATE TABLE IF NOT EXISTS loker_vectors.profile_embedding (
        user_id uuid PRIMARY KEY REFERENCES app.users(id) ON DELETE CASCADE,
        model text NOT NULL,
        model_version text NOT NULL,
        dim integer NOT NULL CHECK (dim = 1024),
        content_hash text NOT NULL CHECK (content_hash <> ''),
        embedding double precision[] NOT NULL CHECK (cardinality(embedding) = 1024),
        embedded_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
      )
    $ddl$;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS job_embedding_model_idx
  ON loker_vectors.job_embedding (model, model_version);
CREATE INDEX IF NOT EXISTS profile_embedding_model_idx
  ON loker_vectors.profile_embedding (model, model_version);

-- ANN indexes are optional: pgvector must be enabled and expose vector_cosine_ops
-- (hnsw requires pgvector >= 0.5). Availability is checked via pg_type, not a
-- bare 'vector' regtype cast, so this DO block also works without pgvector.
DO $$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_type t ON t.oid = a.atttypid
    WHERE n.nspname = 'loker_vectors'
      AND c.relname = 'job_embedding'
      AND a.attname = 'embedding'
      AND t.typname = 'vector'
  ) THEN
    BEGIN
      EXECUTE 'CREATE INDEX IF NOT EXISTS job_embedding_embedding_hnsw '
              'ON loker_vectors.job_embedding USING hnsw (embedding vector_cosine_ops)';
    EXCEPTION WHEN OTHERS THEN
      RAISE NOTICE 'job_embedding HNSW index unavailable; continuing without ANN index';
    END;
    BEGIN
      EXECUTE 'CREATE INDEX IF NOT EXISTS profile_embedding_embedding_hnsw '
              'ON loker_vectors.profile_embedding USING hnsw (embedding vector_cosine_ops)';
    EXCEPTION WHEN OTHERS THEN
      RAISE NOTICE 'profile_embedding HNSW index unavailable; continuing without ANN index';
    END;
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS loker_vectors.sync_run (
  id bigserial PRIMARY KEY,
  status text NOT NULL DEFAULT 'running'
    CHECK (status IN ('running', 'ok', 'failed')),
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  jobs_seen integer NOT NULL DEFAULT 0,
  jobs_embedded integer NOT NULL DEFAULT 0,
  jobs_skipped integer NOT NULL DEFAULT 0,
  jobs_pruned integer NOT NULL DEFAULT 0,
  profiles_seen integer NOT NULL DEFAULT 0,
  profiles_embedded integer NOT NULL DEFAULT 0,
  profiles_skipped integer NOT NULL DEFAULT 0,
  profiles_pruned integer NOT NULL DEFAULT 0,
  embedding_calls integer NOT NULL DEFAULT 0,
  embedding_batches integer NOT NULL DEFAULT 0,
  avg_embedding_latency_ms integer,
  max_embedding_latency_ms integer,
  error_kind text,
  error text,
  meta jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS sync_run_started_idx
  ON loker_vectors.sync_run (started_at DESC);
CREATE INDEX IF NOT EXISTS sync_run_status_idx
  ON loker_vectors.sync_run (status, started_at DESC);

-- Private source view for the z6 batch sync role. Runs with the owner's
-- privileges, so the sync role never needs SELECT on app.* base tables and
-- sensitive columns (email, phone, CV files, raw resumes) are not exposed.
CREATE OR REPLACE VIEW loker_vectors.profile_source AS
SELECT
  u.id AS user_id,
  coalesce(p.headline, '') AS headline,
  coalesce(p.summary, '') AS summary,
  coalesce(p.skills, '{}'::text[]) AS profile_skills,
  p.years_experience,
  coalesce(jp.role_families, '{}'::text[]) AS role_families,
  coalesce(jp.preferred_functions, '{}'::text[]) AS preferred_functions,
  coalesce(jp.skills, '{}'::text[]) AS preference_skills,
  coalesce(jp.preferred_level, '') AS preferred_level,
  coalesce(
    nullif(btrim(p.summary), ''),
    (
      SELECT string_agg(
        nullif(
          btrim(
            concat_ws(
              ' ',
              coalesce(f.title, ''),
              coalesce(f.organization, ''),
              coalesce((
                SELECT string_agg(b.value, ' ')
                FROM jsonb_array_elements_text(f.bullets) AS b(value)
              ), '')
            )
          ),
          ''
        ),
        ' ' ORDER BY f.updated_at DESC
      )
      FROM app.fact_bank_item f
      WHERE f.user_id = u.id
        AND f.verified
        AND f.kind IN ('summary', 'experience')
    ),
    ''
  ) AS experience_summary,
  greatest(
    coalesce(p.updated_at, 'epoch'::timestamptz),
    coalesce(jp.updated_at, 'epoch'::timestamptz),
    coalesce((
      SELECT max(f.updated_at)
      FROM app.fact_bank_item f
      WHERE f.user_id = u.id
        AND f.verified
        AND f.kind IN ('summary', 'experience')
    ), 'epoch'::timestamptz)
  ) AS source_updated_at
FROM app.users u
LEFT JOIN app.user_profile p ON p.user_id = u.id
LEFT JOIN app.job_preference jp ON jp.user_id = u.id
WHERE u.status = 'active'
  AND u.deleted_at IS NULL
  AND (
    p.user_id IS NOT NULL
    OR jp.user_id IS NOT NULL
    OR EXISTS (
      SELECT 1
      FROM app.fact_bank_item f
      WHERE f.user_id = u.id
        AND f.verified
        AND f.kind IN ('summary', 'experience')
    )
  );

REVOKE ALL ON ALL TABLES IN SCHEMA loker_vectors FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA loker_vectors FROM PUBLIC;

DO $$
DECLARE
  api_role text;
  ai_role text;
  ro_role text;
  sync_role text;
BEGIN
  IF current_database() = 'loker_app' THEN
    api_role := 'loker_api';
    ai_role := 'loker_ai';
    ro_role := 'loker_web_ro';
    sync_role := 'loker_embed_sync';
  ELSIF current_database() = 'loker_app_staging' THEN
    api_role := 'loker_api_staging';
    ai_role := 'loker_ai_staging';
    ro_role := 'loker_web_ro_staging';
    sync_role := 'loker_embed_sync_staging';
  ELSE
    RAISE EXCEPTION 'unsupported database % for Loker vector grants', current_database();
  END IF;

  -- Local app roles read vectors directly from sumo Postgres; there is no
  -- request-time call to z6. Only the z6 batch sync role writes vectors.
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
    EXECUTE format('GRANT USAGE ON SCHEMA loker_vectors TO %I', api_role);
    EXECUTE format(
      'GRANT SELECT ON TABLE loker_vectors.job_embedding, loker_vectors.profile_embedding, loker_vectors.sync_run TO %I',
      api_role
    );
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ai_role) THEN
    EXECUTE format('GRANT USAGE ON SCHEMA loker_vectors TO %I', ai_role);
    EXECUTE format(
      'GRANT SELECT ON TABLE loker_vectors.job_embedding, loker_vectors.profile_embedding, loker_vectors.sync_run TO %I',
      ai_role
    );
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ro_role) THEN
    EXECUTE format('GRANT USAGE ON SCHEMA loker_vectors TO %I', ro_role);
    EXECUTE format(
      'GRANT SELECT ON TABLE loker_vectors.job_embedding, loker_vectors.profile_embedding, loker_vectors.sync_run TO %I',
      ro_role
    );
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = sync_role) THEN
    EXECUTE format('REVOKE ALL ON SCHEMA loker_vectors FROM %I', sync_role);
    EXECUTE format(
      'REVOKE ALL ON ALL TABLES IN SCHEMA loker_vectors FROM %I',
      sync_role
    );
    EXECUTE format(
      'REVOKE ALL ON ALL SEQUENCES IN SCHEMA loker_vectors FROM %I',
      sync_role
    );
    EXECUTE format('GRANT USAGE ON SCHEMA loker_vectors TO %I', sync_role);
    EXECUTE format(
      'GRANT SELECT ON TABLE loker_vectors.job_embedding, loker_vectors.profile_embedding, loker_vectors.sync_run TO %I',
      sync_role
    );
    EXECUTE format(
      'GRANT INSERT, UPDATE, DELETE ON TABLE loker_vectors.job_embedding, loker_vectors.profile_embedding TO %I',
      sync_role
    );
    EXECUTE format(
      'GRANT INSERT, UPDATE ON TABLE loker_vectors.sync_run TO %I',
      sync_role
    );
    EXECUTE format(
      'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA loker_vectors TO %I',
      sync_role
    );
    EXECUTE format(
      'REVOKE ALL ON TABLE loker_vectors.profile_source FROM %I',
      sync_role
    );
    EXECUTE format(
      'GRANT SELECT ON TABLE loker_vectors.profile_source TO %I',
      sync_role
    );
  ELSE
    RAISE NOTICE 'role % missing; skipping vector sync grants (run db/bootstrap.sql)', sync_role;
  END IF;
END $$;
