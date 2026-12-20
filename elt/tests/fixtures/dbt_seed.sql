-- Deterministic sanitized seed for dbt tests (CI/local ephemeral Postgres only).
-- No PII, credentials, or live source rows. Raw description is a sentinel that
-- the public-job privacy tests assert never reaches gold.public_job.

INSERT INTO config.source (
  source, adapter, enabled, rate_rps, jitter_ms, tier, parser_version, bonus,
  zombie_after_days, ttl_days, detail_strategy, detail_blocked_reason, notes
) VALUES
  ('glints', 'glints', true, 1.5, 400, 'keyword', 'v1', 0, 14, 7,
   'jsonld_microdata', NULL, 'fixture source'),
  ('karirhub', 'karirhub', true, 1.2, 400, 'keyword', 'v1', 0, 21, 21,
   'html_detail', NULL, 'fixture source');

INSERT INTO ops.run (run_id, kind, started_at, finished_at, status, fetched, parsed, new_jobs, errors, meta)
VALUES ('seed-run', 'discovery', now() - interval '1 hour', now() - interval '55 minutes',
        'ok', 10, 10, 3, 0, '{}'::jsonb);

INSERT INTO ops.run_query_stat (run_id, query_id, source, fetched, parsed, new_count, kept, error, duration_ms)
VALUES ('seed-run', 'disc.glints.data analyst', 'glints', 10, 10, 3, 3, NULL, 120);

INSERT INTO bronze.fetch (
  run_id, source, query_id, url, requested_at, http_status, content_type, bytes,
  sha256, body_path, parser_version, parse_ok, error
) VALUES (
  'seed-run', 'glints', 'disc.glints.data analyst', 'https://example.invalid/listing',
  now() - interval '1 hour', 200, 'text/html', 128, repeat('a', 64), NULL, 'v1', true, NULL
);

