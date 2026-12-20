-- Freshness table counts must be bounded and match the silver status buckets.
with freshness as (
  select * from {{ ref('job_freshness') }}
)
select source, 'freshness counters invalid' as failure
from freshness
where active_jobs < 0
   or stale_jobs < 0
   or zombie_jobs < 0
   or closed_jobs < 0
   or total_jobs < 0
   or active_jobs + stale_jobs + zombie_jobs + closed_jobs <> total_jobs
union all
select 'ALL', 'freshness ALL row does not match source rows' as failure
where (
  select total_jobs from freshness where source = 'ALL'
) <> (
  select coalesce(sum(total_jobs), 0) from freshness where source <> 'ALL'
)
