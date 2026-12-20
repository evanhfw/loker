-- Public contract must not expose raw JD columns or repeat raw JD text.
with forbidden_columns as (
  select column_name as failure
  from information_schema.columns
  where table_schema = '{{ target.schema }}'
    and table_name = 'public_job'
    and lower(column_name) in (
      'description', 'raw_description', 'raw_jd', 'jd', 'jd_text', 'job_description'
    )
),
missing_private_jd as (
  select 'job_private.description missing' as failure
  where not exists (
    select 1
    from information_schema.columns
    where table_schema = '{{ target.schema }}'
      and table_name = 'job_private'
      and column_name = 'description'
  )
),
leaked_description as (
  select 'raw description leaked into summary' as failure
  from {{ ref('public_job') }} p
  join {{ source('silver', 'job') }} j on j.job_key = p.job_key
  where length(btrim(coalesce(j.description, ''))) >= 20
    and position(lower(btrim(j.description)) in lower(p.summary)) > 0
)
select * from forbidden_columns
union all
select * from missing_private_jd
union all
select * from leaked_description
