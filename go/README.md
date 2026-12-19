# Loker Go API

Foundation service for the Loker monorepo. This is the initial skeleton (health endpoint only); the application API will be built here.

```bash
go run ./cmd/api
go test ./...

# Apply app database migrations as the env owner role (DATABASE_URL from host env; see docs/database.md)
go run ./cmd/migrate
```

Environment: `PORT` (default `8080`), `DATABASE_URL` (Postgres query spans and `/readyz`), `GOLD_DATABASE_URL` (read-only `gold.public_job` access as `loker_gold_ro` / `loker_gold_ro_staging`; if unset, job endpoints return 503 while `/healthz` stays available), `AI_BASE_URL` (Python AI service for `/api/v1/status`), `OTEL_EXPORTER_OTLP_ENDPOINT`, `APP_ENV`, `APP_VERSION`, `OTEL_SDK_DISABLED`. Metrics are exposed on `/metrics`; see [`../docs/observability.md`](../docs/observability.md).

Public job endpoints (contract in [`docs/public-job-contract.md`](../docs/public-job-contract.md)):

- `GET /v1/jobs?limit=20` — active safe jobs from `gold.public_job`; `limit` 1..100 (default 20).
- `GET /v1/jobs/{slug}` — one safe job or 404.

Secrets are supplied by the host environment, never committed ([`.env.example`](../.env.example)).
