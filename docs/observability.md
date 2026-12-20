# Observability

All Loker services emit OpenTelemetry traces to Alloy, Prometheus metrics on
`/metrics`, and one JSON log object per line to stdout. Alloy forwards traces to
Tempo; logs are parsed for Loki labels and trace correlation; Prometheus scrapes
the `/metrics` endpoints.

## Pipeline

| Stage | Endpoint / location | Notes |
| --- | --- | --- |
| OTLP HTTP (apps → Alloy) | `http://100.105.109.12:4318` (`/v1/traces` appended) | Default `OTEL_EXPORTER_OTLP_ENDPOINT` |
| OTLP gRPC (apps → Alloy) | `100.105.109.12:4317` | Supported by Alloy; apps use HTTP |
| Alloy → Tempo | loopback `4327`/`4328` | Existing host config |
| Tempo UI/API | `127.0.0.1:3320` | Grafana datasource `tempo` |
| Metrics scrape | each service's `/metrics` | Grafana/Prometheus datasource `prometheus` |
| Logs | Docker stdout JSON → Alloy → Loki | Grafana datasource `loki` |

Service names (resource `service.name`, JSON log `service`, and Prometheus
`service` label):

| Service | Default name | Metrics endpoint | Notes |
| --- | --- | --- | --- |
| Astro public web | `loker-web` | `:4321/metrics` | Server OTel middleware; `/api/status` calls Go with trace context |
| SvelteKit app | `loker-app` | `:3000/metrics` | Server OTel `handle` hook; `handleError` logs safe error type only |
| Go API | `loker-api` | `:8080/metrics` | HTTP server/client spans, W3C propagation, `otelpgx` Postgres query spans, `GET /readyz` runs `SELECT 1` |
| Python AI API | `loker-ai` | `:8080/metrics` | FastAPI instrumentation, `httpx`/`psycopg` instrumentation, Go client propagates W3C context |
| Python worker | `loker-worker` | `:9100/metrics` | Heartbeat gauge, queue probe, `worker.poll`/`queue.probe`/`job.process`/`cv.*` spans; CV parse/dead-letter metrics (no raw CV/PII) |

Smoke path: `web` request middleware starts a server span and propagates
`traceparent` through `GET /api/status` → Go `GET /api/v1/status` → AI
`GET /api/v1/ai/ping`. All three services attach `trace_id`/`span_id` to their
JSON logs so Loki can be filtered by trace ID.

## Environment variables

