# Loker Go API

Foundation service for the Loker monorepo. This is the initial skeleton (health endpoint only); the application API will be built here.

```bash
go run ./cmd/api
go test ./...

# Apply app database migrations as the env owner role (DATABASE_URL from host env; see docs/database.md)
go run ./cmd/migrate
```

Environment: `PORT` (default `8080`), `DATABASE_URL` for the app database, and `GOLD_DATABASE_URL` for read-only `gold.public_job` access (`loker_gold_ro` / `loker_gold_ro_staging` on ELT DB `loker`). If `GOLD_DATABASE_URL` is unset, job endpoints return 503 while `/healthz` stays available. Secrets are supplied by the host environment, never committed ([`.env.example`](../.env.example)).

Public job endpoints (contract in [`docs/public-job-contract.md`](../docs/public-job-contract.md)):

- `GET /v1/jobs?limit=20` — active safe jobs from `gold.public_job`; `limit` 1..100 (default 20).
- `GET /v1/jobs/{slug}` — one safe job or 404.
