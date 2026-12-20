# Public job contract (`gold.public_job`)

The public UI/API reads only `gold.public_job` from the ELT Postgres database
`loker` (via a restricted read-only role). Raw job descriptions stay private.
This document is the contract for Go, web, and Python consumers.

## Privacy boundary

- `silver.job.description` is raw source JD text and stays private.
- `gold.job_private` is an internal dbt view that exposes raw `description`
  plus internal keys/status. It is not granted to public-read roles or the Go
  API.
- `gold.public_job` never selects or contains `description`, raw JD text, or
  any derived copy of the raw JD.
- Tables `bronze.*`, `silver.*`, `ops.*`, `config.*`, and other `gold.*`
  relations are not readable by the public-read roles.
- Web pages must not connect to `loker` or query z6 directly; they consume the
  Go API. Python AI/worker may use internal data through its own internal
  role/lane, never the public-read role.

## Status and publication policy

A job is published in `gold.public_job` only when all of these hold:

1. `silver.job.status = 'active'`. Rows with `stale`, `closed`, or `zombie`
   status are never published. Status transitions are owned by the ELT
   pipeline (`run_sweep`, `stale_update`, `zombie_update`).
2. `last_verified_at` is present and no older than the source TTL
   (`config.source.ttl_days`, default `7` days), matching the stale cutoff.
3. `expires_at` is absent or in the future.
4. Required safe fields exist: non-empty `title`, `company`, and a valid
   `http(s)` canonical URL.
5. Cross-source dedupe: active candidates are grouped with the existing
   `gold.job_cluster.cluster_key`. Exactly one representative is published per
   `cluster_key`, chosen by `eligible DESC, score DESC, last_verified_at DESC,
   last_seen DESC, job_key ASC`.

The contract is a dbt view (`elt/dbt/models/gold/public_job.sql`) refreshed by
`dbt build` (part of digest/nightly runs). There is no separate sync job.

## Keys and identity

| Key | Type | Rules |
| --- | --- | --- |
| `job_key` | `bigint` | Stable numeric job id from `silver.job.job_key`; primary key, unique, not null. Used by app `saved_job`/`application` references. |
| `slug` | `text` | Stable public URL id, `<title-slug>-<job_key>`; unique, not null. Safe for `/jobs/{slug}`. |
| `cluster_key` | `text` | Dedupe group from `gold.job_cluster`; unique in `public_job` because one row is published per cluster. |

## Fields and types

| Column | Type | Null? | Notes |
| --- | --- | --- | --- |
| `job_key` | `bigint` | no | Stable numeric id; `job_key` is unique. |
| `slug` | `text` | no | Stable URL slug; unique. |
| `cluster_key` | `text` | no | Existing `gold.job_cluster` dedupe key; unique here. |
| `title` | `text` | no | Trimmed canonical job title. |
| `company` | `text` | no | Trimmed company name; rows without a company are omitted. |
| `company_domain` | `text` | yes | Lowercase hostname (`example.co.id`); only non-null when `company_verified` is true and format is valid. |
| `company_logo_url` | `text` | yes | HTTPS URL; only non-null when `company_verified` is true and URL is valid. |
| `company_verified` | `boolean` | no | Whether company domain/logo metadata is verified for safe public use. |
| `location` | `text` | no | Trimmed source location; falls back to `Indonesia` when absent. |
| `work_arrangement` | `text` | no | One of `remote`, `hybrid`, `onsite`, `unknown`. Normalized from metadata/source fields. |
| `employment_type` | `text` | no | One of `full_time`, `part_time`, `contract`, `temporary`, `freelance`, `internship`, `unspecified`. |
| `salary_min` | `bigint` | yes | Structured minimum annual/monthly amount in source units; null if unknown. Invalid ranges are nulled. |
| `salary_max` | `bigint` | yes | Structured maximum amount; null if unknown. |
| `salary_currency` | `text` | yes | Uppercase ISO currency (defaults to `IDR` when structured salary exists); null if no structured salary. |
| `salary_display` | `text` | no | Human-readable salary, or `Not disclosed`. |
| `role_family` | `text` | yes | Taxonomy family (`data_ai`, `risk_aml`, `programs`, `finance_audit`) if known; no empty strings. |
| `level` | `text` | yes | One of `internship`, `entry`, `mid`, `senior`, `lead` if known; no empty strings. |
| `summary` | `text` | no | Safe 2-3 sentence summary. Uses AI-distilled `silver.job.summary` when populated; otherwise a metadata-only 2-sentence fallback. Never copies raw JD. |
| `skill_tags` | `text[]` | no | Normalized lowercase distinct skill tags from `silver.job.skill_tags`; empty array means no tags yet. |
| `apply_url` | `text` | no | Valid `http(s)` URL; uses safe `apply_url` when valid, otherwise the canonical job URL. |
| `source` | `text` | no | Source portal identifier (e.g. `linkedin`, `glints`, `kitalulus`). |
| `verified` | `boolean` | no | True for every published row (active + fresh + unexpired), enforced by dbt tests. |
| `last_verified_at` | `timestamptz` | no | Last successful verification timestamp; within source TTL. |
| `posted_at` | `timestamptz` | no | Source posting timestamp; falls back to `first_seen` when absent. |

