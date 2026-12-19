from __future__ import annotations

from pathlib import Path

import pytest

from loker_pipeline import adapters
from loker_pipeline.fetcher import AdapterError, FetchResult, RunContext

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeCtx:
    def __init__(self, *, source: str, payloads: dict[str, bytes], keyword: str = "",
                 params: dict | None = None):
        self.source = source
        self.keyword = keyword or None
        self.params = params or {}
        self.shared: dict = {}
        self.payloads = payloads
        self.calls: list[dict] = []
        self.parse_marks: list[tuple] = []

    def get(self, url: str, **kw):
        self.calls.append({"url": url, **kw})
        body = self.payloads.get(url)
        if body is None:
            raise AssertionError(f"unexpected fixture url: {url}")
        return FetchResult(fetch_id=1, status=200, body_bytes=body, text=body.decode(), url=url)

    def mark_parse(self, fetch_id, ok, error=None):
        self.parse_marks.append((fetch_id, ok, error))


def test_glints_listing_adapter_uses_next_data_fixture_and_filters_experience():
    body = _fixture_bytes("glints_listing_next.html")
    ctx = FakeCtx(source="glints", keyword="data analyst", payloads={})
    ctx.get = lambda url, **kw: (
        ctx.calls.append({"url": url, **kw})
        or FetchResult(status=200, body_bytes=body, text=body.decode(), url=url)
    )
    rows = adapters.REGISTRY["glints"](ctx, {"keyword": "data analyst"})
    assert len(rows) == 1
    row = rows[0]
    assert row["source"] == "glints"
    assert row["external_id"] == "8001"
    assert row["title"] == "Data Analyst"
    assert row["company"] == "Example Corp"
    assert row["location"] == "Jakarta"
    assert row["work_type"] == "HYBRID"
    assert row["url"] == "https://glints.com/id/opportunities/jobs/data-analyst/8001"
    assert "exp min 1y" in row["extra"]
    assert "ada info gaji" in row["extra"]


def test_kalibrr_listing_adapter_parses_fixture_and_skips_senior_experience():
    url = (
        "https://www.kalibrr.com/kjs/job_board/search?limit=30&offset=0&text=data%20analyst"
    )
    ctx = FakeCtx(
        source="kalibrr",
        keyword="data analyst",
        payloads={url: _fixture_bytes("kalibrr_listing.json")},
    )
    rows = adapters.REGISTRY["kalibrr"](ctx, {"keyword": "data analyst"})
    assert len(rows) == 1
    row = rows[0]
    assert row["external_id"] == "7001"
    assert row["title"] == "Junior Data Analyst"
    assert row["company"] == "Example Corp"
    assert row["location"] == "Jakarta, DKI Jakarta"
    assert "WFH" in row["work_type"]
    assert "fresh-grad OK" in row["work_type"]
    assert row["salary_text"] == "8000000-10000000 IDR"
    assert row["salary_min"] == 8000000 and row["salary_max"] == 10000000
    assert row["salary_currency"] == "IDR"
    assert row["work_arrangement"] == "remote"
    assert row["employment_type"] == "full_time"
    assert row["url"] == (
        "https://www.kalibrr.com/c/example/jobs/7001/junior-data-analyst"
    )


def test_karircom_listing_adapter_posts_json_and_formats_salary():
    url = "https://gateway2-beta.karir.com/v2/search/opportunities"
    ctx = FakeCtx(
        source="karircom",
        payloads={url: _fixture_bytes("karircom_listing.json")},
    )
    rows = adapters.REGISTRY["karircom"](ctx, {})
    assert len(ctx.calls) == 1
    assert ctx.calls[0]["method"] == "POST"
    assert len(rows) == 1
    row = rows[0]
    assert row["source"] == "karircom"
    assert row["external_id"] == "9101"
    assert row["title"] == "Data Analyst"
    assert row["company"] == "Example Corp"
    assert row["location"] == "Jakarta"
    assert row["salary_text"] == "Rp 7.000.000 - 9.000.000"
    assert row["extra"] == "per bulan"
    assert row["url"] == "https://karir.com/search-lowongan/job/9101"
    assert row["posted_at"].isoformat() == "2026-12-01T09:00:00+07:00"


def test_workday_listing_adapter_uses_site_config_and_bullet_fields():
    url = "https://accenture.wd103.myworkdayjobs.com/wday/cxs/accenture/AccentureCareers/jobs"
    ctx = FakeCtx(
        source="accenture",
        payloads={url: _fixture_bytes("workday_listing.json")},
    )
    rows = adapters.REGISTRY["workday_cxs"](ctx, {})
    assert len(ctx.calls) == 1
    assert ctx.calls[0]["method"] == "POST"
    assert rows[0]["source"] == "accenture"
    assert rows[0]["external_id"] == "REQ-1001"
    assert rows[0]["company"] == "Accenture"
    assert rows[0]["location"] == "Jakarta"
    assert rows[0]["url"] == (
        "https://accenture.wd103.myworkdayjobs.com/en-US/AccentureCareers/job/Data-Analyst/REQ-1001"
    )


def test_smartrecruiters_listing_adapter_filters_country():
    url = "https://api.smartrecruiters.com/v1/companies/grab/postings?limit=100&offset=0"
    ctx = FakeCtx(
        source="grab",
        payloads={url: _fixture_bytes("smartrecruiters_listing.json")},
    )
    rows = adapters.REGISTRY["smartrecruiters"](ctx, {})
    assert len(rows) == 1
    assert rows[0]["external_id"] == "posting-2001"
    assert rows[0]["title"] == "Analytics Engineer"
    assert rows[0]["location"] == "Jakarta"
    assert rows[0]["company"] == "Grab"
    assert rows[0]["work_type"] == "Full-time"
    assert rows[0]["extra"] == "Entry | Data"


