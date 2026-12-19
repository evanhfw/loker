{{ config(materialized='view') }}

with base as (
  select
    j.source,
    j.status,
    j.eligible,
    j.description,
    c.detail_strategy,
    c.detail_blocked_reason
  from {{ source('silver', 'job') }} j
  left join {{ source('config', 'source') }} c on c.source = j.source
)
select
  source,
  max(detail_strategy) as detail_strategy,
  max(detail_blocked_reason) as detail_blocked_reason,
  count(*) filter (where status = 'active') as active_jobs,
  count(*) filter (where status = 'active' and eligible) as eligible_active,
  count(*) filter (
    where status = 'active'
      and description is not null
      and length(btrim(description)) >= 20
  ) as active_with_description,
  count(*) filter (
    where status = 'active'
      and eligible
      and description is not null
      and length(btrim(description)) >= 20
  ) as eligible_with_description,
  coalesce(round(
    count(*) filter (
      where status = 'active'
        and description is not null
        and length(btrim(description)) >= 20
    )::numeric / nullif(count(*) filter (where status = 'active'), 0),
    4
  ), 0) as active_coverage,
  coalesce(round(
    count(*) filter (
      where status = 'active'
        and eligible
        and description is not null
        and length(btrim(description)) >= 20
    )::numeric / nullif(count(*) filter (where status = 'active' and eligible), 0),
    4
  ), 0) as eligible_coverage
from base
group by source
