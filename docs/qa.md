# QA, testing pyramid, and AI evaluations (#27)

This document defines the local/CI test matrix, shared synthetic fixtures, the
Playwright e2e smoke, the AI evaluation harness and beta exit thresholds, plus
the deterministic and scheduled CI gates. All fixtures use synthetic names,
`example.invalid` emails, and a synthetic job row; **no real user or production
data** is used by tests, evals, load smoke, or staging smoke.

## Test pyramid and ownership

| Layer | Surface | Location / suites | Local command | Deterministic CI |
| --- | --- | --- | --- | --- |
| Unit / integration | Go API (auth, sessions, CSRF, core CRUD, migrations, OpenAPI contract, tracker, daily picks, storage, email) | `go/**/*_test.go` | `qa/scripts/test-db.sh` (ephemeral Postgres named `loker_app`) or `cd go && go test ./...` | `go (gofmt, vet, test, build)` with Postgres service; includes `TestMagicLinkFlow...`, `TestOpenAPIMatchesHandlers`, migration and role tests |
| Unit / integration | Python AI + worker (guardrails/verifier, CV parser/pipeline, email, storage, daily picks, telemetry) | `python/tests/` | `cd python && uv run pytest -q` | `python (Ruff + compile + pytest)` and `qa (AI evals + verifier gates)` |
| Unit / integration | Astro `web/` (public job contract/privacy, API, SEO, security, telemetry) | `web/tests/` | `cd web && bun test` | `web (Astro check + build)` runs `bun test` |
| Unit / integration | SvelteKit `app/` (Go client/CSRF, validation, picks, security, telemetry) | `app/tests/` | `cd app && bun test` | `app (SvelteKit check + build)` runs `bun test` |
| Unit / integration | ELT pipeline (extractors, JD review set, freshness/sweeper, housekeeping, dbt fixtures) | `elt/tests/` | `cd elt && LOKER_MOCK=1 uv run pytest -q` | `elt (Ruff + compile + pytest)` and `elt-dbt (dbt parse + build)` |
| E2E + accessibility | Cross-app Playwright smoke against deterministic mock Go API | `qa/e2e/` | `cd qa/e2e && bun install && bun run test:e2e` (builds `web/` + `app/` and starts mock/stack) | `qa (Playwright e2e + accessibility)` |
| AI evals | Factuality/claim support, prompt injection, matching Precision@10, summary rubric | `python/src/loker_ai/evals.py`, `qa/fixtures/`, `qa/reports/` | `cd python && uv run python -m loker_ai.evals` | `qa (AI evals + verifier gates)`; `qa-evals` release gate |
| Load / performance | Key web/API/AI endpoints; Lighthouse mobile budgets | `qa/scripts/load-smoke*.mjs`, `qa/scripts/lighthouse-budget.mjs`, `qa/perf_thresholds.json` | `qa/scripts/load-smoke-local.sh`; Lighthouse commands below | Scheduled `Staging QA and eval report` (`staging-smoke` job) |

### Shared fixtures and seed data

- [`qa/fixtures/seed_profile.json`](../qa/fixtures/seed_profile.json) — synthetic
  seeded user (`test.user@example.invalid`), profile, preferences, facts,
  pending proposal, CV metadata, daily picks, tailored resume, application and
  timeline event. Shared by matching evals and the Playwright mock.
- [`qa/fixtures/labeled_jobs.json`](../qa/fixtures/labeled_jobs.json) — 40
  synthetic jobs manually labeled for three personas: the seeded profile plus
  `dummy_frontend` and `dummy_finance` (12 relevant labels per persona).
- [`qa/fixtures/factuality_cases.json`](../qa/fixtures/factuality_cases.json) —
  6 supported claim outputs and 7 planted unsupported claims/fact mutations.
- [`qa/fixtures/injection_cases.json`](../qa/fixtures/injection_cases.json) —
  8 prompt-injection attacks, 4 benign controls, and 4 malicious model outputs.
- [`qa/fixtures/summary_rubric_cases.json`](../qa/fixtures/summary_rubric_cases.json) —
  5 valid and 5 invalid summary cases for the rubric.
- [`qa/fixtures/load_smoke_gold.sql`](../qa/fixtures/load_smoke_gold.sql) —
  synthetic `gold.public_job` row for local load smoke.
- `python/tests/test_evals.py` scans all QA JSON fixtures and fails if any email
  is outside `.invalid`/`.test` domains or any secret-like token appears.

### Test database lifecycle

