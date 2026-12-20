from __future__ import annotations

from pathlib import Path

from loker_pipeline import ingest
from loker_pipeline.fetcher import FetchResult

FIXTURES = Path(__file__).parent / "fixtures"


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.result = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((sql, params))
        norm = " ".join(sql.split())
        if "WITH ranked AS" in norm:
            self.result = list(self.conn.pool)
            self.conn.pool_params = params
        elif norm.startswith("SELECT source, used FROM ops.sweep_budget"):
            self.result = []
        elif norm.startswith("INSERT INTO ops.sweep_budget"):
            self.result = [{"used": 1}]
        elif norm.startswith("SELECT count(*) AS open_reports"):
            self.result = [{"open_reports": 0}]
        elif norm.startswith("UPDATE silver.job j SET status = 'stale'"):
            self.rowcount = self.conn.stale_count
        elif norm.startswith("UPDATE silver.job j SET status = 'zombie'"):
            self.rowcount = self.conn.zombie_count
        elif "RETURNING fetch_id" in norm:
            self.result = [{"fetch_id": self.conn.next_fetch_id()}]
        else:
            self.result = []
        return self

    def fetchall(self):
        return list(self.result)

    def fetchone(self):
        return self.result[0] if self.result else None


class FakeConn:
    def __init__(self, pool=None, stale_count=0, zombie_count=0):
        self.pool = pool or []
        self.stale_count = stale_count
        self.zombie_count = zombie_count
        self.calls: list[tuple] = []
        self.pool_params = None
        self.commits = 0
        self.rollbacks = 0
        self._fetch_id = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def next_fetch_id(self):
        self._fetch_id += 1
        return self._fetch_id


class FakeFetcher:
    instances: list["FakeFetcher"] = []
    responses: dict[str, dict] = {}

    def __init__(self, conn, run_id, cfg=None):
        self.conn = conn
        self.run_id = run_id
        self._blocked = set()
        self.blocked_reasons = {}
        self.requests_made = 0
        self.parse_marks = []
        self.requested = []
        self.__class__.instances.append(self)

    def request(self, source, query_id, url, timeout=20, persist_body=True):
        self.requests_made += 1
        self.requested.append((source, query_id, url))
        spec = self.responses[url]
        if spec.get("blocked"):
            self._blocked.add(source)
            self.blocked_reasons[source] = "429 circuit breaker"
            raise ingest.SourceBlocked(f"{source}: circuit breaker open")
        return FetchResult(
            fetch_id=self.conn.next_fetch_id(),
            url=url,
            final_url=spec.get("final_url"),
            status=spec["status"],
            body_bytes=spec.get("body", b""),
            error=spec.get("error"),
            duration_ms=1,
            source=source,
        )

    def mark_parse(self, fetch_id, ok, error=None):
        self.parse_marks.append((fetch_id, ok, error))


def _job(job_key: int, source: str = "glints", status: str = "active") -> dict:
    return {
        "job_key": job_key,
        "source": source,
        "canonical_url": f"https://example.invalid/jobs/{job_key}",
        "status": status,
    }


