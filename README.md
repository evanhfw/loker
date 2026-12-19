# Loker

Public monorepo for **Loker** — a job-seeking app for Indonesia: job discovery, CV/profile bank, AI tailoring, cover letters, and application preparation.

## Stack layout

| Folder | Stack | Role |
| --- | --- | --- |
| [`next/`](next/) | Next.js 16 · React 19 · Tailwind CSS v4 · TypeScript · Bun | Public web app (App Router) |
| [`go/`](go/) | Go 1.27 | HTTP API, auth/session, CRUD, `resume_facts` writes |
| [`python/`](python/) | Python 3.12+ · FastAPI · LangGraph | AI API + background worker (one codebase, two processes) |
| [`elt/`](elt/) | Python · dbt-postgres · Postgres | Job ETL/ELT pipeline: bronze → silver → gold |
| [`prototype/web/`](prototype/web/) | Vite · React (legacy) | Earlier UI prototype kept as a design reference until ported to `next/` |
| [`docs/`](docs/) | Markdown | Architecture and decisions |

The three application folders are initial skeletons; work is tracked in GitHub Issues. The ELT pipeline is the existing working pipeline copied into the monorepo.

## Architecture decisions

- **One public monorepo**: `next`, `go`, `python`, `elt`; GitHub Actions builds and pushes containers to GHCR; staging deploys automatically, production promotes by SHA.
- **Shared Postgres on sumo-jkt** (`pg-shared`): separate databases/roles per app and environment.
- **All app runtime on sumo-jkt**: Next web, Go API, Python AI API + worker, Postgres queue (no Redis/RabbitMQ/Kafka for the app queue).
- **z6** runs ELT development and OpenVINO model serving only.
- **Auth**: Google OAuth + magic link via email.
- **Object storage**: Cloudflare R2 for CVs and generated files.
- **AI workflows**: LangGraph for Plan with AI, Bank Profile chat, tailoring and cover letters; Python AI API and worker share one codebase.
- **Observability**: Grafana + Prometheus + Loki + Alloy + Tempo on sumo-jkt; apps emit OTLP traces to Alloy.

## Local quick start

```bash
# Next.js (Bun 1.4+)
cd next && bun install && bun run dev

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
