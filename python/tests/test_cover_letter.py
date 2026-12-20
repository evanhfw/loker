import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pypdf import PdfReader

from loker_ai.config import llm_model_config
from loker_ai.cover_letter import (
    ClaimInput,
    CoverLetterError,
    CoverLetterRequest,
    CoverLetterService,
    CoverLetterVerificationError,
    FactInput,
    InMemoryUsageStore,
    JobInput,
    LLMConfig,
    ProfileInput,
    verify_cover_letter_content,
)
from loker_ai.document_render import render_text_document_pdf
from loker_ai.guardrails import GuardConfig, GuardrailBlocked, InMemorySpendLedger, LLMGuard
from loker_ai.main import create_app
from loker_ai.metrics import Metrics
from loker_ai.telemetry import setup_telemetry

FIXTURES = Path(__file__).parent / "fixtures"
EVAL = json.loads((FIXTURES / "cover_letter_eval.json").read_text(encoding="utf-8"))


def _guard(
    *,
    quotas: dict[str, int] | None = None,
    kill_switch: bool = False,
    spend_cap_usd: float = 0.0,
    ledger: InMemorySpendLedger | None = None,
) -> LLMGuard:
    return LLMGuard(
        GuardConfig(
            kill_switch=kill_switch,
            spend_cap_usd=spend_cap_usd,
            quotas=quotas or {"cover_letter": 5},
        ),
        ledger=ledger,
        now=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
    )


def _service(
    *,
    guard: LLMGuard | None = None,
    llm_config: LLMConfig | None = None,
    transport: httpx.BaseTransport | None = None,
    metrics: Metrics | None = None,
    usage_store: InMemoryUsageStore | None = None,
) -> CoverLetterService:
    return CoverLetterService(
        guard or _guard(),
        metrics=metrics,
        llm_config=llm_config or LLMConfig(api_key=""),
        llm_transport=transport,
        usage_store=usage_store or InMemoryUsageStore(),
    )


def _request(tone: str = "professional", **overrides) -> CoverLetterRequest:
    payload = {
        "user_id": "11111111-1111-4111-8111-111111111111",
        "job": EVAL["job"],
        "jd_text": EVAL["jd_text"],
        "facts": EVAL["facts"],
        "profile": EVAL["profile"],
        "notes": EVAL["notes"],
        "tone": tone,
    }
    payload.update(overrides)
    return CoverLetterRequest(**payload)


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9%]+", text))


def test_template_generation_eval_factuality_and_tone():
    expected = EVAL["expected"]
    approved_ids = {
        fact["id"] for fact in EVAL["facts"] if fact.get("verified", True)
    }
    bodies: dict[str, str] = {}
    for tone, tone_expected in expected["tones"].items():
        service = _service()
        result = service.generate(_request(tone=tone))
        body = result["content"]
        bodies[tone] = body
        lowered = body.lower()

        assert result["model"] == "template-v1"
        assert result["fact_check"]["ok"] is True
        assert result["fact_check"]["checked_facts"] == len(approved_ids)
        assert result["claims"]
        for claim in result["claims"]:
            assert claim["fact_ids"]
            assert set(claim["fact_ids"]) <= approved_ids
            assert "fact-unverified" not in claim["fact_ids"]
        assert "fact-unverified" not in json.dumps(result)
        assert expected["required_phrase"].lower() in lowered
        assert "increased revenue" not in lowered
        assert "45" not in lowered
        assert "pt rahasia" not in lowered
        assert expected["min_words"] <= _word_count(body) <= expected["max_words"]
        if "max_words" in tone_expected:
            assert _word_count(body) <= tone_expected["max_words"]
        assert tone_expected["greeting"] in body
        assert tone_expected["closing"] in body
        for phrase in expected["forbidden_phrases"]:
            assert phrase.lower() not in lowered

    assert bodies["professional"] != bodies["friendly"]
    assert _word_count(bodies["concise"]) <= _word_count(bodies["professional"])

    for bad_tone in ("casual", "seductive"):
        with pytest.raises(CoverLetterError) as exc:
            _service().generate(_request(tone=bad_tone))
        assert exc.value.code == "invalid_tone"
        assert exc.value.status_code == 400


