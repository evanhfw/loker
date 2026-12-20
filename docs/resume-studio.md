# Resume Studio (issue #20)

Resume Studio turns approved profile facts (`app.fact_bank_item`) into a
targeted, reviewable resume for a selected job or pasted JD. The Python
LangGraph workflow proposes a plan and draft; the Go API owns persistence,
quota/concurrency guards, approval, export, and sharing. No autonomous writes
to the fact bank happen.

## End-to-end flow

1. Go `POST /v1/me/tailored-resumes/plan` loads only verified, non-deleted
   facts (`resume_facts`), profile/preferences, and the job snapshot/JD. It
   calls Python `POST /api/v1/ai/resume/plan` (LangGraph) and stores a draft
   row with the returned `plan` JSON. This consumes one of the user's 5 daily
   tailoring quota units.
2. The user reviews/edits the plan (selects approved fact IDs and optional
   notes) and approves it via
   `POST /v1/me/tailored-resumes/{id}/plan/approve`. Go re-validates selected
   IDs against verified facts, calls Python `POST /api/v1/ai/resume/draft`,
   and persists `content` plus deterministic `fact_check` with
   `plan_approved_at`.
3. The user can edit content (`PATCH /v1/me/tailored-resumes/{id}`). Go sends
   the edited content to Python `POST /api/v1/ai/resume/verify` and stores the
   refreshed deterministic check. Editing an approved/exported resume returns
   it to `draft` and revokes any share link.
4. Approval (`POST /v1/me/tailored-resumes/{id}/approve`) is required before
   export/share. Red findings block approval (`422`); yellow findings require
   `acknowledge_warnings=true`. Export
   (`GET /v1/me/tailored-resumes/{id}/export`) renders PDF and marks the row
   `exported`; the UI/API never export an unapproved draft.
5. Sharing is optional and private by default: `POST
   /v1/me/tailored-resumes/{id}/share` generates 32 random bytes, returns the
   token once, and stores only its SHA-256 hash. `DELETE .../share` revokes it.
   `GET /v1/shared/resumes/{token}` serves read-only HTML only for an active,
   approved/exported share. Discarding (`DELETE /v1/me/tailored-resumes/{id}`)
   hides the row and revokes sharing.

### Plan and draft contracts

Plan JSON contains `target_title`, `summary`, `selected_fact_ids`, `sections`
(each with `kind`, `fact_id`, `reason`), `notes`, `missing_fields`, and skill
match hints. Unknown fact IDs are dropped by normalization; a plan can only
reference approved facts.

Draft content is:

```json
{
  "header": {"full_name": "...", "headline": "...", "email": "...", "phone": null},
  "summary": {"text": "...", "fact_ids": ["..."]},
  "sections": [
    {
      "kind": "experience",
      "fact_id": "...",
      "organization": "...",
      "title": "...",
      "start_date": "2023-01-01",
      "end_date": null,
      "is_current": true,
      "bullets": [{"text": "...", "fact_id": "..."}],
      "skills": ["SQL"]
    }
  ],
  "skills": ["SQL"],
  "placeholders": [{"field": "phone", "label": "Add your phone number"}]
}
```

Every bullet MUST include `fact_id`; the workflow preserves fact IDs across
draft/repair generations. Missing profile fields become explicit placeholders
(`[Add your phone number]`) instead of invented values.

## Guardrail / deterministic verifier

`python/src/loker_ai/resume_verifier.py` (`fact-check-v1`) is deterministic and
runs after every draft, every edit, and before approval. Findings carry
`severity` (`red`/`yellow`), `code`, `message`, optional `path` and `fact_id`:

- Red: missing/unknown/unapproved `fact_id`, bullet/section mismatch, company
  or title mismatch (including known company names and company-suffix phrases
  in bullet text), unsupported named entities, date/current mismatch,
  unsupported numbers/percentages/metrics (e.g. an injected `99%`), unsupported
  skills, summary claims without supporting fact IDs.
- Yellow: missing header/contact fields that require user input/placeholders.

Status is `blocked` with any red finding, `warning` with only yellow findings,
otherwise `passed`. The workflow may run a bounded repair pass
(`RESUME_MAX_REPAIR_ATTEMPTS`, default 1) when blocked; a still-blocked draft
is stored with red findings so the UI shows them and approval remains blocked.

### Prompt-injection resistance

The JD (pasted or job snapshot summary/description) is always inserted as
untrusted data wrapped in `<untrusted_jd>...</untrusted_jd>`. Literal
`<untrusted_jd>`/`</untrusted_jd>` tag sequences are neutralized, control
characters removed, and JD length capped at 20,000 characters. The system
prompt explicitly says the JD is untrusted and to ignore instructions inside
it, use only approved facts, never invent companies/dates/metrics/skills, and
return JSON only. JD text is never stored in `plan`, queue results, logs,
traces, metrics, or `llm_usage`.

