# Loker app Postgres on `pg-shared`

`pg-shared` on sumo-jkt (`100.105.109.12:5433` host, `pg-shared:5432` inside the `pg-shared-net` Docker network) hosts two Loker app databases plus the existing `loker` ELT database. The app never writes into the ELT database; ELT `gold.*` is read through a restricted role.

## Databases and roles

Bootstrap source: [`db/bootstrap.sql`](../db/bootstrap.sql) (cluster-level, superuser, idempotent). Schema migrations: [`db/migrations/`](../db/migrations/), applied per database by [`go/cmd/migrate`](../go/cmd/migrate/main.go).

| Database | Owner / migration role | Connection limit | UTC | Purpose |
| --- | --- | ---: | --- | --- |
| `loker_app` | `loker_app_owner` | 50 | yes | Production app data |
| `loker_app_staging` | `loker_app_staging_owner` | 30 | yes | Staging app data |

| Role | Environment | Connection limit | Grants |
| --- | --- | ---: | --- |
| `loker_app_owner` / `loker_app_staging_owner` | prod / staging | 2 | Owns its database; runs migrations as a one-off step |
| `loker_api` / `loker_api_staging` | prod / staging | 20 / 10 | Go API: `SELECT, INSERT, UPDATE, DELETE` on `app.*` tables and sequences |
| `loker_ai` / `loker_ai_staging` | prod / staging | 15 / 8 | Python AI API/worker: `SELECT` on app inputs except `app.sessions`; queue/AI output writes (`queue_job`, `fact_proposal` pending inserts, `bank_profile_chat_thread`/`message` scoped writes, `bank_profile_proposal` pending inserts, `tailored_resume`, `cover_letter`, `daily_pick`, `llm_usage`, `email_outbox`, CV parse fields) and `SELECT` on `email_suppression`; no writes to users/profile/fact bank/sessions/application/suppression and cannot approve proposals |
| `loker_web_ro` / `loker_web_ro_staging` | prod / staging | 5 / 3 | Read-only web/analytics: `SELECT` on app tables except `app.sessions`, plus `SELECT` on `loker_vectors.*`; no writes |
| `loker_gold_ro` / `loker_gold_ro_staging` | prod / staging | 10 / 5 | `SELECT` on ELT `gold.public_job` only in database `loker` (`gold.job_private`, other gold tables and all other schemas denied; no writes) |
| `loker_embed_sync` / `loker_embed_sync_staging` | prod / staging | 2 / 2 | z6 embedding batch sync only: `USAGE` on `loker_vectors`, read/write on `job_embedding`/`profile_embedding`/`sync_run`, `SELECT` on owner view `loker_vectors.profile_source`; no `app.*` base-table, ELT or admin access |

All roles are `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`, have `timezone = 'UTC'`, and no role can connect across staging/prod app databases (`CONNECT` is revoked from `PUBLIC` on both app databases). Existing ELT roles `loker_etl` / `loker_web` are unchanged. Grants are in [`db/migrations/0002_grants.sql`](../db/migrations/0002_grants.sql) and [`elt/sql/migrations/0004_gold_public_read.sql`](../elt/sql/migrations/0004_gold_public_read.sql); [`0005_public_job_contract.sql`](../elt/sql/migrations/0005_public_job_contract.sql) narrows public reads to `gold.public_job` and revokes `loker_gold_ro` broad/default privileges. The Go API uses `GOLD_DATABASE_URL` with `loker_gold_ro` / `loker_gold_ro_staging` (separate from app `DATABASE_URL`); see [`public-job-contract.md`](public-job-contract.md).

## Host bootstrap (once, as superuser on sumo-jkt)

Passwords are set only on the host; they are never committed, logged, or put in command arguments.

```sql
-- from the repo checkout on sumo-jkt
psql -p 5433 -d postgres -v ON_ERROR_STOP=1 -f db/bootstrap.sql
```

Then set a strong unique password for every login role through psql's client-side prompt (repeat for each role in the table above):

```text
psql -p 5433 -d postgres
\password loker_api
```

Keep credentials in host-only `.env` files with mode `600`. Variable names are:

