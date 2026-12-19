from __future__ import annotations

import json

import pytest

from loker_pipeline.extract import (
    EMPLOYMENT_TYPES,
    LEVELS,
    PUBLIC_FIELDS,
    SUMMARY_MAX_CHARS,
    WORK_ARRANGEMENTS,
    clean_description,
    extract_job,
    payload_shape_errors,
    public_payload,
    run_extract,
    summary_is_safe,
)


def _rec(**overrides):
    rec = {
        "title": "Data Analyst",
        "company": "PT Contoh",
        "description": "",
        "location": "Jakarta",
        "work_arrangement": None,
        "employment_type": None,
        "salary_min": None,
        "salary_max": None,
        "salary_currency": None,
        "salary_text": "",
    }
    rec.update(overrides)
    return rec


@pytest.mark.parametrize("raw", [None, "", "   ", "\n\t", "<div></div>", "<p></p>", "<broken"])
def test_empty_and_malformed_descriptions_do_not_crash(raw):
    out = extract_job(_rec(description=raw))
    payload = public_payload(out)
    assert payload_shape_errors(payload) == []
    assert payload["summary_2sent"] is None
    assert payload["skills"] == []
    assert payload["min_years"] is None
    assert payload["max_years"] is None
    assert payload["salary_min"] is None
    assert payload["salary_max"] is None
    assert payload["salary_currency"] is None


def test_html_description_cleaned_and_script_removed():
    raw = (
        "<html><body><script>alert('secret')</script><style>.x{}</style>"
        "<h1>Data Engineer</h1><p>Build ETL pipelines with Python and SQL.</p>"
        "<ul><li>Minimum 3 years of experience</li></ul></body></html>"
    )
    cleaned = clean_description(raw)
    assert "alert" not in cleaned and "secret" not in cleaned
    assert "Data Engineer" in cleaned and "Minimum 3 years" in cleaned
    out = extract_job(_rec(title="Data Engineer", description=raw))
    assert out["min_years"] == 3
    assert out["level"] == "mid"
    assert "Python" in out["skills"] and "SQL" in out["skills"]
    assert "<" not in (out["summary_2sent"] or "")
    assert summary_is_safe(out["summary_2sent"], raw)


def test_skill_synonyms_normalize_en_and_id():
    out = extract_job(_rec(
        title="Machine Learning Engineer",
        description=(
            "Kami mencari kandidat dengan pengalaman ML, pembelajaran mesin, "
            "kecerdasan buatan, analisis data, Postgres, PowerBI, Big Query dan scikit learn."
        ),
    ))
    skills = set(out["skills"])
    assert {"Machine Learning", "Artificial Intelligence", "Data Analysis",
            "PostgreSQL", "Power BI", "BigQuery", "scikit-learn"} <= skills
    assert "A/B Testing" not in skills
    assert "SQL" not in skills  # no standalone sql mention
    assert "MySQL" not in skills
    assert out["evidence"]["skills"]["PostgreSQL"]["alias"] == "postgres"
    assert out["evidence"]["skills"]["Machine Learning"]["alias"] in {"ml", "pembelajaran mesin"}


def test_skill_boundaries_avoid_substring_false_positives():
    out = extract_job(_rec(
        title="Web Developer",
        description="Build HTML pages and use JavaScript. Excellent communication.",
    ))
    skills = set(out["skills"])
    assert "JavaScript" in skills
    assert "Machine Learning" not in skills  # html must not match ml
    assert "Excel" not in skills  # excellent must not match excel
    assert "SQL" not in skills
    assert "Java" not in skills  # javascript must not match java


def test_min_max_years_patterns():
    cases = [
        ("Minimum 3 years of experience in analytics.", 3, None),
        ("Requirements: 1-3 years experience with Python.", 1, 3),
        ("Pengalaman minimal 2 tahun di bidang data.", 2, None),
        ("5+ years of relevant experience required.", 5, None),
        ("At least 4 years of experience.", 4, None),
        ("Up to 2 years of experience is acceptable.", None, 2),
        ("Fresh graduate welcome; no experience required.", 0, None),
        ("This contract runs for 1 year only.", None, None),
        ("A 3-year contract position.", None, None),
        ("No experience requirement stated.", None, None),
    ]
    for text, exp_min, exp_max in cases:
        out = extract_job(_rec(description=text))
        assert (out["min_years"], out["max_years"]) == (exp_min, exp_max), text


