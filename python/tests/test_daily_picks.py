from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from loker_ai.daily_picks import (
    MAX_PICKS,
    MIN_PICKS,
    TTL_DAYS,
    DailyPicksError,
    DailyPicksService,
    ExcludedKeys,
    GoPublicJobsClient,
    build_context,
    cosine_similarity,
    parse_embedding,
    pick_expiry,
    rank_jobs,
    schedule_due,
    wib_pick_date,
)
from loker_ai.metrics import Metrics
from loker_ai.telemetry import setup_telemetry
from loker_ai.worker import Worker

USER_ID = "11111111-1111-4111-8111-111111111111"


def _job(
    key: int,
    *,
    title: str = "Data Analyst",
    company: str | None = None,
    location: str = "Jakarta",
    work_arrangement: str = "hybrid",
    employment_type: str = "full_time",
    salary_min: int | None = None,
    salary_max: int | None = None,
    salary_currency: str | None = "IDR",
    salary_display: str = "IDR 10,000,000",
    role_family: str | None = "data_ai",
    level: str | None = "mid",
    summary: str = "Analyze data with SQL and Python.",
    skill_tags: list[str] | None = None,
    verified: bool = True,
    cluster_key: str | None = None,
    posted_at: str = "2026-12-19T00:00:00Z",
) -> dict:
    return {
        "job_key": key,
        "slug": f"role-{key}",
        "cluster_key": cluster_key or f"cluster-{key}",
        "title": title,
        "company": company or f"Company {key}",
        "company_verified": True,
        "location": location,
        "work_arrangement": work_arrangement,
        "employment_type": employment_type,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_currency": salary_currency,
        "salary_display": salary_display,
        "role_family": role_family,
        "level": level,
        "summary": summary,
        "skill_tags": ["SQL", "Python"] if skill_tags is None else skill_tags,
        "apply_url": f"https://example.test/jobs/{key}",
        "source": "fixture",
        "verified": verified,
        "last_verified_at": "2026-12-19T00:00:00Z",
        "posted_at": posted_at,
        "description": "PRIVATE RAW JD MUST NEVER BE SNAPSHOTTED",
    }


PREFERENCES = {
    "preferred_functions": ["Data Analyst"],
    "role_families": ["data_ai"],
    "preferred_location": "Jakarta",
    "work_setups": ["hybrid"],
    "preferred_level": "mid",
    "skills": ["SQL", "Python"],
    "min_salary": None,
    "salary_currency": "IDR",
}


def _context(**overrides):
    prefs = dict(PREFERENCES)
    prefs.update(overrides)
    return build_context(prefs, {"skills": [], "headline": ""})


def test_wib_date_and_schedule_are_0800_jakarta():
    before = datetime(2026, 12, 20, 0, 59, tzinfo=UTC).timestamp()  # 07:59 WIB
    due = datetime(2026, 12, 20, 1, 0, tzinfo=UTC).timestamp()  # 08:00 WIB
    assert wib_pick_date(before) == "2026-12-20"
    assert schedule_due(before) is False
    assert schedule_due(due) is True
    assert wib_pick_date(datetime(2026, 12, 19, 17, 30, tzinfo=UTC).timestamp()) == "2026-12-20"
    expiry = pick_expiry(due)
    assert expiry - datetime.fromtimestamp(due, UTC) == timedelta(days=TTL_DAYS)


def test_ranker_returns_5_to_8_with_explainable_reasons_and_safe_snapshot():
    jobs = [_job(key, skill_tags=["SQL", "Python"]) for key in range(1, 13)]
    picks = rank_jobs(jobs, _context())
    assert MIN_PICKS <= len(picks) <= MAX_PICKS
    assert len(picks) == MAX_PICKS
    assert len({pick.job_key for pick in picks}) == len(picks)
    top = picks[0]
    assert set(top.matched_skills) == {"SQL", "Python"}
    assert top.why["skills"] == ["Python", "SQL"]
    assert top.why["role"] == "Data Analyst"
    assert top.why["location"] == "Jakarta"
    assert top.why["level"] == "mid"
    assert "Skills:" in top.reason and "Role:" in top.reason
    assert "%" not in top.reason and "score" not in top.reason.lower()
    assert top.job_snapshot["slug"] == f"role-{top.job_key}"
    assert "description" not in top.job_snapshot
    assert "PRIVATE RAW JD" not in str(top.job_snapshot)
    assert len(rank_jobs(jobs[:5], _context())) == 5
    assert len(rank_jobs(jobs[:4], _context())) == 4