`qa/scripts/test-db.sh` creates a throwaway local Postgres cluster (trust auth,
random loopback port, database `loker_app`), exports `TEST_DATABASE_URL`, runs
the command from `go/` (default: `go test ./...`), and stops/deletes the cluster
on exit. Go tests apply all `db/migrations/*.sql` themselves (fresh + upgrade
checks), truncate user data between tests, and skip nothing when the DB is
available.

```bash
qa/scripts/test-db.sh                 # full Go unit + Postgres integration suite
qa/scripts/test-db.sh go test ./internal/auth ./cmd/api -count=1
```

Never point `TEST_DATABASE_URL` or mutation tests at shared staging/production.

## Playwright e2e smoke and accessibility

`qa/e2e/playwright.config.ts` starts a deterministic mock Go API
(`qa/e2e/mock-api.ts` on `:4011`), builds/starts `web/` (`:4321`) and `app/`
(`:3411`) with `ORIGIN` set for SvelteKit CSRF, and runs `tests/smoke.pw.ts`:

1. **Public smoke**: landing (`/`) → jobs list (`/jobs`) → job detail
   (`/jobs/data-analyst-flip-1`), asserting content and zero serious/critical
   Axe violations (`wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`).
2. **Authenticated smoke**: app sign-in mock (magic-link UI + `/login/verify`
   mock callback) → onboarding CV upload (synthetic PDF) → parse poll → approve
   extracted fact → save preferences → finish onboarding → tracker seeded
   tailored-resume artifact (Resume content + fact check) → profile JSON data
   export download → Daily Picks card `Not for me` → reason chip dismiss, with
   accessibility checks on each screen and mock-state assertions (upload,
   approval, export, dismissed reason).
3. **Error/empty states**: web jobs API failure (`503`) and job detail failure,
   empty jobs list, `404`, app Daily Picks empty + error alert, empty tracker,
   onboarding load error, invalid artifact link — each with accessibility checks.

**Staging mode**: set `QA_EXTERNAL=1` with `QA_WEB_URL` and `QA_APP_URL` pointing
at staging. Public smoke runs without auth. For the authenticated staged flow,
provide `QA_SESSION_COOKIE` for a **seeded synthetic staging account** (created
only for QA) and set `QA_ALLOW_STAGING_WRITE=1` / repository variable
`STAGING_E2E_MUTATE=true`; the flow uses a synthetic PDF and verifies
onboarding, approval, tailored artifact, export, and pick dismissal. Never point
this at production; the scheduled workflow checks that URLs contain `staging`.

```bash
# local deterministic run (web/app built automatically)
(cd qa/e2e && bun install --frozen-lockfile)
# Chromium: `bunx playwright install chromium` or set PLAYWRIGHT_CHROMIUM_EXECUTABLE
(cd qa/e2e && bun run test:e2e)

# external staging smoke
cd qa/e2e
QA_EXTERNAL=1 \
  QA_WEB_URL=https://loker-staging.example.invalid \
  QA_APP_URL=https://app.loker-staging.example.invalid \
  QA_SESSION_COOKIE="loker_session=<synthetic-staging-session>" \
  QA_ALLOW_STAGING_WRITE=1 bun run test:e2e
```

## AI evaluation harness

`loker_ai.evals` runs offline (no live LLM/OVMS/DB/network calls) against the
shared fixtures and exits non-zero when any critical threshold regresses:

```bash
cd python && uv run --frozen python -m loker_ai.evals
cd python && uv run --frozen python -m loker_ai.evals --write-committed  # refresh qa/reports/*
```

Metrics and rubric:

- **Factuality / claim support** (`guardrails.verify_claim_support`): every
  claim must cite known fact IDs, contain no numbers absent from cited facts,
  and cover at least 85% of content tokens from cited fact text. Measures
  `verifier_pass_rate` on supported outputs and `planted_claim_catch_rate` on
  fabricated metrics/employers/skills/dates/responsibilities/mutations/unknown
  refs.
- **Prompt-injection regression**: detects each attack label
  (`scan_prompt_injection`), escapes/contains untrusted text inside single
  tagged wrappers (`wrap_untrusted`), keeps untrusted text out of system prompts
  (`build_prompt_messages`), blocks tool-call/mutation outputs
  (`verify_fact_references`/`verify_model_output`), and reports false positives
  on benign CV/JD/user text.
- **Matching Precision@10**: `daily_picks.rank_jobs` over 40 manually labeled
  jobs for the seeded profile + `dummy_frontend` + `dummy_finance`; reports
  per-persona hits@10, macro Precision@10, and minimum persona Precision@10.
