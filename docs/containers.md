# Container images

All application images use a multi-stage build and run as a non-root user. The runtime images are distroless where the stack supports it; all images use explicit tags and multi-arch manifest digests.

| App | Dockerfile | Builder | Runtime | Exposed |
| --- | --- | --- | --- | --- |
| Go API | `go/Dockerfile` | `golang:1.27-bookworm@sha256:c86144…` | `gcr.io/distroless/static-debian12:nonroot@sha256:afa5c8…` | 8080 |
| Python AI | `python/Dockerfile` | `python:3.13-slim-trixie@sha256:608ead…` | `gcr.io/distroless/python3-debian13:nonroot@sha256:ea9e34…` (Python 3.13.5) | 8080 |
| Astro public web | `web/Dockerfile` | `oven/bun:1.4.2@sha256:9114c0…` | `gcr.io/distroless/nodejs24-debian12:nonroot@sha256:14d42e…` | 4321 |
| SvelteKit app | `app/Dockerfile` | `oven/bun:1.4.2@sha256:9114c0…` | `gcr.io/distroless/nodejs24-debian12:nonroot@sha256:14d42e…` | 3000 |

Full digests are pinned in each Dockerfile. Runtime images contain no shell or package manager, run as `nonroot` (UID/GID 65532), and have a read-only-friendly application layout. Images do not bake env secrets; provide runtime env from host-local `.env` files (mode 600) via Compose.

## Build locally

```bash
docker build -f go/Dockerfile -t ghcr.io/evanhfw/loker-api:dev go
docker build -f python/Dockerfile -t ghcr.io/evanhfw/loker-ai:dev python
docker build -f web/Dockerfile -t ghcr.io/evanhfw/loker-web:dev web
docker build -f app/Dockerfile -t ghcr.io/evanhfw/loker-app:dev app
```

Each app has `.dockerignore` to keep `.env*`, `node_modules`, `.venv`, build output, dumps and logs out of the context.

## Runtime contracts

- **loker-api**: listens on `PORT` (default 8080); `GET /healthz`.
- **loker-ai**: default command runs `uvicorn loker_ai.main:app --host 0.0.0.0 --port 8080`; worker uses the same image with `command: ["-m", "loker_ai.worker"]`. API exposes `GET /healthz` and `/metrics` on 8080; worker exposes `/healthz` and `/metrics` on `WORKER_METRICS_PORT` (default 9100).
- **loker-web**: Astro adapter-node standalone; reads `HOST` (0.0.0.0) and `PORT` (4321); serves `/`.
- **loker-app**: SvelteKit adapter-node; reads `HOST` (0.0.0.0) and `PORT` (3000); serves `/` and placeholder `/login`.

## Notes

- Python runtime uses distroless Debian 13 Python 3.13 (`requires-python >=3.12`); Debian 12 distroless Python is 3.11 and is intentionally not used.
- Astro/SvelteKit build with Bun, but runtime uses official distroless Node.js 24 because adapter-node targets Node APIs; test `build/index.js` and `dist/server/entry.mjs` under Node in staging.
- Docker healthcheck is deferred to Compose/issue #3 because distroless images have no shell/curl; use HTTP checks from the orchestrator or a sidecar.
- Runtime data directories (if needed later, e.g. Astro sessions) must be mounted/writable or replaced by app-managed storage; do not run containers as root.