def test_level_rules_and_fallbacks():
    assert extract_job(_rec(title="Data Analyst Intern", description=""))["level"] == "internship"
    assert extract_job(_rec(title="Magang Data Analyst", description=""))["level"] == "internship"
    assert extract_job(_rec(title="Senior Data Analyst", description=""))["level"] == "senior"
    assert extract_job(_rec(title="Junior Data Engineer", description=""))["level"] == "junior"
    assert extract_job(_rec(title="Entry Level Data Analyst", description=""))["level"] == "entry"
    assert extract_job(_rec(title="Data Analyst", description="Minimum 5 years experience."))["level"] == "senior"
    assert extract_job(_rec(title="Data Analyst", description="Minimum 3 years experience."))["level"] == "mid"
    assert extract_job(_rec(title="Data Analyst", description="Minimum 1 year experience."))["level"] == "junior"
    assert extract_job(_rec(title="Data Analyst", description="0 years experience required."))["level"] == "entry"
    assert extract_job(_rec(title="Data Analyst", description=""))["level"] is None
    assert extract_job(_rec(title="Data Analyst", description="No level info here."))["level"] is None
    assert set(LEVELS) == {"internship", "entry", "junior", "mid", "senior"}


def test_work_arrangement_metadata_and_text():
    assert extract_job(_rec(work_arrangement="Remote"))["work_arrangement"] == "remote"
    assert extract_job(_rec(work_arrangement="Hybrid"))["work_arrangement"] == "hybrid"
    assert extract_job(_rec(work_arrangement="Onsite"))["work_arrangement"] == "onsite"
    assert extract_job(_rec(description="This is a fully remote role."))["work_arrangement"] == "remote"
    assert extract_job(_rec(description="Hybrid work with 3 days in office."))["work_arrangement"] == "hybrid"
    assert extract_job(_rec(description="Work from office in Jakarta."))["work_arrangement"] == "onsite"
    assert extract_job(_rec(location="Jakarta (Hybrid)"))["work_arrangement"] == "hybrid"
    assert extract_job(_rec(description="Not remote; onsite only."))["work_arrangement"] == "onsite"
    assert extract_job(_rec())["work_arrangement"] is None
    assert set(WORK_ARRANGEMENTS) == {"remote", "hybrid", "onsite"}


def test_employment_type_metadata_and_text():
    assert extract_job(_rec(employment_type="FULL_TIME"))["employment_type"] == "full_time"
    assert extract_job(_rec(employment_type="Contract"))["employment_type"] == "contract"
    assert extract_job(_rec(employment_type="Internship"))["employment_type"] == "internship"
    assert extract_job(_rec(employment_type="Part-time"))["employment_type"] == "part_time"
    assert extract_job(_rec(employment_type="Temporary"))["employment_type"] == "temporary"
    assert extract_job(_rec(employment_type="Freelance"))["employment_type"] == "freelance"
    assert extract_job(_rec(description="This is a full-time position."))["employment_type"] == "full_time"
    assert extract_job(_rec(description="Status: Kontrak 12 bulan."))["employment_type"] == "contract"
    assert extract_job(_rec(title="Data Analyst Intern", description=""))["employment_type"] == "internship"
    assert extract_job(_rec())["employment_type"] is None
    assert set(EMPLOYMENT_TYPES) == {
        "full_time", "part_time", "contract", "internship", "temporary", "freelance"
    }


def test_salary_only_from_source_metadata():
    out = extract_job(_rec(
        description="Salary Rp 15.000.000 - Rp 25.000.000 per month. Gaji kompetitif.",
        salary_text="Rp 15-25 juta",
    ))
    assert out["salary_min"] is None
    assert out["salary_max"] is None
    assert out["salary_currency"] is None
    assert out["sources"]["salary"] is None
    assert out["confidence"]["salary"] is None

    out2 = extract_job(_rec(
        salary_min="10000000", salary_max=15000000, salary_currency="idr",
        description="Salary is negotiable.",
    ))
    assert out2["salary_min"] == 10000000
    assert out2["salary_max"] == 15000000
    assert out2["salary_currency"] == "IDR"
    assert out2["sources"]["salary"] == "source_metadata"
    assert out2["confidence"]["salary"] == 1.0


