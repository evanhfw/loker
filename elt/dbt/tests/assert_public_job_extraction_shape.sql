
with expanded as (
  select job_key, extraction, skills
  from {{ ref('public_job') }}
)
select job_key
from expanded
where jsonb_typeof(skills) <> 'array'
   or exists (
     select 1 from jsonb_array_elements(skills) s
     where jsonb_typeof(s) <> 'string'
   )
   or (
     extraction is not null and (
       jsonb_typeof(extraction) <> 'object'
       or not (
         extraction ?& array[
           'schema_version', 'skills', 'min_years', 'max_years', 'level',
           'summary_2sent', 'work_arrangement', 'employment_type',
           'salary_min', 'salary_max', 'salary_currency', 'confidence', 'sources'
         ]
       )
       or jsonb_typeof(extraction->'skills') <> 'array'
       or jsonb_typeof(extraction->'confidence') <> 'object'
       or jsonb_typeof(extraction->'sources') <> 'object'
       or (
         extraction->'min_years' <> 'null'::jsonb
         and jsonb_typeof(extraction->'min_years') <> 'number'
       )
       or (
         extraction->'max_years' <> 'null'::jsonb
         and jsonb_typeof(extraction->'max_years') <> 'number'
       )
     )
   )