def test_sweep_transitions_closed_soft404_redirect_active_and_transient(monkeypatch):
    FakeFetcher.instances = []
    FakeFetcher.responses = {
        "https://example.invalid/jobs/1": {"status": 404},
        "https://example.invalid/jobs/2": {"status": 410},
        "https://example.invalid/jobs/3": {
            "status": 200, "body": (FIXTURES / "sweep_soft404.html").read_bytes(),
        },
        "https://example.invalid/jobs/4": {
            "status": 200,
            "body": (FIXTURES / "sweep_active.html").read_bytes(),
            "final_url": "https://example.invalid/search?q=data",
        },
        "https://example.invalid/jobs/5": {
            "status": 200, "body": (FIXTURES / "sweep_active.html").read_bytes(),
            "final_url": "https://example.invalid/jobs/5",
        },
        "https://example.invalid/jobs/6": {"status": 503},
    }
    pool = [_job(i, status="stale" if i == 5 else "active") for i in range(1, 7)]
    conn = FakeConn(pool=pool)
    monkeypatch.setenv("LOKER_SWEEP_LINKEDIN_BUDGET", "0")
    monkeypatch.setenv("LOKER_SWEEP_JOBSTREET_BUDGET", "0")
    monkeypatch.setattr(ingest, "Fetcher", FakeFetcher)

    result = ingest.run_sweep(conn, budget=10)

    assert result["pool"] == 6
    assert result["closed"] == 4
    assert result["soft404"] == 1
    assert result["redirect_home"] == 1
    assert result["active"] == 1
    assert result["transient"] == 1
    assert result["errors"] == 0
    assert result["requests_made"] == 6
    assert result["per_source_used"] == {"glints": 6}

    closed_keys = []
    active_keys = []
    pool_sql = ""
    for sql, params in conn.calls:
        norm = " ".join(sql.split())
        if "WITH ranked AS" in norm:
            pool_sql = norm
        if "SET status = 'closed'" in norm and "status_reason = %s" in norm and params:
            closed_keys.append(params[-1])
        if "SET last_seen = %s" in norm and "status = 'active'" in norm:
            active_keys.append(params[-1])
    assert closed_keys == [1, 2, 3, 4]
    # Job 5 was stale and verified 200 -> active; job 6 transient untouched.
    assert active_keys == [5]
    # Priority sweeper checks user reports first, then oldest verified/seen.
    assert "ops.close_report" in pool_sql
    assert "COALESCE(j.last_verified_at, j.last_seen) ASC" in pool_sql

    fetcher = FakeFetcher.instances[-1]
    assert fetcher.requests_made == 6
    parse_by_fetch = {fid: ok for fid, ok, _err in fetcher.parse_marks}
    assert parse_by_fetch[1] is True  # closed
    assert parse_by_fetch[5] is True  # verified active
    assert parse_by_fetch[6] is False  # transient 503

    # Budget-0 LinkedIn/JobStreet sources receive no per-source pool slots.
    assert conn.pool_params is not None
    assert conn.pool_params[1:4] == (0, 0, 10)

    final_update = conn.calls[-1]
    assert "UPDATE ops.run SET finished_at=now(), status='ok'" in final_update[0]


def test_sweep_respects_per_source_budget_and_blocked_sources(monkeypatch):
    FakeFetcher.instances = []
    FakeFetcher.responses = {
        "https://example.invalid/jobs/1": {
            "status": 200, "body": (FIXTURES / "sweep_active.html").read_bytes(),
            "final_url": "https://example.invalid/jobs/1",
        },
        "https://example.invalid/jobs/2": {"status": 404},
        "https://example.invalid/jobs/3": {"blocked": True},
    }
    pool = [_job(1, "linkedin"), _job(2, "linkedin"), _job(3, "glints")]
    conn = FakeConn(pool=pool)
    monkeypatch.setenv("LOKER_SWEEP_LINKEDIN_BUDGET", "1")
    monkeypatch.setenv("LOKER_SWEEP_JOBSTREET_BUDGET", "0")
    monkeypatch.setattr(ingest, "Fetcher", FakeFetcher)

    result = ingest.run_sweep(conn, budget=10)

    assert result["active"] == 1
    assert result["closed"] == 0
    assert result["skipped_budget"] == 2
    assert result["errors"] == 0
    assert result["per_source_used"] == {"linkedin": 1}
    assert result["blocked_sources"] == {"glints": "429 circuit breaker"}
    assert any("INSERT INTO ops.sweep_budget" in sql for sql, _ in conn.calls)
    fetcher = FakeFetcher.instances[-1]
    assert fetcher.requested == [
        ("linkedin", "sweep", "https://example.invalid/jobs/1"),
        ("glints", "sweep", "https://example.invalid/jobs/3"),
    ]