def test_ranker_excludes_dismissed_applied_recent_invalid_and_salary_mismatch():
    jobs = [
        _job(1),
        _job(2),
        _job(3),
        _job(4),
        _job(5, verified=False),
        _job(6, salary_max=5_000_000, salary_min=4_000_000),
        _job(7),
        _job(8),
        _job(9),
        _job(10),
    ]
    picks = rank_jobs(
        jobs,
        _context(min_salary=10_000_000, salary_currency="IDR"),
        dismissed_keys={1},
        applied_keys={2},
        recent_keys={3},
    )
    keys = {pick.job_key for pick in picks}
    assert not keys & {1, 2, 3, 5, 6}
    assert {7, 8, 9, 10} <= keys
    assert len(keys) == len(picks)
    # Salary mismatch only filters when currency matches and job pay is known.
    usd_job = _job(11, salary_max=1, salary_currency="USD")
    picks_usd = rank_jobs([usd_job], _context(min_salary=10_000_000, salary_currency="IDR"))
    assert [pick.job_key for pick in picks_usd] == [11]


def test_ranker_preferences_change_batch_order_and_deterministic_dedupe():
    data_job = _job(1, title="Data Analyst", role_family="data_ai", skill_tags=["SQL"])
    finance_job = _job(
        2,
        title="Finance Analyst",
        role_family="finance_audit",
        skill_tags=["Excel"],
        location="Jakarta",
        level="mid",
    )
    data_ctx = _context(preferred_functions=["Data Analyst"], role_families=["data_ai"], skills=["SQL"])
    finance_ctx = _context(
        preferred_functions=["Finance Analyst"],
        role_families=["finance_audit"],
        skills=["Excel"],
        preferred_location="Jakarta",
    )
    data_picks = rank_jobs([finance_job, data_job, data_job], data_ctx, limit=2, min_picks=1)
    finance_picks = rank_jobs([finance_job, data_job], finance_ctx, limit=2, min_picks=1)
    assert data_picks[0].job_key == 1
    assert finance_picks[0].job_key == 2
    # Shuffled input yields the same stable ordering and no duplicate job keys.
    assert [p.job_key for p in data_picks] == [
        p.job_key for p in rank_jobs([data_job, finance_job, data_job], data_ctx, limit=2, min_picks=1)
    ]
    # Job with no preferences still yields deterministic recent order.
    no_prefs = build_context({}, {})
    ordered = rank_jobs([_job(3), _job(1), _job(2)], no_prefs, limit=3, min_picks=1)
    assert [pick.job_key for pick in ordered] == [1, 2, 3]


def test_ranker_fairness_caps_company_but_still_reaches_minimum():
    diversified = []
    for key in range(1, 10):
        company = ["Alpha", "Beta", "Gamma"][(key - 1) % 3]
        diversified.append(_job(key, company=company))
    picks = rank_jobs(diversified, _context())
    counts: dict[str, int] = {}
    for pick in picks:
        company = str(pick.job_snapshot["company"])
        counts[company] = counts.get(company, 0) + 1
    assert MIN_PICKS <= len(picks) <= MAX_PICKS
    assert max(counts.values()) <= 2

    concentrated = [_job(key, company="MegaCorp") for key in range(1, 7)]
    filled = rank_jobs(concentrated, _context())
    assert len(filled) >= MIN_PICKS
    assert {pick.job_key for pick in filled} == {1, 2, 3, 4, 5}


