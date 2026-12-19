# Secret rotation, emergency revocation, and history hygiene

Runbook for Loker (sumo-jkt, z6, public `evanhfw/loker`) and private personal repos
(`evanhfw/homelab-docker`, `evanhfw/loker-pipeline`). Related: [`../env-inventory.md`](../env-inventory.md),
[`incidents.md`](incidents.md), [`deploy.md`](deploy.md), issue [#5](https://github.com/evanhfw/loker/issues/5).

## Ground rules

- **Never print, paste, or commit secret values** — not in chat, issues, PRs, docs, shell arguments, logs, or tests. Work by variable name, host, and provider only.
- Assume all old public/private exposure is compromised. **Rotate/revoke first**, then clean history. Deleting a commit does not make an old key safe.
- Host env files are mode `600`, edited with an interactive editor (or `install -m 600`); never `echo` a secret into a file or command line.
- Owner/operator with provider access is Evan (`@evanhfw`); Postgres superuser actions run interactively on sumo-jkt.
- A repository-only change cannot rotate live credentials or enable GitHub settings. Those host/GitHub actions are listed below and must be run by the owner.

## Scope: inventory by host and repo

Full name/host inventory: [`../env-inventory.md`](../env-inventory.md). Summary:

| Host / repo | Secret names (no values) | Action |
| --- | --- | --- |
| sumo-jkt app hosts | `DATABASE_URL`, `QUEUE_DATABASE_URL`, `GOLD_DATABASE_URL`, `LOKER_PG_PASSWORD`, `LOKER_PG_DSN`, `LOKER_VECTORS_DSN`, `LOKER_WEB_PASSWORD`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `MAGIC_LINK_SECRET`, `SESSION_SECRET`, `EMAIL_PROVIDER_API_KEY`, `LLM_API_KEY`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT`, `R2_BACKUP_ACCESS_KEY_ID`, `R2_BACKUP_SECRET_ACCESS_KEY`, `R2_BACKUP_IDENTITY_FILE`, `CF_DNS_API_TOKEN`, `GRAFANA_ENV`, Cloudflare Tunnel credentials, `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`, `GITHUB_TOKEN` | Rotate exposed values; verify host files/repo clean |
| z6 ELT | `LOKER_PG_PASSWORD`, `LOKER_PG_DSN`, `LOKER_VECTORS_DSN`, `LOKER_WEB_PASSWORD`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TIA_ALGOLIA_APP_ID`, `TIA_ALGOLIA_API_KEY`, `LLM_API_KEY`, `OVMS_ENDPOINT` (no OVMS auth key today) | Rotate; systemd units load `EnvironmentFile=%h/.config/loker-pipeline/env` |
| `evanhfw/homelab-docker` / frigate-ha | `WAHA_API_KEY`, `WAHA_DASHBOARD_PASSWORD`, `WAHA_WEBHOOK_HMAC_KEY`, `RTSP_USER`, `RTSP_PASSWORD`, `RTSP_URL`, `FRIGATE_RTSP_PASSWORD`, `FRIGATE_MQTT_PASSWORD`, `LLM_API_KEY` / `FRIGATE_LLM_API_KEY` | Commit `57f5964` fixed hardcoded frigate-ha values, but old values remain in git history; rotate WAHA/RTSP/LLM keys, revoke unused tokens, scrub history |
| `evanhfw/loker-pipeline` (private legacy) | Old ELT DB/Telegram/TIA names in old history | Keep private until history audit/scrub is complete; no runtime depends on it |

DB roles on `pg-shared` (`loker_app_owner`, `loker_app_staging_owner`, `loker_api`,
`loker_api_staging`, `loker_ai`, `loker_ai_staging`, `loker_web_ro`,
`loker_web_ro_staging`, `loker_gold_ro`, `loker_gold_ro_staging`, `loker_embed_sync`,
`loker_embed_sync_staging`, `loker_etl`, `loker_web`) are listed with rotation notes in
[`../env-inventory.md`](../env-inventory.md).

## Local guards (committed)

- **Pre-commit hook:** `.githooks/pre-commit` -> `scripts/pre-commit` runs gitleaks with `.gitleaks.toml` when available, plus the stdlib fallback `scripts/secret_scan.py --staged`. Install once per clone (or let `pre-commit` manage `.pre-commit-config.yaml`):
  ```bash
  ./scripts/install-hooks.sh
  # or: pre-commit install
  ```
- **Secret scan:** `python3 scripts/secret_scan.py --tracked` and
  `gitleaks git --redact --verbose --no-banner --exit-code 1 --config .gitleaks.toml .`.
  Neither prints secret values; gitleaks redacts findings.
- **Host env check (no values printed):**
  ```bash
  python3 scripts/check_host_env.py --host sumo-jkt
  python3 scripts/check_host_env.py --host z6
  python3 scripts/check_host_env.py --file /path/to/env --require TIA_ALGOLIA_API_KEY,TIA_ALGOLIA_APP_ID
  # homelab/frigate-ha host env (use the real host path, mode 600)
  python3 scripts/check_host_env.py --file <homelab-env-path> \
    --require WAHA_API_KEY,RTSP_PASSWORD,RTSP_URL,FRIGATE_RTSP_PASSWORD
  ```
  It enforces regular file (no symlink), mode `600`, required names, and rejects empty/placeholder values without displaying values.
- **CI:** `.github/workflows/ci.yml` `secret-scan (gitleaks)` scans full history with `.gitleaks.toml`, verifies gitleaks rejects a synthetic fake-secret commit, runs the script tests, and scans tracked files. A fake secret commit fails CI.
- **Local tests:** `python3 -m unittest discover -s scripts/tests -v`.

## Rotation procedure (all secrets)

1. **Identify** variable name, owning service, host path, and provider from the inventory. Never copy the old value anywhere.
2. **Contain if abuse is active:** stop the owning service(s) first on sumo-jkt (`docker compose -p loker-prod stop <service>` / `-p loker-staging`) or disable the affected z6 timer/unit; for homelab/frigate-ha stop the affected frigate-ha/WAHA container.
3. **Create replacement** at provider:
   - Postgres: interactive `psql -p 5433 -d postgres` on sumo-jkt, `\password <role>` per role. Never put passwords in SQL/argv/logs.
   - LLM/email/R2/Tech in Asia/GitHub/WAHA/RTSP/OAuth: create new key/token/password in provider console; scope narrowly; revoke old key after cutover.
   - Session/magic-link/random secrets: generate on the host and enter via editor; do not echo.
4. **Update host env files only** (mode `600`, interactive editor), e.g. `/opt/loker/.env`, `/opt/loker-staging/.env`, `/home/ubuntu/loker-*.env`, `~/.config/loker-pipeline/env` on z6. For systemd-managed z6 services the same `~/.config/loker-pipeline/env` is loaded via `EnvironmentFile=%h/.config/loker-pipeline/env`; verify with `systemctl --user cat loker-nightly.service` and `systemd-analyze verify`/daemon-reload after changing unit files.
5. **Restart owning units** and verify:
   - Compose: `cd /opt/loker && docker compose -p loker-prod up -d <service>` (or `restart`; staging `-p loker-staging`, `/opt/loker-staging`).
   - z6: `systemctl --user daemon-reload` if unit changed; next timer run or safe single-source check per `elt/README.md`; never run full `nightly` manually.
   - Verify health/ELT and confirm **old credential fails** at provider/DB.
6. **Verify host files mechanically:** `python3 scripts/check_host_env.py --host sumo-jkt` and `--host z6` (no values printed).
7. **Scan repo and history** (see below), then record only variable names/host/confirmation in the issue or incident.

### Provider-specific notes

- **Postgres roles:** Rotate every exposed role; confirm old password fails (`psql` auth test). For `loker_etl` update `Z6_ELT_ENV` and `GRAFANA_ENV`; for `loker_embed_sync*` update `LOKER_VECTORS_DSN`; for owners update `/home/ubuntu/loker-*.env`. Do not grant superuser to app roles.
- **OAuth:** Google (`GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`) in Google Cloud console, restart `api`; Tailscale (`TS_OAUTH_CLIENT_ID` / `TS_OAUTH_SECRET`) in Tailscale admin, update GitHub Actions secrets; redisplay/rotate `CF_DNS_API_TOKEN` in Cloudflare and Caddy systemd env; rotate Cloudflare Tunnel credentials/config on sumo-jkt.
- **Email:** rotate `EMAIL_PROVIDER_API_KEY` at provider; update `STAGING_ENV` / `PROD_ENV`; restart `api`/worker; keep `EMAIL_FROM`/domain auth aligned with #24.
- **R2:** revoke old scoped Cloudflare R2 runtime token (`R2_ACCESS_KEY_ID`/`R2_SECRET_ACCESS_KEY`, scoped to that env's CV/exports buckets only), create a replacement token, update `STAGING_ENV` / `PROD_ENV`, restart `api`, `ai`, `worker`, run staging `storage_smoke` and `r2_admin verify`; revoke old token. Rotate the separate backup token (`R2_BACKUP_ACCESS_KEY_ID`/`R2_BACKUP_SECRET_ACCESS_KEY` in `BACKUP_ENV`) similarly and verify the next backup. If the age identity file is exposed, generate a new age keypair, update `R2_BACKUP_ENCRYPTION_RECIPIENT`/`R2_BACKUP_IDENTITY_FILE`, store the new identity offline, run a fresh backup, and delete unreadable old dumps after verifying the new restore test. Never commit object dumps, keys, or credentials; see [`../object-storage.md`](../object-storage.md).
- **LLM:** rotate provider key; update `STAGING_ENV` / `PROD_ENV` and homelab `HOMELAB_ENV` (separate keys preferred); restart `ai` + `worker` / frigate-ha. Review spend; global kill-switch tracked in #25.
- **R2 offsite backups:** backup bucket (`R2_BUCKET_BACKUPS`) is private, separate per env, and uses a bucket-scoped token in `BACKUP_ENV` mode `600`; restore needs `R2_BACKUP_IDENTITY_FILE` mode `600` backed up offline outside sumo-jkt. Recovery/rotation steps and budget/retention are in [`../object-storage.md`](../object-storage.md) and [`backup-restore.md`](backup-restore.md).
- **Telegram:** `/revoke` via BotFather, create a new bot token, update `TELEGRAM_BOT_TOKEN` in `Z6_ELT_ENV`; rotate/update `TELEGRAM_CHAT_ID` if exposed; verify alerts without printing values.
- **WAHA / RTSP / frigate-ha:** rotate WAHA API key/dashboard password/webhook HMAC, create a new camera/NVR RTSP user+password (and update `RTSP_URL`/`FRIGATE_RTSP_PASSWORD`, MQTT password if exposed), rotate the frigate-ha LLM key separately from Loker keys. Update `HOMELAB_ENV` mode `600`, restart frigate-ha/WAHA, verify camera streams/webhooks, confirm old credentials fail. Revoke unused tokens. Then scrub `homelab-docker` history.
- **GitHub tokens/secrets:** revoke exposed PAT/fine-grained tokens in GitHub settings; rotate Actions secrets with `gh secret set "<NAME>" -R evanhfw/loker` (prompted/stdin; never value in argv). Rotate `DEPLOY_SSH_KEY` on sumo-jkt `authorized_keys` and update Actions secrets; remove old key. Built-in `GITHUB_TOKEN` is ephemeral; keep workflow `permissions` least-privilege.
- **TIA Algolia:** `TIA_ALGOLIA_APP_ID` / `TIA_ALGOLIA_API_KEY` remain host-side only in `Z6_ELT_ENV` (mode `600`) and are read by `elt/loker_pipeline/adapters.py` with no hardcoded fallback. Rotate the Tech in Asia/Algolia key at the provider and verify the next ELT run. Keep public vs private keys distinct: a browser-facing Algolia **search-only** key must be separately scoped to public indices with no admin/write rights; never ship `TIA_ALGOLIA_API_KEY` or an **admin/private** key in `web/` or `app/`.
- **OVMS:** no auth key today; keep listener bound to `127.0.0.1:18000` on z6 and never expose publicly. If an API key is added, store it only in `Z6_ELT_ENV`/runtime env, rotate like other secrets, and update docs.

## Emergency revocation steps (suspected active leak)

1. **Stop the bleeding:** stop the affected Compose service(s) on sumo-jkt / disable z6 timer / stop affected homelab containers. Do not delete logs you may need — copy only redacted metadata, never secret values.
2. **Revoke at the source immediately** (before rotating or history work): Postgres role password via `\password` / terminate unknown sessions; LLM/email/R2/TIA/WAHA/RTSP/Google/Tailscale/Cloudflare tokens revoke/create; Telegram BotFather revoke; GitHub PAT revoke; SSH key remove from `authorized_keys`; rotate session/magic-link secrets to invalidate sessions/links.
3. **Contain scope:** check GitHub secret scanning alerts, audit log/security log, Actions run logs/artifacts, billing/usage, DB `pg_stat_activity`, and host service logs for unauthorized use. Never paste secret values into the incident; record variable names, timestamps, and exposure path.
4. **Cut over:** update host env files (mode `600`), restart services, verify old credential rejected and new one works; check auth/email/queue/AI/ELT paths.
5. **History scrub if committed publicly/privately:** after rotation, follow the history cleanup section below; if a public repo is affected, coordinate force-push and GitHub support cache purge, and check forks/PRs/releases.
6. **Record and follow up:** incident issue with timeline and variable names only; verify alerts/runbooks (#4/#5/#25), review logs/telemetry for leakage, and confirm fresh scans are clean.

## History cleanup and archive (private repos)

Rotate first; assume old values remain compromised even after scrubbing. Do not rewrite history without owner approval and a verified backup.

For `evanhfw/homelab-docker` (private; old frigate-ha secrets from before `57f5964`):

1. **Back up and coordinate:** create a bare mirror/bundle backup offline (`umask 077`, outside repo/docs); coordinate all clones, remotes, open PRs/tags/submodules, and notify collaborators with access. Keep `loker-pipeline` private until its audit is complete.
2. **Rewrite locally** with `git filter-repo` (install/use a pinned tool):
   - To remove a whole sensitive file/path from all history:
     ```bash
     git filter-repo --path <sensitive-path> --invert-paths
     ```
   - To replace old literal values across history: create a temporary mode `600` replacements file **outside the repo** containing `old-value==>***REMOVED***` lines using an interactive editor (never shell args/chat), then run `git filter-repo --replace-text /path/to/replacements.txt`, and securely delete the file. Never commit the replacements file.
   - Rotate all affected keys before pushing rewritten history.
3. **Verify** rewritten history has no old values: `gitleaks git --redact --verbose --no-banner --exit-code 1 --config .gitleaks.toml .` (run in a fresh clone/worktree with the public config), plus `git log --all --oneline` spot checks without printing secrets.
4. **Force-push carefully** (`git push --force-with-lease --all` and tags) only after coordination; delete stale remote refs/tags/PR head refs, remove old releases/artifacts/caches, ask platform support to purge cached views if needed, and verify old commits are no longer reachable/public. Old commits may still exist in forks/clones — only rotation makes them safe.
5. **Keep `loker-pipeline` private** until its history scan is clean; migrate any needed rollback material without secrets.

For public `evanhfw/loker`: history must stay credential-free. If a real value is ever committed, treat it as compromised, rotate/revoke first, then use the same backup/coordinate/filter-repo/verify/force-push process with owner approval; check public files and Actions logs/artifacts afterward.

## Public repo and GitHub security checks

Enable/verify on public `evanhfw/loker` (and private repos for defense in depth) from an authenticated operator workstation:

```bash
# Dry-run prints the API calls only; --apply enables secret scanning, push protection,
# Dependabot alerts and Dependabot security updates; --check verifies them.
./scripts/github_security.sh --dry-run
./scripts/github_security.sh --apply evanhfw/loker evanhfw/homelab-docker evanhfw/loker-pipeline
./scripts/github_security.sh --check evanhfw/loker
```

GitHub UI equivalents: repo Settings → Code security and analysis → enable **Secret scanning**, **Push protection**, **Dependabot alerts**, **Dependabot security updates**; keep Dependabot ecosystem coverage in `.github/dependabot.yml` (Bun `web`/`app`, uv `python`/`elt`, Go `go`, GitHub Actions). Required status checks on `main` should include `secret-scan (gitleaks)` (see README).

Verify `evanhfw/loker` public files and Actions logs without exposing values:

```bash
gh repo view evanhfw/loker --json visibility,isPrivate,url
gh api repos/evanhfw/loker --jq '.security_and_analysis'
gh api repos/evanhfw/loker/secret-scanning/alerts?state=open
gh api "repos/evanhfw/loker/vulnerability-alerts" >/dev/null && echo "dependabot alerts enabled"
gh run list -R evanhfw/loker --limit 50
# Pipe logs directly through the redacting scanner; never echo logs with possible secrets.
gh run view <run-id> -R evanhfw/loker --log | python3 scripts/secret_scan.py --stdin
```

In a fresh checkout, run:

```bash
gitleaks git --redact --verbose --no-banner --exit-code 1 --config .gitleaks.toml .
python3 scripts/secret_scan.py --tracked
python3 -m unittest discover -s scripts/tests -v
```

Any credential finding in public files/current host configs must be rotated/revoked and re-scanned until clean; never paste the finding value into issues/chat. Update [`../env-inventory.md`](../env-inventory.md) with variable names only when new secrets are introduced.
