# Deploy, promote, and rollback

Applies to the Loker services on **sumo-jkt** (`web/` Astro, `app/` SvelteKit, `go/` API, `python/` AI API + worker). Compose deployment and the release workflow are tracked in [#3](https://github.com/evanhfw/loker/issues/3); this runbook uses the names agreed there. Update it when #3 lands if a name changes.

## Runtime names and constraints

| Item | Staging | Production |
| --- | --- | --- |
| Host directory | `/opt/loker-staging` | `/opt/loker` |
| Compose project | `loker-staging` | `loker-prod` |
| Runtime env file (mode `600`) | `/opt/loker-staging/.env` | `/opt/loker/.env` |
| App database | `loker_app_staging` | `loker_app` |
| Owner migration env (mode `600`) | `/home/ubuntu/loker-staging.env` | `/home/ubuntu/loker-prod.env` |
| API role | `loker_api_staging` | `loker_api` |
| AI/worker role | `loker_ai_staging` | `loker_ai` |
| Read-only role | `loker_web_ro_staging` | `loker_web_ro` |
| Public web service | `web` (Astro, port `4321`) | `web` (Astro, port `4321`) |
| App service | `app` (SvelteKit, port `3000`) | `app` (SvelteKit, port `3000`) |
| Go API service | `api` (port `8080`) | `api` (port `8080`) |
| Python AI service | `ai` (port `8080`) | `ai` (port `8080`) |
| Queue worker | `worker` (same image as `ai`, command `-m loker_ai.worker`) | `worker` |
| Optional migration job | `migrate` | `migrate` |

- Images are `ghcr.io/evanhfw/loker-web`, `ghcr.io/evanhfw/loker-app`, `ghcr.io/evanhfw/loker-api`, `ghcr.io/evanhfw/loker-ai`, tagged with the full commit SHA. Pinned base images and distroless runtime notes are in [`../containers.md`](../containers.md).
- All services attach to external Docker network `pg-shared-net`; Postgres is `pg-shared:5432` inside that network and `127.0.0.1:5433` on the host.
- Publish app ports to loopback/tailnet only. Keep the public route behind the chosen Caddy/Cloudflare/Tailscale entry point from #3; never bind an app port to `0.0.0.0`.
- **Known constraints:** sumo-jkt has 7.5 GiB RAM shared by monitoring, Scoreboard, and all Loker services, so keep memory limits and avoid restarting the whole stack at once. `pg-shared` is a single shared Postgres host used by Loker app, staging, ELT, and Scoreboard; see [#2](https://github.com/evanhfw/loker/issues/2). z6 is for ELT and OVMS only ([#6](https://github.com/evanhfw/loker/issues/6), [#12](https://github.com/evanhfw/loker/issues/12)).
- Never put credentials in shell arguments, git, logs, or issues. Runtime secrets live only in the host `.env` files (mode `600`); see [`../env-inventory.md`](../env-inventory.md).
- Related issues: [#3](https://github.com/evanhfw/loker/issues/3) deployment, [#4](https://github.com/evanhfw/loker/issues/4) observability, [#5](https://github.com/evanhfw/loker/issues/5) secret hygiene, [#25](https://github.com/evanhfw/loker/issues/25) guardrails, [#30](https://github.com/evanhfw/loker/issues/30) roadmap.

## Build

CI checks each stack in `.github/workflows/ci.yml` (`web`, `app`, `go`, `python`, `elt`, `secret-scan`, CodeQL). The release workflow that builds and pushes SHA-tagged images is tracked in [#3](https://github.com/evanhfw/loker/issues/3); it is not in the repo yet.

Local image builds (from the repo root):

```bash
docker build -f go/Dockerfile -t ghcr.io/evanhfw/loker-api:dev go
docker build -f python/Dockerfile -t ghcr.io/evanhfw/loker-ai:dev python
docker build -f web/Dockerfile -t ghcr.io/evanhfw/loker-web:dev web
docker build -f app/Dockerfile -t ghcr.io/evanhfw/loker-app:dev app
```

Local app checks are listed in [`../../README.md`](../../README.md). Runtime images are distroless with no shell or curl, so health checks run from the host or orchestrator.

## Staging auto-deploy

A merge to `main` triggers the release workflow: build and push the four SHA-tagged images, then deploy staging in `/opt/loker-staging` with project `loker-staging`. The workflow file lands with [#3](https://github.com/evanhfw/loker/issues/3).

Record the target SHA and watch the workflow from a workstation:

```bash
git fetch origin main
SHA=$(git rev-parse origin/main)
echo "$SHA"

gh run list -R evanhfw/loker --workflow release.yml --branch main --limit 5
gh run watch -R evanhfw/loker "<run-id>" --exit-status
```

Apply staging migrations only after the host owner env is loaded. This is safe to run when no migration is pending and fails closed on a changed checksum; from a monorepo checkout on sumo-jkt:

```bash
cd "<repo-checkout>/go"
set -a; . /home/ubuntu/loker-staging.env; set +a
go run ./cmd/migrate
```

Verify staging on sumo-jkt:

```bash
ssh sumo-jkt
cd /opt/loker-staging
docker compose -p loker-staging ps

docker inspect --format '{{.Name}} status={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} restarts={{.RestartCount}}' \
  $(docker compose -p loker-staging ps -q)

# API and AI health (inside the container network this is /healthz; check published loopback ports from the host)
curl -fsS "http://$(docker compose -p loker-staging port api 8080)/healthz"
curl -fsS "http://$(docker compose -p loker-staging port ai 8080)/healthz"

# Astro web and SvelteKit app
curl -fsS -o /dev/null -w 'web %{http_code}\n' "http://$(docker compose -p loker-staging port web 4321)/"
curl -fsS -o /dev/null -w 'app %{http_code}\n' "http://$(docker compose -p loker-staging port app 3000)/"
curl -fsS -o /dev/null -w 'app-login %{http_code}\n' "http://$(docker compose -p loker-staging port app 3000)/login"

# Worker has no HTTP port: check state, restarts, and startup logs
docker inspect --format 'worker status={{.State.Status}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}' \
  "$(docker compose -p loker-staging ps -q worker)"
docker compose -p loker-staging logs --since 5m --tail=50 worker

# Startup logs for every service (do not paste user data or secrets into issues)
docker compose -p loker-staging logs --since 5m --tail=100 web app api ai worker

# Queue is readable through the staging read-only role (uses host .pgpass/psql prompt; never put the password in the command)
psql -h 127.0.0.1 -p 5433 -U loker_web_ro_staging -d loker_app_staging \
  -c "SELECT status, count(*) FROM app.queue_job GROUP BY status ORDER BY status;"
```

Also check the public staging route once #3 has configured it (replace the host placeholder):

```bash
curl -fsS -o /dev/null -w 'public-web %{http_code}\n' "https://<staging-web-host>/"
curl -fsS -o /dev/null -w 'public-app %{http_code}\n' "https://<staging-app-host>/"
```

Expected: all five services are `running`, `restarts=0`, no `OOMKilled=true`, web/app return `200`, API/AI `/healthz` return `200` with JSON `status: ok`, and worker logs show startup with no crash loop.

## Production promotion by SHA

Promote only a full 40-character SHA that has already passed staging health checks. Confirm the current production images first so the rollback SHA is known:

```bash
ssh sumo-jkt
cd /opt/loker
docker compose -p loker-prod ps
docker compose -p loker-prod images
```

Apply production migrations explicitly before rollout (one-off step; never run automatically at app boot). From the monorepo checkout on sumo-jkt:

```bash
cd "<repo-checkout>/go"
set -a; . /home/ubuntu/loker-prod.env; set +a
go run ./cmd/migrate
```

If the migration is not backward-compatible with the currently running version, coordinate with the owner and follow the rollback/restore notes before promoting.

Dispatch the production promotion with the verified SHA:

```bash
SHA="<full-40-char-sha-from-staging>"
gh workflow run release.yml -R evanhfw/loker --ref main -f production_sha="$SHA"
gh run list -R evanhfw/loker --workflow release.yml --limit 5
gh run watch -R evanhfw/loker "<run-id>" --exit-status
```

Verify production on sumo-jkt:

```bash
ssh sumo-jkt
cd /opt/loker
docker compose -p loker-prod ps

docker inspect --format '{{.Name}} status={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} restarts={{.RestartCount}}' \
  $(docker compose -p loker-prod ps -q)

curl -fsS "http://$(docker compose -p loker-prod port api 8080)/healthz"
curl -fsS "http://$(docker compose -p loker-prod port ai 8080)/healthz"
curl -fsS -o /dev/null -w 'web %{http_code}\n' "http://$(docker compose -p loker-prod port web 4321)/"
curl -fsS -o /dev/null -w 'app %{http_code}\n' "http://$(docker compose -p loker-prod port app 3000)/"
curl -fsS -o /dev/null -w 'app-login %{http_code}\n' "http://$(docker compose -p loker-prod port app 3000)/login"

docker inspect --format 'worker status={{.State.Status}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}' \
  "$(docker compose -p loker-prod ps -q worker)"
docker compose -p loker-prod logs --since 5m --tail=100 web app api ai worker

psql -h 127.0.0.1 -p 5433 -U loker_web_ro -d loker_app \
  -c "SELECT status, count(*) FROM app.queue_job GROUP BY status ORDER BY status;"
```

Check `https://<production-web-host>/` and the production app/login route as well. If anything fails, roll back immediately using the previous good SHA.

## Rollback

### Production

Re-promote the previous known-good SHA (never edit the host compose file by hand unless the workflow itself is broken and the owner approves):

```bash
PREVIOUS_SHA="<previous-good-40-char-sha>"
gh workflow run release.yml -R evanhfw/loker --ref main -f production_sha="$PREVIOUS_SHA"
gh run list -R evanhfw/loker --workflow release.yml --limit 5
gh run watch -R evanhfw/loker "<run-id>" --exit-status
```

Then repeat the production health verification above. Database migrations are not automatically reversed; if the bad release included a migration, do not down-migrate blindly — follow [`backup-restore.md`](backup-restore.md) and escalate before restoring anything.

### Staging

Staging tracks `main`. Fix forward by reverting the bad commit on `main` (open a revert PR/merge); the auto-deploy then replaces staging. Do not force-push or rewrite `main`. If staging must be stopped immediately, stop only the affected service in `/opt/loker-staging` (`docker compose -p loker-staging stop "<service>"`) and notify the owner.

Rollback verification is the same health block as staging/production. Record the promoted/rolled-back SHA, workflow URL, and health results in the change or incident issue; do not include env values or logs with user data.

## Related

- Observability and logs: [`observability.md`](observability.md)
- Backup/restore: [`backup-restore.md`](backup-restore.md)
- Incident steps: [`incidents.md`](incidents.md)
- Database migrations and roles: [`../database.md`](../database.md)
- Environment inventory: [`../env-inventory.md`](../env-inventory.md)
