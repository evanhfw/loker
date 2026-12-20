import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pypdf import PdfReader

from loker_ai.main import create_app
from loker_ai.resume_llm import MemoryUsageSink, MockLLMProvider
from loker_ai.resume_workflow import ResumeTailorWorkflow
from loker_ai.telemetry import setup_telemetry

FIXTURES = Path(__file__).parent / "fixtures"


def _seed():
    return json.loads((FIXTURES / "resume_studio_seed.json").read_text(encoding="utf-8"))


def _client():
    state = setup_telemetry(
        "loker-ai",
        {"APP_ENV": "test", "APP_VERSION": "test"},
        span_exporter=InMemorySpanExporter(),
        set_global=False,
    )
    sink = MemoryUsageSink()
    workflow = ResumeTailorWorkflow(MockLLMProvider(), usage_sink=sink, max_repair_attempts=0)
    app = create_app(telemetry_state=state, resume_workflow=workflow)
    return TestClient(app), sink


def _payload(seed, custom_jd=None):
    return {
        "user_id": "00000000-0000-4000-8000-000000000001",
        "job_key": seed["job"]["job_key"],
        "job": seed["job"],
        "custom_jd": custom_jd,
        "target_title": seed["job"]["title"],
        "facts": seed["facts"],
        "profile": seed["profile"],
        "preferences": seed["preferences"],
    }


def test_resume_plan_draft_verify_render_contract(caplog, capsys):
    client, sink = _client()
    seed = _seed()
    secret_jd = "Confidential JD marker: build analytics dashboards for the team."
    plan_response = client.post("/api/v1/ai/resume/plan", json=_payload(seed, secret_jd))
    assert plan_response.status_code == 200
    plan = plan_response.json()["plan"]
    assert plan["selected_fact_ids"] == [fact["id"] for fact in seed["facts"]]

    draft_response = client.post(
        "/api/v1/ai/resume/draft",
        json={**_payload(seed, secret_jd), "plan": plan},
    )
    assert draft_response.status_code == 200
    draft = draft_response.json()
    content = draft["content"]
    fact_check = draft["fact_check"]
    assert fact_check["status"] == "passed"
    assert fact_check["counts"] == {"red": 0, "yellow": 0}
    bullets = [b for section in content["sections"] for b in section["bullets"]]
    assert bullets and all(b["fact_id"] in {f["id"] for f in seed["facts"]} for b in bullets)

    verify_bad = client.post(
        "/api/v1/ai/resume/verify",
        json={
            "facts": seed["facts"],
            "content": {
                **content,
                "skills": [*content["skills"], "Rust"],
                "sections": [
                    {
                        **content["sections"][0],
                        "bullets": [
                            *content["sections"][0]["bullets"],
                            {
                                "text": "Cut costs by 99% for Google.",
                                "fact_id": content["sections"][0]["fact_id"],
                            },
                        ],
                    },
                    *content["sections"][1:],
                ],
            },
        },
    )
    assert verify_bad.status_code == 200
    assert verify_bad.json()["fact_check"]["status"] == "blocked"
    codes = {f["code"] for f in verify_bad.json()["fact_check"]["findings"]}
    assert {"unsupported_metric", "unsupported_skill"} <= codes

    html_response = client.post("/api/v1/ai/resume/render/html", json={"content": content})
    assert html_response.status_code == 200
    assert "text/html" in html_response.headers["content-type"]
    assert "Nadia Putri" in html_response.text
    assert "<table" not in html_response.text.lower()

    pdf_response = client.post("/api/v1/ai/resume/render/pdf", json={"content": content})
    assert pdf_response.status_code == 200
    assert pdf_response.headers["content-type"].startswith("application/pdf")
    pdf = pdf_response.content
    assert pdf.startswith(b"%PDF")
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or ""
    assert "Nadia Putri" in text
    assert "PT Karya Data" in text

    assert [r.operation for r in sink.records] == ["resume_plan", "resume_draft"]
    output = capsys.readouterr()
    assert secret_jd not in output.out
    assert secret_jd not in output.err
    assert secret_jd not in caplog.text


def test_resume_api_validation_and_error_contract():
    client, _ = _client()
    seed = _seed()
    no_facts = {**_payload(seed), "facts": []}
    response = client.post("/api/v1/ai/resume/plan", json=no_facts)
    assert response.status_code == 422
    assert response.json() == {"error": "approved_facts_required"}

    oversized_jd = client.post(
        "/api/v1/ai/resume/plan",
        json=_payload(seed, "x" * 20_001),
    )
    assert oversized_jd.status_code == 422
    assert "custom_jd" not in oversized_jd.text or "Confidential" not in oversized_jd.text
