-- 0005_core_data.sql — core data model hardening for the Go API (#15).
-- Adds optimistic-concurrency versions, fact provenance/approval/soft-delete
-- metadata, list indexes, and keeps verified-fact embedding source in sync
-- with fact soft-deletes. Applied per database by go/cmd/migrate.

ALTER TABLE app.user_profile
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

ALTER TABLE app.job_preference
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

ALTER TABLE app.fact_bank_item
  ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'manual'
    CHECK (source IN ('manual', 'cv', 'ai', 'import')),
  ADD COLUMN IF NOT EXISTS verified_at timestamptz,
  ADD COLUMN IF NOT EXISTS deleted_at timestamptz,
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

UPDATE app.fact_bank_item
SET verified_at = updated_at
WHERE verified
  AND verified_at IS NULL;

ALTER TABLE app.cv_document
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

ALTER TABLE app.saved_job
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

ALTER TABLE app.application
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

ALTER TABLE app.tailored_resume
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

CREATE INDEX IF NOT EXISTS cv_document_user_active_idx
  ON app.cv_document (user_id, uploaded_at DESC)
  WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS fact_bank_item_user_active_idx
  ON app.fact_bank_item (user_id, updated_at DESC)
  WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS saved_job_user_saved_idx
  ON app.saved_job (user_id, saved_at DESC);
CREATE INDEX IF NOT EXISTS application_user_updated_idx
  ON app.application (user_id, updated_at DESC);

-- Keep soft-deleted facts out of the z6 embedding source view. Column list,
-- types, owner, and grants are preserved by CREATE OR REPLACE VIEW.
CREATE OR REPLACE VIEW loker_vectors.profile_source AS
SELECT
  u.id AS user_id,
  coalesce(p.headline, '') AS headline,
  coalesce(p.summary, '') AS summary,
  coalesce(p.skills, '{}'::text[]) AS profile_skills,
  p.years_experience,
  coalesce(jp.role_families, '{}'::text[]) AS role_families,
  coalesce(jp.preferred_functions, '{}'::text[]) AS preferred_functions,
  coalesce(jp.skills, '{}'::text[]) AS preference_skills,
  coalesce(jp.preferred_level, '') AS preferred_level,
  coalesce(
    nullif(btrim(p.summary), ''),
    (
      SELECT string_agg(
        nullif(
          btrim(
            concat_ws(
              ' ',
              coalesce(f.title, ''),
              coalesce(f.organization, ''),
              coalesce((
                SELECT string_agg(b.value, ' ')
                FROM jsonb_array_elements_text(f.bullets) AS b(value)
              ), '')
            )
          ),
          ''
        ),
        ' ' ORDER BY f.updated_at DESC
      )
      FROM app.fact_bank_item f
      WHERE f.user_id = u.id
        AND f.verified
        AND f.deleted_at IS NULL
        AND f.kind IN ('summary', 'experience')
    ),
    ''
  ) AS experience_summary,
  greatest(
    coalesce(p.updated_at, 'epoch'::timestamptz),
    coalesce(jp.updated_at, 'epoch'::timestamptz),
    coalesce((
      SELECT max(f.updated_at)
      FROM app.fact_bank_item f
      WHERE f.user_id = u.id
        AND f.verified
        AND f.deleted_at IS NULL
        AND f.kind IN ('summary', 'experience')
    ), 'epoch'::timestamptz)
  ) AS source_updated_at
FROM app.users u
LEFT JOIN app.user_profile p ON p.user_id = u.id
LEFT JOIN app.job_preference jp ON jp.user_id = u.id
WHERE u.status = 'active'
  AND u.deleted_at IS NULL
  AND (
    p.user_id IS NOT NULL
    OR jp.user_id IS NOT NULL
    OR EXISTS (
      SELECT 1
      FROM app.fact_bank_item f
      WHERE f.user_id = u.id
        AND f.verified
        AND f.deleted_at IS NULL
        AND f.kind IN ('summary', 'experience')
    )
  );