def test_stale_and_zombie_updates_issue_expected_sql_and_return_rowcounts():
    conn = FakeConn(stale_count=4, zombie_count=2)

    assert ingest.stale_update(conn) == 4
    stale_sql, stale_params = conn.calls[-1]
    assert "SET status = 'stale'" in stale_sql
    assert "status_reason = 'ttl_expired'" in stale_sql
    assert "status = 'active'" in stale_sql
    assert "ttl_days" in stale_sql
    assert stale_params is not None and len(stale_params) == 2

    assert ingest.zombie_update(conn) == 2
    zombie_sql, zombie_params = conn.calls[-1]
    assert "SET status = 'zombie'" in zombie_sql
    assert "status IN ('active', 'stale')" in zombie_sql
    assert "zombie_after_days" in zombie_sql
    assert zombie_params is not None and len(zombie_params) == 1
    assert conn.commits == 2


class IngestCursor:
    def __init__(self, conn):
        self.conn = conn
        self.result = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.conn.calls.append((" ".join(sql.split()), params))
        if sql.startswith("INSERT INTO ops.run ("):
            self.result = []
        elif "INSERT INTO silver.ingest_error" in sql:
            self.conn.ingest_errors.append(params)
            self.result = []
        elif "INSERT INTO ops.run_query_stat" in sql:
            self.conn.query_stats.append(params)
            self.result = []
        else:
            self.result = []
        return self

    def fetchall(self):
        return list(self.result)

    def fetchone(self):
        return self.result[0] if self.result else None


class IngestConn(FakeConn):
    def __init__(self):
        super().__init__()
        self.ingest_errors: list[tuple] = []
        self.query_stats: list[tuple] = []

    def cursor(self):
        return IngestCursor(self)


def test_run_ingest_records_source_adapter_error_without_secrets(monkeypatch):
    conn = IngestConn()

    class FakeIngestFetcher:
        def __init__(self, conn, run_id, cfg=None):
            self.shared = {}
            self.blocked_reasons = {}
            self.requests_made = 0

    secret_token = "dummy-" + "token-value"
    secret_key = "dummy-" + "key-value"

    def failing_adapter(ctx, q):
        raise RuntimeError(
            "upstream denied " + "Authorization: " + "Bearer " + secret_token
            + " value; api_" + "key" + "=" + secret_key
        )

    cfg = {
        "sources_yaml": {"sources": {"test_source": {"enabled": True, "adapter": "bad"}}},
        "taxonomy": {},
    }
    monkeypatch.setattr(ingest, "Fetcher", FakeIngestFetcher)
    monkeypatch.setattr(ingest, "REGISTRY", {"bad": failing_adapter})
    monkeypatch.setattr(
        ingest, "select_queries",
        lambda conn, kind, only_source=None, limit=None: [{
            "query_id": "test.q1", "source": "test_source", "keyword": "data", "params": {},
        }],
    )

    out = ingest.run_ingest(conn, "discovery", cfg=cfg)

    assert out["errors"] == 1
    assert out["queries"] == 1
    assert len(conn.ingest_errors) == 1
    run_id, source, query_id, error = conn.ingest_errors[0]
    assert source == "test_source"
    assert query_id == "test.q1"
    assert secret_token not in error
    assert secret_key not in error
    assert "[redacted]" in error
    assert len(error) <= 300

    stat = conn.query_stats[0]
    assert stat[2] == "test_source"
    assert secret_token not in stat[7]
    assert secret_key not in stat[7]


def test_run_ingest_records_adapter_not_found(monkeypatch):
    conn = IngestConn()

    class FakeIngestFetcher:
        def __init__(self, conn, run_id, cfg=None):
            self.shared = {}
            self.blocked_reasons = {}
            self.requests_made = 0

    cfg = {
        "sources_yaml": {"sources": {"test_source": {"enabled": True, "adapter": "missing"}}},
        "taxonomy": {},
    }
    monkeypatch.setattr(ingest, "Fetcher", FakeIngestFetcher)
    monkeypatch.setattr(
        ingest, "select_queries",
        lambda conn, kind, only_source=None, limit=None: [{
            "query_id": "test.q2", "source": "test_source", "keyword": None, "params": {},
        }],
    )
    out = ingest.run_ingest(conn, "discovery", cfg=cfg)
    assert out["errors"] == 1
    assert conn.ingest_errors[0][3] == "adapter not found: missing"
