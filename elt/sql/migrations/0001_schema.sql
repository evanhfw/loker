-- 0001_schema.sql — pipeline Loker: config / bronze / silver / gold / ops
-- Dijalankan sebagai owner database `loker` (role loker_etl).

CREATE SCHEMA IF NOT EXISTS config;
CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS ops;

-- ------------------------------------------------------------------ config
CREATE TABLE IF NOT EXISTS config.source (
  source text PRIMARY KEY,
  adapter text NOT NULL,
  enabled boolean NOT NULL DEFAULT true,
  rate_rps numeric(6,3) NOT NULL DEFAULT 1.5,
  jitter_ms integer NOT NULL DEFAULT 500,
  tier text NOT NULL DEFAULT 'keyword',
  parser_version text NOT NULL DEFAULT 'v1',
  bonus integer NOT NULL DEFAULT 0,
  zombie_after_days integer NOT NULL DEFAULT 14,
  notes text
);

CREATE TABLE IF NOT EXISTS config.query (
  query_id text PRIMARY KEY,
  source text NOT NULL REFERENCES config.source(source) ON DELETE CASCADE,
  keyword text,
  kw_family text,
  location text,
  params jsonb NOT NULL DEFAULT '{}'::jsonb,
  tier text NOT NULL DEFAULT 'discovery',
  shard text,
  enabled boolean NOT NULL DEFAULT true,
  sort integer NOT NULL DEFAULT 100
);
CREATE INDEX IF NOT EXISTS config_query_tier_idx ON config.query (tier, shard) WHERE enabled;

CREATE TABLE IF NOT EXISTS config.taxonomy (
  family text NOT NULL,
  term text NOT NULL,
  mode text NOT NULL CHECK (mode IN ('include', 'exclude')),
  PRIMARY KEY (family, term, mode)
);

CREATE TABLE IF NOT EXISTS config.title_rule (
  term text NOT NULL,
  mode text NOT NULL CHECK (mode IN ('noise', 'block', 'boost')),
  PRIMARY KEY (term, mode)
);

CREATE TABLE IF NOT EXISTS config.location (
  term text PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('city', 'district', 'special'))
);

-- ------------------------------------------------------------------ bronze
CREATE TABLE IF NOT EXISTS bronze.fetch (
  fetch_id bigserial PRIMARY KEY,
  run_id text NOT NULL,
  source text NOT NULL,
  query_id text,
  url text NOT NULL,
  requested_at timestamptz NOT NULL DEFAULT now(),
  http_status integer,
  content_type text,
  bytes integer,
  sha256 text,
  body_path text,
  parser_version text,
  parse_ok boolean,
  error text
);
CREATE INDEX IF NOT EXISTS bronze_fetch_run_idx ON bronze.fetch (run_id);
CREATE INDEX IF NOT EXISTS bronze_fetch_run_source_idx ON bronze.fetch (run_id, source);

-- ------------------------------------------------------------------ silver
-- Satu baris = satu listing di satu portal (grain per portal).
CREATE TABLE IF NOT EXISTS silver.job (
  job_key bigserial PRIMARY KEY,
  source text NOT NULL,
  external_id text NOT NULL,
  canonical_url text NOT NULL,
  title text NOT NULL,
  title_norm text NOT NULL,
  company text,
  company_norm text,
  city_bucket text,
  dedupe_sig text,
  location text,
  work_type text,
  salary_text text,
  extra text,
  description text,
  posted_at timestamptz,
  role_family text,
  location_focus boolean NOT NULL DEFAULT false,
  is_remote boolean NOT NULL DEFAULT false,
  fresh_flag boolean NOT NULL DEFAULT false,
  score integer NOT NULL DEFAULT 0,
  eligible boolean NOT NULL DEFAULT false,
  reject_reason text,
  first_seen timestamptz NOT NULL DEFAULT now(),
  last_seen timestamptz NOT NULL DEFAULT now(),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed', 'zombie')),
  content_hash text,
  UNIQUE (source, external_id),
  UNIQUE (canonical_url)
);
CREATE INDEX IF NOT EXISTS silver_job_elig_idx ON silver.job (eligible, status, last_seen);
CREATE INDEX IF NOT EXISTS silver_job_sweep_idx ON silver.job (status, last_seen);
CREATE INDEX IF NOT EXISTS silver_job_dedupe_idx ON silver.job (dedupe_sig);
CREATE INDEX IF NOT EXISTS silver_job_role_idx ON silver.job (role_family);