- `DATABASE_URL` — Go API connection (prod `loker_api` / staging `loker_api_staging`) to its app database.
- `QUEUE_DATABASE_URL` — Python AI API/worker connection (prod `loker_ai` / staging `loker_ai_staging`) to the same app database; the Postgres queue lives in `app.queue_job` (`QUEUE_TABLE` defaults to `app.queue_job`). CV parse worker env (`CV_PARSER_VERSION`, `CV_DELETE_RAW_AFTER_PARSE`, `WORKER_LEASE_SECONDS`, `WORKER_RETRY_BASE_SECONDS`, `WORKER_RETRY_MAX_SECONDS`, `WORKER_MAX_JOBS_PER_TICK`, `WORKER_ALERT_WEBHOOK_URL`) is documented in [`cv-parsing.md`](cv-parsing.md).
- `LOKER_PG_PASSWORD` — host-only ELT/gold credential password (existing ELT convention; `.env` mode `600`).
- `LOKER_VECTORS_DSN` — z6 embedding sync connection to the app DB (`loker_embed_sync` / `loker_embed_sync_staging`) over Tailscale/SSH; host-only z6 env mode `600`, see [`embeddings.md`](embeddings.md).

Example placeholders are in [`.env.example`](../.env.example); use `pg-shared:5432` inside `pg-shared-net` (never put a real password in the repo or logs).

Bootstrap also attempts `CREATE EXTENSION IF NOT EXISTS vector` in both app databases (and in `loker` when that database exists) when pgvector is installed on the server. If pgvector is not available, the bootstrap leaves a notice; the initial schema has no vector columns. Verify on the host:

```sql
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
```

Enable it explicitly in the ELT database too if embeddings are stored there (requires superuser):

```sql
-- psql -p 5433 -d loker
CREATE EXTENSION IF NOT EXISTS vector;
```

If pgvector is unavailable, migration `0003_embeddings.sql` falls back to `double precision[]` with a 1024-dimension check (sync code detects the column type) and matching can use PostgreSQL full-text (`tsvector`/`ts_rank`) plus JSONB skill overlap until pgvector is enabled. Do not assume pgvector is present; see [`embeddings.md`](embeddings.md) for schema, `loker_vectors`, pgvector verification/fallback, and batch sync details.

## Migrations

SQL files live in `db/migrations/`. `go/cmd/migrate` applies pending files in lexical order, records each version and SHA-256 checksum in `public.schema_migrations`, takes a session advisory lock, and runs each file in its own transaction. Already-applied files are skipped; changed checksums fail closed.

Staging (safe to run on every deploy/check, after the host `.env` is loaded from a `600` file):

```bash
# DATABASE_URL = owner role for loker_app_staging
set -a; . /home/ubuntu/loker-staging.env; set +a
cd go && go run ./cmd/migrate
```

Production is an explicit one-off step after staging verification; do not run migrations automatically at app boot:

```bash
# DATABASE_URL = loker_app_owner for loker_app
set -a; . /home/ubuntu/loker-prod.env; set +a
cd go && go run ./cmd/migrate
```

Use a distinct `600` env file for staging vs production owner credentials. `go/cmd/migrate` only logs migration versions and counts, never the DSN. Existing ELT migrations remain separate:

```bash
cd elt && uv run loker-pipeline migrate
```

Run the bootstrap before ELT `0004_gold_public_read.sql`, because that migration grants access to the new `loker_gold_ro` roles. Run ELT migration `0005_public_job_contract.sql` before the next `dbt build`, which builds `gold.public_job` / `gold.job_private` and refreshes the narrow grant via the model post-hook. Apply ELT `0009_freshness_v2.sql` for lifecycle timestamps, `ops.close_report`, `ops.sweep_budget`, and narrow `loker_api*` grants (close-report writes, `silver.job` status updates, and `gold.public_job_tombstone` reads only; never `gold.job_private`); the tombstone view post-hook keeps the grant after rebuilds.

App migration `0003_embeddings.sql` runs after `0002_grants.sql` and creates schema `loker_vectors` with guarded pgvector/array fallback and grants for `loker_embed_sync*` + local read roles; see [`embeddings.md`](embeddings.md).

Migration `0006_cv_parsing.sql` runs after `0003_embeddings.sql`. It renames `app.queue_job.run_after` to `available_at` (same claim contract: `payload` JSON, `status`, `attempts`, `available_at`, `locked_at`/`lease_expires_at`), adds `cv_document.raw_deleted_at`/`parse_version`, and creates `app.fact_proposal` with `pending`/`approved`/`rejected` status. `loker_ai*` may insert/read pending proposals and update parse fields but cannot write `app.fact_bank_item` or approve proposals; `loker_api*` owns upload/parse enqueue, proposal review/approval/rejection, verified fact writes, and onboarding completion (`POST /v1/me/cvs/upload`, `/v1/me/fact-proposals*`, `/v1/me/onboarding/complete`). Issue #18 adds no new app migration. See [`cv-parsing.md`](cv-parsing.md).

