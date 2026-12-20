# Loker architecture

## Scope

Loker is a public job-seeking app for Indonesia, started from the existing Loker job-data pipeline (40 sources, 358 queries, ~4,975 jobs in `gold.job_cluster`). The product adds a public job board, CV vault and profile facts, AI resume/cover-letter tailoring, and tracking of applications.

## Repositories and runtime

- **Source**: this public monorepo (`evanhfw/loker`), folders `web/`, `app/`, `go/`, `python/`, `elt/`; JS/TS package manager and runtime scripts use **Bun**.
- **CI/CD**: GitHub Actions builds OCI images to public GHCR; merge to `main` deploys staging automatically; production deploys by promoting a commit SHA after staging verification.
- **Runtime host**: **sumo-jkt** (`100.105.109.12`) runs application workloads (staging `/opt/loker-staging`, production `/opt/loker`; see [`deployment.md`](deployment.md)):
  - Astro public web (`web/`, SSR via adapter-node)
  - SvelteKit app (`app/`, adapter-node build)
  - Go API
  - Python AI API and worker
  - Shared PostgreSQL `pg-shared` on port `5433` (Docker network `pg-shared-net`), with separate databases and least-privilege roles for `loker` app data and `loker` ELT data; schema `loker_vectors` in each app DB stores 1024-dim job/profile embeddings for local matching queries (written by the z6 batch sync, never by request-time z6 calls; pgvector when available, array fallback otherwise — see [`embeddings.md`](embeddings.md))
  - Postgres-backed job queue in the app database
  - Prometheus, Grafana, Loki, Alloy (logs + OTLP traces), Tempo (traces)
- **z6** (`100.116.137.75`): ELT development + OpenVINO model serving only.
- **Cloudflare R2**: private `loker-cvs`/`loker-exports` (+ encrypted backup bucket) per environment; short-lived presigned PUT/GET URLs, lifecycle rules, and age-encrypted offsite Postgres dumps (`docs/object-storage.md`); no credentials in repo.

## Services

### Web — Astro + Svelte (`web/`)
Public site. Astro 7 (Astro pages, SSR/static per route) + Svelte 5 islands + Tailwind CSS v4, managed and run with Bun. Content-heavy public pages (landing, jobs list/detail, companies) stay server-rendered with minimal JS for SEO; landing-page animation is isolated to a dedicated Svelte/GSAP layer (respect `prefers-reduced-motion` and performance budgets). `@astrojs/node` standalone adapter is wired; `bun run build` produces `dist/server/entry.mjs` (verified local + container).

### App — SvelteKit (`app/`)
Authenticated workspace, app-first: SvelteKit 3 + Svelte 5 + Tailwind CSS v4, Bun, `@sveltejs/adapter-node`. Owns login/onboarding, Bank Profil chat, Resume Studio, Daily Picks, saved jobs/tracker (stage board, notes, reminders, timeline history), and settings. Nested layouts, auth guards, shared client state, form actions, and drawer/diff-card UI belong here rather than in Astro islands. Go API remains the system of record and auth/session owner. Built and verified with `bun run check && bun run build`; default adapter-node output is tested with Bun/Node in deployment work.

### Motion
See [`motion.md`](motion.md): expressive GSAP/ScrollTrigger on landing only; fast, purposeful 150–250ms micro-interactions in `app/`; `prefers-reduced-motion` mandatory.

### Shared UI (future)
`packages/ui` can hold Svelte 5 primitives and design tokens shared by `web/` and `app/` once both have real screens; avoid premature coupling before the first beta screens exist.

### Go API (`go/`)
System of record for app auth/session and CRUD. Owns Google OAuth callback, magic-link verification, rate limits, user/profile/preferences, job read API, CV metadata, saved jobs, application tracker (timeline events, idempotent stage updates, opt-in reminder scheduling), and writes approved facts to `resume_facts` (including approving/rejecting `app.fact_proposal` candidates). Exposes `/healthz`. Queue contract: [`cv-parsing.md`](cv-parsing.md).

