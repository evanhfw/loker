# Daily Picks (#23)

Daily Picks gives each user a small, explainable short list once a day at
**08:00 WIB** (`Asia/Jakarta`, UTC+7), between **5 and 8** active public jobs
(max 8), persisted in `app.daily_pick` with a **7-day TTL**. There are no
opaque match percentages, streaks, gamification, or Web Push.

## Generation flow (Python worker)

`loker_ai.daily_picks.DailyPicksService` runs from the worker tick once per
WIB date (tracked in `app.daily_pick_run`; failed runs retry on the next tick;
stale `running` rows older than 30 minutes can be reclaimed). It uses a
LangGraph `StateGraph` per user (`prepare -> generate -> digest`).

1. **Schedule guard / run claim:** before 08:00 WIB returns `before_schedule`;
   `app.daily_pick_run` prevents duplicate runs and preserves counts/error type.
2. **Public jobs:** pages verified `gold.public_job` rows through Go
   `GET /v1/jobs?limit=100&offset=...` (`GO_API_URL`). The worker never reads
   raw JD or `gold.job_private`.
3. **Per active user:** loads `job_preference` and profile skills/headline;
   excludes any job dismissed ever (`status='dismissed'`), any job in
   `app.application`, picks from previous days within the 7-day TTL, duplicate
   job keys/clusters, unverified rows, and jobs whose known salary in the same
   currency is below `min_salary`.
4. **Ranker v1 (hybrid):** keyword score = weighted matched skills (0.45),
   target role/title/role-family overlap (0.25), location/work-mode match
   (0.15), and seniority level match (0.15). When both the user's
   `loker_vectors.profile_embedding` and a candidate's
   `loker_vectors.job_embedding` are valid, the score blends keyword with
   cosine similarity (0.6/0.4). Missing, invalid, or unavailable vectors
   gracefully fall back to keyword-only scores. Final ordering is stable:
   score desc, `posted_at` desc, `job_key` asc. Company diversity caps at two
   picks per company, relaxing only when needed to reach the five-pick minimum.
5. **Why this pick:** stores `reason` (readable summary), `matched_skills`,
   and `reason_details` JSON (`skills`, `role`, `location`, `level`) from
   matched facets; never stores/exposes a percentage. Only safe public job
   snapshot fields are persisted (no description/raw JD).
6. **Persistence/TTL:** inserts ranked rows with `pick_date` (WIB),
   `rank`, internal `score`, `status='new'`, and
   `expires_at = now + 7 days`. Existing picks for today are not regenerated,
   so preference changes take effect on the next batch. Cleanup deletes
   expired non-dismissed picks; dismissed rows remain as durable suppression.
7. **Email digest data:** after picks are persisted, calls
   `enqueue_daily_picks_digest` for each user; the existing digest builder
   selects the top 3–5 picks (`new|viewed|saved`) and writes an idempotent
   `daily_picks_digest` row into `app.email_outbox` (`digest:<user>:<date>`),
   which the worker drains with the existing Resend/capture flow. Cadence
   `off`, suppression, inactive users, and <3 usable picks skip digest enqueue
   without failing picks. Digest failures keep picks and retry on the next
   tick without duplicating picks/digests.

Tests (`python/tests/test_daily_picks.py`) are offline with mocked Go job
client/fake repositories: schedule/WIB date, 5–8 count, deterministic dedupe,
dismissed/applied/recent/salary exclusions, fairness cap, preference-driven
ordering, explainable reasons/safe snapshots, hybrid embedding ranking +
graceful fallback, TTL expiry, digest hook, retry/idempotency, and worker
isolation/metrics.

## API (Go, authenticated cookies + CSRF for writes)

All routes scope by the authenticated session user; another user's pick id
returns `404`, and mutating/persisting never leaks cross-user data.