SQL `NULL` is used for unknown optional values; required text columns are
non-empty (no `''`). Consumers should handle nullable salary, domain/logo,
role family, and level fields.

## Apply URL and company rules

- `apply_url` and `company_logo_url` must match `^https?://[^[:space:]]+$`
  (`company_logo_url` requires `https://`).
- `company_domain` must match `^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$`.
- Company domain/logo are exposed only when `company_verified = true`; dbt
  tests assert unverified metadata is not exposed and all filtered values are
  well formed.
- `company_verified` also gates future enrichment; default is `false`.

## Safe enrichment columns (internal)

Migration `elt/sql/migrations/0005_public_job_contract.sql` adds these internal
columns to `silver.job` for the extractor/AI pipeline to populate:

- `summary text` — AI-distilled 2-3 sentence summary (safe for public).
- `skill_tags text[] NOT NULL DEFAULT '{}'` — public skill tags.
- `level text` — normalized level; `public_job` derives a title-based fallback
  when null.
- `company_domain text`, `company_logo_url text`, `company_verified boolean`.

`gold.job_private` exposes raw `description` only to internal roles.

## Roles and grants

| Role | Database | Grants |
| --- | --- | --- |
| `loker_gold_ro` (prod) / `loker_gold_ro_staging` (staging) | `loker` | `CONNECT` + `USAGE` on `gold` + `SELECT` on `gold.public_job` **only**. No access to `gold.job_private`, other gold tables, `silver`, `bronze`, `ops`, or `config`; no writes/DDL. |

Migration `0005_public_job_contract.sql` revokes existing broad `gold.*` grants
and default table privileges from those roles, then grants only
`gold.public_job`. dbt post-hooks call `gold.grant_public_job_read()` for
`public_job` and `gold.protect_job_private()` for `job_private`, so newly built
objects keep the same boundary. `loker_web` (Grafana) keeps its existing
internal gold/ops read access except `gold.job_private` is explicitly revoked.

The Go API uses role `loker_gold_ro` / `loker_gold_ro_staging` through
`GOLD_DATABASE_URL` (separate from the app DB `DATABASE_URL`). The app never
writes to `loker`.

## Go API sample

Endpoints (see `go/cmd/api/jobs.go`):

- `GET /v1/jobs?limit=20` — active safe jobs, newest first; `limit` 1..100
  (default 20) and optional `offset` 0..100000 (default 0, used by the
  Python worker to page Daily Picks candidates). Returns
  `{"jobs": [...], "count": N, "offset": M}`.
- `GET /v1/jobs/{slug}` — one safe job or 404. If `ELT_DATABASE_URL` is
  configured and the slug is closed/stale/expired, returns `410` with tombstone
  metadata (`status`, `status_reason`, `last_checked_at`, `apply_disabled`).
- `POST /v1/jobs/{slug}/report` — public close report with JSON
  `{"reason":"closed"}` (allowed reasons `closed`, `expired`, `not_found`,
  `other`; free text is discarded). Auth is optional; reporter identity is
  hashed with `LOKER_REPORT_HASH_SALT` (or the shared default salt) before
  storage. One report per reporter/job in `app.close_report` and ELT
  `ops.close_report`; threshold ≥2 unique reports, or 1 when `last_verified_at`
  is older than 3 days, marks the job `stale` (`status_reason='user_report'`)
  and queues it for the priority sweeper. First report returns `201`; duplicate
  returns `200`; missing/unpublished slug returns `404`.

The API selects an explicit column list matching the table above; raw JD is not
in the Go struct or SQL query. Close-report writes use the narrow
`ELT_DATABASE_URL` role grants from `elt/sql/migrations/0009_freshness_v2.sql`
(`ops.close_report`, status fields on `silver.job`, and `gold.public_job_tombstone`
only; never `gold.job_private`). When `GOLD_DATABASE_URL` is unset the read
endpoints return `503 {"error":"jobs storage unavailable"}`; `/healthz` stays
available.

