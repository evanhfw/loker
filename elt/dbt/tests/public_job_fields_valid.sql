-- Required fields must be non-empty, URLs/domains well formed, and enums known.
with public_rows as (
  select * from {{ ref('public_job') }}
),
bad as (
  select job_key, 'required field empty' as failure
  from public_rows
  where btrim(coalesce(title, '')) = ''
     or btrim(coalesce(company, '')) = ''
     or btrim(coalesce(location, '')) = ''
     or btrim(coalesce(summary, '')) = ''
     or btrim(coalesce(salary_display, '')) = ''
     or btrim(coalesce(apply_url, '')) = ''
     or btrim(coalesce(source, '')) = ''
     or btrim(coalesce(slug, '')) = ''
  union all
  select job_key, 'invalid apply_url' as failure
  from public_rows
  where apply_url !~ '^https?://[^[:space:]]+$'
  union all
  select job_key, 'invalid company_domain' as failure
  from public_rows
  where company_domain is not null
    and company_domain !~ '^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$'
  union all
  select job_key, 'invalid company_logo_url' as failure
  from public_rows
  where company_logo_url is not null
    and company_logo_url !~ '^https://[^[:space:]]+$'
  union all
  select job_key, 'unverified company metadata exposed' as failure
  from public_rows
  where not company_verified
    and (company_domain is not null or company_logo_url is not null)
  union all
  select job_key, 'invalid salary range' as failure
  from public_rows
  where salary_min < 0
     or salary_max < 0
     or (salary_min is not null and salary_max is not null and salary_min > salary_max)
     or (salary_currency is not null and btrim(salary_currency) = '')
  union all
  select job_key, 'invalid work arrangement' as failure
  from public_rows
  where work_arrangement not in ('remote', 'hybrid', 'onsite', 'unknown')
  union all
  select job_key, 'invalid employment type' as failure
  from public_rows
  where employment_type not in (
    'full_time', 'part_time', 'contract', 'temporary', 'freelance', 'internship', 'unspecified'
  )
  union all
  select job_key, 'invalid level' as failure
  from public_rows
  where level is not null
    and level not in ('internship', 'entry', 'mid', 'senior', 'lead')
  union all
  select job_key, 'empty skill tag' as failure
  from public_rows
  where exists (
    select 1 from unnest(skill_tags) as t where btrim(t) = ''
  )
  union all
  select job_key, 'not verified' as failure
  from public_rows
  where verified is not true
  union all
  select job_key, 'posted_at in future' as failure
  from public_rows
  where posted_at > now() + interval '1 day'
)
select * from bad
