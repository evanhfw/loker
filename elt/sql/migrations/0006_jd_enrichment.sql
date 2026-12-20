-- 0006_jd_enrichment.sql — JD detail strategy metadata + coverage snapshots (issue #8)
-- Raw JD stays in silver.job.description (private backend); gold coverage exposes
-- aggregate counts only. config.source documents each source's detail strategy and
-- any documented blocking reason for remaining JD gaps.

ALTER TABLE config.source ADD COLUMN IF NOT EXISTS detail_strategy text;
ALTER TABLE config.source ADD COLUMN IF NOT EXISTS detail_blocked_reason text;

CREATE TABLE IF NOT EXISTS ops.jd_coverage_snapshot (
  id bigserial PRIMARY KEY,
  run_id text,
  captured_at timestamptz NOT NULL DEFAULT now(),
  source text NOT NULL,
  active_jobs integer NOT NULL DEFAULT 0,
  eligible_active integer NOT NULL DEFAULT 0,
  active_with_description integer NOT NULL DEFAULT 0,
  eligible_with_description integer NOT NULL DEFAULT 0,
  active_coverage numeric(6,4),
  eligible_coverage numeric(6,4),
  detail_blocked_reason text
);
CREATE INDEX IF NOT EXISTS ops_jd_coverage_snapshot_source_idx
  ON ops.jd_coverage_snapshot (source, captured_at DESC);
CREATE INDEX IF NOT EXISTS ops_jd_coverage_snapshot_captured_idx
  ON ops.jd_coverage_snapshot (captured_at DESC);

-- Supports coverage queries and eligible-first enrichment without scanning the full table.
CREATE INDEX IF NOT EXISTS silver_job_description_missing_idx
  ON silver.job (source, eligible, status)
  WHERE status = 'active' AND (description IS NULL OR length(btrim(description)) < 20);
