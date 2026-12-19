# Loker Go API

Foundation service for the Loker monorepo. This is the initial skeleton (health endpoint only); the application API will be built here.

```bash
go run ./cmd/api
go test ./...
```

Environment: `PORT` (default `8080`). Secrets are supplied by the host environment, never committed ([`.env.example`](../.env.example)).
