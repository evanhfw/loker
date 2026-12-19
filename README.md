# Loker

Public monorepo for **Loker** — a job-seeking app for Indonesia: job discovery, CV/profile bank, AI tailoring, cover letters, and application preparation.

## Stack layout

| Folder | Stack | Role |
| --- | --- | --- |
| [`web/`](web/) | Astro 7 · Svelte 5 islands · Tailwind CSS v4 · Bun | Public site: landing, jobs, detail, companies, SEO |
| [`app/`](app/) | SvelteKit 3 · Svelte 5 · Tailwind CSS v4 · Bun | Authenticated workspace: onboarding, Resume Studio, Bank Profil, Daily Picks, tracker |
| [`go/`](go/) | Go 1.27 | HTTP API, auth/session, CRUD, `resume_facts` writes |
| [`python/`](python/) | Python 3.12+ · FastAPI · LangGraph | AI API + background worker (one codebase, two processes) |
| [`elt/`](elt/) | Python · dbt-postgres · Postgres | Job ETL/ELT pipeline: bronze → silver → gold |
| [`prototype/web/`](prototype/web/) | Vite · React (legacy) | Earlier UI prototype kept as a design reference until ported to `web/` |
| [`docs/`](docs/) | Markdown | Architecture and decisions |

The application folders are initial skeletons; work is tracked in GitHub Issues. The ELT pipeline is the existing working pipeline copied into the monorepo.

### Why two frontends?

- **Astro (`web/`)** is content-first: landing animation, job SEO pages, minimal JS, zero-JS fallbacks.
- **SvelteKit (`app/`)** is app-first: nested layouts, auth guards, shared state, forms, chat/diff UI, polling, and dashboard ergonomics.
- Both use Svelte 5 + Tailwind v4 + Bun and share the Go API; shared UI/design tokens can move into `packages/ui` later.

## Architecture decisions

- **One public monorepo**: `web`, `app`, `go`, `python`, `elt`; GitHub Actions builds and pushes containers to GHCR; staging deploys automatically, production promotes by SHA.
- **Shared Postgres on sumo-jkt** (`pg-shared`): separate databases/roles per app and environment.
- **All app runtime on sumo-jkt**: Astro public web + SvelteKit app + Go API + Python AI API/worker, Postgres queue (no Redis/RabbitMQ/Kafka for the app queue).
- **Frontend split**: `web/` Astro for content/SEO + animated landing; `app/` SvelteKit for authenticated workspace. Both Svelte 5 + Tailwind v4 + Bun.
- **z6** runs ELT development and OpenVINO model serving only.
- **Auth**: Google OAuth + magic link via email.
- **Object storage**: Cloudflare R2 for CVs and generated files.
- **AI workflows**: LangGraph for Plan with AI, Bank Profile chat, tailoring and cover letters; Python AI API and worker share one codebase.
- **Observability**: Grafana + Prometheus + Loki + Alloy + Tempo on sumo-jkt; apps emit OTLP traces to Alloy, Prometheus metrics on `/metrics`, and trace-correlated JSON logs. See [`docs/observability.md`](docs/observability.md).

## Local quick start

Container builds use the Dockerfiles documented in [`docs/containers.md`](docs/containers.md) (multi-stage, distroless runtime).

```bash
# Astro + Svelte (Bun 1.4+)
cd web && bun install && bun run dev

# SvelteKit app (Bun 1.4+)
cd app && bun install && bun run dev

# Go API
cd go && go run ./cmd/api

# Python AI service
cd python && uv sync && uv run uvicorn loker_ai.main:app --reload

# ELT pipeline (historical README)
cd elt && cat README.md
```

## Secrets

**Never commit credentials.** Real values live only in host-local `.env` files (`chmod 600`) and GitHub Actions secrets. [`.env.example`](.env.example) lists variable names with placeholders only. The ELT Tech in Asia Algolia client key is read from environment variables (`TIA_ALGOLIA_APP_ID`, `TIA_ALGOLIA_API_KEY`) rather than hardcoded.

## License

Private portfolio project; no license is granted for reuse.
