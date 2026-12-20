-- Synthetic public_job row for local load smoke only (no real job/user data).
CREATE SCHEMA gold;
CREATE TABLE gold.public_job (
  job_key bigint, slug text, cluster_key text, title text, company text,
  company_domain text, company_logo_url text, company_verified boolean,
  location text, work_arrangement text, employment_type text,
  salary_min bigint, salary_max bigint, salary_currency text, salary_display text,
  role_family text, level text, summary text, skill_tags text[], apply_url text,
  source text, verified boolean, last_verified_at timestamptz, posted_at timestamptz
);
INSERT INTO gold.public_job VALUES (
  1, 'data-analyst-flip-1', 'cluster-1', 'Data Analyst', 'Flip', 'flip.id', NULL, true,
  'Jakarta', 'hybrid', 'full_time', 10000000, 15000000, 'IDR',
  'IDR 10,000,000 - 15,000,000', 'data_ai', 'entry',
  'Data Analyst at Flip. Hybrid full-time role in Jakarta, listed via glints.',
  ARRAY['sql', 'python'], 'https://flip.id/careers/data-analyst-1', 'glints', true,
  '2026-12-19T02:15:00Z', '2026-12-18T09:00:00Z'
);
