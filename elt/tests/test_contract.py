from __future__ import annotations

import datetime
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "public-job-contract.md"
MODEL = ROOT / "elt" / "dbt" / "models" / "gold" / "public_job.sql"
GO_FILE = ROOT / "go" / "cmd" / "api" / "jobs.go"
SAMPLES = Path(__file__).parent / "fixtures" / "public_job_samples.json"


def _doc_fields() -> list[tuple[str, str, str]]:
    rows = []
    in_table = False
    for line in DOC.read_text().splitlines():
        if line.startswith("| Column | Type | Null? |"):
            in_table = True
            continue
        if in_table:
            if not line.startswith("|"):
                break
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells[0].startswith("---"):
                continue
            rows.append((cells[0].strip("`"), cells[1].strip("`"), cells[2]))
    return rows


def _split_select_fields(select_body: str) -> list[str]:
    fields = []
    depth = 0
    in_str = False
    buf = []
    for ch in select_body:
        if in_str:
            buf.append(ch)
            if ch == "'":
                in_str = False
            continue
        if ch == "'":
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            fields.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        fields.append("".join(buf).strip())
    return fields


def _alias(expr: str) -> str:
    m = re.search(r"\bas\s+([a-z_][a-z0-9_]*)\s*$", expr, re.I)
    if m:
        return m.group(1)
    return expr.split(".")[-1].strip()


def _dbt_public_job_fields() -> list[str]:
    sql = MODEL.read_text()
    m = re.search(r"^select\s+(.*?)\nfrom\s+normalized\s+n\s*$", sql, re.S | re.I | re.M)
    assert m, "could not find final select in public_job.sql"
    return [_alias(expr) for expr in _split_select_fields(m.group(1))]


def _go_columns() -> list[str]:
    go = GO_FILE.read_text()
    m = re.search(r"const publicJobColumns = `(.*?)`", go, re.S)
    assert m, "publicJobColumns not found"
    return [col.strip() for col in m.group(1).replace("\n", " ").split(",") if col.strip()]


def _go_json_tags() -> list[str]:
    go = GO_FILE.read_text()
    block = re.search(r"type publicJob struct \{(.*?)\n\}", go, re.S)
    assert block, "publicJob struct not found"
    return re.findall(r'json:"([^"]+)"', block.group(1))


def test_public_job_contract_fields_match_docs_go_and_dbt():
    doc_rows = _doc_fields()
    doc_fields = [name for name, _type, _nullable in doc_rows]
    go_columns = _go_columns()
    go_tags = _go_json_tags()
    dbt_fields = _dbt_public_job_fields()

    assert len(doc_fields) == 24
    assert doc_fields == go_columns == go_tags == dbt_fields
    assert len(set(doc_fields)) == len(doc_fields)
    for forbidden in ("description", "raw_description", "raw_jd", "jd", "job_description"):
        assert forbidden not in doc_fields

    assert ("job_key", "bigint", "no") in doc_rows
    assert ("cluster_key", "text", "no") in doc_rows
    assert ("skill_tags", "text[]", "no") in doc_rows
    assert ("company_domain", "text", "yes") in doc_rows


def test_public_job_sample_snapshots_match_contract_and_doc_sample():
    samples = json.loads(SAMPLES.read_text())
    assert len(samples) >= 2
    doc_fields = [name for name, _type, _nullable in _doc_fields()]
    nullable = {name for name, _type, null in _doc_fields() if null == "yes"}

    for sample in samples:
        assert list(sample.keys()) == doc_fields
        for field in doc_fields:
            if field in nullable:
                continue
            assert sample[field] is not None, field
        assert sample["verified"] is True
        assert sample["slug"].endswith(f"-{sample['job_key']}")
        assert re.match(r"^https?://\S+$", sample["apply_url"])
        assert sample["work_arrangement"] in {"remote", "hybrid", "onsite", "unknown"}
        assert sample["employment_type"] in {
            "full_time", "part_time", "contract", "temporary", "freelance",
            "internship", "unspecified",
        }
        assert isinstance(sample["skill_tags"], list)
        assert all(tag and tag == tag.lower().strip() for tag in sample["skill_tags"])
        assert isinstance(sample["job_key"], int)
        assert isinstance(sample["company_verified"], bool)
        datetime.datetime.fromisoformat(sample["last_verified_at"].replace("Z", "+00:00"))
        datetime.datetime.fromisoformat(sample["posted_at"].replace("Z", "+00:00"))
        if sample["company_domain"] is not None:
            assert sample["company_verified"] is True
            assert re.match(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$", sample["company_domain"])
        if sample["company_logo_url"] is not None:
            assert sample["company_verified"] is True
            assert sample["company_logo_url"].startswith("https://")
        if sample["salary_min"] is not None and sample["salary_max"] is not None:
            assert sample["salary_min"] <= sample["salary_max"]
        assert "description" not in sample

    doc = DOC.read_text()
    m = re.search(
        r"Sample `GET /v1/jobs` response item:\s*```json\s*(\{.*?\})\s*```",
        doc,
        re.S,
    )
    assert m, "documented sample response not found"
    assert json.loads(m.group(1)) == samples[0]


def test_public_job_sql_and_dbt_tests_protect_contract_rules():
    model = MODEL.read_text()
    assert "j.status = 'active'" in model
    assert "j.last_verified_at >= now() - make_interval(days => coalesce(s.ttl_days, 7))" in model
    assert "j.expires_at is null or j.expires_at > now()" in model
    assert "row_number() over (" in model
    assert "partition by c.cluster_key" in model

    test_dir = ROOT / "elt" / "dbt" / "tests"
    fresh = (test_dir / "public_job_fresh_active.sql").read_text()
    assert "j.status <> 'active'" in fresh
    assert "p.last_verified_at is null" in fresh
    assert "ttl_days" in fresh
    assert "j.expires_at <= now()" in fresh

    fields = (test_dir / "public_job_fields_valid.sql").read_text()
    assert "required field empty" in fields
    assert "invalid apply_url" in fields
    assert "invalid company_domain" in fields
    assert "unverified company metadata exposed" in fields

    coverage = (test_dir / "jd_coverage_valid.sql").read_text()
    assert "active_with_description > active_jobs" in coverage
    assert "eligible_coverage < 0" in coverage

    raw_jd = (test_dir / "public_job_no_raw_jd.sql").read_text()
    assert "raw description leaked into summary" in raw_jd
    assert "job_private" in raw_jd
