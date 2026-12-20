-- 0011_bank_profile_chat.sql — Bank Profile chat threads, messages and
-- pending AI fact proposals (#21). Runs after 0010_saved_jobs_tracker.sql as the
-- env owner role. AI writes pending proposals/messages/usage only; the Go API
-- remains the sole approver and writer of app.fact_bank_item.

CREATE TABLE IF NOT EXISTS app.bank_profile_chat_thread (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  scope_key text NOT NULL CHECK (
    scope_key = 'profile' OR
    scope_key ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  ),
  run_id uuid NOT NULL DEFAULT gen_random_uuid(),
  status text NOT NULL DEFAULT 'idle'
    CHECK (status IN ('idle', 'interrupted', 'canceled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, scope_key)
);
CREATE INDEX IF NOT EXISTS bank_profile_chat_thread_user_idx
  ON app.bank_profile_chat_thread (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS app.bank_profile_chat_message (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  sort_order bigserial NOT NULL UNIQUE,
  thread_id uuid NOT NULL REFERENCES app.bank_profile_chat_thread(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('user', 'assistant')),
  kind text NOT NULL DEFAULT 'message'
    CHECK (kind IN ('message', 'question', 'guardrail', 'error')),
  content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 8000),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS bank_profile_chat_message_thread_idx
  ON app.bank_profile_chat_message (thread_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS bank_profile_chat_message_thread_seq_idx
  ON app.bank_profile_chat_message (thread_id, sort_order DESC);

CREATE TABLE IF NOT EXISTS app.bank_profile_proposal (
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES app.users(id) ON DELETE CASCADE,
  thread_id uuid REFERENCES app.bank_profile_chat_thread(id) ON DELETE SET NULL,
  scope_key text NOT NULL DEFAULT 'profile' CHECK (
    scope_key = 'profile' OR
    scope_key ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  ),
  operation text NOT NULL CHECK (operation IN ('edit', 'new')),
  target_fact_id uuid REFERENCES app.fact_bank_item(id) ON DELETE SET NULL,
  target_fact_version integer CHECK (target_fact_version IS NULL OR target_fact_version >= 1),
  kind text NOT NULL
    CHECK (kind IN ('experience', 'education', 'project', 'skill',
                    'certification', 'achievement', 'summary')),
  before jsonb,
  proposed jsonb NOT NULL CHECK (jsonb_typeof(proposed) = 'object'),
  evidence jsonb NOT NULL DEFAULT '[]'::jsonb
    CHECK (jsonb_typeof(evidence) = 'array'),
  rationale text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'approved', 'rejected')),
  fact_bank_item_id uuid REFERENCES app.fact_bank_item(id) ON DELETE SET NULL,
  reviewed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (
    (operation = 'edit' AND target_fact_id IS NOT NULL AND before IS NOT NULL)
    OR
    (operation = 'new' AND target_fact_id IS NULL AND before IS NULL)
  )
);
CREATE INDEX IF NOT EXISTS bank_profile_proposal_user_status_idx
  ON app.bank_profile_proposal (user_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS bank_profile_proposal_user_scope_idx
  ON app.bank_profile_proposal (user_id, scope_key, status, created_at DESC);
CREATE INDEX IF NOT EXISTS bank_profile_proposal_thread_idx
  ON app.bank_profile_proposal (thread_id);

DO $$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'bank_profile_chat_thread', 'bank_profile_proposal'
  ]
  LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS set_updated_at ON app.%I', table_name);
    EXECUTE format(
      'CREATE TRIGGER set_updated_at BEFORE UPDATE ON app.%I '
      'FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at()',
      table_name
    );
  END LOOP;
END $$;

DO $$
DECLARE
  api_role text;
  ai_role text;
BEGIN
  IF current_database() = 'loker_app' THEN
    api_role := 'loker_api';
    ai_role := 'loker_ai';
  ELSIF current_database() = 'loker_app_staging' THEN
    api_role := 'loker_api_staging';
    ai_role := 'loker_ai_staging';
  ELSE
    RAISE EXCEPTION 'unsupported database % for bank profile chat grants', current_database();
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
    EXECUTE format(
      'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE '
      'app.bank_profile_chat_thread, app.bank_profile_chat_message, '
      'app.bank_profile_proposal TO %I',
      api_role
    );
    EXECUTE format(
      'GRANT USAGE, SELECT ON SEQUENCE app.bank_profile_chat_message_sort_order_seq TO %I',
      api_role
    );
  END IF;

  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = ai_role) THEN
    -- Python may create/update its scoped thread, append messages, and insert
    -- pending proposals only. Approval columns are not insertable/updatable.
    EXECUTE format(
      'GRANT USAGE, SELECT ON SEQUENCE app.bank_profile_chat_message_sort_order_seq TO %I',
      ai_role
    );
    EXECUTE format(
      'GRANT SELECT, INSERT (id, user_id, scope_key, run_id, status), '
      'UPDATE (run_id, status, updated_at) ON TABLE app.bank_profile_chat_thread TO %I',
      ai_role
    );
    EXECUTE format(
      'GRANT SELECT, INSERT (id, thread_id, user_id, role, kind, content) '
      'ON TABLE app.bank_profile_chat_message TO %I',
      ai_role
    );
    EXECUTE format(
      'GRANT SELECT, INSERT (id, user_id, thread_id, scope_key, operation, '
      'target_fact_id, target_fact_version, kind, before, proposed, evidence, '
      'rationale) ON TABLE app.bank_profile_proposal TO %I',
      ai_role
    );
  END IF;
END $$;
