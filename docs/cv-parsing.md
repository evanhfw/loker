# CV parsing and fact candidate worker (#19)

Go API stores CV metadata and enqueues `cv_parse` jobs; the Python worker
consumes the Postgres queue, fetches raw CV bytes from private R2 by object key,
extracts deterministic fact **proposals** (never approved facts), and deletes raw
CV bytes according to retention policy. No LLM, vectorization, or network call
to z6 happens in request threads.

The app uploads a CV through SvelteKit to Go API
`POST /v1/me/cvs/upload` (multipart `file`, PDF/DOCX, max 2 MB, validated by
extension and content signature). Go validates rate limit/quota, writes raw bytes
to private R2 under `cvs/{user_id}/{uuid}.{pdf|docx}` using `R2_ENDPOINT` (or
`R2_ACCOUNT_ID`), `R2_BUCKET_CVS`, `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY`, then creates `cv_document` and a queued `cv_parse` job
in one transaction (`payload` includes `cv_document_id`, `user_id`,
`r2_object_key`, `sha256`, and `CV_PARSER_VERSION`). If R2 is unconfigured the
upload endpoint fails closed with `503 cv storage unavailable`. The existing
metadata-only `POST /v1/me/cvs` registration route remains for API compatibility;
the app uses the upload route so parsing starts immediately.

## Queue contract (`app.queue_job`)

Migration `0006_cv_parsing.sql` renames `run_after` to `available_at` and grants
`loker_ai*` update on it. Worker connection env is `QUEUE_DATABASE_URL`
(`loker_ai` in production, `loker_ai_staging` in staging); `QUEUE_TABLE` defaults
to `app.queue_job`.

| Column | Contract |
| --- | --- |
| `kind` | `cv_parse` |
| `payload` | JSON object: `{"cv_document_id": UUID, "user_id": UUID, "r2_object_key": "cvs/...", "sha256": "<64 hex>", "parser_version": "rules-v1"}` (`object_key` is accepted as fallback; the DB row is the source of truth) |
| `status` | `queued` → `running` → `done`, retry back to `queued`, or terminal `failed`/`dead`/`canceled` |
| `attempts` / `max_attempts` | Claim increments `attempts`; exhausted or permanent errors set `dead` |
| `available_at` | Earliest next claim time; retries set `now() + backoff` |
| `locked_by` / `locked_at` / `lease_expires_at` | Worker lease; stale leases are recovered on poll/restart |
| `result` | Safe JSON metadata only (`cv_document_id`, counts, flags, parser version); never raw bytes/text/PII |
| `last_error` | Safe error code only (for example `storage_unavailable`) |

Claim runs in one transaction with `FOR UPDATE SKIP LOCKED`, ordered by
`priority DESC, available_at ASC, created_at ASC`. Finish/fail updates are
fenced by `status='running' AND locked_by=<worker_id>`, so a worker that lost
its lease cannot overwrite a newer claim.

`docs/database.md` lists the least-privilege grants: `loker_ai*` can read/write
queue jobs, update CV parse fields, and insert pending proposals; it cannot
write `app.fact_bank_item` or approve proposals.

## Processing flow

1. Validate payload UUID, load `app.cv_document` (deleted/missing docs fail
   clearly without fetching R2).
2. Idempotency per CV hash/parser version:
   - `cv_document.status='parsed'` + matching `parse_version` is a duplicate;
   - an existing `(user_id, cv_sha256, parser_version)` proposal set marks a
     re-uploaded identical CV parsed without recreating proposals;
   - proposal primary key IDs are deterministic UUIDv5 values from
     `user_id|parser_version|kind|normalized fields` (not raw bytes), so retries
     and repeated CVs dedupe via `ON CONFLICT (id) DO NOTHING`. Existing
     approved/rejected proposals are never overwritten.
3. Reject `size_bytes > 2097152` (2 MB) before R2; R2 fetch streams with a
   2 MB cap and signed SigV4 requests using `R2_ENDPOINT` (or
   `R2_ACCOUNT_ID`), `R2_BUCKET_CVS`, `R2_ACCESS_KEY_ID`,
   `R2_SECRET_ACCESS_KEY`, and `R2_STORAGE_MODE` (`live` in staging/prod;
   `test` in-memory no-op default; `disabled` fails closed). `R2_STORAGE_MODE`
   and lifecycle rules are documented in [`object-storage.md`](object-storage.md).
   The worker fetches by object key; raw bytes are never written to Postgres,
   logs, metrics, trace attributes, or queue result.
4. Extract text from PDF (`pypdf`) and DOCX (`word/document.xml` XML),
   rejecting encrypted, corrupted, unsupported, empty, oversized, missing, or
   hash-mismatched files with safe codes: `file_too_large`, `unsupported_file`,
   `corrupted_file`, `encrypted_file`, `empty_document`, `missing_object_key`,
   `object_not_found`, `hash_mismatch`, `storage_unavailable`,
   `raw_delete_failed`.
5. Sanitize text (HTML/script tags, control/zero-width chars, whitespace
   normalization; contact info redacted from snippets/facts) and extract rules
   candidates with `kind`, `category`, title/organization/location/dates/
   current flag, bullets, skills, `source_snippet` (≤240 chars), and
   `confidence` (0..1). Supported kinds: `summary`, `skill`, `experience`,
   `education`, `project`, `certification`, `achievement`. Output ordering and
   candidate values are deterministic for golden tests.
6. Insert rows into `app.fact_proposal` with `status='pending'`. The Python
   role has only `SELECT, INSERT` on this table; approval/rejection and writes
   to verified `app.fact_bank_item` remain Go API work. No AI auto-write.
