{{ config(materialized='table') }}

with base as (
  select
    job_key,
    source,
    title,
    company,
    location,
    city_bucket,
    first_seen,
    md5(
      lower(coalesce(company_norm, '')) || '|' ||
      lower(coalesce(title_norm, '')) || '|' ||
      lower(coalesce(city_bucket, ''))
    ) as cluster_key
  from {{ source('silver', 'job') }}
)
select
  job_key,
  source,
  title,
  company,
  location,
  city_bucket,
  first_seen,
  cluster_key,
  min(first_seen) over (partition by cluster_key) as cluster_first_seen,
  count(*) over (partition by cluster_key) as cluster_size,
  (first_seen - min(first_seen) over (partition by cluster_key)) <= interval '45 days' as within_window
from base
