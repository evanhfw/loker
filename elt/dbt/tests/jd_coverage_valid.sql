-- JD description coverage aggregates must stay bounded and consistent per source.
with coverage as (
  select * from {{ ref('jd_coverage') }}
)
select source, 'active_with_description > active_jobs' as failure
from coverage
where active_with_description > active_jobs
   or active_with_description < 0
union all
select source, 'eligible counters exceed active jobs' as failure
from coverage
where eligible_active > active_jobs
   or eligible_with_description > eligible_active
   or eligible_with_description > active_with_description
   or eligible_active < 0
   or eligible_with_description < 0
union all
select source, 'coverage rate out of bounds' as failure
from coverage
where active_coverage < 0 or active_coverage > 1
   or eligible_coverage < 0 or eligible_coverage > 1
union all
select source, 'coverage rate does not match counters' as failure
from coverage
where round(active_coverage, 4) <> coalesce(round(
        active_with_description::numeric / nullif(active_jobs, 0), 4), 0)
   or round(eligible_coverage, 4) <> coalesce(round(
        eligible_with_description::numeric / nullif(eligible_active, 0), 4), 0)
union all
select source, 'source missing from config.source' as failure
from coverage
where not exists (
  select 1 from {{ source('config', 'source') }} s where s.source = coverage.source
)
