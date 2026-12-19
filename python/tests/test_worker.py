import json
import threading
import time
import urllib.error
import urllib.request

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from loker_ai.metrics import Metrics
from loker_ai.queue import QueueProbe, job_span
from loker_ai.telemetry import setup_telemetry
from loker_ai.worker import Worker, WorkerMetricsServer


def _state():
    exporter = InMemorySpanExporter()
    state = setup_telemetry(
        "loker-worker",
        {"APP_ENV": "staging", "APP_VERSION": "test"},
        span_exporter=exporter,
        set_global=False,
    )
    return state, exporter


def test_worker_tick_sets_heartbeat_and_emits_poll_span(capsys):
    state, exporter = _state()
    metrics = Metrics("loker-worker", "staging", "test")
    worker = Worker(state, metrics, interval_seconds=30)

    worker.tick()

    heartbeat = metrics.registry.get_sample_value(
        "loker_worker_heartbeat_timestamp_seconds",
        {"service": "loker-worker", "env": "staging"},
    )
    assert heartbeat is not None and heartbeat > 0
    spans = exporter.get_finished_spans()
    assert [s.name for s in spans] == ["worker.poll"]
    attrs = dict(spans[0].attributes or {})
    assert attrs["loker.queue.probe_ok"] is False

    captured = capsys.readouterr().out
    entries = [json.loads(line) for line in captured.splitlines() if line.strip().startswith("{")]
    heartbeat_logs = [e for e in entries if e.get("msg") == "worker heartbeat"]
    assert heartbeat_logs
    assert heartbeat_logs[0]["service"] == "loker-worker"
    assert heartbeat_logs[0]["env"] == "staging"
    assert heartbeat_logs[0]["trace_id"] == f"{spans[0].context.trace_id:032x}"


def test_worker_metrics_server_exposes_metrics_and_healthz():
    metrics = Metrics("loker-worker", "staging")
    server = WorkerMetricsServer(metrics, "loker-worker", "127.0.0.1", 0).start()
    try:
        base = f"http://127.0.0.1:{server.port}"
        with urllib.request.urlopen(base + "/healthz", timeout=2) as response:
            assert response.status == 200
            assert json.loads(response.read())["service"] == "loker-worker"
        with urllib.request.urlopen(base + "/metrics", timeout=2) as response:
            text = response.read().decode()
            assert "loker_queue_depth" in text
            assert "loker_worker_heartbeat_timestamp_seconds" in text
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/missing", timeout=2)
    finally:
        server.stop()


def test_queue_probe_disabled_and_invalid_table():
    probe = QueueProbe(dsn="", table="job_queue")
    assert probe.configured is False
    metrics = Metrics("loker-worker", "staging")
    assert probe.poll(metrics) is False
    with pytest.raises(ValueError):
        QueueProbe(dsn="", table="job_queue; DROP TABLE users")


def test_job_span_uses_safe_identifiers_only():
    state, exporter = _state()
    with job_span("job-123", "tailor", queue="ai", tracer=state.tracer) as span:
        span.set_attribute("loker.job.safe", "yes")
    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    attrs = dict(spans[0].attributes or {})
    assert spans[0].name == "job.process"
    assert attrs["loker.job.id"] == "job-123"
    assert attrs["loker.job.kind"] == "tailor"
    assert attrs["messaging.system"] == "postgres"


def test_worker_run_stops_cleanly():
    state, _ = _state()
    metrics = Metrics("loker-worker", "staging")
    worker = Worker(state, metrics, interval_seconds=0.1)
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    time.sleep(0.15)
    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()