CREATE TABLE IF NOT EXISTS silver.job_query_hit (
  job_key bigint NOT NULL REFERENCES silver.job(job_key) ON DELETE CASCADE,
  query_id text NOT NULL,
  first_seen_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  hit_count integer NOT NULL DEFAULT 1,
  PRIMARY KEY (job_key, query_id)
);

CREATE TABLE IF NOT EXISTS silver.ingest_error (
  id bigserial PRIMARY KEY,
  run_id text,
  source text,
  query_id text,
  url text,
  error text,
  at timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------------ ops
CREATE TABLE IF NOT EXISTS ops.run (
  run_id text PRIMARY KEY,
  kind text NOT NULL,
  started_at timestamptz NOT NULL,
  finished_at timestamptz,
  status text NOT NULL DEFAULT 'running',
  fetched integer NOT NULL DEFAULT 0,
  parsed integer NOT NULL DEFAULT 0,
  new_jobs integer NOT NULL DEFAULT 0,
  emitted integer NOT NULL DEFAULT 0,
  errors integer NOT NULL DEFAULT 0,
  meta jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS ops.run_query_stat (
  run_id text NOT NULL REFERENCES ops.run(run_id) ON DELETE CASCADE,
  query_id text NOT NULL,
  source text NOT NULL,
  fetched integer NOT NULL DEFAULT 0,
  parsed integer NOT NULL DEFAULT 0,
  new_count integer NOT NULL DEFAULT 0,
  kept integer NOT NULL DEFAULT 0,
  error text,
  duration_ms integer,
  PRIMARY KEY (run_id, query_id)
);

CREATE TABLE IF NOT EXISTS ops.session (
  session_id text PRIMARY KEY,
  created_at timestamptz NOT NULL,
  kind text NOT NULL DEFAULT 'auto',
  stats jsonb NOT NULL DEFAULT '{}'::jsonb,
  source_counts jsonb NOT NULL DEFAULT '{}'::jsonb,
  emitted integer NOT NULL DEFAULT 0,
  digest_md text
);

-- Emitted = job yang benar-benar masuk stdout ke agen pada satu sesi digest.
CREATE TABLE IF NOT EXISTS ops.session_emit (
  job_key bigint NOT NULL REFERENCES silver.job(job_key) ON DELETE CASCADE,
  session_id text NOT NULL,
  emitted_at timestamptz NOT NULL DEFAULT now(),
  score integer,
  content_hash text,
  PRIMARY KEY (job_key, session_id)
);
CREATE INDEX IF NOT EXISTS ops_session_emit_session_idx ON ops.session_emit (session_id);

CREATE TABLE IF NOT EXISTS ops.session_verdict (
  id bigserial PRIMARY KEY,
  session_id text NOT NULL,
  url text,
  title text,
  company text,
  location text,
  salary text,
  reason text,
  verdict text NOT NULL CHECK (verdict IN ('pick', 'skip')),
  job_key bigint REFERENCES silver.job(job_key),
  loaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ops_session_verdict_uniq
  ON ops.session_verdict (session_id, coalesce(url, ''), verdict);

CREATE TABLE IF NOT EXISTS ops.verdict_raw (
  session_id text PRIMARY KEY,
  path text NOT NULL,
  sha256 text NOT NULL,
  loaded_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ops.legacy_seen (
  key text PRIMARY KEY,
  kind text NOT NULL DEFAULT 'source_id'
);

CREATE TABLE IF NOT EXISTS ops.alert_log (
  id bigserial PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  kind text NOT NULL,
  message text,
  sent boolean NOT NULL DEFAULT false,
  error text
);
