from __future__ import annotations

import json
from pathlib import Path

import pytest

from loker_pipeline import embeddings

FIXTURES = Path(__file__).parent / "fixtures"


def _load_profiles() -> list[dict]:
    return json.loads((FIXTURES / "embedding_profiles.json").read_text())


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows: list[dict] = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.conn._execute(self, " ".join(sql.split()), params)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class FakeJobConn:
    def __init__(self, jobs: list[dict]):
        self.jobs = [dict(job) for job in jobs]
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def _execute(self, cursor: FakeCursor, sql: str, params):
        if "from gold.public_job" in sql.lower():
            cursor._rows = [dict(job) for job in self.jobs]
        else:
            raise AssertionError(f"unexpected elt SQL: {sql}")


class FakeVectorsConn:
    def __init__(self, *, profiles: list[dict] | None = None, storage: str = "vector"):
        self.jobs: dict[int, dict] = {}
        self.profiles: dict[str, dict] = {}
        self.profile_source: list[dict] = [dict(p) for p in (profiles or [])]
        self.sync_runs: list[dict] = []
        self.storage = {"job_embedding": storage, "profile_embedding": storage}
        self.upserts: list[dict] = []
        self.deletes: list[tuple[str, list]] = []
        self.commits = 0
        self.rollbacks = 0
        self._next_run_id = 1

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def _row(self, row: dict) -> dict:
        return {
            "job_key": row["job_key"],
            "user_id": row["user_id"],
            "model": row["model"],
            "model_version": row["model_version"],
            "dim": row["dim"],
            "content_hash": row["content_hash"],
        }

    def _execute(self, cursor: FakeCursor, sql: str, params):
        low = sql.lower()
        cursor._rows = []
        cursor.rowcount = 0
        if "insert into loker_vectors.sync_run" in low:
            run = {"id": self._next_run_id, "status": "running"}
            self._next_run_id += 1
            self.sync_runs.append(run)
            cursor._rows = [{"id": run["id"]}]
        elif "update loker_vectors.sync_run" in low:
            assert params is not None and len(params) == 16, params
            run = self.sync_runs[-1]
            run.update(
                {
                    "status": params[0],
                    "jobs_seen": params[1],
                    "jobs_embedded": params[2],
                    "jobs_skipped": params[3],
                    "jobs_pruned": params[4],
                    "profiles_seen": params[5],
                    "profiles_embedded": params[6],
                    "profiles_skipped": params[7],
                    "profiles_pruned": params[8],
                    "embedding_calls": params[9],
                    "embedding_batches": params[10],
                    "avg_embedding_latency_ms": params[11],
                    "max_embedding_latency_ms": params[12],
                    "error_kind": params[13],
                    "error": params[14],
                    "run_id": params[15],
                }
            )
        elif "from information_schema.columns" in low:
            cursor._rows = [
                {"table_name": table, "udt_name": "vector" if kind == "vector" else "_float8"}
                for table, kind in self.storage.items()
            ]
        elif "delete from loker_vectors.job_embedding" in low:
            active = set(int(k) for k in (params[0] or []))
            stale = [k for k in self.jobs if k not in active]
            for key in stale:
                del self.jobs[key]
            cursor.rowcount = len(stale)
            self.deletes.append(("job", sorted(stale)))
        elif "delete from loker_vectors.profile_embedding" in low:
            active = {str(k) for k in (params[0] or [])}
            stale = [k for k in self.profiles if k not in active]
            for key in stale:
                del self.profiles[key]
            cursor.rowcount = len(stale)
            self.deletes.append(("profile", sorted(stale)))
        elif "from loker_vectors.job_embedding" in low:
            cursor._rows = [self._row(row) for row in self.jobs.values()]
        elif "from loker_vectors.profile_embedding" in low:
            cursor._rows = [self._row(row) for row in self.profiles.values()]
        elif "from loker_vectors.profile_source" in low:
            cursor._rows = [dict(row) for row in self.profile_source]
        elif "insert into loker_vectors.job_embedding" in low:
            assert len(params) == 6, params
            assert sql.endswith("now(), now()") or "on conflict (job_key)" in low
            job_key, model, version, dim, digest, literal = params
            self.jobs[int(job_key)] = {
                "job_key": int(job_key),
                "user_id": None,
                "model": model,
                "model_version": version,
                "dim": dim,
                "content_hash": digest,
                "embedding_literal": literal,
                "cast": "vector" if "::vector" in low else "array",
            }
            self.upserts.append({"kind": "job", "key": int(job_key), "content_hash": digest})
        elif "insert into loker_vectors.profile_embedding" in low:
            assert len(params) == 6, params
            user_id, model, version, dim, digest, literal = params
            self.profiles[str(user_id)] = {
                "job_key": None,
                "user_id": str(user_id),
                "model": model,
                "model_version": version,
                "dim": dim,
                "content_hash": digest,
                "embedding_literal": literal,
                "cast": "vector" if "::vector" in low else "array",
            }
            self.upserts.append({"kind": "profile", "key": str(user_id), "content_hash": digest})
        else:
            raise AssertionError(f"unexpected vectors SQL: {sql}")


