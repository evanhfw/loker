# Observability

Monitoring stack on **sumo-jkt** (`100.105.109.12`): Grafana, Prometheus, Loki, Alloy, and Tempo. Application OTel instrumentation is tracked in [#4](https://github.com/evanhfw/loker/issues/4); existing ELT monitoring lives in Grafana and on z6. PII/CV content, tokens, and raw user data must never be sent to traces, metrics, or logs ([#25](https://github.com/evanhfw/loker/issues/25)).

## URLs, ports, and datasources

| Component | Where to reach it | Notes |
| --- | --- | --- |
| Grafana | `https://grafana.ehw.my.id` | Datasources: `prometheus`, `loki`, `tempo`, and `loker` (Postgres). Account credentials live on the host; never write them in docs or issues. |
| Tempo UI/API | `http://127.0.0.1:3320` on sumo-jkt | Loopback only. From a workstation: `ssh -N -L 3320:127.0.0.1:3320 sumo-jkt`, then `curl -fsS http://127.0.0.1:3320/ready` or open `http://127.0.0.1:3320` in the browser. Datasource `tempo` in Grafana. |
| Prometheus | No public URL; use Grafana datasource `prometheus` | Sumo-jkt loopback mapping is host-managed; find it with `docker ps --format '{{.Names}} {{.Ports}}'` on sumo-jkt (commonly `127.0.0.1:9090`). Tunnel if needed: `ssh -N -L 9090:127.0.0.1:9090 sumo-jkt`. |
| Loki | No public URL; use Grafana datasource `loki` | Same loopback-only rule on sumo-jkt (commonly `127.0.0.1:3100`). Query via Grafana Explore; tunnel only when using the API directly. |
| Alloy OTLP receiver (apps → Alloy) | `100.105.109.12:4317` (gRPC), `100.105.109.12:4318` (HTTP) | Apps set `OTEL_EXPORTER_OTLP_ENDPOINT=http://100.105.109.12:4318` for HTTP OTLP. Tailnet/LAN only; never expose publicly. |
| Tempo OTLP receiver (Alloy → Tempo) | `127.0.0.1:4327` (gRPC), `127.0.0.1:4328` (HTTP) on sumo-jkt | Internal loopback endpoints; apps do not send directly to Tempo. |

App-side env names are listed in [`../env-inventory.md`](../env-inventory.md): `OTEL_EXPORTER_OTLP_ENDPOINT` and per-service `OTEL_SERVICE_NAME` (services must be distinguishable, e.g. web/app/api/ai/worker labels matching #4's `service=loker-*`, `env=staging|production`). For local development/CI, disable export cleanly with `OTEL_SDK_DISABLED=true` instead of leaving empty exporters running.

ELT Grafana datasource `loker` reaches Postgres through the reverse tunnel unit `loker-pg-tunnel.service` on z6 (sumo-jkt `127.0.0.1:5433` → z6 `127.0.0.1:5432`). If the ELT dashboard panels are empty, check on z6:

```bash
systemctl --user status loker-pg-tunnel.service
```

## Dashboards and alerts

- **Existing ELT dashboard:** Grafana folder `Apps`, dashboard `Loker · Pipeline (bronze/silver/gold)`, datasource `loker` (13 panels). Alert rules for ELT (3 rules) and their Telegram exception alerts are configured with the dashboard stack.
- **Planned app dashboard:** [#4](https://github.com/evanhfw/loker/issues/4) defines the `Loker` dashboard (API latency/errors, queue depth/age, AI calls/tokens/latency, web requests, DB connections) and alert rules for service down, 5xx, queue backlog above threshold, and LLM spend near cap. Until that issue lands, app services are skeletons with `/healthz` only; use host health checks and container logs.
- **Where provisioning lives:** Grafana provisioning files are host-local at `/home/ubuntu/docker/monitoring/grafana/` on sumo-jkt, synced from `~/docker/monitoring/grafana/` (outside this monorepo) by rsync, per [`../../elt/README.md`](../../elt/README.md). Update the source provisioning files and rsync; do not only edit a panel in the UI. When #4 adds committed app dashboards/alerts, link their repo path here and in that issue.
- **Alert checks:** Grafana → Alerting → Alert rules shows firing state and history. Do not trigger test alerts against production; use staging and coordinate with the owner. ELT pipeline alerts are exception-only via `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` (z6 host env) and are recorded in `ops.alert_log`; thresholds are documented in [`../../elt/README.md`](../../elt/README.md).

## Check traces, logs, and metrics

### Traces (Tempo)

1. Open Grafana (`https://grafana.ehw.my.id`) → Explore → datasource `tempo`.
2. Search by service name (for example `loker-api`, `loker-web`, `loker-app`, `loker-ai`, `loker-worker` once #4 instruments them), environment (`staging` / `production`), or a trace ID from an error/log line.
3. A healthy request through web/app → Go API → Python AI shows connected spans sharing one trace ID; propagation uses W3C trace context (`traceparent`). Spans must not contain CV text, emails, tokens, or raw JD/PII.
4. To query Tempo directly, use the SSH tunnel above and its HTTP API (`/api/search`, `/api/traces/<trace-id>`); check `curl -fsS http://127.0.0.1:3320/ready` first.

### Logs (Loki and host logs)

In Grafana → Explore → datasource `loki`, query the labels agreed in #4 (for example `{service="loker-api", env="staging"}` and `{env="production"} |= "error"`). Label names/values become final with #4 instrumentation; if a label query is empty, check the service's container logs directly:

```bash
ssh sumo-jkt
cd /opt/loker-staging
docker compose -p loker-staging logs --since 15m --tail=200 web app api ai worker

cd /opt/loker
docker compose -p loker-prod logs --since 15m --tail=200 web app api ai worker
```

Telemetry review for #25: after staging smoke traffic with synthetic data, query
Loki/Tempo for the test user's email, session token, CV text, and R2 object keys;
expected result is zero matches. Go/Python/web/app log redaction helpers and
allowlisted fields must keep `loker_abuse_events_total` labels to safe guardrail
and outcome names only. See [`../security.md`](../security.md) for the staging
checklist sign-off.

ELT logs are systemd user units on z6 (monorepo path `/home/evan/developer/personal/loker/elt`):

```bash
ssh z6
journalctl --user -u loker-nightly.service -n 100 --no-pager
journalctl --user -u loker-enrich.service -n 100 --no-pager
```

Never paste raw logs containing tokens, emails, CVs, or other user data into issues/chat; redact before sharing.

### Metrics (Prometheus / Postgres)

Use Grafana dashboards (folder `Apps`) rather than ad-hoc queries once #4 adds app panels. Prometheus datasource `prometheus` backs request rate/errors/latency, queue depth/age, LLM calls/tokens/cost, and worker heartbeat panels. Datasource `loker` shows ELT pipeline/Postgres data; check `pg_stat_activity` health from the host when diagnosing saturation (see [`incidents.md`](incidents.md)).

## Quick checks

```bash
# From a workstation: open tunnels for Tempo/Prometheus/Loki (adjust loopback ports if host mapping differs)
ssh -N -L 3320:127.0.0.1:3320 -L 9090:127.0.0.1:9090 -L 3100:127.0.0.1:3100 sumo-jkt

# In another terminal (loopback on the tunneled workstation)
curl -fsS http://127.0.0.1:3320/ready
curl -fsS http://127.0.0.1:9090/-/ready
curl -fsS http://127.0.0.1:3100/ready
```

Related: [`deploy.md`](deploy.md), [`incidents.md`](incidents.md), [`../architecture.md`](../architecture.md), issues [#4](https://github.com/evanhfw/loker/issues/4), [#12](https://github.com/evanhfw/loker/issues/12), [#19](https://github.com/evanhfw/loker/issues/19), [#25](https://github.com/evanhfw/loker/issues/25).
