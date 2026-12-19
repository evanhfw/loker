
select job_key, level, work_arrangement, employment_type
from {{ ref('public_job') }}
where (level is not null and level not in ('internship', 'entry', 'junior', 'mid', 'senior'))
   or (work_arrangement is not null and work_arrangement not in ('remote', 'hybrid', 'onsite'))
   or (
     employment_type is not null
     and employment_type not in ('full_time', 'part_time', 'contract', 'internship', 'temporary', 'freelance')
   )
