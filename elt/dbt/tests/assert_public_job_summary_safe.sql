
select job_key, summary_2sent
from {{ ref('public_job') }}
where summary_2sent is not null
  and (
    length(summary_2sent) > 300
    or summary_2sent ~ E'[\\n\\r\\t]'
    or summary_2sent ~* '<[a-z/!][^>]*>'
    or regexp_count(summary_2sent, '[.!?](\\s|$)') > 2
  )