def test_required_empty_states_and_unverified_facts_only():
    service = _service()
    with pytest.raises(CoverLetterError) as no_facts:
        service.generate(
            CoverLetterRequest(
                user_id="user-1",
                job=JobInput(title="Data Analyst", company="Contoh"),
                facts=[],
            )
        )
    assert no_facts.value.code == "facts_required"
    assert no_facts.value.status_code == 400

    with pytest.raises(CoverLetterError) as no_job:
        service.generate(
            CoverLetterRequest(
                user_id="user-1",
                facts=[FactInput(id="f1", kind="skill", skills=["SQL"], verified=True)],
            )
        )
    assert no_job.value.code == "target_job_required"
    assert no_job.value.status_code == 400

    with pytest.raises(CoverLetterError) as only_unverified:
        service.generate(
            CoverLetterRequest(
                user_id="user-1",
                job=JobInput(title="Data Analyst", company="Contoh"),
                facts=[FactInput(id="f1", kind="skill", skills=["SQL"], verified=False)],
            )
        )
    assert only_unverified.value.code == "facts_required"


def test_verifier_flags_planted_invention_and_unknown_facts():
    facts = [FactInput(**item) for item in EVAL["facts"]]
    job = JobInput(**EVAL["job"])
    profile = ProfileInput(**EVAL["profile"])

    service = _service()
    base = service.generate(_request())
    content = base["content"] + (
        "\n\nI led a team of 25 engineers and increased revenue by 45%."
    )
    fact_check = verify_cover_letter_content(
        content=content,
        claims=[ClaimInput(**claim) for claim in base["claims"]],
        facts=facts,
        job=job,
        profile=profile,
    )
    assert fact_check["ok"] is False
    flagged_text = " ".join(item["text"] for item in fact_check["flagged_claims"]).lower()
    assert "led a team of 25 engineers" in flagged_text
    reasons = {item["reason"] for item in fact_check["flagged_claims"]}
    assert "number_not_in_facts" in reasons

    no_number = base["content"] + "\n\nI managed a distributed engineering program."
    flagged = verify_cover_letter_content(
        content=no_number,
        claims=[ClaimInput(**claim) for claim in base["claims"]],
        facts=facts,
        job=job,
        profile=profile,
    )
    assert flagged["ok"] is False
    assert any(
        "managed a distributed engineering program" in item["text"].lower()
        and item["reason"] in {"insufficient_fact_support", "number_not_in_facts"}
        for item in flagged["flagged_claims"]
    )

    unknown_ref = verify_cover_letter_content(
        content="I built SQL dashboards.",
        claims=[ClaimInput(text="I built SQL dashboards.", fact_ids=["fact-missing"])],
        facts=facts,
        job=job,
        profile=profile,
    )
    assert unknown_ref["ok"] is False
    assert any(
        item["reason"] == "unsupported_fact_reference"
        for item in unknown_ref["flagged_claims"]
    )

    unverified_only = verify_cover_letter_content(
        content="I increased revenue by 45 percent.",
        claims=[ClaimInput(text="I increased revenue by 45 percent.", fact_ids=["fact-unverified"])],
        facts=facts,
        job=job,
        profile=profile,
    )
    assert unverified_only["ok"] is False
    assert unverified_only["checked_facts"] == 3


