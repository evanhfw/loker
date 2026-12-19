-- 0013_cover_letter.sql — grounded cover letters and immutable version history (#22).
-- Runs after 0012_resume_studio.sql as the env owner role. Renumbered from
-- the original 0009 draft; follows Resume Studio (#20).
-- Cover letters link to user/job/optional tailored resume and store the latest
-- claims/fact-check metadata plus a version snapshot for restore. Raw JD text
-- stays private in app.cover_letter.custom_jd and is never logged.

ALTER TABLE app.cover_letter
  ADD COLUMN IF NOT EXISTS tailored_resume_id uuid
    REFERENCES app.tailored_resume(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS tone text NOT NULL DEFAULT 'professional'
    CHECK (tone IN ('professional', 'friendly', 'concise')),
  ADD COLUMN IF NOT EXISTS user_notes text,
  ADD COLUMN IF NOT EXISTS claims jsonb NOT NULL DEFAULT '[]'::jsonb
    CHECK (jsonb_typeof(claims) = 'array'),
  ADD COLUMN IF NOT EXISTS fact_check jsonb NOT NULL DEFAULT '{}'::jsonb
    CHECK (jsonb_typeof(fact_check) = 'object'),
  ADD COLUMN IF NOT EXISTS model text,
  ADD COLUMN IF NOT EXISTS instructions text,
  ADD COLUMN IF NOT EXISTS generated_at timestamptz,
  ADD COLUMN IF NOT EXISTS version integer NOT NULL DEFAULT 1
    CHECK (version >= 1);

CREATE INDEX IF NOT EXISTS cover_letter_tailored_resume_idx
  ON app.cover_letter (tailored_resume_id);

CREATE TABLE IF NOT EXISTS app.cover_letter_version (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cover_letter_id uuid NOT NULL REFERENCES app.cover_letter(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  version integer NOT NULL CHECK (version >= 1),
  title text,
  content text NOT NULL DEFAULT '',
  tone text NOT NULL DEFAULT 'professional'
    CHECK (tone IN ('professional', 'friendly', 'concise')),
  claims jsonb NOT NULL DEFAULT '[]'::jsonb
    CHECK (jsonb_typeof(claims) = 'array'),
  fact_check jsonb NOT NULL DEFAULT '{}'::jsonb
    CHECK (jsonb_typeof(fact_check) = 'object'),
  instructions text,
  model text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (cover_letter_id, version)
);
CREATE INDEX IF NOT EXISTS cover_letter_version_user_idx
  ON app.cover_letter_version (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS cover_letter_version_letter_idx
  ON app.cover_letter_version (cover_letter_id, version DESC);

INSERT INTO app.cover_letter_version (
  cover_letter_id, user_id, version, title, content, tone,
  claims, fact_check, instructions, model, created_at
)
SELECT c.id, c.user_id, c.version, c.title, c.content, c.tone,
       c.claims, c.fact_check, c.instructions, c.model, c.updated_at
FROM app.cover_letter c
WHERE NOT EXISTS (
  SELECT 1 FROM app.cover_letter_version v
  WHERE v.cover_letter_id = c.id AND v.version = c.version
)
ON CONFLICT (cover_letter_id, version) DO NOTHING;

DO $$
DECLARE
  api_role text;
  ai_role text;
  ro_role text;
BEGIN
  IF current_database() = 'loker_app' THEN
    api_role := 'loker_api';
    ai_role := 'loker_ai';
    ro_role := 'loker_web_ro';
  ELSIF current_database() = 'loker_app_staging' THEN
    api_role := 'loker_api_staging';
    ai_role := 'loker_ai_staging';
    ro_role := 'loker_web_ro_staging';
  ELSE
    RAISE EXCEPTION 'unsupported database % for cover letter grants', current_database();
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
    EXECUTE format(
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.cover_letter_version TO %I',
      api_role
    );
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ai_role) THEN
    EXECUTE format('GRANT SELECT ON TABLE app.cover_letter_version TO %I', ai_role);
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ro_role) THEN
    EXECUTE format('GRANT SELECT ON TABLE app.cover_letter_version TO %I', ro_role);
  END IF;
END $$;
