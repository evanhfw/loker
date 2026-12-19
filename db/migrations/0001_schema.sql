-- 0001_schema.sql — initial Loker app schema (schema app).
-- Applied per database by go/cmd/migrate as the env owner role.

CREATE SCHEMA IF NOT EXISTS app;

CREATE OR REPLACE FUNCTION app.touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END $$;

-- ------------------------------------------------------------------ identity
CREATE TABLE IF NOT EXISTS app.users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL,
  email_verified_at timestamptz,
  display_name text,
  avatar_url text,
  locale text NOT NULL DEFAULT 'id-ID',
  status text NOT NULL DEFAULT 'active'
    CHECK (status IN ('active', 'disabled', 'pending_deletion')),
  last_login_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_key ON app.users (lower(email));
CREATE INDEX IF NOT EXISTS users_status_idx ON app.users (status);

CREATE TABLE IF NOT EXISTS app.sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  purpose text NOT NULL DEFAULT 'session' CHECK (purpose IN ('session', 'magic_link')),
  token_hash text NOT NULL UNIQUE,
  user_agent text,
  ip inet,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS sessions_user_idx ON app.sessions (user_id);
CREATE INDEX IF NOT EXISTS sessions_expires_idx ON app.sessions (expires_at);

CREATE TABLE IF NOT EXISTS app.user_profile (
  user_id uuid PRIMARY KEY REFERENCES app.users(id) ON DELETE CASCADE,
  full_name text,
  headline text,
  phone text,
  location text,
  portfolio_url text,
  linkedin_url text,
  summary text,
  skills text[] NOT NULL DEFAULT '{}',
  years_experience smallint CHECK (years_experience BETWEEN 0 AND 80),
  onboarding_completed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------------ CV vault
CREATE TABLE IF NOT EXISTS app.cv_document (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  file_name text NOT NULL,
  role_tag text,
  mime_type text,
  size_bytes bigint CHECK (size_bytes IS NULL OR (size_bytes > 0 AND size_bytes <= 2097152)),
  sha256 text,
  r2_object_key text,
  status text NOT NULL DEFAULT 'uploaded'
    CHECK (status IN ('uploaded', 'parsing', 'parsed', 'failed', 'deleted')),
  parse_error text,
  include_in_ai_memory boolean NOT NULL DEFAULT true,
  uploaded_at timestamptz NOT NULL DEFAULT now(),
  parsed_at timestamptz,
  deleted_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS cv_document_user_idx ON app.cv_document (user_id, uploaded_at DESC);

CREATE TABLE IF NOT EXISTS app.fact_bank_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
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
  source_cv_id uuid REFERENCES app.cv_document(id) ON DELETE SET NULL,
  verified boolean NOT NULL DEFAULT false,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date)
);
CREATE INDEX IF NOT EXISTS fact_bank_item_user_idx ON app.fact_bank_item (user_id, kind);
CREATE INDEX IF NOT EXISTS fact_bank_item_source_cv_idx ON app.fact_bank_item (source_cv_id);

