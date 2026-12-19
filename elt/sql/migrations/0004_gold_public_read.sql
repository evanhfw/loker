-- 0004_gold_public_read.sql — restricted public reads of ELT gold data.
-- Public web/Go read-only roles get SELECT on gold.* only; no app role gains
-- write access to the ELT database. Roles are created by db/bootstrap.sql.

REVOKE ALL ON SCHEMA gold FROM loker_gold_ro, loker_gold_ro_staging;
REVOKE ALL ON ALL TABLES IN SCHEMA gold FROM loker_gold_ro, loker_gold_ro_staging;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA gold FROM loker_gold_ro, loker_gold_ro_staging;

GRANT USAGE ON SCHEMA gold TO loker_gold_ro, loker_gold_ro_staging;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO loker_gold_ro, loker_gold_ro_staging;

ALTER DEFAULT PRIVILEGES FOR ROLE loker_etl IN SCHEMA gold
  GRANT SELECT ON TABLES TO loker_gold_ro, loker_gold_ro_staging;
