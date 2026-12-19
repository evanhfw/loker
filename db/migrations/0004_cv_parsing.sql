-- 0004_cv_parsing.sql — CV parsing queue contract and fact proposals.
-- Runs after 0003_embeddings.sql as the env owner role.
-- Queue contract uses available_at (renamed from run_after) with status,
-- attempts, locked_by/locked_at/lease_expires_at and payload JSON.
-- Pending fact candidates live in app.fact_proposal; only the Go API can
-- approve/reject them or write verified rows into app.fact_bank_item.

DO $$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = 'app'
      AND table_name = 'queue_job'
      AND column_name = 'run_after'
  ) THEN
    ALTER TABLE app.queue_job RENAME COLUMN run_after TO available_at;
  END IF;

  IF NOT EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = 'app'
      AND table_name = 'queue_job'
      AND column_name = 'available_at'
  ) THEN
    ALTER TABLE app.queue_job
      ADD COLUMN available_at timestamptz NOT NULL DEFAULT now();
  END IF;

  IF NOT EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = 'app'
      AND table_name = 'cv_document'
      AND column_name = 'raw_deleted_at'
  ) THEN
    ALTER TABLE app.cv_document ADD COLUMN raw_deleted_at timestamptz;
  END IF;

  IF NOT EXISTS (
    SELECT 1
    FROM information_schema.columns
    WHERE table_schema = 'app'
      AND table_name = 'cv_document'
      AND column_name = 'parse_version'
  ) THEN
    ALTER TABLE app.cv_document ADD COLUMN parse_version text;
  END IF;
END $$;

DROP INDEX IF EXISTS app.queue_job_claim_idx;
CREATE INDEX IF NOT EXISTS queue_job_claim_idx
  ON app.queue_job (status, available_at, priority DESC, created_at);

CREATE TABLE IF NOT EXISTS app.fact_proposal (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  source_cv_id uuid REFERENCES app.cv_document(id) ON DELETE SET NULL,
  cv_sha256 text NOT NULL CHECK (cv_sha256 ~ '^[0-9a-f]{64}$'),
  parser_version text NOT NULL CHECK (parser_version <> ''),
  kind text NOT NULL
    CHECK (kind IN ('experience', 'education', 'project', 'skill',
                    'certification', 'achievement', 'summary')),
  organization text,
  title text,
  location text,
  start_date date,
  end_date date,
  is_current boolean NOT NULL DEFAULT false,
  bullets jsonb NOT NULL DEFAULT '[]'::jsonb
    CHECK (jsonb_typeof(bullets) = 'array'),
  skills text[] NOT NULL DEFAULT '{}',
  source_snippet text NOT NULL DEFAULT '',
  confidence numeric(4, 3) NOT NULL DEFAULT 0
    CHECK (confidence >= 0 AND confidence <= 1),
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'approved', 'rejected')),
  fact_bank_item_id uuid REFERENCES app.fact_bank_item(id) ON DELETE SET NULL,
  reviewed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date)
);
CREATE INDEX IF NOT EXISTS fact_proposal_user_status_idx
  ON app.fact_proposal (user_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS fact_proposal_source_cv_idx
  ON app.fact_proposal (source_cv_id);
CREATE INDEX IF NOT EXISTS fact_proposal_cv_hash_idx
  ON app.fact_proposal (user_id, cv_sha256, parser_version);

DROP TRIGGER IF EXISTS set_updated_at ON app.fact_proposal;
CREATE TRIGGER set_updated_at
  BEFORE UPDATE ON app.fact_proposal
  FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at();

DO $$
DECLARE
  api_role text;
  ai_role text;
  ro_role text;
BEGIN
  IF current_database() = 'loker_app' THEN
    api_role := 'loker_api';
    ai_role := 'loker_ai';
    ro_role := 'loker_web_ro';
  ELSIF current_database() = 'loker_app_staging' THEN
    api_role := 'loker_api_staging';
    ai_role := 'loker_ai_staging';
    ro_role := 'loker_web_ro_staging';
  ELSE
    RAISE EXCEPTION 'unsupported database % for CV parsing grants', current_database();
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
    EXECUTE format(
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.fact_proposal TO %I',
      api_role
    );
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ro_role) THEN
    EXECUTE format('GRANT SELECT ON TABLE app.fact_proposal TO %I', ro_role);
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ai_role) THEN
    -- Worker may read app inputs, update parse-only CV fields and insert
    -- proposal content only; status defaults to pending and approval columns
    -- (status, fact_bank_item_id, reviewed_at) are not insertable by AI.
    EXECUTE format('GRANT SELECT ON TABLE app.fact_proposal TO %I', ai_role);
    EXECUTE format(
      'GRANT INSERT (id, user_id, source_cv_id, cv_sha256, parser_version, kind, '
      'organization, title, location, start_date, end_date, is_current, bullets, '
      'skills, source_snippet, confidence) ON TABLE app.fact_proposal TO %I',
      ai_role
    );
    EXECUTE format(
      'GRANT UPDATE (r2_object_key, raw_deleted_at, parse_version) ON TABLE app.cv_document TO %I',
      ai_role
    );
    EXECUTE format(
      'GRANT UPDATE (available_at) ON TABLE app.queue_job TO %I',
      ai_role
    );
  END IF;
END $$;
