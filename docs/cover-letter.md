# Cover letter generation (#22)

Cover letters are generated in the Python AI service from **approved**
`app.fact_bank_item` rows plus the selected target job/JD, then stored privately
in `app.cover_letter` with immutable `app.cover_letter_version` snapshots. The
Go API is the system of record and the only writer of cover letter rows; the
SvelteKit app previews, edits, regenerates, restores, approves, and exports PDFs
through same-origin `/api/app/cover-letters*` proxies.

## Flow

1. User selects a saved job or enters a target job title/company + optional JD,
   optional notes, and tone (`professional|friendly|concise`).
2. Go API validates input, loads the profile and only verified, non-deleted
   facts, enforces `COVER_LETTER_LIMIT` + `CORE_RATE_WINDOW_SECONDS`, and calls
   Python `POST /api/v1/ai/cover-letters/generate`.
3. Python runs a LangGraph workflow: `prepare` (untrusted input wrapping, empty
   state checks) → `authorize` (kill switch, global spend cap, per-user quota) →
   `generate` (OpenAI-compatible provider when `LLM_API_KEY` is set, otherwise a
   deterministic fact-only template) → `verify` (deterministic claim/sentence
   verifier against approved facts). Flagged output is rejected with `422` and
   the flagged list; it is never stored as approved.
4. Go persists the draft with `claims`, `fact_check`, `model`, optional
   `tailored_resume_id`, job snapshot/custom JD, and initial version `1`.
5. Editing content calls Python `/api/v1/ai/cover-letters/verify`; edits are
   saved with their `fact_check` flags so the UI can show unsupported claims,
   and approval is blocked while flagged. Regenerate-with-instructions keeps
   prior versions; restore copies an older snapshot into a new draft revision;
   approve re-verifies against the current approved fact bank.
6. Export calls Python `/api/v1/ai/cover-letters/pdf`, which renders the saved
   title/body through the shared dependency-free selectable-text PDF renderer
   (`loker_ai.document_render`, also intended for tailored resumes).

## Data model (migration `0013_cover_letter.sql`)

`app.cover_letter` adds `tailored_resume_id`, `tone`, `user_notes`, `claims`,
`fact_check`, `model`, `instructions`, `generated_at`, and `version`.
`app.cover_letter_version` stores immutable snapshots (unique per
`cover_letter_id, version`) and cascades on cover-letter/user deletion. Existing
rows are backfilled into version `1`. `loker_api*` owns writes; `loker_ai*` and
`loker_web_ro*` have read-only access to versions. Export includes cover letters
and their versions.

## Go API routes

| Method | Path | Notes |
| --- | --- | --- |
| `GET`, `POST` | `/v1/me/cover-letters` | Paginated list (optional `job_key`) / manual draft create. |
| `POST` | `/v1/me/cover-letters/generate` | Grounded generation from approved facts + target job/JD; rate-limited. |
| `GET`, `PATCH`, `DELETE` | `/v1/me/cover-letters/{id}` | Reload, versioned edit (content edits re-verify), delete. |
| `POST` | `/v1/me/cover-letters/{id}/regenerate` | Regenerate with instructions/tone as a new draft revision. |
| `POST` | `/v1/me/cover-letters/{id}/approve` | Re-verify and approve current version (`422` with `fact_check` if flagged). |
| `POST` | `/v1/me/cover-letters/{id}/restore` | Restore an older snapshot as a new draft revision. |
| `GET` | `/v1/me/cover-letters/{id}/versions` | Paginated immutable history. |
| `GET` | `/v1/me/cover-letters/{id}/export` | Selectable-text PDF export; marks `status=exported`. |

## Python AI endpoints

- `POST /api/v1/ai/cover-letters/generate` — returns `title`, `content`, `tone`,
  `claims`, `fact_check`, `model`, `usage`; `422` returns
  `{"error":"unsupported_claims","fact_check":{...}}`.
- `POST /api/v1/ai/cover-letters/verify` — deterministic verifier used on edits
  and approval; returns `fact_check` (`ok`, `checked_facts`, `flagged_claims`,
  traceable `claims`).
- `POST /api/v1/ai/cover-letters/pdf` — returns `application/pdf`.

## Guardrails and privacy

- Only facts with `verified=true` (and not soft-deleted) are sent to the AI
  service; unverified rows are rejected/ignored, and no fact bank writes happen.
- Every generated sentence containing achievements, skills, numbers, employers,
  or education must map to approved fact IDs. The verifier rejects unknown fact
  IDs, numbers absent from cited facts, unsupported lexical claims, and
  unclaimed content sentences; template output is deterministic and passes the
  same verifier. Fixture evaluation lives in
  `python/tests/fixtures/cover_letter_eval.json` and
  `python/tests/test_cover_letter.py`.
- JD text, facts, previous drafts, notes, and instructions are escaped and
  wrapped in explicit untrusted tags (`<job_description>`, `<facts>`,
  `<user_message>`); system output verifier blocks tool calls/oversized output.
- `LLM_KILL_SWITCH`/`LLM_DISABLED` block generation; `LLM_SPEND_CAP_USD` and
  `COVER_LETTER_LIMIT` (shared by Go limiter and Python guard) enforce cost/quota
  limits; `LLM_INPUT_COST_PER_MILLION`/`LLM_OUTPUT_COST_PER_MILLION` (default
  `0`) compute recorded cost in `app.llm_usage` when DSN is configured.
- Cover letters are private to the authenticated owner: all routes enforce
  ownership (`404` cross-user), responses use `Cache-Control: no-store`, and
  `custom_jd`/content/notes/claims are never logged or added to spans/metrics.
  No raw JD or letter content is written to public logs; telemetry records only
  route/status and safe error codes/counts (`claims_flagged`, quota/kill-switch
  events).

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `COVER_LETTER_LIMIT` | `20` | Per-user generation/regeneration quota (Go window + Python guard) |
| `LLM_API_KEY` | unset | Enables live OpenAI-compatible generation; unset uses fact-only template |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible base URL |
| `LLM_MODEL` | `gpt-4o-mini` | Model id recorded in `model`/metrics |
| `LLM_INPUT_COST_PER_MILLION` / `LLM_OUTPUT_COST_PER_MILLION` | `0` | Cost accounting rates (USD) |

`LLM_KILL_SWITCH`, `LLM_SPEND_CAP_USD`, and `LLM_API_KEY` remain host-only env
names; `.env.example` has placeholders only.

## App UI

`/cover-letters` (linked in the workspace nav) loads approved facts, saved jobs,
and existing letters. It shows an empty state when no approved facts exist,
requires a saved job or target job/JD, displays the privacy notice, supports
generation, preview/edit, save, approve, regenerate-with-instructions, version
restore/history, flagged-claim warnings, and PDF export. All writes go through
`/api/app/cover-letters*`; the app never calls the Python AI service directly.
