from __future__ import annotations

import json
from pathlib import Path

from loker_pipeline import alerts, housekeeping
from loker_pipeline.adapters import REGISTRY


ROOT = Path(__file__).resolve().parents[2]


class AuditCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        norm = " ".join(sql.split())
        self.conn.calls.append((norm, params))
        if "FROM pg_class" in norm:
            self._rows = list(self.conn.relations)
        elif "INSERT INTO ops.housekeeping_backup" in norm:
            self.rowcount = self.conn.backup_counts.get(
                "backfill_sweep_parse_ok" if "backfill_sweep_parse_ok" in params else params[0], 3
            ) if params else 0
            self._rows = []
        elif "DELETE FROM" in norm:
            self.rowcount = self.conn.delete_counts.get(
                "purge_bronze_fetch_older_than_retention"
                if "bronze.fetch" in norm else "purge_legacy_seen", 2,
            )
            self._rows = []
        elif norm.startswith("UPDATE bronze.fetch"):
            self.rowcount = self.conn.update_count
            self._rows = []
        elif "INSERT INTO ops.housekeeping_log" in norm:
            self.conn.logs.append(params)
            self._rows = []
        elif norm.startswith("SELECT count(*) AS n FROM"):
            table = norm.split("FROM", 1)[1].strip().split()[0]
            value = self.conn.counts.get(table, 0)
            self._rows = [{"n": value}]
        else:
            self._rows = []
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self):
        self.calls = []
        self.logs = []
        self.relations = [
            {"schema_name": "gold", "relation_name": "legacy_table", "kind": "table"},
        ]
        self.backup_counts = {}
        self.delete_counts = {}
        self.update_count = 4
        self.counts = {
            "silver.ingest_error": 84,
            "ops.alert_log": 2,
            "ops.legacy_seen": 1876,
            "bronze.fetch": 500,
            "silver.job_query_hit": 3394,
            "silver.job": 4975,
            "ops.housekeeping_backup": 0,
        }
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return AuditCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def test_housekeeping_audit_is_dry_run_and_reports_legacy_relations():
    conn = FakeConn()
    out = housekeeping.run(conn, apply=False, retention_days=180)
    assert out["applied"] is False
    assert out["retention_days"] == 180
    assert out["ingest_error"]["total"] == 84
    assert out["alert_log"]["total"] == 2
    assert out["legacy_seen"]["total"] == 1876
    assert out["legacy_materialized_relations"][0]["relation_name"] == "legacy_table"
    assert "backfill_sweep_parse_ok" in out["planned_actions"]
    assert conn.commits == 0 and not conn.logs
    assert not any("DELETE FROM" in sql or "UPDATE bronze.fetch" in sql for sql, _ in conn.calls)


def test_housekeeping_apply_backs_up_before_mutating_and_logs():
    conn = FakeConn()
    out = housekeeping.run(conn, apply=True, run_id="hk-1", retention_days=180)
    assert out["applied"] is True
    assert out["results"]["backfill_sweep_parse_ok"] == 4
    assert out["results"]["purge_ingest_error_residue"] == 2
    assert out["results"]["purge_legacy_seen"] == 2
    assert conn.commits == 1
    assert len(conn.logs) == 5
    backup_indexes = [i for i, (sql, _) in enumerate(conn.calls)
                      if "INSERT INTO ops.housekeeping_backup" in sql]
    delete_indexes = [i for i, (sql, _) in enumerate(conn.calls) if sql.startswith("DELETE FROM")]
    update_indexes = [i for i, (sql, _) in enumerate(conn.calls)
                      if sql.startswith("UPDATE bronze.fetch")]
    assert backup_indexes and delete_indexes and update_indexes
    assert backup_indexes[0] < update_indexes[0]
    assert backup_indexes[1] < delete_indexes[0]
    assert any(params and 180 in params for sql, params in conn.calls
               if "make_interval" in sql and params)


def test_yield_drop_alert_is_sudden_drop_only():
    events = alerts.evaluate_yield_drops(
        [{"source": "alpha", "parsed": 2}, {"source": "beta", "parsed": 10}],
        [{"source": "alpha", "parsed": 20}, {"source": "beta", "parsed": 11}],
    )
    assert [e["source"] for e in events] == ["alpha"]
    assert events[0]["kind"] == "source_yield_drop"
    assert "90%" in events[0]["message"]
    assert alerts.evaluate_yield_drops(
        [{"source": "small", "parsed": 0}], [{"source": "small", "parsed": 4}]
    ) == []


def test_data_quality_dashboard_covers_required_panels_and_sources():
    path = ROOT / "observability" / "grafana" / "dashboards" / "loker-pipeline.json"
    dash = json.loads(path.read_text())
    titles = " ".join(p["title"].lower() for p in dash["panels"])
    assert "description coverage" in titles
    assert "status mix" in titles
    assert "duplicate clusters" in titles
    assert "source yield" in titles
    sql = "\n".join(
        target["rawSql"]
        for panel in dash["panels"]
        for target in panel.get("targets", [])
    )
    for relation in (
        "gold.jd_coverage", "ops.jd_coverage_snapshot", "gold.job_freshness",
        "gold.job_cluster", "gold.source_yield", "gold.source_quality",
    ):
        assert relation in sql
    assert all(panel["datasource"]["uid"] == "loker" for panel in dash["panels"])
    assert "hn_whoishiring" in REGISTRY
