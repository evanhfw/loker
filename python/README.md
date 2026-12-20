# Loker Python AI service

FastAPI service plus background worker, both deployed on sumo-jkt. The design uses a single Python codebase with two processes (API + worker) and LangGraph for chat/plan/refine workflows.

```bash
uv sync
uv run uvicorn loker_ai.main:app --host 127.0.0.1 --port 8080
uv run python -m loker_ai.worker
```

Endpoints: API exposes `GET /healthz`, `GET /api/v1/ai/ping`, Bank Profile chat routes (`POST /api/v1/ai/bank-profile/chat`, `POST /api/v1/ai/bank-profile/cancel`, `GET /api/v1/ai/bank-profile/history`), cover letter routes under `/api/v1/ai/cover-letters/*`, and `GET /metrics`; the worker exposes `/metrics` and `/healthz` on `WORKER_METRICS_PORT` (default `9100`) with heartbeat/queue metrics. Telemetry: OTLP/HTTP traces (`OTEL_EXPORTER_OTLP_ENDPOINT`), JSON logs correlated by `trace_id`, `AI_BASE_URL`/`GO_API_URL` propagation, and `LLM_SPEND_CAP_USD`. Queue schema and model-serving integration are tracked as GitHub issues; see [`../docs/observability.md`](../docs/observability.md). Secrets come from the host environment only; the worker/API database role uses `QUEUE_DATABASE_URL` against `loker_app` / `loker_app_staging` (see [`docs/database.md`](../docs/database.md)).

## Bank Profile chat (#21)

`loker_ai.bank_profile_service` + `bank_profile_graph` implement the Fact Interviewer/Editor LangGraph workflow used by the Bank Profile "Refine with AI" drawer. It loads approved facts/safe profile context through `loker_ai` grants, treats context as untrusted data, validates strict JSON proposals deterministically (evidence quotes, grounding, placeholders `[X]%` requiring explicit input, no duplicate/hallucinated facts), saves only pending `app.bank_profile_proposal` rows (deterministic IDs for idempotency), and supports LangGraph interrupt/resume, cancel and retry. Go API owns proposal approval/edit/discard and the only writes to `app.fact_bank_item`. LLM provider/model/base URL/key/timeout/cost/spend cap come from host env (`LLM_*`, `BANK_PROFILE_*`; see [`../docs/bank-profile-chat.md`](../docs/bank-profile-chat.md)). Raw chat messages, prompts, profile/CV fields, evidence quotes and model responses are never logged.

## Cover letter generation (#22)

`loker_ai.cover_letter` exposes a LangGraph workflow for
`POST /api/v1/ai/cover-letters/generate` (approved facts + target job/JD +
optional notes/tone/instructions), deterministic `POST /api/v1/ai/cover-letters/verify`,
and selectable-text PDF rendering via `POST /api/v1/ai/cover-letters/pdf`
(shared `loker_ai.document_render` template renderer). With `LLM_API_KEY` set it
calls an OpenAI-compatible chat completions provider (`LLM_BASE_URL`,
`LLM_MODEL`, optional token cost rates); without a key it uses a deterministic
fact-only template. Every sentence/claim is verified against approved facts:
unknown fact IDs, unsupported numbers/claims, and unclaimed sentences are
flagged and rejected (`422`). JD/facts/notes/previous drafts are wrapped as
untrusted prompt tags; kill switch, spend cap, and `COVER_LETTER_LIMIT` apply.
Raw JD/content/notes/prompts are never logged. See
[`../docs/cover-letter.md`](../docs/cover-letter.md) and fixture
`tests/fixtures/cover_letter_eval.json`.

## CV parsing worker (#19)

The worker consumes `app.queue_job` (`kind=cv_parse`, `FOR UPDATE SKIP LOCKED`), fetches CV bytes by object key from private R2, extracts text from PDF/DOCX (≤2 MB), sanitizes it, and writes **pending proposals** to `app.fact_proposal` with deterministic IDs/categories/snippets/confidence. It never writes `app.fact_bank_item` or auto-approves; Go API owns review/approval. Unsupported/corrupt/encrypted/oversized files fail clearly; transient errors retry with backoff; exhausted/permanent failures dead-letter with an alert; expired leases recover on restart; raw CV objects are deleted after successful parse when `CV_DELETE_RAW_AFTER_PARSE=true` (default). See [`../docs/cv-parsing.md`](../docs/cv-parsing.md) for the queue payload contract, env vars, metrics/spans (no raw bytes/PII), and the synthetic staging smoke test (`uv run python -m loker_ai.cv_smoke`).

```bash
cd python && uv sync --frozen
uv run ruff check . && uv run pytest -q
```

## Email outbox worker (#24)

Each worker tick also drains `app.email_outbox` (`FOR UPDATE SKIP LOCKED` with leases): it checks `app.email_suppression`, applies the per-minute send limiter, sends through Resend (`EMAIL_PROVIDER=resend`, `EMAIL_LIVE_SEND=true`, API key) or the local capture/test mailbox (`EMAIL_PROVIDER=test`, `EMAIL_CAPTURE_DIR`), reuses `idempotency_key` for retries, retries transient provider failures with exponential backoff, and marks exhausted/permanent failures `failed` with safe error codes. Outside production, live Resend sends are blocked unless the normalized recipient matches `EMAIL_TEST_RECIPIENT`. Digest building lives in `loker_ai.email_digest` (top 3–5 picks, signed no-login unsubscribe link, preference link, `List-Unsubscribe` headers). Metrics are `loker_email_sends_total{provider,template,status}` and `loker_email_send_duration_seconds`; logs/traces never include recipients, bodies, tokens, or provider secrets. See [`../docs/email.md`](../docs/email.md) for provider decision, DNS setup, staging mode, and the live verification checklist.

