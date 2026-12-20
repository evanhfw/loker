from __future__ import annotations

from loker_pipeline import normalize
from loker_pipeline.config import load_cfg


def _evcfg() -> dict:
    return normalize.build_eval_config(load_cfg(force=True)["taxonomy"])


def test_canonical_url_normalizes_generic_and_known_hosts():
    assert normalize.canonical_url("http://Example.com//jobs//7/?ref=x#frag") == (
        "http://example.com/jobs/7"
    )
    assert normalize.canonical_url("www.example.com/jobs/7/") == "https://example.com/jobs/7"
    assert normalize.canonical_url(
        "https://www.linkedin.com/jobs/view/data-analyst-at-example-1234567890/?trk=x"
    ) == "https://www.linkedin.com/jobs/view/1234567890/"
    assert normalize.canonical_url(
        "https://id.jobstreet.com/job/1234567-abc?type=standard"
    ) == "https://id.jobstreet.com/job/1234567"
    assert normalize.canonical_url("") == ""


def test_infer_source_and_external_id_are_deterministic():
    assert normalize.infer_source_from_url("https://www.linkedin.com/jobs/view/1") == "linkedin"
    assert normalize.infer_source_from_url("https://id.jobstreet.com/job/123") == "jobstreet"
    assert normalize.infer_source_from_url("https://example.invalid/jobs/1") == "other"
    assert normalize.external_id_from_url(
        "https://www.linkedin.com/jobs/view/data-123456789/"
    ) == "123456789"
    assert normalize.external_id_from_url("https://example.invalid/jobs/9") == (
        normalize.external_id_from_url("https://example.invalid/jobs/9")
    )
    assert len(normalize.external_id_from_url("https://example.invalid/jobs/9")) == 16


def test_city_bucket_and_text_helpers():
    assert normalize.city_bucket("Jakarta Selatan") == "jakarta"
    assert normalize.city_bucket("Kota Surabaya, Jawa Timur") == "surabaya"
    assert normalize.city_bucket("Indonesia") == ""
    assert normalize.city_bucket("Remote") == ""
    assert normalize.city_bucket("Medan\n") == "medan"
    assert normalize.slugify("  Data Analyst / AI  ") == "data-analyst-ai"
    assert normalize.norm_text("Data  Analyst!") == "data analyst"
    assert normalize.s_(["SQL", " Python "]) == "SQL, Python"


def test_evaluate_eligible_job_scores_and_normalizes():
    out = normalize.evaluate({
        "title": "Junior Data Analyst",
        "company": "Example Corp",
        "location": "Jakarta",
        "work_type": "Remote",
        "salary_text": "Rp 10-15 juta",
        "extra": "fresh-grad OK",
    }, _evcfg())
    assert out["role_family"] == "data_ai"
    assert out["eligible"] is True
    assert out["reject_reason"] is None
    assert out["is_remote"] is True
    assert out["fresh_flag"] is True
    assert out["location_focus"] is True
    assert out["score"] == 10
    assert out["city_bucket"] == "jakarta"
    assert out["dedupe_sig"] == "junior data analyst|example corp|jakarta"
    assert len(out["content_hash"]) == 64


def test_evaluate_rejections_cover_noise_block_family_and_location():
    noise = normalize.evaluate({
        "title": "Sales Data Analyst", "company": "Example", "location": "Jakarta",
    }, _evcfg())
    assert noise["eligible"] is False
    assert noise["reject_reason"].startswith("judul noise")

    blocked = normalize.evaluate({
        "title": "Senior Data Analyst", "company": "Example", "location": "Jakarta",
    }, _evcfg())
    assert blocked["eligible"] is False
    assert blocked["reject_reason"] == "level senior/lead/manager"

    wrong_family = normalize.evaluate({
        "title": "Chef", "company": "Example", "location": "Jakarta",
    }, _evcfg())
    assert wrong_family["eligible"] is False
    assert wrong_family["reject_reason"] == "bukan peran data/AI"

    wrong_location = normalize.evaluate({
        "title": "Data Analyst", "company": "Example", "location": "Singapore",
    }, _evcfg())
    assert wrong_location["eligible"] is False
    assert wrong_location["reject_reason"] == "lokasi di luar fokus"

    remote_anywhere = normalize.evaluate({
        "title": "Data Analyst", "company": "Example", "location": "Singapore",
        "work_type": "Remote",
    }, _evcfg())
    assert remote_anywhere["eligible"] is True


def test_salary_parsing_formats_and_invalid_values():
    assert normalize.parse_salary("Rp 7.000.000 - 9.000.000") == {
        "salary_min": 7_000_000, "salary_max": 9_000_000, "salary_currency": "IDR",
    }
    assert normalize.parse_salary("Rp8.000.000 - Rp10.000.000")["salary_max"] == 10_000_000
    assert normalize.parse_salary("8000000-10000000 IDR")["salary_min"] == 8_000_000
    assert normalize.parse_salary("Rp 10-15 juta") == {
        "salary_min": 10_000_000, "salary_max": 15_000_000, "salary_currency": "IDR",
    }
    assert normalize.parse_salary("$90k-$120k") == {
        "salary_min": 90_000, "salary_max": 120_000, "salary_currency": "USD",
    }
    assert normalize.parse_salary("Competitive") == {
        "salary_min": None, "salary_max": None, "salary_currency": None,
    }
    assert normalize.parse_salary("Rp 15.000.000 - 10.000.000")["salary_min"] is None
    assert normalize.parse_salary("")["salary_max"] is None


def test_work_type_normalization_and_evaluate_derives_structured_fields():
    assert normalize.normalize_work_arrangement("WFH / Hybrid") == "hybrid"
    assert normalize.normalize_work_arrangement("On-site Jakarta") == "onsite"
    assert normalize.normalize_work_arrangement("Remote") == "remote"
    assert normalize.normalize_employment_type("Full-time") == "full_time"
    assert normalize.normalize_employment_type("Contract") == "contract"
    assert normalize.normalize_employment_type("Magang") == "internship"
    assert normalize.normalize_employment_type("") is None
    out = normalize.evaluate({
        "title": "Data Analyst",
        "company": "Example",
        "location": "Jakarta",
        "work_type": "Hybrid Full-time",
        "salary_text": "Rp 10-15 juta",
    }, _evcfg())
    assert out["work_arrangement"] == "hybrid"
    assert out["employment_type"] == "full_time"
    assert out["salary_min"] == 10_000_000
    assert out["salary_max"] == 15_000_000
    assert out["salary_currency"] == "IDR"


def test_content_hash_tracks_description_and_ignores_tail_past_limit():
    base = normalize.job_content_hash(
        "Data Analyst", "Example", "Jakarta", "Full time", "", "", "Build pipelines."
    )
    changed = normalize.job_content_hash(
        "Data Analyst", "Example", "Jakarta", "Full time", "", "", "Build reports."
    )
    assert base != changed
    assert base == normalize.job_content_hash(
        "  data analyst ", "EXAMPLE", "Jakarta", "Full time", "", "", "build pipelines."
    )

    long_a = "a" * 2000 + " first tail"
    long_b = "a" * 2000 + " second tail"
    assert normalize.job_content_hash("T", "C", "L", "W", "", "", long_a) == (
        normalize.job_content_hash("T", "C", "L", "W", "", "", long_b)
    )
