# ELT housekeeping

Issue #29 housekeeping is **manual, auditable, and reversible**. It is not part of
`nightly`/`digest`, so normal pipeline runtime and schedules do not change.

## Command

```bash
cd elt
# audit only (default, no writes)
uv run loker-pipeline housekeeping
# apply cleanup (backs up rows first, logs every action, commits once)
uv run loker-pipeline housekeeping --apply --retention-days 180
```

`--retention-days` defaults to `180`. Migration `elt/sql/migrations/0008_housekeeping.sql`
creates `ops.housekeeping_backup` (JSONB copy of every affected row) and
`ops.housekeeping_log` (action, table, row counts, details, timestamps), plus
supporting retention indexes.

## What the audit reports

| Area | Report fields | Notes |
| --- | --- | --- |
| Test residue | `ingest_error`, `alert_log` totals + residue counts | `silver.ingest_error`: orphan `run_id` (not in `ops.run`) or older than retention; `ops.alert_log`: `kind='test'` or older than retention |
| Legacy seen keys | `legacy_seen.total` | Deleted after backup; `backfill` is complete and no runtime reads it |
| Bronze manifest | `bronze_fetch.total`, `sweep_parse_ok_null`, `old` | Sweep `parse_ok` nulls are filled from HTTP outcome; rows older than retention are purged |
| Query lineage | `job_query_hit` + `jobs` sections | Audit-only: orphan query ids, mismatched query source vs job source, jobs with no hit rows |
| Legacy materialized relations | `legacy_materialized_relations` | Audit-only: non-`job_cluster` tables/materialized views in `gold`, plus any materialized view outside `gold` |
| Backups | `housekeeping_backup_rows` | Existing backup row count |

Pre-issue audit baseline (host snapshot from `elt/TODO.md`, 19 Dec 2026): 84
`silver.ingest_error` rows, 2 `ops.alert_log` rows, 1.876 `ops.legacy_seen` keys,
45 sweep requests with `parse_ok IS NULL`, and 3.394 `job_query_hit` rows for
4.975 jobs. Run the command on the host to get current counts; do not copy raw
row content into issues or docs.

## Apply behaviour (`--apply`)

Each mutation copies matching rows into `ops.housekeeping_backup` before changing
or deleting them and appends one `ops.housekeeping_log` row:

1. `backfill_sweep_parse_ok` — `bronze.fetch` rows with `query_id='sweep'`,
   `parse_ok IS NULL` and an HTTP/error outcome get
   `parse_ok = http_status IN (200, 404, 410) AND btrim(error) = ''`.
2. `purge_ingest_error_residue` — orphan `run_id` or rows older than retention.
3. `purge_alert_log_residue` — `kind='test'` rows or rows older than retention.
4. `purge_legacy_seen` — all `ops.legacy_seen` keys (already stored in backup).
5. `purge_bronze_fetch_older_than_retention` — manifest rows older than retention
   (raw body files are already pruned after 21 days by `prune_raw`).

Run in one transaction; an error rolls back all actions. Running again is
idempotent (nothing matches unless new residue/old rows exist).

## Restore backups

Backups store `row_data` via `to_jsonb`, so any deleted row can be reinserted
from its table's row type. Example for `ops.legacy_seen`:

```sql
INSERT INTO ops.legacy_seen
SELECT r.*
FROM ops.housekeeping_backup b
CROSS JOIN LATERAL jsonb_populate_record(NULL::ops.legacy_seen, b.row_data) r
WHERE b.action = 'purge_legacy_seen'
ON CONFLICT DO NOTHING;
```

Use the matching `action` and `target_table` for `silver.ingest_error`,
`ops.alert_log`, or `bronze.fetch`. For `backfill_sweep_parse_ok`, the rows were
updated rather than deleted, so restore the old flags in place:

```sql
UPDATE bronze.fetch f
SET parse_ok = r.parse_ok,
    error = r.error
FROM ops.housekeeping_backup b
CROSS JOIN LATERAL jsonb_populate_record(NULL::bronze.fetch, b.row_data) r
WHERE b.action = 'backfill_sweep_parse_ok'
  AND f.fetch_id = r.fetch_id;
```

Keep backups until the next verified backup cycle; do not drop
`ops.housekeeping_backup` without an offline dump.

## Legacy materialized relations / lineage audit

- `legacy_materialized_relations` is audit-only: expected dbt materialized table
  is `gold.job_cluster`; everything else in `gold` should be a view. If a legacy
  table/materialized view is found, back it up with `pg_dump -t` or copy rows to
  `ops.housekeeping_backup` before manually dropping/rebuilding with
  `dbt build --select <model>`.
- `silver.job_query_hit` lineage is not deleted. `job_query_hit_orphan` finds
  `query_id`s no longer in `config.query` (old config revisions), and
  `job_query_hit_mismatched_source` finds hits pointing to another source's
  query. Missing hits for legacy `backfill` rows are expected (`jobs_without_hits`);
  use the audit output to decide whether a one-off lineage repair is worthwhile.
- `ops.legacy_seen` is safe to purge because `backfill` already moved its data
  into `ops.session*`/`silver.job`, and no pipeline code reads it at runtime.
