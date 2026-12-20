# Deployment

Staging and production run on **sumo-jkt** (`100.105.109.12`) with the same GHCR images tagged by commit SHA. `main` deploys staging automatically; production is promoted or rolled back manually with a full commit SHA.

## Environments and paths

| Environment | Host path | Compose project | Compose file in repo | Services | Loopback host ports |
| --- | --- | --- | --- | --- | --- |
| Staging | `/opt/loker-staging` | `loker-staging` | `deploy/compose.staging.yml` | `web`, `app`, `api`, `ai`, `worker` | web `28421`, app `28300`, api `28080`, ai `28081` |
| Production | `/opt/loker` | `loker-prod` | `deploy/compose.production.yml` | `web`, `app`, `api`, `ai`, `worker` | web `18421`, app `18300`, api `38080`, ai `38081` |

- Each directory contains `compose.yml` (uploaded from `deploy/` by CI), `deploy.sh` (`deploy/remote-deploy.sh`), host-local `.env` (mode `600`), and `.release` (current deployed SHA). Nothing is checked out from git on the host.
- Containers listen on fixed internal ports (`web` 4321, `app` 3000, `api`/`ai` 8080). Published ports bind `127.0.0.1` only.
- All containers attach to the external Docker network `pg-shared-net`; Postgres is `pg-shared:5432`. The host network must already exist.
- Container names are unique per environment (`loker-prod-ai`, `loker-staging-ai`, etc.) because the network is shared by both Compose projects. Internal API -> AI calls use `http://loker-<env>-ai:8080` rather than a bare service name.
- **Staging worker is staging-only.** Its `QUEUE_DATABASE_URL` must use `loker_ai_staging` on `loker_app_staging` (never production credentials/DB); the separate staging DB/queue isolation lets staging CV parsing smoke tests run without touching production jobs ([`cv-parsing.md`](cv-parsing.md)).
- **Optional migrate job**: no migration service is defined yet because the app schema/migration command does not exist. When it does, add a one-off service under Compose profile `migrate` (no restart policy) and run it before `up -d`.

## Public route, domains, and session cookies

Domain convention (replace `.example.com` with the real domain in the host `.env`; these values are placeholders only):

| Surface | Hostname | Purpose |
| --- | --- | --- |
| Public site | `https://loker.<domain>` | Astro `web` |
| Authenticated app | `https://app.loker.<domain>` | SvelteKit `app` |
| Go API | `https://api.loker.<domain>` | `api` |

Routing decision:

- **Production public ingress:** Cloudflare Tunnel (`cloudflared` on sumo-jkt, credentials host-local) terminates public TLS at Cloudflare and forwards `loker.<domain>`, `app.loker.<domain>`, and `api.loker.<domain>` to **Caddy** on `127.0.0.1:8088`. Caddy (`deploy/Caddyfile`) routes by `Host` header to the production loopback ports (`18421` web, `18300` app, `38080` api). No inbound firewall ports are opened on sumo-jkt.
- **Staging access:** tailnet only. Reach loopback ports through an SSH tunnel to sumo-jkt; staging is never added to Cloudflare Tunnel ingress.
- **Internal AI/worker:** not publicly routed; `ai` is reached by the Go API over `pg-shared-net` at `http://loker-<env>-ai:8080`. Its loopback host port is for health/debug only.
- **Tailscale** is used for deploy SSH and tailnet-only staging access.

Example Cloudflare Tunnel ingress (tunnel UUID/credentials stay host-local):

```yaml
ingress:
  - hostname: loker.<domain>
    service: http://127.0.0.1:8088
  - hostname: app.loker.<domain>
    service: http://127.0.0.1:8088
  - hostname: api.loker.<domain>
    service: http://127.0.0.1:8088
  - service: http_status:404
```

Caddy needs only `PUBLIC_WEB_HOST`, `PUBLIC_APP_HOST`, `PUBLIC_API_HOST`, and its own scoped `CF_DNS_API_TOKEN` in its process/systemd environment (do not give Caddy the app `.env` with other secrets). Copy `deploy/Caddyfile` to the host and run Caddy as a systemd service binding `127.0.0.1:8088`.

**Session cookie domain:** the Go API owns sessions and issues the cookie with `Domain=${SESSION_COOKIE_DOMAIN}` (e.g. `.loker.example.com`), `Path=/`, `HttpOnly`, `Secure`, `SameSite=Lax`. Sharing the parent domain lets `app.loker.<domain>` read the session for SSR/guards and lets browser calls to `api.loker.<domain>` carry it. `AUTH_BASE_URL` is the app origin (`https://app.loker.<domain>`); CORS allowlist is the web/app origins only. SvelteKit `ORIGIN` is set to `PUBLIC_APP_ORIGIN` so adapter-node generates public URLs behind Caddy/Cloudflare.

Staging example tunnel from a workstation:

```bash
ssh -N \
  -L 28421:127.0.0.1:28421 \
  -L 28300:127.0.0.1:28300 \
  -L 28080:127.0.0.1:28080 \
  -L 28081:127.0.0.1:28081 \
  ubuntu@100.105.109.12
```

## Host setup (one time)

Prerequisites on sumo-jkt: Docker Engine with Compose v2, `curl`, Tailscale, and SSH access for the deploy user (`ubuntu` default, member of the `docker` group). External network `pg-shared-net` already exists (`docker network inspect pg-shared-net`).

