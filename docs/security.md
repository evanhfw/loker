# Security guardrails and threat model (#25)

Loker treats public job data and user CVs as **untrusted input**. AI workflows
are advisory only: proposals require explicit user approval in Go API, and no
Python AI/worker path can write `app.fact_bank_item` or approve proposals.

## Assets and trust boundaries

| Asset | Boundary | Protection |
| --- | --- | --- |
| User email, sessions, magic links | Browser ↔ Go API | HttpOnly/Secure/SameSite cookies, keyed token hashes, CSRF + origin allowlist, per-IP rate limits; never logged |
| CV raw bytes | Browser → Go API multipart → private R2 | 2 MB cap, PDF/DOCX extension + magic-byte checks (`%PDF-` / `word/document.xml`), user-scoped keys, short-lived presigned URLs, delete after parse by default (`CV_DELETE_RAW_AFTER_PARSE=true`) |
| Profile facts, tailored docs, cover letters | SvelteKit app ↔ Go API ↔ Postgres | Authenticated ownership checks, optimistic versions, Python role cannot write facts or approve proposals; cover letters store fact-grounded claims + verifier `fact_check` and block approval when flagged; account deletion hard-purges rows |
| Public job text / summary | ELT → Go API → web SSR | Whitelist parser drops raw JD fields; Astro/Svelte escape interpolation; strict CSP on web and app; JSON-LD escapes `<`/`>`/`&` |
| LLM provider spend | Python AI/worker | Global daily cap `LLM_SPEND_CAP_USD`, kill switch `LLM_KILL_SWITCH`, per-user daily quotas `CHAT_LIMIT`/`TAILOR_LIMIT`/`COVER_LETTER_LIMIT`/`CV_PARSE_LIMIT`, abuse events/metrics |
| Logs, traces, metrics | All services → Alloy/Loki/Tempo/Prometheus | Allowlisted fields + shared redaction helpers; emails/tokens/CV/prompt/body/object keys dropped |
| Secrets | Host `.env` mode 600 / GitHub secrets | Never committed; gitleaks pre-commit + CI history scan, rotation runbooks |

## Threat model (STRIDE summary)