def test_techinasia_listing_adapter_needs_env_and_keeps_key_out_of_records(monkeypatch):
    monkeypatch.delenv("TIA_ALGOLIA_APP_ID", raising=False)
    monkeypatch.delenv("TIA_ALGOLIA_API_KEY", raising=False)
    no_creds = FakeCtx(source="techinasia", payloads={})
    assert adapters.REGISTRY["techinasia"](no_creds, {}) == []
    assert no_creds.calls == []

    monkeypatch.setenv("TIA_ALGOLIA_APP_ID", "test-app-id")
    missing_key = FakeCtx(source="techinasia", payloads={})
    assert adapters.REGISTRY["techinasia"](missing_key, {}) == []
    assert missing_key.calls == []

    monkeypatch.setenv("TIA_ALGOLIA_API_KEY", "dummy-header-value")
    url = "https://test-app-id-dsn.algolia.net/1/indexes/job_postings/query"
    ctx = FakeCtx(source="techinasia", payloads={url: _fixture_bytes("techinasia_listing.json")})
    rows = adapters.REGISTRY["techinasia"](ctx, {})
    assert len(rows) == 1
    assert rows[0]["external_id"] == "tia-1"
    assert rows[0]["title"] == "Data Analyst"
    assert rows[0]["salary_text"] == "Rp8.000.000 - Rp10.000.000"
    assert rows[0]["salary_min"] == 8000000 and rows[0]["salary_max"] == 10000000
    assert rows[0]["salary_currency"] == "IDR"
    assert rows[0]["work_arrangement"] == "hybrid"
    assert rows[0]["employment_type"] == "full_time"
    assert ctx.calls[0]["extra_headers"]["X-Algolia-API-Key"] == "dummy-header-value"
    assert "dummy-header-value" not in repr(rows)


def test_hn_whoishiring_adapter_parses_fixture_comments_and_normalizes():
    search_url = adapters.HN_SEARCH_URL
    item_url = adapters.HN_ITEM_URL.format(story_id="42424242")
    ctx = FakeCtx(
        source="hn_whoishiring",
        payloads={
            search_url: _fixture_bytes("hn_whoishiring_search.json"),
            item_url: _fixture_bytes("hn_whoishiring_item.json"),
        },
    )
    rows = adapters.REGISTRY["hn_whoishiring"](ctx, {})
    assert len(rows) == 2
    first = rows[0]
    assert first["source"] == "hn_whoishiring"
    assert first["external_id"] == "42424301"
    assert first["company"] == "Example Analytics"
    assert first["title"] == "Data Analyst"
    assert first["location"] == "Remote (global)"
    assert first["work_arrangement"] == "remote"
    assert first["salary_text"] == "$90k-$120k"
    assert first["salary_min"] == 90000
    assert first["salary_max"] == 120000
    assert first["salary_currency"] == "USD"
    assert first["url"] == "https://example.invalid/jobs/analyst"
    assert "Fully remote" in first["description"]
    second = rows[1]
    assert second["location"] == "Jakarta, Indonesia"
    assert second["url"] == "https://news.ycombinator.com/item?id=42424302"
    assert second["salary_min"] is None


def test_malformed_listing_json_marks_parse_failed_and_raises_adapter_error():
    url = "https://www.kalibrr.com/kjs/job_board/search?limit=30&offset=0&text="
    ctx = FakeCtx(source="kalibrr", payloads={url: b"not-json"})
    with pytest.raises(AdapterError, match="parse json"):
        adapters.REGISTRY["kalibrr"](ctx, {})
    assert ctx.parse_marks and ctx.parse_marks[-1][1] is False


class FakeFetcher:
    def __init__(self, status: int):
        self.status = status
        self.shared = {}
        self.marks: list[tuple] = []

    def request(self, source, query_id, url, **kw):
        return FetchResult(
            fetch_id=1, url=url, final_url=url, status=self.status,
            body_bytes=b"", sha256="x", body_path="", error=None, duration_ms=0, source=source,
        )

    def mark_parse(self, fetch_id, ok, error=None):
        self.marks.append((fetch_id, ok, error))


def test_run_context_http_error_raises_adapter_error_and_records_parse_failure():
    fetcher = FakeFetcher(404)
    ctx = RunContext(
        fetcher, "glints", {"query_id": "q1", "keyword": "data"}, {"parser_version": "v1"},
    )
    with pytest.raises(AdapterError, match="HTTP 404"):
        ctx.get("https://example.invalid/missing")
    assert fetcher.marks == [(1, False, "http 404")]

    ok_fetcher = FakeFetcher(200)
    ok_ctx = RunContext(ok_fetcher, "glints", {"query_id": "q1"}, {})
    res = ok_ctx.get("https://example.invalid/ok")
    assert isinstance(res, FetchResult)
    assert ok_fetcher.marks == [(1, True, None)]


def test_adapter_registry_covers_configured_adapters_without_network():
    from loker_pipeline.config import build_config_rows, load_cfg

    cfg = load_cfg(force=True)
    adapters_used = {row["adapter"] for row in build_config_rows(cfg)["sources"]}
    assert adapters_used <= set(adapters.REGISTRY)