| Route | Purpose |
| --- | --- |
| `GET /v1/me/daily-picks` | Today's WIB-date feed envelope (`pick_date`, `timezone`, `items`, `total`, `unreviewed_count`, `reviewed`); excludes dismissed and expired (`expires_at <= now`) rows. Score is not serialized. |
| `GET /v1/me/daily-picks/yesterday` | Same envelope for yesterday's WIB date. |
| `POST /v1/me/daily-picks/review` | Marks all of today's `new` picks `viewed`/read and returns the updated feed. |
| `POST /v1/me/daily-picks/{id}/viewed` | Marks one owned pick read; idempotent. |
| `POST /v1/me/daily-picks/{id}/dismiss` | Body `{"reason": "not_relevant"|"wrong_role"|"wrong_location"|"wrong_level"|"other"}`; sets `status='dismissed'`, reason, `dismissed_at`, and `viewed_at`; returns the pick. |
| `POST /v1/me/daily-picks/{id}/save` | Upserts `app.saved_job` from the pick snapshot and marks the pick `saved` (idempotent). |
| `GET/PATCH /v1/me/preferences` | Existing preferences endpoints feed the next daily batch. |

`GET /v1/jobs` also accepts `offset` (0..100000) and returns `offset` for
worker paging; default `offset=0` keeps existing API contracts. OpenAPI spec is
[`openapi.json`](openapi.json).

Migrations: [`0009_daily_picks.sql`](../db/migrations/0009_daily_picks.sql)
adds `expires_at`, `viewed_at`, `dismissed_at`, `reason_details`, dismissal
reason check, indexes, `app.daily_pick_run`, and `loker_ai*` DELETE grant on
`app.daily_pick`.

## In-app UI (`app/`)

- **`/picks`** (nav tab **Jobs**, with an unreviewed dot): segmented
  `Daily Picks (n)` | `All Jobs`; `Today's Picks` cards with `Why this pick`
  chips/lines, `Tailor / Apply` (public job link), `Save`, `Mark read` and
  `Not for me` → reason chips; bulk `Mark all read`; empty/paused/error states;
  responsive layout; subtle 150–200 ms fade/transition motion honoring
  `prefers-reduced-motion` (via `motionDuration` + global CSS).
- **`Yesterday's Picks`** accordion shows yesterday's non-dismissed picks.
- **Preferences** live under `Profile` → `Job preferences` (`#preferences`);
  `/settings` redirects to `/profile#preferences` for digest links. The
  existing email Daily Picks toggle maps to `daily_picks_cadence`.
- Browser writes flow through same-origin proxies
  `/api/app/daily-picks/review` and `/api/app/daily-picks/[id]/viewed|dismiss|save`
  → Go API with session cookies/CSRF.
- App tests (`app/tests/picks.test.ts`) cover helper formatting/link safety and
  a page-load smoke with mocked Go responses/401 redirect; `bun run check` and
  `bun run build` verify the SvelteKit surface.

## Configuration and live steps (host-only)

- `GO_API_URL` is already used by web SSR; worker compose now sets the internal
  API origin (`http://loker-prod-api:8080` / staging equivalent) so Daily Picks
  can page `/v1/jobs` without exposing a new DB role or credential.
- Optional: profile/job embeddings require the existing z6
  `loker-pipeline embed` timer & `loker_vectors` rows; absence is handled by
  keyword fallback (no OVMS call at request/worker Daily Picks time; no LLM
  needed).
- Live steps: apply migration `0009_daily_picks.sql` on staging/prod with the
  owner env via `cd go && go run ./cmd/migrate`; deploy API, worker (with
  `GO_API_URL`), and app images; seed/confirm an active user with preferences;
  wait for 08:00 WIB (or restart worker after 08:00) and verify
  `app.daily_pick_run` status/counts, `app.daily_pick` rows with
  `expires_at`, `/picks` UI, save/dismiss behavior, and captured/outbox digest
  metrics. No live host/service was contacted during implementation.