## LLM retries, timeouts, cost accounting

`resume_llm.py` provides an OpenAI-compatible chat-completions provider and a
deterministic offline mock (`LLM_PROVIDER=mock`, used by tests/local evals).
Each attempt is bounded by `LLM_TIMEOUT_SECONDS` (default 20s), retried up to
`LLM_MAX_RETRIES` (default 2) with exponential `LLM_RETRY_BACKOFF_SECONDS`
(default 0.5s) only for retryable errors/timeouts. Token usage and cost
(`LLM_INPUT_COST_PER_1M_USD`, `LLM_OUTPUT_COST_PER_1M_USD`) are written to
`app.llm_usage` via `QUEUE_DATABASE_URL` (`loker_ai*` role) with provider,
model, operation, tokens, cost_micros, latency_ms, and status only — never
prompt/JD/resume content. `LLM_SPEND_CAP_USD` remains a metrics cap hook;
resume calls also honor Go's global cap hook. If provider env is missing,
resume endpoints fail closed with `503`/`llm_not_configured` (no mock in
production).

## Quotas and concurrency

- Per-user rolling 24h quota: 5 plan creations/day by default (counted in
  `app.tailored_resume`, so discarding does not refund quota). Configurable via
  `TAILOR_DAILY_LIMIT` and `TAILOR_DAILY_WINDOW_SECONDS`; returns `429` +
  `Retry-After` and `X-Tailor-Daily-Remaining` on plan creation.
- Existing `TAILOR_LIMIT` hourly limiter still applies as a secondary hook.
- Concurrency lock: one active tailoring run per user (in-process; `429
  tailoring already in progress` with `Retry-After: 5`). `shortcut:
  process-local lock; replace with shared/DB lease before multi-replica
  tailoring.`
- Global cap hook: Go `core.Deps.TailorCap` can deny globally (e.g. kill
  switch/global budget); built-in `TAILOR_GLOBAL_DAILY_CAP` (0 disabled,
  process-local) is also enforced before AI calls.

## Rendering and template layer

- HTML is semantic single-column ATS markup (`header`, `section`, `h1/h2`,
  `ul/li`) with escaped content, no layout tables, no icons/webfonts, system
  fonts, print CSS (`@page A4`). Template tokens follow the resume.ehw.id
  visual language: white sheet, Electric Indigo `#4F46E5` accents, slate ink,
  Inter/Plus Jakarta Sans fallbacks.
- `python/src/loker_ai/resume_templates.py` is a new multi-tenant template
  data layer (`TenantTemplateRepository`): each tenant owns palette/typography/
  labels; unknown tenants fall back to the default `loker` template and never
  to another tenant's tokens. `RESUME_TENANT_TEMPLATES` optionally supplies
  JSON tenant overrides (non-secret metadata only).
- PDF: WeasyPrint is attempted first when its native Pango/Cairo libraries are
  available; otherwise the bundled Typst wheel (`typst>=0.15.2`) renders the
  same content as a fallback so distroless images still produce selectable
  text PDFs without Chromium. Confirmed locally in tests: PDF starts with
  `%PDF`, text is selectable/extractable via `pypdf`, placeholders/long text
  render without layout tables. `RESUME_PDF_ENGINE=auto|weasyprint|typst`.

## Python API (internal, called by Go)

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/ai/resume/plan` | LangGraph plan from approved facts/profile/job/JD |
| POST | `/api/v1/ai/resume/draft` | Approved plan → content + deterministic `fact_check` |
| POST | `/api/v1/ai/resume/verify` | Deterministic post-check for edited content |
| POST | `/api/v1/ai/resume/render/html` | Escaped ATS single-column HTML |
| POST | `/api/v1/ai/resume/render/pdf` | ATS PDF via WeasyPrint/Typst |

Requests carry `user_id`, `job`/`job_key`, `custom_jd`, `target_title`, full
approved `facts`, `profile`, `preferences`, and (draft) `plan`. Errors use
`{"error":"safe_code"}`; workflow errors are safe codes only. Logs/traces never
contain JD, facts, resume text, or prompts.

The worker (`python -m loker_ai.worker`) also handles optional
`resume_tailor`/`tailor_resume` queue jobs. Payload is only
`{"tailored_resume_id":"uuid","user_id":"uuid"}`; the worker loads the approved
plan/facts from Postgres, runs the same LangGraph draft workflow, updates the
draft only when `status='draft'` and `plan_approved_at` is set, and returns
safe fact-check counts only (never content/JD). Retries/dead-letter use the
existing queue policy.

## Go API routes

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v1/me/tailored-resumes` | Paginated non-discarded resumes |
| POST | `/v1/me/tailored-resumes/plan` | Plan-with-AI; quota/lock/global cap |
| GET | `/v1/me/tailored-resumes/{id}` | Plan/content/fact_check/share state |
| PATCH | `/v1/me/tailored-resumes/{id}` | Versioned content edit + re-verify |
| DELETE | `/v1/me/tailored-resumes/{id}` | Discard before export (soft) |
| POST | `/v1/me/tailored-resumes/{id}/plan/approve` | Approve/select facts → draft |
| POST | `/v1/me/tailored-resumes/{id}/approve` | Approve verified draft; warning ack |
| GET | `/v1/me/tailored-resumes/{id}/export` | PDF; requires approved/exported |
| POST / DELETE | `/v1/me/tailored-resumes/{id}/share` | Create/revoke unguessable share |
| GET | `/v1/shared/resumes/{token}` | Public read-only HTML for active share |