class FakeOVMS:
    def __init__(
        self,
        *,
        model: str = embeddings.DEFAULT_MODEL,
        fail_times: int = 0,
        fail_always: bool = False,
        dim: int = embeddings.EMBEDDING_DIM,
    ):
        self.model = model
        self.fail_times = fail_times
        self.fail_always = fail_always
        self.dim = dim
        self.calls: list[list[str]] = []
        self.health_calls = 0

    def request(self, method, url, payload, timeout):
        if method == "GET":
            self.health_calls += 1
            return {"data": [{"id": self.model}]}
        assert method == "POST" and url.endswith("/v1/embeddings")
        assert payload["model"] == self.model
        texts = list(payload["input"])
        self.calls.append(texts)
        if self.fail_always or self.fail_times > 0:
            if self.fail_times > 0:
                self.fail_times -= 1
            raise embeddings.EmbeddingError("OVMS HTTP 503", retryable=True)
        data = []
        for index, text in enumerate(texts):
            seed = sum(text.encode("utf-8")) + index
            data.append(
                {
                    "index": index,
                    "embedding": [float((seed + j) % 101) / 100.0 for j in range(self.dim)],
                }
            )
        return {"data": data}


def _client(server: FakeOVMS, *, model_version: str = "v1", max_retries: int = 0) -> embeddings.OVMSClient:
    return embeddings.OVMSClient(
        endpoint="http://127.0.0.1:18000",
        model=server.model,
        model_version=model_version,
        max_retries=max_retries,
        backoff=0.0,
        request=server.request,
        sleep=lambda _seconds: None,
    )


def _jobs() -> list[dict]:
    return [
        {
            "job_key": 7,
            "title": "Data Analyst",
            "role_family": "data_ai",
            "level": "entry",
            "skill_tags": ["SQL", "python", "sql"],
            "summary": "Analyze data and build dashboards.",
            "description": "RAW JD MUST NOT BE EMBEDDED OR LOGGED",
        },
        {
            "job_key": 8,
            "title": "AML Analyst",
            "role_family": "risk_aml",
            "level": "mid",
            "skill_tags": ["compliance", "SQL"],
            "summary": "Review transactions and regulatory reports.",
            "description": "ANOTHER RAW JD",
        },
    ]


def test_canonical_job_text_is_safe_and_stable():
    job = _jobs()[0]
    text = embeddings.canonical_job_text(job)
    assert text == "Data Analyst | data_ai entry | python, sql | Analyze data and build dashboards."
    assert "RAW JD" not in text
    assert embeddings.content_hash(text) == embeddings.content_hash(text)
    changed = dict(job, title="Senior Data Analyst")
    assert embeddings.content_hash(embeddings.canonical_job_text(changed)) != embeddings.content_hash(text)
    aliases = {"title": "T", "role": "data_ai", "skills": ["b", "a"], "requirements": "R"}
    assert embeddings.canonical_job_text(aliases) == "T | data_ai | a, b | R"


def test_canonical_profile_text_uses_target_skills_summary_only():
    profile = _load_profiles()[0]
    text = embeddings.canonical_profile_text(profile)
    assert text == (
        "Data Engineer, data_ai, data engineering, senior | "
        "airflow, postgresql, python, sql | "
        "Built batch ETL and warehouse models for Indonesian fintech."
    )
    assert embeddings.canonical_profile_text({}) == ""
    sensitive = {
        "headline": "Data Engineer",
        "profile_skills": ["Python"],
        "summary": "Plain summary",
        "email": "person@example.invalid",
        "full_name": "Private Name",
    }
    assert "example.invalid" not in embeddings.canonical_profile_text(sensitive)
    assert "Private Name" not in embeddings.canonical_profile_text(sensitive)


