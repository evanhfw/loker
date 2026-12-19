-- 0002_grants.sql — hak baca read-only untuk Grafana/web (role loker_web)
GRANT USAGE ON SCHEMA gold TO loker_web;
GRANT USAGE ON SCHEMA ops TO loker_web;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO loker_web;
GRANT SELECT ON ALL TABLES IN SCHEMA ops TO loker_web;

ALTER DEFAULT PRIVILEGES FOR ROLE loker_etl IN SCHEMA gold GRANT SELECT ON TABLES TO loker_web;
ALTER DEFAULT PRIVILEGES FOR ROLE loker_etl IN SCHEMA ops GRANT SELECT ON TABLES TO loker_web;

-- Catatan: ALTER ROLE loker_web SET search_path dijalankan sekali sebagai superuser
-- (bukan oleh loker_etl) lewat bootstrap role.