def test_summary_follows_jd_and_never_leaks_raw_html():
    raw = (
        "<div>We are looking for a Data Engineer to build reliable ETL pipelines. "
        "You will work with Python and SQL.</div>"
        "<ul><li>Requirements: 3 years of experience</li></ul>"
    )
    out = extract_job(_rec(title="Different Title Not In JD", description=raw))
    summary = out["summary_2sent"]
    assert summary
    assert len(summary) <= SUMMARY_MAX_CHARS
    assert "\n" not in summary and "<" not in summary and ">" not in summary
    assert "Data Engineer" in summary
    assert summary_is_safe(summary, raw)

    # No description means no summary; title is not fabricated into one.
    empty = extract_job(_rec(title="Senior Data Analyst", description=""))
    assert empty["summary_2sent"] is None

    # Safety validator rejects raw HTML, newlines, long dumps and 3 sentences.
    assert not summary_is_safe("<b>raw</b>")
    assert not summary_is_safe("line one\nline two")
    assert not summary_is_safe("a " * 200)
    assert not summary_is_safe("One sentence here. Two sentences here. Three sentences here.")


def test_payload_shape_confidence_sources_and_internal_evidence():
    out = extract_job(_rec(
        title="Senior Data Scientist",
        description="We build machine learning models with Python. Minimum 5 years of experience.",
        work_arrangement="remote",
        employment_type="FULL_TIME",
        salary_min=1000,
    ))
    payload = public_payload(out)
    assert payload_shape_errors(payload) == []
    assert set(payload) == set(PUBLIC_FIELDS)
    assert "evidence" not in payload
    assert "evidence" in out
    assert out["evidence"]["skills"]["Python"]["alias"] == "python"
    assert out["evidence"]["min_years"]["match"]
    assert payload["sources"]["level"] == "title"
    assert 0 < payload["confidence"]["skills"] <= 1
    assert json.loads(json.dumps(payload)) == payload


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        sql_norm = " ".join(sql.split())
        if sql_norm.startswith("SELECT job_key, source, content_hash"):
            self._rows = list(self.conn.jobs)
            if params:
                if self.conn.source:
                    pass
            return
        if sql_norm.startswith("SELECT content_hash FROM silver.job_extract"):
            hashes = params[0] if params else []
            self._rows = [
                {"content_hash": h} for h in hashes
                if h in self.conn.cache
            ]
            return
        if sql_norm.startswith("INSERT INTO silver.job_extract"):
            content_hash, extractor_version, payload, evidence = params
            self.conn.cache[content_hash] = {
                "extractor_version": extractor_version,
                "payload": json.loads(payload),
                "evidence": json.loads(evidence),
            }
            self.conn.inserts += 1
            self._rows = []
            return
        if sql_norm.startswith("UPDATE silver.job SET summary ="):
            self._rows = []
            return
        raise AssertionError(f"unexpected sql: {sql_norm[:80]}")

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    def __init__(self, jobs):
        self.jobs = jobs
        self.cache = {}
        self.inserts = 0
        self.commits = 0
        self.source = None

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.commits += 1


def test_cache_keyed_by_content_hash_and_force():
    jobs = [
        {
            "job_key": 1, "source": "review", "content_hash": "h1",
            "title": "Data Analyst", "company": "A", "description": "SQL and Excel.",
            "location": "Jakarta", "work_arrangement": None, "employment_type": None,
            "salary_min": None, "salary_max": None, "salary_currency": None,
        },
        {
            "job_key": 2, "source": "review", "content_hash": "h2",
            "title": "Data Engineer", "company": "B",
            "description": "Python and PostgreSQL. 3 years of experience.",
            "location": "Jakarta", "work_arrangement": "remote", "employment_type": "contract",
            "salary_min": None, "salary_max": None, "salary_currency": None,
        },
    ]
    conn = _FakeConn(jobs)
    first = run_extract(conn)
    assert first["scanned"] == 2
    assert first["extracted"] == 2
    assert first["cache_hits"] == 0
    assert first["failed"] == 0
    assert conn.inserts == 2

    second = run_extract(conn)
    assert second["scanned"] == 2
    assert second["extracted"] == 0
    assert second["cache_hits"] == 2
    assert conn.inserts == 2  # unchanged content stays cached

    forced = run_extract(conn, force=True)
    assert forced["cache_hits"] == 0
    assert forced["extracted"] == 2
    assert conn.inserts == 4

    # Changed content hash is a miss; unchanged sibling remains a hit.
    jobs[1]["content_hash"] = "h2-changed"
    jobs[1]["description"] = "Python and PostgreSQL. 5 years of experience."
    third = run_extract(conn)
    assert third["cache_hits"] == 1
    assert third["extracted"] == 1
    assert conn.cache["h2-changed"]["payload"]["min_years"] == 5
    assert conn.cache["h2-changed"]["payload"]["level"] == "senior"
    assert payload_shape_errors(conn.cache["h2-changed"]["payload"]) == []