| Variable | Used by | Purpose |
| --- | --- | --- |
| `APP_ENV` | all | Normalized to `development`, `staging`, `production`, or `test`; used as `env` label / `deployment.environment.name` |
| `APP_VERSION` | all | `version` in logs and `service.version` in traces (`SERVICE_VERSION` also accepted) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | all | Base OTLP/HTTP URL, e.g. `http://100.105.109.12:4318`; `/v1/traces` is appended |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | all | Per-signal full URL override (no path appended) |
| `OTEL_SDK_DISABLED` | all | `true` disables trace exporters cleanly |
| `OTEL_TRACES_EXPORTER` | all | `none` also disables trace exporters |
| `OTEL_SERVICE_NAME` | all | Optional override; normally leave unset so each service keeps its `loker-*` name |
| `AI_BASE_URL` | Go API | Python AI base URL for `/api/v1/status` |
| `R2_STORAGE_MODE`, `R2_SIGNED_URL_TTL_SECONDS` | Go API + Python worker/AI | Private R2 mode (`test` default, `live` staging/prod, `disabled` fail closed) and short presigned URL TTL (30..900s; default 300); see [`object-storage.md`](object-storage.md) |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT` | Go API + Python worker/AI | Scoped runtime R2 credentials for CV/exports buckets (host-local mode `600`); storage errors emit `loker_storage_errors_total` without secrets |
| `GO_API_URL` | web, Python AI/worker | Go API base URL for server-side calls and worker Daily Picks public-job paging; tracing headers are injected |
| `DATABASE_URL` | Go API | Postgres DSN; enables query spans and connection gauges |
| `QUEUE_DATABASE_URL` / `DATABASE_URL` | Python worker | Postgres DSN for the queue probe (`QUEUE_DATABASE_URL` preferred) |
| `QUEUE_TABLE` | Python worker | Queue table for depth/age probe, default `app.queue_job` (expects `status`, `created_at`) |
 | `WORKER_METRICS_PORT` / `WORKER_METRICS_HOST` | Python worker | Worker `/metrics` + `/healthz` listener, defaults `9100` / `0.0.0.0` |
 | `WORKER_POLL_INTERVAL_SECONDS` | Python worker | Heartbeat/queue probe interval, default `30` |
 | `CV_PARSER_VERSION`, `CV_DELETE_RAW_AFTER_PARSE`, `WORKER_LEASE_SECONDS`, `WORKER_RETRY_BASE_SECONDS`, `WORKER_RETRY_MAX_SECONDS`, `WORKER_MAX_JOBS_PER_TICK`, `WORKER_ALERT_WEBHOOK_URL` | Python worker | CV parse/retention/retry/dead-letter alert config ([`cv-parsing.md`](cv-parsing.md), [`env-inventory.md`](env-inventory.md)) |
 | `LLM_SPEND_CAP_USD` | Python AI/worker | Daily `app.llm_usage` spend cap and 80% alert threshold; `0`/unset disables cap and enforcement |
| `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_INPUT_COST_PER_MILLION_USD`, `LLM_OUTPUT_COST_PER_MILLION_USD` | Python AI API (#21/#22) | Bank Profile chat and cover letter LLM provider/config, bounds and cost rates (`LLM_INPUT_COST_PER_MILLION`/`LLM_OUTPUT_COST_PER_MILLION` accepted as cover letter aliases); host env only; see [`bank-profile-chat.md`](bank-profile-chat.md), [`cover-letter.md`](cover-letter.md), and [`env-inventory.md`](env-inventory.md) |
| `BANK_PROFILE_MAX_*`, `BANK_PROFILE_HISTORY_LIMIT` | Python AI API (#21) | Bank Profile chat input/context/proposal/interrupt/history guardrail bounds; see [`bank-profile-chat.md`](bank-profile-chat.md) |
 | `EMAIL_*` (`EMAIL_PROVIDER`, `EMAIL_LIVE_SEND`, `EMAIL_FROM`, `EMAIL_PROVIDER_API_KEY`, `EMAIL_TEST_RECIPIENT`, `EMAIL_CAPTURE_DIR`, `EMAIL_RATE_LIMIT_PER_MINUTE`, `EMAIL_MAX_PER_TICK`, `EMAIL_RETRY_*`, `EMAIL_UNSUBSCRIBE_*`, `EMAIL_WEBHOOK_SECRET`) | Python worker + Go API email routes | Provider/capture/retry/unsubscribe/webhook configuration; see [`email.md`](email.md) and [`env-inventory.md`](env-inventory.md) |

### Local / dev disable

Exporters are off by default when `OTEL_EXPORTER_OTLP_ENDPOINT` is empty. To
explicitly disable while keeping an endpoint in the environment, set
`OTEL_SDK_DISABLED=true` or `OTEL_TRACES_EXPORTER=none`. Metrics and structured
JSON logs continue to work and no network export is attempted.

## Labels, metrics, and correlation

- **Loki labels** (low cardinality): `service=loker-{web,app,api,ai,worker}` and
  `env=development|staging|production|test`. `trace_id`/`span_id` are kept as
  structured metadata by the Alloy pipeline in `observability/alloy/loker-logs.alloy`.
- **Prometheus**: every custom metric includes `service` and `env` labels.
  Metric catalog:
  - `loker_http_requests_total{method,route,status}` and
    `loker_http_request_duration_seconds{method,route}` (Go, Python API, web, app)
  - `loker_db_connections_{open,in_use,idle,max}` (Go API)
  - `loker_queue_depth{queue,state}` (`pending`, `processing`, `dead`) and
    `loker_queue_oldest_age_seconds{queue}` (worker)
  - `loker_worker_heartbeat_timestamp_seconds`, `loker_worker_jobs_total{job_kind,status}`,
    `loker_worker_job_duration_seconds{job_kind}`,
    `loker_worker_dead_letters_total{job_kind}`,
    `loker_worker_queue_wait_seconds{job_kind}` (worker)
  - `loker_cv_parse_total{status}` (`success`, `duplicate`, `failure`) and
    `loker_cv_parse_duration_seconds` (worker CV parsing, metadata only)
  - `loker_email_sends_total{provider,template,status}` (`sent`, `retry`,
    `failed`, `suppressed`, `rate_limited`) and
    `loker_email_send_duration_seconds{provider,template}` (worker email
    outbox delivery; no recipients/tokens/bodies)
  - `loker_storage_errors_total{operation,code}` (Go API and Python worker/AI;
    safe operation/error codes only, never object keys, signed URLs, or bytes)
  - `loker_daily_picks_runs_total{status}` (`ok`, `failed`) (worker Daily Picks
    batch; counts only)
  - `loker_llm_calls_total{model,status}`, `loker_llm_tokens_total{model,token_type}`,
    `loker_llm_call_duration_seconds{model}`, `loker_llm_cost_usd_total{model}`,
    `loker_llm_spend_cap_usd`, `loker_ai_guardrails_total{guardrail,outcome}`,
    `loker_bank_profile_chat_turns_total{status}` (Python AI; status includes `interrupted`,
    `completed`, `canceled`, `capped`; guardrail outcomes `blocked`/`asked`)
  - `loker_abuse_events_total{guardrail,outcome}` (Go API + Python AI; safe labels
    such as `cv_upload`/`rate_limited`, `cover_letter`/`rate_limited`,
    `llm_kill_switch`/`blocked`, `llm_spend_cap`/`exceeded`,
    `llm_user_quota`/`quota_exceeded`; never PII)
  - ELT freshness (`loker-pipeline metrics`, optional textfile via `LOKER_ELT_METRICS_PATH`):
    `loker_elt_jobs_total{status}`, `loker_elt_closed_total`, `loker_elt_stale_ratio`,
    `loker_elt_public_active`, `loker_elt_expired_active`, `loker_elt_sweep_closed_total`,
    `loker_elt_sweep_failures_total`, `loker_elt_sweep_requests_total`,
    `loker_elt_sweep_budget_used{source}`, `loker_elt_sweep_budget_limit{source}`.
    ELT Telegram alerts also emit `sweep_failures` (failed/transient sweep threshold),
    `closed_spike` (mass closure), and `stale_ratio_high` (≥50% stale of active+stale, ≥20 jobs)
    into `ops.alert_log` with dedupe.
- **Trace attributes**: `service.name`, `service.version`,
  `deployment.environment.name`; HTTP spans use method/route/status only.
  Worker CV spans (`worker.poll`, `job.process`, `cv.fetch`, `cv.extract`,
  `cv.proposals`, `cv.raw_delete`) carry safe ids/counts only — never CV bytes,
  object keys, file names, extracted text, snippets, or contact PII. See
  [`cv-parsing.md`](cv-parsing.md). Email send spans (`email.send`) carry
  template/attempt/status only; audit logs omit recipients, bodies, tokens,
  links, API keys and webhook secrets. `daily_picks.run` carries the WIB date
  and count/status attributes only; no job titles, preferences, or user emails.
  Bank Profile chat LLM spans (`llm.call`) carry model/operation/token/cost/duration
  only and guardrail logs carry only `guardrail` code + `outcome` — never prompts,
  chat messages, profile/CV fields, evidence quotes or model responses. See
  [`bank-profile-chat.md`](bank-profile-chat.md).
- **Log fields**: `time`, `level`, `msg`, `service`, `env`, `version`,
  `trace_id`, `span_id`, plus allowlisted safe fields (method, route, status,
  duration, error type, safe identifiers, `claims_flagged`, `guardrail`/`outcome`).
  Cover letter endpoints (`/api/v1/ai/cover-letters/*`) emit `llm.call` spans and
  LLM usage metrics with model/token/cost only; raw JD, notes, prompts, letter
  content, and claims are never logged or added to spans.
- **Redaction helpers**: Go `go/internal/telemetry/redact.go`, Python
  `python/src/loker_ai/redaction.py`, web `web/src/lib/server/redaction.ts`,
  and app `app/src/lib/server/redaction.ts` drop sensitive keys and redact
  emails/bearer tokens/API-key forms in log messages and string fields before
  writing JSON. See [`security.md`](security.md#security-checklist-staging-sign-off)
  for the telemetry PII review checklist.

### No PII or secrets in telemetry

- Query strings, request/response bodies, cookies, auth headers, CV/profile
  content, prompts, and model responses are never recorded in spans, metrics, or
  logs.
- Python ASGI server spans redact query strings, client IPs, and user agents via
  `sanitize_server_span` (`loker_ai.telemetry`); Go SQL spans record no
  parameters; HTTP clients only set method/host/path/status attributes.
- Loggers accept only safelisted fields; exception messages/tracebacks are not
  logged, only the exception type.

## Dashboard, alerts, and provisioning

All files are committed under [`observability/`](../observability/):

- **Grafana dashboard `Loker`**: `observability/grafana/dashboards/loker.json`
  with API latency/errors, queue health, AI calls/tokens/latency, web requests,
  DB connections, worker heartbeat age, and an `env` variable.
- **Grafana ELT data-quality dashboard**: `observability/grafana/dashboards/loker-pipeline.json`
  (uid `loker-pipeline`, Postgres datasource `loker`, refresh 5m, default range 30d)
  with description coverage baseline (`gold.jd_coverage`) and trend
  (`ops.jd_coverage_snapshot`), status mix (`gold.job_freshness` including
  `stale_jobs`), duplicate clusters (`gold.job_cluster` size > 1), and source yield
  trend/summary (`gold.source_yield`, `gold.source_quality`). Copy it to the host
  dashboard path alongside `loker.json`; provision the `loker` Postgres datasource
  as the read-only `loker_web` role (no app DB access, no raw JD).
- **ELT data-quality alerts** (exception-only Telegram via `loker-pipeline check-alerts`
  and `ops.alert_log`): `jd_coverage_low` (<95% eligible, override
  `LOKER_JD_COVERAGE_TARGET`), `jd_coverage_drop` (≥5pp drop vs latest snapshot,
  denominator ≥5), and `source_yield_drop` (per-source parsed yield drops ≥50%
  vs trailing 7-day baseline, baseline ≥5 parsed; trailing windows smooth weekday
  rotation). Coverage and yield alerts are deduped via `ops.alert_log`.
  Baseline snapshot (19 Dec 2026): eligible coverage 291/493, active description
  coverage 1.172/3.266; dashboard tables show current baseline after each refresh.
- **Grafana provisioning**: `observability/grafana/provisioning/dashboards/loker.yaml`
  (file provider path `/var/lib/grafana/dashboards/loker`).
 - **Prometheus alerts**: `observability/prometheus/rules/loker-alerts.yml` —
  `LokerServiceDown` (scrape down 2m), `LokerHigh5xxRate` (>5% for 5m),
  `LokerQueueBacklog` (pending >100 for 10m), `LokerDeadLetterJobs`
  (dead-letter counter increase over 10m), `LokerStorageErrors` (any storage
  error increase over 10m), `LokerLLMSpendNearCap` (>80% cap for 10m),
  `LokerEmailFailures` (final failed email sends increase over 10m).
- **Prometheus scrape example**: `observability/prometheus/scrape-loker.yml`.
- **Promtool alert test**: `observability/prometheus/tests/loker-alerts.test.yml`
  proves the alert expressions fire and stay quiet in a controlled test:
  ```bash
  promtool check rules observability/prometheus/rules/loker-alerts.yml
  promtool test rules observability/prometheus/tests/loker-alerts.test.yml
  ```
- **Alloy log parsing**: `observability/alloy/loker-logs.alloy` (merge the
  `loki.process` block into the existing log pipeline).

On sumo-jkt (host-local deployment, mode 600 env files): copy the dashboard
JSON to `/var/lib/grafana/dashboards/loker/loker.json` and the provisioning
YAML to `/etc/grafana/provisioning/dashboards/loker.yaml` (or mount them);
include `loker-alerts.yml` in Prometheus `rule_files`; merge
`scrape-loker.yml` and `loker-logs.alloy` into the existing Prometheus/Alloy
configs. Use `APP_ENV=staging` and `APP_ENV=production` per deployment so
labels distinguish environments.

## Smoke verification

With local ports (Go API `8081`, Python AI `8082`, web `4321`, worker metrics
`9100`) and exporters pointing at Alloy (or a local OTLP test receiver):

```bash
# Python AI
cd python && uv run uvicorn loker_ai.main:app --host 127.0.0.1 --port 8082

# Go API (traces to Python, optional DB readiness/spans)
cd go && PORT=8081 AI_BASE_URL=http://127.0.0.1:8082 go run ./cmd/api

# Web status proxy → Go → Python
cd web && GO_API_URL=http://127.0.0.1:8081 bun run dev

curl -s -H 'traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01' \
  http://127.0.0.1:4321/api/status
curl -s http://127.0.0.1:4321/metrics | grep loker_http_requests_total

# Worker heartbeat/queue metrics and smoke span
cd python && uv run python -m loker_ai.worker
curl -s http://127.0.0.1:9100/metrics | grep loker_worker_heartbeat_timestamp_seconds
```

A request through web → Go → Python should appear in Tempo as one trace with
child spans for each service and matching `trace_id` fields in the JSON logs in
Loki. Staging and production are distinguished by the `env` label on all three
signals; never run both environments with the same `APP_ENV`.
