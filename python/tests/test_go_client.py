import json

import httpx
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from loker_ai.go_client import GoClient, inject_trace_headers
from loker_ai.telemetry import setup_telemetry


def test_go_client_propagates_w3c_trace_context():
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-ai",
        {"APP_ENV": "staging"},
        span_exporter=exporter,
        set_global=False,
    )
    seen_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update({k.lower(): v for k, v in request.headers.items()})
        return httpx.Response(200, json={"status": "ok"})

    client = GoClient(
        "http://go-api.internal:8080",
        transport=httpx.MockTransport(handler),
        tracer_provider=state.provider,
    )
    try:
        with state.tracer.start_as_current_span("incoming-ai-request") as span:
            trace_id = f"{span.get_span_context().trace_id:032x}"
            payload = client.request_json("GET", "/healthz")
            assert payload == {"status": "ok"}
    finally:
        client.close()

    assert payload["status"] == "ok"
    traceparent = seen_headers.get("traceparent")
    assert traceparent is not None
    parts = traceparent.split("-")
    assert len(parts) == 4
    assert parts[1] == trace_id
    assert int(parts[3], 16) & 0x01 == 0x01

    spans = exporter.get_finished_spans()
    names = {s.name for s in spans}
    assert "incoming-ai-request" in names
    assert any("GET" in name or "healthz" in name for name in names)


def test_inject_trace_headers_without_active_span_is_empty():
    state = setup_telemetry("loker-ai", {"OTEL_SDK_DISABLED": "true"}, set_global=False)
    assert state.enabled is False
    inside = json.dumps(inject_trace_headers({"accept": "application/json"}))
    assert "traceparent" not in inside
