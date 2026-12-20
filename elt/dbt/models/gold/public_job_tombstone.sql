{{ config(
    materialized='view',
    post_hook=[
      "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loker_api') THEN GRANT SELECT ON {{ this }} TO loker_api; END IF; IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loker_api_staging') THEN GRANT SELECT ON {{ this }} TO loker_api_staging; END IF; END $$"
    ]
) }}

-- Minimal closed/stale tombstone for the public detail page (banner + similar jobs).
-- Search/list APIs must read gold.public_job only, never this view.
select
  job_key,
  coalesce(
    nullif(
      trim(both '-' from regexp_replace(lower(title), '[^a-z0-9]+', '-', 'g')),
      ''
    ),
    'job'
  ) || '-' || job_key::text as slug,
  source,
  title,
  company,
  location,
  coalesce(role_family, '') as role_family,
  coalesce(city_bucket, '') as city_bucket,
  canonical_url as url,
  case
    when status = 'active' and expires_at is not null and expires_at <= now() then 'closed'
    else status
  end as status,
  status_reason,
  coalesce(last_checked_at, last_verified_at, last_seen) as last_checked_at,
  last_verified_at,
  expires_at
from {{ source('silver', 'job') }}
where status in ('closed', 'stale', 'zombie')
   or (status = 'active' and expires_at is not null and expires_at <= now())
