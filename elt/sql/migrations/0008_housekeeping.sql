-- 0008_housekeeping.sql — reversible housekeeping backups/log + retention indexes (issue #29)
-- `loker-pipeline housekeeping --apply` copies affected rows here before deleting or
-- updating them, and records each action in ops.housekeeping_log.

CREATE TABLE IF NOT EXISTS ops.housekeeping_backup (
  id bigserial PRIMARY KEY,
  created_at timestamptz NOT NULL DEFAULT now(),
  action text NOT NULL,
  target_table text NOT NULL,
  row_data jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS ops_housekeeping_backup_action_idx
  ON ops.housekeeping_backup (action, created_at DESC);

CREATE TABLE IF NOT EXISTS ops.housekeeping_log (
  id bigserial PRIMARY KEY,
  created_at timestamptz NOT NULL DEFAULT now(),
  run_id text,
  mode text NOT NULL,
  action text NOT NULL,
  target_table text,
  rows_affected integer NOT NULL DEFAULT 0,
  details jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS ops_housekeeping_log_created_idx
  ON ops.housekeeping_log (created_at DESC);

CREATE INDEX IF NOT EXISTS bronze_fetch_requested_idx ON bronze.fetch (requested_at);
CREATE INDEX IF NOT EXISTS silver_ingest_error_at_idx ON silver.ingest_error (at);
CREATE INDEX IF NOT EXISTS ops_alert_log_at_idx ON ops.alert_log (at);
