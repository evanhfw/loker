-- 0003_job_metadata.sql — metadata enrichment + status stale (P0.1 / P0.2, 19 Des 2026)
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS last_verified_at timestamptz;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS expires_at timestamptz;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS apply_url text;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS salary_min bigint;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS salary_max bigint;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS salary_currency text;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS work_arrangement text;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS employment_type text;

UPDATE silver.job SET last_verified_at = COALESCE(last_verified_at, last_seen) WHERE last_verified_at IS NULL;

ALTER TABLE silver.job DROP CONSTRAINT IF EXISTS job_status_check;
ALTER TABLE silver.job DROP CONSTRAINT IF EXISTS silver_job_status_check;
ALTER TABLE silver.job ADD CONSTRAINT silver_job_status_check
  CHECK (status IN ('active', 'closed', 'zombie', 'stale'));

CREATE INDEX IF NOT EXISTS silver_job_verify_idx ON silver.job (status, last_verified_at);

ALTER TABLE config.source ADD COLUMN IF NOT EXISTS ttl_days integer NOT NULL DEFAULT 7;
