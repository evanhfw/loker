# Container images

All application images use a multi-stage build and run as a non-root user. The runtime images are distroless where the stack supports it; all images use explicit tags and multi-arch manifest digests.

| App | Dockerfile | Builder | Runtime | Exposed |
| --- | --- | --- | --- | --- |
| Go API | `go/Dockerfile` | `golang:1.27-bookworm@sha256:c86144…` | `gcr.io/distroless/static-debian12:nonroot@sha256:afa5c8…` | 8080 |
| Python AI | `python/Dockerfile` | `python:3.13-slim-trixie@sha256:608ead…` | `gcr.io/distroless/python3-debian13:nonroot@sha256:ea9e34…` (Python 3.13.5) | 8080 |
| Astro public web | `web/Dockerfile` | `oven/bun:1.4.2@sha256:9114c0…` | `gcr.io/distroless/nodejs24-debian13:nonroot@sha256:5fdb66…` | 4321 |
| SvelteKit app | `app/Dockerfile` | `oven/bun:1.4.2@sha256:9114c0…` | `gcr.io/distroless/nodejs24-debian13:nonroot@sha256:5fdb66…` | 3000 |

Full digests are pinned in each Dockerfile. Runtime images contain no shell or package manager, run as `nonroot` (UID/GID 65532), and have a read-only-friendly application layout. Images do not bake env secrets; provide runtime env from host-local `.env` files (mode 600) via Compose (see [`deployment.md`](deployment.md)).

## Build locally

```bash
docker build -f go/Dockerfile -t ghcr.io/evanhfw/loker-api:dev go
docker build -f python/Dockerfile -t ghcr.io/evanhfw/loker-ai:dev python
docker build -f web/Dockerfile -t ghcr.io/evanhfw/loker-web:dev web
docker build -f app/Dockerfile -t ghcr.io/evanhfw/loker-app:dev app
```

Each app has `.dockerignore` to keep `.env*`, `node_modules`, `.venv`, build output, dumps and logs out of the context.

## Runtime contracts

- **loker-api**: listens on `PORT` (default 8080); `GET /healthz`, `GET /readyz`, `GET /metrics`, `GET /api/v1/status`; `/app/loker-api -healthcheck` exits 0 only when `/healthz` returns 200.
- **loker-ai**: default command runs `uvicorn loker_ai.main:app --host 0.0.0.0 --port 8080`; worker uses the same image with `command: ["-m", "loker_ai.worker"]` and stays running until SIGTERM/SIGINT. API exposes `GET /healthz`, `GET /api/v1/ai/ping`, and `GET /metrics` on 8080; worker exposes `/healthz` and `/metrics` on `WORKER_METRICS_PORT` (default 9100).
- **loker-web**: Astro adapter-node standalone; reads `HOST` (0.0.0.0) and `PORT` (4321); serves `/`, `/healthz`, `/metrics`, `/api/status`.
- **loker-app**: SvelteKit adapter-node; reads `HOST` (0.0.0.0) and `PORT` (3000); serves `/`, `/login`, `/healthz`, `/metrics`.
- **Healthchecks**: distroless has no shell/curl, so Compose runs the binaries directly: Node `fetch(... /healthz)` for web/app, `/app/loker-api -healthcheck` for api, and Python `urllib.request.urlopen(... /healthz)` for ai. Worker has no HTTP healthcheck in Compose; Compose waits for running state and the deploy script checks zero restarts, while worker exposes `/metrics` and `/healthz` on 9100 when scraped.

## Notes

- Python runtime uses distroless Debian 13 Python 3.13 (`requires-python >=3.12`); Debian 12 distroless Python is 3.11 and is intentionally not used.
- Astro/SvelteKit build with Bun, but runtime uses official distroless Node.js 24 because adapter-node targets Node APIs. Switched from `nodejs24-debian12` to `nodejs24-debian13` because the pinned Debian 12 image carried unpatched OpenSSL CVEs in Trivy; Debian 13 scans clean.
- Runtime data directories (if needed later, e.g. Astro sessions) must be mounted/writable or replaced by app-managed storage; do not run containers as root.

## Local verification (2026-12-19)

Built with Docker 29.9.2 (BuildKit), all four images from their contexts with pinned digests:

```bash
docker build -f go/Dockerfile -t ghcr.io/evanhfw/loker-api:issue3 go
docker build -f python/Dockerfile -t ghcr.io/evanhfw/loker-ai:issue3 python
docker build -f web/Dockerfile -t ghcr.io/evanhfw/loker-web:issue3 web
docker build -f app/Dockerfile -t ghcr.io/evanhfw/loker-app:issue3 app
./deploy/smoke-test.sh web ghcr.io/evanhfw/loker-web:issue3
./deploy/smoke-test.sh app ghcr.io/evanhfw/loker-app:issue3
./deploy/smoke-test.sh api ghcr.io/evanhfw/loker-api:issue3
./deploy/smoke-test.sh ai ghcr.io/evanhfw/loker-ai:issue3
```

Results:

- All four images built; `app` build ran `bun run check` with 0 errors/warnings and `vite build` with adapter-node; `web` built Astro standalone `dist/server/entry.mjs`.
- All run as `nonroot:nonroot` (verified via `docker inspect .Config.User`).
- `web`: `GET /healthz` 200, `GET /` 200; Compose Node healthcheck command exits 0.
- `app`: `GET /healthz` 200, `GET /` 200, `GET /login` 200; Compose Node healthcheck command exits 0; `svelte-check` and build clean.
- `api`: `GET /healthz` 200; `/app/loker-api -healthcheck` exits 0; `go test ./...` passes.
- `ai`: `GET /healthz` 200; Python healthcheck command exits 0; worker (`-m loker_ai.worker`) logs startup, stays running, and stops cleanly on SIGTERM.
- Trivy (`CRITICAL,HIGH`, `--ignore-unfixed`) reports 0 vulnerabilities for all four images.
- Compose config validation and local Compose smoke (temporary fake `.env`, temporary `pg-shared-net` + dummy Postgres, no host deploy): both stacks came up healthy with restart count 0; loopback health checks returned 200 for web/app/api/ai; app container reached `pg-shared:5432`; staging had no worker and production worker stayed running and logged startup.
