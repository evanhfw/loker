# Loker Go API

Foundation service for the Loker monorepo. This is the initial skeleton (health endpoint only); the application API will be built here.

```bash
go run ./cmd/api
go test ./...

# Apply app database migrations as the env owner role (DATABASE_URL from host env; see docs/database.md)
go run ./cmd/migrate
```

Environment: `PORT` (default `8080`), `DATABASE_URL` for the app database. Secrets are supplied by the host environment, never committed ([`.env.example`](../.env.example)).