| Threat | Surface | Control / evidence |
| --- | --- | --- |
| XSS from crawler JD, company name, CV, facts, summaries | `web/` Astro, `app/` SvelteKit | Native escaping in Astro/Svelte; `escapeHtml`/`renderSafeMarkdown` helpers; job parser drops unknown/raw fields; `serializeJsonLd` escapes script breakout; CSP + `nosniff`/`frame-ancestors 'none'` headers in `web/src/middleware.ts` and `app/src/hooks.server.ts`; tests `web/tests/security.test.ts`, `app/tests/security.test.ts` |
| Prompt injection via JD/CV/user message | Python AI prompts, model output | Untrusted text escaped and wrapped in `<job_description>`, `<cv_text>`, `<facts>`, `<user_message>` tags; system prompt states the security boundary; `scan_prompt_injection` detects override/exfiltration/tool cues; `verify_model_output` rejects tool calls/oversized output; `verify_fact_references` allows only known fact IDs and rejects fact mutations; CV parser only creates pending proposals. Tests `python/tests/test_guardrails.py` + fixture `python/tests/fixtures/prompt_injection.txt` |
| Fabricated claims in cover letters | Python AI cover letter workflow + Go API | Only approved facts are sent; deterministic sentence/claim verifier rejects unknown fact IDs, numbers absent from cited facts, unsupported claims, and unclaimed sentences; generation returns `422` with flagged claims; edits save flags and approval re-verifies; raw JD/content/notes never logged. Tests `python/tests/test_cover_letter.py` + fixture `python/tests/fixtures/cover_letter_eval.json`, `go/internal/core/cover_letter_test.go` |
| Cost abuse / runaway LLM spend | AI API/worker | `LLMGuard` checks kill switch → global daily spend cap → per-user action quota before calls; abuse logging/metric `loker_abuse_events_total{guardrail,outcome}`; Go limiter covers CV upload/parse/tailor/cover letter/chat/report; tests `python/tests/test_guardrails.py`, `python/tests/test_cover_letter.py`, `go/internal/core/limits_test.go` |
| Malicious/oversized upload | `POST /v1/me/cvs/upload` | Multipart/body 2 MB cap + 2 MiB file cap; `.pdf`/`.docx` only; magic-byte signature validation; active CV quota; owner-scoped R2 keys; failures clean up stored object; tests `go/internal/core/onboarding_test.go`, `go/internal/storage/storage_test.go`, `python/tests/test_cv_pipeline.py` |
| Account deletion leaves recoverable data | Go API + Postgres + R2 | Delete user CV/export R2 prefixes first (fail closed if storage deletion fails), then one DB transaction deletes sessions/profile/preferences/facts/proposals/CVs/tailored docs/cover letters/applications/saved jobs/daily picks/queue jobs/llm usage/outbox/email suppression and the user row; encrypted backups expire per backup retention policy; tests `go/internal/core/handler_test.go`, `go/internal/auth/handler_test.go`, `python/tests/test_storage_maintenance.py` |
| Export leaks other users/data files | `GET /v1/me/export`, `app` proxy | Auth + user filter only; CV metadata only (never bytes); deleted/soft-deleted facts excluded; tests `go/internal/core/handler_test.go` |
| PII/secrets in telemetry | Go/Python/web/app logs+traces+metrics | Shared redaction helpers (`go/internal/telemetry/redact.go`, `python/src/loker_ai/redaction.py`, `web/src/lib/server/redaction.ts`, `app/src/lib/server/redaction.ts`); sensitive keys dropped/redacted; allowlisted log fields; tests across all services |
| Dependency/supply-chain compromise | npm/uv/Go/Actions | Dependabot weekly updates + security updates, CodeQL (JS/TS, Go, Python), gitleaks full history, Trivy image scan (`release.yml`), pinned Actions SHAs |
| Secret leakage | Repo/history/logs | gitleaks pre-commit + CI, `scripts/secret_scan.py`, host-local env files mode 600, rotation runbooks; scan is part of checklist |

## Guardrail configuration

Names only; values live in host env files (mode 600). See
[`env-inventory.md`](env-inventory.md) and [`.env.example`](../.env.example).

| Variable | Default | Effect |
| --- | --- | --- |
| `LLM_KILL_SWITCH` | `false` | `true` blocks all LLM calls immediately (alias `LLM_DISABLED`) |
| `LLM_SPEND_CAP_USD` | `0` (unconfigured) | Global daily spend cap in USD; `0` disables cap enforcement (set in staging/prod) |
| `CHAT_LIMIT` | `60` | Per-user daily chat quota (Go rate window + Python guard) |
| `TAILOR_LIMIT` | `20` | Per-user daily/per-window tailoring quota |
| `COVER_LETTER_LIMIT` | `20` | Per-user daily/per-window cover letter generation/regeneration quota (Go + Python guard) |
| `CV_PARSE_LIMIT` | `10` | Per-user CV parse quota |
| `CV_UPLOAD_LIMIT` | `10` | Go per-window CV upload/registration limit |
| `CV_ACTIVE_QUOTA` | `20` | Max active CV metadata rows per user |
| `CV_DELETE_RAW_AFTER_PARSE` | `true` | Delete raw R2 CV object and clear key right after parse (approved retention exception only when false) |
| `REPORT_LIMIT` | `20` | Per-window close-report limit |
| `R2_CV_RETENTION_DAYS` / `R2_EXPORT_RETENTION_DAYS` | `30` / `7` | Lifecycle safety nets for raw CVs and exports |

## Privacy lifecycle and legal backup policy

- **Raw CV retention:** `CV_DELETE_RAW_AFTER_PARSE=true` by default; worker
  deletes the R2 object after successful parse and clears
  `app.cv_document.r2_object_key` (`raw_deleted_at`). Lifecycle expiry
  (`R2_CV_RETENTION_DAYS`) and `loker_ai.storage_maintenance` remove any
  orphans/pending-deletion objects.
- **Export:** authenticated `GET /v1/me/export` (Go) and `/api/app/export`
  (app proxy) return all user-owned records as JSON; raw CV bytes and passwords
  are never stored/exported. Available from Profile → Export your data.
