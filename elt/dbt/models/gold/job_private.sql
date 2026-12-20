{{ config(
    materialized='view',
    post_hook=["select gold.protect_job_private()"]
) }}

-- Internal-only relation with raw JD text. Never granted to public read roles.
select
  j.job_key,
  j.source,
  j.external_id,
  j.canonical_url,
  j.title,
  j.company,
  j.description,
  j.content_hash,
  j.status,
  j.first_seen,
  j.last_seen,
  j.last_verified_at
from {{ source('silver', 'job') }} j