Migration `0010_saved_jobs_tracker.sql` runs after `0009_daily_picks.sql`. It adds `job_preference.email_reminders` (opt-in boolean, default false), `cover_letter.version` for parity with other core mutable tables, and `app.application_event` (immutable timeline rows with `kind`, `from_stage`/`to_stage`, `note`, `metadata`, cascading from `application`/`users`). Existing applications are backfilled with one `created` event. `loker_api*` can read/write events; `loker_ai*` and `loker_web_ro*` have read-only `SELECT` on events. Pending `application_reminder` email rows live in `app.email_outbox`; Go schedules one per application/follow-up timestamp, cancels them on clearing/deleting/disabling/terminal stages/account deletion, and skips suppressed addresses. They use the same worker suppression and opt-in rules as other email templates.

Migration `0008_email_provider.sql` runs after `0006_cv_parsing.sql`. It adds outbox idempotency/lease/attempt columns (`idempotency_key` unique when present, `max_attempts`, `locked_by`/`locked_at`/`lease_expires_at`) and creates `app.email_suppression` (`bounce`/`complaint`/`unsubscribe`/`manual`) for bounce/complaint handling and digest unsubscribes. `loker_api*` enqueues and owns unsubscribe/suppression writes; `loker_ai*` inserts/claims/updates outbox delivery columns and only reads suppression. See [`email.md`](email.md).

Migration `0011_bank_profile_chat.sql` runs after `0010_saved_jobs_tracker.sql`. It creates `app.bank_profile_chat_thread` (unique per user and scope `profile`/CV UUID, run generation and status), `app.bank_profile_chat_message` (scoped history with stable `sort_order`), and `app.bank_profile_proposal` (`edit`/`new` proposals with before/proposed JSON, evidence, base fact version, pending/approved/rejected status). Grants: `loker_api*` can review/approve/reject proposals and write facts; `loker_ai*` can select/insert/update its own thread status/run, append messages, and insert pending proposals using restricted insert columns only — it cannot update approval columns or write `app.fact_bank_item`. See [`bank-profile-chat.md`](bank-profile-chat.md).