- **Account deletion:** `POST /v1/auth/account/delete` (CSRF + auth) deletes
  user-scoped CV/export objects from R2 first (fails closed with 503 if object
  deletion fails), then hard-deletes all user rows and related queue/outbox/
  suppression/usage records in one transaction, revokes sessions, clears
  cookies, and sends the security notice.
- **Legal backup policy:** live DB/object data is purged immediately as above.
  Encrypted offsite Postgres backups encrypted with age are retained only for the
  documented `R2_BACKUP_RETENTION_DAYS` (default 30 days) and are not queried by
  the application; backups expire by lifecycle rule and CLI pruning. Restores
  for legal/incident purposes must be handled by the owner under the same
  retention/deletion policy. See [`object-storage.md`](object-storage.md) and
  [`runbooks/backup-restore.md`](runbooks/backup-restore.md).

## Security checklist (staging sign-off)

Run on sumo-jkt staging only after deployment/migrations, with synthetic data
and host-local mode `600` env files (never paste values or PII into logs/issues).
Do not run live staging/production commands from CI or a repo checkout.

- [ ] `go/cmd/migrate` applied to `loker_app_staging`; `go test ./...` green.
- [ ] `python` worker/AI env sets `LLM_SPEND_CAP_USD`, `LLM_KILL_SWITCH=false`,
      `CV_DELETE_RAW_AFTER_PARSE=true`, and quotas; worker health/metrics green.
- [ ] `web` and `app` responses include `content-security-policy` with
      `default-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`,
      `x-content-type-options: nosniff`, `x-frame-options: DENY`
      (`curl -sI https://loker-staging.../jobs` and app `/login`).
- [ ] XSS smoke: synthetic job/fact text containing `<script>` renders as text
      in web job pages and app review/profile views; no script execution.
- [ ] Upload smoke: 2 MB+ PDF and fake-magic-byte PDF rejected (413/400); valid
      PDF parses to pending proposals only; raw R2 object deleted after parse
      (`raw_deleted_at` set, `r2_object_key` NULL).
- [ ] Prompt-injection smoke: synthetic CV/JD fixture stays inside untrusted
      tags, no proposal is auto-approved (`fact_bank_item` unchanged), verifier
      rejects tool-call output, no secrets/CV/emails appear in traces/logs.
- [ ] Quota/kill-switch smoke: set `LLM_KILL_SWITCH=true` or low
      `LLM_SPEND_CAP_USD`; confirm LLM call is blocked, `llm_usage` stops
      increasing, `loker_abuse_events_total` increments, and `/healthz` stays up;
      clear/restore config afterwards.
- [ ] Cover letter smoke: generate from approved facts + target job/JD, edit a sentence to plant an invented metric and confirm `422`/flagged claim blocks approval, restore an older version, export PDF and verify selectable text matches content, reload persists, and JD/content/notes do not appear in Loki/Tempo logs.
- [ ] Deletion smoke: create synthetic account with CV/facts/tailored doc/
      queue/outbox/suppression; export works; delete account returns 202 and
      leaves zero rows in `loker_app_staging` tables and zero R2 objects for
      `cvs/<user_id>/` and `exports/<user_id>/`; other users unaffected.
- [ ] Telemetry review: Grafana/Loki/Tempo scan for the synthetic user's email,
      session token, CV text, and object keys finds zero matches; only allowlisted
      fields and safe metrics/labels appear.
- [ ] GitHub: Dependabot alerts/security updates enabled
      (`./scripts/github_security.sh --check evanhfw/loker`), CodeQL/Trivy/
      gitleaks jobs green on the deployed SHA, weekly
      `.github/workflows/security-audit.yml` (govulncheck/pip-audit/bun audit)
      green or triaged, `SECURITY.md` reporting path reviewed.
- [ ] Staging sign-off recorded by owner (name/date/SHA): ______________________

**Status in this worktree:** automated local checks pass; staging sign-off is
pending deployment because this task intentionally did not access live staging
or hosts. The checklist above is the required staging gate.
