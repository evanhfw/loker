{{ config(materialized='view') }}

with q as (
  select
    source,
    sum(fetched) as fetched,
    sum(parsed) as parsed,
    sum(new_count) as new_jobs,
    sum(kept) as kept
  from {{ source('ops', 'run_query_stat') }}
  where query_id <> 'sweep'
  group by source
),
ev as (
  select j.source, count(*) as emitted
  from {{ source('ops', 'session_emit') }} e
  join {{ source('silver', 'job') }} j using (job_key)
  group by j.source
),
vd as (
  select
    j.source,
    count(*) filter (where v.verdict = 'pick') as picks,
    count(*) filter (where v.verdict = 'skip') as skips
  from {{ source('ops', 'session_verdict') }} v
  join {{ source('silver', 'job') }} j using (job_key)
  group by j.source
)
select
  q.source,
  q.fetched,
  q.parsed,
  q.new_jobs,
  q.kept,
  coalesce(ev.emitted, 0) as emitted,
  coalesce(vd.picks, 0) as picks,
  coalesce(vd.skips, 0) as skips
from q
left join ev on ev.source = q.source
left join vd on vd.source = q.source