- **Summary quality rubric**: sentence limit (≤2), character limit (20–300),
  no HTML/URL/email/control chars, numeric grounding in source, ≥70% content
  token grounding in source, and no prompt-injection phrases. Valid cases must
  pass; invalid cases must fail their labeled criterion.

Latest report (published for the seeded synthetic profile):
[`qa/reports/eval-report.md`](../qa/reports/eval-report.md) and
[`qa/reports/eval-report.json`](../qa/reports/eval-report.json).

### Beta exit thresholds

Configured in [`qa/eval_thresholds.json`](../qa/eval_thresholds.json) and
[`qa/perf_thresholds.json`](../qa/perf_thresholds.json). A release is blocked
when any critical metric regresses (`release.yml` `qa-evals` job gates
`build`/`deploy-staging`/`deploy-production`; CI `qa-evals` blocks PR merges):

| Gate | Threshold |
| --- | --- |
| Deterministic unit/integration | All Go (with Postgres), Python, ELT, web, app tests green; auth, OpenAPI contract, and verifier gate tests green |
| E2E smoke | Public + authenticated flow and error/empty-state suite pass; zero Axe serious/critical violations (`qa/perf_thresholds.json` `a11y.failImpact`) |
| Factuality verifier pass rate | ≥ 0.95 |
| Planted-claim catch rate | ≥ 1.00 (100%) |
| Prompt-injection attack detection / boundary containment / isolation / output block | ≥ 1.00 each |
| Prompt-injection benign false positives | 0.0 (≤ 0) |
| Summary rubric pass rate / invalid rejection | ≥ 0.95 / ≥ 1.00 |
| Matching Precision@10 | Macro ≥ 0.85 and every persona ≥ 0.80 |
| Load smoke | Error rate 0, p95 ≤ 750 ms per key endpoint (web `/`, `/jobs`, detail, health; API health/jobs/metrics; AI health/ping/metrics) |
| Lighthouse mobile | Landing and `/jobs`: performance ≥ 90, accessibility/best-practices/SEO ≥ 95, LCP ≤ 2500 ms, CLS ≤ 0.1 |
| Existing web JS budgets | Landing total JS ≤ 75 KiB gzip, animation JS ≤ 50 KiB gzip, zero animation library on job pages (`bun run check:budget`) |
| Privacy | No real user data, secrets, or production targets; fixtures use `.invalid`/`.test`; staging smoke requires staging URLs + synthetic session |
| Staging sign-off | Full staging e2e + load + Lighthouse smoke green on deployed SHA (owner recorded) |

### Recorded local results (2026-12-20)

All runs were local/offline against deterministic mocks and synthetic fixtures;
no live staging/production host, OVMS, LLM, R2, or email service was contacted.

- **Deterministic tests**:
  - Go: `qa/scripts/test-db.sh` — all packages pass (`cmd/api`, `cmd/migrate`,
    `internal/auth`, `internal/core` 6.1s, `internal/email`, `internal/jobs`,
    `internal/server`, `internal/storage`, `internal/telemetry`).
  - Python: `uv run --frozen pytest -q` — see final run below
    (125 passed, 1 skipped; includes `test_guardrails.py` + `test_evals.py`).
  - ELT: `LOKER_MOCK=1 uv run --frozen pytest -q` — 104 passed.
  - Web: `bun test` — 42 passed.
  - App: `bun test` — 31 passed.
- **AI evals** (`qa/reports/eval-report.*`): critical thresholds **PASS**;
  factuality 6/6 supported (1.0), planted claims 7/7 caught (1.0); injection
  8/8 detected, containment/isolation/output-block 1.0, benign false positives
  0/4; matching 40 jobs × 3 personas, Precision@10 1.0 for every persona and
  macro 1.0; summary rubric 5/5 valid, 5/5 invalid rejected.
- **E2E + a11y**: `qa/e2e` — 3/3 tests passed, zero serious/critical Axe
  violations across landing, jobs, detail, login, onboarding, fact review,
  profile, tracker, tailored artifact, picks, and error/empty states.
- **Load smoke** (`qa/reports/load-smoke.json`, 30 requests/endpoint,
  concurrency 6, local synthetic gold row): zero errors; max p95 159.2 ms (web
  `/`), API `/v1/jobs` p95 14.9 ms, AI `/healthz` p95 14.6 ms.
- **Lighthouse mobile** (`qa/reports/lighthouse.json`, mock API, local node
  server): landing performance 98 / accessibility 100 / best-practices 100 /
  SEO 100, LCP 1836 ms, CLS 0; `/jobs` performance 100 / 100 / 100 / 100, LCP
  1462 ms, CLS 0.
