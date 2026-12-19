# Loker Go API

Foundation service for the Loker monorepo: health/status routes, public job reads, and the auth/session system of record.

```bash
go run ./cmd/api
go test ./...

# Apply app database migrations as the env owner role (DATABASE_URL from host env; see docs/database.md)
go run ./cmd/migrate
```

Environment: `PORT` (default `8080`), `DATABASE_URL` (app Postgres queries, `/readyz`, auth storage), `GOLD_DATABASE_URL` (read-only `gold.public_job` access as `loker_gold_ro` / `loker_gold_ro_staging`; if unset, read endpoints return 503 while `/healthz` stays available), `ELT_DATABASE_URL` (ELT `loker` DB narrow grants for close-report writes and closed/stale tombstone reads; falls back to `GOLD_DATABASE_URL`), optional `LOKER_REPORT_HASH_SALT` (shared API+ELT opaqueness salt), `AI_BASE_URL` (Python AI service for `/api/v1/status`), `OTEL_EXPORTER_OTLP_ENDPOINT`, `APP_ENV`, `APP_VERSION`, `OTEL_SDK_DISABLED`. Metrics are exposed on `/metrics`; see [`../docs/observability.md`](../docs/observability.md).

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
| `POST` | `/v1/auth/account/delete` | Requires session + CSRF; marks `status='pending_deletion'` + `deleted_at`, revokes all sessions, clears cookies, returns `202 {"status":"pending_deletion"}`. Full data cascade is tracked in the privacy issue. |

Security details:

- Session cookie `loker_session`: `HttpOnly`, `Secure` in staging/production, `SameSite=Lax`, `Domain=$SESSION_COOKIE_DOMAIN`, `Path=/`; raw token never stored, only HMAC-SHA256 hash. Session TTL is 30 days; session token + CSRF token rotate on login and on `/session/rotate`.
- CSRF cookie `loker_csrf`: readable signed double-submit token (not the session token); every state-changing route requires the cookie plus matching `X-CSRF-Token` header and rejects a non-allowlisted `Origin` when present. CORS allows credentials only for configured origins.
- Magic-link email links put `token` in the query string on the validated return URI (default `AUTH_BASE_URL`); the frontend extracts it and calls `POST /v1/auth/magic-link/verify` with CSRF. Tokens are never logged or placed in session cookies.
- Rate limits are fixed-window in-memory per process (magic-link request: 5/15m per email, 20/15m per IP; verify: 30/15m per IP). `shortcut: per-process counters; move to shared storage before running multiple API replicas.` Per-IP keys use the socket peer unless `AUTH_TRUST_PROXY=true`, in which case the first `X-Forwarded-For` value is used behind the trusted proxy.
- Logs emit only method/route/status/error-type; emails, tokens, state, nonces, codes, and verifiers are never logged.

Magic link email delivery goes through `internal/email.Sender`. Until issue #24 wires a real provider, `EMAIL_PROVIDER` unset/`test`/`noop` uses a test sender that makes no external calls; unknown providers fail closed to test mode with a warning. Staging therefore sends no real email unless explicitly configured after #24 lands.

### Auth env (see [`../.env.example`](../.env.example) and [`../docs/env-inventory.md`](../docs/env-inventory.md))

`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` (defaults to `PUBLIC_API_ORIGIN/v1/auth/google/callback`), optional `GOOGLE_AUTH_URL`/`GOOGLE_TOKEN_URL`/`GOOGLE_JWKS_URL`/`GOOGLE_ISSUER`, `MAGIC_LINK_SECRET`, `SESSION_SECRET`, `AUTH_BASE_URL`, `AUTH_ALLOWED_REDIRECT_URIS`, `AUTH_ALLOWED_ORIGINS`, `AUTH_TRUST_PROXY`, `SESSION_COOKIE_DOMAIN`, `SESSION_COOKIE_SECURE`, `EMAIL_PROVIDER`, `EMAIL_FROM`, `EMAIL_PROVIDER_API_KEY` (unused until #24). If auth secrets or `DATABASE_URL` are missing, auth routes return `503` and `/healthz` stays up.

### Local/live walkthrough

Offline tests cover the full flows with fake Google OAuth, fake email sender, and an in-memory store (`go test ./internal/auth`), including PKCE/state/nonce validation, cancel/error states, replay, expiry, rate limits, cookie flags, CSRF, rotation, logout-all, deletion hook, and no-PII logs.

Live staging setup (not run from repo/CI; no real secrets in repo):

1. Run migration `0004_auth.sql` with the owner env (`go run ./cmd/migrate`).
2. In Google Cloud console create an OAuth Web client with redirect URI `${PUBLIC_API_ORIGIN}/v1/auth/google/callback` (or `GOOGLE_REDIRECT_URI`); set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and allowed frontend return URIs in `AUTH_ALLOWED_REDIRECT_URIS` in the host-only mode `600` env file.
3. Generate random `SESSION_SECRET` and `MAGIC_LINK_SECRET`; set `SESSION_COOKIE_DOMAIN`, `AUTH_BASE_URL`, `PUBLIC_APP_ORIGIN`, `PUBLIC_API_ORIGIN`. Set `AUTH_TRUST_PROXY=true` only behind Caddy/Cloudflare.
4. Keep `EMAIL_PROVIDER=test` in staging until #24 supplies a real provider and explicit real-send configuration; real magic-link delivery requires that follow-up.
5. Verify `/healthz` and `GET /v1/auth/csrf`; full frontend login wiring is tracked separately.

Secrets are supplied by the host environment, never committed ([`.env.example`](../.env.example)).
