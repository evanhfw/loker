-- Source yield daily aggregates must stay bounded and consistent.
select run_day, source, 'negative yield counters' as failure
from {{ ref('source_yield') }}
where fetched < 0 or parsed < 0 or new_jobs < 0 or kept < 0 or error_queries < 0
union all
select run_day, source, 'parsed exceeds fetched' as failure
from {{ ref('source_yield') }}
where parsed > fetched