def test_ranker_embedding_hybrid_and_graceful_fallback():
    profile = [1.0, 0.0]
    jobs = [_job(1, title="Role One"), _job(2, title="Role Two")]
    empty_ctx = build_context({}, {})
    fallback = rank_jobs(jobs, empty_ctx, limit=2, min_picks=1)
    assert [pick.job_key for pick in fallback] == [1, 2]

    hybrid = rank_jobs(
        jobs,
        empty_ctx,
        profile_embedding=profile,
        job_embeddings={1: [-1.0, 0.0], 2: [1.0, 0.0]},
        limit=2,
        min_picks=1,
    )
    assert [pick.job_key for pick in hybrid] == [2, 1]
    assert hybrid[0].score > hybrid[1].score

    # Invalid or mismatched vectors degrade to keyword-only ordering.
    invalid = rank_jobs(
        jobs,
        empty_ctx,
        profile_embedding=profile,
        job_embeddings={2: [1.0, 0.0, 0.0]},
        limit=2,
        min_picks=1,
    )
    assert [pick.job_key for pick in invalid] == [1, 2]
    assert parse_embedding("[1, 2.5, 3]") == [1.0, 2.5, 3.0]
    assert parse_embedding("{1,2,3}") == [1.0, 2.0, 3.0]
    assert parse_embedding([1, 2]) == [1.0, 2.0]
    assert parse_embedding("[1, nan]") is None
    assert parse_embedding("[]") is None
    assert cosine_similarity([1, 0], [1, 0]) == 1.0
    assert cosine_similarity([0, 0], [1, 0]) is None


class FakeJobsClient:
    def __init__(self, jobs=None, error: Exception | None = None):
        self.jobs = list(jobs or [])
        self.error = error
        self.calls = 0
        self.closed = False

    def list_public_jobs(self):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.jobs)

    def close(self):
        self.closed = True


class FakeRepo:
    def __init__(
        self,
        *,
        users: list[str] | None = None,
        existing: set[str] | None = None,
        embeddings: tuple[list[float] | None, dict[int, list[float]]] | None = None,
        embeddings_error: Exception | None = None,
        claim_state: str | None = None,
    ):
        self.users = list(users or [USER_ID])
        self.existing = set(existing or set())
        self.embeddings = embeddings or (None, {})
        self.embeddings_error = embeddings_error
        self.claim_state = claim_state
        self.claims = 0
        self.cleanup_now: list[datetime] = []
        self.saved: dict[str, list] = {}
        self.finished: list[dict] = []
        self.embedding_requests: list[list[int]] = []

    def active_user_ids(self):
        return list(self.users)

    def load_user_context(self, user_id):
        return {"preferences": PREFERENCES, "profile": {"skills": ["SQL"], "headline": ""}}

    def load_exclusions(self, user_id, pick_date, now):
        return ExcludedKeys()

    def has_picks(self, user_id, pick_date):
        return user_id in self.existing

    def load_embeddings(self, user_id, job_keys):
        self.embedding_requests.append(list(job_keys))
        if self.embeddings_error:
            raise self.embeddings_error
        return self.embeddings

    def save_picks(self, user_id, pick_date, picks, now):
        if user_id in self.existing:
            return 0
        self.saved[user_id] = list(picks)
        self.existing.add(user_id)
        return len(picks)

    def cleanup_expired(self, now):
        self.cleanup_now.append(now)
        return 2

    def claim_run(self, run_date, now):
        self.claims += 1
        if self.claim_state == "ok":
            return False
        if self.claim_state == "running":
            return False
        return True

    def finish_run(self, run_date, **kwargs):
        self.finished.append({"run_date": run_date, **kwargs})
        if kwargs.get("status") == "ok":
            self.claim_state = "ok"
        elif kwargs.get("status") == "failed":
            self.claim_state = "failed"


