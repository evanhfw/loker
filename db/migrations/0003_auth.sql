-- 0003_auth.sql — Google OAuth identity link and normalized-email guard.

ALTER TABLE app.users ADD COLUMN IF NOT EXISTS google_sub text;

CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub_key
  ON app.users (google_sub) WHERE google_sub IS NOT NULL;

-- Existing rows are safe to normalize: the lower(email) unique index already
-- prevents case-variant duplicates.
UPDATE app.users u
SET email = lower(btrim(u.email))
WHERE u.email <> lower(btrim(u.email))
  AND NOT EXISTS (
    SELECT 1 FROM app.users v
    WHERE v.id <> u.id AND lower(v.email) = lower(btrim(u.email))
  );

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'app.users'::regclass AND conname = 'users_email_normalized'
  ) THEN
    ALTER TABLE app.users ADD CONSTRAINT users_email_normalized
      CHECK (email = lower(btrim(email)) AND email <> '') NOT VALID;
  END IF;
END $$;
