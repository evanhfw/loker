from __future__ import annotations

import datetime
from pathlib import Path

from loker_pipeline import enrich

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_parse_workday_json():
    out = enrich._parse_workday(fixture("workday_detail.json"))
    assert "Build reliable data pipelines" in out["description"]
    assert out["employment_type"] == "Full time"
    assert out["work_arrangement"] == "hybrid"
    assert out["apply_url"] == "https://example.invalid/careers/apply/REQ-1001"
    assert out["posted_at"].date() == datetime.date(2026, 12, 1)


def test_parse_workday_embedded_html_fallback():
    out = enrich._parse_workday(fixture("workday_detail.html"))
    assert "reporting automation" in out["description"]
    assert out["employment_type"] == "Part time"
    assert out["work_arrangement"] == "onsite"


def test_parse_workday_relative_posted_date():
    out = enrich._parse_workday('{"jobPostingInfo":{"jobDescription":'
                                '"<p>Long enough description text for test.</p>",'
                                '"postedOn":"Posted 2 Days Ago"}}')
    assert out["posted_at"] is not None
    delta = datetime.datetime.now(enrich.WIB) - out["posted_at"]
    assert 1.5 <= delta.total_seconds() / 86400 <= 2.5


def test_parse_jsonld_nested_graph_fields():
    out = enrich._parse_jsonld(fixture("jsonld_jobposting.html"))
    assert "Menyusun laporan bulanan" in out["description"]
    assert out["employment_type"] == "Full-time, Contractor"
    assert out["work_arrangement"] == "remote"
    assert out["salary_min"] == 8000000
    assert out["salary_max"] == 12000000
    assert out["salary_currency"] == "IDR"
    assert out["expires_at"].date() == datetime.date(2026, 12, 20)


def test_parse_microdata_fallback():
    out = enrich._parse_jsonld(fixture("microdata_jobposting.html"))
    assert "Coordinate daily operational reports" in out["description"]
    assert out["posted_at"].date() == datetime.date(2026, 11, 25)


def test_parse_linkedin_guest_markup():
    out = enrich._parse_linkedin(fixture("linkedin_guest.html"))
    assert "Maintain analytics datasets" in out["description"]


def test_parse_jobstreet_section_attribute():
    out = enrich._parse_jobstreet(fixture("jobstreet_detail.html"))
    assert "Handle monthly reporting" in out["description"]
    assert "Prepare structured checks" in out["description"]


def test_parse_glints_next_data_fallback():
    out = enrich._parse_for("jsonld", fixture("glints_next.html"))
    assert "weekly reporting" in out["description"]


def test_parse_generic_section_and_meta():
    out = enrich._parse_generic(fixture("generic_detail.html"))
    assert "Produce recurring reports" in out["description"]
    short = '<html><head><meta name="description" content="too short"></head></html>'
    assert "description" not in enrich._parse_generic(short)


def test_parse_karircom_json_fields():
    out = enrich._parse_for("karircom", fixture("karircom_detail.json"))
    assert "Requirements:" in out["description"]
    assert "Responsibilities:" in out["description"]
    assert out["salary_min"] == 7000000
    assert out["salary_max"] == 9000000
    assert out["work_arrangement"] == "hybrid"
    assert out["apply_url"] == "https://example.invalid/apply/5566"


def test_parse_grab_smartrecruiters_sections():
    out = enrich._parse_for("grab", fixture("grab_detail.json"))
    assert "Coordinate reporting" in out["description"]
    assert "Attention to detail" in out["description"]
    assert out["employment_type"] == "Full-time"
    assert out["apply_url"] == "https://example.invalid/jobs/posting-1001"


def test_malformed_inputs_do_not_raise():
    assert enrich._parse_jsonld("") == {}
    assert enrich._parse_workday("not json") == {}
    assert enrich._parse_karircom("{bad") == {}
    assert enrich._parse_grab("[]") == {}