def _service(repo, jobs_client, digest_calls=None, digest_error=None):
    def enqueue(user_id, now):
        if digest_calls is not None:
            digest_calls.append((user_id, now))
        if digest_error:
            raise digest_error
        return "enqueued"

    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-worker",
        {"APP_ENV": "staging", "APP_VERSION": "test"},
        span_exporter=exporter,
        set_global=False,
    )
    service = DailyPicksService(
        repo,
        jobs_client,
        digest_enqueuer=enqueue,
        tracer=state.tracer,
        log=logging.getLogger(f"test.daily_picks.{id(repo)}"),
    )
    return service, exporter


def test_service_generates_once_after_0800_wib_and_enqueues_digest():
    now = datetime(2026, 12, 20, 1, 0, tzinfo=UTC).timestamp()  # 08:00 WIB
    jobs = [_job(key) for key in range(1, 11)]
    repo = FakeRepo()
    jobs_client = FakeJobsClient(jobs)
    digest_calls: list[tuple[str, float]] = []
    service, exporter = _service(repo, jobs_client, digest_calls)

    result = service.run_due(now)
    assert result["status"] == "ok"
    assert result["run_date"] == "2026-12-20"
    assert result["users_processed"] == 1
    assert result["picks_created"] == MAX_PICKS
    assert result["digests_enqueued"] == 1
    assert result["picks_expired"] == 2
    assert len(repo.saved[USER_ID]) == MAX_PICKS
    assert all(pick.job_snapshot["slug"] for pick in repo.saved[USER_ID])
    assert digest_calls == [(USER_ID, now)]
    assert repo.finished[-1]["status"] == "ok"
    assert repo.cleanup_now == [datetime.fromtimestamp(now, UTC)]
    spans = exporter.get_finished_spans()
    assert [span.name for span in spans] == ["daily_picks.run"]
    attrs = dict(spans[0].attributes or {})
    assert attrs["loker.daily_picks.status"] == "ok"
    assert attrs["loker.daily_picks.picks_created"] == MAX_PICKS

    again = service.run_due(now)
    assert again["status"] == "already_ran"
    assert jobs_client.calls == 1

    before = datetime(2026, 12, 20, 0, 59, tzinfo=UTC).timestamp()
    assert service.run_due(before)["status"] == "before_schedule"


def test_service_skips_generation_when_today_exists_but_still_enqueues_digest():
    now = datetime(2026, 12, 20, 2, 0, tzinfo=UTC).timestamp()
    repo = FakeRepo(existing={USER_ID})
    digest_calls: list[tuple[str, float]] = []
    service, _ = _service(repo, FakeJobsClient([_job(1)]), digest_calls)
    result = service.run_due(now)
    assert result["status"] == "ok"
    assert result["picks_created"] == 0
    assert USER_ID not in repo.saved
    assert digest_calls == [(USER_ID, now)]


def test_service_embeddings_failure_falls_back_and_survives_jobs_error():
    now = datetime(2026, 12, 20, 1, 0, tzinfo=UTC).timestamp()
    repo = FakeRepo(embeddings_error=RuntimeError("vector table unavailable"))
    digest_calls: list[tuple[str, float]] = []
    service, _ = _service(repo, FakeJobsClient([_job(key) for key in range(1, 8)]), digest_calls)
    result = service.run_due(now)
    assert result["status"] == "ok"
    assert result["picks_created"] == 7
    assert len(digest_calls) == 1

    failing_jobs = FakeJobsClient(error=DailyPicksError("public_jobs_unavailable"))
    repo2 = FakeRepo()
    service2, _ = _service(repo2, failing_jobs, [])
    failed = service2.run_due(now)
    assert failed["status"] == "failed"
    assert repo2.finished[-1]["status"] == "failed"
    assert repo2.finished[-1]["error_type"] == "public_jobs_unavailable"


