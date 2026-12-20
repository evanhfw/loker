# Loker — app (SvelteKit)

Part of the [Loker monorepo](../README.md). Authenticated workspace built with **SvelteKit 3 + Svelte 5 + Tailwind CSS v4**, managed with **Bun**.

```bash
bun install
bun run dev
bun run check
bun run build
bun test
```

## Current screens (issue #18)

- `/login` — Google OAuth start and email magic-link request. Shows the magic-link sent state, OAuth cancelled/failed states (`?auth_error=`), and account-deletion notice.
- `/login/verify` — consumes a magic-link token via the Go API and redirects to onboarding/profile; invalid, expired, and rate-limited links show clear messages.
- `/onboarding` — 3-step flow: CV upload (drag/drop PDF/DOCX, max 2 MB, client + server validation), async parse polling, fact review diff cards (`+ New Fact` / `Before → After`) with approve/edit/discard and source evidence, and preferences. Finishing calls Go API `POST /v1/me/onboarding/complete`.
- `/profile` — CV vault (max 5 CVs in UI, remove with confirm), preferences form (`#preferences`, Daily Picks and opt-in application email reminders), data export download, and account entry points (sign out, delete account request). Full deletion cascade is tracked separately.
- `/picks` — Daily Picks tab under Jobs: segmented `Daily Picks (n)` | `All Jobs`, unreviewed nav dot, Today's Picks cards with `Why this pick` reasons and `Tailor / Apply`, `Save`, `Not for me` reason chips, empty states, and a `Yesterday's Picks` accordion. Motion and actions respect reduced motion.
- `/tracker` — Saved jobs and application tracker (stage updates, notes, next follow-up, timeline history, tailored resume/cover letter links), filters, keyboard controls, reduced-motion transitions.
- `/cover-letters` — grounded cover letter workspace (issue #22): select a saved job or enter target job/JD, generate from approved facts, preview/edit, save, approve, regenerate with instructions, restore versions, inspect fact-check flags, and export selectable-text PDF. Shows empty states when no approved facts/target job exist and a private-by-default privacy notice.
- `/artifacts/[kind]/[id]` — Read-only owner-only viewer for a linked tailored resume or cover letter.
- `/settings` — redirects to Profile → Preferences (`/profile#preferences`), matching digest preference links.
- `/` — unauthenticated landing; signed-in users are redirected to onboarding/profile. Magic-link tokens landing on the app base URL (`?token=`) are forwarded to `/login/verify`.

All writes go through the Go API. The app never writes facts directly and never trusts AI candidates without explicit approval; Go API validates and creates verified `fact_bank_item` rows from approved proposals. Placeholder values such as `[X]%` are rejected before approval on both client and server.

## Server-side Go API proxy

Browser code only calls same-origin SvelteKit endpoints under `/api/app/*`:

- `/api/app/auth/*` — magic link, Google start redirect, logout, account deletion
- `/api/app/cvs*` — list, upload (multipart forwarded to Go), delete
- `/api/app/proposals*` — pending proposals, approve (with optional edits), reject
- `/api/app/preferences` — preferences PATCH
- `/api/app/onboarding/complete` — onboarding completion
- `/api/app/daily-picks/review` — mark today's new picks read
- `/api/app/daily-picks/[id]/viewed` — mark one pick read
- `/api/app/daily-picks/[id]/save` — save the pick's job and mark saved
- `/api/app/daily-picks/[id]/dismiss` — dismiss with a reason chip (`not_relevant|wrong_role|wrong_location|wrong_level|other`), hiding the job from future batches
- `/api/app/cover-letters*` — cover letter list/create/generate, get/edit/delete, regenerate, approve, restore, versions, and PDF export

`src/lib/server/go.ts` forwards cookies to `GO_API_URL`, ensures the Go CSRF cookie/header for state-changing calls, and applies `Set-Cookie` responses back to the browser. Session SSR guard runs in `hooks.server.ts` via `GET /v1/auth/session`; `/onboarding` and `/profile` are protected by the `(app)` layout server guard. No request bodies, tokens, CV text, or emails are logged in browser logs or server telemetry.

`BODY_SIZE_LIMIT=4M` is set in the Dockerfile and deploy compose files so the 2 MB CV upload plus multipart overhead passes through the SvelteKit adapter-node request body limit. Uploads fail closed with clear messages when Go API or R2 CV storage is unavailable.

## Environment

- `GO_API_URL` — server-side Go API origin (fallback: `PUBLIC_API_ORIGIN`, then `http://127.0.0.1:8080`).
- `PUBLIC_API_ORIGIN` — browser-facing Go API origin when needed by docs/config (the app itself proxies through `/api/app/*`).
- `PUBLIC_APP_ORIGIN` — public app origin used as allowed OAuth/magic-link return URI.
- `PUBLIC_WEB_ORIGIN` — optional public web origin for `Tailor / Apply` and `All Jobs` links (falls back to `/jobs/...`).
- `BODY_SIZE_LIMIT` — adapter-node request body limit (default image value `4M`).
- Cover letter generation/verification/PDF calls are proxied through the Go API to the Python AI service; the app holds no LLM credentials and never calls Python directly.
- Observability env vars are in [`../docs/observability.md`](../docs/observability.md); secrets are host-provided ([`../.env.example`](../.env.example)).

Public content pages (landing, jobs list/detail, SEO) stay in the Astro app at [`../web`](../web). This app owns onboarding, Bank Profil, Resume Studio, Daily Picks, tracker, settings.

## Motion and accessibility

Shared 150–220 ms ease-out tokens and primitives live in `src/lib/motion.ts`, `src/app.css`, and `components/StatusToast.svelte`; patterns, examples, and performance notes are documented in [`../docs/motion.md`](../docs/motion.md). Motion is transform/opacity only, uses Svelte built-ins (no animation library), and `prefers-reduced-motion` disables nonessential JS transition durations and CSS motion. All forms have labels, buttons are keyboard-operable with focus rings and `aria-busy`/`aria-live` pending status, diff cards expose text before/after values (not color alone), and CV/JD snippets render as escaped plain text.

Server requests emit OpenTelemetry spans, JSON logs, and Prometheus metrics on `/metrics` (service `loker-app`). Observability env vars are in [`../docs/observability.md`](../docs/observability.md); secrets are host-provided ([`../.env.example`](../.env.example)).

## Resume Studio UI (#20)

New routes:

- `/resume-studio` — choose a public job or paste a JD, run Plan with AI (5/day quota, one run at a time), and see drafts/status.
- `/resume-studio/[id]` — approve/select plan facts before drafting; red/yellow fact-check findings; source-fact vs tailored-bullet diff review; edit header/summary/bullets/skills with re-verification; explicit warning acknowledgement; approve; export ATS PDF; create/revoke private share link; discard; ATS paper preview.
- `/api/[...path]` — same-origin server proxy to the Go API; forwards session/CSRF cookies and safe headers (PDF, share HTML). Configure with `API_BASE_URL` (fallback: `GO_API_URL`, then `PUBLIC_API_ORIGIN`, then `http://127.0.0.1:8080`).

`src/lib/studio.ts` holds shared API types, fact-check path mapping, and CSRF-aware fetch helpers. Motion uses the shared motion primitives and `prefers-reduced-motion` support; the ATS preview/print stylesheet stays single-column. See [`../docs/resume-studio.md`](../docs/resume-studio.md).