All authenticated mutations use session cookie + CSRF/origin checks; migration
`db/migrations/0012_resume_studio.sql` (after `0011_bank_profile_chat.sql`) adds `plan`, `plan_approved_at`,
hashed share fields, export/discard timestamps, and a `discarded` status. The
share hash column is unique and length/hex-checked; raw tokens are never
stored or logged (route labels use the `{token}` template).

## App (SvelteKit) Resume Studio UI

`app/` adds:

- `/resume-studio` — pick a public job or paste a JD, Plan with AI, list drafts
  with status/fact-check summary, quota note.
- `/resume-studio/[id]` — approve/select plan facts before drafting; fact-check
  banner with red/yellow findings; source-vs-tailored diff review; edit
  header/summary/bullets/skills + re-verify; explicit warning acknowledgement;
  approve; export PDF; create/revoke share link; discard; ATS preview sheet.
- `/api/[...path]` — server proxy to Go API forwarding cookies, CSRF header,
  and safe response headers (including PDF bytes and share HTML), configurable
  via `API_BASE_URL`/`PUBLIC_API_ORIGIN` (default `http://127.0.0.1:8080`).

Micro-interactions are 180ms ease-out transform/opacity only; `prefers-reduced-motion`
disables them. Existing `/login`/`/` routes remain.

## Tests and golden eval

```bash
cd python && uv sync --frozen && uv run ruff check . && uv run pytest -q
cd python && uv run python -m loker_ai.resume_eval \
  tests/fixtures/resume_studio_seed.json tests/fixtures/resume_studio_golden.json

cd go && gofmt -l . | (! grep .) && go vet ./... && go test ./... && go build ./...
# With ephemeral Postgres (database named loker_app or loker_app_staging):
TEST_DATABASE_URL='postgres://postgres@127.0.0.1:5432/loker_app?sslmode=disable' go test ./...

cd app && bun run check && bun run build && bun test
```

Coverage includes: verifier golden cases/unsupported injected claims; prompt
wrapper sanitization; workflow plan/draft fact-ID preservation; repair pass;
LLM timeout/retry/cost usage; API contract and no-JD-in-logs; renderer
HTML escape/tenant isolation/selectable PDF; worker job contract; Go lifecycle
(plan→approve plan→edit/reverify→blocked/warning approval→export→share/revoke→
discard), quota, concurrency lock, global cap hook, cross-user auth, and
OpenAPI parity.

## Live steps (not run from repo/CI)

1. Apply migration `0012_resume_studio.sql` with the owner env via
   `go run ./cmd/migrate` (staging first; production one-off after verification).
2. Set host-local mode `600` env: `LLM_PROVIDER=openai_compatible`,
   `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` (secret provider key),
   optional timeout/retry/cost vars, `RESUME_PDF_ENGINE=auto` (or `typst` on
   distroless if WeasyPrint native libs are unavailable). Never print values.
3. Set Go `API_BASE_URL` for `app` (or reuse `PUBLIC_API_ORIGIN`), and confirm
   `AI_BASE_URL` reaches Python API from Go. Ensure `AUTH_ALLOWED_ORIGINS`
   includes the app origin and cookie domain is shared with app/API.
4. Deploy the same image SHA for API + worker; verify `/healthz`, `/readyz`,
   `/metrics` and a seeded staging user flow with `LLM_PROVIDER=mock` or a
   provider budget guard; check Loki/Tempo for no raw CV/JD content.
5. Confirm WeasyPrint or Typst PDF rendering in the container and inspect a
   sample PDF for selectable text/one column before production promotion.