### Python AI service + worker (`python/`)
One Python codebase, two processes:
- **API**: FastAPI endpoints called by Go for chat/plan/refine requests; validates inputs, returns proposals; never writes profile facts directly.
- **Worker**: consumes Postgres queue jobs for CV parsing, embeddings, AI tailoring, cover-letter generation, and drains `app.email_outbox` for transactional delivery (Resend or local capture/test mailbox) with retries/backoff, idempotency, suppression and bounce/complaint webhooks; see [`email.md`](email.md). Each tick also catches the once-daily WIB 08:00 Daily Picks batch (#23, [`daily-picks.md`](daily-picks.md)): it pages public jobs from Go `GET /v1/jobs`, blends keyword/preference and local vector scores, persists 5–8 explainable picks per active user in `app.daily_pick`, cleans expired rows after 7 days, and enqueues top 3–5 digest rows via the outbox. CV parsing extracts PDF/DOCX text by R2 object key, writes pending `app.fact_proposal` candidates for Go API approval, retries/dead-letters on failure, and deletes raw CVs per retention policy; see [`cv-parsing.md`](cv-parsing.md).

LangGraph orchestrates multi-step graph/interrupt workflows (Plan with AI, Bank Profile chat, resume tailoring); human approval happens through Go API + UI diff cards. No autonomous writes to a user’s profile. Bank Profile chat (`docs/bank-profile-chat.md`) stores scoped threads/messages and pending proposals in migration 0011; interrupt/resume is used for missing/placeholder facts, strict evidence/grounding guardrails reject unsupported or injected changes, and only Go approval writes `app.fact_bank_item`.

### ELT (`elt/`)
Python + dbt-postgres pipeline in the monorepo. Bronze → silver → gold jobs and dbt marts stay in the shared Postgres. Live z6 systemd timers and CLI run from `~/developer/personal/loker/elt`; unit files live in `elt/systemd/`. Environment files remain host-local and unchanged (`~/.config/loker-pipeline/env`, mode 600). The old private `loker-pipeline` repo is legacy/rollback-only and no runtime depends on it. The UI prototype lives at `prototype/web/` as a design reference only and is not served publicly.

## Shared Postgres (sumo-jkt `pg-shared`)

| Database | Owner role | Purpose |
| --- | --- | --- |
| `loker_app` | `loker_app_owner` | Loker app production (`app` schema, queue, AI outputs) |
| `loker_app_staging` | `loker_app_staging_owner` | Loker app staging |
| `loker` | `loker_etl` / `loker_web` | ELT bronze/silver/gold (`loker_gold_ro` has read-only `gold.public_job` only for public reads; see [`public-job-contract.md`](public-job-contract.md)) |
| `scoreboard` | `scoreboard` | Scoreboard production |
| `scoreboard_staging` | `scoreboard_staging` | Scoreboard staging |

All app workloads use `pg-shared:5432` inside the `pg-shared-net` Docker network. Backups run daily on sumo-jkt (`pg-shared-backup.timer`). Roles, grants, migrations, and backup/restore commands are documented in [`database.md`](database.md).

## Security model

- Secrets only in host `.env` files (`600`) / GitHub secrets; `.env.example` has placeholders only. TIA Algolia keys (`TIA_ALGOLIA_APP_ID`, `TIA_ALGOLIA_API_KEY`) are host-side ELT env only; browser-facing Algolia keys would be separate search-only keys, never the admin/private key.
- Public repo must never contain real credentials, tokens, private keys, DB dumps or user data. Pre-commit screens staged changes and CI scans full history with gitleaks; rotation/revocation/history steps are in [`runbooks/secrets.md`](runbooks/secrets.md) (GitHub secret scanning/push protection/Dependabot enabled separately via `scripts/github_security.sh`).
- Least-privilege Postgres roles per service where practical; no superuser app login.
- AI proposals require explicit user approval; no auto-write to facts; prompt-injection/PII guardrails in AI service.
- Auth: Google OAuth + email magic link; session cookies HttpOnly/Secure/SameSite. Transactional email provider decision, outbox, unsubscribe tokens, staging capture mode and domain setup: [`email.md`](email.md).
- R2 objects private; short-lived signed URLs; upload size/type validation.
- All user-facing endpoints rate-limited; PII redaction in logs/traces; XSS escaping/CSP, prompt-injection boundaries/verifiers, upload validation, LLM quotas/spend cap/kill switch, and account-deletion cascades are documented with a threat model and staging checklist in [`security.md`](security.md); report vulnerabilities privately via [`../SECURITY.md`](../SECURITY.md).

## Observability

All apps export OpenTelemetry traces (OTLP/HTTP) to Alloy at `100.105.109.12:4318` (`:4317` gRPC also available). Alloy forwards traces to Tempo (`127.0.0.1:3320` UI/API, loopback ports `4327`/`4328` for OTLP). Grafana has Tempo datasource `tempo`, Prometheus datasource `prometheus`, Loki `loki`, and Loker Postgres datasource `loker`.

Each service emits Prometheus metrics on `/metrics` with `service=loker-*` and `env=staging|production` labels, and structured JSON logs correlated by `trace_id`/`span_id`. Traces propagate W3C `traceparent` from web → Go API → Python AI. Instrumentation, dashboard/alerts provisioning (`observability/`), and local disable instructions are documented in [`observability.md`](observability.md). Tempo endpoint verified with a smoke span on 2026-12-19.
