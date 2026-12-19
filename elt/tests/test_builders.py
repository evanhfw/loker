from __future__ import annotations

import json

from loker_pipeline import enrich
from loker_pipeline.adapters import WORKDAY_SITES


def _row(source: str, url: str, ext: str = "12345") -> dict:
    return {
        "source": source,
        "canonical_url": url,
        "external_id": ext,
    }


def test_kind_covers_every_configured_source():
    from loker_pipeline.config import build_config_rows, load_cfg

    cfg = load_cfg(force=True)
    rows = build_config_rows(cfg)["sources"]
    assert len(rows) == 39
    for src in rows:
        assert enrich._kind(src["adapter"], src["source"]) is not None, src["source"]
        assert src["notes"]
        assert src["detail_strategy"]


def test_kind_covers_legacy_sources():
    for source in ("jobicy", "himalayas", "remoteok", "weworkremotely", "arbeitnow"):
        assert enrich._kind("", source) is not None


def test_workday_detail_urls_for_pwc_and_campus():
    row = _row(
        "pwc_campus",
        "https://pwc.wd3.myworkdayjobs.com/en-US/Global_Campus_Careers/job/Digital/12345",
    )
    built = enrich._build_fetch("workday", row, {}, WORKDAY_SITES)
    assert built is not None
    assert built[1] == (
        "https://pwc.wd3.myworkdayjobs.com/wday/cxs/pwc/Global_Campus_Careers/job/Digital/12345"
    )
    assert built[3]["Accept-Language"] is None

    pwc = _row(
        "pwc",
        "https://pwc.wd3.myworkdayjobs.com/en-US/Global_Experienced_Careers/job/Consulting/999",
    )
    built = enrich._build_fetch("workday", pwc, {}, WORKDAY_SITES)
    assert built is not None
    assert "/wday/cxs/pwc/Global_Experienced_Careers/job/Consulting/999" in built[1]


def test_workday_detail_url_fallback_job_path():
    row = _row(
        "accenture",
        "https://accenture.wd103.myworkdayjobs.com/job/Data-Analyst/777",
        "777",
    )
    url = enrich._workday_detail_url(row, WORKDAY_SITES)
    assert url == (
        "https://accenture.wd103.myworkdayjobs.com/wday/cxs/accenture/AccentureCareers"
        "/job/Data-Analyst/777"
    )


def test_build_fetch_for_other_adapters():
    html_row = _row("glints", "https://glints.com/id/opportunities/jobs/x/1", "1")
    built = enrich._build_fetch("jsonld", html_row, {}, WORKDAY_SITES)
    assert built[:2] == ("GET", html_row["canonical_url"])

    jobstreet_row = _row("jobstreet", "https://id.jobstreet.com/job/1234567", "1234567")
    built = enrich._build_fetch("jobstreet", jobstreet_row, {}, WORKDAY_SITES)
    assert built[1] == jobstreet_row["canonical_url"]

    linkedin_row = _row("linkedin", "https://www.linkedin.com/jobs/view/1234567890/", "1234567890")
    built = enrich._build_fetch("linkedin", linkedin_row, {}, WORKDAY_SITES)
    assert built[1].endswith("/jobs-guest/jobs/api/jobPosting/1234567890")

    grab_row = _row("grab", "https://jobs.smartrecruiters.com/grab/abc", "abc")
    built = enrich._build_fetch("grab", grab_row, {}, WORKDAY_SITES)
    assert built[1].endswith("/companies/grab/postings/abc")

    karircom_row = _row("karircom", "https://karir.com/search-lowongan/job/55", "55")
    built = enrich._build_fetch("karircom", karircom_row, {}, WORKDAY_SITES)
    assert built[0] == "POST"
    assert json.loads(built[2])["opportunity_id"] == 55


def test_build_fetch_unknown_or_missing_url_returns_none():
    assert enrich._build_fetch("unknown", _row("x", "https://x.invalid/1"), {}, WORKDAY_SITES) is None
    assert enrich._build_fetch("jsonld", _row("glints", ""), {}, WORKDAY_SITES) is None
