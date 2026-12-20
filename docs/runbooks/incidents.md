# Incident basics

Quick first-response procedures for Loker on **sumo-jkt** (apps, `pg-shared`, monitoring, Scoreboard) and **z6** (ELT + OVMS). Related: [`deploy.md`](deploy.md), [`backup-restore.md`](backup-restore.md), [`observability.md`](observability.md), [`../env-inventory.md`](../env-inventory.md), and issues [#2](https://github.com/evanhfw/loker/issues/2), [#3](https://github.com/evanhfw/loker/issues/3), [#4](https://github.com/evanhfw/loker/issues/4), [#5](https://github.com/evanhfw/loker/issues/5), [#12](https://github.com/evanhfw/loker/issues/12), [#19](https://github.com/evanhfw/loker/issues/19), [#25](https://github.com/evanhfw/loker/issues/25), [#26](https://github.com/evanhfw/loker/issues/26), [#30](https://github.com/evanhfw/loker/issues/30).

## First steps and constraints

- Note UTC time, environment (`loker-staging` / `loker-prod`), deployed SHA (from `/opt/loker*` compose images), and visible symptoms. Never paste secrets, DSNs, tokens, CVs, or user PII into issues, chat, screenshots, or logs. Full rotation/history/GitHub steps: [`secrets.md`](secrets.md).
- **sumo-jkt has 7.5 GiB RAM shared** by monitoring, Scoreboard, and all Loker services; memory pressure can take down multiple services. **`pg-shared` is one shared Postgres host** for Loker app/staging/ELT and Scoreboard, so DB incidents affect all of them. z6 is only ELT + OVMS. Postgres backs the app queue (no Redis/RabbitMQ).
- Escalate to **Evan (`@evanhfw`)** before restoring over live data, dropping databases, force-pushing history, or changing provider/Cloudflare/Google settings. Never run destructive Docker commands (`down -v`, volume removal) or `TRUNCATE`/mass deletes.
- Fast status from the host:

```bash
ssh sumo-jkt
free -h
df -h
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' | grep -E 'loker|pg-shared' || true
```

## Database (pg-shared) down

Symptoms: API/AI/worker errors or timeouts, login/queue failures, `/healthz` may still return 200 if it does not query DB, Grafana Postgres panels fail, and Scoreboard is likely affected too.

Diagnose on sumo-jkt (read-only first):

```bash
ssh sumo-jkt
docker ps -a --filter name=pg-shared --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
docker inspect --format 'status={{.State.Status}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}' pg-shared
docker logs --since 15m --tail=100 pg-shared
free -h
df -h
pg_isready -h 127.0.0.1 -p 5433
```

Check server sessions and app role connectivity (interactive host credentials/.pgpass; never put passwords in arguments):

```bash
psql -h 127.0.0.1 -p 5433 -U postgres -d postgres \
  -c "SELECT usename, state, count(*) FROM pg_stat_activity GROUP BY 1,2 ORDER BY 3 DESC;"

# Verify with the least-privilege app role, not superuser.
psql -h 127.0.0.1 -p 5433 -U loker_api -d loker_app -c "SELECT current_user, current_database();"
```

Response:

- If the container is stopped/crashed and is not OOM-killed: `docker restart pg-shared` is the minimal recovery, but warn that all apps using `pg-shared` will briefly fail. Then confirm `pg_isready` and app health checks.
- If `OOMKilled=true` or disk is full: do not loop restarts and do not delete backups/dumps. Check what is consuming memory/disk (`docker stats --no-stream`, `df -h`), reduce pressure only with owner approval, and never stop Scoreboard/monitoring to "make room".
- If authentication fails for one role: rotate/verify that role via [`../env-inventory.md`](../env-inventory.md), not by granting superuser. App roles (`loker_api*`, `loker_ai*`, `loker_web_ro*`) must remain least-privilege.
- If corruption/data loss is suspected: stop writes (stop app services from the deploy runbook), do not restore over live databases; escalate and follow [`backup-restore.md`](backup-restore.md) into scratch first.
- After recovery, verify staging/prod health, queue movement, and note the incident window; review whether a failed job needs requeue.

## OVMS down (z6)

Symptoms: embedding/matching/AI features fail or lag; batch embedding sync queued; public reads should still work because web/API must not query z6 per request ([#12](https://github.com/evanhfw/loker/issues/12)). The model is `OpenVINO/Qwen3-Embedding-0.6B-int8-ov` on z6, port `18000`.

Diagnose on z6 (keep it private/Tailscale only):

```bash
ssh z6
curl -fsS -m 5 http://127.0.0.1:18000/v1/models || true
ss -ltnp | grep 18000 || true
docker ps --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' | grep 18000 || true
```

Check which host service/container owns port `18000` (or the OVMS unit/process on z6) and inspect its logs before restarting. Recovery:

- Restart the OVMS service/container using the host's existing unit/command; do not publish port `18000` publicly and do not move model serving to sumo-jkt.
- Verify `/v1/models` responds and a small test embedding request succeeds from z6 (never paste job/CV text into logs).
- If GPU/model loading fails repeatedly, stop retrying in a loop and escalate to the owner. App-side retries should back off; avoid queue storms. Check `OVMS_ENDPOINT` in the runtime env file still points at the private z6 endpoint.
- While OVMS is down, public job browsing should continue; matching/embedding-dependent features may fail or retry. The z6 batch sync (`loker-embed.timer` -> `loker-pipeline embed`) retries with backoff, records a failed `loker_vectors.sync_run`, keeps previous vectors, sends Telegram `embedding_sync_failed` (deduped hourly), and catches up on the next 15-minute run; sumo web/API read only local vectors and never call OVMS per request. Record impact in the incident issue and check `sync_run` lag after recovery.
- The OVMS endpoint must stay on `127.0.0.1:18000` on z6; from sumo, benchmark only through a private tailnet SSH local-forward (see [`../embeddings.md`](../embeddings.md)). Never paste job/profile text into benchmark or diagnostic commands.

## Queue stuck

The Postgres queue is `app.queue_job`; the Python worker is Compose service `worker` (same `loker-ai` image, command `-m loker_ai.worker`, using `QUEUE_DATABASE_URL`). Check worker state and read-only queue metadata on sumo-jkt:

```bash
ssh sumo-jkt
cd /opt/loker
docker compose -p loker-prod ps api ai worker
docker compose -p loker-prod logs --since 10m --tail=200 worker
docker inspect --format 'status={{.State.Status}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}' \
  "$(docker compose -p loker-prod ps -q worker)"

# Read-only role; use loker_web_ro_staging / loker_app_staging for staging.
psql -h 127.0.0.1 -p 5433 -U loker_web_ro -d loker_app \
  -c "SELECT status, count(*), min(created_at) AS oldest, max(updated_at) AS newest FROM app.queue_job GROUP BY status ORDER BY status;" \
  -c "SELECT kind, status, attempts, max_attempts, count(*) FROM app.queue_job WHERE status IN ('queued','running','failed','dead') GROUP BY 1,2,3,4 ORDER BY 5 DESC LIMIT 20;" \
  -c "SELECT count(*) AS expired_leases FROM app.queue_job WHERE status='running' AND lease_expires_at < now();"
```

Responses:

- Confirm the worker is pointing at the correct environment's database (`QUEUE_DATABASE_URL` in the host runtime env; staging worker must never process production jobs). Do not print the DSN value.
- If the worker is stopped/crashed/OOM, restart only the worker: `docker compose -p loker-prod restart worker` (or `loker-staging`), then confirm `RestartCount` stays 0 and queue counts move. Never truncate or mass-delete `app.queue_job`.
- Expired leases on `running` jobs should be reclaimable by the worker; if they do not move after a healthy restart, check worker logs and #19 queue contract. For repeated `failed`/`dead` jobs, capture `kind`, `attempts`, and redacted error text, reproduce in staging, and escalate to the owner for requeue; do not hand-edit payloads containing user data.
- If AI spend was stopped on purpose (below), the queue backing up is expected until AI/worker are resumed.

## LLM spend kill-switch

**Current state:** guardrails from [#25](https://github.com/evanhfw/loker/issues/25) are implemented in `python/src/loker_ai/guardrails.py` and `config.py`: set `LLM_KILL_SWITCH=true` (or `LLM_DISABLED=true`) to block all LLM calls, set a positive global daily cap `LLM_SPEND_CAP_USD`, and tune per-user quotas with `CHAT_LIMIT`/`TAILOR_LIMIT`/`CV_PARSE_LIMIT`. Blocked calls emit safe `abuse guardrail triggered` logs and `loker_abuse_events_total{guardrail,outcome}` (no PII). Immediate containment is still to stop the LLM-calling services and, if abuse is suspected, revoke the provider key.

On sumo-jkt (prod; use `-p loker-staging` for staging):

```bash
cd /opt/loker
docker compose -p loker-prod stop ai worker
```

This stops AI API features and queue processing; public web/API stay up (AI endpoints will fail). Check recent spend/usage read-only:

```bash
psql -h 127.0.0.1 -p 5433 -U loker_web_ro -d loker_app \
  -c "SELECT date_trunc('hour', created_at) AS hour, count(*), sum(cost_micros) AS cost_micros FROM app.llm_usage WHERE created_at > now() - interval '24 hours' GROUP BY 1 ORDER BY 1 DESC;"
```

To block spend beyond a stop:

1. Rotate/revoke the LLM provider key (see credential checklist below), then edit the host `.env` with an editor (mode `600`) to remove/replace `LLM_API_KEY`; never echo the value. Restarting without a valid key stops new calls.
2. Set `LLM_KILL_SWITCH=true` (or lower `LLM_SPEND_CAP_USD`) in the host env file (mode `600`) and restart `ai` + `worker`; see [`../security.md`](../security.md#guardrail-configuration) and [`../env-inventory.md`](../env-inventory.md). Verify `/healthz` still responds, `llm_usage` stops increasing, and `loker_abuse_events_total{guardrail="llm_kill_switch"}` increments.
3. Resume only after the owner sets/approves the budget: clear the kill switch/raise cap to a positive `LLM_SPEND_CAP_USD`, restart `ai` + `worker`, verify new usage rows and dashboard metrics (#4), and check queue backlog drains slowly.

## Leaked credential checklist

Assume any credential pasted into chat/issues/logs or committed publicly is compromised. Never repeat the value; work by variable name and host path from [`../env-inventory.md`](../env-inventory.md) and follow [`secrets.md`](secrets.md) for WAHA/RTSP/frigate-ha, TIA Algolia, GitHub, R2, OAuth, email, and history-cleanup specifics.

1. **Contain and identify:** note variable name, owning service, host path, and how it leaked (no value). If abuse is active, stop the affected service(s) with Compose on sumo-jkt or the ELT timer/unit on z6.
2. **Revoke/rotate at the source immediately:**
   - LLM/email/R2/Google/Tech in Asia: revoke old key/token in the provider console and create a new one.
   - Telegram bot: revoke via BotFather.
   - GitHub token/secret: revoke in GitHub settings; update Actions secret with `gh secret set "<NAME>" -R evanhfw/loker` (never pass a value in argv).
   - Postgres roles: rotate interactively on sumo-jkt as superuser; never put the password in a command argument:
     ```bash
     ssh sumo-jkt
     psql -p 5433 -d postgres -U postgres
     \password loker_api
     \q
     # Repeat the psql \password step for each affected role:
     # loker_ai, loker_web_ro, owner roles, and staging equivalents.
     ```
  - Session/magic-link secrets: generate a new random value, update host env with an editor (mode `600`), restart the owning service; this invalidates existing sessions/links as expected.
  - Email provider key / unsubscribe / webhook secrets: see [`../email.md`](../email.md). Set `EMAIL_LIVE_SEND=false` (or `EMAIL_PROVIDER=test`/`noop`) as the send kill switch, inspect `app.email_outbox`/`app.email_suppression` with host-local credentials, and never paste recipients, payloads, or tokens into issues/chat. Resend API key rotation: revoke in Resend dashboard, update host env (mode `600`), restart `worker`; webhook secret update also requires restarting `api`.
3. **Update host env files:** only the relevant mode `600` file (`/opt/loker*/.env`, owner migration env, `Z6_ELT_ENV`, Grafana env). Preserve permissions and never commit.
4. **Restart and verify:** restart owning Compose services (`docker compose -p loker-prod up -d <service>`/`restart`) or reload the z6 timer; verify health via [`deploy.md`](deploy.md), ELT next run, and that the old credential is rejected.
5. **Check for exposure:** run `gitleaks git --redact --verbose .` if available; inspect logs/traces for accidental use with the old value (do not copy secrets into issues); if a DB credential was exposed, consider terminating unknown sessions after rotation.
6. **History cleanup:** if a real credential was ever committed to a public or private repo, follow [#5](https://github.com/evanhfw/loker/issues/5) and [`secrets.md`](secrets.md) (backup, coordinate `git filter-repo`, force-push, verify old commits gone; keep `loker-pipeline` private until audited and keep `homelab-docker` scrubbed after commit `57f5964`). Rotating first is mandatory regardless of history cleanup.
7. **Record:** open/append to an incident issue with timeline, affected variable names, rotation confirmation, and follow-ups — zero secret values. Review whether dashboards/alerts (#4) need tuning; verify host env files with `python3 scripts/check_host_env.py --host sumo-jkt`/`--host z6` and confirm public repo/GitHub security checks with `scripts/github_security.sh --check evanhfw/loker`.
