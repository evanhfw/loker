# Transactional email, magic links, and Daily Picks digest (#24)

The app sends transactional email for sign-in magic links, account/security
notices, and Daily Picks digests. Mail is never sent directly by the Go API or
by Python request handlers: the Go API renders a message and inserts a row into
`app.email_outbox`; the Python worker claims rows (leased, with retry/backoff)
and delivers them through the configured provider or a local test-mailbox
capture adapter. Secrets stay in host-local `.env` files (mode `600`) or GitHub
Actions secrets; they are never committed, logged, or placed in metrics.

## Provider decision

**Selected provider: Resend** (`EMAIL_PROVIDER=resend`). Resend fits the
low-volume transactional use case, has a simple HTTP JSON API, supports
idempotency keys, bounce/complaint webhooks (Svix signatures), and domain
authentication (SPF/DKIM/DMARC) without requiring a long-lived SMTP client or
AWS account plumbing.

Evaluated options:

| Provider | Fit / limits | Notes |
| --- | --- | --- |
| **Resend (chosen)** | Free 3,000 emails/month, 100/day; Pro $20/mo 50,000 emails, no daily cap, overage ~$0.90/1,000 (verify current pricing at <https://resend.com/pricing>) | REST `POST /emails`; `Idempotency-Key` deduplicates retries for 24h; Svix-signed webhooks for `email.bounced`/`email.complained`; SPF/DKIM/DMARC setup in dashboard. |
| Postmark | Strong deliverability and simple API; free tier is small, paid plans are monthly-tiered | Good alternative if Resend deliverability is insufficient; would need a second adapter behind the same worker sender interface. |
| Amazon SES | Lowest per-email cost at high volume, but requires AWS IAM/SES sandbox and production access approval, plus SMTP/API wiring and SNS webhook plumbing | More operational overhead than the current beta volume justifies. |

Record the final pricing/limit review in the hosting ticket before production
enable; the selection is isolated behind `EmailSender` so switching providers
only requires a new adapter in `python/src/loker_ai/email_provider.py`.

## Sending domain and DNS setup

Use a dedicated sending subdomain (for example `mail.loker.example.com`) so
reputation and auth records are isolated from the root domain. Keep the from
address on that subdomain (`Loker <noreply@mail.loker.example.com>`).

1. In the Resend dashboard add the sending subdomain and copy the exact DNS
   records it generates.
2. Publish SPF as a TXT record on the sending subdomain (Resend gives the exact
   value, typically including `include:amazonses.com`/Resend's sending hosts —
   use the dashboard value verbatim, not a guessed value). There must be only
   one SPF TXT record for the subdomain.
3. Publish the DKIM record(s) Resend generates. Prefer CNAME (or TXT if
   required) on the dashboard-provided selector names; wait for verified status.
4. Publish DMARC on `_dmarc.<sending-subdomain>` (or the parent domain):
   - start with `v=DMARC1; p=none; rua=mailto:<operator mailbox>;` while
     monitoring;
   - once DNS/DKIM/SPF pass consistently, move to `p=quarantine` and then
     `p=reject`.
   Do not enable `p=reject` before Resend domain verification passes and a
   real test mail is delivered.
5. Configure the Resend webhook endpoint to
   `https://<PUBLIC_API_ORIGIN>/v1/email/providers/resend/webhook` with events
   `email.bounced` and `email.complained`; store its signing secret
   (`whsec_...` value) only as host-only `EMAIL_WEBHOOK_SECRET` (mode `600`).
6. Add `EMAIL_PROVIDER_API_KEY` only to host-local env files on sumo-jkt
   (`STAGING_ENV` / `PROD_ENV`, mode `600`) or GitHub Actions secrets if a
   deployment job needs it. Never put real values in `.env.example`, docs, CI
   logs, or issues.

Live verification checklist (host-only; not run from this repo checkout):

- [ ] Sending subdomain shows verified SPF + DKIM in provider dashboard.
- [ ] DMARC record resolves (`dig _dmarc.<subdomain> TXT`).
- [ ] `EMAIL_PROVIDER=resend`, `EMAIL_LIVE_SEND=true`, `EMAIL_PROVIDER_API_KEY`,
      and `EMAIL_FROM=noreply@mail.<domain>` are set in a mode `600` host env.
- [ ] Staging has `EMAIL_TEST_RECIPIENT=<Evan-controlled test mailbox>`; send a
      magic link and digest to that address and verify links work.
- [ ] Send one real test message to an address Evan controls, verify headers
      show `spf=pass`/`dkim=pass`/`dmarc=pass`, then promote production.
- [ ] Click unsubscribe in the test digest; verify preference is `off` and a
      subsequent digest is not sent.

## Runtime flow and outbox contract

Migration `db/migrations/0008_email_provider.sql` adds to `app.email_outbox`:

| Column | Contract |
| --- | --- |
| `idempotency_key` | Unique when present; Go API uses `magic_link:<token hash>`, `account_security:<event>:<user>`, digest builder uses `digest:<user_id>:<pick_date>`. Insert conflict is a no-op. |
| `status` | `pending -> sending -> sent`, retry back to `pending`, terminal `failed`, `canceled` (suppressed), or `sending` recovered on lease expiry. |
| `attempts` / `max_attempts` | Worker increments on claim; exhausted/retryable=false rows become `failed`. Default `max_attempts=5`. |
| `scheduled_at` | Retry backoff target (`now() + min(base * 2^(attempts-1), max)`), defaults `30s` base / `3600s` cap. |
| `locked_by` / `locked_at` / `lease_expires_at` | Worker lease; expired `sending` rows are recovered to `pending` or `failed`. |
| `payload` | Rendered JSON: `{"from","to","text","html","headers"?}`; worker sends it as stored. |
| `provider_message_id` / `sent_at` / `last_error` | Provider id or safe error code (`http_503`, `staging_recipient_blocked`, `suppressed_bounce`, ...). Never stores tokens or raw provider responses. |

The Go API writes rendered rows through `internal/email.OutboxSender` (and
`email.Enqueue` for scheduled tracker reminders inside the application
transaction). The Python worker drains `app.email_outbox` each tick with `FOR UPDATE SKIP LOCKED`
and the same lease/recovery pattern as `app.queue_job`. Provider retries reuse
the same `Idempotency-Key` header; Resend deduplicates retried sends for up to
24 hours, and the unique outbox key prevents duplicate rows forever.

`app.email_suppression` stores normalized addresses with a reason:

| Reason | Effect |
| --- | --- |
| `bounce`, `complaint`, `manual` | Blocks all templates for the address. Recorded by the Resend webhook (`email.bounced` / `email.complained`) after Svix signature verification. |
| `unsubscribe` | Blocks marketing/tracker mail (`daily_picks_digest`, `application_reminder`); magic-link and account/security mail still deliver. Created by the signed unsubscribe endpoint. Re-enabling `daily_picks_cadence` to `daily`/`weekly` clears this row. |

## Templates and links

Rendered in the Go API (`go/internal/email/templates.go`) for magic links and
account/security notices; Daily Picks digest rendering and safe HTML escaping
live in `python/src/loker_ai/email_digest.py`:

- **Magic link** (`template=magic_link`): single-use link with 15-minute expiry
  (configurable via `MagicLinkTTL`), plain-text and HTML (escaped via
  `html/template`). Subject: `Your Loker sign-in link`.
- **Account/security notice** (`template=account_security`): escaped
  title/body/link for security events. Account deletion is hard-purged
  immediately on request and intentionally does not enqueue a post-deletion
  outbox row (no deleted PII retained); more security events can reuse
  `RenderAccountSecurityNotice` without changing the outbox contract.
- **Application reminder** (`template=application_reminder`): optional one-time
  reminder for a tracked application's `next_follow_up_at`, only when
  `job_preference.email_reminders=true`. Go renders escaped plain text/HTML with
  the job title/company, follow-up time, tracker link, and preference link. The
  outbox row is scheduled for the follow-up timestamp with idempotency key
  `application_reminder:<application_id>:<unix_nano>`; changes cancel pending
  rows and reschedule only the latest timestamp. Terminal stages
  (`rejected|withdrawn`), cleared follow-ups, disabled preferences, account
  deletion, and suppressed addresses never send. The worker treats
  `unsubscribe` as blocking this template as well.
- **Daily Picks digest** (`template=daily_picks_digest`): top 3–5 picks from the
  latest `app.daily_pick` date (`status` in `new|viewed|saved`), ordered by
  `rank`, with job link `<PUBLIC_WEB_ORIGIN>/jobs/<slug>`, reason/company/
  location when present, no tracking pixels, and:
  - signed no-login unsubscribe link:
    `<PUBLIC_API_ORIGIN>/v1/email/unsubscribe?token=<token>`;
  - preference link: `<AUTH_BASE_URL or PUBLIC_APP_ORIGIN>/settings#email`;
  - headers `List-Unsubscribe: <unsubscribe-url>` and
    `List-Unsubscribe-Post: List-Unsubscribe=One-Click` for RFC 8058 one-click.

Digest builder entry point:
`loker_ai.email_digest.enqueue_daily_picks_digest(repository, outbox, config, user_id)`.
It skips inactive users, `daily_picks_cadence=off`, suppressed addresses,
missing/invalid config, and dates with fewer than 3 usable picks. Call it from
the Daily Picks generation job/CLI; the idempotency key prevents duplicate
digests for the same user/date.

### Unsubscribe token contract

Signed with HMAC-SHA256 using `EMAIL_UNSUBSCRIBE_SECRET`
(`base64url_nopad(payload) + "." + base64url_nopad(mac)`), payload JSON field
order is exact and shared by Go and Python:

```json
{"v":1,"uid":"<user-uuid>","scope":"daily_picks","exp":<unix-seconds>}
```

Default token lifetime is `EMAIL_UNSUBSCRIBE_TTL_DAYS=90`. The Go endpoint
`GET /v1/email/unsubscribe?token=...` shows a confirmation form without
mutating state; `POST` with the same token (including one-click POST) applies
the unsubscribe and returns an escaped HTML confirmation. Invalid, tampered,
wrong-scope, or expired tokens return `400`. Tokens are never logged; the
audit log records only template/outcome (`digest unsubscribe applied`).

## Staging-safe behavior, feature flags, and rate limits

All provider behavior is controlled by env; missing/unknown configuration fails
closed to local capture/no-send mode:

| Variable | Default | Purpose |
| --- | --- | --- |
| `EMAIL_PROVIDER` | `test` | `test` (local capture mailbox), `noop` (discard), `resend`; unknown values fail closed to capture. |
| `EMAIL_LIVE_SEND` | `false` | Explicit opt-in required before Resend can send; absent/false falls back to capture mode. |
| `EMAIL_FROM` | none | From address on the verified sending subdomain. |
| `EMAIL_PROVIDER_API_KEY` | none | Resend API key (host-only secret). Required for live sends. |
| `EMAIL_API_BASE_URL` | `https://api.resend.com` | Override for mock/local provider tests only. |
| `EMAIL_TEST_RECIPIENT` | none | Staging/test mailbox allowlist. Outside `APP_ENV=production`, Resend sends only to this exact normalized address; all other recipients fail `staging_recipient_blocked`. |
| `EMAIL_CAPTURE_DIR` | `/tmp/loker-email-capture` | Local capture directory for test mode. Each captured email is a mode `600` JSON file with to/from/subject/text/html/headers; no network call. |
| `EMAIL_RATE_LIMIT_PER_MINUTE` | `60` | In-process fixed-window send limit. |
| `EMAIL_MAX_PER_TICK` | `10` | Maximum outbox rows processed per worker tick. |
| `EMAIL_RETRY_BASE_SECONDS` / `EMAIL_RETRY_MAX_SECONDS` | `30` / `3600` | Exponential retry backoff base/cap. |
| `EMAIL_UNSUBSCRIBE_SECRET` | none | HMAC signing key for digest unsubscribe tokens; shared by Go API and Python worker. |
| `EMAIL_UNSUBSCRIBE_TTL_DAYS` | `90` | Unsubscribe token validity window. |
| `EMAIL_WEBHOOK_SECRET` | none | Resend/Svix webhook signing secret (`whsec_...`); webhook returns `503` when unset and `401` on bad signature. |

Staging test-mailbox workflow:

1. Keep `EMAIL_PROVIDER=test` (default) and inspect captures in
   `EMAIL_CAPTURE_DIR` for local/dev smoke tests.
2. For provider staging tests, set `EMAIL_PROVIDER=resend`,
   `EMAIL_LIVE_SEND=true`, provider key, verified from address, and
   `EMAIL_TEST_RECIPIENT=<test mailbox>`. Only that address can receive staging
   mail; any real user address is blocked and surfaced as a failed outbox row.
3. Never set `EMAIL_LIVE_SEND=true` in production until the domain-auth and
   real-test-message checklist above is complete.

`shortcut: in-process rate limiter and per-process magic-link limiter; move to
shared Postgres counters before running multiple email/API replicas.`

## Observability and audit

- Metrics (worker `/metrics`, labels include `service`, `env`):
  - `loker_email_sends_total{provider,template,status}` with statuses `sent`,
    `retry`, `failed`, `suppressed`, `rate_limited`;
  - `loker_email_send_duration_seconds{provider,template}`.
- Traces: `email.send` span with template/attempt and safe status only; no
  recipient, subject, body, token, or provider key.
- Logs: JSON structured logs with safe fields only (`template`, `job_id` =
  outbox id, `attempts`, `error_type`/safe code, `outcome`, `provider`).
  Recipients, tokens, links, bodies, API keys, webhook secrets, and raw
  provider responses are never logged. Unsubscribe and webhook handlers log
  template/outcome/event type only.
- Prometheus alert `LokerEmailFailures` fires when
  `loker_email_sends_total{status="failed"}` increases in 10 minutes.

Inspect outbox state (host-local credentials, never paste payloads/tokens):

```sql
SELECT status, template, count(*) FROM app.email_outbox GROUP BY 1, 2 ORDER BY 1, 2;
SELECT id, template, status, attempts, last_error, scheduled_at, sent_at
FROM app.email_outbox WHERE status IN ('failed', 'canceled') ORDER BY updated_at DESC LIMIT 20;
SELECT reason, count(*) FROM app.email_suppression GROUP BY 1;
```

Manual retry of a fixed transient failure (operator action; keep idempotency
key intact):

```sql
UPDATE app.email_outbox
SET status = 'pending', scheduled_at = now(), locked_by = NULL,
    locked_at = NULL, lease_expires_at = NULL, updated_at = now()
WHERE id = '<outbox-uuid>' AND status = 'failed';
```

To remove a manual/suppression hold only after confirming it is safe:
`DELETE FROM app.email_suppression WHERE email = '<normalized-address>';`
(Do not remove bounce/complaint rows without reviewing deliverability.)
Kill switch: set `EMAIL_LIVE_SEND=false` (worker falls back to capture) or
`EMAIL_PROVIDER=test`/`noop` and restart the worker; pending rows stay queued.

## Test coverage and local commands

Go tests cover magic-link and account-notice template escaping, unsubscribe
token sign/verify + cross-language vector, unsubscribe handler confirm/POST/error
paths, Resend/Svix signature verification and bounce/complaint suppression,
outbox header-injection rejection, and Postgres outbox dedupe/unsubscribe/
suppression integration when `TEST_DATABASE_URL` is set.

Python tests cover config fail-closed behavior, capture mailbox files, Resend
HTTP request/idempotency headers, staging recipient guard, retryable/permanent
status mapping, header injection, rate limits, digest rendering/safe HTML and
unsubscribe token vector, digest builder preferences/suppression/3–5 pick cap,
worker suppression/retry/bootstrap behavior, metrics, and audit logs without
tokens or recipients.

```bash
cd go && go test ./...
cd python && uv sync --frozen && uv run ruff check . && uv run pytest -q
```

Staging-only smoke (host action, not run from this repo checkout): apply
migration `0008_email_provider.sql` with the staging owner env via
`cd go && go run ./cmd/migrate`; deploy the worker image; seed a test user with
`EMAIL_TEST_RECIPIENT` and request a magic link / enqueue a digest; inspect the
captured JSON in `EMAIL_CAPTURE_DIR` (or test mailbox) and verify links,
unsubscribe, and metrics in Prometheus/Loki. No live staging/production
commands were executed as part of this issue.

## Known limits / follow-ups

- Resend idempotency keys expire after 24 hours, so retries beyond 24 hours rely
  on operator replay; the outbox row itself is never duplicated.
- Local capture files are stored on the worker container filesystem unless
  `EMAIL_CAPTURE_DIR` is mounted; they contain email bodies/tokens and must be
  treated as test data and rotated/cleaned like logs.
- Resend webhook covers `email.bounced`/`email.complained`; `email.failed`
  delivery failures are visible through outbox errors but not suppression.
- Digest scheduling/daily-picks generation is implemented by the Daily Picks
  worker batch (#23, [`daily-picks.md`](daily-picks.md)); this issue provides
  the builder, idempotent enqueue, template, and unsubscribe.
