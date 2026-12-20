{{ config(materialized='view') }}

with base as (
  select
    j.source,
    j.status,
    j.description,
    e.content_hash as extract_hash,
    e.payload
  from {{ source('silver', 'job') }} j
  left join {{ source('silver', 'job_extract') }} e
    on e.content_hash = j.content_hash
  where j.status = 'active'
)
select
  case when grouping(source) = 1 then 'ALL' else source end as source,
  count(*) as active_jobs,
  count(*) filter (where nullif(trim(coalesce(description, '')), '') is not null) as with_description,
  count(*) filter (where extract_hash is not null) as extracted_jobs,
  count(*) filter (
    where extract_hash is not null
      and nullif(trim(coalesce(description, '')), '') is not null
  ) as extracted_with_description,
  round(
    count(*) filter (where extract_hash is not null)::numeric / nullif(count(*), 0), 3
  ) as extraction_rate,
  round(
    count(*) filter (
      where extract_hash is not null
        and nullif(trim(coalesce(description, '')), '') is not null
    )::numeric
      / nullif(count(*) filter (where nullif(trim(coalesce(description, '')), '') is not null), 0),
    3
  ) as description_extraction_rate,
  count(*) filter (
    where extract_hash is not null
      and jsonb_typeof(payload->'skills') = 'array'
      and jsonb_array_length(payload->'skills') > 0
  ) as with_skills,
  count(*) filter (where extract_hash is not null and payload->>'level' is not null) as with_level,
  count(*) filter (where extract_hash is not null and payload->>'summary_2sent' is not null) as with_summary,
  count(*) filter (where extract_hash is not null and payload->>'min_years' is not null) as with_min_years
from base
group by grouping sets ((), (source))
