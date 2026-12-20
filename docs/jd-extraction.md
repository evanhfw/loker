# Structured JD extraction (`elt/`)

Issue #10 adds a deterministic rules + taxonomy JD extractor on top of `silver.job`.
It runs offline (no LLM, no network) and extracts structured fields per active job,
cached by `content_hash`.

## Output schema

Public payload stored in `silver.job_extract.payload` and exposed as
`gold.public_job.extraction` (JSONB, `schema_version = 1`):

| Key | Type | Notes |
| --- | --- | --- |
| `schema_version` | integer | Currently `1` |
| `skills` | `string[]` | Canonical skill names, sorted; `[]` when none found |
| `min_years` | integer \| null | Minimum stated experience years; never invented |
| `max_years` | integer \| null | Upper bound only when the JD states one |
| `level` | enum \| null | `internship`, `entry`, `junior`, `mid`, `senior` |
| `summary_2sent` | string \| null | JD-only summary, max 2 sentences / 300 chars; null without JD |
| `work_arrangement` | enum \| null | `remote`, `hybrid`, `onsite` |
| `employment_type` | enum \| null | `full_time`, `part_time`, `contract`, `internship`, `temporary`, `freelance` |
| `salary_min` | integer \| null | Structured source metadata only; never parsed from JD |
| `salary_max` | integer \| null | Structured source metadata only |
| `salary_currency` | string \| null | Source metadata only |
| `confidence` | object | Per-field `0..1` confidence or `null` when the field is null |
| `sources` | object | Per-field provenance (`title`, `description`, `location`, `source_metadata`, `years`, ...) |

Internal evidence (matched aliases, short matched spans) is stored separately in
`silver.job_extract.evidence` and is **not** part of `gold.public_job` or the public
JSON payload. Raw JD text/HTML is never stored in the summary or public contract.

### Missing data

- Missing fields stay `null` (or `[]` for skills); the extractor does not fill gaps
  from guesses.
- Salary is copied only from structured source columns (`silver.job.salary_*`);
  salary text in the description is ignored.
- `summary_2sent` is built only from the JD description (never from title metadata).
  Empty or HTML-only descriptions yield `null`, and HTML tags/scripts are stripped.

## Rules and taxonomy

- Skills live in [`elt/config/taxonomy.yaml`](../elt/config/taxonomy.yaml) under
  `skills` with canonical `name` + EN/ID `aliases` (for example `ml`/`pembelajaran
  mesin` → `Machine Learning`, `postgres` → `PostgreSQL`, `powerbi` → `Power BI`).
- `levels`, `work_arrangement_terms`, and `employment_type_terms` in the same file
  drive title/description signals.
- Level precedence: title keywords → explicit description level phrases → years
  fallback (`0` entry, `1` junior, `2–4` mid, `5+` senior). No signal → `null`.
- Years parse EN/ID ranges, `+`, `minimal/minimum/at least`, `up to/maksimal`, and
  fresh-graduate phrasing while ignoring contract durations.
- Summary picks up to two JD sentences, strips headings/HTML/URLs, and caps length;
  the same safety rules are enforced by `summary_is_safe` and dbt tests.

## Cache and runner

- Migration `elt/sql/migrations/0007_jd_extract.sql` creates `silver.job_extract`
  keyed by `content_hash` (`payload` public-safe JSON, `evidence` internal JSON).
- `loker-pipeline extract [--force] [--source S] [--limit N]` extracts all active
  jobs by default. On a rerun with unchanged `content_hash` every row is a cache hit.
  `nightly` and `digest` also run extraction before `dbt build`.
- `loker-pipeline status` reports cache and active-job extraction counts.

## Public contract and matching

`gold.public_job` (dbt view) is the public read contract for active jobs. It exposes
job metadata plus flattened `skills`, `min_years`, `max_years`, `level`,
`summary_2sent`, `work_arrangement`, `employment_type`, source salary columns,
`apply_url`, freshness fields, and `extraction` JSONB. It never selects raw
`description` or internal evidence. Matching consumes `skills` (canonical names),
`level`, `min_years`/`max_years`, `role_family`, and `location`/`work_arrangement`
from this view.

`gold.extraction_coverage` tracks per-source and overall active-job coverage
(description present, extracted, with skills/level/summary/min_years).

## Validation

- Unit tests: `elt/tests/test_extract.py` cover empty/HTML inputs, EN/ID skill
  synonyms, boundary safety, years, levels, arrangement/employment, salary source
  rules, summary safety, shape validation, and `content_hash` cache hits/force.
- Manual review set: `elt/tests/fixtures/jd_review_set.jsonl` has 40 sanitized
  English/Indonesian JDs. Latest local run (`elt/tests/review_eval.py`):
  skill precision `0.995`, skill recall `1.000`, level accuracy `1.000`,
  level macro precision/recall `1.000`, min_years accuracy `1.000`.
  Test thresholds: skills precision ≥ 0.85 / recall ≥ 0.80, level accuracy ≥ 0.85,
  level macro precision/recall ≥ 0.80, min_years accuracy ≥ 0.85.
- dbt tests validate enum values, JSON shape, summary safety/size, absence of raw
  description/evidence columns in `gold.public_job`, and coverage model grain.
- No live job boards are called by tests; all fixtures are sanitized local samples.
