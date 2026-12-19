# Loker Python AI service

FastAPI service plus background worker, both deployed on sumo-jkt. The design uses a single Python codebase with two processes (API + worker) and LangGraph for chat/plan/refine workflows.

```bash
uv sync
uv run uvicorn loker_ai.main:app --host 127.0.0.1 --port 8080
uv run python -m loker_ai.worker
```

Endpoints: API exposes `GET /healthz`, `GET /api/v1/ai/ping`, and `GET /metrics`; the worker exposes `/metrics` and `/healthz` on `WORKER_METRICS_PORT` (default `9100`) with heartbeat/queue metrics. Telemetry: OTLP/HTTP traces (`OTEL_EXPORTER_OTLP_ENDPOINT`), JSON logs correlated by `trace_id`, `AI_BASE_URL`/`GO_API_URL` propagation, and `LLM_SPEND_CAP_USD`. Queue schema, Graph workflows and model-serving integration are tracked as GitHub issues; see [`../docs/observability.md`](../docs/observability.md). Secrets come from the host environment only; the worker/API database role uses `QUEUE_DATABASE_URL` against `loker_app` / `loker_app_staging` (see [`docs/database.md`](../docs/database.md)).

## CV parsing worker (#19)

The worker consumes `app.queue_job` (`kind=cv_parse`, `FOR UPDATE SKIP LOCKED`), fetches CV bytes by object key from private R2, extracts text from PDF/DOCX (≤2 MB), sanitizes it, and writes **pending proposals** to `app.fact_proposal` with deterministic IDs/categories/snippets/confidence. It never writes `app.fact_bank_item` or auto-approves; Go API owns review/approval. Unsupported/corrupt/encrypted/oversized files fail clearly; transient errors retry with backoff; exhausted/permanent failures dead-letter with an alert; expired leases recover on restart; raw CV objects are deleted after successful parse when `CV_DELETE_RAW_AFTER_PARSE=true` (default). See [`../docs/cv-parsing.md`](../docs/cv-parsing.md) for the queue payload contract, env vars, metrics/spans (no raw bytes/PII), and the synthetic staging smoke test (`uv run python -m loker_ai.cv_smoke`).

```bash
cd python && uv sync --frozen
uv run ruff check . && uv run pytest -q
```

For job consumers: public-safe job fields come from `gold.public_job`; raw JD text stays private in `gold.job_private` / `silver.job.description` and must never be copied into public fields. See [`docs/public-job-contract.md`](../docs/public-job-contract.md).