7. Mark `cv_document` parsed (`parse_version`, `parsed_at`). If
   `CV_DELETE_RAW_AFTER_PARSE=true` (default; configurable), delete the R2
   object and clear `r2_object_key` with `raw_deleted_at`; deletion failures
   retry via the queue without losing parsed proposals.

## Retries, backoff, dead-letter, restart

- Transient failures (R2/DB unavailable, raw delete failure) requeue with
  exponential backoff: `min(base * 2^(attempts-1), max)` using
  `WORKER_RETRY_BASE_SECONDS` (30) and `WORKER_RETRY_MAX_SECONDS` (3600).
- Permanent validation failures go straight to `dead` on first attempt.
- `dead` rows trigger a safe structured log (`job dead-lettered` with job id,
  kind, attempts, error code), metric
  `loker_worker_dead_letters_total{job_kind}`, `cv_document` failed state (for
  parse failures), and an optional webhook alert when
  `WORKER_ALERT_WEBHOOK_URL` is configured (JSON metadata only, no payload/PII;
  alert delivery failures never crash the worker).
- Leases (`WORKER_LEASE_SECONDS`, default 300) are recovered on every tick:
  expired running jobs return to `queued` for another attempt, or become `dead`
  with `lease_expired` when attempts are exhausted. The worker catches DB/queue
  exceptions per tick and keeps heartbeating, so restarts/SIGTERM are safe.

## Proposals approval boundary

`app.fact_proposal` mirrors fact-bank fields (`kind`, organization/title/
location/dates, bullets, skills, source snippet, confidence) plus `status`
(`pending`/`approved`/`rejected`), `fact_bank_item_id`, `reviewed_at`,
`cv_sha256`, `parser_version`, and `source_cv_id`. Go API exposes
`GET /v1/me/fact-proposals?status=pending` for app review cards,
`POST /v1/me/fact-proposals/{id}/approve` (optional reviewer edits validated like
a manual fact; rejects placeholder values such as `[X]%` and empty facts with
`400`), and `POST /v1/me/fact-proposals/{id}/reject`. Approval atomically creates
a verified `app.fact_bank_item` with `source='cv'`, sets proposal status and
`fact_bank_item_id`, and is idempotent; repeat rejection is idempotent. Never
auto-approve. `POST /v1/me/onboarding/complete` stamps
`user_profile.onboarding_completed_at` after review/preferences in the app.

## Observability and privacy

 - Metrics: `loker_queue_depth{state=pending|processing|dead}`,
   `loker_queue_oldest_age_seconds`, `loker_cv_parse_total{status=success|duplicate|failure}`,
   `loker_cv_parse_duration_seconds`, `loker_worker_jobs_total{job_kind,status}`,
   `loker_worker_dead_letters_total{job_kind}`,
   `loker_worker_queue_wait_seconds{job_kind}`,
   `loker_storage_errors_total{operation,code}` (safe codes only, never object
   keys/URLs/bytes), plus worker heartbeat.
- Traces: `worker.poll`, `job.process`, `cv.fetch`, `cv.extract`,
  `cv.proposals`, `cv.raw_delete` with safe identifiers/counts only; query
  strings, payloads, object keys, file names, snippets, emails, phones, and raw
  bytes never appear in spans/metrics/logs.
- Logs are JSON with allowlisted fields (`job_id`, `job_kind`, `attempts`,
  `proposal_count`, `outcome`, `error_type`).

## Staging queue test (synthetic data only, host action)

Run only on sumo-jkt after staging migration + worker deployment, using a
staging `.env` (mode 600) loaded into the shell without echoing values:

```bash
cd /opt/loker-staging
docker compose -p loker-staging ps api ai worker
cd ~/developer/personal/loker/python
set -a; . /home/ubuntu/loker-staging.env; set +a   # owner/API staging DB env
APP_ENV=staging SMOKE_DATABASE_URL="$DATABASE_URL" \
  uv run --frozen python -m loker_ai.cv_smoke --confirm-staging --cleanup
```

The smoke module refuses non-staging `APP_ENV` and any database other than
`loker_app_staging`, creates a synthetic `staging-cv-smoke-*@example.invalid`
user, uploads a tiny sanitized PDF to `R2_BUCKET_CVS`, inserts the
`cv_document` metadata + `cv_parse` job, waits for the staging worker, verifies
pending proposals + no raw key/fact-bank rows, prints metadata counts only, and
cleans up with `--cleanup` (omit it to inspect proposals; clean up SQL then).
Requirements on staging host: migration `0006_cv_parsing.sql` applied, R2
bucket/CORS/credentials, `R2_STORAGE_MODE=live`, `R2_*` and `QUEUE_DATABASE_URL`
set on both `api` and `worker`, staging worker running the same image SHA as
staging `api`/`ai`, and `WORKER_ALERT_WEBHOOK_URL` set if webhook alerts are
desired. Verify queue metrics, no PII in Loki/Tempo, raw object deleted, and
`loker_storage_errors_total` not increasing before promoting production. Bucket
setup, lifecycle, expire rules, signed URLs, and live smoke
(`loker_ai.storage_smoke`) are documented in
[`object-storage.md`](object-storage.md). No live staging/production commands
are run from this repo checkout.

## Known limits

- Text-based PDFs and DOCX only; scanned/image PDFs need OCR later (they fail
  as `empty_document`).
- Legacy `.doc`/OLE and password-protected files fail clearly
  (`unsupported_file`/`encrypted_file`); no decryption.
- Deterministic rules parser, not an LLM; odd CV layouts may produce fewer
  candidates. No vectorization/LLM is triggered by this pipeline.
- Go upload/approval endpoints are owned by the Go API; this module documents
  and consumes their queue/proposal contract.
