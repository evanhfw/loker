{{ config(materialized='view') }}

-- Daily source yield trend from completed ingest run stats (excludes sweeps).
select
  date_trunc('day', r.started_at) as run_day,
  qs.source,
  sum(qs.fetched) as fetched,
  sum(qs.parsed) as parsed,
  sum(qs.new_count) as new_jobs,
  sum(qs.kept) as kept,
  count(*) filter (where qs.error is not null) as error_queries
from {{ source('ops', 'run_query_stat') }} qs
join {{ source('ops', 'run') }} r on r.run_id = qs.run_id
where r.status = 'ok'
  and qs.query_id <> 'sweep'
group by 1, 2
