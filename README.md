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
| [`prototype/web/`](prototype/web/) | Vite · React (legacy) | Earlier UI prototype kept as a design reference only; not deployed or served |
| [`docs/`](docs/) | Markdown | Architecture and decisions |

The application folders are initial skeletons; work is tracked in GitHub Issues. The live ELT pipeline runs from `elt/` in this monorepo; the older private `loker-pipeline` repo is legacy/rollback-only.

### Why two frontends?

- **Astro (`web/`)** is content-first: landing animation, job SEO pages, minimal JS, zero-JS fallbacks.
- **SvelteKit (`app/`)** is app-first: nested layouts, auth guards, shared state, forms, chat/diff UI, polling, and dashboard ergonomics.
- Both use Svelte 5 + Tailwind v4 + Bun and share the Go API; shared UI/design tokens can move into `packages/ui` later.

## Architecture decisions

- **One public monorepo**: `web`, `app`, `go`, `python`, `elt`; GitHub Actions builds and pushes containers to GHCR; staging deploys automatically, production promotes by SHA ([deployment docs](docs/deployment.md)).
- **Shared Postgres on sumo-jkt** (`pg-shared`): separate databases/roles per app and environment.
- **All app runtime on sumo-jkt**: Astro public web + SvelteKit app + Go API + Python AI API/worker, Postgres queue (no Redis/RabbitMQ/Kafka for the app queue).
- **Frontend split**: `web/` Astro for content/SEO + animated landing; `app/` SvelteKit for authenticated workspace. Both Svelte 5 + Tailwind v4 + Bun.
- **z6** runs ELT development and OpenVINO model serving only.
- **Auth**: Google OAuth + magic link via email.
- **Object storage**: private Cloudflare R2 buckets for CVs, generated files, and age-encrypted offsite Postgres backups; short-lived presigned URLs and lifecycle rules ([`docs/object-storage.md`](docs/object-storage.md)).
- **AI workflows**: LangGraph for Plan with AI, Bank Profile chat, tailoring and cover letters; Python AI API and worker share one codebase. Bank Profile chat diff cards, interrupts/guardrails and approval flow are documented in [`docs/bank-profile-chat.md`](docs/bank-profile-chat.md).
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

# ELT pipeline
cd elt && uv sync && cat README.md
```

## Checks and CI

CI runs in [`.github/workflows/ci.yml`](.github/workflows/ci.yml) on pull requests and pushes to `main`, with path-aware jobs for `web/`, `app/`, `go/`, `python/`, `elt/`, and QA (`qa/`). It pins Bun 1.4.2, Node 24, Go 1.27, Python 3.12, and uv 0.12.16, caches Bun/uv/Go dependencies, scans full history for secrets with gitleaks (`.gitleaks.toml`) on every run, verifies a synthetic fake-secret commit is blocked, and runs CodeQL for JS/TS, Go, and Python. Dependabot covers Bun (`web/`, `app/`, `qa/e2e/`), uv (`python/`, `elt/`), Go (`go/`), and GitHub Actions.

Local equivalents:

```bash
# web (Astro)
(cd web && bun install --frozen-lockfile && bunx astro check && bun test && bun run build && bun run check:budget)

# app (SvelteKit adapter-node)
(cd app && bun install --frozen-lockfile && bun run check && bun test && bun run build)

# go
(cd go && test -z "$(gofmt -l .)" && go vet ./... && go test ./... && go build ./...)
# with ephemeral Postgres integration DB lifecycle:
qa/scripts/test-db.sh

# python AI service
(cd python && uv sync --frozen && uv run ruff check . && uv run python -m compileall -q src)
(cd python && uv run python -c "from loker_ai.main import app; import loker_ai.worker")
(cd python && uv run pytest -q)
(cd python && uv run python -m loker_ai.evals)  # AI evals; non-zero on critical regression

# elt pipeline (offline/mock mode)
(cd elt && uv sync --frozen && uv run ruff check . && uv run python -m compileall -q loker_pipeline)
(cd elt && LOKER_MOCK=1 uv run pytest -q)   # offline; no DB/network

# elt dbt (ephemeral/local Postgres only; CI seeds tests/fixtures/dbt_seed.sql)
(cd elt && uv run dbt parse --project-dir dbt --profiles-dir dbt)
(cd elt && uv run dbt build --project-dir dbt --profiles-dir dbt)

# QA e2e + accessibility (deterministic mock stack; see docs/qa.md)
(cd qa/e2e && bun install --frozen-lockfile && bun run test:e2e)

# QA load/perf smoke (local synthetic stack) and Lighthouse budgets
qa/scripts/load-smoke-local.sh
# Lighthouse: see docs/qa.md for commands + qa/scripts/lighthouse-budget.mjs

# secret scan (pre-commit hook: scripts/pre-commit via .githooks or pre-commit)
./scripts/install-hooks.sh
python3 scripts/secret_scan.py --tracked
python3 -m unittest discover -s scripts/tests -v
gitleaks git --redact --verbose --no-banner --exit-code 1 --config .gitleaks.toml .
```

Required status checks on `main` (configure in GitHub branch protection/rulesets): `web (Astro check + build)`, `app (SvelteKit check + build)`, `go (gofmt, vet, test, build)`, `python (Ruff + compile + pytest)`, `elt (Ruff + compile + pytest)`, `elt-dbt (dbt parse + build)`, `qa (AI evals + verifier gates)`, `qa (Playwright e2e + accessibility)`, `secret-scan (gitleaks)`, `codeql (javascript-typescript)`, `codeql (go)`, and `codeql (python)`. Scheduled `.github/workflows/staging-qa.yml` publishes the offline eval report and runs staging smoke/load/Lighthouse/Playwright only against staging variables; see [`docs/qa.md`](docs/qa.md).

## Secrets

**Never commit credentials.** Real values live only in host-local `.env` files (`chmod 600`) and GitHub Actions secrets. [`.env.example`](.env.example) lists variable names with placeholders only, and [`docs/env-inventory.md`](docs/env-inventory.md) inventories names per host/repo without values. Rotation, emergency revocation, history cleanup, and GitHub secret scanning/push protection/Dependabot steps are in [`docs/runbooks/secrets.md`](docs/runbooks/secrets.md). The ELT Tech in Asia Algolia client key (`TIA_ALGOLIA_APP_ID`, `TIA_ALGOLIA_API_KEY`) is supplied host-side only and read from environment variables rather than hardcoded; keep it distinct from any browser-facing search-only key.

## License

Private portfolio project; no license is granted for reuse.
