-- 0002_grants.sql — least-privilege app DB grants (prod/staging roles).
-- Runs as the database owner after 0001_schema.sql. The role set is selected
-- from current_database() so the same checked migration applies to both envs.
-- Update the mapping if the database names are renamed during review.

REVOKE ALL ON SCHEMA app FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA app FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA app FROM PUBLIC;

DO $$
DECLARE
  api_role text;
  ai_role text;
  ro_role text;
  table_name text;
  readable_tables text[] := ARRAY[
    'users', 'user_profile', 'cv_document', 'fact_bank_item',
    'tailored_resume', 'cover_letter', 'job_preference', 'saved_job',
    'application', 'daily_pick', 'queue_job', 'llm_usage',
    'email_outbox', 'close_report'
  ];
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
    RAISE EXCEPTION 'unsupported database % for Loker app grants', current_database();
  END IF;

  EXECUTE format('REVOKE ALL ON SCHEMA app FROM %I, %I, %I', api_role, ai_role, ro_role);
  EXECUTE format('GRANT USAGE ON SCHEMA app TO %I, %I, %I', api_role, ai_role, ro_role);

  -- Go API is the system of record and runs app CRUD/migrations.
  EXECUTE format(
    'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO %I',
    api_role
  );
  EXECUTE format(
    'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA app TO %I',
    api_role
  );

  -- Python AI reads app inputs (never app.sessions auth tokens) and owns
  -- queue/AI output writes; it never writes profile/fact bank facts.
  FOREACH table_name IN ARRAY readable_tables LOOP
    EXECUTE format('GRANT SELECT ON TABLE app.%I TO %I, %I', table_name, ai_role, ro_role);
  END LOOP;
  EXECUTE format('REVOKE ALL ON TABLE app.sessions FROM %I, %I', ai_role, ro_role);

  EXECUTE format(
    'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA app TO %I',
    ai_role
  );
  EXECUTE format(
    'GRANT UPDATE (status, parse_error, parsed_at, updated_at) ON app.cv_document TO %I',
    ai_role
  );
  EXECUTE format(
    'GRANT INSERT, UPDATE ON app.tailored_resume, app.cover_letter, app.daily_pick TO %I',
    ai_role
  );
  EXECUTE format(
    'GRANT INSERT ON app.queue_job, app.email_outbox, app.llm_usage TO %I',
    ai_role
  );
  EXECUTE format(
    'GRANT UPDATE (status, attempts, locked_by, locked_at, lease_expires_at, result, last_error, finished_at, updated_at) ON app.queue_job TO %I',
    ai_role
  );
  EXECUTE format(
    'GRANT UPDATE (status, attempts, last_error, provider_message_id, sent_at, updated_at) ON app.email_outbox TO %I',
    ai_role
  );

  -- Read-only web/analytics roles get SELECT on the readable tables (listed
  -- above) and no access to app.sessions, writes or DDL.
  EXECUTE format('REVOKE ALL ON TABLE app.sessions FROM %I', ro_role);
END $$;
