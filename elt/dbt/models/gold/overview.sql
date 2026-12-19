{{ config(materialized='view') }}

select
  (select count(*) from {{ source('silver', 'job') }}) as total_jobs,
  (select count(*) from {{ source('silver', 'job') }} where eligible and status = 'active') as eligible_active,
  (select count(*) from {{ source('silver', 'job') }} where status = 'active') as active_jobs,
  (select count(*) from {{ source('silver', 'job') }} where status = 'zombie') as zombie_jobs,
  (select count(*) from {{ source('silver', 'job') }} where status = 'closed') as closed_jobs,
  (select count(*) from {{ source('ops', 'session_emit') }}) as emitted
