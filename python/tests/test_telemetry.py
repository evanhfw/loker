import json
import logging

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from loker_ai.main import create_app
from loker_ai.metrics import Metrics
from loker_ai.telemetry import JsonLogFormatter, setup_telemetry

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT_SPAN_ID = "00f067aa0ba902b7"


def test_json_formatter_has_service_labels_trace_and_allowlisted_extras():
    state = setup_telemetry(
        "loker-ai",
        {"APP_ENV": "production", "APP_VERSION": "9.9.9"},
        span_exporter=InMemorySpanExporter(),
        set_global=False,
    )
    assert state.enabled is True
    formatter = JsonLogFormatter("loker-ai", "production", "9.9.9")
    record = logging.LogRecord(
        "loker_ai.test",
        logging.ERROR,
        __file__,
        1,
        "request failed",
        (),
        None,
    )
    record.method = "POST"
    record.route = "/api/v1/ai/ping"
    record.status = 500
    record.email = "secret@example.com"
    record.cv_text = "private CV"
    payload = json.loads(formatter.format(record))
    assert payload["service"] == "loker-ai"
    assert payload["env"] == "production"
    assert payload["version"] == "9.9.9"
    assert payload["level"] == "error"
    assert payload["method"] == "POST"
    assert payload["route"] == "/api/v1/ai/ping"
    assert "email" not in payload
    assert "cv_text" not in payload
    assert "secret@example.com" not in json.dumps(payload)


def test_request_span_continues_traceparent_and_strips_pii(capsys):
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-ai",
        {"APP_ENV": "staging", "APP_VERSION": "test"},
        span_exporter=exporter,
        set_global=False,
    )
    app = create_app(state)

    with TestClient(app) as client:
        response = client.get(
            "/api/v1/ai/ping?email=secret%40example.com&cv=private",
            headers={
                "traceparent": f"00-{TRACE_ID}-{PARENT_SPAN_ID}-01",
                "authorization": "Bearer super-secret-token",
            },
        )
        assert response.status_code == 200
        metrics_response = client.get("/metrics")
        assert metrics_response.status_code == 200
        assert 'loker_http_requests_total{env="staging",method="GET",route="/api/v1/ai/ping",service="loker-ai",status="200"} 1.0' in metrics_response.text

    spans = exporter.get_finished_spans()
    server_spans = [s for s in spans if s.name == "GET /api/v1/ai/ping"]
    assert server_spans, [s.name for s in spans]
    server_span = server_spans[0]
    assert f"{server_span.context.trace_id:032x}" == TRACE_ID
    assert server_span.parent is not None
    assert f"{server_span.parent.span_id:016x}" == PARENT_SPAN_ID
    attrs = dict(server_span.attributes or {})
    assert attrs["http.route"] == "/api/v1/ai/ping"
    assert attrs["net.peer.ip"] == "redacted"
    assert attrs["http.user_agent"] == "redacted"
    serialized = json.dumps(attrs, default=str)
    for secret in ("secret@example.com", "private", "super-secret-token", "Bearer"):
        assert secret not in serialized

    captured = capsys.readouterr()
    log_lines = [json.loads(line) for line in captured.out.splitlines() if line.strip().startswith("{")]
    request_logs = [entry for entry in log_lines if entry.get("msg") == "http request"]
    assert request_logs
    request_log = request_logs[0]
    assert request_log["service"] == "loker-ai"
    assert request_log["env"] == "staging"
    assert request_log["version"] == "test"
    assert request_log["route"] == "/api/v1/ai/ping"
    assert request_log["trace_id"] == TRACE_ID
    combined_logs = captured.out
    for secret in ("secret@example.com", "private CV", "super-secret-token"):
        assert secret not in combined_logs


def test_disabled_telemetry_still_logs_json_without_exporters(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    state = setup_telemetry("loker-ai")
    assert state.enabled is False
    assert state.provider is None
    assert state.force_flush() is True


def test_metrics_http_observations_have_service_and_env_labels():
    metrics = Metrics("loker-ai", "production")
    metrics.observe_http("GET", "/api/v1/ai/ping", 200, 0.02)
    text = metrics.render().decode()
    assert 'loker_http_requests_total{env="production",method="GET",route="/api/v1/ai/ping",service="loker-ai",status="200"} 1.0' in text
    assert 'loker_http_request_duration_seconds_count{env="production",method="GET",route="/api/v1/ai/ping",service="loker-ai"} 1.0' in text