INSERT INTO silver.job (
  job_key, source, external_id, canonical_url, title, title_norm, company, company_norm,
  city_bucket, dedupe_sig, location, work_type, salary_text, extra, description,
  summary, skill_tags, level, company_domain, company_logo_url, company_verified,
  posted_at, expires_at, apply_url, salary_min, salary_max, salary_currency,
  work_arrangement, employment_type, role_family, location_focus, is_remote, fresh_flag,
  score, eligible, reject_reason, first_seen, last_seen, last_verified_at, status, content_hash
) VALUES
  -- Published representative: active, fresh, dedupe winner (score 10).
  (101, 'glints', 'g101', 'https://example.com/jobs/101', 'Data Analyst', 'data analyst',
   'Example Corp', 'example corp', 'jakarta', 'data analyst|example corp|jakarta',
   'Jakarta', 'Full time', '', '', 'UNIQUE_RAW_JD_SENTINEL_JOBS_101 private description text only',
   'Data Analyst at Example Corp. Hybrid role in Jakarta.', ARRAY['SQL', 'python'], 'entry',
   'example.com', 'https://example.com/logo.png', true,
   now() - interval '3 days', now() + interval '10 days', 'https://example.com/jobs/101/apply',
   10000000, 15000000, 'idr', 'hybrid', 'full_time', 'data_ai', true, false, false,
   10, true, NULL, now() - interval '3 days', now() - interval '2 days',
   now() - interval '1 day', 'active', 'h101'),
  -- Duplicate cluster candidate; lower score loses dedupe.
  (102, 'glints', 'g102', 'https://example.com/jobs/102', 'Data Analyst', 'data analyst',
   'Example Corp', 'example corp', 'jakarta', 'data analyst|example corp|jakarta',
   'Jakarta', 'Full time', '', '', 'UNIQUE_RAW_JD_SENTINEL_JOBS_102 private description text only',
   NULL, ARRAY['sql'], NULL, NULL, NULL, false,
   now() - interval '4 days', NULL, NULL, NULL, NULL, NULL,
   NULL, NULL, 'data_ai', true, false, false,
   2, true, NULL, now() - interval '4 days', now() - interval '2 days',
   now() - interval '2 days', 'active', 'h102'),
  -- Unverified company metadata should be nulled in public_job; metadata fallback summary.
  (103, 'karirhub', 'k103', 'https://example.invalid/jobs/103', 'Operations Analyst',
   'operations analyst', 'Example Ops', 'example ops', 'surabaya', 'operations analyst|example ops|surabaya',
   'Surabaya', 'Contract', '', '', NULL,
   NULL, '{}', NULL, 'example.org', 'https://example.org/logo.png', false,
   now() - interval '4 days', NULL, NULL, NULL, NULL, NULL,
   NULL, 'Contract', NULL, true, false, false,
   0, false, 'bukan peran data/AI', now() - interval '4 days', now() - interval '2 days',
   now() - interval '1 day', 'active', 'h103'),
  -- Freshness/status violation rows: never published. If a contract rule regresses,
  -- public_job_fresh_active / public_job_no_raw_jd fails against these rows.
  (201, 'glints', 'g201', 'https://example.com/jobs/201', 'Stale Analyst', 'stale analyst',
   'Example Corp', 'example corp', 'jakarta', 'stale analyst|example corp|jakarta',
   'Jakarta', 'Full time', '', '', 'RAW_JD_SENTINEL_STALE_201 private description text only',
   'Stale Analyst at Example Corp.', ARRAY['sql'], 'entry', NULL, NULL, false,
   now() - interval '2 days', now() + interval '10 days', NULL, NULL, NULL, NULL,
   'hybrid', 'full_time', 'data_ai', true, false, false,
   5, true, NULL, now() - interval '2 days', now() - interval '1 day',
   now() - interval '1 hour', 'stale', 'h201'),
  (202, 'glints', 'g202', 'https://example.com/jobs/202', 'Closed Analyst', 'closed analyst',
   'Example Corp', 'example corp', 'jakarta', 'closed analyst|example corp|jakarta',
   'Jakarta', 'Full time', '', '', 'RAW_JD_SENTINEL_CLOSED_202 private description text only',
   'Closed Analyst at Example Corp.', ARRAY['sql'], 'entry', NULL, NULL, false,
   now() - interval '2 days', now() + interval '10 days', NULL, NULL, NULL, NULL,
   'hybrid', 'full_time', 'data_ai', true, false, false,
   5, true, NULL, now() - interval '2 days', now() - interval '1 day',
   now() - interval '1 hour', 'closed', 'h202'),
  (203, 'glints', 'g203', 'https://example.com/jobs/203', 'Zombie Analyst', 'zombie analyst',
   'Example Corp', 'example corp', 'jakarta', 'zombie analyst|example corp|jakarta',
   'Jakarta', 'Full time', '', '', 'RAW_JD_SENTINEL_ZOMBIE_203 private description text only',
   'Zombie Analyst at Example Corp.', ARRAY['sql'], 'entry', NULL, NULL, false,
   now() - interval '2 days', now() + interval '10 days', NULL, NULL, NULL, NULL,
   'hybrid', 'full_time', 'data_ai', true, false, false,
   5, true, NULL, now() - interval '2 days', now() - interval '1 day',
   now() - interval '1 hour', 'zombie', 'h203'),
  -- Active but expired / past TTL: must be omitted by freshness cutoff.
  (204, 'glints', 'g204', 'https://example.com/jobs/204', 'Expired Analyst', 'expired analyst',
   'Example Corp', 'example corp', 'jakarta', 'expired analyst|example corp|jakarta',
   'Jakarta', 'Full time', '', '', 'RAW_JD_SENTINEL_EXPIRED_204 private description text only',
   'Expired Analyst at Example Corp.', ARRAY['sql'], 'entry', NULL, NULL, false,
   now() - interval '2 days', now() - interval '1 day', NULL, NULL, NULL, NULL,
   'hybrid', 'full_time', 'data_ai', true, false, false,
   5, true, NULL, now() - interval '2 days', now() - interval '1 day',
   now() - interval '1 hour', 'active', 'h204'),
  (205, 'glints', 'g205', 'https://example.com/jobs/205', 'Old TTL Analyst', 'old ttl analyst',
   'Example Corp', 'example corp', 'jakarta', 'old ttl analyst|example corp|jakarta',
   'Jakarta', 'Full time', '', '', 'RAW_JD_SENTINEL_OLDTTL_205 private description text only',
   'Old TTL Analyst at Example Corp.', ARRAY['sql'], 'entry', NULL, NULL, false,
   now() - interval '20 days', NULL, NULL, NULL, NULL, NULL,
   'hybrid', 'full_time', 'data_ai', true, false, false,
   5, true, NULL, now() - interval '20 days', now() - interval '1 day',
   now() - interval '10 days', 'active', 'h205'),
  -- Missing company: excluded by required-field filter.
  (206, 'glints', 'g206', 'https://example.com/jobs/206', 'No Company Analyst', 'no company analyst',
   '   ', '', 'jakarta', 'no company analyst||jakarta',
   'Jakarta', 'Full time', '', '', 'RAW_JD_SENTINEL_NOCOMPANY_206 private description text only',
   'No Company Analyst.', ARRAY['sql'], 'entry', NULL, NULL, false,
   now() - interval '2 days', NULL, NULL, NULL, NULL, NULL,
   'hybrid', 'full_time', 'data_ai', true, false, false,
   5, true, NULL, now() - interval '2 days', now() - interval '1 day',
   now() - interval '1 hour', 'active', 'h206');

SELECT setval(pg_get_serial_sequence('silver.job', 'job_key'), 1000, true);

INSERT INTO silver.job_extract (content_hash, extractor_version, payload, evidence)
VALUES (
  'h101', 'rules-v1',
  '{"schema_version":1,"skills":["SQL","Python"],"min_years":0,"max_years":null,"level":"entry",
    "summary_2sent":"Data Analyst at Example Corp. Hybrid role in Jakarta.","work_arrangement":"hybrid",
    "employment_type":"full_time","salary_min":10000000,"salary_max":15000000,"salary_currency":"IDR",
    "confidence":{},"sources":{}}'::jsonb,
  '{}'::jsonb
);

INSERT INTO ops.session_emit (job_key, session_id, emitted_at, score, content_hash)
VALUES (101, 'seed-session', now() - interval '1 day', 10, 'h101');
