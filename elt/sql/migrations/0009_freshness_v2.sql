-- 0009_freshness_v2.sql — freshness lifecycle v2: expiry, verification timestamps,
-- close reports inbox, daily sweep budgets, and public read grants (issue #11).

-- ------------------------------------------------------------------ lifecycle fields
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS last_checked_at timestamptz;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS closed_at timestamptz;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS status_reason text;

UPDATE silver.job
SET last_checked_at = COALESCE(last_checked_at, last_verified_at, last_seen)
WHERE last_checked_at IS NULL;

UPDATE silver.job
SET closed_at = COALESCE(closed_at, last_verified_at, last_seen)
WHERE status = 'closed' AND closed_at IS NULL;

-- Portal sources use the 7-day default TTL; company/ATS sources use 14 days.
UPDATE config.source
SET ttl_days = CASE WHEN zombie_after_days <= 14 THEN 7 ELSE 14 END;

CREATE INDEX IF NOT EXISTS silver_job_expiry_idx
  ON silver.job (expires_at)
  WHERE status = 'active' AND expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS silver_job_sweep_priority_idx
  ON silver.job (status, last_verified_at, last_seen)
  WHERE eligible;
CREATE INDEX IF NOT EXISTS silver_job_checked_idx
  ON silver.job (status, last_checked_at);

-- ------------------------------------------------------------------ close reports inbox
-- No raw PII: reporter_key is an opaque hash of the reporter identity; reason is a code.
CREATE TABLE IF NOT EXISTS ops.close_report (
  id bigserial PRIMARY KEY,
  job_key bigint NOT NULL REFERENCES silver.job(job_key) ON DELETE CASCADE,
  reporter_key text NOT NULL CHECK (length(reporter_key) >= 16),
  reason text,
  status text NOT NULL DEFAULT 'open'
    CHECK (status IN ('open', 'accepted', 'rejected')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  processed_at timestamptz,
  UNIQUE (job_key, reporter_key)
);
CREATE INDEX IF NOT EXISTS ops_close_report_status_idx
  ON ops.close_report (status, job_key);
CREATE INDEX IF NOT EXISTS ops_close_report_job_idx
  ON ops.close_report (job_key);

-- ------------------------------------------------------------------ daily sweep budgets
CREATE TABLE IF NOT EXISTS ops.sweep_budget (
  source text NOT NULL,
  budget_date date NOT NULL,
  used integer NOT NULL DEFAULT 0 CHECK (used >= 0),
  daily_limit integer NOT NULL DEFAULT 0 CHECK (daily_limit >= 0),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, budget_date)
);

-- ------------------------------------------------------------------ grants
DO $$
DECLARE
  role_name text;
BEGIN
  FOREACH role_name IN ARRAY ARRAY['loker_web', 'loker_api', 'loker_api_staging'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
      CONTINUE;
    END IF;
    IF role_name = 'loker_web' THEN
      EXECUTE format('GRANT SELECT ON TABLE ops.close_report, ops.sweep_budget TO %I', role_name);
    ELSE
      -- Go API writes close reports and reads only the tombstone view for closed
      -- detail pages; no writes to silver except status fields and never raw JD.
      EXECUTE format('GRANT USAGE ON SCHEMA ops, gold, silver TO %I', role_name);
      EXECUTE format('GRANT SELECT, INSERT, UPDATE ON TABLE ops.close_report TO %I', role_name);
      EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE ops.close_report_id_seq TO %I', role_name);
      EXECUTE format('GRANT SELECT ON TABLE silver.job TO %I', role_name);
      EXECUTE format(
        'GRANT UPDATE (status, status_reason, last_checked_at, closed_at) ON TABLE silver.job TO %I',
        role_name
      );
      IF to_regclass('gold.public_job_tombstone') IS NOT NULL THEN
        EXECUTE format('GRANT SELECT ON TABLE gold.public_job_tombstone TO %I', role_name);
      END IF;
    END IF;
  END LOOP;
END $$;

-- The nightly pipeline role owns/runs ELT writes; these tables are created by
-- the migration admin role, so grant them explicitly as well.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loker_etl') THEN
    GRANT USAGE ON SCHEMA ops TO loker_etl;
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE ops.close_report, ops.sweep_budget TO loker_etl;
    GRANT USAGE, SELECT ON SEQUENCE ops.close_report_id_seq TO loker_etl;
  END IF;
END $$;
