import io
import json
from pathlib import Path

import pytest
from pypdf import PdfReader

from loker_ai.resume_llm import MemoryUsageSink, MockLLMProvider
from loker_ai.resume_renderer import ResumeRenderError, render_resume_html, render_resume_pdf
from loker_ai.resume_templates import TenantTemplate, TenantTemplateRepository
from loker_ai.resume_workflow import ResumeTailorWorkflow

FIXTURES = Path(__file__).parent / "fixtures"


def _draft():
    seed = json.loads((FIXTURES / "resume_studio_seed.json").read_text(encoding="utf-8"))
    workflow = ResumeTailorWorkflow(MockLLMProvider(), usage_sink=MemoryUsageSink())
    request = {
        "job_key": 4242,
        "job": seed["job"],
        "target_title": seed["job"]["title"],
        "facts": seed["facts"],
        "profile": seed["profile"],
        "preferences": seed["preferences"],
    }
    plan = workflow.plan(request)
    content, _ = workflow.draft({**request, "plan": plan})
    return content


def test_html_is_single_column_ats_friendly_and_escaped():
    content = _draft()
    content["sections"][0]["bullets"][0]["text"] = "<script>alert(1)</script> Built dashboards"
    html = render_resume_html(content)
    lowered = html.lower()
    assert "<!doctype html>" in lowered
    assert "<table" not in lowered
    assert "<script" not in lowered
    assert "&lt;script&gt;" in html
    assert "Nadia Putri" in html
    assert "PT Karya Data" in html
    assert "<h2>Summary</h2>" in html
    assert "<h2>Experience</h2>" in html
    assert "<h2>Skills</h2>" in html


def test_missing_fields_render_placeholders_not_fabricated_values():
    content = _draft()
    content["header"]["phone"] = None
    content["header"]["location"] = None
    content["placeholders"] = [
        {"field": "phone", "label": "Add your phone number"},
        {"field": "location", "label": "Add your location"},
    ]
    html = render_resume_html(content)
    assert "[Add your phone number]" in html
    assert "[Add your location]" in html


def test_multi_tenant_template_registry_isolated_and_falls_back_to_loker():
    repo = TenantTemplateRepository()
    repo.register(
        TenantTemplate(
            tenant="partner",
            brand_name="Partner",
            primary="#0E7490",
            ink="#111827",
        )
    )
    content = _draft()
    partner_html = render_resume_html(content, tenant="partner", templates=repo)
    loker_html = render_resume_html(content, tenant="loker", templates=repo)
    unknown_html = render_resume_html(content, tenant="missing-tenant", templates=repo)
    assert "#0E7490" in partner_html
    assert "#0E7490" not in loker_html
    assert "#4F46E5" in loker_html
    assert "#4F46E5" in unknown_html
    assert "Partner" not in loker_html


def test_pdf_renders_selectable_text_and_placeholders():
    content = _draft()
    content["header"]["phone"] = None
    content["placeholders"] = [{"field": "phone", "label": "Add your phone number"}]
    pdf = render_resume_pdf(content, engine="typst")
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 1000
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) >= 1
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Nadia Putri" in text
    assert "PT Karya Data" in text
    assert "40 finance analysts" in text
    assert "35%" in text
    assert "Add your phone number" in text


def test_pdf_auto_engine_falls_back_when_weasyprint_unavailable():
    content = _draft()
    pdf = render_resume_pdf(content, engine="auto")
    assert pdf.startswith(b"%PDF")
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or ""
    assert "Nadia Putri" in text


def test_explicit_unavailable_weasyprint_fails_without_content_leak(monkeypatch):
    def boom(_html):
        raise OSError("missing native pango")

    monkeypatch.setattr("loker_ai.resume_renderer._render_pdf_weasyprint", boom)
    with pytest.raises(ResumeRenderError) as exc:
        render_resume_pdf(_draft(), engine="weasyprint")
    assert exc.value.code == "pdf_engine_unavailable"
