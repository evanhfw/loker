"""Reversible ELT housekeeping: audit residue, fill sweep parse_ok, purge old manifests.

`loker-pipeline housekeeping` is audit/dry-run by default. `--apply` first copies
affected rows into `ops.housekeeping_backup` and logs each action in
`ops.housekeeping_log` before deleting/updating. Legacy materialized relations and
job_query_hit lineage are audit-only (no automatic drop/delete).
"""
from __future__ import annotations

import json

DEFAULT_RETENTION_DAYS = 180


def _one(conn, sql: str, params=None) -> dict:
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        row = cur.fetchone()
    return row or {}


def _all(conn, sql: str, params=None) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return list(cur.fetchall())


def _count(conn, sql: str, params=None) -> int:
    row = _one(conn, sql, params)
    return int(row.get("n") or 0)


def _audit_queries(retention_days: int):
    # (key, section, sql, params)
    return [
        ("ingest_error_total", "ingest_error",
         "SELECT count(*) AS n FROM silver.ingest_error", ()),
        ("ingest_error_residue", "ingest_error",
         """SELECT count(*) AS n FROM silver.ingest_error e
            WHERE e.run_id IS NULL OR e.run_id = ''
               OR NOT EXISTS (SELECT 1 FROM ops.run r WHERE r.run_id = e.run_id)
               OR e.at < now() - make_interval(days => %s)""", (retention_days,)),
        ("alert_log_total", "alert_log",
         "SELECT count(*) AS n FROM ops.alert_log", ()),
        ("alert_log_residue", "alert_log",
         """SELECT count(*) AS n FROM ops.alert_log
            WHERE kind = 'test' OR at < now() - make_interval(days => %s)""",
         (retention_days,)),
        ("legacy_seen_total", "legacy_seen",
         "SELECT count(*) AS n FROM ops.legacy_seen", ()),
        ("bronze_fetch_total", "bronze_fetch",
         "SELECT count(*) AS n FROM bronze.fetch", ()),
        ("bronze_fetch_sweep_parse_ok_null", "bronze_fetch",
         """SELECT count(*) AS n FROM bronze.fetch
            WHERE query_id = 'sweep' AND parse_ok IS NULL""", ()),
        ("bronze_fetch_old", "bronze_fetch",
         """SELECT count(*) AS n FROM bronze.fetch
            WHERE requested_at < now() - make_interval(days => %s)""",
         (retention_days,)),
        ("job_query_hit_total", "job_query_hit",
         "SELECT count(*) AS n FROM silver.job_query_hit", ()),
        ("job_query_hit_orphan", "job_query_hit",
         """SELECT count(*) AS n FROM silver.job_query_hit h
            LEFT JOIN config.query q ON q.query_id = h.query_id
            WHERE q.query_id IS NULL""", ()),
        ("job_query_hit_mismatched_source", "job_query_hit",
         """SELECT count(*) AS n FROM silver.job_query_hit h
            JOIN silver.job j ON j.job_key = h.job_key
            JOIN config.query q ON q.query_id = h.query_id
            WHERE q.source <> j.source""", ()),
        ("jobs_total", "jobs", "SELECT count(*) AS n FROM silver.job", ()),
        ("jobs_with_hits", "jobs",
         """SELECT count(DISTINCT job_key) AS n FROM silver.job_query_hit""", ()),
        ("jobs_without_hits", "jobs",
         """SELECT count(*) AS n FROM silver.job j
            WHERE NOT EXISTS (
              SELECT 1 FROM silver.job_query_hit h WHERE h.job_key = j.job_key
            )""", ()),
    ]


def audit(conn, retention_days: int = DEFAULT_RETENTION_DAYS) -> dict:
    """Return housekeeping counts, lineage summary and legacy relation audit."""
    if retention_days < 1:
        raise ValueError("retention_days must be >= 1")
    out: dict = {"retention_days": int(retention_days)}
    for _key, section, sql, params in _audit_queries(retention_days):
        if section not in out:
            out[section] = {}
        out[section][_key.removeprefix(f"{section}_")] = _count(conn, sql, params)
    relations = _all(
        conn,
        """
        SELECT n.nspname AS schema_name, c.relname AS relation_name,
               CASE c.relkind WHEN 'r' THEN 'table'
                              WHEN 'm' THEN 'materialized_view'
                              ELSE c.relkind::text END AS kind
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE (n.nspname = 'gold' AND c.relkind IN ('r', 'm')
               AND c.relname <> 'job_cluster')
           OR c.relkind = 'm'
        ORDER BY 1, 2
        """,
    )
    out["legacy_materialized_relations"] = relations
    out["housekeeping_backup_rows"] = _count(
        conn, "SELECT count(*) AS n FROM ops.housekeeping_backup"
    )
    return out


