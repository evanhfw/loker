-- 0009_saved_jobs_tracker.sql — saved-job tracker timeline and reminder preference.
-- Runs after 0007_close_report_v2.sql as the env owner role.
-- Adds immutable application timeline events (owned through the application/user
-- FK cascade) and an opt-in email reminder preference. Reminder delivery uses
-- the existing app.email_outbox contract.

ALTER TABLE app.job_preference
  ADD COLUMN IF NOT EXISTS email_reminders boolean NOT NULL DEFAULT false;

ALTER TABLE app.cover_letter
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

CREATE TABLE IF NOT EXISTS app.application_event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  application_id uuid NOT NULL REFERENCES app.application(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  kind text NOT NULL
    CHECK (kind IN (
      'created', 'stage_changed', 'note_updated', 'follow_up_updated',
      'resume_updated', 'cover_letter_updated', 'details_updated'
    )),
  from_stage text
    CHECK (from_stage IS NULL OR from_stage IN (
      'saved', 'resume_ready', 'applied', 'interview', 'offer',
      'rejected', 'withdrawn'
    )),
  to_stage text
    CHECK (to_stage IS NULL OR to_stage IN (
      'saved', 'resume_ready', 'applied', 'interview', 'offer',
      'rejected', 'withdrawn'
    )),
  note text,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS application_event_user_application_idx
  ON app.application_event (user_id, application_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS application_event_application_idx
  ON app.application_event (application_id, created_at DESC, id DESC);

-- Existing applications predate timeline tracking; seed one creation event so
-- history is never empty after upgrading.
INSERT INTO app.application_event (application_id, user_id, kind, to_stage, note, created_at)
SELECT a.id, a.user_id, 'created', a.stage, a.note, a.created_at
FROM app.application a
WHERE NOT EXISTS (
  SELECT 1 FROM app.application_event e WHERE e.application_id = a.id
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
    RAISE EXCEPTION 'unsupported database % for saved-jobs tracker grants', current_database();
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
    EXECUTE format(
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.application_event TO %I',
      api_role
    );
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ai_role) THEN
    EXECUTE format('GRANT SELECT ON TABLE app.application_event TO %I', ai_role);
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ro_role) THEN
    EXECUTE format('GRANT SELECT ON TABLE app.application_event TO %I', ro_role);
  END IF;
END $$;