Sample `GET /v1/jobs` response item:

```json
{
  "job_key": 7,
  "slug": "data-analyst-7",
  "cluster_key": "8f2c...",
  "title": "Data Analyst",
  "company": "Example",
  "company_domain": "example.co.id",
  "company_logo_url": null,
  "company_verified": true,
  "location": "Jakarta",
  "work_arrangement": "hybrid",
  "employment_type": "full_time",
  "salary_min": 10000000,
  "salary_max": 15000000,
  "salary_currency": "IDR",
  "salary_display": "IDR 10,000,000 - 15,000,000",
  "role_family": "data_ai",
  "level": "entry",
  "summary": "Data Analyst at Example. Hybrid full time role in Jakarta, listed via glints.",
  "skill_tags": ["python", "sql"],
  "apply_url": "https://example.co.id/jobs/7",
  "source": "glints",
  "verified": true,
  "last_verified_at": "2026-12-19T02:15:00Z",
  "posted_at": "2026-12-18T09:00:00Z"
}
```

## Consumer usage

### Web (`web/`)

- Fetch from `PUBLIC_API_ORIGIN` (e.g. `/v1/jobs`, `/v1/jobs/{slug}`); never
  connect to Postgres `loker` or z6.
- Render only the documented fields; never query `gold.job_private` or
  `silver.job.description`.
- Treat `summary`, `salary_display`, `skill_tags` as display data; escape text
  in HTML.

### Go (`go/`)

- Connect with `GOLD_DATABASE_URL` (`loker_gold_ro` / staging role).
- Read `gold.public_job` only; do not join `silver.*` or select raw
  descriptions in public handlers.
- Apply `verified`/`public_job` filtering as defense in depth even though all
  rows are already active/fresh.

### Python (`python/`, `elt/`)

- Public-grade context uses `gold.public_job` (no raw description).
- Internal AI/extractor code that needs raw JD uses an internal role/lane and
  writes safe fields back to `silver.job.summary`/`skill_tags`/`level` for dbt
  to publish; it must not copy raw JD into public fields.

## Sample SQL

```sql
-- Public list, safe fields only. stale/closed/zombie rows are already absent.
SELECT job_key, slug, title, company, location, work_arrangement,
       employment_type, salary_display, role_family, level, summary,
       skill_tags, apply_url, source, verified, last_verified_at, posted_at
FROM gold.public_job
WHERE verified
ORDER BY posted_at DESC, last_verified_at DESC, job_key DESC
LIMIT 20;

-- Detail by slug
SELECT * FROM gold.public_job WHERE slug = 'data-analyst-7';
```

## dbt tests / constraints

Defined in `elt/dbt/models/schema.yml` and `elt/dbt/tests/`:

- Primary/unique keys: `job_key`, `slug`, `cluster_key` (`not_null`, `unique`).
- Required non-empty fields and null rules (`public_job_fields_valid.sql`).
- URL/domain formats, verified-only company metadata, salary range/currency,
  enum values, skill tag emptiness, `verified = true`, no future `posted_at`.
- Status/freshness: only `active`, non-null `last_verified_at`, unexpired,
  verified within source TTL (`public_job_fresh_active.sql`); freshness status
  totals remain bounded/consistent (`job_freshness_statuses_valid.sql`).
- Source coverage: JD description counters and rates stay bounded/consistent
  per source and map to `config.source` (`jd_coverage_valid.sql`), plus
  extraction rates (`assert_extraction_coverage_rates.sql`).
- Privacy: `public_job` has no raw JD columns, `job_private.description` exists,
  and raw description text never appears in public `summary`
  (`public_job_no_raw_jd.sql`).
- Field contract parity: `elt/tests/test_contract.py` + sample snapshots compare
  docs, dbt `public_job` columns, `go/cmd/api/jobs.go` JSON tags/columns, and
  sanitized web-facing API response snapshots.

Run locally against Postgres (ephemeral only; never production):

```bash
cd elt
uv run dbt parse --project-dir dbt --profiles-dir dbt
# optional deterministic sanitized fixtures make freshness/contract tests non-vacuous:
psql "$LOKER_PG_DSN" -v ON_ERROR_STOP=1 -f tests/fixtures/dbt_seed.sql
uv run dbt build --project-dir dbt --profiles-dir dbt
```
