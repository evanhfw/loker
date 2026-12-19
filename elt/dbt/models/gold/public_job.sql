{{ config(materialized='view') }}

with extract as (
  select content_hash, payload, updated_at
  from {{ source('silver', 'job_extract') }}
)
select
  j.job_key,
  j.source,
  j.external_id,
  j.canonical_url as url,
  j.title,
  j.company,
  j.location,
  j.city_bucket,
  j.role_family,
  coalesce(e.payload->'skills', '[]'::jsonb) as skills,
  (e.payload->>'min_years')::integer as min_years,
  (e.payload->>'max_years')::integer as max_years,
  e.payload->>'level' as level,
  e.payload->>'summary_2sent' as summary_2sent,
  e.payload->>'work_arrangement' as work_arrangement,
  e.payload->>'employment_type' as employment_type,
  j.salary_min,
  j.salary_max,
  j.salary_currency,
  j.apply_url,
  j.posted_at,
  j.expires_at,
  j.first_seen,
  j.last_seen,
  j.last_verified_at,
  j.eligible,
  j.content_hash,
  e.payload as extraction,
  e.updated_at as extracted_at
from {{ source('silver', 'job') }} j
left join extract e on e.content_hash = j.content_hash
where j.status = 'active'
