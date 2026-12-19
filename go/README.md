# Loker Go API

Foundation service for the Loker monorepo. This is the initial skeleton (health endpoint only); the application API will be built here.

```bash
go run ./cmd/api
go test ./...

# Apply app database migrations as the env owner role (DATABASE_URL from host env; see docs/database.md)
go run ./cmd/migrate
```

Environment: `PORT` (default `8080`), `DATABASE_URL` (Postgres query spans and `/readyz`), `AI_BASE_URL` (Python AI service for `/api/v1/status`), `OTEL_EXPORTER_OTLP_ENDPOINT`, `APP_ENV`, `APP_VERSION`, `OTEL_SDK_DISABLED`. Metrics are exposed on `/metrics`; see [`../docs/observability.md`](../docs/observability.md). Secrets are supplied by the host environment, never committed ([`.env.example`](../.env.example)).