1. Create host directories (owned by the deploy user so CI can upload `compose.yml` and `deploy.sh`):

   ```bash
   sudo install -d -o ubuntu -g ubuntu -m 750 /opt/loker /opt/loker-staging
   ```

2. Create a host-local `.env` in each directory from the placeholder `.env.example`, fill real values (including separate databases/roles per environment and real `PUBLIC_*` values), and restrict it to mode `600`. Copy only the placeholder template from an operator workstation; do not check out the repo on the host:

   ```bash
   # on sumo-jkt, after making the template available (e.g. scp /tmp/.env.example)
   install -m 600 /tmp/.env.example /opt/loker/.env
   install -m 600 /tmp/.env.example /opt/loker-staging/.env
   $EDITOR /opt/loker/.env
   $EDITOR /opt/loker-staging/.env
   rm /tmp/.env.example
   ```

   Never commit either `.env`; `.env.example` lists variable names with placeholders only.
   Set `R2_STORAGE_MODE=live` with the per-environment private R2 bucket names and scoped runtime token; keep the backup token/age identity in `/home/ubuntu/loker-backup.env` mode `600`. See [`object-storage.md`](object-storage.md) and [`env-inventory.md`](env-inventory.md).

3. Make GHCR packages public (`ghcr.io/evanhfw/loker-{web,app,api,ai}`), or log the host into GHCR once with a read-only token if packages stay private.

4. Install the Caddyfile and Cloudflare Tunnel host services described above.

5. Configure GitHub repository secrets/variables (names only):

   | Kind | Name | Purpose |
   | --- | --- | --- |
   | Secret | `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET` | Tailscale OAuth client for `tag:ci` runner |
   | Secret | `DEPLOY_SSH_KEY` | Private SSH key allowed to log in to sumo-jkt as deploy user |
   | Secret | `DEPLOY_KNOWN_HOSTS` | `known_hosts` line(s) for `DEPLOY_HOST` |
   | Variable | `DEPLOY_HOST` | Optional; defaults to `100.105.109.12` |
   | Variable | `DEPLOY_USER` | Optional; defaults to `ubuntu` |
   | Variable | `DEPLOY_STAGING_ENABLED` | Set to `true` only after the secrets above exist; otherwise automatic staging deploy is skipped and the documented manual rollout is used |

## Release, promote, rollback

Images: `ghcr.io/evanhfw/loker-web`, `loker-app`, `loker-api`, `loker-ai`, always tagged with the full lowercase 40-character commit SHA (no mutable tags). `ai` and `worker` use the same `loker-ai` image.

`.github/workflows/release.yml` behavior:

- **Pull requests:** build all four images, run `deploy/smoke-test.sh`, and scan with Trivy (`CRITICAL,HIGH`, `--ignore-unfixed`); no push or deploy.
- **Push to `main`:** build/smoke/scan, push all four SHA-tagged images to GHCR, then SSH (over Tailscale) to sumo-jkt and deploy staging automatically.
- **Manual `workflow_dispatch` with `production_sha`:** validates the 40-char SHA, verifies all four manifests exist in GHCR, uploads `deploy/compose.production.yml` and `deploy/remote-deploy.sh` to `/opt/loker/`, and runs `./deploy.sh production <sha>`. Nothing is checked out from the repo on the host.

Remote deploy (`deploy/remote-deploy.sh`) checks the SHA, `/opt/loker*/.env` mode `600`, `pg-shared-net`, runs `docker compose pull` and `up -d --remove-orphans --wait`, then verifies running/healthy containers with zero restarts, loopback-only bindings, HTTP 200 on `/healthz` (plus `/` and app `/login`), and app -> `pg-shared:5432` TCP connectivity. It prints `docker ps` and startup log tails, then updates `.release` (and `.release.previous` when the SHA changes). On failure it prints compose status/logs and exits non-zero.

- **Promote production:** Actions -> Release -> Run workflow -> enter the full SHA already built from `main` (after verifying staging). Production is never updated by a merge alone.
- **Roll back production:** run the same workflow with the previous good SHA (the images remain in GHCR). On-host fallback without Actions:

  ```bash
  cd /opt/loker
  ./deploy.sh production "$(cat .release.previous)"
  ```

- **Verify after deploy:**

  ```bash
  cd /opt/loker && docker compose ps
  docker ps --filter label=com.docker.compose.project=loker-prod
  curl -fsS http://127.0.0.1:18421/healthz
  curl -fsS http://127.0.0.1:18300/healthz
  curl -fsS http://127.0.0.1:38080/healthz
  curl -fsS http://127.0.0.1:38081/healthz
  docker logs --tail=20 loker-prod-worker
  ```

## Resource budget (sumo-jkt 7.5 GiB total)

Hard per-container RAM limits (`mem_limit`); restart policy `unless-stopped`; json-file logs capped at 10 MiB x 3 per container. No CPU caps yet.

| Service | Production | Staging |
| --- | --- | --- |
| `web` | 192 MiB | 128 MiB |
| `app` | 192 MiB | 128 MiB |
| `api` | 96 MiB | 64 MiB |
| `ai` | 512 MiB | 384 MiB |
| `worker` | 512 MiB | 384 MiB |
| **Total** | **1504 MiB** | **1088 MiB** |

Combined Loker budget is **2592 MiB (~2.53 GiB)**, leaving roughly 5.0 GiB of the 7.5 GiB host for existing monitoring, Scoreboard, shared Postgres, Alloy/OS. Recheck actual usage with `docker stats --no-stream` after deploying real workloads and before raising these caps.
