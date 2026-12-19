-- 0005_close_report_v2.sql — close reports v2 (issue #11).
-- One report per reporter/job, no raw PII: reporter_key is an opaque SHA-256 hash.
-- user_id remains for authenticated reports; anonymous/public reporter tokens use
-- reporter_key only and never store emails, IPs, user agents or free-text notes.

ALTER TABLE app.close_report ALTER COLUMN user_id DROP NOT NULL;
ALTER TABLE app.close_report ADD COLUMN IF NOT EXISTS reporter_key text;

ALTER TABLE app.close_report DROP CONSTRAINT IF EXISTS close_report_user_id_job_key_key;
ALTER TABLE app.close_report DROP CONSTRAINT IF EXISTS close_report_reporter_key_check;
ALTER TABLE app.close_report ADD CONSTRAINT close_report_reporter_key_check
  CHECK (reporter_key IS NULL OR length(reporter_key) >= 32);

CREATE UNIQUE INDEX IF NOT EXISTS close_report_user_job_uniq
  ON app.close_report (user_id, job_key)
  WHERE user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS close_report_job_reporter_uniq
  ON app.close_report (job_key, reporter_key)
  WHERE reporter_key IS NOT NULL;

UPDATE app.close_report
SET reason = NULL
WHERE reason IS NOT NULL
  AND reason NOT IN ('closed', 'expired', 'not_found', 'other');
ALTER TABLE app.close_report DROP CONSTRAINT IF EXISTS close_report_reason_check;
ALTER TABLE app.close_report ADD CONSTRAINT close_report_reason_check
  CHECK (reason IS NULL OR reason IN ('closed', 'expired', 'not_found', 'other'));

CREATE INDEX IF NOT EXISTS close_report_job_created_idx
  ON app.close_report (job_key, created_at DESC);
