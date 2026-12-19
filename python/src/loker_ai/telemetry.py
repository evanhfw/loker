"""OpenTelemetry tracing and structured JSON logging for Loker AI services."""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from .config import TelemetryConfig, load_config
from .redaction import redact_text, redact_value

SAFE_LOG_FIELDS = (
    "method",
    "guardrail",
    "route",
    "status",
    "duration_ms",
    "error_type",
    "queue",
    "state",
    "depth",
    "oldest_age_seconds",
    "job_kind",
    "job_id",
    "model",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "worker_status",
    "attempts",
    "proposal_count",
    "claims_flagged",
    "outcome",
    "template",
    "provider",
    "event_type",
    "recipient_count",
    "run_date",
    "users_processed",
    "picks_created",
    "digests_enqueued",
    "picks_expired",
)


class JsonLogFormatter(logging.Formatter):
    """JSON logs with service/env/version and trace correlation, no arbitrary extras."""

    def __init__(self, service: str, env: str, version: str):
        super().__init__()
        self.service = service
        self.env = env
        self.version = version

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "time": datetime.now(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "msg": redact_text(record.getMessage()),
            "logger": record.name,
            "service": self.service,
            "env": self.env,
            "version": self.version,
        }
        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            payload["trace_id"] = format(span_context.trace_id, "032x")
            payload["span_id"] = format(span_context.span_id, "016x")
        for key in SAFE_LOG_FIELDS:
            if hasattr(record, key):
                value = getattr(record, key)
                payload[key] = redact_value(value) if isinstance(value, str) else value
        if record.exc_info and record.exc_info[1] is not None:
            payload["error_type"] = type(record.exc_info[1]).__name__
        return json.dumps(payload, separators=(",", ":"), default=str)


def configure_logging(cfg: TelemetryConfig) -> None:
    """Configure JSON stdout logging and silence noisy/raw access loggers."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter(cfg.service, cfg.env, cfg.version))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.setLevel(logging.INFO)
        logger.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True
    for name in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


@dataclass
class TelemetryState:
    config: TelemetryConfig
    enabled: bool
    provider: TracerProvider | None
    tracer: trace.Tracer

    def shutdown(self) -> None:
        if self.provider is not None:
            self.provider.shutdown()

    def force_flush(self, timeout_millis: int = 5000) -> bool:
        if self.provider is None:
            return True
        return self.provider.force_flush(timeout_millis)


def setup_telemetry(
    default_service: str,
    env: Mapping[str, str] | None = None,
    *,
    span_exporter: SpanExporter | None = None,
    set_global: bool = True,
) -> TelemetryState:
    """Set up W3C propagation and, when configured, OTLP HTTP trace export."""
    cfg = load_config(default_service, env=env)
    configure_logging(cfg)
    propagate.set_global_textmap(TraceContextTextMapPropagator())

    if not cfg.enabled and span_exporter is None:
        return TelemetryState(
            config=cfg,
            enabled=False,
            provider=None,
            tracer=trace.get_tracer("loker_ai.disabled"),
        )

    resource = Resource.create(
        {
            "service.name": cfg.service,
            "service.version": cfg.version,
            "deployment.environment.name": cfg.env,
        }
    )
    provider = TracerProvider(resource=resource)
    if span_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    else:
        exporter = OTLPSpanExporter(endpoint=cfg.traces_url, timeout=5)
        provider.add_span_processor(
            BatchSpanProcessor(
                exporter,
                schedule_delay_millis=1000,
                export_timeout_millis=5000,
            )
        )
    if set_global:
        trace.set_tracer_provider(provider)
    return TelemetryState(
        config=cfg,
        enabled=True,
        provider=provider,
        tracer=provider.get_tracer("loker_ai"),
    )


def sanitize_server_span(span: trace.Span, scope: dict) -> None:
    """Remove query strings, client IPs, and user agents from ASGI server spans."""
    scheme = scope.get("scheme") or "http"
    path = scope.get("path") or "/"
    server = scope.get("server") or ("", None)
    host = server[0] or ""
    port = server[1]
    if host:
        authority = f"{host}:{port}" if port else host
        safe_url = f"{scheme}://{authority}{path}"
    else:
        safe_url = path
    span.set_attribute("http.url", safe_url)
    span.set_attribute("http.target", path)
    for key in ("net.peer.ip", "client.address", "http.client_ip"):
        span.set_attribute(key, "redacted")
    for key in ("http.user_agent", "user_agent.original"):
        span.set_attribute(key, "redacted")