def test_service_digest_failure_retries_without_duplicating_picks():
    now = datetime(2026, 12, 20, 1, 0, tzinfo=UTC).timestamp()
    repo = FakeRepo()
    jobs_client = FakeJobsClient([_job(key) for key in range(1, 9)])
    digest_calls: list[tuple[str, float]] = []
    service, _ = _service(
        repo,
        jobs_client,
        digest_calls,
        digest_error=RuntimeError("outbox unavailable"),
    )
    first = service.run_due(now)
    assert first["status"] == "failed"
    assert first["picks_created"] == MAX_PICKS
    assert repo.finished[-1]["status"] == "failed"
    assert repo.finished[-1]["error_type"] == "RuntimeError"

    # Retry succeeds; existing picks are not regenerated and digest is attempted again.
    service.digest_enqueuer = lambda user_id, ts: (digest_calls.append((user_id, ts)) or "enqueued")
    second = service.run_due(now)
    assert second["status"] == "ok"
    assert second["picks_created"] == 0
    assert len(digest_calls) == 2
    assert jobs_client.calls == 2


def test_go_public_jobs_client_paginates_and_dedupes():
    class FakeGoClient:
        def __init__(self):
            self.paths = []
            pages = {
                0: {"jobs": [_job(1), _job(2)]},
                2: {"jobs": [_job(2), _job(3)]},
                4: {"jobs": []},
            }
            self.pages = pages
            self.closed = False

        def request_json(self, method, path, **kwargs):
            self.paths.append((method, path))
            offset = int(path.split("offset=")[1]) if "offset=" in path else 0
            return self.pages.get(offset, {"jobs": []})

        def close(self):
            self.closed = True

    client = FakeGoClient()
    jobs_client = GoPublicJobsClient(client, page_size=2)
    jobs = jobs_client.list_public_jobs()
    assert [job["job_key"] for job in jobs] == [1, 2, 3]
    assert client.paths[0][1] == "/v1/jobs?limit=2&offset=0"
    assert client.paths[1][1] == "/v1/jobs?limit=2&offset=2"
    assert client.paths[2][1] == "/v1/jobs?limit=2&offset=4"
    jobs_client.close()
    assert client.closed is True


def test_go_public_jobs_client_surfaces_safe_error():
    class BrokenClient:
        def request_json(self, method, path, **kwargs):
            raise RuntimeError("network down")

        def close(self):
            pass

    with pytest.raises(DailyPicksError) as exc:
        GoPublicJobsClient(BrokenClient(), page_size=2).list_public_jobs()
    assert exc.value.code == "public_jobs_unavailable"


def test_worker_tick_runs_daily_picks_and_records_metric():
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-worker",
        {"APP_ENV": "staging", "APP_VERSION": "test"},
        span_exporter=exporter,
        set_global=False,
    )
    metrics = Metrics("loker-worker", "staging", "test")

    class FakeService:
        def __init__(self):
            self.calls = 0

        def run_due(self):
            self.calls += 1
            return {"status": "ok", "users_processed": 1, "picks_created": 8}

    service = FakeService()
    worker = Worker(state, metrics, interval_seconds=30, daily_picks_service=service)
    worker.tick()
    assert service.calls == 1
    assert metrics.registry.get_sample_value(
        "loker_daily_picks_runs_total",
        {"service": "loker-worker", "env": "staging", "status": "ok"},
    ) == 1.0
    spans = exporter.get_finished_spans()
    poll = [span for span in spans if span.name == "worker.poll"][0]
    assert dict(poll.attributes or {})["loker.worker.daily_picks_status"] == "ok"


def test_worker_daily_picks_exception_isolated():
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-worker",
        {"APP_ENV": "staging", "APP_VERSION": "test"},
        span_exporter=exporter,
        set_global=False,
    )
    metrics = Metrics("loker-worker", "staging", "test")

    class BrokenService:
        def run_due(self):
            raise RuntimeError("boom")

    worker = Worker(state, metrics, interval_seconds=30, daily_picks_service=BrokenService())
    worker.tick()
    assert metrics.registry.get_sample_value(
        "loker_daily_picks_runs_total",
        {"service": "loker-worker", "env": "staging", "status": "failed"},
    ) == 1.0
    poll = [span for span in exporter.get_finished_spans() if span.name == "worker.poll"][0]
    assert dict(poll.attributes or {})["loker.worker.daily_picks_status"] == "failed"
