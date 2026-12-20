from __future__ import annotations

import yaml
from pathlib import Path

from loker_pipeline.adapters import REGISTRY
from loker_pipeline.config import (
    build_config_rows,
    load_cfg,
    load_env,
    sources_map,
    sync_config,
)

ROOT = Path(__file__).resolve().parent.parent


def test_sources_yaml_documents_detail_strategy_and_notes():
    cfg = load_cfg(force=True)
    srcs = sources_map(cfg)
    assert len(srcs) == 40
    for name, spec in srcs.items():
        assert spec.get("notes"), f"{name} missing notes"
        assert spec.get("detail_strategy"), f"{name} missing detail_strategy"
    for name in ("accenture", "pwc", "pwc_campus", "dbs", "jobstreet"):
        assert srcs[name].get("detail_blocked_reason")
    rows = build_config_rows(cfg)["sources"]
    by_source = {r["source"]: r for r in rows}
    assert by_source["accenture"]["detail_strategy"] == "workday_cxs_session_browser"
    assert by_source["jobstreet"]["detail_blocked_reason"]


def test_sources_yaml_is_strict_yaml():
    raw = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text())
    assert "sources" in raw and len(raw["sources"]) == 40


def test_build_config_rows_expands_sources_taxonomy_and_queries():
    cfg = load_cfg(force=True)
    rows = build_config_rows(cfg)
    sources = {r["source"]: r for r in rows["sources"]}
    assert len(sources) == 40
    assert sources["glints"]["ttl_days"] == 7
    assert sources["pwc"]["ttl_days"] == 14
    assert sources["pwc"]["zombie_after_days"] == 30
    assert all(r["enabled"] for r in rows["sources"])
    assert all(r["adapter"] in REGISTRY for r in rows["sources"])

    assert rows["taxonomy"]
    assert rows["title_rules"]
    assert rows["locations"]

    queries = rows["queries"]
    ids = [q["query_id"] for q in queries]
    assert len(ids) == len(set(ids))
    assert [q["sort"] for q in queries] == list(range(len(queries)))
    discovery = [q for q in queries if q["tier"] == "discovery"]
    nightly = [q for q in queries if q["tier"] == "nightly"]
    weekly = [q for q in queries if q["tier"] == "weekly"]
    assert discovery and nightly and weekly
    assert all(q["shard"] is None for q in discovery)
    weekdays = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
    assert all(q["shard"] is None or q["shard"] in weekdays for q in nightly)
    assert any(q["shard"] in weekdays for q in nightly)
    assert all(q["shard"] == "sun" for q in weekly)
    assert {q["source"] for q in weekly} == {"remotive"}
    assert any(q["source"] == "hn_whoishiring" and q["shard"] is None for q in nightly)
    assert any(q["source"] == "bca" and q["shard"] is None for q in nightly)
    linkedin = [q for q in nightly if q["source"] == "linkedin"]
    jobstreet = [q for q in nightly if q["source"] == "jobstreet"]
    assert len(linkedin) > 5 and len(jobstreet) > 4
    assert {q["shard"] for q in linkedin} == weekdays
    assert {q["shard"] for q in jobstreet} == weekdays
    assert all(q["shard"] in weekdays for q in linkedin + jobstreet)


def test_load_env_reads_sanitized_file_and_ignores_comments(monkeypatch, tmp_path):
    for name in ("LOKER_TEST_ENV_A", "LOKER_TEST_ENV_B", "LOKER_TEST_ENV_C"):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / "env"
    env_file.write_text(
        "# comment only\n\nLOKER_TEST_ENV_A=dummy-value\n"
        "LOKER_TEST_ENV_B = value=with=equals \n"
        "not-a-pair\n"
    )
    monkeypatch.setenv("LOKER_ENV_FILE", str(env_file))
    load_env()
    import os

    assert os.environ["LOKER_TEST_ENV_A"] == "dummy-value"
    assert os.environ["LOKER_TEST_ENV_B"] == "value=with=equals"
    assert "LOKER_TEST_ENV_C" not in os.environ


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((" ".join(sql.split()), params))
        return self

    def executemany(self, sql, rows):
        self.conn.bulk_calls.append((" ".join(sql.split()), list(rows)))
        return self


class FakeConn:
    def __init__(self):
        self.calls = []
        self.bulk_calls = []
        self.commits = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1


def test_sync_config_upserts_rows_and_cleans_stale_entries():
    conn = FakeConn()
    cfg = {
        "sources_yaml": {
            "sources": {
                "alpha": {
                    "adapter": "alpha", "enabled": True, "rate_rps": 1, "jitter_ms": 0,
                    "tier": "keyword", "zombie_after_days": 7,
                    "detail_strategy": "html_detail", "notes": "fixture",
                },
            },
        },
        "taxonomy": {
            "families": {"data_ai": {"include": ["data analyst"], "exclude": []}},
            "title_rules": {"noise": ["sales"], "block": [], "boost": ["junior"]},
            "locations": {"cities": ["jakarta"], "districts": [], "special": ["remote"]},
        },
        "queries": {"discovery": {"alpha": ["data analyst"]}},
    }
    counts = sync_config(conn, cfg)
    assert counts == {
        "sources": 1, "queries": 1, "taxonomy": 1, "title_rules": 2, "locations": 2,
    }
    assert conn.commits == 1
    sqls = [sql for sql, _ in conn.calls]
    assert any(sql.startswith("INSERT INTO config.source") for sql in sqls)
    assert any(sql == "DELETE FROM config.taxonomy" for sql in sqls)
    assert any(sql == "DELETE FROM config.query WHERE NOT (query_id = ANY(%s))" for sql in sqls)
    inserts = [params for sql, params in conn.calls if sql.startswith("INSERT INTO config.source")]
    assert inserts[0]["ttl_days"] == 7
    assert inserts[0]["detail_strategy"] == "html_detail"
    assert conn.bulk_calls[0][1][0]["family"] == "data_ai"
