-- 0007_jd_extract.sql — structured JD extraction cache + gold contract support
-- Cache is keyed by silver.job.content_hash; rerunning unchanged content is a cache hit.
CREATE TABLE IF NOT EXISTS silver.job_extract (
  content_hash text PRIMARY KEY,
  extractor_version text NOT NULL,
  payload jsonb NOT NULL,
  evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS silver_job_content_hash_idx ON silver.job (content_hash);
CREATE INDEX IF NOT EXISTS silver_job_extract_updated_idx ON silver.job_extract (updated_at);
