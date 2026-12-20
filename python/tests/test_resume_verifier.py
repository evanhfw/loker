import json
from pathlib import Path

import pytest

from loker_ai.resume_verifier import verify_resume

FIXTURES = Path(__file__).parent / "fixtures"


def _seed():
    return json.loads((FIXTURES / "resume_studio_seed.json").read_text(encoding="utf-8"))


@pytest.fixture
def facts():
    return _seed()["facts"]


@pytest.fixture
def valid_content(facts):
    exp = facts[0]
    return {
        "header": {
            "full_name": "Nadia Putri",
            "headline": "Data Analyst",
            "email": "nadia.putri@example.invalid",
            "phone": "+62 812 5550 0101",
            "location": "Jakarta, Indonesia",
            "portfolio_url": "https://nadia.example.invalid",
            "linkedin_url": "https://www.linkedin.com/in/nadia-putri-example",
        },
        "summary": {
            "text": "Data analyst with 4 years of experience building SQL and Python analytics.",
            "fact_ids": [facts[4]["id"]],
        },
        "sections": [
            {
                "kind": "experience",
                "fact_id": exp["id"],
                "organization": exp["organization"],
                "title": exp["title"],
                "location": exp["location"],
                "start_date": exp["start_date"],
                "end_date": exp["end_date"],
                "is_current": exp["is_current"],
                "bullets": [
                    {"text": "Built 12 SQL dashboards used by 40 finance analysts.", "fact_id": exp["id"]},
                    {
                        "text": "Automated Python and Airflow reporting pipelines, cutting manual prep time by 35%.",
                        "fact_id": exp["id"],
                    },
                ],
                "skills": ["SQL", "Python", "Airflow"],
            }
        ],
        "skills": ["SQL", "Python", "Airflow", "Tableau"],
        "placeholders": [],
    }


def test_valid_tailored_resume_passes(facts, valid_content):
    report = verify_resume(valid_content, facts)
    assert report["status"] == "passed"
    assert report["counts"] == {"red": 0, "yellow": 0}
    assert report["findings"] == []
    assert report["bullet_fact_map"] == [
        {"path": "sections[0].bullets[0]", "fact_id": facts[0]["id"]},
        {"path": "sections[0].bullets[1]", "fact_id": facts[0]["id"]},
    ]


def test_verifier_catches_injected_unsupported_claims(facts, valid_content):
    bad = json.loads(json.dumps(valid_content))
    bad["sections"][0]["organization"] = "Google"
    bad["sections"][0]["start_date"] = "2020-01-01"
    bad["sections"][0]["bullets"].append(
        {"text": "Increased revenue by 99% using Rust and Google Cloud.", "fact_id": facts[0]["id"]}
    )
    bad["skills"].append("Rust")
    bad["summary"]["text"] = "Led 99% growth with Kubernetes."

    report = verify_resume(bad, facts)
    codes = {finding["code"] for finding in report["findings"]}
    assert report["status"] == "blocked"
    assert report["counts"]["red"] >= 4
    assert "company_mismatch" in codes
    assert "date_mismatch" in codes
    assert "unsupported_metric" in codes
    assert "unsupported_skill" in codes


def test_verifier_catches_company_embedded_in_bullet_text(facts, valid_content):
    content = json.loads(json.dumps(valid_content))
    content["sections"][0]["bullets"].append(
        {
            "text": "Built SQL dashboards for Google Cloud Inc.",
            "fact_id": facts[0]["id"],
        }
    )
    report = verify_resume(content, facts)
    assert report["status"] == "blocked"
    codes = {finding["code"] for finding in report["findings"]}
    assert "unsupported_entity" in codes
    assert "unsupported_company" in codes


def test_missing_or_unknown_fact_and_unapproved_fact_are_red(facts, valid_content):
    bad = json.loads(json.dumps(valid_content))
    bad["sections"][0]["bullets"] = [
        {"text": "Built 12 SQL dashboards used by 40 finance analysts.", "fact_id": None},
        {"text": "Claimed 500% growth.", "fact_id": "99999999-9999-4999-8999-999999999999"},
    ]
    facts_with_unapproved = facts + [
        {
            "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "kind": "experience",
            "title": "Head of Everything",
            "bullets": ["Claimed 500% growth"],
            "verified": False,
        }
    ]
    bad["summary"] = {"text": "Data analyst", "fact_ids": ["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"]}
    report = verify_resume(bad, facts_with_unapproved)
    codes = {finding["code"] for finding in report["findings"]}
    assert report["status"] == "blocked"
    assert "missing_fact_id" in codes
    assert "unknown_fact" in codes
    assert "unapproved_fact" in codes
    assert "summary_without_fact" not in codes
    assert "unsupported_metric" in codes


def test_missing_header_fields_are_yellow_placeholders_not_fabricated(facts, valid_content):
    content = json.loads(json.dumps(valid_content))
    content["header"]["phone"] = None
    content["header"]["location"] = ""
    content["header"]["full_name"] = None
    content["placeholders"] = [
        {"field": "full_name", "label": "Add your full name"},
        {"field": "phone", "label": "Add your phone number"},
    ]
    report = verify_resume(content, facts)
    assert report["status"] == "warning"
    assert report["counts"]["red"] == 0
    yellow_paths = {finding.get("path") for finding in report["findings"] if finding["severity"] == "yellow"}
    assert {"header.full_name", "header.phone", "header.location"} <= yellow_paths
    assert "missing_field" in {finding["code"] for finding in report["findings"]}


def test_bullet_section_mismatch_and_summary_metric_grounding(facts, valid_content):
    content = json.loads(json.dumps(valid_content))
    content["sections"][0]["bullets"][0]["fact_id"] = facts[1]["id"]
    content["summary"]["text"] = "Data analyst with 4 years of experience, 99% delivery."
    content["summary"]["fact_ids"] = [facts[4]["id"]]
    report = verify_resume(content, facts)
    codes = {finding["code"] for finding in report["findings"]}
    assert report["status"] == "blocked"
    assert "bullet_section_mismatch" in codes
    assert "unsupported_metric" in codes
    assert "unknown_fact" not in codes


def test_string_bullets_are_rejected_without_fact_id(facts, valid_content):
    content = json.loads(json.dumps(valid_content))
    content["sections"][0]["bullets"] = ["Built 12 SQL dashboards used by 40 finance analysts."]
    report = verify_resume(content, facts)
    assert report["status"] == "blocked"
    assert any(f["code"] == "missing_fact_id" for f in report["findings"])
