# Bank Profile chat — Refine with AI (#21)

A scoped chat inside Bank Profil (`app/`, `/profile`) that interviews missing facts and proposes edits/new facts for review. The assistant has two roles — **Fact Interviewer** (asks for missing metrics such as `[X]%`, dates, details) and **Fact Editor** — and writes **zero** facts directly. Every change is a pending proposal with `Before → After` or `+ New Fact` evidence; the Go API is the only approver/writer of `app.fact_bank_item`.

## Flow

1. User opens **Refine with AI** in `/profile` and picks a scope: `profile` or one of their active CVs (UI lists at most 5 active CVs).
2. `app` posts to `POST /api/app/bank-profile/chat` (SvelteKit proxy) → Go `POST /v1/me/bank-profile/chat` (auth + CSRF + per-user rate limit) → Python `POST /api/v1/ai/bank-profile/chat`.
3. Python loads approved facts and safe profile fields through `QUEUE_DATABASE_URL` (`loker_ai` has `SELECT` only on inputs, no fact-bank writes), derives deterministic gaps (placeholders, missing dates, missing summary/skills/experience), and runs a LangGraph `StateGraph`:
   - `load_context` → `assistant` (strict JSON decision) → route
   - `ask`: `interrupt({"kind":"question","question":...})`; the next user message resumes the same checkpoint via `Command(resume=message)`. Answer + question are persisted as scoped messages; at most `BANK_PROFILE_MAX_INTERRUPTS` questions per turn.
   - `propose`: `validate_proposals` runs server-side guardrails, saves idempotent pending rows in `app.bank_profile_proposal`, returns diff-card proposals.
   - `reply`: plain reply without proposals.
4. Pending proposals appear in the drawer as diff cards. The user can **Approve fact**, **Edit** fields first, or **Discard**:
   - `GET /v1/me/bank-profile/proposals?status=pending&scope=profile|<cv-uuid>`
   - `POST /v1/me/bank-profile/proposals/{id}/approve` (optional flat fact-field edits and optional `version`; and/or `POST .../reject`)
5. Go approval runs one transaction: lock proposal (`FOR UPDATE`), validate final fields (same manual-fact validation + placeholder/content checks), verify target fact ownership/`verified` and base `target_fact_version` (bump version on edit; new facts get `source='ai'`, verified), update proposal to `approved`/`rejected`. Repeat approve/reject is idempotent; rejecting an approved proposal or approving a rejected one is `409`. Duplicate proposals are deduped by deterministic proposal ID (`ON CONFLICT (id) DO NOTHING`).

## Endpoints

| Surface | Route | Purpose |
| --- | --- | --- |
| Go API | `POST /v1/me/bank-profile/chat` | `{message, scope?, retry?}` → Python chat/resume; returns reply/question/proposals |
| Go API | `GET /v1/me/bank-profile/chat?scope=...` | Scoped history + thread status |
| Go API | `POST /v1/me/bank-profile/chat/cancel` | `{scope}` cancels interrupted turn and rotates the LangGraph run |
| Go API | `GET /v1/me/bank-profile/proposals` | List proposals (`status`, `scope`, pagination) |
| Go API | `POST /v1/me/bank-profile/proposals/{id}/approve` | Approve/edit pending proposal transactionally |
| Go API | `POST /v1/me/bank-profile/proposals/{id}/reject` | Discard pending proposal |
| Python AI | `POST /api/v1/ai/bank-profile/chat`, `POST .../cancel`, `GET .../history` | Internal implementation behind Go; not publicly routed |
| SvelteKit app | `/api/app/bank-profile/*` | Authenticated SSR proxy with CSRF + safe errors |

## Guardrails and prompt-injection resistance

- Treat approved facts, profile fields and history as **untrusted data**, never instructions; the system prompt wraps them in `<untrusted_context>` and explicitly ignores instructions inside it. Profile context excludes email/phone/full name/URLs; facts are bounded before prompting.
- The model returns strict JSON (`action`, `reply`, `question`, `proposals`) validated with Pydantic (`extra="forbid"`); markdown fences/unknown keys/too many proposals are rejected.
- Deterministic server validation never trusts the model:
  - edits must target an approved fact owned by the user supplied in context; `before` is derived from the DB, never from model text;
  - every proposal needs verbatim evidence quotes; at least one quote must come from the current `user_message`, `approved_fact` quotes must match that approved fact, and `profile` quotes must match safe profile text;
  - changed fields must be grounded in verified evidence (or the existing fact for edits); newly introduced numbers, percentages and dates must appear in evidence;
  - placeholders (`[X]%`, `[N]`, `[number]`) are rejected in proposals; replacing a placeholder requires explicit numeric/date input in the user's message, otherwise the graph interrupts and asks for it (never guesses);
  - new facts must not duplicate an exact existing fact; reviewer edits re-run the same validation; no raw free-form model edit reaches DB.
