-- 0012_resume_studio.sql — Resume Studio tailoring workflow (issue #20).
-- Persists the plan, verification snapshot, export state, and optional
-- revocable share token hash on app.tailored_resume. Raw share tokens are
-- never stored; the Go API hashes them with SHA-256 before persisting.
-- Runs after 0011_bank_profile_chat.sql as the env owner role.

ALTER TABLE app.tailored_resume
  ADD COLUMN IF NOT EXISTS plan jsonb NOT NULL DEFAULT '{}'::jsonb
    CHECK (jsonb_typeof(plan) = 'object'),
  ADD COLUMN IF NOT EXISTS plan_approved_at timestamptz,
  ADD COLUMN IF NOT EXISTS share_token_hash text,
  ADD COLUMN IF NOT EXISTS shared_at timestamptz,
  ADD COLUMN IF NOT EXISTS share_revoked_at timestamptz,
  ADD COLUMN IF NOT EXISTS exported_at timestamptz,
  ADD COLUMN IF NOT EXISTS discarded_at timestamptz;

ALTER TABLE app.tailored_resume
  DROP CONSTRAINT IF EXISTS tailored_resume_status_check;
ALTER TABLE app.tailored_resume
  ADD CONSTRAINT tailored_resume_status_check
  CHECK (status IN ('draft', 'approved', 'exported', 'archived', 'discarded'));

ALTER TABLE app.tailored_resume
  DROP CONSTRAINT IF EXISTS tailored_resume_share_token_hash_check;
ALTER TABLE app.tailored_resume
  ADD CONSTRAINT tailored_resume_share_token_hash_check
  CHECK (share_token_hash IS NULL OR share_token_hash ~ '^[0-9a-f]{64}$');

CREATE UNIQUE INDEX IF NOT EXISTS tailored_resume_share_token_hash_key
  ON app.tailored_resume (share_token_hash)
  WHERE share_token_hash IS NOT NULL;

CREATE INDEX IF NOT EXISTS tailored_resume_user_created_idx
  ON app.tailored_resume (user_id, created_at DESC)
  WHERE status <> 'discarded';
