-- 0009_daily_picks.sql — Daily Picks feed fields, TTL cleanup, and run tracking (#23).
-- Runs after 0008_email_provider.sql as the env owner role; idempotent.

ALTER TABLE app.daily_pick
  ADD COLUMN IF NOT EXISTS viewed_at timestamptz,
  ADD COLUMN IF NOT EXISTS dismissed_at timestamptz,
  ADD COLUMN IF NOT EXISTS reason_details jsonb NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS expires_at timestamptz;

UPDATE app.daily_pick
SET expires_at = COALESCE(updated_at, created_at) + interval '7 days'
WHERE expires_at IS NULL;

ALTER TABLE app.daily_pick
  ALTER COLUMN expires_at SET DEFAULT (now() + interval '7 days'),
  ALTER COLUMN expires_at SET NOT NULL;

UPDATE app.daily_pick
SET dismissed_reason = 'other'
WHERE dismissed_reason IS NOT NULL
  AND dismissed_reason NOT IN ('not_relevant', 'wrong_role', 'wrong_location', 'wrong_level', 'other');

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'app.daily_pick'::regclass
      AND conname = 'daily_pick_reason_details_check'
  ) THEN
    ALTER TABLE app.daily_pick
      ADD CONSTRAINT daily_pick_reason_details_check
      CHECK (jsonb_typeof(reason_details) = 'object');
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'app.daily_pick'::regclass
      AND conname = 'daily_pick_dismissed_reason_check'
  ) THEN
    ALTER TABLE app.daily_pick
      ADD CONSTRAINT daily_pick_dismissed_reason_check
      CHECK (dismissed_reason IS NULL OR dismissed_reason IN (
        'not_relevant', 'wrong_role', 'wrong_location', 'wrong_level', 'other'
      ));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS daily_pick_user_status_idx
  ON app.daily_pick (user_id, status);
CREATE INDEX IF NOT EXISTS daily_pick_user_job_idx
  ON app.daily_pick (user_id, job_key);
CREATE INDEX IF NOT EXISTS daily_pick_expires_idx
  ON app.daily_pick (expires_at);

CREATE TABLE IF NOT EXISTS app.daily_pick_run (
  run_date date PRIMARY KEY,
  status text NOT NULL DEFAULT 'running'
    CHECK (status IN ('running', 'ok', 'failed')),
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  users_processed integer NOT NULL DEFAULT 0 CHECK (users_processed >= 0),
  picks_created integer NOT NULL DEFAULT 0 CHECK (picks_created >= 0),
  digests_enqueued integer NOT NULL DEFAULT 0 CHECK (digests_enqueued >= 0),
  picks_expired integer NOT NULL DEFAULT 0 CHECK (picks_expired >= 0),
  error_type text
);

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
    RAISE EXCEPTION 'unsupported database % for Daily Picks grants', current_database();
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
    EXECUTE format('GRANT SELECT ON TABLE app.daily_pick_run TO %I', api_role);
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ai_role) THEN
    -- Worker persists picks (INSERT/UPDATE granted in 0002), cleans expired
    -- pick rows, and tracks one run per WIB date.
    EXECUTE format('GRANT DELETE ON TABLE app.daily_pick TO %I', ai_role);
    EXECUTE format(
      'GRANT SELECT, INSERT, UPDATE ON TABLE app.daily_pick_run TO %I',
      ai_role
    );
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ro_role) THEN
    EXECUTE format('GRANT SELECT ON TABLE app.daily_pick_run TO %I', ro_role);
  END IF;
END $$;
