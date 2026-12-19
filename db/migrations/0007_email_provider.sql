-- 0007_email_provider.sql — transactional email outbox contract and suppression.
-- Runs after 0006_cv_parsing.sql as the env owner role.
-- The Go API enqueues rendered messages; the Python worker claims rows from
-- app.email_outbox, delivers them through the configured provider (or local
-- capture/test mode), and records provider outcomes. Suppression rows stop
-- future sends; digest-only unsubscribe rows never block sign-in/security mail.

ALTER TABLE app.email_outbox
  ADD COLUMN IF NOT EXISTS idempotency_key text,
  ADD COLUMN IF NOT EXISTS max_attempts integer NOT NULL DEFAULT 5,
  ADD COLUMN IF NOT EXISTS locked_by text,
  ADD COLUMN IF NOT EXISTS locked_at timestamptz,
  ADD COLUMN IF NOT EXISTS lease_expires_at timestamptz;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'app.email_outbox'::regclass
      AND conname = 'email_outbox_max_attempts_check'
  ) THEN
    ALTER TABLE app.email_outbox
      ADD CONSTRAINT email_outbox_max_attempts_check CHECK (max_attempts > 0);
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'app.email_outbox'::regclass
      AND conname = 'email_outbox_idempotency_key_check'
  ) THEN
    ALTER TABLE app.email_outbox
      ADD CONSTRAINT email_outbox_idempotency_key_check
      CHECK (idempotency_key IS NULL OR idempotency_key <> '');
  END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS email_outbox_idempotency_key
  ON app.email_outbox (idempotency_key) WHERE idempotency_key IS NOT NULL;

DROP INDEX IF EXISTS app.email_outbox_due_idx;
CREATE INDEX IF NOT EXISTS email_outbox_due_idx
  ON app.email_outbox (status, scheduled_at, created_at);

CREATE TABLE IF NOT EXISTS app.email_suppression (
  email text PRIMARY KEY
    CHECK (email = lower(btrim(email)) AND email <> ''),
  reason text NOT NULL
    CHECK (reason IN ('bounce', 'complaint', 'unsubscribe', 'manual')),
  source text NOT NULL DEFAULT '',
  user_id uuid REFERENCES app.users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS email_suppression_user_idx
  ON app.email_suppression (user_id) WHERE user_id IS NOT NULL;

DROP TRIGGER IF EXISTS set_updated_at ON app.email_suppression;
CREATE TRIGGER set_updated_at
  BEFORE UPDATE ON app.email_suppression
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
    RAISE EXCEPTION 'unsupported database % for email provider grants', current_database();
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
    EXECUTE format(
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.email_suppression TO %I',
      api_role
    );
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ai_role) THEN
    -- Worker checks suppression, claims outbox rows and records retries.
    EXECUTE format('GRANT SELECT ON TABLE app.email_suppression TO %I', ai_role);
    EXECUTE format(
      'GRANT UPDATE (scheduled_at, locked_by, locked_at, lease_expires_at) '
      'ON TABLE app.email_outbox TO %I',
      ai_role
    );
  END IF;
END $$;
