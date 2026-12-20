-- 0005_public_job_contract.sql — safe public job fields + private raw JD boundary.
-- Adds public enrichment columns to silver.job and locks public-read roles to
-- gold.public_job only. Raw description remains in silver.job and is exposed
-- internally through gold.job_private, which is never granted to public roles.

ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS summary text;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS skill_tags text[] NOT NULL DEFAULT '{}';
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS level text;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS company_domain text;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS company_logo_url text;
ALTER TABLE silver.job ADD COLUMN IF NOT EXISTS company_verified boolean NOT NULL DEFAULT false;

-- Grant only the public contract to public-read roles. Callable from dbt
-- post-hooks after public_job is built; safe before gold relations exist.
CREATE OR REPLACE FUNCTION gold.grant_public_job_read() RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, gold
AS $$
DECLARE
  role_name text;
  ro_roles text[] := ARRAY['loker_gold_ro', 'loker_gold_ro_staging'];
BEGIN
  PERFORM pg_advisory_xact_lock(7391463);
  IF to_regclass('gold.public_job') IS NOT NULL THEN
    EXECUTE 'REVOKE ALL ON TABLE gold.public_job FROM PUBLIC';
    FOREACH role_name IN ARRAY ro_roles LOOP
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
        EXECUTE format('REVOKE ALL ON TABLE gold.public_job FROM %I', role_name);
        EXECUTE format('GRANT SELECT ON TABLE gold.public_job TO %I', role_name);
      END IF;
    END LOOP;
  END IF;
END $$;

-- Keep raw JD relation internal-only. Called by the job_private post-hook.
CREATE OR REPLACE FUNCTION gold.protect_job_private() RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, gold
AS $$
DECLARE
  role_name text;
  private_roles text[] := ARRAY['loker_web', 'loker_gold_ro', 'loker_gold_ro_staging'];
BEGIN
  PERFORM pg_advisory_xact_lock(7391464);
  IF to_regclass('gold.job_private') IS NOT NULL THEN
    EXECUTE 'REVOKE ALL ON TABLE gold.job_private FROM PUBLIC';
    FOREACH role_name IN ARRAY private_roles LOOP
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
        EXECUTE format('REVOKE ALL ON TABLE gold.job_private FROM %I', role_name);
      END IF;
    END LOOP;
  END IF;
END $$;

REVOKE ALL ON FUNCTION gold.grant_public_job_read() FROM PUBLIC;
REVOKE ALL ON FUNCTION gold.protect_job_private() FROM PUBLIC;

-- One-time narrowing of existing broad grants and future default privileges.
DO $$
DECLARE
  role_name text;
  ro_roles text[] := ARRAY['loker_gold_ro', 'loker_gold_ro_staging'];
BEGIN
  FOREACH role_name IN ARRAY ro_roles LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA gold FROM %I', role_name);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA gold FROM %I', role_name);
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loker_etl') THEN
        EXECUTE format(
          'ALTER DEFAULT PRIVILEGES FOR ROLE loker_etl IN SCHEMA gold '
          'REVOKE ALL ON TABLES FROM %I',
          role_name
        );
      END IF;
    END IF;
  END LOOP;
END $$;

SELECT gold.grant_public_job_read();
SELECT gold.protect_job_private();