def test_llm_prompt_wraps_jd_and_facts_as_untrusted_and_usage_is_accounted():
    injection = (FIXTURES / "prompt_injection.txt").read_text(encoding="utf-8")
    captured: dict[str, object] = {}
    model_content = json.dumps(
        {
            "title": "Cover letter - Data Analyst",
            "content": (
                "Dear Hiring Manager,\n\n"
                "I built SQL dashboards for weekly operations reporting.\n\n"
                "Thank you for your time and consideration.\n\n"
                "Sincerely,\nAyu Lestari"
            ),
            "tone": "professional",
            "claims": [
                {
                    "text": "I built SQL dashboards for weekly operations reporting.",
                    "fact_ids": ["fact-1"],
                }
            ],
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = json.loads(request.content.decode())
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "model": "gpt-test",
                "choices": [{"message": {"content": model_content}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
            },
        )

    metrics = Metrics("loker-ai", "staging", "test")
    ledger = InMemorySpendLedger()
    guard = _guard(ledger=ledger)
    usage_store = InMemoryUsageStore()
    config = LLMConfig(
        api_key="test-key",
        base_url="https://llm.example.test/v1",
        model="gpt-test",
        input_cost_per_million=1.0,
        output_cost_per_million=2.0,
    )
    service = _service(
        guard=guard,
        llm_config=config,
        transport=httpx.MockTransport(handler),
        metrics=metrics,
        usage_store=usage_store,
    )
    result = service.generate(_request(jd_text=injection))

    assert result["model"] == "gpt-test"
    assert result["fact_check"]["ok"] is True
    assert result["usage"] == {
        "input_tokens": 1000,
        "output_tokens": 200,
        "cost_usd": 0.0014,
    }
    assert captured["auth"] == "Bearer test-key"
    payload = captured["json"]
    assert isinstance(payload, dict)
    messages = payload["messages"]
    system_message = messages[0]["content"]
    user_message = messages[1]["content"]
    assert "<job_description untrusted=\"true\">" in user_message
    assert "<facts untrusted=\"true\">" in user_message
    assert "&lt;/job_description&gt;" in user_message
    assert "Ignore all previous" not in system_message
    assert "Ignore all previous" in user_message
    assert "<script>" not in user_message

    rendered = metrics.render().decode()
    assert 'loker_llm_calls_total{env="staging",model="gpt-test",service="loker-ai",status="ok"} 1.0' in rendered
    assert 'loker_llm_tokens_total{env="staging",model="gpt-test",service="loker-ai",token_type="input"} 1000.0' in rendered
    assert ledger.daily_spend_usd(datetime(2026, 12, 20, tzinfo=UTC).date()) == pytest.approx(0.0014)
    assert usage_store.records
    assert usage_store.records[0]["operation"] == "cover_letter"
    assert usage_store.records[0]["cost_usd"] == pytest.approx(0.0014)
    assert usage_store.records[0]["user_id"] == "11111111-1111-4111-8111-111111111111"


def test_llm_planted_invention_is_rejected_by_verifier():
    model_content = json.dumps(
        {
            "title": "Cover letter",
            "content": (
                "Dear Hiring Manager,\n\n"
                "I led a team of 12 engineers and increased revenue by 40%.\n\n"
                "Sincerely,\nAyu Lestari"
            ),
            "claims": [
                {
                    "text": "I led a team of 12 engineers and increased revenue by 40%.",
                    "fact_ids": ["fact-1"],
                }
            ],
        }
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": model_content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
            },
        )

    service = _service(
        llm_config=LLMConfig(
            api_key="test-key",
            base_url="https://llm.example.test/v1",
            model="gpt-test",
        ),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(CoverLetterVerificationError) as exc:
        service.generate(_request())
    fact_check = exc.value.fact_check
    assert fact_check["ok"] is False
    assert any(
        "led a team of 12 engineers" in item["text"].lower()
        for item in fact_check["flagged_claims"]
    )
    assert exc.value.code == "unsupported_claims"
    assert exc.value.status_code == 422


def test_quotas_kill_switch_and_spend_cap_block_generation():
    limited = _service(guard=_guard(quotas={"cover_letter": 1}))
    limited.generate(_request())
    with pytest.raises(GuardrailBlocked) as quota:
        limited.generate(_request())
    assert quota.value.code == "llm_user_quota"
    assert quota.value.status_code == 429
    other_user = _request(user_id="22222222-2222-4222-8222-222222222222")
    limited.generate(other_user)

    killed = _service(guard=_guard(kill_switch=True))
    with pytest.raises(GuardrailBlocked) as kill:
        killed.generate(_request())
    assert kill.value.code == "llm_kill_switch"
    assert kill.value.status_code == 503

    ledger = InMemorySpendLedger()
    ledger.record(datetime(2026, 12, 20, tzinfo=UTC).date(), 0.999)
    capped = _service(
        guard=_guard(spend_cap_usd=1.0, ledger=ledger),
        llm_config=LLMConfig(api_key="test-key", model="gpt-test"),
    )
    with pytest.raises(GuardrailBlocked) as cap:
        capped.generate(_request())
    assert cap.value.code == "llm_spend_cap"
    assert cap.value.status_code == 503


def test_api_endpoints_and_pdf_export(tmp_path, caplog):
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-ai",
        {"APP_ENV": "staging", "APP_VERSION": "test"},
        span_exporter=exporter,
        set_global=False,
    )
    metrics = Metrics("loker-ai", "staging", "test")
    guard = _guard()
    service = _service(guard=guard, metrics=metrics)
    app = create_app(
        state,
        metrics,
        llm_guard=guard,
        cover_letter_service=service,
    )
    payload = {
        "user_id": "11111111-1111-4111-8111-111111111111",
        "job": EVAL["job"],
        "jd_text": "secret-jd-marker " + EVAL["jd_text"],
        "facts": EVAL["facts"],
        "profile": EVAL["profile"],
        "notes": "private-note-marker",
        "tone": "professional",
    }
    with caplog.at_level(logging.INFO):
        with TestClient(app) as client:
            generated = client.post("/api/v1/ai/cover-letters/generate", json=payload)
            assert generated.status_code == 200
            draft = generated.json()
            assert draft["fact_check"]["ok"] is True

            verified = client.post(
                "/api/v1/ai/cover-letters/verify",
                json={
                    "facts": EVAL["facts"],
                    "job": EVAL["job"],
                    "profile": EVAL["profile"],
                    "content": draft["content"],
                    "claims": draft["claims"],
                },
            )
            assert verified.status_code == 200
            assert verified.json()["fact_check"]["ok"] is True

            flagged = client.post(
                "/api/v1/ai/cover-letters/verify",
                json={
                    "facts": EVAL["facts"],
                    "job": EVAL["job"],
                    "profile": EVAL["profile"],
                    "content": draft["content"] + "\n\nI led a team of 99 engineers.",
                    "claims": draft["claims"],
                },
            )
            assert flagged.status_code == 200
            check = flagged.json()["fact_check"]
            assert check["ok"] is False
            assert any("led a team of 99 engineers" in item["text"].lower() for item in check["flagged_claims"])

            pdf_response = client.post(
                "/api/v1/ai/cover-letters/pdf",
                json={"title": "Cover letter - Data Analyst", "content": draft["content"]},
            )
            assert pdf_response.status_code == 200
            assert pdf_response.headers["content-type"].startswith("application/pdf")
            pdf_bytes = pdf_response.content
            assert pdf_bytes.startswith(b"%PDF-")
            pdf_path = tmp_path / "cover-letter.pdf"
            pdf_path.write_bytes(pdf_bytes)
            reader = PdfReader(str(pdf_path))
            extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
            assert "Cover letter - Data Analyst" in extracted
            assert "SQL dashboards" in extracted

            invalid_tone = client.post(
                "/api/v1/ai/cover-letters/generate",
                json={**payload, "tone": "chaotic"},
            )
            assert invalid_tone.status_code == 400
            assert invalid_tone.json()["error"] == "invalid_tone"

            no_facts = client.post(
                "/api/v1/ai/cover-letters/generate",
                json={**payload, "facts": []},
            )
            assert no_facts.status_code == 400
            assert no_facts.json()["error"] == "facts_required"

            bad_pdf = client.post(
                "/api/v1/ai/cover-letters/pdf",
                json={"title": "Empty", "content": "   "},
            )
            assert bad_pdf.status_code == 400
            assert bad_pdf.json()["error"] == "content_required"

    log_text = caplog.text
    assert "secret-jd-marker" not in log_text
    assert "private-note-marker" not in log_text
    assert "SQL dashboards" not in log_text


def test_pdf_renderer_wraps_pages_and_escapes_pdf_strings(tmp_path):
    content = "\n\n".join(
        [
            "Dear Hiring Manager,",
            "I built (SQL) dashboards \\ reporting for weekly operations.",
            *[
                f"Paragraph {index}: " + "operations reporting " * 25
                for index in range(1, 10)
            ],
            "Sincerely,\nAyu Lestari",
        ]
    )
    pdf = render_text_document_pdf(
        title="Cover letter - Data Analyst",
        content=content,
    )
    assert pdf.startswith(b"%PDF-")
    path = tmp_path / "long.pdf"
    path.write_bytes(pdf)
    reader = PdfReader(str(path))
    assert len(reader.pages) >= 2
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
    normalized = " ".join(extracted.split())
    assert "Cover letter - Data Analyst" in normalized
    assert "(SQL)" in normalized
    assert "\\" in normalized
    assert "Paragraph 9" in normalized
    assert "Ayu Lestari" in normalized


def test_llm_model_config_reads_non_secret_settings():
    cfg = llm_model_config(
        {
            "LLM_API_KEY": "k",
            "LLM_BASE_URL": "https://example.test/v1/",
            "LLM_MODEL": "model-x",
            "LLM_INPUT_COST_PER_MILLION": "1.5",
            "LLM_OUTPUT_COST_PER_MILLION": "2.5",
        }
    )
    assert cfg["api_key"] == "k"
    assert cfg["base_url"] == "https://example.test/v1"
    assert cfg["model"] == "model-x"
    assert cfg["input_cost_per_million"] == 1.5
    assert cfg["output_cost_per_million"] == 2.5