def _backup(conn, action: str, target_table: str, predicate: str, params) -> int:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO ops.housekeeping_backup (action, target_table, row_data)
            SELECT %s, %s, to_jsonb(t)
            FROM {target_table} t
            WHERE {predicate}
            """,
            (action, target_table, *params),
        )
        return int(cur.rowcount or 0)


def _log(conn, run_id: str | None, action: str, target_table: str,
         rows_affected: int, details: dict) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ops.housekeeping_log
              (run_id, mode, action, target_table, rows_affected, details)
            VALUES (%s, 'apply', %s, %s, %s, %s::jsonb)
            """,
            (run_id, action, target_table, rows_affected, json.dumps(details)),
        )


def _delete_action(conn, run_id: str | None, action: str, target_table: str,
                   predicate: str, params, retention_days: int, **details) -> int:
    backed = _backup(conn, action, target_table, predicate, params)
    with conn.cursor() as cur:
        cur.execute(f"DELETE FROM {target_table} t WHERE {predicate}", params)
        deleted = int(cur.rowcount or 0)
    _log(conn, run_id, action, target_table, deleted,
         {"backed_up": backed, "retention_days": retention_days, **details})
    return deleted


def run(conn, *, apply: bool = False, run_id: str | None = None,
        retention_days: int = DEFAULT_RETENTION_DAYS) -> dict:
    """Audit only by default; with apply=True backup + mutate in one transaction."""
    report = audit(conn, retention_days=retention_days)
    report["applied"] = False
    if not apply:
        report["planned_actions"] = [
            "backfill_sweep_parse_ok",
            "purge_ingest_error_residue",
            "purge_alert_log_residue",
            "purge_legacy_seen",
            "purge_bronze_fetch_older_than_retention",
        ]
        return report
    try:
        results: dict[str, int] = {}

        backup_params = ()
        sweep_predicate = (
            "query_id = 'sweep' AND parse_ok IS NULL "
            "AND (http_status IS NOT NULL OR error IS NOT NULL)"
        )
        backed = _backup(conn, "backfill_sweep_parse_ok", "bronze.fetch",
                         sweep_predicate, backup_params)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE bronze.fetch
                SET parse_ok = COALESCE(http_status IN (200, 404, 410), false)
                               AND COALESCE(btrim(error), '') = ''
                WHERE {sweep_predicate}
                """
            )
            updated = int(cur.rowcount or 0)
        _log(conn, run_id, "backfill_sweep_parse_ok", "bronze.fetch", updated,
             {"backed_up": backed})
        results["backfill_sweep_parse_ok"] = updated

        ie_pred = (
            "t.run_id IS NULL OR t.run_id = '' "
            "OR NOT EXISTS (SELECT 1 FROM ops.run r WHERE r.run_id = t.run_id) "
            "OR t.at < now() - make_interval(days => %s)"
        )
        results["purge_ingest_error_residue"] = _delete_action(
            conn, run_id, "purge_ingest_error_residue", "silver.ingest_error",
            ie_pred, (retention_days,), retention_days,
        )

        al_pred = (
            "t.kind = 'test' OR t.at < now() - make_interval(days => %s)"
        )
        results["purge_alert_log_residue"] = _delete_action(
            conn, run_id, "purge_alert_log_residue", "ops.alert_log",
            al_pred, (retention_days,), retention_days,
        )

        results["purge_legacy_seen"] = _delete_action(
            conn, run_id, "purge_legacy_seen", "ops.legacy_seen",
            "true", (), retention_days,
        )

        old_pred = "t.requested_at < now() - make_interval(days => %s)"
        results["purge_bronze_fetch_older_than_retention"] = _delete_action(
            conn, run_id, "purge_bronze_fetch_older_than_retention", "bronze.fetch",
            old_pred, (retention_days,), retention_days,
        )

        conn.commit()
        report["applied"] = True
        report["results"] = results
        report["audit_after"] = audit(conn, retention_days=retention_days)
        return report
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
