{{ config(materialized='view') }}

with last_emit as (
  select distinct on (job_key) job_key, content_hash, emitted_at
  from {{ source('ops', 'session_emit') }}
  order by job_key, emitted_at desc
)
select
  j.job_key,
  j.source,
  j.external_id,
  j.canonical_url as url,
  j.title,
  j.company,
  j.location,
  j.work_type,
  j.salary_text,
  j.extra,
  j.role_family,
  j.score,
  j.first_seen,
  j.last_seen,
  j.last_verified_at,
  j.expires_at,
  j.content_hash,
  le.emitted_at as last_emitted_at
from {{ source('silver', 'job') }} j
left join last_emit le on le.job_key = j.job_key
where j.eligible
  and j.status = 'active'
  and (j.expires_at is null or j.expires_at > now())
  and (
    (le.job_key is null and j.first_seen >= now() - interval '7 days')
    or (le.job_key is not null and le.content_hash is distinct from j.content_hash)
  )