-- ------------------------------------------------------------------ AI outputs
CREATE TABLE IF NOT EXISTS app.tailored_resume (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  job_key bigint,
  job_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
  custom_jd text,
  target_title text,
  content jsonb NOT NULL DEFAULT '{}'::jsonb,
  fact_check jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft', 'approved', 'exported', 'archived')),
  approved_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS tailored_resume_user_idx ON app.tailored_resume (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS tailored_resume_job_idx ON app.tailored_resume (job_key);

CREATE TABLE IF NOT EXISTS app.cover_letter (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  job_key bigint,
  job_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
  custom_jd text,
  title text,
  content text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft', 'approved', 'exported', 'archived')),
  approved_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS cover_letter_user_idx ON app.cover_letter (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS cover_letter_job_idx ON app.cover_letter (job_key);

-- ------------------------------------------------------------------ matching / tracker
CREATE TABLE IF NOT EXISTS app.job_preference (
  user_id uuid PRIMARY KEY REFERENCES app.users(id) ON DELETE CASCADE,
  preferred_functions text[] NOT NULL DEFAULT '{}',
  role_families text[] NOT NULL DEFAULT '{}',
  preferred_location text,
  work_setups text[] NOT NULL DEFAULT '{}',
  preferred_level text,
  skills text[] NOT NULL DEFAULT '{}',
  min_salary bigint CHECK (min_salary IS NULL OR min_salary >= 0),
  salary_currency text NOT NULL DEFAULT 'IDR',
  daily_picks_cadence text NOT NULL DEFAULT 'daily'
    CHECK (daily_picks_cadence IN ('daily', 'weekly', 'off')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.saved_job (
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  job_key bigint NOT NULL,
  job_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
  note text,
  saved_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, job_key)
);
CREATE INDEX IF NOT EXISTS saved_job_job_idx ON app.saved_job (job_key);

CREATE TABLE IF NOT EXISTS app.application (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  job_key bigint NOT NULL,
  job_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
  stage text NOT NULL DEFAULT 'saved'
    CHECK (stage IN ('saved', 'resume_ready', 'applied', 'interview',
                     'offer', 'rejected', 'withdrawn')),
  tailored_resume_id uuid REFERENCES app.tailored_resume(id) ON DELETE SET NULL,
  cover_letter_id uuid REFERENCES app.cover_letter(id) ON DELETE SET NULL,
  note text,
  applied_at timestamptz,
  next_follow_up_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, job_key)
);
CREATE INDEX IF NOT EXISTS application_user_stage_idx ON app.application (user_id, stage, updated_at DESC);

CREATE TABLE IF NOT EXISTS app.daily_pick (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  job_key bigint NOT NULL,
  pick_date date NOT NULL,
  rank integer NOT NULL DEFAULT 0 CHECK (rank >= 0),
  score numeric(6, 4),
  reason text,
  matched_skills text[] NOT NULL DEFAULT '{}',
  status text NOT NULL DEFAULT 'new'
    CHECK (status IN ('new', 'viewed', 'saved', 'dismissed', 'applied')),
  dismissed_reason text,
  job_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, pick_date, job_key)
);
CREATE INDEX IF NOT EXISTS daily_pick_user_date_idx ON app.daily_pick (user_id, pick_date DESC);

-- ------------------------------------------------------------------ queue / ops
CREATE TABLE IF NOT EXISTS app.queue_job (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid REFERENCES app.users(id) ON DELETE SET NULL,
  kind text NOT NULL,
  dedupe_key text,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued', 'running', 'done', 'failed', 'dead', 'canceled')),
  priority integer NOT NULL DEFAULT 0,
  run_after timestamptz NOT NULL DEFAULT now(),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
  locked_by text,
  locked_at timestamptz,
  lease_expires_at timestamptz,
  result jsonb,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS queue_job_claim_idx
  ON app.queue_job (status, run_after, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS queue_job_user_idx ON app.queue_job (user_id);
CREATE UNIQUE INDEX IF NOT EXISTS queue_job_dedupe_key
  ON app.queue_job (dedupe_key) WHERE dedupe_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS app.llm_usage (
  id bigserial PRIMARY KEY,
  user_id uuid REFERENCES app.users(id) ON DELETE SET NULL,
  queue_job_id uuid REFERENCES app.queue_job(id) ON DELETE SET NULL,
  provider text NOT NULL,
  model text NOT NULL,
  operation text NOT NULL,
  input_tokens integer NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
  output_tokens integer NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
  cost_micros bigint NOT NULL DEFAULT 0 CHECK (cost_micros >= 0),
  latency_ms integer CHECK (latency_ms IS NULL OR latency_ms >= 0),
  status text NOT NULL DEFAULT 'ok' CHECK (status IN ('ok', 'error', 'capped')),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_usage_user_idx ON app.llm_usage (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS llm_usage_created_idx ON app.llm_usage (created_at);

CREATE TABLE IF NOT EXISTS app.email_outbox (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid REFERENCES app.users(id) ON DELETE SET NULL,
  to_email text NOT NULL,
  template text NOT NULL,
  subject text,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'canceled')),
  scheduled_at timestamptz NOT NULL DEFAULT now(),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  last_error text,
  provider_message_id text,
  sent_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS email_outbox_due_idx ON app.email_outbox (status, scheduled_at);

CREATE TABLE IF NOT EXISTS app.close_report (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  job_key bigint NOT NULL,
  reason text,
  status text NOT NULL DEFAULT 'open'
    CHECK (status IN ('open', 'accepted', 'rejected', 'duplicate')),
  reviewed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, job_key)
);
CREATE INDEX IF NOT EXISTS close_report_job_status_idx ON app.close_report (job_key, status);

-- Keep updated_at consistent for all mutable app tables.
DO $$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'users', 'user_profile', 'cv_document', 'fact_bank_item',
    'tailored_resume', 'cover_letter', 'job_preference', 'saved_job',
    'application', 'daily_pick', 'queue_job', 'email_outbox', 'close_report'
  ]
  LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS set_updated_at ON app.%I', table_name);
    EXECUTE format(
      'CREATE TRIGGER set_updated_at BEFORE UPDATE ON app.%I FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at()',
      table_name
    );
  END LOOP;
END $$;
