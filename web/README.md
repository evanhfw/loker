# Loker — web

Part of the [Loker monorepo](../README.md). Public site built with **Astro 7 + Svelte 5 islands + Tailwind CSS v4**, managed with **Bun**. The authenticated workspace stays in [`../app/`](../app/).

```bash
bun install
bun run dev
bun run build
```

`@astrojs/node` (`mode: 'standalone'`) is wired in `astro.config.mjs`. `bun run build` produces `dist/server/entry.mjs` for runtime deployment; container runtime is Node 24 (see [`../web/Dockerfile`](Dockerfile) and [`../docs/containers.md`](../docs/containers.md)).

## Routes

| Route | Rendering | Notes |
| --- | --- | --- |
| `/` | SSR | Landing page with hero, how it works, latest verified jobs, resume/cover-letter value, and CTA sections. Svelte 5 `LandingMotion` island (`client:visible`) loads GSAP/ScrollTrigger only on this route via a dedicated lazily imported module; all content renders and works without JS. |
| `/jobs` | SSR | Verified job list with search, filters (`q`, `location`, `work`, `role_family`, `level`, `employment_type`), sort (`recent`, `verified`, `salary_desc`), and pagination (`page`). Works as a plain GET form without JS. |
| `/jobs/[slug]` | SSR | Job detail from `GET /v1/jobs/{slug}`: summary, structured fields, skill tags, apply link (`rel="noopener noreferrer nofollow"`, new tab), Save to tracker form, similar roles, and "Report closed". Closed/stale/expired slugs return a `410` tombstone banner with last-checked date, disabled Apply, and 3 active similar roles (`404` for missing slugs). |
| `/sitemap.xml`, `/robots.txt` | SSR endpoints | Sitemap lists `/`, `/jobs`, and verified job URLs from the API (up to the API's 100-row list cap). |
| `/api/jobs/[slug]/save` | SSR endpoint | Progressive `Save` form on job cards/detail: fetches the safe public job snapshot, forwards session/CSRF cookies to `POST /v1/me/saved-jobs`, redirects back with `?saved=1` (or to app login on 401/403), returns JSON for fetch callers, and never stores raw JD text. |
| `/api/jobs/[slug]/report` | SSR endpoint | Forwards `POST /v1/jobs/{slug}/report` with `{ "reason": "closed" }` and the visitor's session cookie/authorization header; returns JSON for fetch or a 303 back to the detail page for plain HTML form posts. |
| `/healthz`, `/metrics`, `/api/status` | SSR endpoints | Health, Prometheus metrics, and Go API status proxy. |

`/companies/[slug]` is intentionally not implemented: the current Go API/public contract exposes jobs only and has no company slug/resource. Error states, 404, empty results, pagination loading indicator, and a Svelte 5 `ReportClosed` island (progressive-enhancement form) are included.

## Data contract and environment

Pages consume only the Go API fields in [`../docs/public-job-contract.md`](../docs/public-job-contract.md) via server-side fetch. `src/lib/jobs.ts` whitelists documented fields, drops unverified/closed/expired rows, and never reads or renders raw JD/description fields. `web/` never connects to Postgres or z6.

Server runtime env (passed by Compose; never expose secrets in client code):

| Variable | Purpose |
| --- | --- |
| `PUBLIC_API_ORIGIN` | Go API base URL (e.g. `https://api.loker.example.com`). Falls back to `GO_API_URL`, then `http://127.0.0.1:8080`. |
| `PUBLIC_WEB_ORIGIN` | Canonical/OG/sitemap origin (e.g. `https://loker.example.com`). Falls back to the request origin. |
| `PUBLIC_APP_ORIGIN` | Optional link to the authenticated app in the header. |

Server requests propagate W3C `traceparent` headers through existing telemetry (`src/server/telemetry.ts`, service `loker-web`; `/metrics` exposes Prometheus metrics).

### Report closed API dependency

The web report action calls `POST {PUBLIC_API_ORIGIN}/v1/jobs/{slug}/report` with JSON `{"reason":"closed"}` and forwards the visitor's cookie/authorization header (optional auth). `go/cmd/api/jobs.go` implements the endpoint: it hashes reporter identity (raw identity is never stored), records one report per reporter/job in `app.close_report` (and ELT `ops.close_report` via `ELT_DATABASE_URL`), and marks the listing `stale` at threshold (≥2 unique reports, or 1 when `last_verified_at` is older than 3 days) for the priority sweeper. The Playwright E2E suite still runs against the mock API fixture; live staging verification requires the Go endpoint and migrations `0007_close_report_v2.sql` / `0009_freshness_v2.sql`.

## Tests and checks

```bash
cd web
bun test                 # contract/privacy, filter/sort/pagination, API, SEO tests
bunx astro check
bun run build
bun run check:budget     # landing JS gzip budgets + no animation library on job pages

# E2E (Playwright) with mock Go API fixture
bun run test:e2e:install # downloads Chromium once (or set PLAYWRIGHT_CHROMIUM_EXECUTABLE)
bun run test:e2e         # builds, starts mock API + adapter-node server, runs smoke tests

# Manual local server against a staging/mock API
PUBLIC_API_ORIGIN=http://127.0.0.1:8080 PUBLIC_WEB_ORIGIN=http://127.0.0.1:4321 \
  HOST=127.0.0.1 PORT=4321 node dist/server/entry.mjs
```

The Playwright smoke covers `/` → `/jobs` → detail → filter/keyboard GET state → report closed (JS + no-JS fallback) → robots/sitemap/404, with JS disabled assertions for meaningful SSR HTML, no raw JD sentinel, hidden closed/stale jobs, canonical/robots metadata, apply-link `rel` attributes, and valid `JobPosting` JSON-LD.

### Landing performance budget

Landing budgets are documented in [`../docs/motion.md`](../docs/motion.md) and enforced by `bun run check:budget` (CI runs it after `bun run build`): landing total JS ≤ 75 KiB gzip, animation JS ≤ 50 KiB gzip, and zero GSAP/ScrollTrigger on `/jobs` and `/jobs/[slug]`. `tests/e2e/landing.pw.ts` also covers no-JS visibility, reduced motion, local-only assets, keyboard focus, and throttled mobile LCP < 2.5s / CLS < 0.1 (4G + 4x CPU).

```bash
# after build + standalone server + seeded/mock API
bunx lighthouse@12.8.2 http://127.0.0.1:4321/ \
  --only-categories=performance,accessibility,best-practices,seo \
  --form-factor=mobile --screenEmulation.mobile \
  --chrome-flags="--headless=new --no-sandbox" --output=json --output-path=/tmp/lighthouse-landing.json
```

Reference local mobile result against the mock API (node standalone, uncompressed): performance 92, accessibility/best-practices/SEO 100, LCP 1.8s, CLS 0. Record fresh measured scores in the PR description; the repo has no committed Lighthouse artifact.

### Lighthouse and accessibility check

After `bun run build` and starting the standalone server above (with a seeded API or the mock API fixture), run mobile Lighthouse against the critical routes:

```bash
# Chrome/Chromium available on the machine; use a temporary profile/output file.
bunx lighthouse http://127.0.0.1:4321/jobs \
  --only-categories=performance,accessibility,best-practices,seo \
  --form-factor=mobile --screenEmulation.mobile \
  --chrome-flags="--headless=new --no-sandbox" --output=json --output-path=/tmp/lighthouse-jobs.json
bunx lighthouse http://127.0.0.1:4321/jobs/data-analyst-flip-1 \
  --only-categories=performance,accessibility,best-practices,seo \
  --form-factor=mobile --screenEmulation.mobile \
  --chrome-flags="--headless=new --no-sandbox" --output=json --output-path=/tmp/lighthouse-detail.json
```

Baseline targets: LCP < 2.5s, CLS < 0.1, accessibility/SEO/structured data valid, minimal JS (no framework hydration on list pages; only the report island hydrates). Manual a11y pass: keyboard-only filter submit with Enter/Space, visible focus rings, skip link, labels on every filter, reduced-motion CSS (no animation/transition), and 390px mobile layout. Record measured scores in the PR description; the repo has no committed Lighthouse artifact.
