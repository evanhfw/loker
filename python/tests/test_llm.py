from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from loker_ai.llm import llm_call_span, record_llm_usage
from loker_ai.metrics import Metrics
from loker_ai.telemetry import setup_telemetry


def test_llm_metrics_record_calls_tokens_cost_and_span_is_safe():
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-ai",
        {"APP_ENV": "staging"},
        span_exporter=exporter,
        set_global=False,
    )
    metrics = Metrics("loker-ai", "staging")
    metrics.set_llm_spend_cap(20.0)

    with llm_call_span("gpt-test", "tailor", tracer=state.tracer) as span:
        span.set_attribute("gen_ai.usage.input_tokens", 100)
        record_llm_usage(
            metrics,
            "gpt-test",
            duration_seconds=0.5,
            input_tokens=100,
            output_tokens=40,
            cost_usd=0.02,
        )

    text = metrics.render().decode()
    assert 'loker_llm_calls_total{env="staging",model="gpt-test",service="loker-ai",status="ok"} 1.0' in text
    assert 'loker_llm_tokens_total{env="staging",model="gpt-test",service="loker-ai",token_type="input"} 100.0' in text
    assert 'loker_llm_tokens_total{env="staging",model="gpt-test",service="loker-ai",token_type="output"} 40.0' in text
    assert 'loker_llm_cost_usd_total{env="staging",model="gpt-test",service="loker-ai"} 0.02' in text
    assert 'loker_llm_spend_cap_usd{env="staging",service="loker-ai"} 20.0' in text

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    attrs = dict(spans[0].attributes or {})
    assert spans[0].name == "llm.call"
    assert attrs["gen_ai.request.model"] == "gpt-test"
    assert "prompt" not in attrs
    assert "messages" not in attrs
