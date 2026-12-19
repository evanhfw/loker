# Environment inventory

Names only — **zero secret values in this file or anywhere in the repo**. Real values live only in host-local env files with mode `600` (and GitHub Actions secrets where applicable); placeholders are in [`.env.example`](../.env.example). Related issues: [#2](https://github.com/evanhfw/loker/issues/2) databases/roles, [#3](https://github.com/evanhfw/loker/issues/3) compose/deploy, [#4](https://github.com/evanhfw/loker/issues/4) observability, [#5](https://github.com/evanhfw/loker/issues/5) secret hygiene, [#24](https://github.com/evanhfw/loker/issues/24) email provider, [#25](https://github.com/evanhfw/loker/issues/25) guardrails/kill-switch, [#26](https://github.com/evanhfw/loker/issues/26) R2/offsite backups. Procedures live in [`runbooks/secrets.md`](runbooks/secrets.md).

## Repositories and assumed exposure

Old public/private exposure is assumed until rotation and a fresh scan prove otherwise. Never place values in issues, chat, PRs, logs, or docs — variable names only.

| Repo | Visibility | Secret names (no values) | Where values live | Status / required action |
| --- | --- | --- | --- | --- |
| `evanhfw/loker` (this monorepo) | Public | Runtime names in `.env.example`; Actions names `GITHUB_TOKEN` (built-in), `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`; host-only `CF_DNS_API_TOKEN`, Cloudflare Tunnel credentials, `GRAFANA_ENV` | Host-local `.env` files (mode `600`) on sumo-jkt/z6; GitHub Actions secrets | Public files must scan clean with gitleaks/CI; rotate any exposed value; keep `TIA_ALGOLIA_*` host-side ELT only |
| `evanhfw/homelab-docker` | Private | frigate-ha / WAHA / RTSP / LLM stack: `WAHA_API_KEY`, `WAHA_DASHBOARD_PASSWORD`, `WAHA_WEBHOOK_HMAC_KEY` (if configured), `RTSP_USER`, `RTSP_PASSWORD`, `RTSP_URL`, `FRIGATE_RTSP_PASSWORD`, `FRIGATE_MQTT_PASSWORD`, `LLM_API_KEY` / stack-local `FRIGATE_LLM_API_KEY` (verify exact names in the private repo) | Private repo host-local env for frigate-ha (mode `600`; exact host path verified on the host) | Commit `57f5964` removed hardcoded frigate-ha values, but old values remain in git history: rotate every exposed WAHA/RTSP/LLM key, then scrub/archive history before considering public access |
| `evanhfw/loker-pipeline` | Private (legacy/rollback-only) | Old ELT names incl. `LOKER_PG_DSN`, `LOKER_PG_PASSWORD`, `LOKER_WEB_PASSWORD`, `LOKER_VECTORS_DSN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TIA_ALGOLIA_APP_ID`, `TIA_ALGOLIA_API_KEY` | Legacy private repo history | Keep **private** until history audit/scrub is complete; no live runtime depends on it (runtime is `elt/` in this monorepo) |

## Where values live on hosts

| Label | Path / location | Mode | Used by |
| --- | --- | --- | --- |
| `STAGING_ENV` | `/opt/loker-staging/.env` on sumo-jkt | `600` | staging Compose (`loker-staging`) |
| `PROD_ENV` | `/opt/loker/.env` on sumo-jkt | `600` | production Compose (`loker-prod`) |
| `STAGING_OWNER_ENV` | `/home/ubuntu/loker-staging.env` on sumo-jkt | `600` | `go/cmd/migrate` for staging (owner role) |
| `PROD_OWNER_ENV` | `/home/ubuntu/loker-prod.env` on sumo-jkt | `600` | `go/cmd/migrate` for production (owner role) |
| `BACKUP_ENV` | `/home/ubuntu/loker-backup.env` on sumo-jkt | `600` | encrypted offsite backup timer/CLI (`loker-r2-backup.service`) |
| `GRAFANA_ENV` | Grafana datasource/compose env under `/home/ubuntu/docker/monitoring/grafana/` on sumo-jkt (verify exact file on host) | `600` where host-managed | ELT `loker` datasource only |
| `Z6_ELT_ENV` | `/home/evan/.config/loker-pipeline/env` on z6 | `600` | ELT/dbt CLI (`LOKER_ENV_FILE` override) and systemd user units via `EnvironmentFile=%h/.config/loker-pipeline/env` |
| `CADDY_DNS_ENV` | Host systemd environment for Caddy on sumo-jkt (`CF_DNS_API_TOKEN` only; not the app `.env`) | host-managed | Caddy DNS-01 for `loker.evanhfw.my.id` / staging |
| `CLOUDFLARED_CONFIG` | Cloudflare Tunnel host config/credentials on sumo-jkt | `600` where supported | Public ingress tunnel (`cloudflared`) |
| `HOMELAB_ENV` | frigate-ha/WAHA host-local env in the private `homelab-docker` deployment (exact path verified on host; never copied here) | `600` | frigate-ha, WAHA, camera RTSP, homelab LLM |
| `GITHUB_ACTIONS` | GitHub repo Settings → Secrets and variables → Actions | n/a | CI/release workflows |

Rotation owner for all rows below is **Evan (`@evanhfw`)** (repo owner/host admin), with the relevant third-party console or Postgres superuser on sumo-jkt. Never print values in terminal history, chat, issues, or logs. Verify host env files without printing values: `python3 scripts/check_host_env.py --host sumo-jkt` / `--host z6` (or `--file <path> --require <NAME>`, including the homelab/frigate-ha env).

## Runtime and shared variables

| Variable | Owning service/process | Purpose | Host location | Secret? | Rotation / notes |
| --- | --- | --- | --- | --- | --- |
| `APP_ENV` | All app Compose services | `staging` / `production` label for logs/traces | `STAGING_ENV` / `PROD_ENV` | No | Update only with deploy; coordinate #4 labels |
| `PORT` | Go API (`loker-api`) | HTTP listen port (default `8080`) | `STAGING_ENV` / `PROD_ENV` | No | Keep aligned with compose port mapping |
| `AI_PORT` | Python AI (reserved) | Declared AI port; current Dockerfile CMD uses `8080` | `STAGING_ENV` / `PROD_ENV` if set | No | Keep aligned when AI port wiring lands |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | All app services | Alloy OTLP endpoint (`http://100.105.109.12:4318` placeholder in `.env.example`) | `STAGING_ENV` / `PROD_ENV` | No | disabled cleanly in dev/CI with `OTEL_SDK_DISABLED=true`; see #4 |
| `OTEL_SERVICE_NAME` | Each app service | Distinguishable service label (`loker-web`, `loker-app`, `loker-api`, `loker-ai`, `loker-worker`) | `STAGING_ENV` / `PROD_ENV` (override per Compose service) | No | Set per service so #4 Loki/Prometheus labels are distinct |
| `NODE_ENV`, `HOST`, `BODY_SIZE_LIMIT` | `loker-web`, `loker-app` | Runtime mode/host; app upload proxy body limit (`4M`, baked into app Dockerfile and compose default) | image defaults / compose | No | No secret; keep above 2 MB CV limit |
| `CF_DNS_API_TOKEN` | Host Caddy systemd on sumo-jkt | Cloudflare DNS-01 token for Caddy certs | `CADDY_DNS_ENV` | **Yes** | Rotate scoped Cloudflare API token; update Caddy unit env; restart Caddy; never give Caddy the app `.env` |

## Auth and sessions

| Variable | Owning service/process | Purpose | Host location | Secret? | Rotation / notes |
| --- | --- | --- | --- | --- | --- |
| `GOOGLE_CLIENT_ID` | Go API (auth, #14) | Google OAuth client ID | `STAGING_ENV` / `PROD_ENV` | Treat as confidential | Google Cloud console; separate staging/prod clients preferred |
| `GOOGLE_CLIENT_SECRET` | Go API (auth, #14) | Google OAuth client secret | `STAGING_ENV` / `PROD_ENV` | **Yes** | Rotate in Google Cloud console; update env; restart `api` |
| `GOOGLE_REDIRECT_URI` | Go API (auth, #14) | OAuth callback URL registered with Google | `STAGING_ENV` / `PROD_ENV` | No | Defaults to `PUBLIC_API_ORIGIN/v1/auth/google/callback`; must match Google console |
| `GOOGLE_AUTH_URL`, `GOOGLE_TOKEN_URL`, `GOOGLE_JWKS_URL`, `GOOGLE_ISSUER` | Go API (auth, #14) | Optional OIDC endpoint/issuer overrides | `STAGING_ENV` / `PROD_ENV` if overriding | No | Defaults to Google production endpoints; tests use local fakes |
| `MAGIC_LINK_SECRET` | Go API (auth, #14) | HMAC key hashing magic-link tokens | `STAGING_ENV` / `PROD_ENV` | **Yes** | Generate random 32-byte value; rotate in host env; restart `api`; invalidates outstanding links |
| `SESSION_SECRET` | Go API | HMAC key hashing sessions, signing CSRF/state cookies | `STAGING_ENV` / `PROD_ENV` | **Yes** | Generate random 32-byte value; rotate in host env; restart `api`/`app`; logs out sessions |
| `AUTH_BASE_URL` | Go API + `app` | Public app/auth base URL and default return URI | `STAGING_ENV` / `PROD_ENV` | No | Set per staging/prod route from #3 |
| `AUTH_ALLOWED_REDIRECT_URIS` | Go API (auth, #14) | Comma-separated allowed post-auth frontend return URLs | `STAGING_ENV` / `PROD_ENV` | No | `AUTH_BASE_URL` is always included; unlisted redirects fail closed with 400 |
| `AUTH_ALLOWED_ORIGINS` | Go API (auth, #14) | Extra comma-separated CORS/CSRF browser origins | `STAGING_ENV` / `PROD_ENV` if needed | No | `PUBLIC_APP_ORIGIN`, `PUBLIC_WEB_ORIGIN`, `AUTH_BASE_URL` added automatically |
| `AUTH_TRUST_PROXY` | Go API (auth, #14) | Trust first `X-Forwarded-For` for per-IP rate limits | `STAGING_ENV` / `PROD_ENV` | No | `true` only behind trusted Caddy/Cloudflare; default `false` uses socket peer |
| `SESSION_COOKIE_DOMAIN` | Go API + `app` | Parent cookie domain shared with app SSR | `STAGING_ENV` / `PROD_ENV` | No | e.g. `.loker.example.com`; set per environment |
| `SESSION_COOKIE_SECURE` | Go API (auth, #14) | Override Secure cookie flag | `STAGING_ENV` / `PROD_ENV` if overriding | No | Defaults `true` in staging/production, `false` in development; leave unset normally |
| `EMAIL_PROVIDER` | Python worker email sender (#24) | Provider selector: `test` (local capture mailbox), `noop` (discard), `resend` | `STAGING_ENV` / `PROD_ENV` | No | Unset/`test`/`noop` or unknown fails closed to capture/no-send; `resend` also requires `EMAIL_LIVE_SEND=true`; see [`email.md`](email.md) |
| `EMAIL_LIVE_SEND` | Python worker email sender (#24) | Explicit live-send feature flag; false/unset falls back to capture mode | `STAGING_ENV` / `PROD_ENV` | No | Keep false until domain auth + test mailbox verified; kill switch |
| `EMAIL_FROM` | Go API enqueue / Python worker sender (#24) | Sender address on verified sending subdomain | `STAGING_ENV` / `PROD_ENV` | No | Domain setup SPF/DKIM/DMARC per [`email.md`](email.md) |
| `EMAIL_PROVIDER_API_KEY` | Python worker email sender (#24) | Resend API key | `STAGING_ENV` / `PROD_ENV` | **Yes** | Rotate in Resend dashboard; update worker env (mode `600`); restart worker; never log/commit |
| `EMAIL_API_BASE_URL` | Python worker email sender (#24) | Optional Resend API base override (default `https://api.resend.com`) | `STAGING_ENV` / `PROD_ENV` if overriding | No | Tests use mock transport; keep default in deployment |
| `EMAIL_TEST_RECIPIENT` | Python worker email sender (#24) | Staging/test mailbox allowlist; outside production only this normalized address may be sent to | `STAGING_ENV` (required for live staging sends) / dev | No | Seed with a test mailbox; re-check before staging live sends; never real user addresses |
| `EMAIL_CAPTURE_DIR` | Python worker email sender (#24) | Local capture directory for `test`/fail-closed mode (mode `600` JSON files) | Worker host/container | No | Default `/tmp/loker-email-capture`; contains test email bodies/tokens, clean/rotate |
| `EMAIL_RATE_LIMIT_PER_MINUTE` | Python worker email sender (#24) | In-process send rate limit per minute (default `60`) | `STAGING_ENV` / `PROD_ENV` | No | Shortcut: per-process; move to shared counters before multiple workers |
| `EMAIL_MAX_PER_TICK` | Python worker email sender (#24) | Max outbox rows per worker tick (default `10`) | `STAGING_ENV` / `PROD_ENV` | No | Keep bounded relative to poll interval |
| `EMAIL_RETRY_BASE_SECONDS` / `EMAIL_RETRY_MAX_SECONDS` | Python worker email sender (#24) | Retry backoff base/cap (`30`/`3600`) | `STAGING_ENV` / `PROD_ENV` | No | Tune for provider outage/backlog policy |
| `EMAIL_UNSUBSCRIBE_SECRET` | Go API + Python worker (#24) | HMAC key signing/verifying digest unsubscribe tokens | `STAGING_ENV` / `PROD_ENV` | **Yes** | Generate random 32-byte value; must match Go API + worker; rotate invalidates outstanding unsubscribe links |
| `EMAIL_UNSUBSCRIBE_TTL_DAYS` | Python worker digest builder (#24) | Unsubscribe token lifetime in days (default `90`) | `STAGING_ENV` / `PROD_ENV` | No | Keep bounded; expired links require app preferences |
| `EMAIL_WEBHOOK_SECRET` | Go API email webhook (#24) | Resend/Svix webhook signing secret (`whsec_...`) | `STAGING_ENV` / `PROD_ENV` | **Yes** | Create in Resend webhook settings; update env (mode `600`); restart `api`; webhook fails closed if unset |
| `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` | GitHub Actions release workflow | Tailscale OAuth client (`tag:ci` runner join) | `GITHUB_ACTIONS` | Treat ID confidential / **Yes** secret | Rotate in Tailscale admin console; update Actions secrets; revoke old client |
| `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS` | GitHub Actions release workflow | SSH key/host keys for sumo-jkt deploy user | `GITHUB_ACTIONS` | **Yes** / host fingerprint | Rotate keypair on sumo-jkt `authorized_keys`; update Actions secrets; remove old key |
| `GITHUB_TOKEN` | GitHub Actions (built-in per run) | Ephemeral job token with `contents: read`, packages only when needed | GitHub-managed | Ephemeral | Not user-rotatable; review workflow `permissions` and keep least privilege; revoke any exposed PAT separately |

## Databases (Postgres `pg-shared` on sumo-jkt)

| Role / credential | Environment / database | Connection limit | Rotation / notes |
| --- | --- | ---: | --- |
| `loker_app_owner` / `loker_app_staging_owner` | prod `loker_app` / staging `loker_app_staging` | 2 | Owner role; set/rotate with interactive `psql \password` on sumo-jkt; used only by one-off `go/cmd/migrate` (`STAGING_OWNER_ENV` / `PROD_OWNER_ENV`); never app runtime |
| `loker_api` / `loker_api_staging` | prod / staging app DB | 20 / 10 | Go API runtime (`DATABASE_URL`); rotate `\password`, update runtime env, restart `api` |
| `loker_ai` / `loker_ai_staging` | prod / staging app DB | 15 / 8 | Python AI API/worker queue (`QUEUE_DATABASE_URL`); rotate `\password`, update env, restart `ai` + `worker` |
| `loker_web_ro` / `loker_web_ro_staging` | prod / staging app DB | 5 / 3 | Read-only web/analytics; rotate if exposed, update env, restart readers |
| `loker_gold_ro` / `loker_gold_ro_staging` | prod / staging `loker` ELT DB | 10 / 5 | Read-only `gold.public_job` (`GOLD_DATABASE_URL`); rotate `\password`, update env, restart `api` |
| `loker_embed_sync` / `loker_embed_sync_staging` | prod / staging app DB `loker_vectors` | 2 / 2 | z6 batch sync (`LOKER_VECTORS_DSN`); rotate `\password`, update `Z6_ELT_ENV`, rerun `loker-pipeline embed`; never public internet |
| `loker_etl` | ELT DB `loker` (owner) | existing | z6 ELT/dbt (`LOKER_PG_PASSWORD` / `LOKER_PG_DSN`); rotate `\password`, update `Z6_ELT_ENV` + Grafana env, rerun next ELT |
| `loker_web` | ELT DB `loker` legacy | existing | Pre-existing legacy dashboard role (`LOKER_WEB_PASSWORD`); rotate if still used; audit removal with #2/#6 before dropping |

## Go API core limits (#15)

Optional tunables for the in-memory core limiter/quota defaults (`go/internal/core/limits.go`); secrets are not involved.

| Variable | Default | Purpose |
| --- | --- | --- |
| `CORE_RATE_WINDOW_SECONDS` | `3600` | Fixed rate-limit window for CV uploads/parse, close reports, Bank Profile chat, and chat/tailor hooks |
| `CV_UPLOAD_LIMIT` | `10` | CV uploads/metadata registrations per user per window |
| `CV_PARSE_LIMIT` | `10` | CV parse actions per user per window/day (Go upload gate + Python quota) |
| `CV_ACTIVE_QUOTA` | `20` | Maximum active (non-deleted) CV metadata rows per user |
| `TAILOR_LIMIT` | `20` | Tailoring actions per user per window/day (Go + Python AI quota) |
| `COVER_LETTER_LIMIT` | `20` | Cover letter generation/regeneration actions per user per window/day (Go + Python AI quota) |
| `CHAT_LIMIT` | `60` | Chat actions per user per window/day (Go + Python AI quota) |
| `REPORT_LIMIT` | `20` | Close reports per user per window |
| `BANK_PROFILE_CHAT_LIMIT` | `30` | Bank Profile chat messages per user per window (`BANK_PROFILE_CHAT_LIMIT` host env; Go core limiter) |

Security guardrails (#25) variables are non-secret config (host env mode `600`);
`LLM_KILL_SWITCH=true` (or `LLM_DISABLED=true`) blocks all LLM calls, positive
`LLM_SPEND_CAP_USD` is the global daily cap (unset/`0` disables enforcement, so
set it in staging/production), and `CV_DELETE_RAW_AFTER_PARSE` defaults to
`true` (delete raw CV immediately after parse; keeping raw files requires an
approved retention exception). Abuse events are logged with safe
`guardrail`/`outcome` labels and `loker_abuse_events_total` metrics only — never
emails, tokens, CV text, prompts, or object keys. See [`security.md`](security.md).

| Variable | Owning service/process | Purpose | Host location | Secret? | Rotation / notes |
| --- | --- | --- | --- | --- | --- |
| `DATABASE_URL` | Go API runtime; owner override for `go/cmd/migrate` | App DB connection DSN (`loker_api` / `loker_api_staging` runtime; owner role for migrations) | Runtime: `STAGING_ENV` / `PROD_ENV`. Migration owner override: `STAGING_OWNER_ENV` / `PROD_OWNER_ENV` | **Yes** | Rotate role password with interactive `psql` `\password` on sumo-jkt; update both applicable files; restart `api` / rerun migration |
| `QUEUE_DATABASE_URL` | Python AI API and `worker` | Same app DB connection (`loker_ai` / `loker_ai_staging`) for queue and AI outputs | `STAGING_ENV` / `PROD_ENV` | **Yes** | Rotate `loker_ai` / `loker_ai_staging` password with `\password`; update env; restart `ai` + `worker` |
| `GOLD_DATABASE_URL` | Go API | ELT `gold.public_job` read-only DSN (`loker_gold_ro` / `loker_gold_ro_staging`) | `STAGING_ENV` / `PROD_ENV` | **Yes** | Rotate `loker_gold_ro*` via `\password`; update env; restart `api` |
| `QUEUE_TABLE` | Python worker | Postgres queue table (default `app.queue_job`) | `STAGING_ENV` / `PROD_ENV` | No | Keep `app.queue_job`; validated identifier |
| `CV_PARSER_VERSION` | Go API + Python worker | Deterministic CV parser version stored with proposals (`rules-v1` default) and queued CV parse job payloads; bump to reparse | `STAGING_ENV` / `PROD_ENV` | No | Change only with parser migration; re-upload/reparse CVs as needed |
| `CV_DELETE_RAW_AFTER_PARSE` | Python worker | Delete raw R2 CV object after successful parse (`true` default; configurable retention) | `STAGING_ENV` / `PROD_ENV` | No | Set `false` only with approved retention exception; R2 object key is cleared when deleted |
| `WORKER_LEASE_SECONDS` | Python worker | Claimed job lease before restart recovery (`300` default) | `STAGING_ENV` / `PROD_ENV` | No | Keep above max parse time |
| `WORKER_RETRY_BASE_SECONDS` / `WORKER_RETRY_MAX_SECONDS` | Python worker | Exponential retry backoff base/cap (`30`/`3600` default) | `STAGING_ENV` / `PROD_ENV` | No | Tune only for queue backlog/outage policy |
| `WORKER_MAX_JOBS_PER_TICK` | Python worker | Jobs drained per poll tick (`10` default) | `STAGING_ENV` / `PROD_ENV` | No | Keep bounded to avoid starving heartbeat/metrics |
| `WORKER_ALERT_WEBHOOK_URL` | Python worker | Optional dead-letter webhook; sends safe metadata only (no payload/PII) | `STAGING_ENV` / `PROD_ENV` | **Yes** | Treat URL as secret; rotate at webhook provider/update env/restart `worker`; blank to disable |
| `GO_API_URL` | Web SSR, Python AI/worker | Go API base URL; worker calls public `GET /v1/jobs` for Daily Picks candidates. Compose sets the internal API origin for worker; host env values are for local dev | `STAGING_ENV` / `PROD_ENV` | No | Internal HTTP origin only; no secret; keep aligned with API service names |
| `LOKER_PG_HOST` | ELT/dbt on z6 | Postgres host for ELT/dbt (`127.0.0.1` default in profile) | `Z6_ELT_ENV` | No | Keep tunnel/host topology per [`database.md`](database.md) |
| `LOKER_PG_PORT` | ELT/dbt on z6 | Postgres port | `Z6_ELT_ENV` | No | Match host tunnel/Postgres port |
| `LOKER_PG_USER` | ELT/dbt on z6 | ELT DB role (`loker_etl`) | `Z6_ELT_ENV` | No | Least-privilege ELT role |
| `LOKER_PG_PASSWORD` | ELT/dbt on z6; Grafana `loker` datasource | ELT DB password | `Z6_ELT_ENV`; Grafana env under `GRAFANA_ENV` | **Yes** | Rotate `loker_etl` password via `\password`; update z6 env and Grafana env; restart ELT/Grafana datasource |
| `LOKER_PG_DB` | ELT/dbt on z6 | ELT database (`loker` default) | `Z6_ELT_ENV` | No | `loker` ELT DB on pg-shared |
| `LOKER_PG_DSN` | ELT CLI (`loker_pipeline/db.py`) | Full ELT DB connection DSN | `Z6_ELT_ENV` | **Yes** | Same rotation as `LOKER_PG_PASSWORD`; keep in sync with `LOKER_PG_*` |
| `LOKER_VECTORS_DSN` | ELT embedding sync (`loker_pipeline/embeddings.py`) on z6 | App DB connection for `loker_vectors` schema (`loker_embed_sync` / `loker_embed_sync_staging`) over Tailscale/SSH only | `Z6_ELT_ENV` | **Yes** | Rotate `loker_embed_sync*` password via `\password` on sumo-jkt; update z6 env; rerun `loker-pipeline embed`; never public internet |
| `LOKER_WEB_PASSWORD` | Existing ELT/Grafana legacy dashboard role | Password for pre-existing `loker_web` role (see `elt/README.md`) | `Z6_ELT_ENV`; Grafana env under `GRAFANA_ENV` | **Yes** | Rotate `loker_web` via `\password` if still used; audit removal with #2/#6 before dropping |
| `LOKER_SWEEP_LINKEDIN_BUDGET` | ELT sweeper on z6 | Daily LinkedIn sweep cap (default `0` disables; atomic ledger `ops.sweep_budget`) | `Z6_ELT_ENV` | No | Tune via #11 |
| `LOKER_SWEEP_JOBSTREET_BUDGET` | ELT sweeper on z6 | Daily JobStreet sweep cap (default `0` disables; atomic ledger `ops.sweep_budget`) | `Z6_ELT_ENV` | No | Tune via #11 |
| `LOKER_ELT_METRICS_PATH` | ELT nightly on z6 | Optional Prometheus textfile path for freshness metrics | `Z6_ELT_ENV` | No | Optional; tune via #11 |
| `LOKER_REPORT_HASH_SALT` | Go API + ELT | Optional salt for opaque close-report reporter hashes | `STAGING_ENV`/`PROD_ENV`/`Z6_ELT_ENV` | Treat as confidential | Must match API+ELT; default domain separator otherwise |
| `ELT_DATABASE_URL` | Go API | Postgres DSN to ELT database `loker` (narrow close-report/tombstone gold grants) | `STAGING_ENV`/`PROD_ENV` | **Yes** | Rotate with `loker_api`/`loker_api_staging` password |
| `LOKER_ENV_FILE` | ELT CLI (optional) | Override env file path | shell/systemd environment on z6 | No | Defaults to `Z6_ELT_ENV`; systemd units also set `EnvironmentFile=%h/.config/loker-pipeline/env` |
| `LOKER_DATA_DIR`, `LOKER_STATE_DIR` | ELT CLI | Host-local raw/state directories | z6 shell/env (host paths) | No | Host-local state; not secrets |
| `LOKER_MOCK` | ELT tests/dev | Offline/mock mode flag | dev/CI only | No | Never enable in staging/prod |
| `SSL_CERT_FILE` | ELT/uv on z6 | System CA bundle path (NixOS/host) | `Z6_ELT_ENV` or systemd environment | No | Host-specific path; no secret |

## AI and model serving

| Variable | Owning service/process | Purpose | Host location | Secret? | Rotation / notes |
| --- | --- | --- | --- | --- | --- |
| `OVMS_ENDPOINT` | ELT embedding sync on z6 (default `http://127.0.0.1:18000`); Python AI/worker env reserved | z6 OVMS embeddings endpoint; batch job runs on z6 against local OVMS, never called per sumo request | `Z6_ELT_ENV` (ELT); `STAGING_ENV` / `PROD_ENV` (reserved) | No | Keep bound to `127.0.0.1:18000` on z6 and never expose publicly; no OVMS API key is configured today — if one is added, treat it as a secret and rotate it here; see [`embeddings.md`](embeddings.md) |
| `OVMS_MODEL` | ELT embedding sync on z6 | OVMS model id (default `OpenVINO/Qwen3-Embedding-0.6B-int8-ov`) | `Z6_ELT_ENV` | No | Must match served model; changing it re-embeds all rows |
| `OVMS_MODEL_VERSION` | ELT embedding sync on z6 | Version stored with vectors (default `v1`) | `Z6_ELT_ENV` | No | Bump to force a controlled full re-embed on model changes |
| `LLM_API_KEY` | Python AI API/worker; homelab/frigate-ha stack has its own provider key | OpenAI-compatible LLM provider API key for Bank Profile chat (#21), Resume Studio (#20), and cover letter generation (#22); unset falls back to the cover letter fact-only template; homelab/frigate-ha has its own key | `STAGING_ENV` / `PROD_ENV`; `HOMELAB_ENV` for homelab/frigate-ha | **Yes** | Rotate at LLM provider; update env; restart `ai` + `worker` (or homelab frigate-ha service); revoke old key. Use separate provider keys per stack/env when practical. Missing key/model fails closed for chat with `ai_not_configured` (no calls/writes). Guardrails (#25): `LLM_KILL_SWITCH` (`false`; `true` blocks all LLM calls), `LLM_SPEND_CAP_USD` (global daily cap; set positive in staging/prod), `CHAT_LIMIT`/`TAILOR_LIMIT`/`COVER_LETTER_LIMIT`/`CV_PARSE_LIMIT` per-user quotas; see [`security.md`](security.md), [`cover-letter.md`](cover-letter.md), and [`runbooks/incidents.md`](runbooks/incidents.md) |
| `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_RETRY_BACKOFF_SECONDS`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_INPUT_COST_PER_MILLION_USD`, `LLM_OUTPUT_COST_PER_MILLION_USD`, `LLM_SPEND_CAP_USD` | Python AI API/worker (#21 Bank Profile chat, #20 Resume Studio, #22 cover letters) | Provider selection (`openai_compatible`, or `mock` for tests/local only), base URL/model (default `gpt-4o-mini` for cover letters), timeout/retry/backoff/token bounds, cost rates per million tokens (Resume Studio also accepts `LLM_INPUT_COST_PER_1M_USD`/`LLM_OUTPUT_COST_PER_1M_USD` aliases; cover letters accept `LLM_INPUT_COST_PER_MILLION`/`LLM_OUTPUT_COST_PER_MILLION` aliases), and daily LLM spend cap (`0` disables cap enforcement; `loker_llm_spend_cap_usd` gauge and 80% alert remain) | `STAGING_ENV` / `PROD_ENV` (host `.env` mode `600`) | No (except key above) | Set `LLM_MODEL` + `LLM_API_KEY` together for live AI; never use `mock` in staging/production; update cost rates to match provider pricing; changing model/provider requires restart and verification, never commit values. See [`bank-profile-chat.md`](bank-profile-chat.md), [`resume-studio.md`](resume-studio.md), and [`cover-letter.md`](cover-letter.md) |
| `LLM_INPUT_COST_PER_1M_USD` / `LLM_OUTPUT_COST_PER_1M_USD`, `LLM_INPUT_COST_PER_MILLION` / `LLM_OUTPUT_COST_PER_MILLION` | Python AI API/worker (#20/#22) | Resume Studio and cover letter cost-rate aliases (fallbacks when `LLM_*_COST_PER_MILLION_USD` is unset; default `0`) | `STAGING_ENV` / `PROD_ENV` if overriding | No | Keep aligned with provider pricing so spend cap accounting reflects cost |
| `BANK_PROFILE_MAX_MESSAGE_CHARS`, `BANK_PROFILE_MAX_HISTORY_MESSAGES`, `BANK_PROFILE_MAX_CONTEXT_FACTS`, `BANK_PROFILE_MAX_PROPOSALS`, `BANK_PROFILE_MAX_INTERRUPTS`, `BANK_PROFILE_HISTORY_LIMIT` | Python AI API (#21) | Bank Profile chat input/context/proposal/interrupt bounds and history list limit (defaults 4000 / 20 / 100 / 5 / 3 / 50) | `STAGING_ENV` / `PROD_ENV` | No | Tune only within product limits; placeholders always require explicit user input; see [`bank-profile-chat.md`](bank-profile-chat.md) |
| `RESUME_MAX_REPAIR_ATTEMPTS`, `RESUME_PDF_ENGINE` | Python AI API/worker | Resume repair cap (1) and PDF engine `auto|weasyprint|typst` | `STAGING_ENV` / `PROD_ENV` | No | Use `typst` on distroless if WeasyPrint native libs unavailable |
| `RESUME_TENANT_TEMPLATES` | Python AI API | Optional non-secret JSON overrides for multi-tenant template tokens/labels | `STAGING_ENV` / `PROD_ENV` if overridden | No | Palette/label metadata only, never secrets |
| `AI_TAILOR_TIMEOUT_SECONDS` | Go API | Timeout for Go → Python resume plan/draft/verify/render calls (60s default) | `STAGING_ENV` / `PROD_ENV` | No | Keep above Python LLM timeout + retries |
| `TAILOR_DAILY_LIMIT`, `TAILOR_DAILY_WINDOW_SECONDS` | Go API | Per-user rolling tailoring quota (5 plans / 86400s default) | `STAGING_ENV` / `PROD_ENV` | No | Update only with product policy |
| `TAILOR_GLOBAL_DAILY_CAP` | Go API | Optional process-local global daily cap hook (0 disables) | `STAGING_ENV` / `PROD_ENV` | No | Replace with shared cap/kill-switch before multi-replica scaling |
| `API_BASE_URL` | SvelteKit `app` server | Server-side Go API base URL for Resume Studio proxy; falls back to `GO_API_URL`, then `PUBLIC_API_ORIGIN`, then `http://127.0.0.1:8080` | `STAGING_ENV` / `PROD_ENV` | No | Use internal service URL in Compose; keep browser calls same-origin `/api` proxy |

## Object storage (Cloudflare R2, #26)

Account/project owner: **Evan (`@evanhfw`)** (Cloudflare account admin). Full
bucket, lifecycle, recovery, and rotation documentation:
[`object-storage.md`](object-storage.md). Runtime and backup tokens are scoped
separately per environment; staging and production use separate buckets.

| Variable | Owning service/process | Purpose | Host location | Secret? | Rotation / notes |
| --- | --- | --- | --- | --- | --- |
| `R2_STORAGE_MODE` | Go API + Python worker/AI + backups (#26) | Feature flag: `live` (R2), `test` (in-memory no-op, host default), `disabled` (fail closed) | `STAGING_ENV` / `PROD_ENV` / `BACKUP_ENV` | No | `live` in staging/production; compile/CI default `test`; restart services after change |
| `R2_ACCOUNT_ID` | Go API + Python worker/AI + backups (#26) | Cloudflare account identifier | `STAGING_ENV` / `PROD_ENV` / `BACKUP_ENV` | Treat as confidential | Cloudflare dashboard; separate tokens per environment; endpoint may be derived from it |
| `R2_ENDPOINT` | Go API + Python worker/AI + backups (#26) | R2 S3 endpoint | `STAGING_ENV` / `PROD_ENV` / `BACKUP_ENV` | Treat as confidential (contains account ID) | Keep private; update if account changes |
| `R2_ACCESS_KEY_ID` | Go API + Python worker/AI + maintenance (#26) | Runtime R2 token access key scoped to env CV/exports buckets | `STAGING_ENV` / `PROD_ENV` | **Yes** | Rotate scoped token in Cloudflare dashboard; update env; restart `api`/`ai`/`worker`; revoke old token |
| `R2_SECRET_ACCESS_KEY` | Go API + Python worker/AI + maintenance (#26) | Runtime R2 token secret | `STAGING_ENV` / `PROD_ENV` | **Yes** | Same rotation as access key; never grant backup bucket access |
| `R2_BUCKET_CVS` | Go API + Python worker/AI (#26) | Private CV bucket (`loker-cvs` prod; `loker-cvs-staging` staging) | `STAGING_ENV` / `PROD_ENV` | No | Separate per-env private buckets; no public access |
| `R2_BUCKET_EXPORTS` | Go API/Python + maintenance (#26) | Private exports bucket (`loker-exports` prod; `loker-exports-staging` staging) | `STAGING_ENV` / `PROD_ENV` | No | Short-lived signed URLs only; lifecycle expiry |
| `R2_SIGNED_URL_TTL_SECONDS` | Go API + Python (#26) | Presigned PUT/GET TTL, clamped 30..900 (default 300) | `STAGING_ENV` / `PROD_ENV` | No | Keep short; restart services after change |
| `R2_CORS_ORIGINS` | R2 admin (#26) | Comma-separated app origins allowed by bucket CORS | `STAGING_ENV` / `PROD_ENV` | No | Default `PUBLIC_APP_ORIGIN`; apply via `r2_admin` and verify |
| `R2_CV_RETENTION_DAYS` | Lifecycle/admin (#26) | R2 safety-net expiry for raw `cvs/` objects (default 30; `CV_DELETE_RAW_AFTER_PARSE` deletes right after parse) | `STAGING_ENV` / `PROD_ENV` | No | Apply via `r2_admin`; changes require verify |
| `R2_EXPORT_RETENTION_DAYS` | Lifecycle/maintenance (#26) | Expiry for generated `exports/` objects (default 7) | `STAGING_ENV` / `PROD_ENV` | No | Apply via `r2_admin`; cleanup job also enforces |
| `R2_BUCKET_BACKUPS` | Offsite backup CLI/timer (#26) | Private backup bucket (`loker-backups` prod; `loker-backups-staging` staging) | `BACKUP_ENV` (ownership: staging/prod env) | No | Separate per-env buckets; private only |
| `R2_BACKUP_ENABLED` | Offsite backup CLI/timer (#26) | Feature flag; unset/`false` makes backup a successful no-op | `BACKUP_ENV` | No | Set `true` only on host with age key + backup token |
| `R2_BACKUP_ACCESS_KEY_ID` | Offsite backup CLI/timer (#26) | Scoped token access key for backup bucket only | `BACKUP_ENV` | **Yes** | Rotate scoped token at Cloudflare; update env; run backup verify; revoke old token |
| `R2_BACKUP_SECRET_ACCESS_KEY` | Offsite backup CLI/timer (#26) | Scoped backup token secret | `BACKUP_ENV` | **Yes** | Same rotation as access key; never reuse runtime token |
| `R2_BACKUP_PREFIX` | Offsite backup CLI/timer (#26) | Key prefix under backup bucket (default `pg-shared`) | `BACKUP_ENV` | No | Used in key `backups/<prefix>/<env>/<db>/<timestamp>.dump.age` |
| `R2_BACKUP_ENCRYPTION_RECIPIENT` | Offsite backup CLI (#26) | age public key used to encrypt dumps before upload | `BACKUP_ENV` | No (public key) | Generate with `age-keygen`; keep identity file offline too; rotate by generating new pair and fresh backup |
| `R2_BACKUP_IDENTITY_FILE` | Offsite restore CLI (#26) | Host-local age identity path used to decrypt offsite dumps | `BACKUP_ENV` / host filesystem | **Yes** (file contents) | Mode `600`; back up offline outside sumo-jkt; rotate/replace if compromised; never commit/print |
| `R2_BACKUP_RETENTION_DAYS` | Offsite backup CLI + lifecycle (#26) | Backup retention (default 30 days, local dumps 14 days) | `BACKUP_ENV` | No | Pruned by CLI and `expire-backups` lifecycle rule; budget ~30 daily encrypted sets |
| `R2_BACKUP_MAX_DUMP_MB` | Offsite backup CLI (#26) | Per-dump safety cap before encryption/upload (default 256) | `BACKUP_ENV` | No | Keep above expected custom-format dump size; alerts on failure |
| `BACKUP_DATABASES` | Offsite backup CLI (#26) | Comma-separated databases to dump (default `loker_app,loker_app_staging,loker`) | `BACKUP_ENV` | No | Include both app DBs (and ELT if in scope) |
| `BACKUP_PG_HOST` / `BACKUP_PG_PORT` / `BACKUP_PG_USER` | Offsite backup CLI (#26) | Local pg-shared connection target (defaults `127.0.0.1` / `5433` / `postgres`) | `BACKUP_ENV` | No | Use host `.pgpass`/peer auth; never put passwords in argv/logs |

## ELT alerts, Tech in Asia, homelab WAHA/RTSP

| Variable | Owning service/process | Purpose | Host location | Secret? | Rotation / notes |
| --- | --- | --- | --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | ELT `loker_pipeline/alerts.py` on z6 | Exception alerts to Telegram | `Z6_ELT_ENV` | **Yes** | Revoke via BotFather, create new token, update env; no token in logs/issues |
| `TELEGRAM_CHAT_ID` | ELT `loker_pipeline/alerts.py` on z6 | Alert destination chat | `Z6_ELT_ENV` | Treat as confidential | Update if chat changes; never post in public issues |
| `TIA_ALGOLIA_APP_ID` | ELT Tech in Asia adapter on z6 | Tech in Asia Algolia app identifier | `Z6_ELT_ENV` | No (keep host-local) | Envified per #5; read only from host env by `loker_pipeline/adapters.py`; not hardcoded in repo |
| `TIA_ALGOLIA_API_KEY` | ELT Tech in Asia adapter on z6 | Tech in Asia Algolia client (private/server) API key | `Z6_ELT_ENV` | **Yes** | Rotate at Tech in Asia/Algolia; update env; verify next ELT run; never ship to web/app or commit; #5 |
| `WAHA_API_KEY` | Homelab/frigate-ha WAHA integration | WAHA API key | `HOMELAB_ENV` on homelab host | **Yes** | Rotate in WAHA; update `.env` mode `600`; restart frigate-ha/WAHA; old value invalidated; histories scrubbed |
| `WAHA_DASHBOARD_PASSWORD` | Homelab/frigate-ha WAHA | WAHA dashboard login | `HOMELAB_ENV` | **Yes** | Change in WAHA/dashboard; update `.env`; restart; never commit |
| `WAHA_WEBHOOK_HMAC_KEY` | Homelab/frigate-ha WAHA webhooks (if configured) | Webhook signing key | `HOMELAB_ENV` | **Yes** | Rotate with WAHA/consumer together; verify webhook signature; confirm exact name in private repo |
| `RTSP_USER`, `RTSP_PASSWORD`, `RTSP_URL` | frigate-ha camera streams | RTSP camera credentials/URL | `HOMELAB_ENV` | **Yes** | Create/rotate camera RTSP user+password on cameras/NVR; update `.env`; restart frigate-ha; verify streams; old creds rejected |
| `FRIGATE_RTSP_PASSWORD`, `FRIGATE_MQTT_PASSWORD` | frigate-ha | Frigate RTSP/MQTT credentials | `HOMELAB_ENV` | **Yes** | Rotate at broker/camera; update `.env`; restart frigate-ha; verify detection |
| `FRIGATE_LLM_API_KEY` / stack-local `LLM_API_KEY` | frigate-ha | LLM provider key used by frigate-ha (exact variable name per private repo) | `HOMELAB_ENV` | **Yes** | Revoke/create separate key at LLM provider; update `.env`; restart frigate-ha; never reuse Loker app keys |

### Tech in Asia Algolia public vs private key

`TIA_ALGOLIA_APP_ID` / `TIA_ALGOLIA_API_KEY` are supplied only through z6 host env (`Z6_ELT_ENV`, mode `600`, loaded by systemd `EnvironmentFile`) and read by `elt/loker_pipeline/adapters.py`; there is no hardcoded fallback. `TIA_ALGOLIA_API_KEY` is a server-side/client API key and must never appear in `web/`, `app/`, browser bundles, logs, or public history.

Algolia distinguishes **search-only public keys** (safe for browser use only when scoped to specific indices/ACLs, no add/delete/admin rights) from **admin/private API keys** (server-side only, full write/admin capability). If a browser-facing job search ever needs Algolia, provision a separate host-provided search-only key restricted to public indices and never reuse `TIA_ALGOLIA_API_KEY` or any admin key; document the new variable name/scope here and in `.env.example` with a placeholder only.

## GitHub Actions secrets

CI currently uses the built-in `GITHUB_TOKEN` with job-scoped permissions (`contents: read`, `packages` only where needed). Release uses `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS` (see [`deployment.md`](deployment.md)). Store values only in GitHub Settings → Secrets and variables → Actions, rotate through the GitHub UI or `gh secret set "<NAME>" -R evanhfw/loker` (prompted/stdin; never pass a value as a command argument), and never copy them into `.env` or docs.

Public-repo security settings (secret scanning, push protection, Dependabot alerts/security updates) are enabled/verified with `scripts/github_security.sh --apply` / `--check` (dry-run default); see [`runbooks/secrets.md`](runbooks/secrets.md). `GITHUB_TOKEN` is ephemeral; revoke any personal access token (PAT) or fine-grained token found in old history/logs immediately.

## Rotation procedure (all secrets)

1. Identify the variable, owning service, host path, and repo from the tables above; never paste the old value into chat/issues.
2. Create the replacement at the provider console or, for Postgres roles, interactively on sumo-jkt as superuser with `\password <role>`. Rotate **before** history cleanup; assume old values are compromised.
3. Edit only the host-local mode `600` env file (or Grafana/Caddy host env) with a text editor; do not use shell arguments or `echo` into logs. Keep file mode `600`. On z6, systemd units load `EnvironmentFile=%h/.config/loker-pipeline/env`.
4. Restart the owning Compose services (`docker compose -p loker-staging restart "<service>"` / `-p loker-prod`, or the z6 timer/unit as applicable), then run health/ELT checks.
5. Revoke the old credential at the provider or confirm old DB password fails. Revoke unused tokens rather than leaving them dormant.
6. Verify env file mode/names without values (`python3 scripts/check_host_env.py --host ...`), run the secret scan (`gitleaks git --redact --verbose --no-banner --exit-code 1 --config .gitleaks.toml .` and `python3 scripts/secret_scan.py --tracked`), and follow [`runbooks/secrets.md`](runbooks/secrets.md) / [`runbooks/incidents.md`](runbooks/incidents.md).
