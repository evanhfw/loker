{{ config(materialized='view') }}

with base as (
  select
    source,
    status,
    first_seen,
    last_seen,
    posted_at,
    extract(epoch from (first_seen - posted_at)) / 3600.0 as lag_hours
  from {{ source('silver', 'job') }}
)
select
  case when grouping(source) = 1 then 'ALL' else source end as source,
  count(*) filter (where status = 'active') as active_jobs,
  count(*) filter (where status = 'stale') as stale_jobs,
  count(*) filter (where status = 'zombie') as zombie_jobs,
  count(*) filter (where status = 'closed') as closed_jobs,
  count(*) as total_jobs,
  round((percentile_cont(0.5) within group (order by lag_hours))::numeric, 1) as lag_p50_hours,
  round((percentile_cont(0.95) within group (order by lag_hours))::numeric, 1) as lag_p95_hours,
  round((percentile_cont(0.5) within group (
    order by extract(epoch from (now() - last_seen)) / 86400.0
  ))::numeric, 1) as last_seen_age_p50_days
from base
group by grouping sets ((), (source))