def test_ovms_client_retries_retryable_errors_with_backoff_and_parses():
    sleeps: list[float] = []
    server = FakeOVMS(fail_times=2)
    client = embeddings.OVMSClient(
        endpoint="http://127.0.0.1:18000",
        max_retries=2,
        backoff=0.5,
        request=server.request,
        sleep=sleeps.append,
    )
    vectors = client.embed(["hello"])
    assert len(vectors) == 1 and len(vectors[0]) == 1024
    assert len(server.calls) == 3
    assert sleeps == [0.5, 1.0]


def test_ovms_client_does_not_retry_non_retryable_or_bad_dimension():
    calls = []

    def bad_request(method, url, payload, timeout):
        calls.append(payload)
        return {"data": [{"index": 0, "embedding": [0.1] * 10}]}

    client = embeddings.OVMSClient(request=bad_request, max_retries=3, sleep=lambda _s: None)
    with pytest.raises(embeddings.EmbeddingError) as exc:
        client.embed(["hello"])
    assert exc.value.retryable is False
    assert len(calls) == 1

    def http_400(method, url, payload, timeout):
        calls.append(payload)
        raise embeddings.EmbeddingError("OVMS HTTP 400", retryable=False)

    client = embeddings.OVMSClient(request=http_400, max_retries=3, sleep=lambda _s: None)
    before = len(calls)
    with pytest.raises(embeddings.EmbeddingError):
        client.embed(["hello"])
    assert len(calls) == before + 1


def test_sync_embeds_jobs_and_profiles_and_rerun_makes_no_extra_calls():
    elt = FakeJobConn(_jobs())
    vectors = FakeVectorsConn(profiles=_load_profiles())
    server = FakeOVMS()
    client = _client(server)

    first = embeddings.run_embedding_sync(
        elt, vectors, client, batch_size=2, notify=False
    )
    assert first["status"] == "ok"
    assert first["jobs_seen"] == 2 and first["jobs_embedded"] == 2
    assert first["profiles_seen"] == 2 and first["profiles_embedded"] == 2
    assert first["embedding_calls"] == 2
    assert len(vectors.jobs) == 2 and len(vectors.profiles) == 2
    assert all(row["dim"] == 1024 for row in vectors.jobs.values())
    assert all(row["dim"] == 1024 for row in vectors.profiles.values())
    assert all(row["model"] == embeddings.DEFAULT_MODEL for row in vectors.jobs.values())
    assert all(row["model_version"] == "v1" for row in vectors.profiles.values())
    assert all(row["cast"] == "vector" for row in vectors.jobs.values())
    assert vectors.sync_runs[-1]["status"] == "ok"
    assert vectors.sync_runs[-1]["jobs_embedded"] == 2
    first_calls = len(server.calls)
    upsert_count = len(vectors.upserts)

    second = embeddings.run_embedding_sync(elt, vectors, client, batch_size=2, notify=False)
    assert second["status"] == "ok"
    assert second["jobs_embedded"] == 0 and second["jobs_skipped"] == 2
    assert second["profiles_embedded"] == 0 and second["profiles_skipped"] == 2
    assert second["embedding_calls"] == 0
    assert len(server.calls) == first_calls
    assert len(vectors.upserts) == upsert_count
    assert len(vectors.jobs) == 2 and len(vectors.profiles) == 2


def test_sync_reembeds_only_changed_rows_and_model_version_changes():
    elt = FakeJobConn(_jobs())
    profiles = _load_profiles()
    vectors = FakeVectorsConn(profiles=profiles)
    server = FakeOVMS()
    client = _client(server)
    embeddings.run_embedding_sync(elt, vectors, client, batch_size=2, notify=False)
    before_calls = len(server.calls)

    elt.jobs[0]["title"] = "Senior Data Analyst"
    vectors.profile_source[1]["experience_summary"] = "Lead AML investigations and reporting."
    changed = embeddings.run_embedding_sync(
        elt, vectors, client, batch_size=2, notify=False
    )
    assert changed["jobs_embedded"] == 1 and changed["jobs_skipped"] == 1
    assert changed["profiles_embedded"] == 1 and changed["profiles_skipped"] == 1
    assert changed["embedding_calls"] == 2
    assert len(server.calls) == before_calls + 2
    assert server.calls[-2] == [
        "Senior Data Analyst | data_ai entry | python, sql | Analyze data and build dashboards."
    ]
    assert server.calls[-1] == [
        "Risk Analyst, risk_aml, mid | compliance, risk, sql | "
        "Lead AML investigations and reporting."
    ]

    v2_server = FakeOVMS()
    v2_client = _client(v2_server, model_version="v2")
    upgraded = embeddings.run_embedding_sync(
        elt, vectors, v2_client, batch_size=2, notify=False
    )
    assert upgraded["jobs_embedded"] == 2 and upgraded["profiles_embedded"] == 2
    assert all(row["model_version"] == "v2" for row in vectors.jobs.values())
    assert all(row["model_version"] == "v2" for row in vectors.profiles.values())


