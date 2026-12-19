{{ config(materialized='view') }}

select
  coalesce(role_family, 'other') as role_family,
  count(*) filter (where status = 'active') as active_jobs,
  count(*) filter (where status = 'zombie') as zombie_jobs,
  count(*) filter (where status = 'closed') as closed_jobs,
  count(*) as total_jobs
from {{ source('silver', 'job') }}
group by 1