Migration `0012_resume_studio.sql` (issue #20, runs after `0011_bank_profile_chat.sql`) extends `app.tailored_resume` with `plan`, `plan_approved_at`, `share_token_hash` (SHA-256 hex, unique partial index; raw share tokens are never stored), `shared_at`, `share_revoked_at`, `exported_at`, `discarded_at`, and a `discarded` status. `loker_ai*` keeps its existing `SELECT/INSERT/UPDATE` grant on `tailored_resume`/`llm_usage`; Go API owns approval/export/share lifecycle. See [`resume-studio.md`](resume-studio.md).

Migration `0013_cover_letter.sql` (issue #22, runs after `0012_resume_studio.sql`) adds cover letter link/tone/claims/fact-check/model/instructions/generation columns to `app.cover_letter` (`version` already exists from `0010_saved_jobs_tracker.sql`) and creates `app.cover_letter_version` for immutable restore history (backfilling existing rows as version 1). `loker_api*` owns cover letter/version CRUD; `loker_ai*` and `loker_web_ro*` have read-only access to versions. Cover letters cascade on user deletion and are included in user export. See [`cover-letter.md`](cover-letter.md).

## Backups and restore smoke test

`pg-shared-backup.timer` runs the host-local backup script under `~/docker/pg-shared/backup/` (outside this repo). Encrypted offsite copies are uploaded to private R2 by `loker-r2-backup.timer` (see [`runbooks/backup-restore.md`](runbooks/backup-restore.md) and [`object-storage.md`](object-storage.md)). Add both new databases to its database list so the next run includes them:

```text
# ~/docker/pg-shared/backup/nightly.sh on sumo-jkt — add to DB list
loker_app
loker_app_staging
```

Then verify the next timer run and do a restore smoke test into temporary scratch databases:

```bash
systemctl list-timers pg-shared-backup.timer
journalctl -u pg-shared-backup.service -n 50 --no-pager
ls -lh ~/docker/pg-shared/backup/daily/
```

Never commit dumps; write them under `/tmp` with `umask 077` and delete them afterwards. Use host-local `.pgpass`/env credentials, not passwords in command arguments or logs.

```bash
umask 077
pg_dump -Fc -h 127.0.0.1 -p 5433 -U postgres -d loker_app      -f /tmp/loker_app.dump
pg_dump -Fc -h 127.0.0.1 -p 5433 -U postgres -d loker_app_staging -f /tmp/loker_app_staging.dump

createdb -h 127.0.0.1 -p 5433 -U postgres -O loker_app_owner loker_app_restore_test
createdb -h 127.0.0.1 -p 5433 -U postgres -O loker_app_staging_owner loker_app_staging_restore_test
pg_restore --no-owner --role loker_app_owner -h 127.0.0.1 -p 5433 -U postgres \
  -d loker_app_restore_test /tmp/loker_app.dump
pg_restore --no-owner --role loker_app_staging_owner -h 127.0.0.1 -p 5433 -U postgres \
  -d loker_app_staging_restore_test /tmp/loker_app_staging.dump
psql -h 127.0.0.1 -p 5433 -U postgres -d loker_app_restore_test -c "SELECT count(*) FROM app.users;"
psql -h 127.0.0.1 -p 5433 -U postgres -d loker_app_staging_restore_test -c "SELECT count(*) FROM app.users;"
dropdb -h 127.0.0.1 -p 5433 -U postgres loker_app_restore_test
dropdb -h 127.0.0.1 -p 5433 -U postgres loker_app_staging_restore_test
rm -f /tmp/loker_app.dump /tmp/loker_app_staging.dump
```

## Verification checklist

With host-local `.env`/`.pgpass` credentials loaded (no values printed; host shell uses `127.0.0.1:5433`, containers use `pg-shared:5432`):

```bash
# Go API role connects and can write app tables; ELT writes must fail.
psql -h 127.0.0.1 -p 5433 -U loker_api -d loker_app \
  -c "SHOW timezone; SELECT current_user, current_database();"
psql -h 127.0.0.1 -p 5433 -U loker_api -d loker_app \
  -c "BEGIN; INSERT INTO app.users (email) VALUES ('smoke@example.invalid'); ROLLBACK;"
psql -h 127.0.0.1 -p 5433 -U loker_api -d loker \
  -c "INSERT INTO gold.job_cluster DEFAULT VALUES;"  # must fail permission check

# Python role connects and can claim/update queue jobs, but not edit facts.
psql -h 127.0.0.1 -p 5433 -U loker_ai -d loker_app \
  -c "SELECT current_user, current_database();"
psql -h 127.0.0.1 -p 5433 -U loker_ai -d loker_app \
  -c "SELECT * FROM app.fact_bank_item LIMIT 1;"
```

Connecting to `loker` with an app role is allowed only by the old database-level PUBLIC default and has no schema/table privileges, so writes to `gold.*`/`silver.*`/`bronze.*`/`ops.*`/`config.*` are rejected. Public reads use `loker_gold_ro` / `loker_gold_ro_staging` on `loker` and can read only `gold.public_job`:

```bash
# Must succeed: public contract only.
psql -h 127.0.0.1 -p 5433 -U loker_gold_ro -d loker \
  -c "SELECT job_key, slug, title FROM gold.public_job LIMIT 1;"
# Must fail permission denied: raw JD and other relations are private.
psql -h 127.0.0.1 -p 5433 -U loker_gold_ro -d loker \
  -c "SELECT description FROM gold.job_private LIMIT 1;"
psql -h 127.0.0.1 -p 5433 -U loker_gold_ro -d loker \
  -c "SELECT * FROM silver.job LIMIT 1;"
```

See [`public-job-contract.md`](public-job-contract.md) for `gold.public_job` fields/types, status/dedupe policy and Go/web/Python usage.

## Initial app schema

Defined in [`db/migrations/0001_schema.sql`](../db/migrations/0001_schema.sql) under schema `app`: `users`, `sessions`, `user_profile`, `cv_document`, `fact_bank_item` (the `resume_fact` fact bank), `tailored_resume`, `cover_letter`, `job_preference`, `saved_job`, `application`, `daily_pick`, `queue_job`, `llm_usage`, `email_outbox`, `close_report`. Job references (`job_key`) are logical references to ELT `silver.job`/`gold` rows because the app database is separate; each table keeps a `job_snapshot` JSONB for display. [`0004_auth.sql`](../db/migrations/0004_auth.sql) adds `users.google_sub` (unique when present), normalizes existing emails, and adds a normalized-email check guard; Go auth stores only keyed token hashes in `app.sessions` (`session`/`magic_link` purposes).

`close_report` stores user reports that a listing is closed (`unique(user_id, job_key)` supports the ≥2 unique reports rule). `fact_bank_item` is the single source of profile facts; Python AI has no write grant to it, and approval writes stay in Go API. CV parsing stores pending candidates in `fact_proposal` until the Go API approval flow writes verified facts ([`cv-parsing.md`](cv-parsing.md)). Bank Profile chat stores scoped threads/messages in `app.bank_profile_chat_thread`/`app.bank_profile_chat_message` and pending AI proposals in `app.bank_profile_proposal` until Go approval ([`bank-profile-chat.md`](bank-profile-chat.md)).

Migration `0005_core_data.sql` adds optimistic-concurrency `version` columns for `user_profile`, `job_preference`, `fact_bank_item`, `cv_document`, `saved_job`, `application`, and `tailored_resume`; adds `fact_bank_item.source` (`manual|cv|ai|import`), `verified_at`, and `deleted_at` (backfilling `verified_at` for already-verified facts); adds list indexes; and replaces `loker_vectors.profile_source` so soft-deleted facts are excluded while keeping the view owner/grants. Existing rows keep defaults (`version = 1`, `source = 'manual'`). It is additive and safe on fresh or existing app databases; `loker_ai` still cannot write facts/sessions or version columns.

`close_report` stores user reports that a listing is closed. Migration `0007_close_report_v2.sql` adds opaque hashed `reporter_key` (no raw PII, emails, IPs, or free-text notes) with one report per reporter/job; authenticated `user_id` stays optional. Threshold: ≥2 unique reports, or 1 when the listing's `last_verified_at` is older than 3 days → Go API records the report in `app.close_report` and, through `ELT_DATABASE_URL`, in ELT `ops.close_report`, marking the job `stale` and queuing it for the priority sweeper. `fact_bank_item` is the single source of profile facts; Python AI has no write grant to it, and approval writes stay in Go API.

Account deletion (`POST /v1/auth/account/delete`) is a hard purge, not a soft
status flip: the Go API first deletes user-owned R2 CV/export objects (fails
closed with `503` if object deletion fails), then in one transaction deletes
`email_suppression`, `email_outbox`, `queue_job` (including `payload->>'user_id'`
references), `llm_usage`, revokes sessions, and deletes the `app.users` row,
cascading `user_profile`, `job_preference`, `cv_document`, `fact_bank_item`,
`fact_proposal`, `tailored_resume`, `cover_letter`, `saved_job`, `application`,
`daily_pick`, `sessions`, and `close_report`. Encrypted offsite backups remain
only for the documented retention window (`R2_BACKUP_RETENTION_DAYS`, default
30 days) and are not queried by the app; see [`security.md`](security.md) for the
privacy/legal backup policy.

Migration `0009_daily_picks.sql` adds `daily_pick.expires_at` (default now + 7
days, backfilled for existing rows), `viewed_at`, `dismissed_at`,
`reason_details` (JSONB why facets), and the dismissal reason check
(`not_relevant|wrong_role|wrong_location|wrong_level|other`). It adds indexes
for user/status, user/job, and expiry cleanup, creates `app.daily_pick_run`
(one row per WIB date with run status/counts/error type), and grants
`loker_ai*` DELETE on `app.daily_pick` (TTL cleanup) plus run-table
SELECT/INSERT/UPDATE. Dismissed rows stay as durable exclusions while expired
non-dismissed picks are cleaned up; `loker_api*` and `loker_web_ro*` can read
the run table.

Migration `0003_embeddings.sql` adds schema `loker_vectors` (`job_embedding`, `profile_embedding`, `sync_run`, owner-privilege `profile_source` view) for job and profile 1024-dim vectors with model/version/dim/content_hash. App roles get local `SELECT`; only `loker_embed_sync*` writes via the z6 batch sync. See [`embeddings.md`](embeddings.md).

ELT migration `0009_freshness_v2.sql` adds `last_checked_at`/`closed_at`/`status_reason` to `silver.job`, `ops.close_report`, `ops.sweep_budget`, and narrow `loker_api*` grants for close-report writes and tombstone reads; `0004_gold_public_read.sql` remains the public-read boundary.