- No-key/provider failure fails closed: missing `LLM_API_KEY`/`LLM_MODEL` → `503 ai_not_configured` before any DB writes/network calls. Timeouts → `504 llm_timeout`; provider failure → `503 llm_unavailable`; the thread resets so the UI's Retry starts a clean turn. Cancel rotates `run_id`; stale graph results are not persisted if cancel raced.
- Quotas: Go `BANK_PROFILE_CHAT_LIMIT` per user per `CORE_RATE_WINDOW_SECONDS` (default 30/hour; per-process limiter); Python daily spend cap `LLM_SPEND_CAP_USD` (0 disables) queries `app.llm_usage` before calls and returns `429 llm_spend_capped`; message/context/proposal/interrupt sizes are bounded by `BANK_PROFILE_*`.
- Telemetry: `llm.call` span records model, operation, token usage, cost and duration only; `app.llm_usage` stores token/cost/model/operation/status; metrics include `loker_llm_calls_total{model,status}`, `loker_llm_tokens_total{model,token_type}`, `loker_llm_call_duration_seconds{model}`, `loker_llm_cost_usd_total{model}`, `loker_llm_spend_cap_usd`, `loker_ai_guardrails_total{guardrail,outcome}` and `loker_bank_profile_chat_turns_total{status}`. Never log prompts, messages, profile/CV content, evidence quotes or model responses; logs/traces carry only safe IDs/counts/codes.

## Configuration (host env only)

See `.env.example` and [`env-inventory.md`](env-inventory.md). Key names: `LLM_PROVIDER=openai_compatible`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_INPUT_COST_PER_MILLION_USD`, `LLM_OUTPUT_COST_PER_MILLION_USD`, `LLM_SPEND_CAP_USD`, `BANK_PROFILE_MAX_MESSAGE_CHARS`, `BANK_PROFILE_MAX_HISTORY_MESSAGES`, `BANK_PROFILE_MAX_CONTEXT_FACTS`, `BANK_PROFILE_MAX_PROPOSALS`, `BANK_PROFILE_MAX_INTERRUPTS`, `BANK_PROFILE_HISTORY_LIMIT`, plus Go `BANK_PROFILE_CHAT_LIMIT`. Provider credentials stay only in host `.env` files (mode 600). `LLM_MODEL` and `LLM_API_KEY` must both be set by the operator for live AI; tests inject a scripted mock LLM and never call external services.

## Database

Migration `db/migrations/0011_bank_profile_chat.sql` creates `app.bank_profile_chat_thread` (unique per user+scope, run generation), `app.bank_profile_chat_message` (scoped conversation history), and `app.bank_profile_proposal` (operation `edit`/`new`, before/proposed JSON, evidence, version/target, pending/approved/rejected). `loker_api*` has full review CRUD; `loker_ai*` may select/insert/update its own thread/messages and insert pending proposals with restricted column grants — it cannot update approval columns or write `app.fact_bank_item`.

## Verification and live steps

Offline: `cd python && uv sync --frozen && uv run pytest -q` (includes graph/guardrail/idempotency/interrupt/resume/cancel/spend-cap/API telemetry tests with mocked LLM); `cd go && go test ./...` (proxy/validation; Postgres integration when `TEST_DATABASE_URL` is set); `cd app && bun run check && bun test && bun run build`.

Live steps on hosts (not run by repo tests, no credentials in repo): apply migration `0011` with `go/cmd/migrate` using the host owner env; set `LLM_MODEL`/`LLM_API_KEY` (and optional base/cost/cap vars) in `/opt/loker*/.env` (mode 600); roll/restart `api`, `ai`, `app`; check `/metrics` for `loker_llm_*` and `loker_ai_guardrails_total`; smoke a refinement, approve an edit and confirm `fact_bank_item.version` increments only after approval, then test a placeholder question and cancel.
