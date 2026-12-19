# Loker Python AI service

FastAPI service plus background worker, both deployed on sumo-jkt. The design uses a single Python codebase with two processes (API + worker) and LangGraph for chat/plan/refine workflows.

```bash
uv sync
uv run uvicorn loker_ai.main:app --host 127.0.0.1 --port 8080
uv run python -m loker_ai.worker
```

Endpoints: API exposes `GET /healthz`, `GET /api/v1/ai/ping`, and `GET /metrics`; the worker exposes `/metrics` and `/healthz` on `WORKER_METRICS_PORT` (default `9100`) with heartbeat/queue metrics. Telemetry: OTLP/HTTP traces (`OTEL_EXPORTER_OTLP_ENDPOINT`), JSON logs correlated by `trace_id`, `AI_BASE_URL`/`GO_API_URL` propagation, and `LLM_SPEND_CAP_USD`. Queue schema, Graph workflows and model-serving integration are tracked as GitHub issues; see [`../docs/observability.md`](../docs/observability.md). Secrets come from the host environment only; the worker/API database role uses `QUEUE_DATABASE_URL` against `loker_app` / `loker_app_staging` (see [`docs/database.md`](../docs/database.md)).

For job consumers: public-safe job fields come from `gold.public_job`; raw JD text stays private in `gold.job_private` / `silver.job.description` and must never be copied into public fields. See [`docs/public-job-contract.md`](../docs/public-job-contract.md).
