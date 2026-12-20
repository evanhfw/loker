select source
from {{ ref('extraction_coverage') }}
where (extraction_rate is not null and (extraction_rate < 0 or extraction_rate > 1))
   or (
     description_extraction_rate is not null
     and (description_extraction_rate < 0 or description_extraction_rate > 1)
   )
