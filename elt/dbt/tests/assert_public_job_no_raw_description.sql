select table_schema, table_name, column_name
from information_schema.columns
where table_schema = 'gold'
  and table_name = 'public_job'
  and column_name in ('description', 'raw_description', 'evidence')
