{{ config(materialized='view') }}

select
  f.source,
  f.fetched,
  f.parsed,
  f.new_jobs,
  f.kept,
  f.emitted,
  f.picks,
  f.skips,
  round(f.picks::numeric / nullif(f.emitted, 0), 3) as pick_rate,
  (
    select round(avg(case when b.parse_ok then 1 else 0 end)::numeric, 3)
    from {{ source('bronze', 'fetch') }} b
    where b.source = f.source
      and b.parse_ok is not null
      and coalesce(b.query_id, '') <> 'sweep'
  ) as parse_ok_rate
from {{ ref('source_funnel') }} f