## Daily Picks worker (#23)

The worker runs one Daily Picks batch per WIB date at/after 08:00 (`Asia/Jakarta`, UTC+7), tracked in `app.daily_pick_run`. It reads verified public jobs through the Go API (`GO_API_URL`, paged `GET /v1/jobs?limit=100&offset=...`; raw JD never leaves Go/gold), loads each active user's preferences/profile/exclusions from `QUEUE_DATABASE_URL`, and ranks 5–8 picks (max 8) with explainable reasons (`SQL`/skill matches, target role, location/work mode, level). Ranking uses keyword/preference scores and blends local profile/job embedding cosine similarity from `loker_vectors` when available; missing/unreadable vectors or a missing profile vector gracefully fall back to keyword-only scoring. Dismissed jobs are excluded across days, applied jobs and recent picks within the 7-day TTL are excluded, min-salary/currency mismatches are filtered, company diversity caps at two per company unless needed to reach five, and duplicates are deduped by job key/cluster. Picks persist `pick_date`, `rank`, internal `score`, `reason`, `matched_skills`, `reason_details`, safe `job_snapshot`, and `expires_at` (now + 7 days); expiry cleanup deletes expired non-dismissed picks while keeping dismissed suppression rows. Each user's top 3–5 picks are enqueued into `app.email_outbox` via `enqueue_daily_picks_digest` (idempotent `digest:<user_id>:<pick_date>`); email/privacy behavior stays in [`docs/email.md`](../docs/email.md). The pipeline uses a LangGraph state graph, emits safe `daily_picks.run` spans and `loker_daily_picks_runs_total` metrics, and logs counts/status only. Go API endpoints (`GET /v1/me/daily-picks`, `/daily-picks/yesterday`, `/daily-picks/review`, `/daily-picks/{id}/viewed|dismiss|save`) expose the feed; see [`docs/daily-picks.md`](../docs/daily-picks.md).

Tests are pure/offline (mocked Go job client and fake repositories): `uv run pytest -q tests/test_daily_picks.py`. Live steps (host-only): apply migration `0009_daily_picks.sql` via owner env, deploy worker with `GO_API_URL` pointing at the internal Go API, seed preferences, and confirm `app.daily_pick_run` + `app.daily_pick` after 08:00 WIB.

For job consumers: public-safe job fields come from `gold.public_job`; raw JD text stays private in `gold.job_private` / `silver.job.description` and must never be copied into public fields. See [`docs/public-job-contract.md`](../docs/public-job-contract.md).

## Object storage and offsite backups (#26)

Private Cloudflare R2 access lives in `loker_ai.object_storage` (SigV4 presign
PUT/GET, validation, object keys `cvs|exports/{user_id}/{uuid}.{ext}`, in-memory
`test` mode default, `disabled` fail-closed mode, and `loker_storage_errors_total`
metrics), re-exported by `cv_storage`. Worker deletion + lifecycle/orphan cleanup
(`loker_ai.storage_maintenance`) and encrypted offsite backups (`loker_ai.offsite_backup`,
`age` + `pg_dump`) are documented in [`docs/object-storage.md`](../docs/object-storage.md)
and [`docs/runbooks/backup-restore.md`](../docs/runbooks/backup-restore.md). Run
`R2_STORAGE_MODE=live` only on hosts with scoped credentials; local/CI default is
safe in-memory test mode. Bucket CORS/lifecycle dry-run/apply/verify:
`uv run --frozen python -m loker_ai.r2_admin plan|apply|verify`. Staging smoke:
`APP_ENV=staging R2_STORAGE_MODE=live uv run --frozen python -m loker_ai.storage_smoke --confirm-staging`.
Never log or commit object keys, signed URLs, dumps, or credentials.

## Resume Studio AI (#20)

Endpoints (internal, called by Go API): `POST /api/v1/ai/resume/plan`, `POST /api/v1/ai/resume/draft`, `POST /api/v1/ai/resume/verify`, `POST /api/v1/ai/resume/render/html`, and `POST /api/v1/ai/resume/render/pdf`. LangGraph workflows produce a plan first, then a draft whose every bullet carries a `fact_id` from the approved fact bank; `resume_verifier.py` deterministically checks companies, dates, metrics/percentages, named entities, skills, and fact IDs (red blocks approval, yellow flags missing user input/placeholders). The JD is wrapped in `<untrusted_jd>` and treated as data; prompt instructions inside it are ignored. LLM retries/timeouts/costs are recorded in `app.llm_usage` via `PostgresUsageRepository`; `LLM_PROVIDER=mock` is deterministic offline for tests/local evals and never used when production config is missing. `resume_templates.py` is the tenant template layer; PDF rendering prefers WeasyPrint and falls back to bundled Typst so distroless containers avoid Chromium. The worker also consumes optional `resume_tailor` jobs (payload IDs only). Full contract, env names, live steps, and privacy notes: [`../docs/resume-studio.md`](../docs/resume-studio.md).

```bash
cd python && uv sync --frozen
uv run ruff check . && uv run pytest -q
uv run python -m loker_ai.resume_eval tests/fixtures/resume_studio_seed.json tests/fixtures/resume_studio_golden.json
```

Golden fixtures: `tests/fixtures/resume_studio_seed.json` + `resume_studio_golden.json` (fact-ID preservation and no fabricated claims/forbidden metrics).