def test_sync_failure_records_failed_run_keeps_vectors_and_alerts(monkeypatch):
    elt = FakeJobConn(_jobs())
    vectors = FakeVectorsConn(profiles=_load_profiles())
    ok_server = FakeOVMS()
    embeddings.run_embedding_sync(elt, vectors, _client(ok_server), notify=False)
    old_hash = vectors.jobs[7]["content_hash"]
    old_literal = vectors.jobs[7]["embedding_literal"]

    alerts: list[tuple[str, str]] = []

    def fake_alert(conn, kind, message, dedupe_hours=1):
        alerts.append((kind, message))
        return True

    monkeypatch.setattr(embeddings.alerts, "notify_failure", fake_alert)

    elt.jobs[0]["title"] = "Changed job title"
    down_server = FakeOVMS(fail_always=True)
    down_client = embeddings.OVMSClient(
        endpoint="http://127.0.0.1:18000",
        max_retries=1,
        backoff=0.0,
        request=down_server.request,
        sleep=lambda _s: None,
    )
    with pytest.raises(embeddings.EmbeddingError):
        embeddings.run_embedding_sync(elt, vectors, down_client, notify=True)

    failed_run = vectors.sync_runs[-1]
    assert failed_run["status"] == "failed"
    assert failed_run["error_kind"] == "EmbeddingError"
    assert "OVMS HTTP 503" in failed_run["error"]
    assert failed_run["jobs_embedded"] == 0
    assert vectors.jobs[7]["content_hash"] == old_hash
    assert vectors.jobs[7]["embedding_literal"] == old_literal
    assert len(down_server.calls) == 2  # one retry after the first failure
    assert len(alerts) == 1
    kind, message = alerts[0]
    assert kind == "embedding_sync_failed"
    assert "Changed job title" not in message
    assert "RAW JD" not in message
    assert "OVMS HTTP 503" in message

    recover_server = FakeOVMS()
    recovered = embeddings.run_embedding_sync(
        elt, vectors, _client(recover_server), batch_size=2, notify=False
    )
    assert recovered["status"] == "ok"
    assert recovered["jobs_embedded"] == 1 and recovered["jobs_skipped"] == 1
    assert recovered["profiles_embedded"] == 0 and recovered["profiles_skipped"] == 2


def test_sync_uses_array_fallback_and_prunes_stale_rows():
    elt = FakeJobConn(_jobs())
    profiles = _load_profiles()
    vectors = FakeVectorsConn(profiles=profiles, storage="array")
    server = FakeOVMS()
    embeddings.run_embedding_sync(elt, vectors, _client(server), notify=False)
    assert all(row["cast"] == "array" for row in vectors.jobs.values())
    assert vectors.jobs[7]["embedding_literal"].startswith("{")
    assert vectors.jobs[7]["embedding_literal"].endswith("}")

    elt.jobs.pop()
    vectors.profile_source.pop()
    result = embeddings.run_embedding_sync(elt, vectors, _client(server), notify=False)
    assert result["jobs_pruned"] == 1
    assert result["profiles_pruned"] == 1
    assert list(vectors.jobs) == [7]
    assert list(vectors.profiles) == ["11111111-1111-1111-1111-111111111111"]

    elt.jobs = []
    empty = embeddings.run_embedding_sync(
        elt, vectors, _client(server), scopes=("jobs",), notify=False
    )
    assert empty["jobs_seen"] == 0 and empty["jobs_pruned"] == 0
    assert list(vectors.jobs) == [7]


def test_benchmark_ovms_reports_health_and_latency():
    server = FakeOVMS()
    result = embeddings.benchmark_ovms(_client(server), samples=3, batch_size=2)
    assert result["healthy"] is True
    assert result["succeeded"] == 3 and result["failures"] == 0
    assert result["batches_ok"] == 2
    assert result["dim"] == 1024
    assert result["latency_ms"]["max"] is not None

    down = FakeOVMS(fail_always=True)
    failed = embeddings.benchmark_ovms(_client(down), samples=2, batch_size=2)
    assert failed["healthy"] is True  # health GET works; embeddings fail
    assert failed["succeeded"] == 0 and failed["failures"] == 2
    assert "EmbeddingError" in failed["error_kinds"]
