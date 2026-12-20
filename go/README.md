# Loker Go API

Foundation service for the Loker monorepo: health/status routes, public job reads, and the auth/session system of record.

```bash
go run ./cmd/api
go test ./...

# Apply app database migrations as the env owner role (DATABASE_URL from host env; see docs/database.md)
go run ./cmd/migrate
```

Environment: `PORT` (default `8080`), `DATABASE_URL` (app Postgres queries, `/readyz`, auth storage), `GOLD_DATABASE_URL` (read-only `gold.public_job` access as `loker_gold_ro` / `loker_gold_ro_staging`; if unset, read endpoints return 503 while `/healthz` stays available), `ELT_DATABASE_URL` (ELT `loker` DB narrow grants for close-report writes and closed/stale tombstone reads; falls back to `GOLD_DATABASE_URL`), optional `LOKER_REPORT_HASH_SALT` (shared API+ELT opaqueness salt), `AI_BASE_URL` (Python AI service for `/api/v1/status`), `OTEL_EXPORTER_OTLP_ENDPOINT`, `APP_ENV`, `APP_VERSION`, `OTEL_SDK_DISABLED`. Metrics are exposed on `/metrics`; see [`../docs/observability.md`](../docs/observability.md).

Optional core limits: `CORE_RATE_WINDOW_SECONDS` (default `3600`), `CV_UPLOAD_LIMIT` (`10`), `CV_ACTIVE_QUOTA` (`20`), `TAILOR_LIMIT` (`20`), `COVER_LETTER_LIMIT` (`20`), `REPORT_LIMIT` (`20`). CV upload uses `R2_ENDPOINT` (or `R2_ACCOUNT_ID`), `R2_BUCKET_CVS`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` and `CV_PARSER_VERSION` (default `rules-v1`); if R2 is unconfigured, `POST /v1/me/cvs/upload` fails closed with `503 cv storage unavailable`. Metrics are exposed on `/metrics`; see [`../docs/observability.md`](../docs/observability.md).

Public job endpoints (contract in [`docs/public-job-contract.md`](../docs/public-job-contract.md)):

- `GET /v1/jobs?limit=20` — active safe jobs from `gold.public_job`; `limit` 1..100 (default 20).
- `GET /v1/jobs/{slug}` — one safe job or 404; closed/stale/expired slugs return `410` tombstone metadata (status, status_reason, last_checked_at, apply_disabled) when `ELT_DATABASE_URL` is configured.
- `POST /v1/jobs/{slug}/report` — public close report (`{"reason":"closed"}`; allowed reasons `closed|expired|not_found|other`). Auth optional; reporter identity from `X-Reporter-Id`/`X-User-ID`/`loker_reporter_id`/session cookie or an opaque anonymous fallback is hashed with `LOKER_REPORT_HASH_SALT` and never stored raw. One report per reporter/job; threshold ≥2 unique reports, or 1 when `last_verified_at` is older than 3 days, marks the job `stale` and queues it for the priority sweeper. First report returns `201`, duplicate `200`.

## Auth and sessions

Google OAuth 2.0 (Authorization Code + PKCE, state + OIDC nonce, ID token signature/issuer/audience/expiry checks) and email magic links. There are no passwords. `app.users` stores normalized lowercase email + optional `google_sub`; `app.sessions` stores only keyed token hashes (`SESSION_SECRET` for session tokens, `MAGIC_LINK_SECRET` for magic links), purposes `session` and `magic_link`. Rotating either secret invalidates the matching outstanding tokens.

Routes (JSON, cookie-auth):

| Method | Path | Behavior |
| --- | --- | --- |
| `GET` | `/v1/auth/csrf` | Set/return the signed CSRF cookie token (`{"csrf_token": "..."}`). |
| `GET` | `/v1/auth/session` | Current session user or `401`; refreshes the CSRF cookie if missing. |
| `POST` | `/v1/auth/magic-link` | Body `{"email","redirect_uri"?}`. Generic `202` for known/unknown/inactive emails; link uses single-use token, 15m TTL, rate-limited per normalized email and IP. |
| `POST` | `/v1/auth/magic-link/verify` | Body `{"token"}`. Atomically consumes the hashed token, marks email verified, creates a rotated session + CSRF cookie; invalid/used/expired/disabled all return the same `400`. |
| `GET` | `/v1/auth/google/start?redirect_uri=...` | Validates `redirect_uri` against the allowlist, stores signed state/nonce/PKCE verifier in an HttpOnly cookie, redirects to Google. |
| `GET` | `/v1/auth/google/callback` | Validates state/nonce/PKCE + ID token, links/creates user by `google_sub` or normalized email, rotates session, redirects to the allowed return URI with `?auth=ok` or `?auth_error=cancelled|oauth_failed`. Existing sessions are not cleared on cancel/error. |
| `POST` | `/v1/auth/logout` | Requires session + CSRF; revokes the current session and clears cookies. |
| `POST` | `/v1/auth/logout-all` | Requires session + CSRF; revokes every session for the user. |
| `POST` | `/v1/auth/session/rotate` | Requires session + CSRF; revokes the old token and issues a new one with the same expiry. |
| `POST` | `/v1/auth/account/delete` | Requires session + CSRF; marks `status='pending_deletion'` + `deleted_at`, revokes all sessions, cancels pending reminder emails, removes saved jobs/applications/timeline rows, clears cookies, returns `202 {"status":"pending_deletion"}`. Remaining data cleanup is tracked in the privacy issue. |

Security details:

- Session cookie `loker_session`: `HttpOnly`, `Secure` in staging/production, `SameSite=Lax`, `Domain=$SESSION_COOKIE_DOMAIN`, `Path=/`; raw token never stored, only HMAC-SHA256 hash. Session TTL is 30 days; session token + CSRF token rotate on login and on `/session/rotate`.
- CSRF cookie `loker_csrf`: readable signed double-submit token (not the session token); every state-changing route requires the cookie plus matching `X-CSRF-Token` header and rejects a non-allowlisted `Origin` when present. CORS allows credentials only for configured origins.
- Magic-link email links put `token` in the query string on the validated return URI (default `AUTH_BASE_URL`); the frontend extracts it and calls `POST /v1/auth/magic-link/verify` with CSRF. Tokens are never logged or placed in session cookies.
- Rate limits are fixed-window in-memory per process (magic-link request: 5/15m per email, 20/15m per IP; verify: 30/15m per IP). `shortcut: per-process counters; move to shared storage before running multiple API replicas.` Per-IP keys use the socket peer unless `AUTH_TRUST_PROXY=true`, in which case the first `X-Forwarded-For` value is used behind the trusted proxy.
- Logs emit only method/route/status/error-type; emails, tokens, state, nonces, codes, and verifiers are never logged.

Magic link email delivery goes through `internal/email.Sender`. With `DATABASE_URL` configured, `OutboxSender` renders the magic-link or account/security template (HTML escaped) and inserts an idempotent row into `app.email_outbox`; the Python worker delivers rows through the configured provider or local capture/test mailbox ([`../docs/email.md`](../docs/email.md)). `GET/POST /v1/email/unsubscribe` verifies signed no-login digest tokens and updates preferences/suppression; `POST /v1/email/providers/resend/webhook` verifies Resend/Svix signatures and records bounce/complaint suppression. Recipients, tokens, bodies, and provider secrets are never logged.

### Auth env (see [`../.env.example`](../.env.example) and [`../docs/env-inventory.md`](../docs/env-inventory.md))

`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` (defaults to `PUBLIC_API_ORIGIN/v1/auth/google/callback`), optional `GOOGLE_AUTH_URL`/`GOOGLE_TOKEN_URL`/`GOOGLE_JWKS_URL`/`GOOGLE_ISSUER`, `MAGIC_LINK_SECRET`, `SESSION_SECRET`, `AUTH_BASE_URL`, `AUTH_ALLOWED_REDIRECT_URIS`, `AUTH_ALLOWED_ORIGINS`, `AUTH_TRUST_PROXY`, `SESSION_COOKIE_DOMAIN`, `SESSION_COOKIE_SECURE`, `EMAIL_FROM` (envelope sender), `EMAIL_UNSUBSCRIBE_SECRET` (digest unsubscribe link signing/verify), `EMAIL_WEBHOOK_SECRET` (Resend/Svix webhook verification), `PUBLIC_API_ORIGIN` (unsubscribe route base). Worker provider/capture settings live in `EMAIL_PROVIDER`, `EMAIL_LIVE_SEND`, `EMAIL_PROVIDER_API_KEY`, `EMAIL_TEST_RECIPIENT`, `EMAIL_CAPTURE_DIR` ([`../docs/email.md`](../docs/email.md)). If auth secrets or `DATABASE_URL` are missing, auth routes return `503` and `/healthz` stays up.

### Local/live walkthrough

Offline tests cover the full flows with fake Google OAuth, fake email sender, and an in-memory store (`go test ./internal/auth`), including PKCE/state/nonce validation, cancel/error states, replay, expiry, rate limits, cookie flags, CSRF, rotation, logout-all, deletion hook, and no-PII logs.

Live staging setup (not run from repo/CI; no real secrets in repo):

1. Run migration `0004_auth.sql` with the owner env (`go run ./cmd/migrate`).
2. In Google Cloud console create an OAuth Web client with redirect URI `${PUBLIC_API_ORIGIN}/v1/auth/google/callback` (or `GOOGLE_REDIRECT_URI`); set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and allowed frontend return URIs in `AUTH_ALLOWED_REDIRECT_URIS` in the host-only mode `600` env file.
3. Generate random `SESSION_SECRET` and `MAGIC_LINK_SECRET`; set `SESSION_COOKIE_DOMAIN`, `AUTH_BASE_URL`, `PUBLIC_APP_ORIGIN`, `PUBLIC_API_ORIGIN`. Set `AUTH_TRUST_PROXY=true` only behind Caddy/Cloudflare.
4. Keep `EMAIL_LIVE_SEND=false` in staging until the email domain-auth checklist in [`../docs/email.md`](../docs/email.md) passes; email rows are enqueued in `app.email_outbox`, and live staging sends require `EMAIL_TEST_RECIPIENT` allowlisting.
5. Verify `/healthz` and `GET /v1/auth/csrf`; full frontend login wiring is tracked separately.

Secrets are supplied by the host environment, never committed ([`.env.example`](../.env.example)). R2 env names and scoped tokens are in [`docs/env-inventory.md`](../docs/env-inventory.md) and [`docs/object-storage.md`](../docs/object-storage.md); set `R2_STORAGE_MODE=live` only on staging/production hosts.

## Core data API (#15)

Migration [`db/migrations/0005_core_data.sql`](../db/migrations/0005_core_data.sql) adds optimistic-concurrency `version` columns, fact provenance (`source` in `manual|cv|ai|import`), approval timestamp, fact soft-delete, list indexes, and keeps soft-deleted verified facts out of `loker_vectors.profile_source`. `app.fact_bank_item` is the `resume_facts` fact bank: Python AI never writes it; this Go API is the only writer and approval path. `app.cv_document` stores metadata and an R2 object key only (`cvs/{user_id}/...`); raw CV bytes are rejected and never stored in Postgres.

OpenAPI 3.1 shapes live in [`docs/openapi.json`](../docs/openapi.json); a Go test parses the spec and asserts every documented operation resolves to its handler and every core route is documented.

Authenticated routes require the `loker_session` cookie; state-changing routes require `loker_csrf` + matching `X-CSRF-Token` and an allowed Origin when present (except the report hook above). Cross-user resource IDs return `404`. Errors are JSON `{"error":"..."}`; lists use `{"items":[...],"limit":N,"offset":N,"total":N,"has_more":bool}` with `limit` 1..100 (default 20) and non-negative `offset`. Fact and CV `PATCH` require `version`; profile, preferences, saved-job, and application `PATCH` accept optional `version` and enforce it when supplied; approve/delete accept optional `?version=`. Stale versions return `409 {"error":"version conflict"}`.

| Method | Path | Notes |
| --- | --- | --- |
| `GET`, `PATCH` | `/v1/me` | User display fields + profile; creates default profile row; `PATCH` requires `version`. |
| `GET`, `PATCH` | `/v1/me/preferences` | Matching preferences including opt-in `email_reminders`; `PATCH` requires `version` and reschedules/cancels pending application reminders. |
| `GET`, `POST` | `/v1/me/facts` | Paginated resume facts (filters `kind`, `verified`); creates unverified facts with `source` + optional owned `source_cv_id`. |
| `GET`, `PATCH`, `DELETE` | `/v1/me/facts/{id}` | Get, versioned edit, or soft-delete a fact. |
| `POST` | `/v1/me/facts/{id}/approve` | Approves/verifies a fact (optional `?version=`); idempotent once verified. |
| `GET`, `POST` | `/v1/me/cvs` | CV metadata list/register. `POST` validates filename, PDF/DOCX MIME, 1..2 MiB size, optional SHA-256, and `cvs/{user_id}/` R2 key; enforces per-user upload rate limit and active CV quota (`429` + `Retry-After` for windowed limit). |
| `POST` | `/v1/me/cvs/upload` | Multipart `file` (PDF/DOCX, max 2 MiB, content-validated) plus optional `role_tag`/`include_in_ai_memory`. Stores bytes in private R2 under `cvs/{user_id}/` via `internal/storage`, inserts `cv_document` + `cv_parse` queue job in one transaction, and returns `201 CV`. Fails closed `503` when R2 is unconfigured/unavailable. |
| `GET` | `/v1/me/fact-proposals` | Paginated `app.fact_proposal` candidates (`status=pending|approved|rejected`, default `pending`) with plain-text source snippets for UI review. |
| `POST` | `/v1/me/fact-proposals/{id}/approve` | Optional JSON reviewer edits; validates the merged fact, rejects `[X]`/`[N]` placeholder values and empty facts (`400`), atomically creates a verified `fact_bank_item` (`source=cv`) and marks the proposal approved. Re-approving is idempotent. |
| `POST` | `/v1/me/fact-proposals/{id}/reject` | Marks a pending proposal rejected (discard); idempotent for rejected, `409` after approval. |
| `POST` | `/v1/me/onboarding/complete` | Stamps `user_profile.onboarding_completed_at` once and returns the profile (idempotent). |
| `GET`, `PATCH`, `DELETE` | `/v1/me/cvs/{id}` | Get, versioned metadata edit (`file_name`, `role_tag`, `include_in_ai_memory`), soft-delete (also deletes the private R2 object; failures are retried by orphan cleanup). |
| `POST` | `/v1/me/cvs/{id}/upload-url` | Owner-only short-lived presigned PUT URL (signed `Content-Type` + `If-None-Match: *`, no overwrite). |
| `POST` | `/v1/me/cvs/{id}/download-url` | Owner-only short-lived presigned GET URL. |
| `GET`, `POST` | `/v1/me/saved-jobs` | Bookmark list; `POST` upserts by `job_key` (201 created / 200 updated). |
| `PATCH`, `DELETE` | `/v1/me/saved-jobs/{job_key}` | Versioned note/snapshot edit or delete. |
| `GET`, `POST` | `/v1/me/applications` | Tracker list (optional `stage` filter); create rejects duplicate user/job (`409`), verifies owned tailored-resume/cover-letter refs, records a `created` timeline event, and schedules an opt-in reminder when applicable. |
| `GET`, `PATCH`, `DELETE` | `/v1/me/applications/{id}` | Get, versioned stage/note/follow-up/ref edit (stage `applied` stamps `applied_at`; identical patches are idempotent no-ops with no version bump/event; changes append timeline events and sync the reminder), delete (cascades events, cancels reminders). |
| `GET` | `/v1/me/applications/{id}/events` | Paginated immutable timeline history for one owned application (newest first). |
| `GET` | `/v1/me/tailored-resumes/{id}`, `/v1/me/cover-letters/{id}` | Get one owned tailored artifact for tracker links (cross-user returns `404`). |
| `GET`, `POST` | `/v1/me/cover-letters` | Paginated cover letters (optional `job_key`) / manual draft create linked to optional job/resume. |
| `POST` | `/v1/me/cover-letters/generate` | Grounded generation via Python LangGraph from approved facts + target job/JD; rate-limited by `COVER_LETTER_LIMIT`; `422` with `fact_check` when claims are flagged. |
| `GET`, `PATCH`, `DELETE` | `/v1/me/cover-letters/{id}` | Reload, versioned edit (content edits re-verify facts), delete. |
| `POST` | `/v1/me/cover-letters/{id}/regenerate` | Regenerate with instructions/tone as a new draft revision. |
| `POST` | `/v1/me/cover-letters/{id}/approve` | Re-verify current content and approve (`422` when flagged). |
| `POST` | `/v1/me/cover-letters/{id}/restore` | Restore an older version snapshot as a new draft revision. |
| `GET` | `/v1/me/cover-letters/{id}/versions` | Immutable version history (paginated). |
| `GET` | `/v1/me/cover-letters/{id}/export` | Selectable-text PDF export from Python renderer; marks status `exported`. |
| `GET` | `/v1/me/export` | Full user data export (profile, preferences, facts, CV metadata/R2 keys, saved jobs, applications, timeline events, tailored resumes, cover letters + versions, close reports). |
| `POST` | `/v1/jobs/{slug}/report` | Close report (see above). |

Rate/quota hooks: `core.Limits` / `core.Limiter` enforce CV upload and close-report windows plus the active CV quota; `Limiter.AllowTailor` is the hook ready for tailoring endpoints in the AI workflow issue. Both use in-memory fixed windows (`shortcut: per-process counters; replace with shared storage before running multiple API replicas.`). CV uploads stage an object in R2 before transactionally recording metadata + queue job; if the DB write fails, the uploaded object is best-effort deleted. Raw CV bytes are never stored in Postgres, queue results, logs, or traces.

Object storage (#26): `internal/storage` implements private R2 SigV4 upload/presigned PUT/GET/delete, validation (`cvs|exports/{user_id}/{uuid}.{ext}`, content-type/size limits), safe `R2_STORAGE_MODE=live|test|disabled` behavior (default `test` in-memory), delete on CV/account deletion, and `loker_storage_errors_total` metrics. API upload/download URL routes enforce authentication, CSRF, ownership, and TTL clamped to 30..900s (default 300s). Host wiring and rotation: [`docs/object-storage.md`](../docs/object-storage.md). The Go API never stores raw CV bytes in Postgres and never logs object keys/signed URLs.

### Tests (Postgres integration)

`go test ./...` runs offline unit tests when `TEST_DATABASE_URL` is unset and skips Postgres integration tests. To run the full suite, point `TEST_DATABASE_URL` at an **ephemeral/scratch** Postgres database named `loker_app` or `loker_app_staging` with a role that can create the app roles (the CI service uses `postgres` + `POSTGRES_HOST_AUTH_METHOD=trust`). Tests apply `db/migrations/*.sql` themselves and cover fresh installs, upgrade from `0004` with existing rows, migration idempotence, cross-user isolation, version conflicts, CV quota/rate limits, OpenAPI route parity, and least-privilege role checks (`loker_api`, `loker_ai`, `loker_web_ro`; AI cannot write facts or read sessions).

```bash
cd go
TEST_DATABASE_URL='postgres://postgres@127.0.0.1:5432/loker_app?sslmode=disable' go test ./...
```

Never point mutating integration tests at shared staging/production. Live staging verification (documented for the deploy follow-up): run `go run ./cmd/migrate` with the staging owner env (applies any pending migrations), then check `/healthz`, `/readyz`, `GET /v1/auth/csrf`, and OpenAPI-backed endpoints with a staging session. Confirm R2 CV env and `CV_PARSER_VERSION` are set on `api` and that the staging worker is running before testing upload → parse → approval → onboarding complete. No live staging run was performed from this repo issue.

## Resume Studio (#20)

Migration [`db/migrations/0012_resume_studio.sql`](../db/migrations/0012_resume_studio.sql) (after `0011_bank_profile_chat.sql`) adds `plan`, `plan_approved_at`, hashed share token fields, export/discard timestamps, and `discarded` status to `app.tailored_resume`. Routes (all authenticated mutations use session + CSRF/origin checks; full OpenAPI shapes in [`docs/openapi.json`](../docs/openapi.json)):

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/v1/me/tailored-resumes` | Paginated non-discarded resumes. |
| `POST` | `/v1/me/tailored-resumes/plan` | Plan with AI from verified facts; enforces rolling daily quota (default 5/day via `TAILOR_DAILY_LIMIT`/`TAILOR_DAILY_WINDOW_SECONDS`), per-user concurrency lock, global cap hook (`core.Deps.TailorCap` / `TAILOR_GLOBAL_DAILY_CAP`), hourly limiter, and `AI_BASE_URL` timeout (`AI_TAILOR_TIMEOUT_SECONDS`). |
| `GET`, `PATCH`, `DELETE` | `/v1/me/tailored-resumes/{id}` | Get; versioned edit re-runs deterministic Python verifier (editing approved returns to draft); discard before export. |
| `POST` | `/v1/me/tailored-resumes/{id}/plan/approve` | Validates selected fact IDs, calls Python draft workflow, stores content + fact_check + plan_approved_at. |
| `POST` | `/v1/me/tailored-resumes/{id}/approve` | Requires verified draft (`fact_check.status` passed or warning with `acknowledge_warnings=true`); red blocks with 422. |
| `GET` | `/v1/me/tailored-resumes/{id}/export` | Requires approved/exported; renders ATS PDF via Python and marks exported. |
| `POST`, `DELETE` | `/v1/me/tailored-resumes/{id}/share` | Create token (returned once; SHA-256 hash stored) or revoke; approved/exported only; private by default. |
| `GET` | `/v1/shared/resumes/{token}` | Public read-only rendered HTML for active share; revocable; no-store/noindex/CSP. |

Go proxies resume AI calls through `internal/aiclient` (`TailorAI` interface in core) to the Python service; no duplicate tables or LLM clients. See [`docs/resume-studio.md`](../docs/resume-studio.md) for flow, guardrails, quota details, and live steps.