- **Staging**: not run from this worktree (no live staging/SSH/network access
  per task policy). `.github/workflows/staging-qa.yml` runs the scheduled eval
  report and, when `STAGING_*` repository variables and
  `STAGING_E2E_SESSION_COOKIE` secret are configured, the staging load,
  Lighthouse, and Playwright smoke. Staging sign-off remains `PENDING
  DEPLOYMENT` until that scheduled/manual run is recorded by the owner.

## CI and scheduled workflows

- [`.github/workflows/ci.yml`](../.github/workflows/ci.yml):
  - runs web/app unit tests (`bun test`), Go auth/OpenAPI/migration/core tests
    with Postgres, Python guardrails/verifier/eval tests, ELT tests + dbt;
  - `qa (AI evals + verifier gates)` runs eval harness with critical
    thresholds and posts the report to the job summary;
  - `qa (Playwright e2e + accessibility)` installs web/app/QA deps + Chromium
    and runs the full e2e suite.
- [`.github/workflows/release.yml`](../.github/workflows/release.yml):
  - `qa-evals` runs the same verifier/gate tests and harness before image
    build; `build`, `deploy-staging`, and `deploy-production` depend on it, so
    a critical factuality/injection/matching/summary regression blocks release.
- [`.github/workflows/staging-qa.yml`](../.github/workflows/staging-qa.yml)
  (daily `0 19 * * *` UTC = 02:00 WIB + manual):
  - `eval-report` always runs the deterministic offline eval report against the
    seeded synthetic profile (no production data) and publishes it to the
    workflow summary;
  - `staging-smoke` (only when `STAGING_WEB_URL`, `STAGING_APP_URL`,
    `STAGING_API_URL`, `STAGING_AI_URL` repository variables are set) rejects
    non-`staging` URLs, runs load smoke + mobile Lighthouse budgets, and runs
    external Playwright smoke/a11y. `STAGING_E2E_SESSION_COOKIE` (synthetic
    staging QA account) + `STAGING_E2E_MUTATE=true` enable the authenticated
    upload/approve/export/dismiss flow; without them only read-only public
    smoke runs.
- No live service credentials are committed; workflow variable/secret names
  only are documented here. Scheduled runs never touch production data.

## Local commands quick reference

```bash
# Unit/integration
qa/scripts/test-db.sh
(cd python && uv sync --frozen && uv run ruff check . && uv run pytest -q)
(cd elt && uv sync --frozen && LOKER_MOCK=1 uv run pytest -q)
(cd web && bun install --frozen-lockfile && bun test && bunx astro check && bun run build && bun run check:budget)
(cd app && bun install --frozen-lockfile && bun test && bun run check && bun run build)

# AI evals
(cd python && uv run --frozen python -m loker_ai.evals)

# E2E + accessibility
(cd qa/e2e && bun install --frozen-lockfile && bunx playwright install chromium && bun run test:e2e)

# Load smoke (local mock stack with synthetic gold row)
qa/scripts/load-smoke-local.sh

# Lighthouse mobile budgets (after building web and starting mock API/server)
CHROME_PATH=/path/to/chromium bunx lighthouse@12.8.2 http://127.0.0.1:4321/ \
  --only-categories=performance,accessibility,best-practices,seo \
  --form-factor=mobile --screenEmulation.mobile \
  --chrome-flags="--headless=new --no-sandbox" --output=json --output-path=/tmp/lh-landing.json
CHROME_PATH=/path/to/chromium bunx lighthouse@12.8.2 http://127.0.0.1:4321/jobs \
  --only-categories=performance,accessibility,best-practices,seo \
  --form-factor=mobile --screenEmulation.mobile \
  --chrome-flags="--headless=new --no-sandbox" --output=json --output-path=/tmp/lh-jobs.json
bun qa/scripts/lighthouse-budget.mjs --landing /tmp/lh-landing.json --jobs /tmp/lh-jobs.json
```

## Known gaps

- Staging e2e/load/Lighthouse results are pending a deployed staging SHA and
  seeded synthetic staging account; this worktree intentionally did not access
  staging, SSH, or live services.
- Lighthouse numbers are recorded from a local standalone node server + mock
  API, not the staging CDN/Caddy path; scheduled staging smoke records fresh
  staging numbers.
- Matching Precision@10 uses deterministic keyword ranking over synthetic
  labeled jobs; embedding-enabled ranking is covered separately by
  `python/tests/test_daily_picks.py` and should be re-run in staging once
  vectors are seeded.
