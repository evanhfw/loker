-- Public rows must be active, unexpired, and verified within source TTL.
with bad as (
  select p.job_key
  from {{ ref('public_job') }} p
  join {{ source('silver', 'job') }} j on j.job_key = p.job_key
  left join {{ source('config', 'source') }} s on s.source = j.source
  where j.status <> 'active'
     or p.last_verified_at is null
     or p.last_verified_at < now() - make_interval(days => coalesce(s.ttl_days, 7))
     or (j.expires_at is not null and j.expires_at <= now())
)
select * from bad
