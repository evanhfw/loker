{{ config(
    materialized='view',
    post_hook=["select gold.grant_public_job_read()"]
) }}

-- Public job contract: active, fresh, deduplicated across sources, and free of
-- raw JD text. Raw description lives only in gold.job_private / silver.job.
with clustered as (
  select
    j.job_key,
    j.source,
    j.external_id,
    j.canonical_url,
    j.title,
    j.company,
    j.company_norm,
    j.location,
    j.city_bucket,
    j.work_type,
    j.salary_text,
    j.posted_at,
    j.first_seen,
    j.last_seen,
    j.last_verified_at,
    j.expires_at,
    j.role_family,
    j.is_remote,
    j.score,
    j.eligible,
    j.summary,
    j.description,
    j.skill_tags,
    j.level,
    j.company_domain,
    j.company_logo_url,
    j.company_verified,
    j.apply_url,
    j.salary_min,
    j.salary_max,
    j.salary_currency,
    j.work_arrangement,
    j.employment_type,
    c.cluster_key
  from {{ source('silver', 'job') }} j
  join {{ ref('job_cluster') }} c on c.job_key = j.job_key
  left join {{ source('config', 'source') }} s on s.source = j.source
  where j.status = 'active'
    and j.last_verified_at is not null
    and j.last_verified_at >= now() - make_interval(days => coalesce(s.ttl_days, 7))
    and (j.expires_at is null or j.expires_at > now())
    and nullif(btrim(j.title), '') is not null
    and nullif(btrim(j.company), '') is not null
    and j.canonical_url ~ '^https?://[^[:space:]]+$'
),
ranked as (
  select
    c.*,
    row_number() over (
      partition by c.cluster_key
      order by c.eligible desc, c.score desc, c.last_verified_at desc,
               c.last_seen desc, c.job_key asc
    ) as rn
  from clustered c
),
normalized as (
  select
    r.*,
    case
      when r.salary_min is not null and r.salary_max is not null and r.salary_min > r.salary_max
        then null
      else r.salary_min
    end as valid_salary_min,
    case
      when r.salary_min is not null and r.salary_max is not null and r.salary_min > r.salary_max
        then null
      else r.salary_max
    end as valid_salary_max,
    case
      when lower(coalesce(r.work_arrangement, '')) ~ '(remote|wfh|work from home)'
        or lower(coalesce(r.work_type, '')) ~ 'remote'
        or r.is_remote
        then 'remote'
      when lower(coalesce(r.work_arrangement, '')) ~ 'hybrid'
        or lower(coalesce(r.work_type, '')) ~ 'hybrid'
        then 'hybrid'
      when lower(coalesce(r.work_arrangement, '')) ~ '(onsite|on-site|office)'
        or lower(coalesce(r.work_type, '')) ~ '(onsite|on-site|office)'
        then 'onsite'
      else 'unknown'
    end as normalized_work_arrangement,
    case
      when lower(coalesce(r.employment_type, r.work_type, '')) ~ '(intern|magang)'
        then 'internship'
      when lower(coalesce(r.employment_type, r.work_type, '')) ~ '(part.?time|paruh)'
        then 'part_time'
      when lower(coalesce(r.employment_type, r.work_type, '')) ~ '(contract|kontrak)'
        then 'contract'
      when lower(coalesce(r.employment_type, r.work_type, '')) ~ '(temporary|temporer)'
        then 'temporary'
      when lower(coalesce(r.employment_type, r.work_type, '')) ~ '(freelance|freelancer)'
        then 'freelance'
      when lower(coalesce(r.employment_type, r.work_type, '')) ~ '(full.?time|permanent|tetap|penuh)'
        then 'full_time'
      else 'unspecified'
    end as normalized_employment_type,
    case
      when lower(btrim(coalesce(r.level, ''))) in ('internship', 'entry', 'mid', 'senior', 'lead')
        then lower(btrim(r.level))
      when lower(btrim(coalesce(r.level, ''))) ~ '^(intern|magang|trainee)'
        then 'internship'
      when lower(btrim(coalesce(r.level, ''))) ~ '^(entry|fresh|graduate|junior|jr)'
        then 'entry'
      when lower(btrim(coalesce(r.level, ''))) ~ '^(mid|intermediate)'
        then 'mid'
      when lower(btrim(coalesce(r.level, ''))) ~ '^(senior|sr)'
        then 'senior'
      when lower(btrim(coalesce(r.level, ''))) ~ '^(lead|principal|staff|head|manager|director)'
        then 'lead'
      when r.title ~* '(^|[^a-z])(intern|magang|trainee)([^a-z]|$)' then 'internship'
      when r.title ~* '(^|[^a-z])(fresh[ -]?grad|graduate|entry|junior|jr\.?)([^a-z]|$)' then 'entry'
      when r.title ~* '(^|[^a-z])(mid)([^a-z]|$)' then 'mid'
      when r.title ~* '(^|[^a-z])(senior|sr\.?)([^a-z]|$)' then 'senior'
      when r.title ~* '(^|[^a-z])(lead|principal|staff|head|manager|director)([^a-z]|$)' then 'lead'
      else null
    end as normalized_level,
    case
      when nullif(btrim(r.summary), '') is not null
        and not (
          length(btrim(coalesce(r.description, ''))) >= 20
          and position(lower(btrim(r.description)) in lower(btrim(r.summary))) > 0
        )
        then btrim(r.summary)
    end as safe_summary
  from ranked r
  where r.rn = 1
)
select
  n.job_key,
  coalesce(
    nullif(
      trim(both '-' from regexp_replace(lower(n.title), '[^a-z0-9]+', '-', 'g')),
      ''
    ),
    'job'
  ) || '-' || n.job_key::text as slug,
  n.cluster_key,
  btrim(n.title) as title,
  btrim(n.company) as company,
  case
    when n.company_verified
      and lower(btrim(coalesce(n.company_domain, ''))) ~ '^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$'
      then lower(btrim(n.company_domain))
    else null
  end as company_domain,
  case
    when n.company_verified
      and btrim(coalesce(n.company_logo_url, '')) ~ '^https://[^[:space:]]+$'
      then btrim(n.company_logo_url)
    else null
  end as company_logo_url,
  n.company_verified,
  coalesce(nullif(btrim(n.location), ''), 'Indonesia') as location,
  n.normalized_work_arrangement as work_arrangement,
  n.normalized_employment_type as employment_type,
  n.valid_salary_min as salary_min,
  n.valid_salary_max as salary_max,
  case
    when n.valid_salary_min is not null or n.valid_salary_max is not null
      then coalesce(nullif(upper(btrim(n.salary_currency)), ''), 'IDR')
    else null
  end as salary_currency,
  case
    when n.valid_salary_min is not null and n.valid_salary_max is not null
         and n.valid_salary_min <> n.valid_salary_max
      then coalesce(nullif(upper(btrim(n.salary_currency)), ''), 'IDR') || ' ' ||
           to_char(n.valid_salary_min, 'FM999,999,999,999') || ' - ' ||
           to_char(n.valid_salary_max, 'FM999,999,999,999')
    when n.valid_salary_min is not null
      then coalesce(nullif(upper(btrim(n.salary_currency)), ''), 'IDR') || ' ' ||
           to_char(n.valid_salary_min, 'FM999,999,999,999')
    when n.valid_salary_max is not null
      then coalesce(nullif(upper(btrim(n.salary_currency)), ''), 'IDR') || ' ' ||
           to_char(n.valid_salary_max, 'FM999,999,999,999')
    else coalesce(nullif(btrim(n.salary_text), ''), 'Not disclosed')
  end as salary_display,
  nullif(btrim(n.role_family), '') as role_family,
  nullif(btrim(n.normalized_level), '') as level,
  coalesce(
    n.safe_summary,
    btrim(n.title) || ' at ' || btrim(n.company) || '. ' ||
    initcap(replace(n.normalized_work_arrangement, '_', ' ')) || ' ' ||
    replace(n.normalized_employment_type, '_', ' ') || ' role in ' ||
    coalesce(nullif(btrim(n.location), ''), 'Indonesia') ||
    ', listed via ' || n.source || '.'
  ) as summary,
  coalesce(
    (
      select array_agg(distinct lower(btrim(tag)) order by lower(btrim(tag)))
      from unnest(coalesce(n.skill_tags, '{}'::text[])) as tag
      where nullif(btrim(tag), '') is not null
    ),
    '{}'::text[]
  ) as skill_tags,
  case
    when btrim(coalesce(n.apply_url, '')) ~ '^https?://[^[:space:]]+$'
      then btrim(n.apply_url)
    else n.canonical_url
  end as apply_url,
  n.source,
  true as verified,
  n.last_verified_at,
  coalesce(n.posted_at, n.first_seen) as posted_at
from normalized n
